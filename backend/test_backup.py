"""Regression coverage for preservation and failed restores."""

import json
import os
from pathlib import Path
import stat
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

    def test_persistent_export_keeps_old_backups_and_valid_unreferenced_blobs(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = Store(root / "original")
            original_digest = store.put_blob(b"original package")
            store.create_batch("notes.json", original_digest)
            spare_digest = store.put_blob(b"valid unfinished import")
            bad_digest = store.put_blob(b"content before disk corruption")
            store.blob_path(bad_digest).write_bytes(b"corrupt unreferenced file")
            backups = root / "backups"
            first = create_backup(store, directory=backups)
            second = create_backup(store, directory=backups)

            self.assertNotEqual(first, second)
            self.assertEqual(set(backups.iterdir()), {first, second})
            with ZipFile(first) as package:
                manifest = json.loads(package.read("manifest.json"))
                self.assertEqual(manifest["skipped_unreferenced_blobs"], [bad_digest])
                self.assertNotIn(f"blobs/{bad_digest}", package.namelist())
                self.assertEqual(package.read(f"blobs/{spare_digest}"), b"valid unfinished import")
            self.assertEqual(store.blob_path(bad_digest).read_bytes(), b"corrupt unreferenced file")

            restored = Store(restore_backup(second, root / "restored"))
            if os.name == "posix":
                for private_path in (first, restored.root, restored.db_path, restored.blob_path(original_digest)):
                    self.assertEqual(stat.S_IMODE(private_path.stat().st_mode) & 0o077, 0)

            store.blob_path(original_digest).write_bytes(b"damaged referenced original")
            with self.assertRaises(BackupError):
                create_backup(store, directory=backups)
            self.assertEqual(set(backups.iterdir()), {first, second})
            self.assertEqual(store.blob_path(original_digest).read_bytes(), b"damaged referenced original")

    def test_missing_historical_media_blocks_export_and_restore(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = Store(root / "original")
            batch_id = store.create_batch("notes.json", store.put_blob(b"historical source batch"))
            old_image = store.put_blob(b"first image revision")
            new_image = store.put_blob(b"second image revision")
            for position, digest in enumerate((old_image, new_image), start=1):
                store.save_item(
                    batch_id,
                    position,
                    {
                        "title": "模拟图片",
                        "source_id": "demo-photo",
                        "assets": [{"sha256": digest, "name": "picture.png", "mime": "image/png", "kind": "image"}],
                    },
                )
            backup = create_backup(store)
            try:
                missing = root / "missing-media.zip"
                absent = f"blobs/{old_image}"
                with ZipFile(backup) as source, ZipFile(missing, "w") as incomplete:
                    manifest = json.loads(source.read("manifest.json"))
                    del manifest["files"][absent]
                    incomplete.writestr("manifest.json", json.dumps(manifest))
                    for name in manifest["files"]:
                        incomplete.writestr(name, source.read(name))
                with self.assertRaisesRegex(BackupError, "备份缺少数据库"):
                    restore_backup(missing, root / "incomplete")
                self.assertFalse((root / "incomplete").exists())

                # Simulate a missing blob in the live library independently.
                store.blob_path(old_image).unlink()
                with self.assertRaisesRegex(BackupError, "本地归档缺少"):
                    create_backup(store)
                restored = Store(restore_backup(backup, root / "restored"))
                self.assertEqual(restored.blob_path(old_image).read_bytes(), b"first image revision")
                self.assertEqual(store.blob_path(new_image).read_bytes(), b"second image revision")
            finally:
                backup.unlink()
