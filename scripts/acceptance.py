"""Run the Windows demo and recovery exercise in disposable libraries."""

import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
from uuid import uuid4

from backend.backup import BackupError, restore_backup
from backend.data_paths import DATABASE, DataDirectoryError, resolve_data_directory
from scripts import windows_launcher


class AcceptanceError(RuntimeError):
    """An incomplete or unsafe acceptance exercise."""


@dataclass(frozen=True)
class LibraryChecks:
    database: str
    files: dict[str, str]
    note_count: int
    album_count: int


def acceptance_root() -> Path:
    project_key = hashlib.sha256(str(windows_launcher.PROJECT).encode("utf-8")).hexdigest()[:16]
    return Path(tempfile.gettempdir()).resolve() / "PKS-Acceptance" / project_key


def _direct_path(path: Path) -> Path:
    if path.resolve() != path or path.is_symlink():
        raise AcceptanceError("验收目录或文件指向了其他位置。请双击“开始本地验收.bat”重新开始。")
    return path


def _write_selection(path: Path, name: str) -> None:
    with tempfile.NamedTemporaryFile(mode="w", encoding="ascii", dir=path.parent, delete=False) as output:
        output.write(name)
        staging = Path(output.name)
    try:
        staging.replace(path)
    finally:
        staging.unlink(missing_ok=True)


def _selected_directory(parent: Path, marker: str, pattern: str, missing_message: str) -> Path:
    selection = _direct_path(parent / marker)
    if not selection.is_file():
        raise AcceptanceError(missing_message)
    name = selection.read_text(encoding="ascii").strip()
    if not re.fullmatch(pattern, name):
        raise AcceptanceError(missing_message)
    directory = _direct_path(parent / name)
    if not directory.is_dir():
        raise AcceptanceError(missing_message)
    return directory


def _current_session(root: Path) -> Path:
    return _selected_directory(
        root, "active.txt", r"session-[0-9a-f]{32}",
        "没有找到本轮演示库。请先双击“开始本地验收.bat”。",
    )


@contextmanager
def _session_lock(session: Path):
    # The OS releases this lock even if the user closes the launcher window.
    with _direct_path(session / "exercise.lock").open("a+b") as handle:
        try:
            if os.name == "nt":
                import msvcrt

                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise AcceptanceError("本轮验收正在运行。请先在本轮的启动窗口按 Ctrl+C，再重试。") from exc
        yield


def _digest(path: Path) -> str:
    with _direct_path(path).open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _inspect(library: Path) -> LibraryChecks:
    directory = resolve_data_directory(_direct_path(library))
    database = _direct_path(directory / DATABASE)
    if not database.is_file():
        raise AcceptanceError("找不到验收数据库。请先载入演示数据并在网页中下载备份。")
    logical = hashlib.sha256()
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        note_count, demo_count = connection.execute(
            "SELECT COUNT(*), COUNT(CASE WHEN platform='demo' THEN 1 END) FROM notes"
        ).fetchone()
        if not note_count or note_count != demo_count:
            raise AcceptanceError("本轮只验收内置演示数据。请新开一轮，只点击“载入演示数据”。")
        album_count = connection.execute("SELECT COUNT(*) FROM albums").fetchone()[0]
        for statement in connection.iterdump():
            logical.update(statement.encode("utf-8") + b"\n")
        required = {row[0] for row in connection.execute(
            "SELECT blob_sha256 FROM import_batches UNION SELECT sha256 FROM snapshot_assets"
        )}
    files = {
        path.name: _digest(path)
        for path in (directory / "blobs").iterdir()
        if re.fullmatch(r"[0-9a-f]{64}", path.name)
    }
    if required - files.keys() or any(name != checksum for name, checksum in files.items()):
        raise AcceptanceError("原始导入包或媒体文件存在缺失或校验错误。请重新建立演示库。")
    return LibraryChecks(logical.hexdigest(), files, note_count, album_count)


def _database_files(library: Path) -> dict[str, str]:
    return {path.name: _digest(path) for path in library.glob(DATABASE + "*") if path.is_file()}


def _latest_backup(library: Path) -> Path:
    directory = _direct_path(library / "backups")
    backups = [
        _direct_path(path) for path in directory.glob("knowledge-backup-*.zip")
        if path.is_file()
    ]
    if not backups:
        raise AcceptanceError("没有找到本轮备份。请在演示网页点“备份与恢复 → 下载备份 ZIP”，等待下载完成。")
    return max(backups, key=lambda path: (path.stat().st_mtime_ns, path.name))


def start_demo(root: Path) -> None:
    resolve_data_directory(_direct_path(root))
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    session = root / f"session-{uuid4().hex}"
    session.mkdir(mode=0o700)
    print("请在网页载入演示数据并下载备份。完成后在此窗口按 Ctrl+C，再双击“恢复验收.bat”。", flush=True)
    with _session_lock(session):
        windows_launcher.start(
            session / "demo",
            on_bound=lambda: _write_selection(root / "active.txt", session.name),
            port=0,
        )


def recover(root: Path) -> Path:
    session = _current_session(root)
    with _session_lock(session):
        (session / "verified.txt").unlink(missing_ok=True)
        source = _direct_path(session / "demo")
        archive = _latest_backup(source)
        before = _inspect(source)
        before_database = _database_files(source)
        before_backup = _digest(archive)
        destination = session / f"restored-{uuid4().hex}"
        print(f"正在核验本轮备份：{archive.name}", flush=True)
        restore_backup(archive, destination)
        restored = _inspect(destination)
        if restored != before:
            raise AcceptanceError("备份与演示原库不一致。请双击“开始本地验收.bat”重做一轮。")
        if (_inspect(source) != before or _database_files(source) != before_database
                or _digest(archive) != before_backup):
            raise AcceptanceError("验收期间演示原库或备份发生变化。请停止其他操作，再重试。")
        _write_selection(session / "verified.txt", destination.name)
    print(
        f"恢复验收通过：{restored.note_count} 篇笔记、{restored.album_count} 个专辑，"
        f"{len(restored.files)} 个原始文件和媒体校验一致。演示原库未改动。\n"
        "接下来双击“打开恢复测试库.bat”。",
        flush=True,
    )
    return destination


def open_restored(root: Path) -> None:
    session = _current_session(root)
    with _session_lock(session):
        library = _selected_directory(
            session, "verified.txt", r"restored-[0-9a-f]{32}",
            "没有可打开的恢复库。请先完成“恢复验收.bat”，并看到“恢复验收通过”。",
        )
        if _inspect(library) != _inspect(session / "demo"):
            raise AcceptanceError("恢复库与演示原库已不一致。请重新运行“恢复验收.bat”。")
        print("即将打开已验证的恢复测试库。请直接检查已有数据。", flush=True)
        windows_launcher.start(library, port=0)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=("demo", "restore", "open"))
    mode = parser.parse_args().command
    root = acceptance_root()
    operations = {"demo": start_demo, "restore": recover, "open": open_restored}
    try:
        operations[mode](root)
    except (AcceptanceError, BackupError, DataDirectoryError, OSError, UnicodeError,
            sqlite3.Error, windows_launcher.LauncherError) as error:
        print(f"验收已停止：{error}", file=sys.stderr, flush=True)
        if "端口" in str(error):
            print("请在当前知识库的启动窗口按 Ctrl+C，等服务停止后再重试。", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
