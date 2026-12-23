<p align="center">
  <img src="../docs/images/atlas.png" width="160" height="160" alt="The Titan Atlas carrying the globe on his shoulders">
</p>

<h1 align="center">ATLAS</h1>

Atlas accepts event uploads with FastAPI. It keeps original metadata text and clip
digests in local SQLite and MP4 bytes in the local archive. Run the commands below
from the Atlas project directory with Python 3.14 and the locked dependencies.
The storage layer requires SQLite with JSON functions, STORED generated columns
and WAL. The migration was verified with SQLite 3.53.1.

## Quick start

From `atlas/`, install the locked environment with uv and start a local server.

```sh
uv sync --frozen
.venv/bin/python -m uvicorn src.main:app --host 127.0.0.1 --port 8000
```

Keep the listener on loopback. For [Cerberus delivery](../cerberus/README.md#start-the-uploader-and-recorder), expose the route through a private HTTPS reverse proxy. Preserve the PUT method, event path and multipart body. Set `UPLOAD_URL` on the recorder to the proxy’s HTTPS base URL.

In another terminal, try a disposable MP4 with an unused event ID. This writes
a persistent event. For isolated verification, run the [tests](#tests) instead.

```sh
curl --fail-with-body --request PUT http://127.0.0.1:8000/events/evt-1001 \
  --form-string 'metadata={"type":"motion"}' --form 'clip=@test.mp4'
```

See [storage and recovery](docs/storage.md) for the schema, locking,
[offline migration](docs/storage.md#offline-migration) and [backups](docs/storage.md#backup-and-restore).

## Upload contract

`PUT /events/{event_id}` takes multipart fields `metadata` (JSON text) and
`clip` (MP4 file). IDs match `evt-[0-9]+`. Atlas computes a SHA-256 digest while staging the video and stores the original metadata text alongside the event record.

A typical Cerberus event with a completed recognition pass looks like this.

```json
{
  "schema_version": 1,
  "device_id": "cerberus-01",
  "camera_id": "main_camera",
  "type": "motion",
  "started_at": "2026-12-20T14:02:00Z",
  "duration_ms": 4000,
  "recognition": {"status": "completed", "observations": []}
}
```

Set `schema_version` to the number `1`. Use ASCII device and camera IDs containing
letters, digits, underscores or hyphens. Supply type `motion`, a valid UTC start
like `2026-12-20T14:02:00Z`, and a positive integral duration in milliseconds
or JSON null. Recognition requires a status and an observations array.
`completed` allows zero or more observations. `failed` requires zero.
Each observation requires a nonblank face, nonempty nonnegative integral
frame indices and equally many nonnegative seconds or nulls. Use `frame_index` and `timestamp_seconds` for these parallel arrays.

The [standalone upload client](../cerberus/tests/upload_client_cli.c) uses the compact unversioned format `{"type":"motion"}`. Include `schema_version` when sending device, camera, timing or recognition fields. The offline importer also recognizes the historical `tipo` field.

### What happens on a retry?

![A new ID returns 201. Repeating the same event returns 200. Reusing the ID for different content returns 409.](../docs/images/upload.svg)

For the [quick start](#quick-start), repeat the same curl command with the same file. If the first request created `evt-1001`, the retry returns HTTP 200 and leaves the original clip intact. Add `--include` to curl to see the status line.

| HTTP | Meaning |
| --- | --- |
| 201 | Created, returns event_id, metadata, clip_upload and clip_bytes |
| 200 | Identical replay, returns event_id |
| 409 | ID conflict or unregistered directory already present |
| 400 | Malformed JSON or invalid request framing |
| 413 | Request too large |
| 422 | Invalid ID, missing fields, empty clip or contract violation |
| 503 | Storage unavailable, busy or inconsistent |

An identical event has the same ID, equal decoded JSON objects (key order
and whitespace are immaterial) and equal SHA-256. Arrays retain their order.
The first accepted JSON text stays intact. IDs remain globally unique.

## Internal reads

![Atlas links SQLite metadata and the archived clip by event ID. Internal queries read summaries from SQLite.](../docs/images/storage.svg)

For `evt-1001`, Atlas stores the video at `event/evt-1001/clip.mp4`. Use `get_event_by_id("evt-1001")` to retrieve its summary.

`src.queries` returns JSON-serializable event summaries with observation
summaries. Paths, digests and raw internal records are omitted.

| Python function | Result |
| --- | --- |
| `get_event_by_id(event_id)` | One summary or None |
| `get_last_cerberus_event()` | Latest version 1 summary or None |
| `search_events(limit=25, **filters)` | List of up to 1–100 requested events, empty on no matches |
| `count_events(**filters)` | Total matching events, including zero, independent of search limit |

Use exact `device_id`, `camera_id`, `event_type` and `face` filters, plus
inclusive `started_from` and exclusive `started_before` in UTC with whole
seconds and a trailing Z. Results sort by received_at descending, then
event_id descending lexically. Unknown receipt times sort last. A face match selects an event once and returns all its observations.

## Tests

Use a development environment with pytest installed, or run the same cases
with Python's built-in runner. Both use temporary disk databases and local
in-process ASGI requests. Neither command starts a network listener.

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
```

## Layout

| File | Responsibility |
| --- | --- |
| `src/main.py` | FastAPI factory, lifespan, upload responses |
| `src/middleware.py` | Request size checks and incomplete multipart detection |
| `src/database.py` | Paths, per-operation connections, explicit transactions |
| `src/schema.py` | Authoritative DDL and schema upgrades |
| `src/metadata.py` | Independent contract validation and observation summaries |
| `src/clips.py` | Locks, staging, hashing, publication and cleanup |
| `src/repository.py` | Event writes, duplicate detection and reconciliation |
| `src/migrate.py` | Offline archive inspection, backup and additive import |
| `src/queries.py` | Parameterized internal read operations |
| `tests/test_atlas.py` | Isolated storage and in-process HTTP tests |
| `data/atlas.db` | Operational database, created on startup or first import |
| `event/evt-<digits>/clip.mp4` | Published video, addressed relative to the archive |

## Proposed implementations

- [ ] Expose authenticated, read-only event search for Nova using the existing query functions.
- [ ] Add per-recorder authentication for uploads.
- [ ] Coordinate device-specific event identifiers with Cerberus and add migration tests.
