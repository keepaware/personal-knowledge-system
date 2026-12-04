"""Regression coverage for preservation and failed restores."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from backend.backup import BackupError, create_backup, restore_backup
from backend.store import Store


class BackupPreservationTest(unittest.TestCase):
    def test_verified_restore_preserves_original_and_rejects_tampering(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = Store(root / "original")
            original = b'{"notes": [{"title": "synthetic note"}]}'
            digest = store.put_blob(original)
            batch_id = store.create_batch("模拟输入.json", digest)
            backup = create_backup(store)
            try:
                destination = restore_backup(backup, root / "restored")
                restored = Store(destination)
                self.assertEqual(restored.blob_path(digest).read_bytes(), original)
                self.assertEqual(restored.get_batch(batch_id)["filename"], "模拟输入.json")
                with self.assertRaises(BackupError):
                    restore_backup(backup, destination)

                damaged = root / "modified.zip"
                with ZipFile(backup) as intact, ZipFile(damaged, "w") as altered:
                    for name in intact.namelist():
                        contents = intact.read(name)
                        if name == f"blobs/{digest}":
                            contents = b"!" + contents[1:]
                        altered.writestr(name, contents)
                failed = root / "failed"
                with self.assertRaises(BackupError):
                    restore_backup(damaged, failed)
                self.assertFalse(failed.exists())
                self.assertEqual(store.blob_path(digest).read_bytes(), original)
                self.assertEqual(restored.blob_path(digest).read_bytes(), original)
            finally:
                backup.unlink()
