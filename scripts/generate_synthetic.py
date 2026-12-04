"""生成不含任何用户数据的知识库性能测试样本。"""

import argparse
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


NOTE_COUNT = 15_000
ALBUM_COUNT = 300
UPDATE_COUNT = 100
PLATFORM = "local-benchmark"
MEDIA_ROOT = Path(__file__).resolve().parents[1] / "fixtures" / "demo" / "media"
MEDIA_FILES = ("ritual.jpg", "reflection.mp4")


def album(index: int) -> dict[str, str]:
    return {"source_id": f"album-{index:03d}", "name": f"模拟专辑 {index + 1:03d}"}


def membership(index: int, album_count: int) -> list[int]:
    primary = index % album_count
    groups = [primary]
    if index % 5 == 0:
        extra = (primary + 1 + index // album_count) % album_count
        if extra != primary:
            groups.append(extra)
    return groups


def source_id(index: int) -> str:
    return f"synthetic-{index + 1:05d}"


def media_for(index: int) -> str | None:
    if index % 733 == 0:
        return MEDIA_FILES[0]
    if index % 983 == 1:
        return MEDIA_FILES[1]
    return None


def recorded_body(index: int, *, updated: bool = False) -> str:
    practice = "晨读习惯" if index % 11 == 0 else "午间记录"
    text = (
        f"这是第 {index + 1:05d} 篇测试笔记。围绕{practice}，先记录一个具体做法，"
        "再在每周结束时回顾。检查当时的环境、行动难度和结果。"
    )
    return text + " 后续补充：增加一个对照步骤。" if updated else text


def note(index: int, album_count: int, *, updated: bool = False) -> dict:
    subject = "归档练习" if index % 7 == 0 else "阅读笔记"
    author = "模拟作者甲" if index % 13 == 0 else "模拟作者乙"
    entry = {
        "source_id": source_id(index),
        "source_url": f"https://example.invalid/{source_id(index)}",
        "title": f"{subject} {index + 1:05d}",
        "author": author,
        "body": recorded_body(index, updated=updated),
        "albums": [album(group) for group in membership(index, album_count)],
        "kind": "text",
        "status": "complete",
        "metadata": {"keywords": [subject, "学习方法", "测试样本"]},
    }
    media = media_for(index)
    if media:
        kind = "image" if media.endswith(".jpg") else "video"
        entry["kind"] = kind
        entry["assets"] = [{"path": f"media/{media}", "kind": kind}]
        if kind == "video":
            entry["transcript"] = "00:00–00:02 模拟转录，用于校验备份中的视频关联。"
    return entry


def update_indexes(note_count: int, update_count: int) -> list[int]:
    # 更新纯文字条目，避免重复携带原本无变化的附件。
    return [index for index in range(note_count) if media_for(index) is None][:update_count]


def _encode(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def generate_dataset(
    destination: Path,
    note_count: int = NOTE_COUNT,
    album_count: int = ALBUM_COUNT,
    update_count: int = UPDATE_COUNT,
) -> tuple[Path, Path]:
    if not 1 <= note_count <= 50_000 or not 1 <= album_count <= 3_000 or update_count < 0:
        raise ValueError("笔记数须为 1–50,000，专辑数须为 1–3,000，更新数不能为负数。")
    destination.mkdir()
    records = [note(index, album_count) for index in range(note_count)]
    package_path = destination / "notes.zip"
    with ZipFile(package_path, "x", compression=ZIP_DEFLATED) as package:
        # writestr accepts names directly and stamps the current time by default.
        # Use an explicit ZIP record to make repeated generation byte-for-byte stable.
        manifest = {"platform": PLATFORM, "albums": [album(i) for i in range(album_count)], "notes": records}
        package.writestr(ZipInfo("notes.json"), _encode(manifest), compress_type=ZIP_DEFLATED)
        used_media = {filename for index in range(note_count) if (filename := media_for(index))}
        for filename in sorted(used_media):
            package.writestr(
                ZipInfo(f"media/{filename}"),
                (MEDIA_ROOT / filename).read_bytes(),
                compress_type=ZIP_DEFLATED,
            )

    updates_path = destination / "updates.json"
    with updates_path.open("xb") as output:
        updates = [note(index, album_count, updated=True) for index in update_indexes(note_count, update_count)]
        output.write(_encode({"platform": PLATFORM, "notes": updates}))
    return package_path, updates_path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="尚不存在的新目录")
    parser.add_argument("--notes", type=int, default=NOTE_COUNT, help="模拟笔记数，默认 15,000")
    parser.add_argument("--albums", type=int, default=ALBUM_COUNT, help="模拟专辑数，默认 300")
    parser.add_argument("--updates", type=int, default=UPDATE_COUNT, help="更新纯文字笔记的上限，默认 100")
    args = parser.parse_args()
    try:
        original, updates = generate_dataset(args.directory, args.notes, args.albums, args.updates)
    except (OSError, ValueError) as error:
        parser.exit(1, f"生成失败。{error}\n")
    print(f"已生成 {original} 和 {updates}。重复测试可再次导入同一个 notes.zip。")


if __name__ == "__main__":
    main()
