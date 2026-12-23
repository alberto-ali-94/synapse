#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif
#include "storage/event_store.h"
#include "storage/event_delivery.h"
#include "storage/recognition_recovery.h"
#include <errno.h>
#include <limits.h>
#include <stdint.h>
#include <pthread.h>
#include <sys/stat.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

static int checks;
#define CHECK(expr) do { \
    ++checks; \
    if (!(expr)) { \
        fprintf(stderr, "%s:%d: failed: %s\n", __FILE__, __LINE__, #expr); \
        exit(EXIT_FAILURE); \
    } \
} while (0)

static const char id[] = "evt-'α'";
static const char clip[] = "events/ingresso/filmato d'oggi.mp4";
static const char json[] = "{ \"face\": \"L'ospite \\\"È qui\\\" 日本\", \"n\": 2 }\n";
static const sqlite3_int64 timestamp = 5000000000LL;

static int empty(const StoredEvent *event)
{
    return !event->event_id && !event->clip_path && !event->metadata_json &&
           event->created_at == 0;
}

static int matches(const StoredEvent *event)
{
    return event->event_id && strcmp(event->event_id, id) == 0 &&
           event->clip_path && strcmp(event->clip_path, clip) == 0 &&
           event->metadata_json && strcmp(event->metadata_json, json) == 0 &&
           event->created_at == timestamp;
}

static void test_memory(void)
{
    sqlite3 *db = NULL;
    StoredEvent event = {0};
    event_store_free(NULL);
    event_store_free(&event);
    CHECK(empty(&event));
    CHECK(event_store_open(":memory:", NULL) == -1);
    CHECK(event_store_close(NULL) == -1);
    CHECK(event_store_init(NULL) == -1);
    CHECK(event_store_get(NULL, id, &event) == -1);
    CHECK(event_store_insert(NULL, id, clip, json, timestamp) == -1);

    const char *invalid[] = {NULL, ""};
    for (size_t i = 0; i < 2; ++i) {
        CHECK(event_store_open(invalid[i], &db) == -1 && db == NULL);
    }
    CHECK(event_store_open(":memory:", &db) == 0 && db != NULL);
    CHECK(event_store_open(":memory:", &db) == -1);

    /* Missing table forces prepare failures on a valid connection.
     * La tabella assente causa errori di preparazione su una connessione valida. */
    CHECK(event_store_get(db, id, &event) == -1 && empty(&event));
    CHECK(event_store_insert(db, id, clip, json, timestamp) == -1);
    CHECK(sqlite3_next_stmt(db, NULL) == NULL);
    CHECK(event_store_init(db) == 0);
    CHECK(event_store_init(db) == 0);
    CHECK(event_store_get(db, id, NULL) == -1);
    for (size_t i = 0; i < 2; ++i) {
        CHECK(event_store_get(db, invalid[i], &event) == -1 && empty(&event));
        CHECK(event_store_insert(db, invalid[i], clip, json, timestamp) == -1);
        CHECK(event_store_insert(db, id, invalid[i], json, timestamp) == -1);
        CHECK(event_store_insert(db, id, clip, invalid[i], timestamp) == -1);
    }
    CHECK(event_store_insert(db, id, clip, json, -1) == -1);
    CHECK(event_store_insert(db, id, clip, json, 0) == -1);
    CHECK(event_store_insert(db, id, clip, "{bad}", timestamp) == -1);
    CHECK(event_store_get(db, id, &event) == 1 && empty(&event));
    CHECK(sqlite3_next_stmt(db, NULL) == NULL);

    CHECK(event_store_insert(db, id, clip, json, timestamp) == 0);
    CHECK(event_store_insert(db, id, "other.mp4", "{}", 1) == -1);
    CHECK(event_store_insert(db, "other", clip, "{}", 1) == -1);
    CHECK(event_store_get(db, "' OR 1=1 --", &event) == 1 && empty(&event));
    CHECK(sqlite3_next_stmt(db, NULL) == NULL);
    CHECK(event_store_get(db, id, &event) == 0);
    CHECK(sqlite3_next_stmt(db, NULL) == NULL);
    CHECK(matches(&event));
    CHECK(event_store_get(db, id, &event) == -1 && matches(&event));
    event_store_free(&event);
    event_store_free(&event);
    CHECK(empty(&event));

    for (int i = 0; i < 1000; ++i) {
        CHECK(event_store_get(db, id, &event) == 0 && matches(&event));
        CHECK(sqlite3_next_stmt(db, NULL) == NULL);
        event_store_free(&event);
        CHECK(empty(&event));
    }

    /* Force a bind error without changing the schema.
     * Forza un errore di binding senza modificare lo schema. */
    char large_id[1024];
    memset(large_id, 'x', sizeof large_id - 1);
    large_id[sizeof large_id - 1] = '\0';
    int limit = sqlite3_limit(db, SQLITE_LIMIT_LENGTH, 512);
    CHECK(event_store_get(db, large_id, &event) == -1 && empty(&event));
    CHECK(sqlite3_next_stmt(db, NULL) == NULL);
    sqlite3_limit(db, SQLITE_LIMIT_LENGTH, limit);

    /* Fail after the first copy, then force a SELECT execution error via a view.
     * Fallisce dopo la prima copia, poi forza un errore di esecuzione tramite vista. */
    CHECK(sqlite3_exec(db, "UPDATE events SET clip_path = 'a' || char(0) || 'b'",
                       NULL, NULL, NULL) == SQLITE_OK);
    CHECK(event_store_get(db, id, &event) == -1 && empty(&event));
    CHECK(sqlite3_next_stmt(db, NULL) == NULL);
    CHECK(sqlite3_exec(db, "ALTER TABLE events RENAME TO source_events;"
                       "CREATE VIEW events AS SELECT event_id, clip_path, metadata_json,"
                       " abs(-9223372036854775808) AS created_at FROM source_events",
                       NULL, NULL, NULL) == SQLITE_OK);
    CHECK(event_store_get(db, id, &event) == -1 && empty(&event));
    CHECK(sqlite3_next_stmt(db, NULL) == NULL);
    CHECK(event_store_close(&db) == 0 && db == NULL);
    CHECK(event_store_close(&db) == 0);
}

/* macOS can retain WAL sidecars even after the last close.
 * Solo per database di test chiusi in directory temporanee. */
static void remove_test_db(const char *path)
{
    char sidecar[PATH_MAX];
    const char *suffixes[] = {"-shm", "-wal"};
    for (size_t i = 0; i < 2; ++i) {
        snprintf(sidecar, sizeof sidecar, "%s%s", path, suffixes[i]);
        CHECK(unlink(sidecar) == 0 || errno == ENOENT);
    }
    CHECK(unlink(path) == 0);
}

static void test_persistence(void)
{
    char directory[] = "/tmp/cerberus-store-XXXXXX";
    CHECK(mkdtemp(directory) != NULL);
    char path[sizeof directory + sizeof "/events.sqlite"];
    snprintf(path, sizeof path, "%s/events.sqlite", directory);

    sqlite3 *db = NULL;
    StoredEvent first = {0}, second = {0};
    CHECK(event_store_open(path, &db) == 0);
    CHECK(event_store_init(db) == 0);
    CHECK(event_store_insert(db, id, clip, json, timestamp) == 0);
    CHECK(event_store_get(db, id, &first) == 0);
    CHECK(sqlite3_next_stmt(db, NULL) == NULL);
    CHECK(event_store_close(&db) == 0 && db == NULL);
    CHECK(matches(&first));

    CHECK(event_store_open(path, &db) == 0);
    CHECK(event_store_init(db) == 0);
    CHECK(event_store_get(db, id, &second) == 0);
    CHECK(sqlite3_next_stmt(db, NULL) == NULL);
    CHECK(event_store_close(&db) == 0 && db == NULL);
    CHECK(first.event_id != second.event_id && first.clip_path != second.clip_path &&
          first.metadata_json != second.metadata_json);
    event_store_free(&first);
    CHECK(matches(&second));
    event_store_free(&second);
    CHECK(empty(&first) && empty(&second));
    remove_test_db(path);
    CHECK(rmdir(directory) == 0);
}

static sqlite3_int64 scalar(sqlite3 *db, const char *sql)
{
    sqlite3_stmt *stmt = NULL;
    CHECK(sqlite3_prepare_v2(db, sql, -1, &stmt, NULL) == SQLITE_OK);
    CHECK(sqlite3_step(stmt) == SQLITE_ROW);
    sqlite3_int64 value = sqlite3_column_int64(stmt, 0);
    CHECK(sqlite3_finalize(stmt) == SQLITE_OK);
    return value;
}

static void exec_ok(sqlite3 *db, const char *sql)
{
    CHECK(sqlite3_exec(db, sql, NULL, NULL, NULL) == SQLITE_OK);
}

static int deny_commit(void *context, int action, const char *arg, const char *unused,
                       const char *schema, const char *trigger)
{
    (void)context; (void)unused; (void)schema; (void)trigger;
    return action == SQLITE_TRANSACTION && strcmp(arg, "COMMIT") == 0 ? SQLITE_DENY : SQLITE_OK;
}

static void test_transactions(void)
{
    sqlite3 *db = NULL;
    CHECK(event_store_open_timeout(":memory:", &db, -1) == -1);
    CHECK(event_store_open(":memory:", &db) == 0);
    CHECK(scalar(db, "SELECT journal_mode='memory' FROM pragma_journal_mode") == 1);
    CHECK(scalar(db, "PRAGMA foreign_keys") == 1);
    CHECK(scalar(db, "PRAGMA synchronous") == 2);
    CHECK(scalar(db, "PRAGMA busy_timeout") == 100);
    CHECK(event_store_init(db) == 0);
    CHECK(event_store_insert(db, "old", "old.mp4", json, 20) == 0);
    CHECK(event_store_init(db) == 0);
    CHECK(scalar(db, "SELECT count(*) FROM event_delivery WHERE status='PENDING' "
                     "AND event_id='old' AND attempts=0 AND updated_at=20") == 1);

    const char *invalid[] = {
        "INSERT INTO event_delivery(event_id,updated_at) VALUES ('missing',1)",
        "UPDATE event_delivery SET status='TYPO'",
        "UPDATE event_delivery SET attempts=-1",
        "UPDATE event_delivery SET last_attempt_at=-1",
        "UPDATE event_delivery SET next_attempt_at=1",
        "UPDATE event_delivery SET updated_at=0",
        "UPDATE event_delivery SET delivered_at=1",
        "UPDATE event_delivery SET http_status=999",
        "UPDATE event_delivery SET status='RETRY', attempts=1,last_attempt_at=10"
    };
    for (size_t i = 0; i < sizeof invalid / sizeof *invalid; ++i) {
        CHECK(sqlite3_exec(db, invalid[i], NULL, NULL, NULL) == SQLITE_CONSTRAINT);
    }
    exec_ok(db, "DELETE FROM events");
    CHECK(scalar(db, "SELECT count(*) FROM event_delivery") == 0);

    exec_ok(db, "CREATE TRIGGER stop_delivery BEFORE INSERT ON event_delivery "
                "BEGIN SELECT RAISE(ABORT,'test failure'); END");
    CHECK(event_store_enqueue(db, id, clip, json, 10) == -1);
    CHECK(sqlite3_get_autocommit(db));
    CHECK(scalar(db, "SELECT count(*) FROM events") == 0);
    exec_ok(db, "DROP TRIGGER stop_delivery");
    CHECK(sqlite3_set_authorizer(db, deny_commit, NULL) == SQLITE_OK);
    CHECK(event_store_enqueue(db, id, clip, json, 10) == -1);
    CHECK(sqlite3_set_authorizer(db, NULL, NULL) == SQLITE_OK);
    CHECK(sqlite3_get_autocommit(db));
    CHECK(scalar(db, "SELECT count(*) FROM events") == 0);
    CHECK(scalar(db, "SELECT count(*) FROM event_delivery") == 0);
    exec_ok(db, "BEGIN");
    CHECK(event_store_enqueue(db, id, clip, json, 10) == -1);
    CHECK(!sqlite3_get_autocommit(db));
    exec_ok(db, "ROLLBACK");
    CHECK(event_store_enqueue(db, id, clip, "{", 10) == -1);
    CHECK(event_store_enqueue(db, id, clip, json, 10) == 0);
    CHECK(event_store_enqueue(db, id, clip, json, 11) == 1);
    CHECK(event_store_enqueue(db, id, "elsewhere", json, 10) == 2);
    CHECK(event_store_enqueue(db, "other", clip, json, 10) == 2);
    CHECK(event_store_enqueue(db, id, clip, "{}", 10) == 2);
    CHECK(scalar(db, "SELECT created_at FROM events") == 10);
    CHECK(scalar(db, "SELECT count(*) FROM event_delivery") == 1);
    StoredEvent event = {0};
    sqlite3_int64 attempt = 0;
    CHECK(event_delivery_retry(db, id, 1, 10, 500, NULL) == 1);
    CHECK(event_delivery_claim(db, 10, &event, &attempt) == 0 && attempt == 1);
    CHECK(!strcmp(event.metadata_json, json));
    event_store_free(&event);
    CHECK(event_delivery_delivered(db, id, attempt, 11, 500) == -1);
    CHECK(event_delivery_delivered(db, id, attempt, 11, 201) == 0);
    CHECK(event_delivery_failed(db, id, attempt, 12, 400, NULL) == 1);
    CHECK(event_store_enqueue(db, id, clip, json, 15) == 1);
    CHECK(event_store_init(db) == 0);
    CHECK(scalar(db, "SELECT status='DELIVERED' AND delivered_at=11 AND attempts=1 "
                     "AND http_status=201 FROM event_delivery") == 1);
    CHECK(event_delivery_claim(db, 99, &event, &attempt) == 1 && empty(&event));
    CHECK(sqlite3_next_stmt(db, NULL) == NULL);
    CHECK(event_store_close(&db) == 0);
}

static void test_retry(void)
{
    sqlite3 *db = NULL;
    CHECK(event_store_open(":memory:", &db) == 0);
    sqlite3_int64 due = -1;
    CHECK(event_delivery_next_due(NULL, &due) == -1);
    CHECK(event_delivery_next_due(db, NULL) == -1);
    CHECK(event_delivery_next_due(db, &due) == -1 && due == -1);
    CHECK(event_store_init(db) == 0);
    CHECK(event_delivery_next_due(db, &due) == 1 && due == -1);
    CHECK(event_store_enqueue(db, "later", "later", json, 20) == 0);
    CHECK(event_store_enqueue(db, "first", "first", json, 10) == 0);
    StoredEvent event = {0};
    sqlite3_int64 attempt = 0;
    CHECK(event_delivery_next_due(db, &due) == 0 && due == 10);
    CHECK(event_delivery_claim(db, 21, &event, &attempt) == 0);
    CHECK(!strcmp(event.event_id, "first"));
    CHECK(event_delivery_next_due(db, &due) == 0 && due == 20);
    CHECK(event_delivery_failed(db, "first", attempt, 22, 400, "permanent") == 0);
    CHECK(event_delivery_retry(db, "first", attempt, 22, 0, NULL) == 1);
    event_store_free(&event);
    const int delays[] = {5, 10, 20, 40, 80, 160, 300, 300};
    sqlite3_int64 now = timestamp;
    for (int i = 0; i < 8; ++i) {
        CHECK(event_delivery_claim(db, now, &event, &attempt) == 0);
        CHECK(!strcmp(event.event_id, "later") && attempt == i + 1);
        event_store_free(&event);
        CHECK(event_delivery_next_due(db, &due) == 0 && due == now + DELIVERY_LEASE_SECONDS);
        CHECK(event_delivery_retry(db, "later", attempt, now, 503, "not ready") == 0);
        now += delays[i];
        CHECK(event_delivery_next_due(db, &due) == 0 && due == now);
        CHECK(scalar(db, "SELECT next_attempt_at FROM event_delivery WHERE status='RETRY'") == now);
        CHECK(event_delivery_claim(db, now - 1, &event, &attempt) == 1);
    }
    CHECK(event_delivery_claim(db, INT64_MAX, &event, &attempt) == -1);
    CHECK(event_delivery_claim(db, INT64_MAX - 200, &event, &attempt) == 0);
    CHECK(event_delivery_retry(db, "later", attempt, INT64_MAX - 190, 0, NULL) == -1);
    CHECK(event_delivery_failed(db, "later", attempt, INT64_MAX - 190, 0, NULL) == 0);
    event_store_free(&event);
    CHECK(scalar(db, "SELECT count(*) FROM event_delivery WHERE status='FAILED'") == 2);
    CHECK(event_delivery_next_due(db, &due) == 1 && due == now);
    CHECK(sqlite3_next_stmt(db, NULL) == NULL);
    CHECK(event_store_close(&db) == 0);
}

typedef struct {
    sqlite3 *db;
    pthread_mutex_t *gate;
    StoredEvent event;
    sqlite3_int64 attempt;
    int result;
} Contestant;

static void *compete(void *arg)
{
    Contestant *worker = arg;
    if (pthread_mutex_lock(worker->gate) != 0) return arg;
    if (pthread_mutex_unlock(worker->gate) != 0) return arg;
    worker->result = event_delivery_claim(worker->db, 500, &worker->event, &worker->attempt);
    return NULL;
}

static void test_race(sqlite3 *a, sqlite3 *b)
{
    CHECK(event_store_enqueue(a, "race", "race.mp4", json, 499) == 0);
    pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
    pthread_t threads[2];
    Contestant workers[] = {{.db = a, .gate = &gate}, {.db = b, .gate = &gate}};
    CHECK(pthread_mutex_lock(&gate) == 0);
    for (int i = 0; i < 2; ++i) {
        CHECK(sqlite3_busy_timeout(workers[i].db, 2000) == SQLITE_OK);
        CHECK(pthread_create(&threads[i], NULL, compete, &workers[i]) == 0);
    }
    CHECK(pthread_mutex_unlock(&gate) == 0);
    int winners = 0;
    for (int i = 0; i < 2; ++i) {
        void *error = NULL;
        CHECK(pthread_join(threads[i], &error) == 0 && !error);
        if (workers[i].result == 0) {
            ++winners;
            CHECK(workers[i].attempt == 1 && !strcmp(workers[i].event.event_id, "race"));
            event_store_free(&workers[i].event);
        } else {
            CHECK(workers[i].result == 1 && empty(&workers[i].event));
        }
    }
    CHECK(winners == 1);
    CHECK(pthread_mutex_destroy(&gate) == 0);
    CHECK(scalar(a, "SELECT attempts FROM event_delivery WHERE event_id='race'") == 1);
}

static void test_wal(void)
{
    char dir[] = "/tmp/cerberus-wal-XXXXXX";
    CHECK(mkdtemp(dir) != NULL);
    char path[sizeof dir + 16];
    snprintf(path, sizeof path, "%s/events.db", dir);
    sqlite3 *a = NULL, *b = NULL;
    CHECK(event_store_open(path, &a) == 0);
    CHECK(event_store_init(a) == 0);
    CHECK(event_store_open_timeout(path, &b, 5) == 0);
    CHECK(scalar(a, "SELECT journal_mode='wal' FROM pragma_journal_mode") == 1);
    CHECK(scalar(b, "PRAGMA busy_timeout") == 5);
    CHECK(scalar(a, "PRAGMA busy_timeout") == 100);
    CHECK(scalar(b, "PRAGMA foreign_keys") == 1);
    CHECK(scalar(b, "PRAGMA synchronous") == 2);

    StoredEvent event = {0};
    sqlite3_int64 attempt = 0;
    exec_ok(a, "BEGIN IMMEDIATE");
    CHECK(event_store_enqueue(b, id, clip, json, 1) == -1);
    CHECK(sqlite3_errcode(b) == SQLITE_BUSY);
    CHECK(event_delivery_claim(b, 10, &event, &attempt) == -1);
    CHECK(sqlite3_get_autocommit(b) && empty(&event));
    CHECK(scalar(b, "SELECT count(*) FROM events") == 0);
    exec_ok(a, "ROLLBACK");
    CHECK(event_store_enqueue(b, id, clip, json, 1) == 0);
    CHECK(event_delivery_claim(a, 10, &event, &attempt) == 0 && attempt == 1);
    event_store_free(&event);
    CHECK(event_delivery_claim(b, 10, &event, &attempt) == 1);
    CHECK(event_delivery_recover(b, 10 + DELIVERY_LEASE_SECONDS - 1) == 0);
    CHECK(event_delivery_claim(b, 10 + DELIVERY_LEASE_SECONDS, &event, &attempt) == 1);
    CHECK(sqlite3_next_stmt(a, NULL) == NULL);
    CHECK(event_store_close(&a) == 0);
    CHECK(event_store_close(&b) == 0);

    CHECK(event_store_open(path, &b) == 0);
    CHECK(event_store_init(b) == 0);
    sqlite3_int64 now = 10 + DELIVERY_LEASE_SECONDS;
    CHECK(event_delivery_delivered(b, id, 1, now, 200) == 1);
    CHECK(event_delivery_recover(b, now) == 0);
    CHECK(event_delivery_claim(b, now, &event, &attempt) == 0 && attempt == 2);
    CHECK(!strcmp(event.metadata_json, json));
    event_store_free(&event);
    CHECK(event_delivery_delivered(b, id, 1, now, 200) == 1);
    CHECK(event_delivery_delivered(b, id, 2, now, 200) == 0);
    CHECK(event_store_open(path, &a) == 0);
    test_race(a, b);
    CHECK(sqlite3_next_stmt(a, NULL) == NULL && sqlite3_get_autocommit(a));
    CHECK(event_store_close(&a) == 0);
    CHECK(sqlite3_next_stmt(b, NULL) == NULL && sqlite3_get_autocommit(b));
    CHECK(event_store_close(&b) == 0);
    remove_test_db(path);
    CHECK(rmdir(dir) == 0);
}

static void test_recovery(void)
{
    char cwd[PATH_MAX], dir[] = "/tmp/cerberus-recovery-XXXXXX";
    CHECK(getcwd(cwd, sizeof cwd) != NULL);
    CHECK(mkdtemp(dir) != NULL && chdir(dir) == 0);
    CHECK(mkdir("data", 0700) == 0 && mkdir(RECOGNITION_DIR, 0700) == 0);
    const char *folder = "custom archive/evt-20261219140200";
    const char *start = "2026-12-19T14:02:00Z";
    CHECK(mkdir("custom archive", 0700) == 0 && mkdir(folder, 0700) == 0);
    char path[PATH_MAX];
    snprintf(path, sizeof path, "%s/%s/clip.mp4", dir, folder);
    sqlite3 *db = NULL, *locker = NULL;
    const char *store = "data/cerberus.db";
    CHECK(event_store_open(store, &db) == 0 && event_store_init(db) == 0);
    RecognitionJob *first = NULL, *last = NULL;
    CHECK(recognition_track(path, "dev", "cam", start) == 0);
    CHECK(recognition_recover(db, "dev", "cam", &first, &last) == 0 && !first);
    FILE *file = fopen(path, "wb");
    CHECK(file != NULL && fputs("test clip", file) >= 0 && fclose(file) == 0);
    CHECK(recognition_recover(db, "other", "cam", &first, &last) == 0 && !first);
    CHECK(recognition_recover(db, "dev", "cam", &first, &last) == 0 && first == last);
    CHECK(first && !strcmp(first->started_at, start) && !strcmp(first->clip_path, path));
    CHECK(event_store_open(store, &locker) == 0);
    exec_ok(locker, "BEGIN IMMEDIATE");
    CHECK(recognition_commit(db, first, json) == -1);
    CHECK(access(path, F_OK) == 0 && scalar(db, "SELECT count(*) FROM events") == 0);
    exec_ok(locker, "ROLLBACK");
    CHECK(event_store_close(&locker) == 0);
    remove_recognition_job(&first, &last);
    CHECK(event_store_close(&db) == 0);

    CHECK(event_store_open(store, &db) == 0 && event_store_init(db) == 0);
    CHECK(recognition_recover(db, "dev", "cam", &first, &last) == 0 && first);
    CHECK(recognition_commit(db, first, json) == 0);
    remove_recognition_job(&first, &last);
    StoredEvent stored = {0};
    CHECK(event_store_get(db, "evt-20261219140200", &stored) == 0);
    CHECK(!strcmp(stored.clip_path, path) && !strcmp(stored.metadata_json, json));
    event_store_free(&stored);
    /* Simulate a crash after commit but before ticket removal. */
    CHECK(recognition_track(path, "dev", "cam", start) == 0);
    CHECK(recognition_recover(db, "dev", "cam", &first, &last) == 0 && !first);
    CHECK(scalar(db, "SELECT count(*) FROM event_delivery WHERE status='PENDING'") == 1);
    CHECK(access(path, F_OK) == 0 && sqlite3_next_stmt(db, NULL) == NULL);
    CHECK(event_store_close(&db) == 0);
    remove_test_db(store);
    CHECK(unlink(path) == 0 && rmdir(folder) == 0 && rmdir("custom archive") == 0);
    CHECK(rmdir(RECOGNITION_DIR) == 0 && rmdir("data") == 0);
    CHECK(chdir(cwd) == 0 && rmdir(dir) == 0);
}

int main(void)
{
    test_memory();
    test_persistence();
    test_transactions();
    test_retry();
    test_wal();
    test_recovery();
    printf("Event Store: %d checks, 0 failures\n", checks);
    return EXIT_SUCCESS;
}
