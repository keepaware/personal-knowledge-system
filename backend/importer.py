"""Import user-provided files without contacting a source platform."""

import csv
import io
import json
import math
import re
import zipfile
from hashlib import sha256
from pathlib import PurePosixPath
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from .store import Store

MAX_UPLOAD_BYTES = 128 * 1024 * 1024
MAX_ZIP_BYTES = 512 * 1024 * 1024
MAX_ZIP_MEMBERS = 50_000
MAX_RECORDS = 50_000
MAX_FIELD_LENGTH = 1_000_000
INPUT_SUFFIXES = {".json", ".csv", ".md", ".markdown", ".zip"}
ZIP_MANIFESTS = {"notes.json", "notes.csv", "notes.md", "notes.markdown"}
KINDS = {"text", "image", "video", "other"}
STATUSES = {"complete", "partial", "unavailable"}


def import_file(store: "Store", filename: str, payload: bytes) -> dict:
    """Retain the input bytes before parsing any supported file."""
    suffix = PurePosixPath(filename).suffix.lower()
    if not filename or len(filename) > 255 or suffix not in INPUT_SUFFIXES:
        raise ValueError("请选择 JSON、CSV、Markdown 或 ZIP 文件")
    if len(payload) > MAX_UPLOAD_BYTES:
        raise ValueError("单个导入文件不能超过 128 MiB")
    batch_id = store.create_batch(filename, store.put_blob(payload))
    return _run_batch(store, batch_id, filename, payload)


def resume_import(store: "Store", batch_id: int) -> dict:
    """Retry failed or unprocessed entries from the original upload."""
    batch = store.get_batch(batch_id)
    if batch is None:
        raise KeyError(batch_id)
    digest = batch["blob_sha256"]
    try:
        payload = store.blob_path(digest).read_bytes()
    except OSError:
        return store.finish_batch(batch_id, batch["expected_count"], "原始导入包无法读取，请核对本地备份")
    if sha256(payload).hexdigest() != digest:
        return store.finish_batch(batch_id, batch["expected_count"], "原始导入包校验失败，请核对本地备份")
    return _run_batch(store, batch_id, batch["filename"], payload)


def _run_batch(store: "Store", batch_id: int, filename: str, payload: bytes) -> dict:
    archive = None
    try:
        try:
            if PurePosixPath(filename).suffix.lower() == ".zip":
                archive = zipfile.ZipFile(io.BytesIO(payload))
                filename = _validate_archive(archive)
                payload = archive.read(filename)
            rows, catalog = _parse_rows(filename, payload)
            if len(rows) > MAX_RECORDS:
                raise ValueError("单批最多导入 50,000 条记录")
        except UnicodeDecodeError:
            return store.finish_batch(batch_id, 0, "内容文件必须使用 UTF-8 编码")
        except (ValueError, csv.Error, zipfile.BadZipFile, RuntimeError, NotImplementedError) as exc:
            return store.finish_batch(batch_id, 0, f"无法读取导入文件：{exc}")

        store.start_batch(batch_id, len(rows))
        if catalog is not None:
            store.save_albums(*catalog)
        completed = store.batch_completed_positions(batch_id)
        for position, row in enumerate(rows, 1):
            if position in completed:
                continue
            try:
                record = _normalize_record(store, row, archive)
            except ValueError as exc:
                store.save_item(batch_id, position, {}, error=str(exc))
            else:
                store.save_item(batch_id, position, record)
        return store.finish_batch(batch_id, len(rows))
    finally:
        if archive is not None:
            archive.close()


def _safe_archive_path(path: str) -> bool:
    return (
        bool(path)
        and "\\" not in path
        and ":" not in path
        and not any(ord(character) < 32 for character in path)
        and all(part not in {"", ".", ".."} for part in path.split("/"))
    )


def _validate_archive(archive: zipfile.ZipFile) -> str:
    entries = archive.infolist()
    if len(entries) > MAX_ZIP_MEMBERS or sum(entry.file_size for entry in entries) > MAX_ZIP_BYTES:
        raise ValueError("ZIP 解压后的文件数或大小超过上限")
    seen = set()
    manifests = []
    for entry in entries:
        path = entry.filename.rstrip("/") if entry.is_dir() else entry.filename
        if not _safe_archive_path(path) or entry.orig_filename != entry.filename:
            raise ValueError("ZIP 内包含不安全的文件名")
        file_type = (entry.external_attr >> 16) & 0o170000
        if file_type not in {0, 0o040000, 0o100000} or entry.flag_bits & 1:
            raise ValueError("ZIP 仅支持未加密的普通文件和目录")
        if path in seen:
            raise ValueError("ZIP 内包含重复文件名")
        seen.add(path)
        if entry.file_size > MAX_UPLOAD_BYTES:
            raise ValueError("ZIP 中单个文件解压后不能超过 128 MiB")
        if not entry.is_dir() and path in ZIP_MANIFESTS:
            manifests.append(path)
    if len(manifests) != 1:
        raise ValueError("ZIP 根目录须包含且只包含一个 notes.json、notes.csv 或 notes.md")
    return manifests[0]


def _json(content: str):
    def invalid_number(value: str):
        raise ValueError(f"JSON 不支持非有限数值 {value}")

    def finite_float(value: str) -> float:
        number = float(value)
        if not math.isfinite(number):
            invalid_number(value)
        return number

    try:
        return json.loads(content, parse_constant=invalid_number, parse_float=finite_float)
    except RecursionError as exc:
        raise ValueError("JSON 嵌套层数过多") from exc


def _parse_rows(filename: str, payload: bytes) -> tuple[list, tuple[str, list] | None]:
    content = payload.decode("utf-8-sig")
    suffix = PurePosixPath(filename).suffix.lower()
    if suffix == ".json":
        parsed = _json(content)
        if isinstance(parsed, list):
            return parsed, None
        if not isinstance(parsed, dict):
            raise ValueError("JSON 应包含笔记对象或列表")
        if "notes" not in parsed:
            return [parsed], None
        if not isinstance(parsed["notes"], list):
            raise ValueError("JSON 的 notes 必须是列表")
        platform = _text(parsed.get("platform", parsed.get("source_platform")), "平台") or "file"
        catalog = (platform, _albums(parsed["albums"])) if "albums" in parsed else None
        rows = [
            dict(row, platform=row.get("platform") or row.get("source_platform") or platform)
            if isinstance(row, dict) else row
            for row in parsed["notes"]
        ]
        return rows, catalog
    if suffix == ".csv":
        rows = csv.DictReader(io.StringIO(content, newline=""), strict=True)
        if not rows.fieldnames:
            raise ValueError("CSV 缺少表头")
        if len(rows.fieldnames) != len(set(rows.fieldnames)):
            raise ValueError("CSV 表头包含重复列名")
        return list(rows), None
    if suffix in {".md", ".markdown"}:
        row = {}
        opening = re.match(r"^---\r?\n(?=\s*\{)", content)
        if opening:
            closing = re.search(r"^---[ \t]*\r?$", content[opening.end():], re.MULTILINE)
            if closing is None:
                raise ValueError("Markdown 的 JSON 元数据缺少结束线 ---")
            row = _json(content[opening.end():opening.end() + closing.start()])
            if not isinstance(row, dict):
                raise ValueError("Markdown 元数据必须是 JSON 对象")
            content = content[opening.end() + closing.end():].removeprefix("\n")
        heading = re.search(r"^#\s+(.+)$", content, re.MULTILINE)
        row.setdefault("title", heading.group(1).strip() if heading else PurePosixPath(filename).stem)
        row["body"] = content
        return [row], None
    raise ValueError("不支持的内容文件格式")


def _text(value, label: str, *, preserve_whitespace: bool = False) -> str:
    if value is None:
        return ""
    if not isinstance(value, str) or len(value) > MAX_FIELD_LENGTH:
        raise ValueError(f"{label}必须是有效的文本")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise ValueError(f"{label}包含无法保存的字符") from exc
    return value if preserve_whitespace else value.strip()


def _id(value, label: str) -> str:
    if type(value) is int:
        return str(value)
    return _text(value, label)


def _web_url(value, label: str) -> str:
    raw = _text(value, label)
    if raw:
        try:
            url = urlsplit(raw)
            if (url.scheme.lower() in {"http", "https"} and url.hostname and not url.username
                    and not url.password and all(ord(char) > 32 for char in raw)):
                return raw
        except ValueError:
            pass
        raise ValueError(f"{label}必须是 HTTP 或 HTTPS 链接")
    return ""


def _albums(value) -> list:
    if isinstance(value, str):
        value = [part.strip() for part in value.split("|") if part.strip()]
    if not isinstance(value, list):
        raise ValueError("专辑须用列表表示，CSV 可用 | 分隔")
    albums = []
    for album in value:
        if isinstance(album, dict):
            name = _text(album.get("name"), "专辑名称")
            source_id = _id(album.get("source_id"), "专辑 ID")
        else:
            name = _text(album, "专辑名称")
            source_id = ""
        if not name:
            raise ValueError("专辑名称不能为空")
        albums.append({"name": name, "source_id": source_id} if source_id else name)
    return albums


def _normalize_record(store: "Store", row, archive: zipfile.ZipFile | None) -> dict:
    if not isinstance(row, dict) or None in row:
        raise ValueError("每条记录必须是对象，CSV 字段数须与表头一致")
    title = _text(row.get("title"), "标题")
    body = _text(row.get("body", row.get("body_text")), "正文", preserve_whitespace=True)
    author = _text(row.get("author", row.get("author_name")), "作者")
    source_url = _web_url(row.get("source_url", row.get("url", row.get("canonical_url"))), "原始链接")
    source_id = _id(row.get("source_id", row.get("source_note_id")), "笔记 ID")
    platform = _text(row.get("platform", row.get("source_platform")), "平台") or "file"
    if not any((title, body.strip(), source_url, source_id)):
        raise ValueError("至少提供标题、正文、原始链接或笔记 ID")
    kind = _text(row.get("kind", row.get("content_type")), "内容类型").lower() or "text"
    kind = {"article": "text", "图文": "image", "视频": "video", "文字": "text", "其他": "other"}.get(kind, kind)
    if kind not in KINDS:
        raise ValueError("内容类型须为 text、image、video 或 other")
    declared_status = _text(row.get("status"), "保存状态").lower()
    if declared_status and declared_status not in STATUSES:
        raise ValueError("保存状态须为 complete、partial 或 unavailable")
    albums = _albums(row["albums"]) if row.get("albums") is not None else []
    albums_known = row.get("albums") is not None
    metadata = row.get("metadata")
    if metadata is None or metadata == "":
        metadata = {}
    if isinstance(metadata, str):
        metadata = _json(metadata)
    if not isinstance(metadata, dict):
        raise ValueError("metadata 必须是 JSON 对象")
    metadata = dict(metadata)
    transcript = _text(row.get("transcript", metadata.get("transcript")), "字幕或转录", preserve_whitespace=True)
    if transcript:
        metadata["transcript"] = transcript
    try:
        json.dumps(metadata, ensure_ascii=False).encode("utf-8")
    except UnicodeError as exc:
        raise ValueError("metadata 包含无法保存的字符") from exc
    reason = _text(row.get("status_reason"), "保存状态说明")
    assets, missing_assets = _media(store, row.get("assets"), archive)
    if missing_assets:
        metadata["missing_assets"] = missing_assets

    missing = [label for label, present in (("标题", title), ("正文", body.strip()), ("作者", author),
                                          ("原始链接", source_url), ("专辑归属", albums_known)) if not present]
    if kind == "image" and not any(asset["mime"].startswith("image/") for asset in assets):
        missing.append("图片文件")
    if kind == "video" and not any(asset["mime"].startswith("video/") for asset in assets):
        missing.append("视频文件")
    if missing_assets:
        missing.append("部分资源仅有描述、仅有链接或无法读取")
    status = declared_status or ("partial" if missing or kind in {"image", "video"} else "complete")
    if status == "complete" and missing:
        status = "partial"
    if missing and status == "partial":
        missing_reason = "未齐全：" + "、".join(missing)
        reason = f"{reason}；{missing_reason}" if reason else missing_reason
    if status == "partial" and not reason:
        reason = "已保存提供的内容，完整性尚未核实"
    return {"title": title or "未命名笔记", "body": body, "author": author, "source_url": source_url,
            "source_id": source_id, "platform": platform, "kind": kind, "status": status,
            "status_reason": reason, "albums": albums, "albums_known": albums_known,
            "assets": assets, "metadata": metadata}


def _media(store: "Store", value, archive: zipfile.ZipFile | None) -> tuple[list, list]:
    if not value:
        return [], []
    if isinstance(value, str):
        value = _json(value)
    if not isinstance(value, list):
        raise ValueError("assets 必须为列表")
    assets, missing = [], []
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("每个媒体条目必须是对象")
        path = _text(item.get("path"), "媒体路径")
        source_url = _web_url(item.get("source_url", item.get("url")), "媒体链接")
        kind = _text(item.get("kind"), "媒体类型")
        name = _text(item.get("name"), "媒体名称") or PurePosixPath(path).name or "媒体资源"
        if path and not _safe_archive_path(path):
            raise ValueError("媒体文件须使用 ZIP 内相对路径")
        try:
            if archive is None or not path or archive.getinfo(path).is_dir():
                raise KeyError(path)
            content = archive.read(path)
        except (KeyError, RuntimeError, NotImplementedError, zipfile.BadZipFile):
            missing.append({"name": name, "path": path, "source_url": source_url, "kind": kind or "other",
                            "reason": "缺少可读取的本地文件"})
            continue
        mime = _media_type(content)
        assets.append({"sha256": store.put_blob(content), "name": name, "mime": mime,
                       "kind": kind or (mime.split("/", 1)[0] if mime != "application/octet-stream" else "other"),
                       "source_url": source_url})
        if mime == "application/octet-stream":
            missing.append({"name": name, "path": path, "kind": kind or "other", "source_url": source_url,
                            "reason": "已保存文件，媒体格式待核实"})
    return assets, missing


def _media_type(content: bytes) -> str:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp"
    if content[4:8] == b"ftyp" and len(content) >= 12:
        if content[8:12] in {b"avif", b"avis"}:
            return "image/avif"
        if content[8:12] == b"qt  ":
            return "video/quicktime"
        if content[8:12] in {b"isom", b"iso2", b"mp41", b"mp42", b"avc1", b"M4V ", b"dash"}:
            return "video/mp4"
    if content.startswith(b"\x1a\x45\xdf\xa3") and b"webm" in content[:128]:
        return "video/webm"
    return "application/octet-stream"
