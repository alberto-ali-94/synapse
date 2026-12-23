#ifndef CERBERUS_STORE_INTERNAL_H
#define CERBERUS_STORE_INTERNAL_H

#include <sqlite3.h>

/* Internal transaction helpers. Only finish a transaction we successfully began. */
/** @brief Starts an immediate SQLite write transaction. Returns 0 or -1 on error.
 * Avvia una transazione di scrittura SQLite IMMEDIATE. Restituisce 0 o -1 in caso di errore. */
int store_begin(sqlite3 *db);
/** @brief Commits a transaction if requested, otherwise rolls it back. Returns 0 only on successful commit.
 * Conferma una transazione se richiesto, altrimenti esegue il rollback. Restituisce 0 solo se il commit riesce. */
int store_finish(sqlite3 *db, int commit);
/** @brief Executes and finalizes a prepared write statement, returning the number of changed rows or -1 on error.
 * Esegue e finalizza uno statement di scrittura preparato, restituendo il numero di righe modificate o -1 in caso di errore. */
int store_write(sqlite3 *db, sqlite3_stmt *stmt, int bind_rc, const char *operation);

#endif
