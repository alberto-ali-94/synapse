# Atlas storage and recovery

Run commands from `atlas/`. See the [upload contract](../README.md#upload-contract) for accepted requests.

## Storage model

[Exact SQL and upgrade code](../src/schema.py) use `PRAGMA user_version=1`.
Initialization upgrades version zero transactionally and rejects unknown versions.
The document's `schema_version` is independent of the database version.

```mermaid
erDiagram
    devices o|--o{ events : originates
    events ||--o{ observations : contains
    devices {
        TEXT device_id PK
        TEXT device_type
        INTEGER first_seen_at
        INTEGER last_seen_at
    }
    events {
        TEXT event_id PK
        TEXT metadata_json
        TEXT device_id FK
        TEXT camera_id
        INTEGER schema_version
        TEXT event_type
        TEXT started_at
        INTEGER duration_ms
        TEXT recognition_status
        TEXT clip_path UK
        TEXT clip_sha256
        INTEGER clip_bytes
        INTEGER received_at
    }
    observations {
        INTEGER observation_id PK
        TEXT event_id FK
        TEXT face
        REAL first_seen_seconds
        REAL last_seen_seconds
        INTEGER detection_count
    }
    pending_uploads {
        TEXT event_id PK
        TEXT stage_name UK
        TEXT metadata_json
        TEXT clip_sha256
        INTEGER clip_bytes
        INTEGER received_at
    }
```

- `events.metadata_json` preserves the full validated document. SQLite checks
  `json_valid` and derives the seven columns from `device_id` through
  `recognition_status` above using STORED expressions. Event type falls back
  to historical `tipo` without rewriting or translating values.
- `received_at` records Unix seconds at upload intent creation. Device times
  are the earliest and latest known receipt times. Observed Cerberus devices
  confer no authorization. Missing historical facts remain SQL NULL.
- Each observation stores its own label, minimum and maximum known offsets
  and frame count, including detections with missing times. Both bounds are
  NULL when all offsets are unknown. Full arrays remain in the document.
  `Unknown` is a label shared by potentially unrelated detections. Deleting
  an event cascades to its observations. SQLite does not delete video files.
- Pending rows precede event creation and therefore have no event foreign key.
  Queries only expose committed events.
- Indexes cover receipt order, receipt order by device or type, camera plus
  start time, face plus event ID, and observations by event ID. The tests use
  `EXPLAIN QUERY PLAN` to check index selection. Camera and face filters
  can still require a sort by receipt time.

## Concurrency and recovery

FastAPI runs the synchronous handler and startup storage work in worker
threads. Each operation opens its own connections, checking WAL, foreign
keys, synchronous FULL and `ATLAS_BUSY_MS` (default 1500 milliseconds).
Read operations use read-only connections. Writes use BEGIN IMMEDIATE.
Use a trusted local POSIX filesystem supporting directory locks, hard links
and directory fsync. All publishers must cooperate with the archive lock.

1. Stream the multipart spool to a locked `event/.atlas-*.part`, hash it,
   sync the file and directory. No write transaction spans transfer or hashing.
2. Serialize publication under an exclusive archive lock. Resolve pending
   work for this ID and check existing content. Commit an intent for a new ID.
3. Hard-link the staged file into the final directory on the same volume.
   This atomically creates the target without replacing an existing clip.
   Sync both directories.
4. Commit device, event and observations together with removal of the intent.
   Release unused staging files. A successful response follows persistence.
   New uploads write no JSON or digest sidecars.

Startup and same-ID retries verify pending data and finish interrupted writes,
including a published clip whose final commit failed. If both copies are gone,
the unacknowledged intent is cleared for a fresh upload. Digest mismatches
require inspection. Startup sweeps unlocked, unreferenced Atlas staging files
and logs missing clips and unregistered event directories. An identical
upload can repair a missing clip. Restore missing legacy files from backup.
Never overwrite a mismatched clip or infer metadata from a directory name.

## Offline migration

Stop all writers, including older processes that ignore advisory locks.
Confirm the expected number of historical directories before applying.
Set the shell variable `EXPECTED` to that count. Inspect the dry run before applying.

```sh
.venv/bin/python -m src.migrate --dry-run --expected "$EXPECTED"
.venv/bin/python -m src.migrate --apply --expected "$EXPECTED"
.venv/bin/python -m src.migrate --dry-run --expected "$EXPECTED"
```

The importer obtains a nonblocking archive lock, checks any existing database
and rejects pending work. Dry-run reads without importing or creating a database.
Each historical directory requires readable clip.mp4, metadata.json and
clip.sha256. The importer validates JSON, recomputes SHA-256 and compares
existing content. It skips recognized temporary entries and verifies separately
registered uploads without sidecars. Review the per-entry JSON report.
Conflicts, unexpected entries, missing files, bad digests or a count mismatch
stop the batch. A clean apply backs up an existing database before adding rows
in one transaction. Historical files remain in place. Repeating the operation
counts matching rows as existing. The final check should show the expected number of existing records,
zero candidates, zero errors and zero conflicts for the original archive.

## Backup and restore

With writers stopped, preserve a matching copy of the entire archive including
staging files. For an independent database snapshot use the SQLite Backup API.

```sh
.venv/bin/python -c 'from src.database import settings; from src.migrate import backup; print(backup(settings()))'
(cd data/backups && shasum -a 256 -c atlas-*.sha256)
```

Each snapshot includes committed WAL data and passes integrity and foreign
key checks before its checksum is recorded. Keep a separate protected copy
of the snapshot, checksum and archive. The database backup contains no videos.

To roll back, stop every process and preserve the current data directory
including WAL and SHM, plus the archive. Verify the selected snapshot, copy
its database into a fresh data directory as atlas.db and pair it with the
matching archive. Never reuse WAL or SHM from another database. Check
`PRAGMA integrity_check` for `ok` and `PRAGMA foreign_key_check` for no rows.
Resolve any pending uploads via startup reconciliation and repeat the offline
dry-run before resuming uploads. If the first import created the database,
setting that data directory aside restores the original file-only archive
provided no subsequent uploads occurred. Preserve and reconcile later events
separately because their metadata exists only in SQLite.
