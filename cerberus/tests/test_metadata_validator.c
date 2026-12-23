#include "metadata/metadata_validator.h"

#include <cjson/cJSON.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define DEVICE "cerberus-01"
#define CAMERA "main_camera"
#define START "2026-12-19T14:02:00Z"
#define OBS "{\"face\":\"Unknown\",\"frame_index\":[0,7],\"timestamp_seconds\":[null,0.25]}"
#define ARRAY "[" OBS "]"
#define RESULT "{\"status\":\"completed\",\"observations\":" ARRAY "}"
#define LENGTH(a) (sizeof(a) / sizeof((a)[0]))

static const char valid[] =
    "{\"schema_version\":1,\"device_id\":\"" DEVICE "\",\"camera_id\":\"" CAMERA "\","
    "\"type\":\"motion\",\"started_at\":\"" START "\",\"duration_ms\":1500,"
    "\"recognition\":" RESULT "}\n";

static size_t checks, live, attempts, fail_at;
static int failures;

static void *allocate(size_t size)
{
    if (++attempts == fail_at) return NULL;
    void *p = malloc(size);
    if (p) ++live;
    return p;
}

static void release(void *p)
{
    if (p) --live;
    free(p);
}

static void check(const char *json, const char *device, const char *camera,
                  const char *start, int expected)
{
    char copy[2048];
    if (json && strlen(json) >= sizeof copy) abort();
    if (json) strcpy(copy, json);
    int actual = validate_metadata(json, device, camera, start);
    ++checks;
    if (actual != expected || live || (json && strcmp(json, copy))) {
        fprintf(stderr, "FAIL case %zu: expected %d, got %d, live allocations %zu: %s\n",
                checks, expected, actual, live, json ? copy : "(null)");
        ++failures;
    }
}

/* Replace exactly one fragment to isolate each contract rule. */
static void change(const char *from, const char *to, int expected)
{
    char json[2048];
    const char *at = strstr(valid, from);
    if (!at || strstr(at + strlen(from), from)) abort();
    int n = snprintf(json, sizeof json, "%.*s%s%s", (int)(at - valid), valid,
                     to, at + strlen(from));
    if (n < 0 || (size_t)n >= sizeof json) abort();
    check(json, DEVICE, CAMERA, START, expected);
}

int main(void)
{
    cJSON_Hooks hooks = {allocate, release};
    cJSON_InitHooks(&hooks);
    check(valid, DEVICE, CAMERA, START, 1);
    /* Fail each individual allocation of a successful parse. */
    size_t allocations = attempts;
    for (fail_at = 1; fail_at <= allocations; ++fail_at) {
        attempts = 0;
        check(valid, DEVICE, CAMERA, START, 0);
    }
    fail_at = 0;
    change("1500", "null", 1);
    change("1500", "1.5e+3", 1);
    change("1500", "1.0", 1);
    change("1500", "4294967296", 1);
    change(ARRAY, "[]", 1);
    change(ARRAY, "[" OBS "," OBS "]", 1);
    change(RESULT, "{\"observations\":[],\"status\":\"failed\"}", 1);
    change("[null,0.25]", "[null,null]", 1);
    change("[null,0.25]", "[0,2.1e-3]", 1);
    change("[0,7]", "[0.0,1e2]", 1);
    change("Unknown", "Jos\\u00e9", 1);
    change("Unknown", "José", 1);
    change("Unknown", "\\uD83D\\uDE00", 1);
    change("Unknown", "Uncertain", 1);
    change("Unknown", "Unusable", 1);
    change("Unknown", "\\\\u0000", 1);
    change("motion", "mot\\u0069on", 1);
    change("\"schema_version\":1", "\"schema_version\":1.0", 1);

    const char *keys[] = {"schema_version", "device_id", "camera_id", "type",
        "started_at", "duration_ms", "recognition", "status", "observations",
        "face", "frame_index", "timestamp_seconds"};
    for (size_t i = 0; i < LENGTH(keys); ++i) {
        char key[64], duplicate[128];
        snprintf(key, sizeof key, "\"%s\":", keys[i]);
        snprintf(duplicate, sizeof duplicate, "%snull,%s", key, key);
        change(key, "\"missing\":", 0);
        change(key, duplicate, 0);
    }
    change("\"face\":\"Unknown\"", "\"face\":\"Unknown\",\"f\\u0061ce\":\"Other\"", 0);
    change("\"type\":\"motion\"", "\"type\":\"motion\",\"type\":\"motion\"", 0);
    change("\"status\":\"completed\"", "\"status\":\"completed\",\"status\":\"failed\"", 0);
    change("\"device_id\"", "\"Device_id\"", 0);

    const char *bad_args[] = {NULL, ""};
    for (size_t i = 0; i < LENGTH(bad_args); ++i) {
        check(valid, bad_args[i], CAMERA, START, 0);
        check(valid, DEVICE, bad_args[i], START, 0);
        check(valid, DEVICE, CAMERA, bad_args[i], 0);
    }
    check(valid, "cerberus-02", CAMERA, START, 0);
    check(valid, DEVICE, "other", START, 0);
    check(valid, DEVICE, CAMERA, "2026-12-19T14:02:01Z", 0);
    change("motion", "Motion", 0);
    change("completed", "failed", 0);
    change("completed", "Completed", 0);
    change("completed", "pending", 0);
    change("Unknown", "\\u12zz", 0);
    change("Unknown", "\xc0\x80", 0);
    change("Unknown", "\xed\xa0\x80", 0);
    change("Unknown", "\xf4\x90\x80\x80", 0);
    change("Unknown", "\xe2", 0);
    check("{\"\xf0\x90", DEVICE, CAMERA, START, 0);
    change("Unknown", "", 0);
    change("Unknown", "x\nx", 0);
    change("motion", "motion\\u0000extra", 0);
    change("Unknown", "\\uD800", 0);
    change("Unknown", "\\q", 0);

    const char *bad_types[] = {"true", "false", "{}", "\"1\"", "[]", "null", "42"};
    for (size_t i = 0; i < LENGTH(bad_types); ++i) {
        const char *bad = bad_types[i];
        change("\"" DEVICE "\"", bad, 0);
        change("\"" CAMERA "\"", bad, 0);
        change("\"" START "\"", bad, 0);
        change("\"motion\"", bad, 0);
        change("\"completed\"", bad, 0);
        if (strcmp(bad, "\"1\"")) change("\"Unknown\"", bad, 0);
        change(RESULT, bad, 0);
        if (strcmp(bad, "[]")) change(ARRAY, bad, 0);
        change(OBS, bad, 0);
        change("[0,7]", bad, 0);
        change("[null,0.25]", bad, 0);
        if (strcmp(bad, "null") && strcmp(bad, "42")) change("1500", bad, 0);
        char version[64];
        snprintf(version, sizeof version, "\"schema_version\":%s", bad);
        change("\"schema_version\":1", version, 0);
    }
    change("\"schema_version\":1", "\"schema_version\":1.1", 0);
    change("\"schema_version\":1", "\"schema_version\":0", 0);
    change("1500", "0", 0);
    change("1500", "1.5", 0);
    change("1500", "-1", 0);
    change("1500", "1e999", 0);
    change(ARRAY, "[" OBS ",null]", 0);
    change("[0,7]", "[0]", 0);
    change("[null,0.25]", "[0]", 0);
    change("[0,7]", "[0,1.2]", 0);
    change("[0,7]", "[0,null]", 0);
    const char *bad_numbers[] = {"-1", "1e999", "-1e999", "true", "\"0\"", "[]", "{}"};
    for (size_t i = 0; i < LENGTH(bad_numbers); ++i) {
        char values[64];
        snprintf(values, sizeof values, "[0,%s]", bad_numbers[i]);
        change("[0,7]", values, 0);
        change("[null,0.25]", values, 0);
    }
    const char *malformed[] = {NULL, "", " ", "null", "true", "42", "[]", "{}",
                               "{", "{bad}", "{\"schema_version\":1,}", "\\"};
    for (size_t i = 0; i < LENGTH(malformed); ++i) {
        check(malformed[i], DEVICE, CAMERA, START, 0);
    }
    const char *invalid_tokens[] = {"01", "1.", "1.e2", "1e", "1e+", "NaN", "Infinity",
                                    "+1", ".5", "1\v", "-.1"};
    for (size_t i = 0; i < LENGTH(invalid_tokens); ++i) change("1500", invalid_tokens[i], 0);
    change("\n", "{}", 0);
    change("\n", " garbage", 0);
    change("}\n", "", 0);

    cJSON_InitHooks(NULL);
    printf("%zu checks, %d failures\n", checks, failures);
    return failures ? EXIT_FAILURE : EXIT_SUCCESS;
}
