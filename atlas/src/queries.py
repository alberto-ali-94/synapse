"""Read-only, JSON-serializable application views. No transport or arbitrary SQL."""
from src.database import connection, settings
from src.metadata import utc

MAX_RESULTS = 100
FIELDS = """e.event_id,e.device_id,e.camera_id,e.schema_version,e.event_type,
            e.started_at,e.duration_ms,e.recognition_status,e.received_at"""
ORDER = " ORDER BY e.received_at DESC,e.event_id DESC"


def _filters(device_id=None, camera_id=None, event_type=None, face=None,
             started_from=None, started_before=None):
    predicates, params = [], []
    for field, value in (("device_id", device_id), ("camera_id", camera_id),
                         ("event_type", event_type), ("face", face)):
        if value is not None:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"Invalid {field}")
            if field == "face":
                predicates.append("e.event_id IN (SELECT event_id FROM observations WHERE face=?)")
            else:
                predicates.append(f"e.{field}=?")
            params.append(value)
    if started_from is not None:
        predicates.append("e.started_at>=?")
        params.append(utc(started_from))
    if started_before is not None:
        predicates.append("e.started_at<?")
        params.append(utc(started_before))
    if started_from and started_before and started_from >= started_before:
        raise ValueError("Empty or reversed interval")
    return (" WHERE " + " AND ".join(predicates) if predicates else ""), params


def _results(db, sql, params):
    events = {row["event_id"]: dict(row, observations=[]) for row in db.execute(sql, params)}
    if events:
        markers = ",".join("?" for _ in events)
        rows = db.execute(f"""SELECT event_id,face,first_seen_seconds,last_seen_seconds,detection_count
                              FROM observations WHERE event_id IN ({markers})
                              ORDER BY event_id,observation_id""", tuple(events))
        for row in rows:
            summary = dict(row)
            events[summary.pop("event_id")]["observations"].append(summary)
    return list(events.values())


def _read(cfg, sql, params):
    with connection(cfg or settings(), readonly=True) as db:
        db.execute("BEGIN")
        return _results(db, sql, params)


def get_event_by_id(event_id: str, *, cfg=None):
    rows = _read(cfg, f"SELECT {FIELDS} FROM events e WHERE e.event_id=?", (event_id,))
    return rows[0] if rows else None


def get_last_cerberus_event(*, cfg=None):
    rows = _read(cfg, f"SELECT {FIELDS} FROM events e WHERE e.schema_version=1{ORDER} LIMIT 1", ())
    return rows[0] if rows else None


def search_events(*, cfg=None, limit=25, **filters):
    if type(limit) is not int or not 1 <= limit <= MAX_RESULTS:
        raise ValueError(f"limit must be between 1 and {MAX_RESULTS}")
    where, params = _filters(**filters)
    return _read(cfg, f"SELECT {FIELDS} FROM events e{where}{ORDER} LIMIT ?", [*params, limit])


def count_events(*, cfg=None, **filters):
    where, params = _filters(**filters)
    with connection(cfg or settings(), readonly=True) as db:
        return db.execute("SELECT count(*) FROM events e" + where, params).fetchone()[0]
