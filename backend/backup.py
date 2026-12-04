"""Export and restore a complete, verifiable local archive."""

from __future__ import annotations

import argparse
from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import tempfile
from typing import TYPE_CHECKING, BinaryIO
from zipfile import BadZipFile, ZipFile, ZIP_STORED
import zlib

if TYPE_CHECKING:
    from .store import Store


_DATABASE = "library.sqlite3"
_MANIFEST = "manifest.json"
_FORMAT = "personal-knowledge-system-backup"
_VERSION = 1
_SHA256 = re.compile(r"[0-9a-f]{64}")
_CHUNK_SIZE = 1024 * 1024
_MANIFEST_LIMIT = 64 * 1024 * 1024


class BackupError(ValueError):
    """An archive is incomplete, damaged, or incompatible."""


def _copy_and_hash(
    source: BinaryIO, destination: BinaryIO, expected_size: int | None = None
) -> dict[str, str | int]:
    checksum = hashlib.sha256()
    size = 0
    while chunk := source.read(_CHUNK_SIZE):
        size += len(chunk)
        if expected_size is not None and size > expected_size:
            raise BackupError("文件实际大小超出备份清单。")
        destination.write(chunk)
        checksum.update(chunk)
    return {"sha256": checksum.hexdigest(), "size": size}


def _read_database(path: Path, *, immutable: bool = False) -> sqlite3.Connection:
    options = "?mode=ro&immutable=1" if immutable else "?mode=ro"
    db = sqlite3.connect(path.resolve().as_uri() + options, uri=True)
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def _referenced_blobs(path: Path) -> set[str]:
    try:
        with closing(_read_database(path, immutable=True)) as db:
            if db.execute("PRAGMA user_version").fetchone() != (_VERSION,):
                raise BackupError("数据库版本与当前备份格式不兼容。")
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise BackupError("数据库完整性校验未通过。")
            if db.execute("PRAGMA foreign_key_check").fetchone() is not None:
                raise BackupError("数据库内的笔记、专辑或文件关系不完整。")
            rows = db.execute(
                "SELECT blob_sha256 FROM import_batches "
                "UNION SELECT sha256 FROM snapshot_assets"
            )
            hashes = {row[0] for row in rows}
    except sqlite3.Error as exc:
        raise BackupError("无法读取备份中的数据库。") from exc
    if any(not isinstance(value, str) or not _SHA256.fullmatch(value) for value in hashes):
        raise BackupError("数据库包含无效的文件校验值。")
    return hashes


def _prepare_output(directory: Path | None) -> tuple[Path, Path | None]:
    if directory is None:
        descriptor, filename = tempfile.mkstemp(prefix="knowledge-archive-", suffix=".zip")
        os.close(descriptor)
        return Path(filename), None

    directory = Path(directory)
    if directory.is_symlink():
        raise BackupError("备份目录不能是符号链接。")
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    descriptor, filename = tempfile.mkstemp(prefix=".archive-", suffix=".partial", dir=directory)
    os.close(descriptor)
    staging = Path(filename)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    unique_id = staging.stem.removeprefix(".archive-")
    return staging, directory / f"knowledge-backup-{timestamp}-{unique_id}.zip"


def create_backup(store: Store, *, directory: Path | None = None) -> Path:
    """Return a verified ZIP. The caller removes it only for temporary exports."""

    archive, destination = _prepare_output(directory)
    try:
        with tempfile.TemporaryDirectory(prefix="knowledge-snapshot-") as temporary:
            snapshot = Path(temporary) / _DATABASE
            try:
                with closing(_read_database(store.db_path)) as source:
                    with closing(sqlite3.connect(snapshot)) as target:
                        source.backup(target)
                        # Keep the standalone database out of WAL mode and free of sidecars.
                        mode = target.execute("PRAGMA journal_mode=DELETE").fetchone()
                        if mode != ("delete",):
                            raise BackupError("无法生成独立的数据库快照。")
            except sqlite3.Error as exc:
                raise BackupError("无法创建数据库快照。") from exc
            referenced = _referenced_blobs(snapshot)
            blobs = store.root / "blobs"
            if blobs.is_symlink():
                raise BackupError("归档文件目录不能是符号链接。")
            available = {
                path.name
                for path in blobs.iterdir()
                if _SHA256.fullmatch(path.name) and path.is_file() and not path.is_symlink()
            }
            if referenced - available:
                raise BackupError("本地归档缺少数据库所引用的原始文件。")
            manifest = {}
            skipped_unreferenced = []
            # A crash during import can leave good, unreferenced blobs. Keep them,
            # but do not let an unrelated bad blob block a valid archive snapshot.
            for digest in sorted(available - referenced):
                try:
                    with store.blob_path(digest).open("rb") as source:
                        if hashlib.file_digest(source, "sha256").hexdigest() == digest:
                            continue
                except OSError:
                    pass
                skipped_unreferenced.append(digest)
            with ZipFile(archive, "w", compression=ZIP_STORED) as package:
                with snapshot.open("rb") as source, package.open(
                    _DATABASE, "w", force_zip64=True
                ) as entry:
                    manifest[_DATABASE] = _copy_and_hash(source, entry)
                for digest in sorted(available.difference(skipped_unreferenced)):
                    name = f"blobs/{digest}"
                    with store.blob_path(digest).open("rb") as source, package.open(
                        name, "w", force_zip64=True
                    ) as entry:
                        metadata = _copy_and_hash(source, entry)
                    if metadata["sha256"] != digest:
                        raise BackupError(f"归档文件校验失败（{digest}）。")
                    manifest[name] = metadata
                summary = {"format": _FORMAT, "version": _VERSION, "files": manifest}
                if skipped_unreferenced:
                    summary["skipped_unreferenced_blobs"] = skipped_unreferenced
                encoded = json.dumps(summary, sort_keys=True).encode("utf-8")
                if len(encoded) > _MANIFEST_LIMIT:
                    raise BackupError("备份清单超出当前格式支持的大小。")
                package.writestr(_MANIFEST, encoded)
        if destination is None:
            return archive
        with archive.open("rb+") as completed:
            os.fsync(completed.fileno())
        # A completed backup appears atomically with no overwrite, even if two
        # exports finish at the same time. The staging file is on the same volume.
        os.link(archive, destination)
        archive.unlink()
        return destination
    except BaseException:
        archive.unlink(missing_ok=True)
        raise


def _manifest_entries(package: ZipFile) -> dict:
    names = package.namelist()
    if len(names) != len(set(names)) or _MANIFEST not in names:
        raise BackupError("备份缺少清单或包含重复文件。")
    if package.getinfo(_MANIFEST).file_size > _MANIFEST_LIMIT:
        raise BackupError("备份清单过大。")
    with package.open(_MANIFEST) as source:
        manifest = json.load(source)
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != _FORMAT
        or type(manifest.get("version")) is not int
        or manifest["version"] != _VERSION
    ):
        raise BackupError("备份格式或版本不兼容。")
    files = manifest.get("files")
    if not isinstance(files, dict) or _DATABASE not in files or set(names) != set(files) | {_MANIFEST}:
        raise BackupError("备份文件与清单不一致。")
    for name, info in files.items():
        digest = name.removeprefix("blobs/")
        if name != _DATABASE and (name != f"blobs/{digest}" or not _SHA256.fullmatch(digest)):
            raise BackupError("备份包含无效的文件路径。")
        if (
            not isinstance(info, dict)
            or type(info.get("size")) is not int
            or info["size"] < 0
            or package.getinfo(name).file_size != info["size"]
            or not isinstance(info.get("sha256"), str)
            or not _SHA256.fullmatch(info["sha256"])
            or (name != _DATABASE and info["sha256"] != digest)
        ):
            raise BackupError("备份包含无效的文件校验信息。")
    return files


def _require_new_directory(destination: Path) -> None:
    if destination.exists() or destination.is_symlink():
        raise BackupError("恢复目标已存在。请选择一个新的目录名称。")


def _open_private(path: str, flags: int) -> int:
    return os.open(path, flags, 0o600)


def restore_backup(archive: Path, destination: Path) -> Path:
    """Check all archive contents before publishing to a new library directory."""

    # Resolve the parent only so an existing destination symlink is never followed.
    destination = destination.expanduser().absolute()
    destination = destination.parent.resolve() / destination.name
    _require_new_directory(destination)
    staging = Path(tempfile.mkdtemp(prefix=".knowledge-restore-", dir=destination.parent))
    try:
        (staging / "blobs").mkdir(mode=0o700)
        with ZipFile(archive) as package:
            files = _manifest_entries(package)
            for name, expected in files.items():
                with package.open(name) as source, open(staging / name, "xb", opener=_open_private) as target:
                    actual = _copy_and_hash(source, target, expected["size"])
                    if actual != expected:
                        raise BackupError(f"文件校验失败（{name}）。")
                    target.flush()
                    os.fsync(target.fileno())
        hashes = _referenced_blobs(staging / _DATABASE)
        if any(f"blobs/{digest}" not in files for digest in hashes):
            raise BackupError("备份缺少数据库所引用的原始文件。")
        _require_new_directory(destination)
        staging.rename(destination)
        return destination
    except (BadZipFile, UnicodeError, json.JSONDecodeError, RuntimeError, zlib.error) as exc:
        raise BackupError("无法读取备份压缩包，文件可能已损坏。") from exc
    finally:
        if staging.exists():
            shutil.rmtree(staging)


def main() -> None:
    parser = argparse.ArgumentParser(description="恢复个人知识库备份")
    parser.add_argument("command", choices=["restore"])
    parser.add_argument("archive", type=Path, help="备份 ZIP 文件")
    parser.add_argument("destination", type=Path, help="新的数据目录，必须尚未创建")
    arguments = parser.parse_args()
    try:
        restored = restore_backup(arguments.archive, arguments.destination)
    except (BackupError, OSError) as exc:
        parser.exit(1, f"恢复失败。{exc}\n")
    print(f"恢复完成。使用这个目录启动应用：{restored}")


if __name__ == "__main__":
    main()
