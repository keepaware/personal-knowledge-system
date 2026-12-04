"""Local archive end-to-end tests against the real HTTP and SQLite interfaces."""

from contextlib import contextmanager
import io
import json
from pathlib import Path
import socket
import tempfile
import threading
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import zipfile

import uvicorn

from backend.app import create_app
from backend.backup import BackupError, restore_backup
from backend.store import Store


@contextmanager
def run_server(directory):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        address = f"http://127.0.0.1:{listener.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(create_app(directory), log_level="error"))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            deadline = time.monotonic() + 5
            while not server.started and time.monotonic() < deadline and worker.is_alive():
                time.sleep(0.01)
            if not server.started:
                raise RuntimeError("Local app did not start")
            yield address
        finally:
            server.should_exit = True
            worker.join(timeout=5)


def make_note(source_id, **fields):
    return {
        "title": "读书习惯",
        "body": "每周复盘一次。",
        "author": "模拟作者",
        "platform": "test",
        "source_id": source_id,
        "source_url": f"https://example.invalid/notes/{source_id}",
        "kind": "text",
        "albums": ["阅读"],
        **fields,
    }


class ArchiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.library = cls.root / "library"
        cls.live_server = run_server(cls.library)
        cls.address = cls.live_server.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.live_server.__exit__(None, None, None)
        cls.temporary.cleanup()

    def request(self, path, data=None, headers=None, as_json=True):
        with urlopen(Request(self.address + path, data=data, headers=headers or {}), timeout=6) as response:
            return json.load(response) if as_json else response.read()

    def upload(self, filename, data):
        return self.request(
            "/api/import?" + urlencode({"filename": filename}),
            data=data,
            headers={"Content-Type": "application/octet-stream", "Origin": self.address},
        )

    def json_upload(self, filename, records):
        return self.upload(filename, json.dumps(records, ensure_ascii=False).encode())

    def test_demo_media_and_repeat(self):
        batch = self.request("/api/demo", data=b"")
        self.assertEqual(batch["expected_count"], 4)
        listing = self.request("/api/notes?" + urlencode({"q": "习惯放"}))
        self.assertEqual(listing["total"], 1)
        note = self.request(f"/api/notes/{listing['items'][0]['id']}")
        self.assertEqual(len(note["albums"]), 2)
        digest = note["assets"][0]["sha256"]
        original = self.request(f"/api/assets/{digest}", as_json=False)
        self.assertTrue(original.startswith(b"\xff\xd8"))
        repeat = self.request("/api/demo", data=b"")
        self.assertEqual(repeat["duplicate_count"], 4)
        self.assertEqual(self.request(f"/api/assets/{digest}", as_json=False), original)

    def test_csv_and_markdown_import(self):
        csv_data = "title,body,platform,source_id,albums\n专属表格笔记,中文说明,test,csv,阅读|写作\n"
        markdown_data = (
            '---\n{"title":"专属手记笔记","platform":"test","source_id":"md"}\n---\n'
            "手记里的原始正文。\n"
        )
        self.assertEqual(self.upload("列表.csv", csv_data.encode())["imported_count"], 1)
        self.assertEqual(self.upload("手记.md", markdown_data.encode())["imported_count"], 1)
        for title in ("专属表格", "专属手记"):
            self.assertEqual(self.request("/api/notes?" + urlencode({"q": title}))["total"], 1)

    def test_new_versions_and_original_namespaces(self):
        first = make_note("version-1", title="版本验证", body="短正文两字")
        second = make_note("version-1", title="版本验证", body="修订后的正文", albums=["复盘"])
        different = make_note("version-2", title="版本验证", body="修订后的正文")
        self.assertEqual(self.json_upload("旧版本.json", [first])["imported_count"], 1)
        self.json_upload("新版本.json", [second, different])
        both = self.request("/api/notes?" + urlencode({"q": "版本验证"}))
        self.assertEqual(both["total"], 2)
        identifier = next(note["id"] for note in both["items"] if note["source_id"] == "version-1")
        note = self.request(f"/api/notes/{identifier}")
        self.assertEqual({album["name"] for album in note["albums"]}, {"阅读", "复盘"})
        self.assertIn("短正文两字", {version["body"] for version in note["versions"]})
        self.assertIn("修订后的正文", {version["body"] for version in note["versions"]})

    def test_failed_rows_can_retry_and_keep_success(self):
        batch = self.json_upload(
            "有错误的样本.json", [make_note("retry-1"), {"title": {"bad": "not text"}}]
        )
        self.assertEqual(batch["imported_count"], 1)
        self.assertEqual(batch["failed_count"], 1)
        retry = self.request(f"/api/batches/{batch['id']}/resume", data=b"")
        self.assertEqual(retry["imported_count"], 1)
        self.assertEqual(retry["failed_count"], 1)

    def test_resume_from_saved_checkpoint(self):
        store = Store(self.library)
        notes = [make_note("resume-first"), make_note("resume-second")]
        payload = json.dumps(notes, ensure_ascii=False).encode()
        digest = store.put_blob(payload)
        batch_id = store.create_batch("中断的批次.json", digest)
        store.start_batch(batch_id, len(notes))
        store.save_item(batch_id, 1, notes[0])
        first = store.get_batch(batch_id)["items"][0]["snapshot_id"]

        resumed = self.request(f"/api/batches/{batch_id}/resume", data=b"")

        self.assertEqual(resumed["status"], "complete")
        self.assertEqual(resumed["imported_count"], 2)
        self.assertEqual(resumed["items"][0]["snapshot_id"], first)
        self.assertEqual(store.blob_path(digest).read_bytes(), payload)

    def test_zip_path_and_browser_origin(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as archive:
            archive.writestr("notes.json", "[]")
            archive.writestr("../escape.txt", "should not be written")
        self.assertEqual(self.upload("异常.zip", data.getvalue())["status"], "failed")
        self.assertFalse((self.root / "escape.txt").exists())
        with self.assertRaises(HTTPError) as failure:
            self.request("/api/demo", data=b"", headers={"Origin": "https://example.invalid"})
        self.assertEqual(failure.exception.code, 403)

    def test_backup_restores_consistent_library_without_touching_original(self):
        self.request("/api/demo", data=b"")
        before = self.request("/api/stats")
        archive = self.root / "export.zip"
        downloaded = self.request("/api/backup", as_json=False)
        archive.write_bytes(downloaded)
        backups = list((self.library / "backups").glob("*.zip"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_bytes(), downloaded)
        restored = self.root / "restored"
        restore_backup(archive, restored)
        self.assertEqual(Store(restored).stats(), before)
        self.assertEqual(self.request("/api/stats"), before)
        files_before = {path.name for path in (self.library / "blobs").iterdir()}
        files_restored = {path.name for path in (restored / "blobs").iterdir()}
        self.assertTrue(files_before)
        self.assertEqual(files_before, files_restored)
        with self.assertRaises(BackupError):
            restore_backup(archive, self.library)
