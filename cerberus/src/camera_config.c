#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif

#include "camera_config.h"
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

/** @brief Opens a regular configuration file readable only by its owner.
 * Apre un file di configurazione regolare, accessibile solo al proprietario. */
static FILE *open_private_config(const char *path)
{
    const int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
    if (fd == -1) {
        perror(path);
        return NULL;
    }

    struct stat info;
    if (fstat(fd, &info) == -1) {
        perror(path);
    } else if (!S_ISREG(info.st_mode) || info.st_uid != geteuid() || (info.st_mode & 0077) != 0) {
        fprintf(stderr, "%s: use a regular file owned by the current user with mode 600\n", path);
    } else {
        FILE *stream = fdopen(fd, "r");
        if (stream != NULL) {
            return stream;
        }
        perror(path);
    }
    close(fd);
    return NULL;
}

/** @brief Reads and validates the camera configuration without logging its values.
 * Legge e verifica la configurazione della videocamera senza registrare i valori. */
int load_camera_config(const char *path, CameraConfig *config)
{
    FILE *stream = open_private_config(path);
    if (stream == NULL) {
        return -1;
    }

    CameraConfig parsed = {0};
    struct {
        const char *name;
        char *value;
        size_t capacity;
    } fields[] = {
        {"RTSP_URL", parsed.rtsp_url, sizeof parsed.rtsp_url},
        {"ONVIF_HOST", parsed.onvif_host, sizeof parsed.onvif_host},
        {"ONVIF_PORT", parsed.onvif_port, sizeof parsed.onvif_port},
        {"ONVIF_USERNAME", parsed.onvif_username, sizeof parsed.onvif_username},
        {"ONVIF_PASSWORD", parsed.onvif_password, sizeof parsed.onvif_password},
    };
    const size_t field_count = sizeof fields / sizeof fields[0];
    char *line = NULL;
    size_t capacity = 0;
    size_t line_number = 0;
    int result = -1;

    for (ssize_t length; (length = getline(&line, &capacity, stream)) >= 0;) {
        ++line_number;
        if (memchr(line, '\0', (size_t)length) != NULL) {
            fprintf(stderr, "%s:%zu: invalid configuration line\n", path, line_number);
            goto done;
        }
        if (length > 0 && line[length - 1] == '\n') {
            --length;
        }
        if (length > 0 && line[length - 1] == '\r') {
            --length;
        }
        line[length] = '\0';
        if (length == 0 || line[0] == '#') {
            continue;
        }

        char *value = strchr(line, '=');
        if (value == NULL) {
            fprintf(stderr, "%s:%zu: expected KEY=value\n", path, line_number);
            goto done;
        }
        *value++ = '\0';

        size_t index = 0;
        while (index < field_count && strcmp(line, fields[index].name) != 0) {
            ++index;
        }
        const size_t value_length = strlen(value);
        if (index == field_count || value_length == 0 ||
            value_length >= fields[index].capacity || fields[index].value[0] != '\0') {
            fprintf(stderr, "%s:%zu: unknown, duplicate, empty or oversized setting\n", path, line_number);
            goto done;
        }
        memcpy(fields[index].value, value, value_length + 1);
    }
    if (ferror(stream) || !feof(stream)) {
        perror(path);
        goto done;
    }
    for (size_t index = 0; index < field_count; ++index) {
        if (fields[index].value[0] == '\0') {
            fprintf(stderr, "%s: missing %s\n", path, fields[index].name);
            goto done;
        }
    }

    const char prefix[] = "rtsp://";
    if (strncmp(parsed.rtsp_url, prefix, sizeof prefix - 1) != 0 ||
        parsed.rtsp_url[sizeof prefix - 1] == '\0') {
        fprintf(stderr, "%s: RTSP_URL must contain an rtsp:// stream URL\n", path);
        goto done;
    }
    const unsigned long port = strtoul(parsed.onvif_port, NULL, 10);
    if (strspn(parsed.onvif_port, "0123456789") != strlen(parsed.onvif_port) ||
        port == 0 || port > 65535) {
        fprintf(stderr, "%s: ONVIF_PORT must be between 1 and 65535\n", path);
        goto done;
    }

    *config = parsed;
    result = 0;

done:
    free(line);
    fclose(stream);
    return result;
}
