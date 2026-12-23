#define _POSIX_C_SOURCE 200809L
#ifdef __APPLE__
#define _DARWIN_C_SOURCE
#endif

#include "core/cerberus_config.h"
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <curl/curl.h>

/** @brief Checks that an identifier is nonempty and contains only ASCII letters, digits, hyphens or underscores.
 * Verifica che un identificativo non sia vuoto e contenga solo lettere ASCII, cifre, trattini o underscore. */
static int is_valid_identifier(const char *identifier){
    const char allowed[] =
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    "0123456789-_";
    if(identifier == NULL || identifier[0] == '\0'){
        return 0;
    }
    return strspn(identifier, allowed) == strlen(identifier);
}



/** @brief Checks that the upload URL can be parsed as HTTPS and has no embedded credentials. Returns 1 if valid, 0 otherwise.
 * Verifica che l'URL di upload sia HTTPS, analizzabile e privo di credenziali integrate. Restituisce 1 se valido, altrimenti 0. */
static int is_valid_upload_url(const char *address){
    int exit_code = 0;
    char *scheme = NULL;
    CURLU *url = curl_url();
    if (url == NULL){
        fprintf(stderr,"Error in curl_url()\n");
        goto cleanup;
    }
    if(address == NULL || address[0]=='\0'){
        fprintf(stderr, "Upload address not valid\n");
        goto cleanup;
    }


    CURLUcode rc = curl_url_set(
        url,
        CURLUPART_URL,
        address,
        CURLU_DISALLOW_USER
    );
    if (rc != CURLUE_OK){
        fprintf(stderr,"Upload address parsing failed\n");
        goto cleanup;
    }


    rc = curl_url_get(url, CURLUPART_SCHEME, &scheme, 0);
    if (rc != CURLUE_OK){
        fprintf(stderr,"Upload address parsing failed\n");
        goto cleanup;
    }
    if (strcmp(scheme, "https") != 0){
        fprintf(stderr, "Invalid scheme. Only https accepted\n");
        goto cleanup;
    }

    exit_code = 1;

    cleanup:
        if(scheme != NULL){
            curl_free(scheme);
        }
        if(url != NULL){
            curl_url_cleanup(url);
        }
        return exit_code;
}




/** @brief Opens a regular Cerberus configuration file owned by the effective user with no group or other permissions. Returns a stream or NULL on error.
 * Apre un file regolare di configurazione di Cerberus di proprietà dell'utente effettivo, senza permessi per gruppo o altri. Restituisce uno stream o NULL in caso di errore. */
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

/** @brief Loads and validates the private Cerberus configuration (RTSP, ONVIF, device and camera IDs, upload URL). Returns 0 on success or -1 on error, leaving config unchanged.
 * Carica e valida la configurazione privata di Cerberus (RTSP, ONVIF, ID di dispositivo e camera, URL di upload). Restituisce 0 in caso di successo o -1 in caso di errore, lasciando config invariata. */
int load_cerberus_config(const char *path, CerberusConfig *config)
{
    FILE *stream = open_private_config(path);
    if (stream == NULL) {
        return -1;
    }

    CerberusConfig parsed = {0};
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
        {"DEVICE_ID", parsed.device_id, sizeof parsed.device_id},
        {"CAMERA_ID", parsed.camera_id, sizeof parsed.camera_id},
        {"UPLOAD_URL", parsed.upload_url, sizeof parsed.upload_url},
    };
    const size_t field_count = sizeof fields / sizeof fields[0];
    char *line = NULL;
    size_t capacity = 0;
    size_t line_number = 0;
    int exit_code = -1;

    for (ssize_t length; (length = getline(&line, &capacity, stream)) >= 0;) {
        ++line_number;
        if (memchr(line, '\0', (size_t)length) != NULL) {
            fprintf(stderr, "%s:%zu: invalid configuration line\n", path, line_number);
            goto cleanup;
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
            goto cleanup;
        }
        *value++ = '\0';

        // Accept the previous configuration key as an alias for UPLOAD_URL.
        const char *key = strcmp(line, "ATLAS_URL") == 0 ? "UPLOAD_URL" : line;
        size_t index = 0;
        while (index < field_count && strcmp(key, fields[index].name) != 0) {
            ++index;
        }
        const size_t value_length = strlen(value);
        if (index == field_count || value_length == 0 ||
            value_length >= fields[index].capacity || fields[index].value[0] != '\0') {
            fprintf(stderr, "%s:%zu: unknown, duplicate, empty or oversized setting\n", path, line_number);
            goto cleanup;
        }
        memcpy(fields[index].value, value, value_length + 1);
    }
    if (ferror(stream) || !feof(stream)) {
        perror(path);
        goto cleanup;
    }
    for (size_t index = 0; index < field_count; ++index) {
        if (fields[index].value[0] == '\0') {
            fprintf(stderr, "%s: missing %s\n", path, fields[index].name);
            goto cleanup;
        }
    }

    const char prefix[] = "rtsp://";
    if (strncmp(parsed.rtsp_url, prefix, sizeof prefix - 1) != 0 ||
        parsed.rtsp_url[sizeof prefix - 1] == '\0') {
        fprintf(stderr, "%s: RTSP_URL must contain an rtsp:// stream URL\n", path);
        goto cleanup;
    }
    const unsigned long port = strtoul(parsed.onvif_port, NULL, 10);
    if (strspn(parsed.onvif_port, "0123456789") != strlen(parsed.onvif_port) ||
        port == 0 || port > 65535) {
        fprintf(stderr, "%s: ONVIF_PORT must be between 1 and 65535\n", path);
        goto cleanup;
    }

    if(is_valid_identifier(parsed.device_id)==0){
        fprintf(stderr,"%s DEVICE_ID must contain only letters, digits, hyphens and underscores",parsed.device_id);
        goto cleanup;
    }
    if(is_valid_identifier(parsed.camera_id)==0){
        fprintf(stderr,"%s CAMERA_ID must contain only letters, digits, hyphens and underscores",parsed.camera_id);
        goto cleanup;
    }
    if(is_valid_upload_url(parsed.upload_url)==0){
        goto cleanup;
    }


    *config = parsed;
    exit_code = 0;

cleanup:
    free(line);
    fclose(stream);
    return exit_code;
}
