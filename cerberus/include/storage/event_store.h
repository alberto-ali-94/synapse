#ifndef CERBERUS_STORAGE_EVENT_STORE_H
#define CERBERUS_STORAGE_EVENT_STORE_H

#include <sqlite3.h>

/** @brief Caller-owned result. Initialize with StoredEvent event = {0}.
 * The three strings are independent copies. Release them with event_store_free().
 * Risultato del chiamante. Inizializzare con StoredEvent event = {0}.
 * Le tre stringhe sono copie indipendenti da liberare con event_store_free(). */
typedef struct {
    char *event_id;
    char *clip_path;
    char *metadata_json;
    sqlite3_int64 created_at;
} StoredEvent;

/** @brief Open or create path. Pass the address of a NULL handle in db.
 * Return 0 on success or -1 on error. Close with event_store_close().
 * Apre o crea path. Passare in db l'indirizzo di un puntatore NULL.
 * Restituisce 0 se riesce, -1 in caso di errore. Chiudere con event_store_close(). */
int event_store_open(const char *path, sqlite3 **db);

/* Same contract as open, with a per-connection busy timeout in milliseconds.
 * Come open, con attesa massima per connessione in millisecondi (default 100). */
int event_store_open_timeout(const char *path, sqlite3 **db, int timeout_ms);

/** @brief Close *db and set it to NULL. Return 0 even if already closed, -1 on error.
 * Chiude *db e lo azzera. Restituisce 0 anche se già chiuso, -1 in caso di errore. */
int event_store_close(sqlite3 **db);

/** @brief Creates the event and delivery tables and indexes, queuing existing events that have no delivery entry. Returns 0 or -1 on error.
 * Crea le tabelle e gli indici degli eventi e delle consegne, accodando gli eventi esistenti privi di una voce di consegna. Restituisce 0 o -1 in caso di errore. */
int event_store_init(sqlite3 *db);

/** @brief Insert a unique event_id and clip_path, valid metadata_json and positive
 * created_at into db. Inputs remain caller-owned. Return 0 on success, -1 on error.
 * Inserisce in db event_id e clip_path univoci, metadata_json valido e created_at
 * positivo. Gli input restano del chiamante. Restituisce 0 se riesce, -1 in caso di errore. */
int event_store_insert(
    sqlite3 *db,
    const char *event_id,
    const char *clip_path,
    const char *metadata_json,
    sqlite3_int64 created_at
);

/* Atomically insert event and PENDING delivery. Return 0 inserted, 1 identical
 * replay (original creation time retained), 2 ID/path/content conflict, -1 error.
 * Registra evento e consegna in modo atomico. 0 inserito, 1 già presente
 * con gli stessi dati, 2 conflitto, -1 errore. created_at in secondi Unix UTC. */
int event_store_enqueue(sqlite3 *db, const char *event_id, const char *clip_path,
                        const char *metadata_json, sqlite3_int64 created_at);

/** @brief Look up a nonempty event_id without closing db. Pass a zero-initialized
 * event or one reset by event_store_free(). Return 0 with caller-owned copies
 * valid after db closes. Return 1 if absent, -1 on error, leaving event unchanged.
 * Cerca event_id non vuoto senza chiudere db. Passare event inizializzato a zero
 * o azzerato da event_store_free(). Restituisce 0 con copie del chiamante valide
 * anche dopo la chiusura del db. Se assente (1) o in errore (-1), event resta invariato. */
int event_store_get(sqlite3 *db, const char *event_id, StoredEvent *event);

/** @brief Free the strings and reset event without freeing the structure.
 * Safe for NULL and repeated calls. Do not free shallow copies separately.
 * Libera le stringhe e azzera event senza liberare la struttura. Accetta NULL
 * e chiamate ripetute. Non liberare separatamente copie degli stessi puntatori. */
void event_store_free(StoredEvent *event);

#endif
