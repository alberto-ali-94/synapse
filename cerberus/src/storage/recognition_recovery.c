#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif
#include "storage/recognition_recovery.h"
#include "storage/event_store.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

enum { ID_LENGTH = sizeof "evt-YYYYMMDDhhmmss" - 1 };
typedef char TicketPath[sizeof RECOGNITION_DIR + 1 + ID_LENGTH];

/** @brief Checks the event ID format evt-YYYYMMDDhhmmss.
 * Verifica il formato dell'ID evento evt-YYYYMMDDhhmmss. */
static int valid_id(const char *id)
{
    return strlen(id) == ID_LENGTH && strncmp(id, "evt-", 4) == 0 &&
           strspn(id + 4, "0123456789") == ID_LENGTH - 4;
}

/** @brief Extracts and validates the event ID from an absolute published clip path.
 * Estrae e valida l'ID evento dal percorso assoluto della clip pubblicata. */
static int clip_id(const char *path, char id[ID_LENGTH + 1])
{
    const char *suffix = strrchr(path, '/');
    if (!suffix || path[0] != '/' || strcmp(suffix, "/clip.mp4") != 0 ||
        suffix - path <= ID_LENGTH || suffix[-ID_LENGTH - 1] != '/') return -1;
    memcpy(id, suffix - ID_LENGTH, ID_LENGTH);
    id[ID_LENGTH] = '\0';
    return valid_id(id) ? 0 : -1;
}

/** @brief Checks the format of the original UTC start timestamp (YYYY-MM-DDThh:mm:ssZ).
 * Verifica il formato dell'orario di inizio UTC originale (YYYY-MM-DDThh:mm:ssZ). */
static int valid_start(const char *start)
{
    const char pattern[] = "dddd-dd-ddTdd:dd:ddZ";
    if (strlen(start) != sizeof pattern - 1) return 0;
    for (size_t i = 0; i < sizeof pattern - 1; ++i) {
        if (pattern[i] == 'd') {
            if (start[i] < '0' || start[i] > '9') return 0;
        } else if (start[i] != pattern[i]) {
            return 0;
        }
    }
    return 1;
}

/** @brief Removes the recovery ticket for an event if it exists.
 * Rimuove il ticket di recupero dell'evento se presente. */
static void retire_ticket(const char *id)
{
    TicketPath ticket;
    snprintf(ticket, sizeof ticket, "%s/%s", RECOGNITION_DIR, id);
    if (unlink(ticket) != 0 && errno != ENOENT) perror(ticket);
}

/** @brief Persists the recovery ticket with source IDs, UTC start time and absolute clip path before publication.
 * Salva il ticket di recupero con gli ID della sorgente, l'orario di inizio UTC e il percorso assoluto della clip prima della pubblicazione. */
int recognition_track(const char *path, const char *device, const char *camera,
                      const char *started_at)
{
    char id[ID_LENGTH + 1];
    if (!path || !device || !*device || !camera || !*camera || !started_at ||
        (*started_at && !valid_start(started_at)) || clip_id(path, id) < 0) return -1;
    TicketPath ticket;
    snprintf(ticket, sizeof ticket, "%s/%s", RECOGNITION_DIR, id);
    int fd = open(ticket, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (fd < 0) {
        perror(ticket);
        return -1;
    }
    /* Only the first three fields are line delimited. Paths can contain newlines.
     * Solo i primi tre campi sono delimitati da newline. */
    int ok = dprintf(fd, "%s\n%s\n%s\n%s", device, camera, started_at, path) >= 0 &&
             fsync(fd) == 0;
    if (close(fd) != 0) ok = 0;
    int dir = open(RECOGNITION_DIR, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (dir < 0 || fsync(dir) != 0) ok = 0;
    if (dir >= 0 && close(dir) != 0) ok = 0;
    if (!ok) {
        perror(ticket);
        retire_ticket(id);
        return -1;
    }
    return 0;
}

/** @brief Enqueues the event with validated JSON and retires its recovery ticket after a successful insert or identical replay.
 * Accoda l'evento con il JSON validato e rimuove il ticket di recupero dopo un inserimento riuscito o un reinvio identico. */
int recognition_commit(sqlite3 *db, const RecognitionJob *job, const char *json)
{
    char id[ID_LENGTH + 1];
    if (!job || clip_id(job->clip_path, id) < 0) return -1;
    int rc = event_store_enqueue(db, id, job->clip_path, json, time(NULL));
    if (rc != 0 && rc != 1) return -1;
    retire_ticket(id);
    return 0;
}

/** @brief Reads a newline-terminated ticket field and strips the newline. Returns 0 or -1 on error.
 * Legge un campo del ticket terminato da newline e rimuove il terminatore. Restituisce 0 o -1 in caso di errore. */
static int read_line(FILE *fp, char *out, int size)
{
    if (!fgets(out, size, fp)) return -1;
    char *end = strchr(out, '\n');
    if (!end) return -1;
    *end = '\0';
    return 0;
}

/** @brief Restores a recovery ticket for the current source, requeuing a published clip if it is missing from the event database.
 * Ripristina un ticket di recupero della sorgente corrente, rimettendo in coda una clip pubblicata se assente nel database eventi. */
static int restore_one(sqlite3 *db, const char *id, const char *device, const char *camera,
                       RecognitionJob **first, RecognitionJob **last)
{
    TicketPath ticket;
    snprintf(ticket, sizeof ticket, "%s/%s", RECOGNITION_DIR, id);
    int fd = open(ticket, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd < 0) {
        perror(ticket);
        return -1;
    }
    FILE *fp = fdopen(fd, "r");
    if (!fp) {
        perror(ticket);
        close(fd);
        return -1;
    }
    char source[32], camera_id[32], start[24], path[PATH_MAX + 1], actual[ID_LENGTH + 1];
    int ok = read_line(fp, source, sizeof source) == 0 &&
             read_line(fp, camera_id, sizeof camera_id) == 0 &&
             read_line(fp, start, sizeof start) == 0;
    size_t n = fread(path, 1, sizeof path - 1, fp);
    path[n] = '\0';
    ok = ok && feof(fp) && !ferror(fp) && strlen(path) == n;
    if (fclose(fp) != 0 || !ok || clip_id(path, actual) < 0 || strcmp(id, actual) != 0) {
        fprintf(stderr, "Incomplete recovery ticket: %s\n", ticket);
        return 0;
    }
    if (strcmp(source, device) || strcmp(camera_id, camera)) {
        fprintf(stderr, "Recovery ticket for another device or camera: %s\n", ticket);
        return 0;
    }

    StoredEvent stored = {0};
    int rc = event_store_get(db, id, &stored);
    if (rc < 0) return -1;
    if (rc == 0) {
        if (strcmp(stored.clip_path, path) == 0) retire_ticket(id);
        else fprintf(stderr, "Recovery conflict for %s: %s\n", id, path);
        event_store_free(&stored);
        return 0;
    }

    struct stat info;
    if (!valid_start(start) || lstat(path, &info) < 0 ||
        !S_ISREG(info.st_mode) || info.st_size <= 0) {
        fprintf(stderr, "Recovery needs original timestamp and published clip: %s\n", path);
        return 0;
    }
    return queue_recognition_job(first, last, path, start);
}

/** @brief Selects directory entries with a valid event ID for recovery.
 * Seleziona le voci della directory con un ID evento valido per il recupero. */
static int ticket_filter(const struct dirent *entry)
{
    return valid_id(entry->d_name);
}

/** @brief Scans recovery tickets in event ID order and requeues published clips awaiting recognition for the current device and camera.
 * Scansiona i ticket di recupero in ordine di ID evento e rimette in coda le clip pubblicate in attesa di riconoscimento per il dispositivo e la camera correnti. */
int recognition_recover(sqlite3 *db, const char *device, const char *camera,
                        RecognitionJob **first, RecognitionJob **last)
{
    if (!db || !device || !camera || !first || !last) return -1;
    struct dirent **entries;
    int count = scandir(RECOGNITION_DIR, &entries, ticket_filter, alphasort);
    if (count < 0) {
        perror(RECOGNITION_DIR);
        return -1;
    }
    int exit_code = 0;
    for (int i = 0; i < count; ++i) {
        if (restore_one(db, entries[i]->d_name, device, camera, first, last) < 0) {
            fprintf(stderr, "Cannot recover %s\n", entries[i]->d_name);
            exit_code = -1;
        }
        free(entries[i]);
    }
    free(entries);
    return exit_code;
}
