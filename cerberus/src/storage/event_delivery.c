#include "storage/event_delivery.h"
#include "store_internal.h"

#include <stdint.h>
#include <stdio.h>

/** @brief Atomically reserves the next due event and returns its attempt number.
 * Prenota in modo atomico il prossimo evento pronto per l'invio e restituisce il numero del tentativo. */
int event_delivery_claim(sqlite3 *db, sqlite3_int64 now, StoredEvent *event,
                         sqlite3_int64 *attempt)
{
    if (!db || !event || !attempt || event->event_id || event->clip_path ||
        event->metadata_json || event->created_at || now <= 0 ||
        now > INT64_MAX - DELIVERY_LEASE_SECONDS) {
        fprintf(stderr, "event_delivery_claim: invalid arguments\n");
        return -1;
    }
    if (store_begin(db) < 0) return -1;

    /* BEGIN IMMEDIATE serializes selection and reservation across connections.
     * BEGIN IMMEDIATE serializza selezione e prenotazione tra connessioni. */
    const char *select_job =
        "SELECT event_id,attempts FROM event_delivery WHERE status IN ('PENDING','RETRY') "
        "AND coalesce(next_attempt_at,updated_at)<=? "
        "ORDER BY coalesce(next_attempt_at,updated_at),event_id LIMIT 1";
    StoredEvent pending = {0};
    sqlite3_stmt *stmt = NULL;
    int rc = sqlite3_prepare_v2(db, select_job, -1, &stmt, NULL);
    if (rc == SQLITE_OK) rc = sqlite3_bind_int64(stmt, 1, now);
    if (rc == SQLITE_OK) rc = sqlite3_step(stmt);
    if (rc == SQLITE_DONE) {
        int ok = sqlite3_finalize(stmt) == SQLITE_OK;
        return store_finish(db, ok) == 0 ? 1 : -1;
    }
    if (rc != SQLITE_ROW) {
        fprintf(stderr, "Select next delivery failed (%d): %s\n", rc, sqlite3_errmsg(db));
        sqlite3_finalize(stmt);
        return store_finish(db, 0);
    }
    sqlite3_int64 previous = sqlite3_column_int64(stmt, 1);
    const char *id = (const char *)sqlite3_column_text(stmt, 0);
    int found = id && previous < INT64_MAX && event_store_get(db, id, &pending) == 0;
    if (sqlite3_finalize(stmt) != SQLITE_OK || !found) {
        fprintf(stderr, "Cannot load delivery or increment attempt\n");
        event_store_free(&pending);
        return store_finish(db, 0);
    }

    const char *reserve =
        "UPDATE event_delivery SET status='UPLOADING', attempts=attempts+1,"
        "last_attempt_at=?1, updated_at=?1, next_attempt_at=NULL, http_status=NULL,"
        "last_error=NULL WHERE event_id=?2 AND status IN ('PENDING','RETRY')";
    rc = sqlite3_prepare_v2(db, reserve, -1, &stmt, NULL);
    if (rc == SQLITE_OK) rc = sqlite3_bind_int64(stmt, 1, now);
    if (rc == SQLITE_OK) rc = sqlite3_bind_text(stmt, 2, pending.event_id, -1, SQLITE_TRANSIENT);
    int claimed = store_write(db, stmt, rc, "Reserve delivery") == 1;
    if (store_finish(db, claimed) < 0) {
        event_store_free(&pending);
        return -1;
    }
    *event = pending;
    *attempt = previous + 1;
    return 0;
}

/** @brief Updates the outcome only for the matching current upload attempt before its lease expires.
 * Aggiorna l'esito solo per il tentativo di invio corrente corrispondente prima della scadenza della prenotazione. */
static int finish_attempt(sqlite3 *db, const char *id, sqlite3_int64 attempt,
                          sqlite3_int64 now, int http_status, const char *error,
                          const char *status, int delay)
{
    if (!db || !sqlite3_get_autocommit(db) || !id || !*id || attempt <= 0 ||
        now <= 0 || now > INT64_MAX - delay ||
        (http_status != 0 && (http_status < 100 || http_status > 599))) {
        fprintf(stderr, "Invalid delivery result or timestamp overflow\n");
        return -1;
    }

    /* A late response cannot complete a newer lease, even for the same ID.
     * Una risposta tardiva non può concludere un tentativo successivo. */
    const char *sql =
        "UPDATE event_delivery SET status=?1, updated_at=?2, http_status=nullif(?3,0),"
        "last_error=?4, next_attempt_at=?5, delivered_at=CASE WHEN ?1='DELIVERED' THEN ?2 END "
        "WHERE event_id=?6 AND status='UPLOADING' AND attempts=?7 "
        "AND last_attempt_at<=?2 AND last_attempt_at>?8";
    sqlite3_stmt *stmt = NULL;
    int rc = sqlite3_prepare_v2(db, sql, -1, &stmt, NULL);
    if (rc == SQLITE_OK) rc = sqlite3_bind_text(stmt, 1, status, -1, SQLITE_STATIC);
    if (rc == SQLITE_OK) rc = sqlite3_bind_int64(stmt, 2, now);
    if (rc == SQLITE_OK) rc = sqlite3_bind_int(stmt, 3, http_status);
    if (rc == SQLITE_OK && error) rc = sqlite3_bind_text(stmt, 4, error, -1, SQLITE_TRANSIENT);
    if (rc == SQLITE_OK && delay) rc = sqlite3_bind_int64(stmt, 5, now + delay);
    if (rc == SQLITE_OK) rc = sqlite3_bind_text(stmt, 6, id, -1, SQLITE_TRANSIENT);
    if (rc == SQLITE_OK) rc = sqlite3_bind_int64(stmt, 7, attempt);
    if (rc == SQLITE_OK) rc = sqlite3_bind_int64(stmt, 8, now - DELIVERY_LEASE_SECONDS);
    int changes = store_write(db, stmt, rc, "Complete delivery attempt");
    return changes < 0 ? -1 : (changes == 0);
}

/** @brief Marks the current, unexpired attempt as DELIVERED after an HTTP 2xx response.
 * Segna il tentativo corrente non scaduto come DELIVERED dopo una risposta HTTP 2xx. */
int event_delivery_delivered(sqlite3 *db, const char *id, sqlite3_int64 attempt,
                             sqlite3_int64 now, int http_status)
{
    if (http_status < 200 || http_status >= 300) return -1;
    return finish_attempt(db, id, attempt, now, http_status, NULL, "DELIVERED", 0);
}

/** @brief Marks the current, unexpired attempt as RETRY and schedules the next attempt with a delay of up to 300 seconds.
 * Segna il tentativo corrente non scaduto come RETRY e pianifica il successivo con un ritardo fino a 300 secondi. */
int event_delivery_retry(sqlite3 *db, const char *id, sqlite3_int64 attempt,
                         sqlite3_int64 now, int http_status, const char *error)
{
    static const int delays[] = {5, 10, 20, 40, 80, 160, 300};
    if (attempt <= 0) return -1;
    const sqlite3_int64 count = sizeof delays / sizeof delays[0];
    int delay = delays[attempt >= count ? count - 1 : attempt - 1];
    return finish_attempt(db, id, attempt, now, http_status, error, "RETRY", delay);
}

/** @brief Marks the current, unexpired attempt as FAILED.
 * Segna il tentativo corrente non scaduto come FAILED. */
int event_delivery_failed(sqlite3 *db, const char *id, sqlite3_int64 attempt,
                          sqlite3_int64 now, int http_status, const char *error)
{
    return finish_attempt(db, id, attempt, now, http_status, error, "FAILED", 0);
}

/** @brief Returns expired UPLOADING claims to RETRY, making them immediately available.
 * Riporta in RETRY le prenotazioni UPLOADING scadute, rendendole subito disponibili. */
int event_delivery_recover(sqlite3 *db, sqlite3_int64 now)
{
    if (!db || !sqlite3_get_autocommit(db) || now <= 0) return -1;
    const char *sql =
        "UPDATE event_delivery SET status='RETRY', next_attempt_at=?1, updated_at=?1,"
        "last_error='Upload lease expired' WHERE status='UPLOADING' AND last_attempt_at<=?2";
    sqlite3_stmt *stmt = NULL;
    int rc = sqlite3_prepare_v2(db, sql, -1, &stmt, NULL);
    if (rc == SQLITE_OK) rc = sqlite3_bind_int64(stmt, 1, now);
    if (rc == SQLITE_OK) rc = sqlite3_bind_int64(stmt, 2, now - DELIVERY_LEASE_SECONDS);
    return store_write(db, stmt, rc, "Recover expired deliveries") < 0 ? -1 : 0;
}

int event_delivery_next_due(sqlite3 *db, sqlite3_int64 *due_at)
{
    if (!db || !due_at) return -1;

    /* Each minimum matches a partial index: delivery_ready or delivery_leases. */
    const char *sql =
        "SELECT min(due) FROM ("
        "SELECT min(coalesce(next_attempt_at,updated_at)) AS due "
        "FROM event_delivery WHERE status IN ('PENDING','RETRY') "
        "UNION ALL "
        "SELECT min(last_attempt_at) + ?1 FROM event_delivery WHERE status='UPLOADING')";
    sqlite3_stmt *stmt = NULL;
    int rc = sqlite3_prepare_v2(db, sql, -1, &stmt, NULL);
    if (rc == SQLITE_OK) rc = sqlite3_bind_int(stmt, 1, DELIVERY_LEASE_SECONDS);
    if (rc == SQLITE_OK) rc = sqlite3_step(stmt);

    int exit_code = -1;
    sqlite3_int64 due = 0;
    if (rc != SQLITE_ROW) {
        fprintf(stderr, "Read next delivery failed (%d): %s\n", rc, sqlite3_errmsg(db));
    } else {
        int type = sqlite3_column_type(stmt, 0);
        if (type == SQLITE_NULL) {
            exit_code = 1;
        } else if (type == SQLITE_INTEGER) {
            due = sqlite3_column_int64(stmt, 0);
            if (due > 0) exit_code = 0;
        }
    }

    if (sqlite3_finalize(stmt) != SQLITE_OK) return -1;
    if (exit_code == 0) *due_at = due;
    return exit_code;
}
