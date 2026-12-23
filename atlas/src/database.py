import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from src import schema


@dataclass(frozen=True)
class Settings:
    root: Path = Path(__file__).resolve().parents[1]
    busy_ms: int = 1500

    @property
    def database(self):
        return self.root / "data" / "atlas.db"

    @property
    def archive(self):
        return self.root / "event"


def settings():
    return Settings(busy_ms=int(os.environ.get("ATLAS_BUSY_MS", "1500")))


@contextmanager
def connection(cfg, *, readonly=False, create=False):
    if not 0 <= cfg.busy_ms <= 2_147_483_647:
        raise ValueError("Invalid SQLite busy timeout")
    mode = "ro" if readonly else ("rwc" if create else "rw")
    db = sqlite3.connect(cfg.database.resolve().as_uri() + "?mode=" + mode,
                         uri=True, timeout=cfg.busy_ms / 1000, autocommit=True)
    try:
        db.row_factory = sqlite3.Row
        if not readonly:
            db.execute("PRAGMA journal_mode=WAL").fetchone()
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        actual = tuple(db.execute("PRAGMA " + name).fetchone()[0]
                       for name in ("journal_mode", "foreign_keys", "synchronous", "busy_timeout"))
        if actual != ("wal", 1, 2, cfg.busy_ms):
            raise RuntimeError(f"SQLite settings unavailable: {actual}")
        yield db
    finally:
        db.close()


@contextmanager
def transaction(db):
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def initialize(cfg):
    cfg.database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with connection(cfg, create=True) as db, transaction(db):
        schema.upgrade(db)
