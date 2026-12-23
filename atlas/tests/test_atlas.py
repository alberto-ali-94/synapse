"""Collected by pytest, also executable with the offline unittest runner."""
import asyncio
import hashlib
import io
import json
import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from starlette import formparsers

from src import clips, metadata, queries, repository
from src.database import Settings, connection, initialize, transaction
from src.main import create_app
from src.migrate import migrate


def document(**updates):
    return dict({
        "schema_version": 1, "device_id": "test-01", "camera_id": "main_camera",
        "type": "motion", "started_at": "2026-12-20T14:02:00Z", "duration_ms": 15000,
        "recognition": {"status": "completed", "observations": [
            {"face": "Alberto", "frame_index": [25, 50, 75], "timestamp_seconds": [3.0, None, 1.0]},
            {"face": "Unknown", "frame_index": [0, 7], "timestamp_seconds": [None, None]},
        ]},
    }, **updates)


class Isolated(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = Settings(Path(tmp.name), busy_ms=50)
        self.cfg.archive.mkdir()

    def legacy(self, eid="evt-1", raw='{\r\n "tipo": "movimento" }\n'):
        folder = self.cfg.archive / eid
        folder.mkdir()
        (folder / "metadata.json").write_bytes(raw.encode())
        (folder / "clip.mp4").write_bytes(b"test")
        (folder / "clip.sha256").write_text(hashlib.sha256(b"test").hexdigest())
        return folder


class MigrationTests(Isolated):
    def test_import_twice(self):
        folder = self.legacy()
        original = {f.name: f.read_bytes() for f in folder.iterdir()}
        (self.cfg.archive / ".incoming-crash").mkdir()
        self.assertEqual(migrate(self.cfg)["would_import"], 1)
        self.assertFalse(self.cfg.database.exists())
        self.assertEqual(migrate(self.cfg, apply=True, expected=2)["errors"], 1)
        self.assertFalse(self.cfg.database.exists())
        report = migrate(self.cfg, apply=True, expected=1)
        self.assertEqual((report["imported"], report["ignored"]), (1, 1))
        self.assertEqual(migrate(self.cfg, apply=True)["existing"], 1)
        initialize(self.cfg)
        with connection(self.cfg) as db:
            row = repository.get_row(db, "evt-1")
            self.assertEqual(row["metadata_json"].encode(), original["metadata.json"])
            self.assertEqual(row["event_type"], "movimento")
            for key in ("received_at", "started_at", "duration_ms", "device_id", "camera_id",
                        "schema_version", "recognition_status"):
                self.assertIsNone(row[key])
            self.assertEqual(db.execute("SELECT count(*) FROM devices").fetchone()[0], 0)
        self.assertEqual(original, {f.name: f.read_bytes() for f in folder.iterdir()})
        self.assertIsNone(queries.get_last_cerberus_event(cfg=self.cfg))
        self.assertEqual(queries.count_events(cfg=self.cfg, event_type="movimento"), 1)
        self.assertEqual(queries.count_events(cfg=self.cfg, started_from="2000-01-01T00:00:00Z"), 0)

    def test_missing_legacy_sidecars_after_import(self):
        folder = self.legacy()
        migrate(self.cfg, apply=True)
        (folder / "metadata.json").unlink()
        (folder / "clip.sha256").unlink()
        report = migrate(self.cfg, apply=True)
        self.assertEqual((report["errors"], report["ignored"], report["applied"]), (1, 0, False))
        self.assertEqual(queries.count_events(cfg=self.cfg), 1)

    def test_errors_abort_whole_batch(self):
        self.legacy()
        bad = self.legacy("evt-2")
        (bad / "clip.sha256").write_text("0" * 64)
        self.legacy("evt-3", '{"tipo":"a","tipo":"b"}')
        self.legacy("evt-4", '{"schema_version":1,"tipo":"x"}')
        (self.legacy("evt-5") / "clip.mp4").unlink()
        report = migrate(self.cfg, apply=True)
        self.assertEqual(report["errors"], 4)
        self.assertFalse(self.cfg.database.exists())

    def test_backup_and_conflict(self):
        first = self.legacy()
        migrate(self.cfg, apply=True)
        self.legacy("evt-2")
        result = migrate(self.cfg, apply=True)
        backup = self.cfg.root / result["backup"]["file"]
        self.assertEqual(hashlib.sha256(backup.read_bytes()).hexdigest(), result["backup"]["sha256"])
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM events").fetchone()[0], 1)
        (first / "metadata.json").write_text('{"tipo":"different"}')
        self.legacy("evt-3")
        self.assertEqual(migrate(self.cfg, apply=True)["conflicts"], 1)
        self.assertEqual(queries.count_events(cfg=self.cfg), 2)


class UploadTests(Isolated):
    def setUp(self):
        super().setUp()
        self.client = self.enterContext(TestClient(create_app(self.cfg)))

    def put(self, raw=None, data=b"clip", eid="evt-1"):
        return self.client.put("/events/" + eid, data={"metadata": raw or json.dumps(document())},
                               files={"clip": ("test.mp4", data, "video/mp4")})

    def test_full_contract(self):
        raw = json.dumps(document(), indent=2) + "\n"
        response = self.put(raw)
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.json(), {"event_id": "evt-1", "metadata": document(),
                                           "clip_upload": "test.mp4", "clip_bytes": 4})
        with connection(self.cfg) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(db.execute("PRAGMA synchronous").fetchone()[0], 2)
            self.assertEqual(db.execute("PRAGMA busy_timeout").fetchone()[0], 50)
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            row = repository.get_row(db, "evt-1")
            self.assertEqual(row["metadata_json"], raw)
            self.assertEqual(row["clip_sha256"], hashlib.sha256(b"clip").hexdigest())
            self.assertEqual(row["duration_ms"], 15000)
            self.assertEqual(row["started_at"], document()["started_at"])
            self.assertEqual(db.execute("SELECT count(*) FROM devices").fetchone()[0], 1)
            rows = db.execute("SELECT face,first_seen_seconds,last_seen_seconds,detection_count "
                              "FROM observations ORDER BY observation_id").fetchall()
            self.assertEqual([tuple(r) for r in rows], [("Alberto", 1.0, 3.0, 3), ("Unknown", None, None, 2)])
        self.assertEqual([p.name for p in (self.cfg.archive / "evt-1").iterdir()], ["clip.mp4"])

    def test_constraints(self):
        self.put()
        with connection(self.cfg) as db:
            for stmt in ("DELETE FROM devices", "UPDATE observations SET detection_count=0",
                         "UPDATE observations SET event_id='unknown'", "UPDATE events SET clip_bytes=-1",
                         "UPDATE events SET metadata_json='bad'"):
                with self.assertRaises(sqlite3.DatabaseError):
                    db.execute(stmt)
            db.execute("DELETE FROM events")
            self.assertEqual(db.execute("SELECT count(*) FROM observations").fetchone()[0], 0)

    def test_http_errors(self):
        self.assertEqual(self.put(eid="bad").status_code, 422)
        self.assertEqual(self.put("{").status_code, 400)
        self.assertEqual(self.put(data=b"").status_code, 422)
        self.assertEqual(self.client.put("/events/evt-2").status_code, 422)
        self.assertEqual(self.put('{"type":"a","type":"b"}').status_code, 422)
        for obj in [[], {}, {"type": " "}, {"type": 123}, {"tipo": "motion"},
                    {"type": "motion", "schema_version": 1}, document(schema_version=True),
                    document(schema_version=None), document(schema_version=2), document(type="x"),
                    document(duration_ms=False), document(duration_ms=0), document(duration_ms=2.2),
                    document(started_at="2026-02-29T12:00:00Z"), document(camera_id=None),
                    document(device_id=" "), document(recognition={"status": "failed","observations":[{}]})]:
            with self.subTest(obj=obj):
                self.assertEqual(self.put(json.dumps(obj)).status_code, 422)
        for key in document():
            obj = document()
            del obj[key]
            self.assertEqual(self.put(json.dumps(obj)).status_code, 422)
        self.assertEqual(queries.count_events(cfg=self.cfg), 0)

    def test_observation_errors(self):
        for key, invalid in {"face": [None, 42, " "], "frame_index": [[], [0], [1, 2, False],
                             [-1, 0, 1], [1, 2.5, 3]], "timestamp_seconds": [[0], [False, 1, 2],
                             [1, -2, 0], ["1", 1, 2], [None, float("inf"), 0]]}.items():
            for value in invalid:
                obj = document()
                obj["recognition"]["observations"][0][key] = value
                self.assertEqual(self.put(json.dumps(obj)).status_code, 422)
        for raw in ('{"type":"a","x":{"n":1,"n":2}}', '{"type":"a","n":1e999}'):
            self.assertEqual(self.put(raw).status_code, 422)

    def test_minimal_restart_and_conflicts(self):
        self.assertEqual(self.put('{"type":"alarm","x":1}').status_code, 201)
        with TestClient(create_app(self.cfg)) as restarted:
            res = restarted.put("/events/evt-1", data={"metadata":'{ "x":1, "type":"alarm" }'},
                                files={"clip": ("other.mp4", b"clip")})
            self.assertEqual((res.status_code, res.json()), (200, {"event_id":"evt-1"}))
        self.assertEqual(self.put('{"type":"alarm","x":1}', data=b"new").status_code, 409)
        self.assertEqual(self.put('{"type":"alarm","x":2}').status_code, 409)
        self.assertEqual((self.cfg.archive / "evt-1/clip.mp4").read_bytes(), b"clip")
        self.assertEqual(migrate(self.cfg)["ignored"], 1)

    def test_concurrent(self):
        with ThreadPoolExecutor(max_workers=6) as pool:
            codes = list(pool.map(lambda _: self.put().status_code, range(6)))
        self.assertEqual(sorted(codes), [200] * 5 + [201])
        self.assertEqual(queries.count_events(cfg=self.cfg), 1)
        self.assertFalse(list(self.cfg.archive.glob(".atlas-*")))

    def test_missing_and_orphan(self):
        self.put()
        target = self.cfg.archive / "evt-1/clip.mp4"
        target.unlink()
        self.assertEqual(self.put(data=b"different").status_code, 409)
        self.assertEqual(self.put().status_code, 200)
        self.assertEqual(target.read_bytes(), b"clip")
        target.write_bytes(b"corrupt")
        self.assertEqual(self.put().status_code, 503)
        self.assertEqual(target.read_bytes(), b"corrupt")
        folder = self.legacy("evt-2")
        self.assertEqual(self.put(eid="evt-2").status_code, 409)
        self.assertEqual((folder / "clip.mp4").read_bytes(), b"test")

    def test_busy_and_rollback(self):
        with connection(self.cfg) as db, transaction(db):
            self.assertEqual(self.put().status_code, 503)
        self.assertFalse(list(self.cfg.archive.iterdir()))
        with connection(self.cfg) as db:
            db.execute("""CREATE TRIGGER stop BEFORE INSERT ON observations
                          BEGIN SELECT RAISE(ABORT,'rollback test'); END""")
            self.assertEqual(self.put().status_code, 503)
            for table in ("events", "devices", "observations"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM pending_uploads").fetchone()[0], 1)
            db.execute("DROP TRIGGER stop")
        repository.startup(self.cfg)
        self.assertEqual(self.put().status_code, 200)

    def test_final_commit_denied(self):
        finish = repository._finish

        def deny_commit(action, operation, *args):
            if action == sqlite3.SQLITE_TRANSACTION and operation == "COMMIT":
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        def interrupted(db, row, doc):
            db.set_authorizer(deny_commit)
            finish(db, row, doc)

        with patch("src.repository._finish", interrupted):
            self.assertEqual(self.put().status_code, 503)
        with connection(self.cfg) as db:
            for table in ("events", "devices", "observations"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT count(*) FROM pending_uploads").fetchone()[0], 1)
        repository.startup(self.cfg)
        self.assertEqual(self.put().status_code, 200)
        self.assertEqual(queries.count_events(cfg=self.cfg), 1)

    def test_crash_before_publication(self):
        with patch("src.clips.publish", side_effect=OSError("interruption")):
            self.assertEqual(self.put().status_code, 503)
        self.assertFalse((self.cfg.archive / "evt-1").exists())
        repository.startup(self.cfg)
        self.assertEqual(self.put().status_code, 200)
        self.assertFalse(list(self.cfg.archive.glob(".atlas-*")))

    def test_crash_after_publication(self):
        with patch("src.repository._finish", side_effect=sqlite3.OperationalError("commit failed")):
            self.assertEqual(self.put().status_code, 503)
        self.assertEqual(queries.count_events(cfg=self.cfg), 0)
        self.assertTrue((self.cfg.archive / "evt-1/clip.mp4").is_file())
        self.assertEqual(self.put().status_code, 200)
        self.assertEqual(queries.count_events(cfg=self.cfg), 1)

    def test_interrupted_stream_and_sweep(self):
        class Broken(io.BytesIO):
            def read(self, n):
                raise OSError("disconnect")
        with self.assertRaises(OSError):
            repository.upload(self.cfg, "evt-1", "{}", {}, Broken())
        self.assertFalse(list(self.cfg.archive.iterdir()))
        abandoned = self.cfg.archive / ".atlas-abandoned.part"
        abandoned.write_bytes(b"partial")
        with clips.staged(self.cfg.archive, io.BytesIO(b"live")) as (active, _, _):
            repository.startup(self.cfg)
            self.assertFalse(abandoned.exists())
            self.assertTrue(active.exists())
        repository.startup(self.cfg)
        self.assertFalse(active.exists())

    def test_queries(self):
        self.assertIsNone(queries.get_event_by_id("evt-1", cfg=self.cfg))
        self.assertIsNone(queries.get_last_cerberus_event(cfg=self.cfg))
        self.assertEqual(queries.search_events(cfg=self.cfg), [])
        with patch("src.repository.time.time", return_value=1800000000):
            self.put()
            for n, status in enumerate(("completed", "failed"), start=2):
                obj = document(camera_id="back", duration_ms=None,
                               recognition={"status": status, "observations":[]})
                self.assertEqual(self.put(json.dumps(obj), eid=f"evt-{n}").status_code, 201)
        last = queries.get_last_cerberus_event(cfg=self.cfg)
        self.assertEqual(last["event_id"], "evt-3")
        self.assertEqual(last["recognition_status"], "failed")
        self.assertEqual(queries.count_events(cfg=self.cfg, camera_id="back"), 2)
        self.assertEqual(queries.count_events(cfg=self.cfg, face="Unknown"), 1)
        self.assertEqual(queries.count_events(cfg=self.cfg, face="' OR 1=1 --"), 0)
        rows = queries.search_events(cfg=self.cfg, device_id="test-01", event_type="motion",
                                     face="Alberto", started_from="2026-12-20T14:02:00Z",
                                     started_before="2026-12-21T00:00:00Z")
        self.assertEqual([r["event_id"] for r in rows], ["evt-1"])
        self.assertNotIn("clip_path", json.dumps(rows, allow_nan=False))
        self.assertEqual(queries.search_events(cfg=self.cfg, limit=1), [last])
        with self.assertRaises(ValueError):
            queries.search_events(cfg=self.cfg, limit=101)
        with self.assertRaises(sqlite3.Error):
            queries.count_events(cfg=Settings(self.cfg.root / "missing"))

    def test_size_limits(self):
        with patch.object(clips, "MAX_CLIP", 3):
            self.assertEqual(self.put().status_code, 413)
        self.assertEqual(self.client.put("/events/evt-1", headers={"Content-Length":"invalid"}).status_code, 400)
        self.assertEqual(self.client.put("/events/evt-1", headers={"Content-Length":str(34*1024**2)}).status_code, 413)
        self.assertFalse(list(self.cfg.archive.iterdir()))

    def test_multipart_cleanup(self):
        # Keep strong references so GC cannot mask an unclosed spool.
        opened = []
        def spool(*args, **kwargs):
            file = tempfile.SpooledTemporaryFile(*args, **kwargs)
            opened.append(file)
            return file

        async def send_request(final):
            messages = iter([{"type":"http.request", "more_body":True,
                              "body": b'--atlas\r\nContent-Disposition: form-data; name="clip"; '
                                      b'filename="x.mp4"\r\n\r\n' + b"x" * (2 * 1024**2)}, final])
            replies = []
            async def receive():
                return next(messages)
            async def send(message):
                replies.append(message)
            scope = {"type":"http", "method":"PUT", "path":"/events/evt-9",
                     "headers":[(b"content-type", b"multipart/form-data; boundary=atlas")],
                     "query_string":b"", "scheme":"http", "http_version":"1.1"}
            await self.client.app(scope, receive, send)
            return replies[0]["status"]

        with patch.object(formparsers, "SpooledTemporaryFile", spool):
            for message, code in [
                ({"type":"http.request", "body":b"x" * (32 * 1024**2)}, 413),
                ({"type":"http.disconnect"}, 400),
                ({"type":"http.request", "body":b"truncated"}, 400),
            ]:
                before = len(opened)
                self.assertEqual(asyncio.run(send_request(message)), code)
                self.assertEqual(len(opened), before + 1)
                self.assertTrue(opened[-1].closed)
        self.assertFalse(list(self.cfg.archive.iterdir()))

    def test_device_times_and_observation_projection(self):
        for i, t in enumerate([20, 10, 30]):
            with patch("src.repository.time.time", return_value=t):
                self.assertEqual(self.put(eid=f"evt-{i}").status_code, 201)
        with connection(self.cfg) as db:
            self.assertEqual(tuple(db.execute("SELECT first_seen_at,last_seen_at FROM devices").fetchone()),
                             (10, 30))
            for row in db.execute("SELECT * FROM events"):
                raw = json.loads(row["metadata_json"])
                self.assertEqual(raw, document())
                actual = db.execute("SELECT face,first_seen_seconds,last_seen_seconds,detection_count "
                                    "FROM observations WHERE event_id=? ORDER BY observation_id",
                                    (row["event_id"],))
                self.assertEqual(list(map(tuple, actual)), list(metadata.observations(raw)))

    def test_original_sizes_and_cleanup(self):
        opened = []
        def spool(*args, **kwargs):
            opened.append(tempfile.SpooledTemporaryFile(*args, **kwargs))
            return opened[-1]
        with patch.object(formparsers, "SpooledTemporaryFile", spool):
            self.assertEqual(self.put(data=b"x" * (32 * 1024**2 + 1)).status_code, 413)
            self.assertTrue(opened[-1].closed)
            self.assertEqual(self.put(data=b"x" * (32 * 1024**2)).status_code, 201)
            self.assertTrue(opened[-1].closed)
        self.assertFalse(list(self.cfg.archive.glob(".atlas-*")))

    def test_pending_digest_mismatch_and_competing_content(self):
        with patch("src.clips.publish", side_effect=OSError("interruption")):
            self.assertEqual(self.put().status_code, 503)
        stage, = self.cfg.archive.glob(".atlas-*.part")
        stage.write_bytes(b"corrupted")
        repository.startup(self.cfg)
        self.assertTrue(stage.is_file())
        self.assertEqual(queries.count_events(cfg=self.cfg), 0)
        self.assertEqual(self.put().status_code, 503)
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(lambda data: self.put(data=data, eid="evt-2").status_code,
                                  [b"left", b"right"]))
        self.assertEqual(sorted(codes), [201, 409])

    def test_migration_rollback(self):
        self.legacy()
        self.legacy("evt-2")
        with connection(self.cfg) as db:
            db.execute("CREATE TRIGGER stop BEFORE INSERT ON events WHEN NEW.event_id='evt-2' "
                       "BEGIN SELECT RAISE(ABORT,'rollback test'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            migrate(self.cfg, apply=True)
        self.assertEqual(queries.count_events(cfg=self.cfg), 0)

    def test_query_plans(self):
        with connection(self.cfg) as db:
            cases = [
                ({}, "events_received"),
                ({"device_id":"test-01"}, "events_device"),
                ({"camera_id":"cam","started_from":"2026-01-01T00:00:00Z"}, "events_camera_time"),
                ({"event_type":"motion"}, "events_type"),
                ({"face":"Unknown"}, "observations_face"),
                ({"face":"Alberto"}, "observations_face"),
            ]
            for filters, index in cases:
                where, args = queries._filters(**filters)
                sql = "SELECT " + queries.FIELDS + " FROM events e" + where + queries.ORDER + " LIMIT ?"
                plan = db.execute("EXPLAIN QUERY PLAN " + sql, [*args,10])
                self.assertIn(index, str([r[3] for r in plan]))
            plan = db.execute("EXPLAIN QUERY PLAN SELECT * FROM observations WHERE event_id=?", ("evt-1",))
            self.assertIn("observations_event", str([r[3] for r in plan]))
