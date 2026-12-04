"""Safety and end-to-end checks for the click-only acceptance exercise."""

from contextlib import redirect_stdout
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from zipfile import ZipFile

from backend.backup import BackupError
from scripts import acceptance
from scripts import windows_launcher
from test_archive import run_server


class AcceptanceTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.root = Path(temporary).resolve() / "验收目录"
        self.outside = self.root.parent / "已有资料"
        self.outside.mkdir()
        self.original = self.outside / "library.sqlite3"
        self.original.write_bytes(b"existing user files must remain untouched")
        self.enterContext(patch.dict("os.environ", {"PKS_DATA_DIR": str(self.outside)}))
        self.enterContext(patch.object(windows_launcher, "PORT", 0))
        self.output = self.enterContext(redirect_stdout(io.StringIO()))

    def create_demo(self, *, load=True, backup=True):
        def simulate_launcher(directory, *, on_bound, port):
            self.assertEqual(port, 0)
            on_bound()

        with patch.object(windows_launcher, "start", side_effect=simulate_launcher):
            acceptance.start_demo(self.root)
        source = acceptance._current_session(self.root) / "demo"
        if load:
            with run_server(source) as address:
                with urlopen(Request(address + "/api/demo", data=b""), timeout=10) as response:
                    self.assertEqual(response.status, 200)
                if backup:
                    with urlopen(address + "/api/backup", timeout=10) as response:
                        self.assertEqual(response.status, 200)
        return source

    def test_three_windows_shortcuts_target_wizard_modes(self):
        names = {"开始本地验收": "demo", "恢复验收": "restore", "打开恢复测试库": "open"}
        for name, mode in names.items():
            path = windows_launcher.PROJECT / (name + ".bat")
            self.assertIn(f'call "%~dp0scripts\\windows_entry.bat" {mode}\r\n'.encode(), path.read_bytes())

    @unittest.skipUnless(os.name == "nt", "Windows CMD is required")
    def test_windows_batch_restores_demo_without_user_input(self):
        windows_temp = self.root.parent
        with patch.object(acceptance.tempfile, "gettempdir", return_value=str(windows_temp)):
            self.root = acceptance.acceptance_root()
        self.create_demo()
        environment = {**os.environ, "TEMP": str(windows_temp), "TMP": str(windows_temp),
                       "PKS_NONINTERACTIVE": "1"}
        result = subprocess.run(
            [environment.get("ComSpec", "cmd.exe"), "/d", "/c", "恢复验收.bat"],
            env=environment, cwd=windows_launcher.PROJECT, capture_output=True,
            encoding="utf-8", errors="replace", timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("恢复验收通过", result.stdout)
        self.assertEqual(self.original.read_bytes(), b"existing user files must remain untouched")

    def test_recovers_real_demo_export_and_preserves_source_and_existing_data(self):
        source = self.create_demo()
        before = acceptance._database_files(source)
        result = acceptance.recover(self.root)
        self.assertNotEqual(result, source)
        checks = acceptance._inspect(result)
        self.assertEqual((checks.note_count, checks.album_count, len(checks.files)), (4, 3, 5))
        self.assertEqual(acceptance._database_files(source), before)
        self.assertEqual(self.original.read_bytes(), b"existing user files must remain untouched")
        self.assertIn("恢复验收通过", self.output.getvalue())
        with patch.object(windows_launcher, "start") as start:
            acceptance.open_restored(self.root)
            start.assert_called_once_with(result, port=0)
        # A second recovery keeps the first copy and opens only the new verified copy.
        newer = acceptance.recover(self.root)
        self.assertNotEqual(newer, result)
        self.assertTrue(result.is_dir())
        with run_server(newer) as address:
            with urlopen(address + "/api/notes?q=%E4%B9%A0%E6%83%AF", timeout=10) as response:
                self.assertIn("把习惯".encode(), response.read())

    def test_missing_backup_and_unverified_open_are_rejected(self):
        with self.assertRaisesRegex(acceptance.AcceptanceError, "没有找到本轮演示库"):
            acceptance.recover(self.root)
        self.create_demo(backup=False)
        with self.assertRaisesRegex(acceptance.AcceptanceError, "没有找到本轮备份"):
            acceptance.recover(self.root)
        with patch.object(windows_launcher, "start") as start:
            with self.assertRaisesRegex(acceptance.AcceptanceError, "没有可打开"):
                acceptance.open_restored(self.root)
            start.assert_not_called()

    def test_recovery_waits_for_the_demo_service_to_stop(self):
        source = self.create_demo()
        with acceptance._session_lock(source.parent):
            with self.assertRaisesRegex(acceptance.AcceptanceError, "本轮验收正在运行"):
                acceptance.recover(self.root)
            self.assertFalse((source.parent / "verified.txt").exists())
        self.assertTrue(acceptance.recover(self.root).is_dir())

    def test_bad_newest_backup_revokes_opening_old_result(self):
        source = self.create_demo()
        good_copy = acceptance.recover(self.root)
        previous = acceptance._latest_backup(source)
        damaged = previous.with_name("knowledge-backup-z.zip")
        damaged.write_bytes(b"invalid ZIP")
        # Make sure the bad archive is selected even on a coarse timestamp filesystem.
        with patch.object(acceptance, "_latest_backup", return_value=damaged):
            with self.assertRaises(BackupError):
                acceptance.recover(self.root)
        self.assertTrue(good_copy.is_dir())
        with patch.object(windows_launcher, "start") as start:
            with self.assertRaisesRegex(acceptance.AcceptanceError, "没有可打开"):
                acceptance.open_restored(self.root)
            start.assert_not_called()

    def test_restored_output_with_different_data_stays_unverified(self):
        source = self.create_demo()
        # The archive is internally valid, but leaving a new batch after export
        # makes it stale relative to the current demo library.
        with run_server(source) as address:
            with urlopen(Request(address + "/api/demo", data=b""), timeout=10):
                pass
        with self.assertRaisesRegex(acceptance.AcceptanceError, "备份与演示原库不一致"):
            acceptance.recover(self.root)
        self.assertFalse((source.parent / "verified.txt").exists())

    def test_tampered_media_prevents_opening_and_invalid_pointer_stays_inside_session(self):
        self.create_demo()
        restored = acceptance.recover(self.root)
        with ZipFile(acceptance._latest_backup(acceptance._current_session(self.root) / "demo")) as archive:
            archived_files = [name for name in archive.namelist() if name.startswith("blobs/")]
        (restored / archived_files[0]).write_bytes(b"bad media or raw source")
        with patch.object(windows_launcher, "start") as start:
            with self.assertRaisesRegex(acceptance.AcceptanceError, "文件存在缺失或校验错误"):
                acceptance.open_restored(self.root)
            (restored.parent / "verified.txt").write_text("../../existing", encoding="ascii")
            with self.assertRaisesRegex(acceptance.AcceptanceError, "没有可打开"):
                acceptance.open_restored(self.root)
            start.assert_not_called()
