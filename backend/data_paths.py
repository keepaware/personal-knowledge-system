"""Choose a private data directory while keeping existing libraries in place."""

import os
from pathlib import Path
import stat
import sys


PROJECT = Path(__file__).resolve().parent.parent
DATABASE = "library.sqlite3"


class DataDirectoryError(ValueError):
    """The selected location could hide an existing library or mix data with code."""


def default_data_directory() -> Path:
    """Return the per-user data directory for a new installation."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "PersonalKnowledgeSystem" / "data"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "PersonalKnowledgeSystem"
    configured = Path(os.environ.get("XDG_DATA_HOME", ""))
    base = configured if configured.is_absolute() else Path.home() / ".local" / "share"
    return base / "personal-knowledge-system"


def legacy_data_directory() -> Path:
    return PROJECT / "data"


def _inside_checkout(directory: Path) -> bool:
    return directory.is_relative_to(PROJECT.resolve()) or any(
        (parent / ".git").is_file() or (parent / ".git" / "HEAD").is_file()
        for parent in (directory, *directory.parents)
    )


def _check_library_layout(directory: Path) -> None:
    # Individual links/reparse points can silently redirect database or media writes.
    items = (DATABASE, f"{DATABASE}-wal", f"{DATABASE}-shm", f"{DATABASE}-journal", "blobs", "backups")
    for name in items:
        path = directory / name
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(info.st_mode) or (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise DataDirectoryError(f"资料库中的 {name} 是链接。请核对原资料位置后再启动。")
        if not (path.is_dir() if name in {"blobs", "backups"} else path.is_file()):
            raise DataDirectoryError(f"资料库中的 {name} 类型异常。请核对目录后再启动。")


def resolve_data_directory(override: Path | None = None) -> Path:
    """Use an explicit path, an existing legacy library, or the new per-user default."""
    legacy = legacy_data_directory()
    legacy_root = legacy.resolve()
    legacy_exists = (legacy / DATABASE).is_file()
    explicit = override if override is not None else os.environ.get("PKS_DATA_DIR")

    if explicit:
        selected = Path(explicit).expanduser()
        if not selected.is_absolute():
            raise DataDirectoryError("PKS_DATA_DIR 必须是绝对路径，例如 D:\\PersonalKnowledgeData。")
    elif legacy_exists:
        selected = legacy
    else:
        if legacy.exists() and (not legacy.is_dir() or any(legacy.iterdir())):
            raise DataDirectoryError(
                "旧 data 目录有文件，但找不到 library.sqlite3。"
                "请保留该目录并核对备份，或明确配置其他 PKS_DATA_DIR。"
            )
        if legacy.is_symlink() and not legacy.exists():
            raise DataDirectoryError("旧 data 目录指向的位置不可用。请检查原资料盘是否已连接。")
        selected = default_data_directory()

    directory = selected.resolve()
    old_library = directory == legacy_root and legacy_exists
    if (_inside_checkout(selected.absolute()) or _inside_checkout(directory)) and not old_library:
        raise DataDirectoryError("新资料应保存在代码仓库外。请将 PKS_DATA_DIR 指向独立目录。")
    if directory.exists() and not directory.is_dir():
        raise DataDirectoryError("资料目录路径指向文件，请选择独立目录。")
    _check_library_layout(directory)
    return directory
