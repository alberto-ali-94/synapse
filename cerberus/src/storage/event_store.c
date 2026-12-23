#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "storage/event_store.h"
#include "store_internal.h"

/** @brief Executes SQL and reports SQLite errors. Returns 0 or -1 on error.
 * Esegue comandi SQL e segnala gli errori SQLite. Restituisce 0 o -1 in caso di errore. */
static int execute(sqlite3 *db, const char *sql, const char *operation)
{
    int rc = sqlite3_exec(db, sql, NULL, NULL, NULL);
    if (rc != SQLITE_OK) {
        fprintf(stderr, "%s failed (%d): %s\n", operation, rc, sqlite3_errmsg(db));
        return -1;
    }
    return 0;
}

/** @brief Starts an immediate SQLite write transaction. Returns 0 or -1 on error.
 * Avvia una transazione di scrittura SQLite IMMEDIATE. Restituisce 0 o -1 in caso di errore. */
int store_begin(sqlite3 *db)
{
    return execute(db, "BEGIN IMMEDIATE", "BEGIN IMMEDIATE");
}

/** @brief Rolls back an active transaction. Returns 0 if already in autocommit mode or if rollback succeeds.
 * Annulla una transazione attiva. Restituisce 0 se la connessione è già in modalità autocommit o se il rollback riesce. */
static int rollback(sqlite3 *db)
{
    if (sqlite3_get_autocommit(db)) return 0;
    if (execute(db, "ROLLBACK", "ROLLBACK") < 0) {
        fprintf(stderr, "Event store: discard this connection before further writes\n");
        return -1;
    }
    return 0;
}

/** @brief Commits a transaction if requested, otherwise rolls it back. Returns 0 only on successful commit.
 * Conferma una transazione se richiesto, altrimenti esegue il rollback. Restituisce 0 solo se il commit riesce. */
int store_finish(sqlite3 *db, int commit)
{
    if (commit && execute(db, "COMMIT", "COMMIT") == 0) return 0;
    rollback(db);
    return -1;
}

/** @brief Executes and finalizes a prepared write statement, returning the number of changed rows or -1 on error.
 * Esegue e finalizza uno statement di scrittura preparato, restituendo il numero di righe modificate o -1 in caso di errore. */
int store_write(sqlite3 *db, sqlite3_stmt *stmt, int rc, const char *operation)
{
    if (rc == SQLITE_OK) rc = sqlite3_step(stmt);
    int changes = -1;
    if (rc == SQLITE_DONE) {
        changes = sqlite3_changes(db);
    } else {
        fprintf(stderr, "%s failed (%d): %s\n", operation, rc, sqlite3_errmsg(db));
    }
    rc = sqlite3_finalize(stmt);
    if (changes >= 0 && rc != SQLITE_OK) {
        fprintf(stderr, "%s finalize failed (%d): %s\n", operation, rc, sqlite3_errmsg(db));
        return -1;
    }
    return changes;
}

/** @brief Verifies journal mode, foreign key enforcement, FULL synchronous mode and the busy timeout.
 * Verifica la modalità journal, i vincoli di chiave esterna, la sincronizzazione FULL e il timeout di attesa. */
static int verify_settings(sqlite3 *db, int timeout_ms)
{
    const char *filename = sqlite3_db_filename(db, "main");
    const char *expected = filename && *filename ? "wal" : "memory";
    sqlite3_stmt *stmt = NULL;
    const char *check = "SELECT journal_mode, foreign_keys, synchronous, timeout "
                        "FROM pragma_journal_mode, pragma_foreign_keys, "
                        "pragma_synchronous, pragma_busy_timeout";
    int rc = sqlite3_prepare_v2(db, check, -1, &stmt, NULL);
    if (rc == SQLITE_OK) rc = sqlite3_step(stmt);
    const char *mode = rc == SQLITE_ROW ? (const char *)sqlite3_column_text(stmt, 0) : NULL;
    int ok = mode && sqlite3_stricmp(mode, expected) == 0 &&
             sqlite3_column_int(stmt, 1) == 1 && sqlite3_column_int(stmt, 2) == 2 &&
             sqlite3_column_int(stmt, 3) == timeout_ms;
    if (!ok) {
        fprintf(stderr, "Event store: cannot verify %s, foreign keys, FULL sync and %d ms timeout: %s\n",
                expected, timeout_ms, sqlite3_errmsg(db));
    }
    return sqlite3_finalize(stmt) == SQLITE_OK && ok ? 0 : -1;
}

/** @brief Opens or creates the event database with a 100 ms busy timeout.
 * Apre o crea il database degli eventi con un timeout di attesa di 100 ms. */
int event_store_open(const char *path, sqlite3 **db)
{
    return event_store_open_timeout(path, db, 100);
}

/** @brief Opens or creates the database and verifies SQLite settings with the specified busy timeout.
 * Apre o crea il database e verifica le impostazioni SQLite con il timeout di attesa specificato. */
int event_store_open_timeout(const char *path, sqlite3 **db, int timeout_ms)
{
    if (timeout_ms < 0) {
        fprintf(stderr, "Invalid SQLite busy timeout\n");
        return -1;
    }
    if (db == NULL){
        fprintf(stderr, "Error: **db is null\n");
        return -1;
    }
    if (*db != NULL){
        fprintf(stderr,"Connection already available\n");
        return -1;
    }
    if(path == NULL || path[0]=='\0'){
        fprintf(stderr,"DB path not valid\n");
        return -1;
    }

    int rc = sqlite3_open(path, db);

    if(rc == SQLITE_OK){
        if (sqlite3_busy_timeout(*db, timeout_ms) != SQLITE_OK ||
            execute(*db, "PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;"
                         "PRAGMA synchronous=FULL;", "Configure SQLite") < 0 ||
            verify_settings(*db, timeout_ms) < 0) {
            event_store_close(db);
            return -1;
        }
        return 0;
    }
    if(*db != NULL){
        fprintf(stderr,"Error during the creation of the connection: %s\n", sqlite3_errmsg(*db));
        event_store_close(db);
        return -1;
    }
    fprintf(stderr,"Error during the creation of the connection: %s\n",sqlite3_errstr(rc));
    return -1;

}

/** @brief Closes the database and resets the handle to NULL on success.
 * Chiude il database e reimposta il puntatore a NULL in caso di successo. */
int event_store_close(sqlite3 **db){

    if (db == NULL){
        fprintf(stderr,"Pointer not valid\n");
        return -1;
    }
    if (*db == NULL){
        printf("Connection already closed\n");
        return 0;
    }
    int rc = sqlite3_close(*db);
    if (rc == SQLITE_OK){
        *db = NULL;
        printf("Connection closed\n");
        return 0;
    }
    fprintf(stderr,"Error while closing the connection: %s\n",sqlite3_errstr(rc));
    return -1;
}

/** @brief Creates the event and delivery tables and indexes, queuing existing events that have no delivery entry.
 * Crea le tabelle e gli indici degli eventi e delle consegne, accodando gli eventi esistenti privi di una voce di consegna. */
int event_store_init(sqlite3 *db){
    if (db == NULL){
        fprintf(stderr,"Error, Database pointer null\n");
        return -1;
    }

    const char *sql =
        "CREATE TABLE IF NOT EXISTS events ("
        "event_id TEXT PRIMARY KEY NOT NULL,"
        "clip_path TEXT NOT NULL UNIQUE,"
        "metadata_json TEXT NOT NULL CHECK(json_valid(metadata_json)),"
        "created_at INTEGER NOT NULL);"
        "CREATE TABLE IF NOT EXISTS event_delivery ("
        "event_id TEXT PRIMARY KEY NOT NULL REFERENCES events(event_id) ON DELETE CASCADE,"
        "status TEXT NOT NULL DEFAULT 'PENDING' CHECK(status IN "
            "('PENDING','UPLOADING','RETRY','DELIVERED','FAILED')),"
        "attempts INTEGER NOT NULL DEFAULT 0 CHECK(typeof(attempts)='integer' AND attempts>=0),"
        "last_attempt_at INTEGER CHECK(last_attempt_at IS NULL OR "
            "(typeof(last_attempt_at)='integer' AND last_attempt_at>0 AND last_attempt_at<=updated_at)),"
        "next_attempt_at INTEGER CHECK(next_attempt_at IS NULL OR "
            "(typeof(next_attempt_at)='integer' AND next_attempt_at>=updated_at)),"
        "delivered_at INTEGER CHECK(delivered_at IS NULL OR "
            "(typeof(delivered_at)='integer' AND delivered_at BETWEEN last_attempt_at AND updated_at)),"
        "http_status INTEGER CHECK(http_status IS NULL OR "
            "(typeof(http_status)='integer' AND http_status BETWEEN 100 AND 599)),"
        "last_error TEXT,"
        "updated_at INTEGER NOT NULL CHECK(typeof(updated_at)='integer' AND updated_at>0),"
        "CHECK((status='PENDING')=(attempts=0)),"
        "CHECK((attempts=0)=(last_attempt_at IS NULL)),"
        "CHECK((status='RETRY')=(next_attempt_at IS NOT NULL)),"
        "CHECK((status='DELIVERED')=(delivered_at IS NOT NULL)));"
        "CREATE INDEX IF NOT EXISTS delivery_ready ON event_delivery("
        "coalesce(next_attempt_at,updated_at),event_id) WHERE status IN ('PENDING','RETRY');"
        "CREATE INDEX IF NOT EXISTS delivery_leases ON event_delivery(last_attempt_at) "
        "WHERE status='UPLOADING';"
        "INSERT INTO event_delivery(event_id,updated_at) "
        "SELECT e.event_id,CASE WHEN typeof(e.created_at)='integer' AND e.created_at>0 "
        "THEN e.created_at ELSE CAST(strftime('%s','now') AS INTEGER) END "
        "FROM events e WHERE NOT EXISTS "
        "(SELECT 1 FROM event_delivery d WHERE d.event_id=e.event_id);";

    if (store_begin(db) < 0) return -1;
    return store_finish(db, execute(db, sql, "Initialize event schema") == 0);
}

/** @brief Inserts an event with a unique ID and clip path, JSON metadata and a positive creation time.
 * Inserisce un evento con ID e percorso della clip univoci, metadati JSON e timestamp di creazione positivo. */
int event_store_insert(
    sqlite3 *db,
    const char *event_id,
    const char *clip_path,
    const char *metadata_json,
    sqlite3_int64 created_at
){
    if (db == NULL) {
        fprintf(stderr, "event_store_insert: database connection is NULL\n");
        return -1;
    }
    if (event_id == NULL || event_id[0] == '\0') {
        fprintf(stderr, "event_store_insert: event_id is NULL or empty\n");
        return -1;
    }
    if (clip_path == NULL || clip_path[0] == '\0') {
        fprintf(stderr, "event_store_insert: clip_path is NULL or empty\n");
        return -1;
    }
    if (metadata_json == NULL || metadata_json[0] == '\0') {
        fprintf(stderr, "event_store_insert: metadata_json is NULL or empty\n");
        return -1;
    }
    if (created_at <= 0) {
        fprintf(stderr, "event_store_insert: created_at must be positive\n");
        return -1;
    }

    /* Text parameters follow the column order in the INSERT below. */
    const struct {
        const char *name;
        const char *value;
    } fields[] = {
        {"event_id", event_id},
        {"clip_path", clip_path},
        {"metadata_json", metadata_json}
    };
    const int field_count = sizeof fields / sizeof fields[0];

    const char *sql = "INSERT INTO events (event_id, clip_path, metadata_json, created_at) "
                      "VALUES (?, ?, ?, ?)";
    sqlite3_stmt *statement = NULL;
    int exit_code = -1;
    int rc = sqlite3_prepare_v2(db, sql, -1, &statement, NULL);
    if (rc != SQLITE_OK) {
        fprintf(stderr, "event_store_insert: prepare failed (%d): %s\n", rc, sqlite3_errmsg(db));
        return -1;
    }

    for (int i = 0; i < field_count; ++i) {
        rc = sqlite3_bind_text(statement, i + 1, fields[i].value, -1, SQLITE_TRANSIENT);
        if (rc != SQLITE_OK) {
            fprintf(stderr, "event_store_insert: binding %s failed (%d): %s\n",
                    fields[i].name, rc, sqlite3_errmsg(db));
            goto cleanup;
        }
    }

    rc = sqlite3_bind_int64(statement, field_count + 1, created_at);
    if (rc != SQLITE_OK) {
        fprintf(stderr, "event_store_insert: binding created_at failed (%d): %s\n",
                rc, sqlite3_errmsg(db));
        goto cleanup;
    }

    rc = sqlite3_step(statement);
    if (rc != SQLITE_DONE) {
        fprintf(stderr, "event_store_insert: INSERT failed (%d): %s\n",
                sqlite3_extended_errcode(db), sqlite3_errmsg(db));
        goto cleanup;
    }
    exit_code = 0;

cleanup:
    /* finalize can repeat the error already reported by step. */
    rc = sqlite3_finalize(statement);
    if (exit_code == 0 && rc != SQLITE_OK) {
        fprintf(stderr, "event_store_insert: finalize failed (%d): %s\n", rc, sqlite3_errmsg(db));
        return -1;
    }
    return exit_code;
}

/** @brief Frees the caller-owned strings and resets the event structure.
 * Libera le stringhe di proprietà del chiamante e azzera la struttura evento. */
void event_store_free(StoredEvent *event)
{
    if (event == NULL) {
        return;
    }
    free(event->event_id);
    free(event->clip_path);
    free(event->metadata_json);
    *event = (StoredEvent){0};
}

/* Copy SQLite-owned text before the statement advances or is finalized.
 * Copia il testo di SQLite prima di avanzare o finalizzare lo statement. */
static char *copy_event_text(sqlite3_stmt *statement, int column)
{
    const unsigned char *text = sqlite3_column_text(statement, column);
    const char *name = sqlite3_column_name(statement, column);
    if (name == NULL) {
        name = "text column";
    }
    if (text == NULL) {
        fprintf(stderr, "event_store_get: cannot read %s\n", name);
        return NULL;
    }

    size_t length = (size_t)sqlite3_column_bytes(statement, column);
    if (memchr(text, '\0', length) != NULL) {
        fprintf(stderr, "event_store_get: embedded NUL in %s\n", name);
        return NULL;
    }
    char *copy = malloc(length + 1);
    if (copy == NULL) {
        fprintf(stderr, "event_store_get: cannot allocate %s\n", name);
        return NULL;
    }
    memcpy(copy, text, length + 1);
    return copy;
}

/** @brief Looks up an event by ID and returns caller-owned copies of its data. Returns 0 if found, 1 if absent, or -1 on error.
 * Cerca un evento per ID e restituisce copie dei dati di proprietà del chiamante. Restituisce 0 se trovato, 1 se assente o -1 in caso di errore. */
int event_store_get(sqlite3 *db, const char *event_id, StoredEvent *event)
{
    if (db == NULL) {
        fprintf(stderr, "event_store_get: database connection is NULL\n");
        return -1;
    }
    if (event_id == NULL || event_id[0] == '\0') {
        fprintf(stderr, "event_store_get: event_id is NULL or empty\n");
        return -1;
    }
    if (event == NULL) {
        fprintf(stderr, "event_store_get: event is NULL\n");
        return -1;
    }
    if (event->event_id || event->clip_path || event->metadata_json || event->created_at != 0) {
        fprintf(stderr, "event_store_get: initialize or free the output event first\n");
        return -1;
    }

    const char *sql = "SELECT event_id, clip_path, metadata_json, created_at "
                      "FROM events WHERE event_id = ?;";
    sqlite3_stmt *statement = NULL;
    StoredEvent pending = {0};
    int exit_code = -1;
    int rc = sqlite3_prepare_v2(db, sql, -1, &statement, NULL);
    if (rc != SQLITE_OK) {
        fprintf(stderr, "event_store_get: prepare failed (%d): %s\n", rc, sqlite3_errmsg(db));
        return -1;
    }

    rc = sqlite3_bind_text(statement, 1, event_id, -1, SQLITE_TRANSIENT);
    if (rc != SQLITE_OK) {
        fprintf(stderr, "event_store_get: binding event_id failed (%d): %s\n", rc, sqlite3_errmsg(db));
        goto cleanup;
    }

    rc = sqlite3_step(statement);
    if (rc == SQLITE_DONE) {
        exit_code = 1;
        goto cleanup;
    }
    if (rc != SQLITE_ROW) {
        fprintf(stderr, "event_store_get: SELECT failed (%d): %s\n",
                sqlite3_extended_errcode(db), sqlite3_errmsg(db));
        goto cleanup;
    }

    pending.event_id = copy_event_text(statement, 0);
    if (pending.event_id == NULL) {
        goto cleanup;
    }
    pending.clip_path = copy_event_text(statement, 1);
    if (pending.clip_path == NULL) {
        goto cleanup;
    }
    pending.metadata_json = copy_event_text(statement, 2);
    if (pending.metadata_json == NULL) {
        goto cleanup;
    }
    pending.created_at = sqlite3_column_int64(statement, 3);
    exit_code = 0;

cleanup:
    rc = sqlite3_finalize(statement);
    if (exit_code != -1 && rc != SQLITE_OK) {
        fprintf(stderr, "event_store_get: finalize failed (%d): %s\n", rc, sqlite3_errmsg(db));
        exit_code = -1;
    }
    if (exit_code == 0) {
        *event = pending;
    } else {
        event_store_free(&pending);
    }
    return exit_code;
}

/** @brief Atomically stores the event and its pending delivery, detecting identical replays and conflicting IDs or paths.
 * Registra in modo atomico l’evento e la consegna in attesa, rilevando reinvii identici e conflitti di ID o percorso. */
int event_store_enqueue(sqlite3 *db, const char *event_id, const char *clip_path,
                        const char *metadata_json, sqlite3_int64 created_at)
{
    if (!db || !event_id || !*event_id || !clip_path || !*clip_path ||
        !metadata_json || !*metadata_json || created_at <= 0) {
        fprintf(stderr, "event_store_enqueue: invalid arguments\n");
        return -1;
    }
    if (store_begin(db) < 0) return -1;

    /* Compare under the write lock. A replay may have a later insertion time.
     * Confronta sotto lock. Un reinvio può avvenire in un secondo successivo. */
    const char *lookup =
        "SELECT event_id=?1 AND clip_path=?2 AND metadata_json=?3, "
        "EXISTS(SELECT 1 FROM event_delivery d WHERE d.event_id=e.event_id) "
        "FROM events e WHERE event_id=?1 OR clip_path=?2";
    sqlite3_stmt *stmt = NULL;
    int rc = sqlite3_prepare_v2(db, lookup, -1, &stmt, NULL);
    if (rc == SQLITE_OK) rc = sqlite3_bind_text(stmt, 1, event_id, -1, SQLITE_TRANSIENT);
    if (rc == SQLITE_OK) rc = sqlite3_bind_text(stmt, 2, clip_path, -1, SQLITE_TRANSIENT);
    if (rc == SQLITE_OK) rc = sqlite3_bind_text(stmt, 3, metadata_json, -1, SQLITE_TRANSIENT);
    if (rc == SQLITE_OK) rc = sqlite3_step(stmt);
    int replay = rc == SQLITE_ROW;
    int conflict = replay && !sqlite3_column_int(stmt, 0);
    int queued = replay && sqlite3_column_int(stmt, 1);
    if (!replay && rc != SQLITE_DONE) {
        fprintf(stderr, "Event lookup failed (%d): %s\n", rc, sqlite3_errmsg(db));
    }
    if (sqlite3_finalize(stmt) != SQLITE_OK || (!replay && rc != SQLITE_DONE)) {
        return store_finish(db, 0);
    }
    if (conflict) {
        fprintf(stderr, "Event ID, path or metadata conflict for %s\n", event_id);
        return rollback(db) == 0 ? 2 : -1;
    }

    if (queued) return store_finish(db, 1) == 0 ? 1 : -1;

    if (!replay && (event_store_insert(db, event_id, clip_path, metadata_json, created_at) < 0 ||
                    sqlite3_changes(db) != 1)) {
        return store_finish(db, 0);
    }

    const char *insert = "INSERT INTO event_delivery(event_id,updated_at) VALUES (?,?)";
    rc = sqlite3_prepare_v2(db, insert, -1, &stmt, NULL);
    if (rc == SQLITE_OK) rc = sqlite3_bind_text(stmt, 1, event_id, -1, SQLITE_TRANSIENT);
    if (rc == SQLITE_OK) rc = sqlite3_bind_int64(stmt, 2, created_at);
    int changes = store_write(db, stmt, rc, "Create PENDING delivery");
    if (changes != 1) return store_finish(db, 0);
    return store_finish(db, 1) == 0 ? replay : -1;
}
