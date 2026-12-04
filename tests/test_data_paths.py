from pathlib import Path
import os
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from backend import data_paths
from backend.store import Store


class DataPathTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.checkout = self.root / "project"
        self.checkout.mkdir()
        (self.checkout / ".git").mkdir()
        (self.checkout / ".git" / "HEAD").write_text("ref: refs/heads/main", encoding="utf-8")
        self.external = self.root / "outside"
        self.legacy = self.checkout / "data"
        self.enterContext(patch.object(data_paths, "PROJECT", self.checkout))
        self.enterContext(patch.object(data_paths, "default_data_directory", return_value=self.external))
        self.enterContext(patch.dict(os.environ, {"PKS_DATA_DIR": ""}))

    def test_fresh_install_selects_external_directory_without_touching_checkout(self):
        self.assertEqual(data_paths.resolve_data_directory(), self.external)
        self.assertFalse(self.legacy.exists())
        self.assertFalse(self.external.exists())

    def test_existing_library_keeps_legacy_location_when_both_libraries_exist(self):
        old = Store(self.legacy)
        separate = Store(self.external)
        marker = b"original legacy package"
        digest = old.put_blob(marker)
        old.create_batch("mock.json", digest)
        before = old.db_path.read_bytes()
        self.assertEqual(data_paths.resolve_data_directory(), self.legacy)
        self.assertEqual(data_paths.resolve_data_directory(self.external), self.external)
        self.assertEqual(old.db_path.read_bytes(), before)
        self.assertEqual(old.blob_path(digest).read_bytes(), marker)
        self.assertEqual(separate.stats()["batches"], 0)

    def test_nonempty_legacy_location_without_database_requires_user_choice(self):
        self.legacy.mkdir()
        source = self.legacy / "original.zip"
        source.write_bytes(b"keep")
        with self.assertRaisesRegex(data_paths.DataDirectoryError, "找不到 library.sqlite3"):
            data_paths.resolve_data_directory()
        self.assertEqual(source.read_bytes(), b"keep")
        self.assertEqual(data_paths.resolve_data_directory(self.external), self.external)

    def test_rejects_relative_and_new_paths_inside_any_checkout(self):
        for invalid in (
            Path("relative"),
            self.checkout / "not-a-legacy-library",
            self.legacy,
        ):
            with self.subTest(path=invalid), self.assertRaises(data_paths.DataDirectoryError):
                data_paths.resolve_data_directory(invalid)

        other = self.root / "other-checkout"
        other.mkdir()
        (other / ".git").write_text("gitdir: external", encoding="utf-8")
        with self.assertRaisesRegex(data_paths.DataDirectoryError, "独立目录"):
            data_paths.resolve_data_directory(other / "data")

    def test_explicit_environment_path_is_used(self):
        with patch.dict(os.environ, {"PKS_DATA_DIR": str(self.external)}):
            self.assertEqual(data_paths.resolve_data_directory(), self.external)

    def test_unrecognized_sqlite_file_is_not_initialized_as_a_library(self):
        self.external.mkdir()
        database = self.external / "library.sqlite3"
        with closing(sqlite3.connect(database)) as connection:
            connection.execute("CREATE TABLE existing_records(name TEXT)")
            connection.execute("INSERT INTO existing_records VALUES ('original')")
            connection.commit()
        before = database.read_bytes()
        with self.assertRaisesRegex(ValueError, "无法识别"):
            Store(data_paths.resolve_data_directory(self.external))
        self.assertEqual(database.read_bytes(), before)
        self.assertFalse((self.external / "blobs").exists())
        with closing(sqlite3.connect(database)) as connection:
            connection.execute("PRAGMA user_version = 1")
        before = database.read_bytes()
        with self.assertRaisesRegex(ValueError, "缺少必要的表"):
            Store(data_paths.resolve_data_directory(self.external))
        self.assertEqual(database.read_bytes(), before)

    def test_linked_archive_component_is_rejected(self):
        self.external.mkdir()
        target = self.checkout / "target"
        target.mkdir()
        try:
            (self.external / "blobs").symlink_to(target, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"Test process cannot create symbolic links: {exc}")
        with self.assertRaisesRegex(data_paths.DataDirectoryError, "链接"):
            data_paths.resolve_data_directory(self.external)
        self.assertEqual(list(target.iterdir()), [])

    def test_windows_default_uses_local_app_data(self):
        with (
            patch.object(data_paths.sys, "platform", "win32"),
            patch.dict(os.environ, {"LOCALAPPDATA": str(self.root)}),
        ):
            # Bypass the mocked default while keeping the actual platform branch under test.
            self.assertEqual(
                real_default_data_directory(),
                self.root / "PersonalKnowledgeSystem" / "data",
            )


real_default_data_directory = data_paths.default_data_directory


@unittest.skipUnless(shutil.which("git"), "Git is required to check ignore rules")
class IgnoreRuleTests(unittest.TestCase):
    def test_private_files_are_ignored_and_synthetic_fixtures_available(self):
        checkout = Path(__file__).resolve().parent.parent
        private = [
            "data/library.sqlite3",
            "data/blobs/raw",
            "library.sqlite3-wal",
            "personal-backup.zip",
            "video.mp4",
            "raw-image.jpg",
            "imports/batch.json",
            "backups/latest.zip",
            ".env.production",
            "cookies.json",
            "storage-state-private.json",
            "service.key",
        ]
        not_ignored = [
            "fixtures/demo/media/attention.jpg",
            "fixtures/demo/media/reflection.mp4",
            "frontend/package-lock.json",
            "examples/.env.example",
        ]
        for path, expected in [(path, 0) for path in private] + [(path, 1) for path in not_ignored]:
            with self.subTest(path=path):
                result = subprocess.run(
                    ["git", "check-ignore", "--no-index", "--quiet", "--", path],
                    cwd=checkout, check=False,
                )
                self.assertEqual(result.returncode, expected)
