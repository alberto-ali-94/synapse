# Cerberus event store

Run commands from `cerberus/`. See [camera setup](../README.md#camera-setup-and-launch) for configuration.

Run from `cerberus/`. The recorder creates `data/`, opens `data/cerberus.db`
and initializes the schema before launching camera processes. Initialization
failure stops startup. Keep this directory on a local writable filesystem,
even when the optional archive root points to another disk. The database and
its WAL and shared-memory files must stay together. Use a single recorder
per data directory.

The [storage API](../include/storage/event_store.h) requests and verifies WAL,
foreign keys and `synchronous=FULL` for each disk connection. In-memory tests
use the memory journal. `event_store_open()` sets a 100 ms busy timeout.
`event_store_open_timeout()` accepts a separate timeout in milliseconds for
another connection. WAL permits concurrent readers and one writer. The
timeout bounds lock waits, not disk flush latency.

### Schema and transactions

- `events` stores the primary key `event_id`, unique `clip_path`, original
  `metadata_json` text checked by `json_valid()`, and integer `created_at`.
  Cerberus validates the recognition contract before storing the exact Python
  output, including any trailing newline. Creation time is the insertion time
  in UTC Unix seconds. The clip start remains in the JSON as `started_at`.
- `event_delivery` has one row per queued event. Its primary key references
  `events.event_id` with `ON DELETE CASCADE`. It stores `status`, `attempts`,
  `last_attempt_at`, `next_attempt_at`, `delivered_at`, `http_status`,
  `last_error` and `updated_at`. All queue timestamps use UTC Unix seconds.
  Partial indexes cover ready work and expiring leases.
- `event_store_init()` creates missing tables and indexes and backfills
  missing deliveries as `PENDING` without changing existing delivery states.
  Legacy rows keep their original paths and metadata. Verify their paths
  and compatibility before using them for delivery.

`event_store_enqueue()` uses `BEGIN IMMEDIATE`, checks for conflicts, inserts
the event and its pending delivery, then commits. On failure it rolls back
any transaction it started that remains active. A rollback failure is logged
and the connection should be discarded. Return codes are 0 for a new event,
1 for an exact ID, path and JSON replay, 2 for a conflict and -1 for a
technical error. Replays preserve the first creation time and delivery state.
The lower-level `event_store_insert()` still inserts only an event.

Pass a zero-initialized `StoredEvent` to `event_store_get()`. It returns 0
for a match, 1 for absence and -1 on error. The caller owns the returned
strings even after closing the connection. Call `event_store_free()` before
reusing the result.

### Delivery state machine

The [delivery API](../include/storage/event_delivery.h) operates on a separate
connection per worker. Call it outside any caller-owned transaction.

| Operation | Effect |
|---|---|
| `event_delivery_claim()` | Atomically select one ready `PENDING` or due `RETRY` row by availability time and event ID. Change it to `UPLOADING`, increment `attempts` and return an owned event and attempt number. |
| `event_delivery_delivered()` | Record a 2xx response and set `DELIVERED` and `delivered_at`. |
| `event_delivery_retry()` | Set `RETRY` and schedule the next attempt after 5, 10, 20, 40, 80, 160 or 300 seconds, capped at 300. |
| `event_delivery_failed()` | Record a permanent `FAILED` outcome. |
| `event_delivery_recover()` | Return expired `UPLOADING` rows to `RETRY` with immediate eligibility. |

An attempt holds a 120-second lease starting at `last_attempt_at`. Completion
requires the same event ID and attempt number within the lease. A stale
worker cannot acknowledge another worker's attempt. Claim returns 1 for
an empty queue. Outcome updates return 1 for a stale or invalid transition.
Both return 0 on success and -1 on error. Error reports can use HTTP status
0 for no response. Terminal rows remain terminal.

A future worker must call recovery at startup and periodically and keep
work within the lease. Clock changes affect deadlines. A lease protects
local state but cannot ensure exactly-once remote delivery after a crash.
No uploader, network requests or background retry loop are implemented.

### Clip paths and restart recovery

Cerberus resolves the archive root to an absolute path after creating it.
The event ID is the immediate parent directory of the current FIFO job's
`clip.mp4`. A separate process can open the saved absolute path irrespective
of its working directory. Keep mounts stable. Interpret any relative paths
from older records against the original `cerberus/` directory.

Before publishing an MP4, Cerberus writes and syncs a small recovery ticket
in `data/recognition/<event_id>`. It holds the device ID, camera ID, original
UTC clip start and absolute path. It contains no recognition result or
delivery state. The recorder removes it only after a successful database
commit or an identical replay.

- Startup checks tickets in event ID order. A committed event with the same
  path only needs ticket cleanup. A published clip with a matching source
  and known start goes back into the recognition FIFO.
- Python failure, invalid output, a busy writer or an unsuccessful commit
  leaves the MP4 and ticket available for the next startup. Valid stdout
  alone does not confirm persistence. Reanalysis can produce different
  results if models or gallery data have changed.
- An absent file, missing start, different source or conflicting event
  requires investigation. Restore the original mount and configuration
  before restarting. No timestamp or recognition result is fabricated.
- A crash before publication may leave an incomplete ticket, an empty
  directory or a staging file. Staging files are never assumed complete.
  If ticket creation or publication fails, the recorder logs the retained
  staging path and stops. Review these files manually. Older clips without
  tickets, lost tickets and missing media cannot be reconstructed by this
  mechanism. MP4 publication and SQLite commit are separate durability
  boundaries. Protect both the archive and the local data directory.

Run `make test-event-store` for the [SQLite suite](../tests/test_event_store.c)
or `make test` for both suites. The storage tests use memory and isolated
temporary directories, including independent WAL connections and competing
threads. Negative tests deliberately log errors. To run both with sanitizers:

```sh
make clean
make -j4 test CFLAGS="-g -fsanitize=address,undefined -fno-sanitize-recover=all"
make clean
```
