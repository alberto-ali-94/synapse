"""Wire validation independent of Cerberus. Keep raw text for storage."""
import json
import math
import re
import sys
from datetime import datetime


class InvalidMetadata(ValueError):
    pass


class MalformedJSON(InvalidMetadata):
    pass


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidMetadata("Duplicate JSON key")
        result[key] = value
    return result


def _number(token):
    value = float(token)
    if not math.isfinite(value):
        raise InvalidMetadata("Non-finite number")
    return value


def _text(value, name):
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise InvalidMetadata(f"{name} must be a nonblank string")
    return value


def _integer(value, name, minimum):
    if type(value) not in (int, float) or not value.is_integer() or not minimum <= value < 2**63:
        raise InvalidMetadata(f"Invalid {name}")


def utc(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", value):
        raise InvalidMetadata("Expected UTC timestamp YYYY-MM-DDTHH:MM:SSZ")
    try:
        datetime.fromisoformat(value)
    except ValueError as exc:
        raise InvalidMetadata("Invalid UTC timestamp") from exc
    return value


def _recognition(value):
    if not isinstance(value, dict) or value.get("status") not in ("completed", "failed"):
        raise InvalidMetadata("Invalid recognition status")
    items = value.get("observations")
    if not isinstance(items, list) or (value["status"] == "failed" and items):
        raise InvalidMetadata("Invalid observations")
    for item in items:
        if not isinstance(item, dict):
            raise InvalidMetadata("Observation must be an object")
        _text(item.get("face"), "face")
        frames, times = item.get("frame_index"), item.get("timestamp_seconds")
        if not isinstance(frames, list) or not frames or not isinstance(times, list) or len(frames) != len(times):
            raise InvalidMetadata("Expected matching, nonempty frame and timestamp arrays")
        for frame in frames:
            _integer(frame, "frame_index", 0)
        for t in times:
            # Arbitrary-precision Python integers must also fit a SQLite REAL.
            if t is not None and (type(t) not in (int, float) or not 0 <= t <= sys.float_info.max):
                raise InvalidMetadata("Invalid timestamp_seconds")


def parse(raw: str, *, legacy_archive=False) -> dict:
    try:
        doc = json.loads(raw, object_pairs_hook=_object, parse_float=_number, parse_constant=_number)
        # Reject unpaired surrogates, including escaped ones in extension fields.
        json.dumps(doc, ensure_ascii=False, allow_nan=False).encode("utf-8")
    except InvalidMetadata:
        raise
    except (ValueError, RecursionError) as exc:
        raise MalformedJSON("Metadata is not valid JSON") from exc
    if not isinstance(doc, dict):
        raise InvalidMetadata("Metadata must be a JSON object")
    if "schema_version" not in doc:
        if doc.keys() & {"device_id", "camera_id", "recognition", "duration_ms", "started_at"}:
            raise InvalidMetadata("Missing schema_version")
        if "type" in doc and "tipo" in doc:
            raise InvalidMetadata("Ambiguous event type")
        key = "tipo" if legacy_archive and "tipo" in doc else "type"
        _text(doc.get(key), key)
        return doc

    _integer(doc["schema_version"], "schema_version", 1)
    if doc["schema_version"] != 1 or doc.get("type") != "motion" or "tipo" in doc:
        raise InvalidMetadata("Unsupported event schema or type")
    for key in ("device_id", "camera_id"):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", _text(doc.get(key), key)):
            raise InvalidMetadata(f"Invalid {key}")
    utc(doc.get("started_at"))
    if "duration_ms" not in doc:
        raise InvalidMetadata("Missing duration_ms")
    if doc["duration_ms"] is not None:
        _integer(doc["duration_ms"], "duration_ms", 1)
    _recognition(doc.get("recognition"))
    return doc


def observations(doc):
    for item in doc.get("recognition", {}).get("observations", []):
        known = [t for t in item["timestamp_seconds"] if t is not None]
        yield item["face"], min(known, default=None), max(known, default=None), len(item["frame_index"])
