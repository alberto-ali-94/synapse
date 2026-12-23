#ifndef CERBERUS_STORAGE_ARCHIVE_MANAGER_H
#define CERBERUS_STORAGE_ARCHIVE_MANAGER_H

#include <stddef.h>
#include <stdio.h>

/** @brief Creates a directory or checks an existing one. Returns 0 if ready, -1 on error.
 * Crea o verifica una directory. Restituisce 0 se pronta, -1 in caso di errore. */
int ensure_directory(const char *path);

/** @brief Removes a private segment session after its writers have stopped.
 * Rimuove la sessione privata dei segmenti dopo l'arresto dei processi che scrivono. */
int remove_segment_session(const char *path);

/** @brief Opens the file for reading. A ready stop fd sets ECANCELED, or a timeout sets ETIMEDOUT.
 * Apre il file in lettura. Il descrittore di stop pronto dà ECANCELED, la scadenza dà ETIMEDOUT. */
FILE *wait_open_file(const char *path, int stop_fd);

/** @brief Creates the archive and missing parents. Pass the length without the final null byte. Returns 0 or -1.
 * Crea archivio e cartelle padre mancanti. Passa la lunghezza senza il terminatore. Restituisce 0 o -1. */
int mkdir_archive_root(const char *archive_root, size_t archive_root_length);

/** @brief Creates an event directory and fills event_path. Returns 0 or -1, with EEXIST for duplicate events.
 * Crea una directory evento e scrive event_path. Restituisce 0 o -1, con EEXIST per i duplicati. */
int mkdir_camera_event(const char *archive_root,
                       const char *camera,
                       char *event_path,
                       size_t event_path_capacity);

#endif
