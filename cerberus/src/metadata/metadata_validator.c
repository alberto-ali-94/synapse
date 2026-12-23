#include "metadata/metadata_validator.h"

#include <cjson/cJSON.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

/** @brief Returns a required JSON field only if its name occurs exactly once.
 * Restituisce un campo JSON obbligatorio se il suo nome compare esattamente una volta. */
static const cJSON *required_field(const cJSON *root, const char *name)
{
    const cJSON *field = cJSON_GetObjectItemCaseSensitive(root, name);
    if (field == NULL) {
        fprintf(stderr, "Error: %s missing\n", name);
        return NULL;
    }
    for (const cJSON *item = field->next; item != NULL; item = item->next) {
        if (strcmp(item->string, name) == 0) {
            fprintf(stderr, "Error: duplicate %s\n", name);
            return NULL;
        }
    }
    return field;
}

/** @brief Returns a required nonempty JSON string, or NULL if missing, duplicated or invalid.
 * Restituisce una stringa JSON obbligatoria non vuota, o NULL se mancante, duplicata o non valida. */
static const char *required_string(const cJSON *root, const char *name)
{
    const cJSON *field = required_field(root, name);
    if (field == NULL) {
        return NULL;
    }
    const char *value = cJSON_GetStringValue(field);
    if (value == NULL || *value == '\0') {
        fprintf(stderr, "Error: %s must be a nonempty string\n", name);
        return NULL;
    }
    return value;
}

/** @brief Checks that a required JSON string matches the expected value.
 * Verifica che una stringa JSON obbligatoria corrisponda al valore atteso. */
static int validate_string_field(const cJSON *root, const char *field_name,
                                 const char *expected_value)
{
    const char *value = required_string(root, field_name);
    if (value == NULL) {
        return 0;
    }
    if (strcmp(value, expected_value) != 0) {
        fprintf(stderr, "Error: %s does not match the expected value\n", field_name);
        return 0;
    }
    return 1;
}

/** @brief Checks that a JSON number is finite, integral and at least the given minimum.
 * Verifica che un numero JSON sia finito, intero e maggiore o uguale al minimo indicato. */
static int is_integer_at_least(const cJSON *item, double minimum)
{
    return cJSON_IsNumber(item) && isfinite(item->valuedouble) &&
           item->valuedouble >= minimum && floor(item->valuedouble) == item->valuedouble;
}

/** @brief Validates duration_ms as null or a positive finite integer.
 * Valida duration_ms come null o intero finito positivo. */
static int validate_duration(const cJSON *root)
{
    const cJSON *duration = required_field(root, "duration_ms");
    if (duration == NULL) {
        return 0;
    }
    if (!cJSON_IsNull(duration) && !is_integer_at_least(duration, 1)) {
        fprintf(stderr, "Error: duration_ms must be null or a positive finite integer\n");
        return 0;
    }
    return 1;
}

/** @brief Validates a face observation and its matching frame-index and timestamp arrays.
 * Valida una rilevazione di un volto e i relativi array di indici dei frame e timestamp. */
static int validate_observation(const cJSON *observation)
{
    if (!cJSON_IsObject(observation)) {
        fprintf(stderr, "Error: observation must be an object\n");
        return 0;
    }
    if (required_string(observation, "face") == NULL) {
        return 0;
    }
    const cJSON *frames = required_field(observation, "frame_index");
    const cJSON *times = required_field(observation, "timestamp_seconds");
    if (frames == NULL || times == NULL) {
        return 0;
    }
    if (!cJSON_IsArray(frames) || frames->child == NULL || !cJSON_IsArray(times)) {
        fprintf(stderr, "Error: frame_index and timestamp_seconds must be nonempty arrays\n");
        return 0;
    }

    /* Walk the two linked lists in lockstep, including null timestamps. */
    const cJSON *frame = frames->child;
    const cJSON *time = times->child;
    for (size_t i = 0; frame && time; ++i, frame = frame->next, time = time->next) {
        if (!is_integer_at_least(frame, 0)) {
            fprintf(stderr, "Error: frame_index[%zu] must be a nonnegative finite integer\n", i);
            return 0;
        }
        if (!cJSON_IsNull(time) && (!cJSON_IsNumber(time) ||
            !isfinite(time->valuedouble) || time->valuedouble < 0)) {
            fprintf(stderr, "Error: timestamp_seconds[%zu] must be null or a nonnegative finite number\n", i);
            return 0;
        }
    }
    if (frame || time) {
        fprintf(stderr, "Error: frame_index and timestamp_seconds lengths differ\n");
        return 0;
    }
    return 1;
}

/** @brief Validates recognition status and observations, requiring an empty array for failed recognition.
 * Valida lo stato del riconoscimento e le rilevazioni, richiedendo un array vuoto in caso di riconoscimento fallito. */
static int validate_recognition(const cJSON *root)
{
    const cJSON *recognition = required_field(root, "recognition");
    if (recognition == NULL) {
        return 0;
    }
    if (!cJSON_IsObject(recognition)) {
        fprintf(stderr, "Error: recognition must be an object\n");
        return 0;
    }
    const char *status = required_string(recognition, "status");
    if (status == NULL) {
        return 0;
    }
    int failed = strcmp(status, "failed") == 0;
    if (!failed && strcmp(status, "completed") != 0) {
        fprintf(stderr, "Error: recognition.status must be completed or failed\n");
        return 0;
    }
    const cJSON *observations = required_field(recognition, "observations");
    if (observations == NULL) {
        return 0;
    }
    if (!cJSON_IsArray(observations) || (failed && observations->child != NULL)) {
        fprintf(stderr, "Error: observations must be an array, empty for failed recognition\n");
        return 0;
    }
    size_t index = 0;
    const cJSON *item;
    cJSON_ArrayForEach(item, observations) {
        if (!validate_observation(item)) {
            fprintf(stderr, "Error: invalid recognition.observations[%zu]\n", index);
            return 0;
        }
        ++index;
    }
    return 1;
}

/** @brief Returns the width of a valid multibyte UTF-8 character, or 0 for an invalid sequence.
 * Restituisce la lunghezza di un carattere UTF-8 multibyte valido, o 0 per una sequenza non valida. */
static size_t utf8_width(const unsigned char *p)
{
    if (p[0] < 0xc2 || p[0] > 0xf4) {
        return 0;
    }
    size_t width = p[0] < 0xe0 ? 2 : (p[0] < 0xf0 ? 3 : 4);
    for (size_t i = 1; i < width; ++i) {
        if ((p[i] & 0xc0) != 0x80) {
            return 0;
        }
    }
    if ((p[0] == 0xe0 && p[1] < 0xa0) || (p[0] == 0xed && p[1] >= 0xa0) ||
        (p[0] == 0xf0 && p[1] < 0x90) || (p[0] == 0xf4 && p[1] >= 0x90)) {
        return 0;
    }
    return width;
}

/** @brief Checks JSON token syntax before cJSON parsing, rejecting invalid encodings, number forms and embedded NUL escapes.
 * Verifica la sintassi dei token JSON prima del parsing cJSON, rifiutando codifiche non valide, forme numeriche errate ed escape NUL incorporati. */
static int valid_json_tokens(const char *json)
{
    int in_string = 0;
    for (const char *p = json; *p; ++p) {
        if (*p == '"') {
            in_string = !in_string;
        } else if (in_string && *p == '\\') {
            ++p;
            if (!*p) {
                return 0;
            }
            if (*p == 'u') {
                if (strspn(p + 1, "0123456789abcdefABCDEF") < 4 ||
                    strncmp(p + 1, "0000", 4) == 0) {
                    return 0;
                }
                p += 4;
            }
        } else if ((unsigned char)*p >= 0x80) {
            size_t width = utf8_width((const unsigned char *)p);
            if (!in_string || !width) {
                return 0;
            }
            p += width - 1;
        } else if ((unsigned char)*p < 0x20) {
            if (in_string || !strchr(" \t\r\n", *p)) {
                return 0;
            }
        } else if (!in_string && (*p == '-' || (*p >= '0' && *p <= '9'))) {
            if (*p == '-') {
                ++p;
            }
            size_t digits = strspn(p, "0123456789");
            if (!digits || (*p == '0' && digits > 1)) {
                return 0;
            }
            p += digits;
            if (*p == '.') {
                digits = strspn(++p, "0123456789");
                if (!digits) {
                    return 0;
                }
                p += digits;
            }
            if (*p == 'e' || *p == 'E') {
                ++p;
                if (*p == '+' || *p == '-') {
                    ++p;
                }
                digits = strspn(p, "0123456789");
                if (!digits) {
                    return 0;
                }
                p += digits;
            }
            --p;
        }
    }
    return !in_string;
}

/** @brief Validates event metadata against the schema, source identifiers and expected UTC start. Returns 1 if valid, 0 otherwise.
 * Valida i metadati evento rispetto allo schema, agli identificativi della sorgente e all’inizio UTC atteso. Restituisce 1 se validi, altrimenti 0. */
int validate_metadata(
    const char *json,
    const char *expected_device_id,
    const char *expected_camera_id,
    const char *expected_started_at
)
{
    int exit_code = 0;
    cJSON *root = NULL;

    if (json == NULL || json[0] == '\0') {
        fprintf(stderr, "Error: JSON string empty\n");
        goto cleanup;
    }
    if (expected_device_id == NULL || expected_device_id[0] == '\0' ||
        expected_camera_id == NULL || expected_camera_id[0] == '\0' ||
        expected_started_at == NULL || expected_started_at[0] == '\0') {
        fprintf(stderr, "Error: expected device_id, camera_id and started_at must be nonempty\n");
        goto cleanup;
    }

    if (!valid_json_tokens(json)) {
        fprintf(stderr, "Error: invalid JSON token or embedded NUL escape\n");
        goto cleanup;
    }
    root = cJSON_ParseWithOpts(json, NULL, 1);
    if (root == NULL) {
        fprintf(stderr, "Error parsing JSON string\n");
        goto cleanup;
    }
    if (!cJSON_IsObject(root)) {
        fprintf(stderr, "Error: Root is not an object\n");
        goto cleanup;
    }

    const cJSON *version = required_field(root, "schema_version");
    if (version == NULL) {
        goto cleanup;
    }
    if (!cJSON_IsNumber(version)) {
        fprintf(stderr, "Error: schema_version is not a number\n");
        goto cleanup;
    }
    if (version->valuedouble != 1) {
        fprintf(stderr, "Error: schema_version not 1\n");
        goto cleanup;
    }

    exit_code = validate_string_field(root, "device_id", expected_device_id) &&
                 validate_string_field(root, "camera_id", expected_camera_id) &&
                 validate_string_field(root, "type", "motion") &&
                 validate_string_field(root, "started_at", expected_started_at) &&
                 validate_duration(root) && validate_recognition(root);

cleanup:
    cJSON_Delete(root);
    return exit_code;
}
