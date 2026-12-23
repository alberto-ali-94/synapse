"""Event writes, upload idempotency and recovery. No HTTP dependencies."""
import json
import logging
import sqlite3
import time

from src import clips, metadata
from src.database import connection, initialize, transaction

log = logging.getLogger(__name__)


class Conflict(Exception):
    pass


def get_row(db, event_id):
    return db.execute("SELECT * FROM events WHERE event_id=?", (event_id,)).fetchone()


def matches(row, doc, sha):
    return row["clip_sha256"] == sha and json.loads(row["metadata_json"]) == doc


def insert(db, event_id, raw, doc, sha, size, received):
    """Caller owns the write transaction. Derive relational data from validated JSON."""
    if "schema_version" in doc:
        db.execute("""
            INSERT INTO devices VALUES (?, 'cerberus', ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
              first_seen_at=coalesce(min(first_seen_at,excluded.first_seen_at),first_seen_at,excluded.first_seen_at),
              last_seen_at=coalesce(max(last_seen_at,excluded.last_seen_at),last_seen_at,excluded.last_seen_at)
        """, (doc["device_id"], received, received))
    db.execute("""
        INSERT INTO events(event_id,metadata_json,clip_path,clip_sha256,clip_bytes,received_at)
        VALUES(?,?,?,?,?,?)
    """, (event_id, raw, f"{event_id}/clip.mp4", sha, size, received))
    db.executemany("""
        INSERT INTO observations(event_id,face,first_seen_seconds,last_seen_seconds,detection_count)
        VALUES(?,?,?,?,?)
    """, ((event_id, *values) for values in metadata.observations(doc)))


def _finish(db, row, doc):
    with transaction(db):
        insert(db, row["event_id"], row["metadata_json"], doc, row["clip_sha256"],
               row["clip_bytes"], row["received_at"])
        db.execute("DELETE FROM pending_uploads WHERE event_id=?", (row["event_id"],))


def recover_one(db, archive, row):
    """Called under the archive lock, including before a retry of the same ID."""
    event_id = row["event_id"]
    if not clips.EVENT_ID.fullmatch(event_id) or not clips.STAGE.fullmatch(row["stage_name"]):
        raise clips.ArchiveError("Invalid pending path")
    target = archive / event_id / "clip.mp4"
    stage = archive / row["stage_name"]
    if target.parent.is_symlink() or target.is_symlink() or stage.is_symlink():
        raise clips.ArchiveError("Unsafe recovery path")
    source = target if target.exists() else stage
    if not source.exists():
        # No acknowledged upload and no surviving bytes. Permit a fresh retry.
        log.error("No surviving clip for unfinished upload %s", event_id)
        with transaction(db):
            db.execute("DELETE FROM pending_uploads WHERE event_id=?", (event_id,))
        return
    if clips.inspect_clip(source) != (row["clip_bytes"], row["clip_sha256"]):
        raise clips.ArchiveError("Pending clip digest mismatch")
    doc = metadata.parse(row["metadata_json"])
    if source == stage:
        clips.publish(stage, target)
    else:
        clips.sync_dir(target.parent)
        clips.sync_dir(archive)
    _finish(db, row, doc)
    stage.unlink(missing_ok=True)


def startup(cfg):
    cfg.archive.mkdir(mode=0o700, parents=True, exist_ok=True)
    with clips.archive_lock(cfg.archive):
        initialize(cfg)
        with connection(cfg) as db:
            for row in db.execute("SELECT * FROM pending_uploads").fetchall():
                try:
                    recover_one(db, cfg.archive, row)
                except (clips.ArchiveError, ValueError, OSError):
                    log.exception("Recovery needs manual review for %s", row["event_id"])
            pending = {r[0] for r in db.execute("SELECT stage_name FROM pending_uploads")}
            clips.sweep(cfg.archive, pending)
            for row in db.execute("SELECT event_id,clip_path FROM events"):
                if not (cfg.archive / row["clip_path"]).is_file():
                    log.error("Missing clip for %s. Retry the original upload", row["event_id"])
            for folder in cfg.archive.iterdir():
                if clips.EVENT_ID.fullmatch(folder.name) and not db.execute(
                    "SELECT 1 FROM events WHERE event_id=?", (folder.name,)
                ).fetchone():
                    log.warning("Unregistered event directory %s. Inspect before migration", folder.name)


def _save(db, archive, event_id, raw, doc, stage, size, sha):
    pending = db.execute("SELECT * FROM pending_uploads WHERE event_id=?", (event_id,)).fetchone()
    if pending:
        recover_one(db, archive, pending)
    target = archive / event_id / "clip.mp4"
    existing = get_row(db, event_id)
    if existing:
        if not matches(existing, doc, sha):
            raise Conflict
        if target.is_symlink() or target.parent.is_symlink():
            raise clips.ArchiveError("Unsafe clip path")
        if not target.exists():
            clips.publish(stage, target)
        elif clips.inspect_clip(target) != (size, sha):
            raise clips.ArchiveError("Stored clip differs from its digest")
        else:
            # Also cover a previous repair interrupted before its directory sync.
            clips.sync_dir(target.parent)
            clips.sync_dir(archive)
        return False

    if target.parent.exists() or target.parent.is_symlink():
        raise Conflict
    with transaction(db):
        db.execute("""
            INSERT INTO pending_uploads(event_id,stage_name,metadata_json,clip_sha256,clip_bytes,received_at)
            VALUES(?,?,?,?,?,?)
        """, (event_id, stage.name, raw, sha, size, int(time.time())))
    clips.publish(stage, target)
    pending = db.execute("SELECT * FROM pending_uploads WHERE event_id=?", (event_id,)).fetchone()
    _finish(db, pending, doc)
    return True


def upload(cfg, event_id, raw, doc, stream):
    if not clips.EVENT_ID.fullmatch(event_id):
        raise ValueError("Invalid event ID")
    with clips.staged(cfg.archive, stream) as (stage, size, sha):
        with clips.archive_lock(cfg.archive):
            try:
                with connection(cfg) as db:
                    created = _save(db, cfg.archive, event_id, raw, doc, stage, size, sha)
            finally:
                # A failed COMMIT can be ambiguous. Check durable ownership before unlinking.
                try:
                    with connection(cfg, readonly=True) as reader:
                        owned = reader.execute("SELECT 1 FROM pending_uploads WHERE stage_name=?",
                                               (stage.name,)).fetchone()
                    if not owned:
                        stage.unlink(missing_ok=True)
                except (OSError, sqlite3.Error):
                    log.exception("Deferred staging cleanup for %s", event_id)
    return created, size
