CREATE TABLE IF NOT EXISTS import_batches (
    id INTEGER PRIMARY KEY,
    filename TEXT NOT NULL,
    blob_sha256 TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'running', 'complete', 'partial', 'failed')),
    expected_count INTEGER NOT NULL DEFAULT 0,
    error TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY,
    platform TEXT NOT NULL,
    source_id TEXT,
    fallback_key TEXT,
    active_snapshot_id INTEGER REFERENCES note_snapshots(id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (platform, source_id),
    UNIQUE (platform, fallback_key)
);

CREATE TABLE IF NOT EXISTS note_urls (
    note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE RESTRICT,
    platform TEXT NOT NULL,
    url TEXT NOT NULL,
    PRIMARY KEY (note_id, url)
);

CREATE INDEX IF NOT EXISTS note_urls_lookup ON note_urls(platform, url);

CREATE TABLE IF NOT EXISTS note_snapshots (
    id INTEGER PRIMARY KEY,
    note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE RESTRICT,
    digest TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    author TEXT NOT NULL,
    source_url TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('text', 'image', 'video', 'other')),
    status TEXT NOT NULL CHECK (status IN ('complete', 'partial', 'unavailable')),
    status_reason TEXT NOT NULL,
    albums_known INTEGER NOT NULL CHECK (albums_known IN (0, 1)),
    metadata TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    UNIQUE (note_id, digest)
);

CREATE TABLE IF NOT EXISTS albums (
    id INTEGER PRIMARY KEY,
    platform TEXT NOT NULL,
    identity TEXT NOT NULL,
    source_id TEXT,
    name TEXT NOT NULL,
    UNIQUE (platform, identity)
);

CREATE TABLE IF NOT EXISTS snapshot_albums (
    snapshot_id INTEGER NOT NULL REFERENCES note_snapshots(id) ON DELETE RESTRICT,
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE RESTRICT,
    name TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, album_id)
);

CREATE TABLE IF NOT EXISTS note_albums (
    note_id INTEGER NOT NULL REFERENCES notes(id) ON DELETE RESTRICT,
    album_id INTEGER NOT NULL REFERENCES albums(id) ON DELETE RESTRICT,
    PRIMARY KEY (note_id, album_id)
);

CREATE INDEX IF NOT EXISTS note_albums_album ON note_albums(album_id);

CREATE TABLE IF NOT EXISTS snapshot_assets (
    snapshot_id INTEGER NOT NULL REFERENCES note_snapshots(id) ON DELETE RESTRICT,
    position INTEGER NOT NULL,
    sha256 TEXT NOT NULL,
    name TEXT NOT NULL,
    mime TEXT NOT NULL,
    kind TEXT NOT NULL,
    source_url TEXT NOT NULL,
    PRIMARY KEY (snapshot_id, position)
);

CREATE INDEX IF NOT EXISTS snapshot_assets_hash ON snapshot_assets(sha256);

CREATE TABLE IF NOT EXISTS import_items (
    batch_id INTEGER NOT NULL REFERENCES import_batches(id) ON DELETE RESTRICT,
    position INTEGER NOT NULL CHECK (position > 0),
    note_id INTEGER REFERENCES notes(id) ON DELETE RESTRICT,
    snapshot_id INTEGER REFERENCES note_snapshots(id) ON DELETE RESTRICT,
    outcome TEXT NOT NULL CHECK (outcome IN ('imported', 'updated', 'duplicate', 'failed')),
    error TEXT,
    PRIMARY KEY (batch_id, position)
);

CREATE INDEX IF NOT EXISTS import_items_note ON import_items(note_id);
CREATE INDEX IF NOT EXISTS note_snapshots_kind ON note_snapshots(kind);
CREATE INDEX IF NOT EXISTS note_snapshots_status ON note_snapshots(status);

PRAGMA user_version = 1;
