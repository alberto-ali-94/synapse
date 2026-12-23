#define _POSIX_C_SOURCE 200809L
#include "storage/archive_manager.h"

#include <stdio.h>
#include <dirent.h>
#include <poll.h>
#include <stdlib.h>
#include <time.h>
#include <sys/types.h>
#include <sys/stat.h>
#include <errno.h>
#include <string.h>
#include <unistd.h>



/** @brief Creates a directory or checks an existing one. Returns 0 if ready, -1 on error.
 * Crea o verifica una directory. Restituisce 0 se pronta, -1 in caso di errore. */
int ensure_directory(const char *path)
{
    if (mkdir(path, 0700) == 0) {
        return 0;
    }
    if (errno == EEXIST) {
        struct stat info;
        if (stat(path, &info) == 0) {
            if (S_ISDIR(info.st_mode)) {
                return 0;
            }
            errno = ENOTDIR;
        }
    }
    fprintf(stderr, "Cannot prepare directory %s: %s\n", path, strerror(errno));
    return -1;
}

/** @brief Deletes a stopped session’s temporary files and then its directory.
 * Elimina i file temporanei della sessione terminata e poi la sua directory. */
int remove_segment_session(const char *path)
{
    DIR *directory = opendir(path);
    if (directory == NULL) {
        return -1;
    }

    int saved_errno = 0;
    int fd = dirfd(directory);
    for (;;) {
        errno = 0;
        struct dirent *entry = readdir(directory);
        if (entry == NULL) {
            if (saved_errno == 0) {
                saved_errno = errno;
            }
            break;
        }
        if (strcmp(entry->d_name, ".") != 0 && strcmp(entry->d_name, "..") != 0 &&
            unlinkat(fd, entry->d_name, 0) == -1 && saved_errno == 0) {
            saved_errno = errno;
        }
    }

    if (closedir(directory) == -1 && saved_errno == 0) {
        saved_errno = errno;
    }
    if (saved_errno != 0) {
        errno = saved_errno;
        return -1;
    }
    return rmdir(path);
}

/** @brief Retries a missing file for about five seconds, polling for stop between attempts.
 * Riprova per circa cinque secondi se il file manca, controllando lo stop tra i tentativi. */
FILE *wait_open_file(const char *path, int stop_fd)
{
    const int open_attempts = 50;
    const int retry_delay_ms = 100;
    struct pollfd stop_event = { .fd = stop_fd, .events = POLLIN };

    for (int attempt = 1; ; ++attempt) {
        FILE *file = fopen(path, "r");
        if (file != NULL || errno != ENOENT) {
            return file;
        }
        if (attempt == open_attempts) {
            errno = ETIMEDOUT;
            return NULL;
        }

        int ready;
        do {
            ready = poll(&stop_event, 1, retry_delay_ms);
        } while (ready == -1 && errno == EINTR);

        if (ready == -1) {
            return NULL;
        }
        if (ready > 0) {
            errno = (stop_event.revents & POLLIN) ? ECANCELED : EIO;
            return NULL;
        }
    }
}

/** @brief Creates the archive directory and missing parents. The length excludes the final null byte.
 * Crea la directory dell’archivio e le cartelle padre mancanti. La lunghezza esclude il terminatore. */
int mkdir_archive_root(const char *archive_root, size_t archive_root_length)
{
    if (archive_root == NULL || archive_root_length == 0 ||
        memchr(archive_root, '\0', archive_root_length) != NULL) {
        errno = EINVAL;
        return -1;
    }

    char *path = strndup(archive_root, archive_root_length);
    if (path == NULL) {
        return -1;
    }

    /* Check the root itself even when the caller supplied a trailing slash. */
    while (archive_root_length > 1 && path[archive_root_length - 1] == '/') {
        path[--archive_root_length] = '\0';
    }

    int exit_code = 0;
    for (size_t end = 1; end <= archive_root_length; end++) {
        int is_root = end == archive_root_length;
        if (!is_root && (path[end] != '/' || path[end - 1] == '/')) {
            continue;
        }

        /* End the string temporarily to process one directory at a time. */
        char separator = path[end];
        path[end] = '\0';

        struct stat info;
        /* Follow existing parent aliases but require the archive root itself
         * to be a directory, as when creating a single level. */
        exit_code = is_root ? lstat(path, &info) : stat(path, &info);
        if (exit_code == -1 && errno == ENOENT) {
            if (mkdir(path, 0700) == 0 || errno == EEXIST) {
                exit_code = is_root ? lstat(path, &info) : stat(path, &info);
            }
        }
        if (exit_code == 0 && !S_ISDIR(info.st_mode)) {
            errno = ENOTDIR;
            exit_code = -1;
        }

        path[end] = separator;
        if (exit_code == -1) {
            break;
        }
    }

    int saved_errno = errno;
    free(path);
    errno = saved_errno;
    return exit_code;
}

/** @brief Creates a camera event directory and writes its path to event_path. Reports duplicates with EEXIST.
 * Crea la directory dell’evento e scrive il percorso in event_path. Segnala i duplicati con EEXIST. */
int mkdir_camera_event(const char *archive_root,
                                const char *camera,
                                char *event_path,
                                size_t event_path_capacity){
    if (archive_root == NULL ||
        archive_root[0] == '\0' ||
        event_path == NULL ||
        camera == NULL ||
        camera[0] == '\0' ||
        strchr(camera, '/') != NULL ||
        strcmp(camera, ".") == 0 ||
        strcmp(camera, "..") == 0) {
        errno = EINVAL;
        return -1;
    }

    struct tm local_date;
    struct tm utc_date;
    time_t instant = time(NULL);
    char folder_day[9]; // YYYYMMGG\0 --> 9 characters
    char event_name[19]="evt-"; //evt-20261204233045\0 --> 19 characters

    // conversion in local time to build the folder name
    if(localtime_r(&instant, &local_date) == NULL){
        perror("Error in localtime_r");
        return -1;
    }
    if(strftime(folder_day, sizeof(folder_day), "%Y%m%d",&local_date) == 0){
        fprintf(stderr, "[day] Buffer too small\n");
        return -1;
    }

    // conversion in UTC time to build the event name
    if(gmtime_r(&instant, &utc_date) == NULL){
        perror("Error in gmtime_r");
        return -1;
    }
    if(strftime(event_name+4, sizeof(event_name)-4, "%Y%m%d%H%M%S", &utc_date) == 0){
        fprintf(stderr, "[event] Buffer too small\n");
        return -1;
    }

    // root/day/camera/evt-TS
    // /home/pi/projects/synapse/cerberus/events/20261204/main_camera/evt-20261204221200
    int path_length = snprintf(event_path, event_path_capacity, "%s/%s/%s/%s",
                               archive_root, folder_day, camera, event_name);
    if (path_length < 0) {
        return -1;
    }
    if ((size_t)path_length >= event_path_capacity) {
        errno = ENAMETOOLONG;
        return -1;
    }

    size_t day_end = strlen(archive_root) + 1 + strlen(folder_day);
    size_t camera_end = day_end + 1 + strlen(camera);
    const size_t parent_ends[] = {day_end, camera_end};

    /*
     * Reuse the full path buffer to create the day and camera directories.
     * Each iteration temporarily replaces a slash with '\0' so mkdir sees
     * only the path up to that level. Reuse an existing entry only after
     * confirming that it is a directory. Restore the slash so the full path
     * is ready for the final mkdir call.
     */
    for (size_t i = 0; i < sizeof parent_ends / sizeof parent_ends[0]; i++) {
        size_t end = parent_ends[i];
        event_path[end] = '\0'; // Use only the day or camera prefix for mkdir.
        int result = mkdir(event_path, 0755);
        if (result == -1 && errno == EEXIST) {
            struct stat file_info;
            result = lstat(event_path, &file_info);
            if (result == 0 && !S_ISDIR(file_info.st_mode)) {
                errno = ENOTDIR;
                result = -1;
            }
        }
        event_path[end] = '/';
        if (result == -1) {
            return -1;
        }
    }

    // An existing event must be reported to the caller as EEXIST.
    return mkdir(event_path, 0755);
}
