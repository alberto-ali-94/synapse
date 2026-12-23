"""Ordered schema upgrades. Each version runs inside one explicit transaction."""
SCHEMA = """
CREATE TABLE devices (
    device_id TEXT PRIMARY KEY NOT NULL,
    device_type TEXT NOT NULL,
    first_seen_at INTEGER,
    last_seen_at INTEGER,
    CHECK (first_seen_at <= last_seen_at)
);
CREATE TABLE events (
    event_id TEXT PRIMARY KEY NOT NULL,
    metadata_json TEXT NOT NULL CHECK(json_valid(metadata_json)),
    device_id TEXT GENERATED ALWAYS AS (json_extract(metadata_json,'$.device_id')) STORED REFERENCES devices(device_id),
    camera_id TEXT GENERATED ALWAYS AS (json_extract(metadata_json,'$.camera_id')) STORED,
    schema_version INTEGER GENERATED ALWAYS AS (json_extract(metadata_json,'$.schema_version')) STORED,
    event_type TEXT GENERATED ALWAYS AS (coalesce(json_extract(metadata_json,'$.type'),json_extract(metadata_json,'$.tipo'))) STORED,
    started_at TEXT GENERATED ALWAYS AS (json_extract(metadata_json,'$.started_at')) STORED,
    duration_ms INTEGER GENERATED ALWAYS AS (json_extract(metadata_json,'$.duration_ms')) STORED,
    recognition_status TEXT GENERATED ALWAYS AS (json_extract(metadata_json,'$.recognition.status')) STORED,
    clip_path TEXT NOT NULL UNIQUE CHECK(clip_path=event_id || '/clip.mp4'),
    clip_sha256 TEXT NOT NULL CHECK(length(clip_sha256)=64 AND clip_sha256 NOT GLOB '*[^0-9a-f]*'),
    clip_bytes INTEGER NOT NULL CHECK(clip_bytes>0),
    received_at INTEGER
);
CREATE TABLE observations (
    observation_id INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,
    face TEXT NOT NULL CHECK(length(face)>0),
    first_seen_seconds REAL CHECK(first_seen_seconds>=0),
    last_seen_seconds REAL CHECK(last_seen_seconds>=first_seen_seconds),
    detection_count INTEGER NOT NULL CHECK(detection_count>0),
    CHECK((first_seen_seconds IS NULL)=(last_seen_seconds IS NULL))
);
CREATE TABLE pending_uploads (
    event_id TEXT PRIMARY KEY NOT NULL,
    stage_name TEXT NOT NULL UNIQUE,
    metadata_json TEXT NOT NULL CHECK(json_valid(metadata_json)),
    clip_sha256 TEXT NOT NULL,
    clip_bytes INTEGER NOT NULL CHECK(clip_bytes>0),
    received_at INTEGER NOT NULL
);
CREATE INDEX events_received ON events(received_at DESC,event_id DESC);
CREATE INDEX events_device ON events(device_id,received_at DESC,event_id DESC);
CREATE INDEX events_camera_time ON events(camera_id,started_at);
CREATE INDEX events_type ON events(event_type,received_at DESC,event_id DESC);
CREATE INDEX observations_face ON observations(face,event_id);
CREATE INDEX observations_event ON observations(event_id);
"""
VERSION = 1


def upgrade(db):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version == 0:
        db.executescript(SCHEMA)
        db.execute("PRAGMA user_version=1")
    elif version != VERSION:
        raise RuntimeError(f"Unsupported Atlas schema version {version}")
