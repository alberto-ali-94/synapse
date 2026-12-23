#ifndef CERBERUS_STORAGE_RECOGNITION_RECOVERY_H
#define CERBERUS_STORAGE_RECOGNITION_RECOVERY_H

#include "core/child_process.h"
#include <sqlite3.h>

#define RECOGNITION_DIR "data/recognition"

/* Write a recovery ticket before publishing the clip at its absolute
 * path. An empty start time requires manual investigation.
 * Salva i dati di recupero prima di pubblicare la clip. */
int recognition_track(const char *path, const char *device, const char *camera,
                      const char *started_at);

/* Requeue published clips for the same source, oldest event ID first.
 * Rimette in coda le clip pubblicate dalla stessa sorgente. */
int recognition_recover(sqlite3 *db, const char *device, const char *camera,
                        RecognitionJob **first, RecognitionJob **last);

/* Commit validated output and retire its ticket only after success.
 * Registra il risultato validato prima di rimuovere i dati di recupero. */
int recognition_commit(sqlite3 *db, const RecognitionJob *job, const char *json);

#endif
