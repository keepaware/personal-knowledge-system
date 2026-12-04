"""在临时数据目录中测试导入、检索、版本及备份恢复。"""

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
from time import perf_counter
from typing import Collection

from backend.backup import create_backup, restore_backup
from backend.importer import import_file
from backend.store import Store

from .generate_synthetic import (
    ALBUM_COUNT,
    MEDIA_ROOT,
    NOTE_COUNT,
    UPDATE_COUNT,
    album,
    generate_dataset,
    media_for,
    membership,
    recorded_body,
    source_id,
    update_indexes,
)


class BenchmarkError(RuntimeError):
    """与模拟数据的预期结果不一致。"""


def check(condition: bool, description: str) -> None:
    if not condition:
        raise BenchmarkError(description)


def seconds(started: float) -> float:
    return round(perf_counter() - started, 6)


def _optional_file(path: str) -> str | None:
    try:
        return Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _node_version() -> str | None:
    node = shutil.which("node")
    if node is None:
        return None
    try:
        return subprocess.check_output([node, "--version"], text=True, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def _machine(work_directory: Path) -> dict:
    cpu = platform.processor()
    cpu_info = _optional_file("/proc/cpuinfo") or ""
    for line in cpu_info.splitlines():
        if line.startswith("model name"):
            cpu = line.partition(":")[2].strip()
            break
    meminfo = _optional_file("/proc/meminfo") or ""
    total_memory = None
    for line in meminfo.splitlines():
        if line.startswith("MemTotal:"):
            total_memory = int(line.split()[1]) * 1024
            break
    return {
        "system": platform.platform(),
        "architecture": platform.machine(),
        "processor": cpu or None,
        "logical_cpu_count": os.cpu_count(),
        "process_cpu_affinity_count": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else None,
        "host_memory_bytes": total_memory,
        "container_cpu_quota": _optional_file("/sys/fs/cgroup/cpu.max"),
        "container_memory_limit": _optional_file("/sys/fs/cgroup/memory.max"),
        "work_filesystem_free_bytes": shutil.disk_usage(work_directory).free,
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "node": _node_version(),
    }


def _import(store: Store, path: Path, expected: dict[str, int]) -> dict:
    payload = path.read_bytes()
    start = perf_counter()
    result = import_file(store, path.name, payload)
    elapsed = seconds(start)
    counts = {key: result[f"{key}_count"] for key in ("imported", "duplicate", "updated", "failed")}
    check(counts == expected and result["status"] == "complete", f"{path.name} 批次统计不符合预期：{counts}")
    return {"seconds": elapsed, "payload_bytes": len(payload), "counts": counts}


def _all_source_ids(store: Store, expected_count: int, **filters) -> set[str]:
    # API 的分页上限为 100，逐页校验，避免只比对总数或首页。
    observed = []
    for page in range(1, max(1, (expected_count + 99) // 100) + 1):
        result = store.list_notes(page=page, limit=100, **filters)
        check(result["total"] == expected_count, f"{filters} 结果总数不符合预期")
        observed.extend(row["source_id"] for row in result["items"])
    check(len(observed) == len(set(observed)) == expected_count, f"{filters} 分页结果重复或缺失")
    return set(observed)


def _checks_by_album(store: Store, note_count: int, album_count: int) -> dict:
    expected = {album(index)["source_id"]: set() for index in range(album_count)}
    multi_album = 0
    for index in range(note_count):
        groups = membership(index, album_count)
        multi_album += len(groups) > 1
        for group in groups:
            expected[album(group)["source_id"]].add(source_id(index))
    started = perf_counter()
    albums = {item["source_id"]: item for item in store.list_albums()}
    check(set(albums) == set(expected), "数据库中的专辑清单与模拟目录不一致")
    with store.connect() as database:
        links = database.execute("SELECT COUNT(*) FROM note_albums").fetchone()[0]
    check(links == sum(map(len, expected.values())), "数据库中的专辑关系总数不符")
    for code, known_sources in expected.items():
        entry = albums[code]
        check(entry["note_count"] == len(known_sources), f"{code} 专辑笔记数不准确")
        actual = _all_source_ids(store, len(known_sources), album=entry["id"])
        check(actual == known_sources, f"{code} 专辑笔记关联或筛选不准确")
    return {
        "album_count": len(albums),
        "all_album_filters_exact": True,
        "membership_edges": links,
        "notes_with_multiple_albums": multi_album,
        "all_album_checks_seconds": seconds(started),
    }


def _searches(store: Store, note_count: int) -> list[dict]:
    cases = [
        ("归档练习", "title", 7),
        ("习惯", "body", 11),
        ("模拟作者甲", "author", 13),
        ("绝无匹配词", "none", None),
    ]
    reports = []
    for term, field, step in cases:
        expected = {source_id(index) for index in range(0, note_count, step)} if step else set()
        probes = []
        for _ in range(5):
            start = perf_counter()
            first_page = store.list_notes(q=term)
            probes.append(round((perf_counter() - start) * 1000, 3))
            check(first_page["total"] == len(expected), f"{term} 首次检索总数不符")
        started = perf_counter()
        observed = _all_source_ids(store, len(expected), q=term)
        verify_time = seconds(started)
        check(observed == expected, f"{term} 搜索命中集合不准确")
        reports.append({
            "term": term,
            "field": field,
            "hits": len(observed),
            "expected_hits": len(expected),
            "exact_match": True,
            "first_page_milliseconds": probes,
            "first_page_median_milliseconds": statistics.median(probes),
            "all_pages_seconds": verify_time,
        })
    return reports


def _check_versions(store: Store, note_count: int, changed_indexes: Collection[int]) -> dict:
    with store.connect() as database:
        row_ids = dict(database.execute("SELECT source_id, id FROM notes"))
        snapshot_count = database.execute("SELECT COUNT(*) FROM note_snapshots").fetchone()[0]
    check(len(row_ids) == note_count, "重复导入或更新改变了笔记总数")
    check(snapshot_count == note_count + len(changed_indexes), "历史版本总数不准确")
    for index in changed_indexes:
        detail = store.get_note(row_ids[source_id(index)])
        expected_bodies = [recorded_body(index, updated=True), recorded_body(index)]
        check([version["body"] for version in detail["versions"]] == expected_bodies,
              f"{source_id(index)} 历史版本有缺失或展示顺序不正确")
        check(detail["body"] == expected_bodies[0], "当前正文没有指向最新内容")
    return {"notes": len(row_ids), "snapshots": snapshot_count, "all_updated_versions_exact": True}


def _fingerprints(store: Store) -> tuple[str, dict[str, str]]:
    with store.connect() as database:
        dump_hash = hashlib.sha256()
        for line in database.iterdump():
            dump_hash.update(line.encode("utf-8") + b"\n")
    fingerprints = {}
    for path in sorted(store.blobs.iterdir()):
        if path.is_file():
            with path.open("rb") as handle:
                fingerprints[path.name] = hashlib.file_digest(handle, "sha256").hexdigest()
    check(all(name == digest for name, digest in fingerprints.items()), "归档原始文件名与指纹不符")
    return dump_hash.hexdigest(), fingerprints


def _media_checks(store: Store, note_count: int) -> tuple[int, int]:
    expected = {}
    for index in range(note_count):
        filename = media_for(index)
        if filename:
            expected[source_id(index)] = filename
    with store.connect() as database:
        rows = database.execute(
            """SELECT n.source_id, a.sha256 FROM notes n
               JOIN snapshot_assets a ON a.snapshot_id=n.active_snapshot_id"""
        ).fetchall()
    actual = dict(rows)
    check(len(rows) == len(expected) and set(actual) == set(expected), "媒体与笔记关联不完整")
    for code, filename in expected.items():
        original = (MEDIA_ROOT / filename).read_bytes()
        check(store.blob_path(actual[code]).read_bytes() == original, f"{code} 媒体文件不完整")
    return len(actual), len(set(actual.values()))


def _backup_check(store: Store, root: Path, note_count: int) -> tuple[dict, int]:
    before = _fingerprints(store)
    started = perf_counter()
    archive = create_backup(store, directory=root / "backups")
    backup_seconds = seconds(started)
    try:
        started = perf_counter()
        restored = Store(restore_backup(archive, root / "restored"))
        restore_seconds = seconds(started)
        check(_fingerprints(restored) == before, "恢复后的数据库逻辑内容或原始文件字节不一致")
        check(_fingerprints(store) == before, "备份与恢复原目录时发生内容变化")
        media_links, unique_media = _media_checks(restored, note_count)
        return ({
            "export_seconds": backup_seconds,
            "restore_and_open_seconds": restore_seconds,
            "restored_database_and_blobs_exact": True,
            "source_unchanged": True,
            "restored_media_links": media_links,
            "restored_unique_media_files": unique_media,
        }, archive.stat().st_size)
    finally:
        archive.unlink(missing_ok=True)


def run_benchmark(
    note_count: int = NOTE_COUNT,
    album_count: int = ALBUM_COUNT,
    update_count: int = UPDATE_COUNT,
    work_directory: Path | None = None,
) -> dict:
    started_at = datetime.now(timezone.utc)
    started = perf_counter()
    with tempfile.TemporaryDirectory(prefix="pks-benchmark-", dir=work_directory) as temporary:
        root = Path(temporary)
        machine = _machine(root)
        source, updates = generate_dataset(root / "synthetic", note_count, album_count, update_count)
        expected_changes = update_indexes(note_count, update_count)
        store = Store(root / "active")
        first = _import(store, source, {"imported": note_count, "duplicate": 0, "updated": 0, "failed": 0})
        albums = _checks_by_album(store, note_count, album_count)
        searches = _searches(store, note_count)
        repeated = _import(store, source, {"imported": 0, "duplicate": note_count, "updated": 0, "failed": 0})
        updated = _import(store, updates, {"imported": 0, "duplicate": 0, "updated": len(expected_changes), "failed": 0})
        versions = _check_versions(store, note_count, expected_changes)
        backup, zip_bytes = _backup_check(store, root, note_count)
        storage = {
            "sqlite_bytes": sum(path.stat().st_size for path in store.root.glob("library.sqlite3*")),
            "blob_bytes": sum(path.stat().st_size for path in store.blobs.iterdir() if path.is_file()),
            "blob_count": sum(path.is_file() for path in store.blobs.iterdir()),
            "backup_zip_bytes": zip_bytes,
        }
    return {
        "started_at_utc": started_at.isoformat(timespec="seconds"),
        "finished_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "total_seconds": seconds(started),
        "machine": machine,
        "workload": {"notes": note_count, "albums": album_count, "updates": len(expected_changes)},
        "sqlite_fts5_trigram": store.fts,
        "initial_import": first,
        "albums": albums,
        "searches": searches,
        "duplicate_import": repeated,
        "updated_import": updated,
        "versions": versions,
        "storage": storage,
        "backup_restore": backup,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notes", type=int, default=NOTE_COUNT)
    parser.add_argument("--albums", type=int, default=ALBUM_COUNT)
    parser.add_argument("--updates", type=int, default=UPDATE_COUNT)
    parser.add_argument("--work-dir", type=Path, help="可选，将测试临时库放在这个已存在的目录下")
    parser.add_argument("--report", type=Path, help="可选，将结果写入尚不存在的 JSON 文件")
    args = parser.parse_args()
    try:
        if args.report and args.report.exists():
            raise FileExistsError(f"报告文件已经存在：{args.report}")
        result = run_benchmark(args.notes, args.albums, args.updates, args.work_dir)
        encoded = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.report:
            with args.report.open("x", encoding="utf-8") as handle:
                handle.write(encoded)
    except (BenchmarkError, OSError, ValueError) as error:
        parser.exit(1, f"性能验证失败。{error}\n")
    sys.stdout.write(encoded)


if __name__ == "__main__":
    main()
