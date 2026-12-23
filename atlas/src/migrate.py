"""Offline additive import: python -m src.migrate --dry-run | --apply."""
import argparse
import hashlib
import json
import re
import sqlite3
import tempfile
from contextlib import closing, nullcontext
from pathlib import Path

from src import clips, metadata, repository, schema
from src.database import Settings, connection, initialize, settings, transaction


def backup(cfg):
    """Snapshot committed WAL pages as well as the main file."""
    directory = cfg.database.parent / "backups"
    directory.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=directory, prefix="atlas-", suffix=".db", delete=False) as f:
        path = Path(f.name)
    with connection(cfg, readonly=True) as source, closing(sqlite3.connect(path)) as copy:
        source.backup(copy)
        if copy.execute("PRAGMA integrity_check").fetchall() != [("ok",)] or copy.execute(
            "PRAGMA foreign_key_check"
        ).fetchone():
            raise RuntimeError("Backup integrity check failed")
    with path.open("rb") as stream:
        checksum = hashlib.file_digest(stream, "sha256").hexdigest()
    path.with_suffix(".sha256").write_text(f"{checksum}  {path.name}\n", encoding="ascii")
    return {"file": str(path.relative_to(cfg.root)), "sha256": checksum}


def _legacy(folder):
    meta, digest = folder / "metadata.json", folder / "clip.sha256"
    if any(p.is_symlink() or not p.is_file() for p in (meta, digest)):
        raise ValueError("Missing or unsafe legacy sidecar")
    raw = meta.read_bytes().decode("utf-8")
    doc = metadata.parse(raw, legacy_archive=True)
    stored = digest.read_text(encoding="ascii").strip().lower()
    size, sha = clips.inspect_clip(folder / "clip.mp4")
    if not re.fullmatch("[0-9a-f]{64}", stored) or sha != stored:
        raise ValueError("SHA-256 mismatch")
    return raw, doc, sha, size


def _check(db, folder):
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Expected an event directory")
    row = repository.get_row(db, folder.name) if db else None
    if row and row["received_at"] is not None and not any(
        (folder / f).exists() for f in ("metadata.json", "clip.sha256")
    ):
        if clips.inspect_clip(folder / "clip.mp4") != (row["clip_bytes"], row["clip_sha256"]):
            raise repository.Conflict("Registered clip differs")
        return "ignored", "SQLite-only event", None
    raw, doc, sha, size = _legacy(folder)
    if row:
        if not repository.matches(row, doc, sha) or row["clip_bytes"] != size:
            raise repository.Conflict("Stored metadata or clip differs")
        return "existing", sha, None
    return "would_import", sha, (folder.name, raw, doc, sha, size, None)


def migrate(cfg: Settings, *, apply=False, expected=None):
    report = dict(originals=0, would_import=0, imported=0, existing=0, ignored=0,
                  conflicts=0, errors=0, details=[], backup=None, applied=False)
    candidates = []
    with clips.archive_lock(cfg.archive, wait=False):
        exists = cfg.database.exists()
        with (connection(cfg, readonly=True) if exists else nullcontext()) as db:
            if db is not None:
                if db.execute("PRAGMA user_version").fetchone()[0] != schema.VERSION:
                    raise RuntimeError("Unexpected database schema")
                if db.execute("SELECT 1 FROM pending_uploads LIMIT 1").fetchone():
                    raise RuntimeError("Reconcile pending uploads before migration")
                if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok" or db.execute(
                    "PRAGMA foreign_key_check"
                ).fetchone():
                    raise RuntimeError("Database integrity check failed")
                for row in db.execute("SELECT event_id FROM events ORDER BY event_id"):
                    if not (cfg.archive / row["event_id"]).is_dir():
                        report["errors"] += 1
                        report["details"].append(dict(event_id=row["event_id"], status="errors",
                                                      detail="Missing registered event directory"))
            for folder in sorted(cfg.archive.iterdir()):
                name = folder.name
                if not clips.EVENT_ID.fullmatch(name):
                    if name.startswith(".incoming-") or clips.STAGE.fullmatch(name) or name == ".DS_Store":
                        status, detail = "ignored", "temporary or system entry"
                    else:
                        status, detail = "errors", "unexpected archive entry"
                else:
                    try:
                        status, detail, candidate = _check(db, folder)
                        if candidate:
                            candidates.append(candidate)
                    except repository.Conflict as exc:
                        status, detail = "conflicts", str(exc)
                    except (ValueError, OSError, clips.ArchiveError) as exc:
                        status, detail = "errors", str(exc)
                    if status != "ignored":
                        report["originals"] += 1
                report[status] += 1
                report["details"].append(dict(event_id=name, status=status, detail=detail))
        if expected is not None and report["originals"] != expected:
            report["errors"] += 1
            report["count_error"] = f"Expected {expected} original events"
        if not apply or report["errors"] or report["conflicts"]:
            return report
        if candidates:
            if exists:
                report["backup"] = backup(cfg)
            initialize(cfg)
            with connection(cfg) as db, transaction(db):
                for candidate in candidates:
                    repository.insert(db, *candidate)
            for item in report["details"]:
                if item["status"] == "would_import":
                    item["status"] = "imported"
            report["imported"] = len(candidates)
            report["would_import"] = 0
        report["applied"] = True
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    parser.add_argument("--expected", type=int)
    args = parser.parse_args()
    try:
        report = migrate(settings(), apply=args.apply, expected=args.expected)
    except (sqlite3.Error, OSError, RuntimeError, ValueError) as exc:
        parser.exit(1, f"Migration stopped: {exc}\n")
    print(json.dumps(report, indent=2))
    return int(bool(report["errors"] or report["conflicts"]))


if __name__ == "__main__":
    raise SystemExit(main())
