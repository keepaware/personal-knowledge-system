"""Local, append-only raw archive and its SQLite index."""

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from pathlib import Path

_SCHEMA = Path(__file__).with_name("schema.sql")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
_STATUS_RANK = {"unavailable": 0, "partial": 1, "complete": 2}
_BATCH_SELECT = """
SELECT b.*,
    COALESCE(t.imported_count, 0) AS imported_count,
    COALESCE(t.updated_count, 0) AS updated_count,
    COALESCE(t.duplicate_count, 0) AS duplicate_count,
    COALESCE(t.failed_count, 0) AS failed_count
FROM import_batches b
LEFT JOIN (
    SELECT batch_id,
        SUM(outcome = 'imported') AS imported_count,
        SUM(outcome = 'updated') AS updated_count,
        SUM(outcome = 'duplicate') AS duplicate_count,
        SUM(outcome = 'failed') AS failed_count
    FROM import_items GROUP BY batch_id
) t ON t.batch_id = b.id
"""


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def _sha256_file(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


class Store:
    def __init__(self, root):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.db_path = self.root / "library.sqlite3"
        self.blobs = self.root / "blobs"
        self.fts = False
        with self.connect() as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, 1):
                raise ValueError(f"不支持的资料库版本：{version}")
            if version == 0:
                if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is not None:
                    raise ValueError("此目录已有无法识别的 SQLite 数据库，请选择其他目录。")
                db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA.read_text(encoding="utf-8") + "\nCOMMIT;")
            elif db.execute(
                """SELECT COUNT(*) FROM sqlite_master WHERE type='table'
                   AND name IN ('notes', 'note_snapshots', 'import_batches', 'snapshot_assets')"""
            ).fetchone()[0] != 4:
                raise ValueError("资料库缺少必要的表。请保留当前文件，并检查备份。")
            self._setup_search(db)
        self.blobs.mkdir(mode=0o700, exist_ok=True)

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.db_path, timeout=20.0)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys = ON")
            with db:
                yield db

    def _setup_search(self, db):
        exists = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'notes_fts'"
        ).fetchone()
        try:
            db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS notes_fts "
                "USING fts5(title, body, author, tokenize='trigram')"
            )
        except sqlite3.OperationalError as error:
            if "no such module" in str(error) or "no such tokenizer" in str(error):
                return
            raise
        self.fts = True
        if not exists:
            db.execute(
                """INSERT OR IGNORE INTO notes_fts(rowid, title, body, author)
                   SELECT n.id, s.title, s.body, s.author FROM notes n
                   JOIN note_snapshots s ON s.id = n.active_snapshot_id"""
            )

    def blob_path(self, sha256):
        if not isinstance(sha256, str) or _DIGEST.fullmatch(sha256) is None:
            raise ValueError("无效的归档文件编号")
        return self.blobs / sha256

    def put_blob(self, data):
        sha256 = hashlib.sha256(data).hexdigest()
        target = self.blob_path(sha256)
        if target.is_file():
            self._check_blob(target, sha256)
            return sha256
        with tempfile.NamedTemporaryFile(dir=self.blobs, prefix=".pending-", delete=False) as handle:
            staging = Path(handle.name)
        try:
            with staging.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.link(staging, target)
            except FileExistsError:
                self._check_blob(target, sha256)
            if os.name == "posix":
                directory = os.open(self.blobs, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
        finally:
            staging.unlink(missing_ok=True)
        return sha256

    @staticmethod
    def _check_blob(path, sha256):
        if path.is_symlink() or not path.is_file() or _sha256_file(path) != sha256:
            raise IOError(f"归档文件校验失败：{sha256}")

    def create_batch(self, filename, blob_sha256):
        self._check_blob(self.blob_path(blob_sha256), blob_sha256)
        with self.connect() as db:
            cursor = db.execute(
                "INSERT INTO import_batches(filename, blob_sha256) VALUES (?, ?)",
                (filename, blob_sha256),
            )
            return cursor.lastrowid

    def start_batch(self, batch_id, expected_count):
        with self.connect() as db:
            db.execute(
                f"""UPDATE import_batches SET status='running', expected_count=?, error=NULL,
                       updated_at={_NOW} WHERE id=?""",
                (expected_count, batch_id),
            )

    def finish_batch(self, batch_id, expected_count, error=None):
        with self.connect() as db:
            batch = db.execute(_BATCH_SELECT + " WHERE b.id=?", (batch_id,)).fetchone()
            if batch is None:
                raise ValueError("导入批次不存在")
            succeeded = batch["imported_count"] + batch["updated_count"] + batch["duplicate_count"]
            if succeeded == expected_count and error is None:
                status = "complete"
            elif succeeded:
                status = "partial"
            else:
                status = "failed"
            db.execute(
                f"""UPDATE import_batches SET status=?, expected_count=?, error=?,
                       updated_at={_NOW} WHERE id=?""",
                (status, expected_count, error, batch_id),
            )
        return self.get_batch(batch_id)

    def get_batch(self, batch_id):
        with self.connect() as db:
            db.execute("BEGIN")
            batch = db.execute(_BATCH_SELECT + " WHERE b.id=?", (batch_id,)).fetchone()
            if batch is None:
                return None
            items = db.execute(
                """SELECT position, note_id, snapshot_id, outcome, error
                   FROM import_items WHERE batch_id=? ORDER BY position""",
                (batch_id,),
            )
            return dict(batch, items=[dict(item) for item in items])

    def list_batches(self):
        with self.connect() as db:
            return [dict(row) for row in db.execute(_BATCH_SELECT + " ORDER BY b.id DESC")]

    def batch_completed_positions(self, batch_id):
        with self.connect() as db:
            return {
                row["position"]
                for row in db.execute(
                    "SELECT position FROM import_items WHERE batch_id=? AND outcome!='failed'",
                    (batch_id,),
                )
            }

    @staticmethod
    def _save_album(db, platform, album):
        if isinstance(album, str):
            name, source_id = album, None
        else:
            name, source_id = album["name"], album.get("source_id") or None
        identity = f"id:{source_id}" if source_id is not None else f"name:{name}"
        row = db.execute(
            """INSERT INTO albums(platform, identity, source_id, name) VALUES (?, ?, ?, ?)
               ON CONFLICT(platform, identity) DO UPDATE SET name=excluded.name
               RETURNING id""",
            (platform, identity, source_id, name),
        ).fetchone()
        return row["id"], name

    def save_albums(self, platform, albums):
        with self.connect() as db:
            for album in albums:
                self._save_album(db, platform, album)

    def save_item(self, batch_id, position, record, error=None):
        with self.connect() as db:
            # The note, snapshot and checkpoint are one write; retries never strand half a row.
            db.execute("BEGIN IMMEDIATE")
            saved = db.execute(
                "SELECT outcome FROM import_items WHERE batch_id=? AND position=?",
                (batch_id, position),
            ).fetchone()
            if saved is not None and saved["outcome"] != "failed":
                return saved["outcome"]
            if error is None:
                note_id, snapshot_id, outcome = self._save_note(db, record)
            else:
                note_id, snapshot_id, outcome = None, None, "failed"
            db.execute(
                """INSERT INTO import_items(batch_id, position, note_id, snapshot_id, outcome, error)
                   VALUES (?, ?, ?, ?, ?, ?)
                   ON CONFLICT(batch_id, position) DO UPDATE SET
                     note_id=excluded.note_id, snapshot_id=excluded.snapshot_id,
                     outcome=excluded.outcome, error=excluded.error""",
                (batch_id, position, note_id, snapshot_id, outcome, error),
            )
            return outcome

    @staticmethod
    def _resolve_note(db, platform, source_id, url, digest):
        if source_id is not None:
            note = db.execute(
                "SELECT id, source_id FROM notes WHERE platform=? AND source_id=?",
                (platform, source_id),
            ).fetchone()
            if note is not None:
                return note
        if url:
            candidates = db.execute(
                """SELECT n.id, n.source_id FROM note_urls u JOIN notes n ON n.id=u.note_id
                   WHERE u.platform=? AND u.url=? LIMIT 2""",
                (platform, url),
            ).fetchall()
            if len(candidates) == 1 and (source_id is None or candidates[0]["source_id"] is None):
                return candidates[0]
        if source_id is None:
            return db.execute(
                "SELECT id, source_id FROM notes WHERE platform=? AND fallback_key=?",
                (platform, digest),
            ).fetchone()
        return None

    def _save_note(self, db, record):
        platform = record.get("platform") or "local"
        source_id = record.get("source_id")
        source_id = str(source_id) if source_id is not None and source_id != "" else None
        url = record.get("source_url") or ""
        kind = record.get("kind") or "text"
        status = record.get("status") or "partial"
        title = record.get("title") or ""
        body = record.get("body") or ""
        author = record.get("author") or ""
        status_reason = record.get("status_reason") or ""
        albums_known = bool(record.get("albums_known", "albums" in record))
        metadata = _json(record.get("metadata") or {})
        digest = hashlib.sha256(_json(record).encode("utf-8")).hexdigest()
        note = self._resolve_note(db, platform, source_id, url, digest)
        if note is None:
            note_id = db.execute(
                "INSERT INTO notes(platform, source_id, fallback_key) VALUES (?, ?, ?)",
                (platform, source_id, digest if source_id is None else None),
            ).lastrowid
            outcome = "imported"
        else:
            note_id = note["id"]
            outcome = "updated"
            if source_id is not None and note["source_id"] is None:
                db.execute("UPDATE notes SET source_id=? WHERE id=?", (source_id, note_id))
        if url:
            db.execute(
                "INSERT OR IGNORE INTO note_urls(note_id, platform, url) VALUES (?, ?, ?)",
                (note_id, platform, url),
            )

        earlier = db.execute(
            "SELECT id FROM note_snapshots WHERE note_id=? AND digest=?", (note_id, digest)
        ).fetchone()
        if earlier is not None:
            return note_id, earlier["id"], "duplicate"

        snapshot_id = db.execute(
            """INSERT INTO note_snapshots
                 (note_id, digest, title, body, author, source_url, kind, status,
                  status_reason, albums_known, metadata)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (note_id, digest, title, body, author, url, kind, status, status_reason, albums_known, metadata),
        ).lastrowid
        self._save_snapshot_links(db, note_id, snapshot_id, platform, record)
        active = db.execute(
            """SELECT s.status FROM notes n JOIN note_snapshots s ON s.id=n.active_snapshot_id
               WHERE n.id=?""",
            (note_id,),
        ).fetchone()
        if active is None or _STATUS_RANK[status] >= _STATUS_RANK[active["status"]]:
            db.execute(f"UPDATE notes SET active_snapshot_id=?, updated_at={_NOW} WHERE id=?", (snapshot_id, note_id))
            if self.fts:
                db.execute("DELETE FROM notes_fts WHERE rowid=?", (note_id,))
                db.execute(
                    "INSERT INTO notes_fts(rowid, title, body, author) VALUES (?, ?, ?, ?)",
                    (note_id, title, body, author),
                )
        else:
            db.execute(f"UPDATE notes SET updated_at={_NOW} WHERE id=?", (note_id,))
        return note_id, snapshot_id, outcome

    def _save_snapshot_links(self, db, note_id, snapshot_id, platform, record):
        for album in record.get("albums") or ():
            album_id, name = self._save_album(db, platform, album)
            db.execute(
                "INSERT OR IGNORE INTO snapshot_albums(snapshot_id, album_id, name) VALUES (?, ?, ?)",
                (snapshot_id, album_id, name),
            )
            db.execute("INSERT OR IGNORE INTO note_albums VALUES (?, ?)", (note_id, album_id))
        for position, asset in enumerate(record.get("assets") or (), start=1):
            sha256 = asset["sha256"]
            self._check_blob(self.blob_path(sha256), sha256)
            db.execute(
                """INSERT INTO snapshot_assets(snapshot_id, position, sha256, name, mime, kind, source_url)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (snapshot_id, position, sha256, asset["name"], asset["mime"], asset["kind"], asset.get("source_url") or ""),
            )

    def list_albums(self):
        with self.connect() as db:
            return [
                dict(row)
                for row in db.execute(
                    """SELECT a.id, a.name, a.platform, a.source_id, COUNT(n.album_id) AS note_count
                       FROM albums a LEFT JOIN note_albums n ON n.album_id=a.id
                       GROUP BY a.id ORDER BY a.name COLLATE NOCASE, a.id"""
                )
            ]

    def stats(self):
        with self.connect() as db:
            return dict(
                db.execute(
                    """SELECT
                       (SELECT COUNT(*) FROM notes) AS notes,
                       (SELECT COUNT(*) FROM albums) AS albums,
                       (SELECT COUNT(*) FROM import_batches) AS batches,
                       (SELECT COUNT(*) FROM notes n JOIN note_snapshots s ON s.id=n.active_snapshot_id
                           WHERE s.status='complete') AS complete,
                       (SELECT COUNT(*) FROM notes n JOIN note_snapshots s ON s.id=n.active_snapshot_id
                           WHERE s.status='partial') AS partial,
                       (SELECT COUNT(*) FROM notes n JOIN note_snapshots s ON s.id=n.active_snapshot_id
                           WHERE s.status='unavailable') AS unavailable"""
                ).fetchone()
            )

    @staticmethod
    def _asset_list(db, snapshot_id):
        return [
            dict(row)
            for row in db.execute(
                """SELECT sha256, name, mime, kind, source_url FROM snapshot_assets
                   WHERE snapshot_id=? ORDER BY position""",
                (snapshot_id,),
            )
        ]

    def get_asset(self, sha256):
        self.blob_path(sha256)
        with self.connect() as db:
            row = db.execute(
                """SELECT sha256, name, mime, kind, source_url FROM snapshot_assets
                   WHERE sha256=? ORDER BY snapshot_id, position LIMIT 1""",
                (sha256,),
            ).fetchone()
            return dict(row) if row is not None else None

    @staticmethod
    def _albums_for_note(db, note_id):
        return [
            dict(row)
            for row in db.execute(
                """SELECT a.id, a.name, a.source_id FROM note_albums n
                   JOIN albums a ON a.id=n.album_id WHERE n.note_id=?
                   ORDER BY a.name COLLATE NOCASE, a.id""",
                (note_id,),
            )
        ]

    def _format_note(self, db, row):
        note = dict(row)
        note["metadata"] = json.loads(note["metadata"])
        note["albums"] = self._albums_for_note(db, note["id"])
        note["albums_known"] = bool(note["albums_known"] or note["albums"])
        note["assets"] = self._asset_list(db, note["snapshot_id"])
        note["asset_count"] = len(note["assets"])
        note["cover_asset"] = next(
            (asset for asset in note["assets"] if asset["kind"] == "image"), None
        )
        return note

    def list_notes(self, q="", album=None, kind=None, status=None, batch=None, page=1, limit=30):
        page = max(1, page)
        limit = min(100, max(1, limit))
        conditions, params = [], []
        q = q.strip()
        if q:
            if len(q) >= 3 and self.fts and "\x00" not in q:
                conditions.append("n.id IN (SELECT rowid FROM notes_fts WHERE notes_fts MATCH ?)")
                params.append('"' + q.replace('"', '""') + '"')
            else:
                conditions.append(
                    "(instr(lower(s.title), lower(?)) OR instr(lower(s.body), lower(?)) "
                    "OR instr(lower(s.author), lower(?)))"
                )
                params.extend([q] * 3)
        if album in ("unfiled", "unknown"):
            conditions.append("NOT EXISTS (SELECT 1 FROM note_albums WHERE note_id=n.id)")
            conditions.append("s.albums_known=?")
            params.append(album == "unfiled")
        elif album is not None and album != "":
            conditions.append("EXISTS (SELECT 1 FROM note_albums WHERE note_id=n.id AND album_id=?)")
            params.append(album)
        if kind:
            conditions.append("s.kind=?")
            params.append(kind)
        if status:
            conditions.append("s.status=?")
            params.append(status)
        if batch is not None:
            conditions.append("EXISTS (SELECT 1 FROM import_items WHERE note_id=n.id AND batch_id=?)")
            params.append(batch)
        rows_sql = " FROM notes n JOIN note_snapshots s ON s.id=n.active_snapshot_id"
        if conditions:
            rows_sql += " WHERE " + " AND ".join(conditions)
        with self.connect() as db:
            db.execute("BEGIN")
            total = db.execute("SELECT COUNT(*)" + rows_sql, params).fetchone()[0]
            rows = db.execute(
                """SELECT n.id, n.platform, n.source_id, n.created_at, n.updated_at,
                          s.id AS snapshot_id, s.title, s.body, s.author, s.source_url,
                          s.kind, s.status, s.status_reason, s.albums_known, s.metadata"""
                + rows_sql + " ORDER BY n.updated_at DESC, n.id DESC LIMIT ? OFFSET ?",
                [*params, limit, (page - 1) * limit],
            )
            return {
                "items": [self._format_note(db, row) for row in rows],
                "total": total,
                "page": page,
                "limit": limit,
            }

    def get_note(self, note_id):
        with self.connect() as db:
            db.execute("BEGIN")
            row = db.execute(
                """SELECT n.id, n.platform, n.source_id, n.created_at, n.updated_at,
                          s.id AS snapshot_id, s.title, s.body, s.author, s.source_url,
                          s.kind, s.status, s.status_reason, s.albums_known, s.metadata
                   FROM notes n JOIN note_snapshots s ON s.id=n.active_snapshot_id WHERE n.id=?""",
                (note_id,),
            ).fetchone()
            if row is None:
                return None
            note = self._format_note(db, row)
            note["versions"] = []
            for snapshot in db.execute(
                """SELECT id, title, body, author, source_url, kind, status, status_reason,
                          albums_known, metadata, created_at
                   FROM note_snapshots WHERE note_id=? ORDER BY id DESC""",
                (note_id,),
            ):
                version = dict(snapshot)
                version["metadata"] = json.loads(version["metadata"])
                version["albums_known"] = bool(version["albums_known"])
                version["assets"] = self._asset_list(db, snapshot["id"])
                version["albums"] = [
                    dict(album) for album in db.execute(
                        """SELECT a.id, sa.name, a.source_id FROM snapshot_albums sa
                           JOIN albums a ON a.id=sa.album_id WHERE sa.snapshot_id=?
                           ORDER BY sa.name COLLATE NOCASE, a.id""",
                        (snapshot["id"],),
                    )
                ]
                note["versions"].append(version)
            note["imports"] = [
                dict(item) for item in db.execute(
                    """SELECT i.batch_id, i.position, i.snapshot_id, i.outcome, b.filename, b.created_at
                       FROM import_items i JOIN import_batches b ON b.id=i.batch_id
                       WHERE i.note_id=? ORDER BY i.batch_id DESC, i.position""",
                    (note_id,),
                )
            ]
            return note
