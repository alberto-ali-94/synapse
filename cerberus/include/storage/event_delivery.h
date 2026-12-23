#ifndef CERBERUS_STORAGE_EVENT_DELIVERY_H
#define CERBERUS_STORAGE_EVENT_DELIVERY_H

#include "storage/event_store.h"

#define DELIVERY_LEASE_SECONDS 120

/* All times are positive UTC Unix seconds. Use one connection per worker.
 * Tutti i tempi sono secondi Unix UTC positivi. Una connessione per lavoratore.
 *
 * Claim returns 0 with an owned event and its attempt token, 1 if idle, -1
 * on error. Use the same ownership rules as event_store_get().
 * La prenotazione restituisce 0 con evento e numero del tentativo, 1 se
 * la coda non ha lavori disponibili, -1 in errore. Liberare con event_store_free(). */
int event_delivery_claim(sqlite3 *db, sqlite3_int64 now, StoredEvent *event,
                         sqlite3_int64 *attempt);

/* Acknowledge only the current, unexpired attempt. 0 applied, 1 stale or
 * invalid transition, -1 invalid arguments or database error. HTTP 0 means
 * no response for retry/failure. Delivery requires 2xx. Error text may be NULL.
 * Aggiorna solo il tentativo corrente non scaduto. 0 eseguito, 1 transizione
 * non ammessa, -1 parametri non validi o errore DB. HTTP 0 indica nessuna risposta. */
/** @brief Marks the current, unexpired attempt as DELIVERED after an HTTP 2xx response.
 * Segna il tentativo corrente non scaduto come DELIVERED dopo una risposta HTTP 2xx. */
int event_delivery_delivered(sqlite3 *db, const char *id, sqlite3_int64 attempt,
                             sqlite3_int64 now, int http_status);
/** @brief Marks the current, unexpired attempt as RETRY and schedules the next attempt with a delay of up to 300 seconds.
 * Segna il tentativo corrente non scaduto come RETRY e pianifica il successivo con un ritardo fino a 300 secondi. */
int event_delivery_retry(sqlite3 *db, const char *id, sqlite3_int64 attempt,
                         sqlite3_int64 now, int http_status, const char *error);
/** @brief Marks the current, unexpired attempt as FAILED.
 * Segna il tentativo corrente non scaduto come FAILED. */
int event_delivery_failed(sqlite3 *db, const char *id, sqlite3_int64 attempt,
                          sqlite3_int64 now, int http_status, const char *error);

/* Return expired claims to RETRY. 0 on success, -1 on error.
 * Rimette in RETRY le prenotazioni scadute. 0 se riesce, -1 in errore. */
int event_delivery_recover(sqlite3 *db, sqlite3_int64 now);

/** @brief Earliest delivery or lease expiry. Returns 0 and sets due_at, 1 if idle, -1 on error.
 * Prima scadenza di invio o prenotazione. Scrive due_at solo se restituisce 0.
 * Restituisce 1 se non ci sono scadenze, -1 in caso di errore. */
int event_delivery_next_due(sqlite3 *db, sqlite3_int64 *due_at);

#endif
