#ifndef CERBERUS_METADATA_METADATA_VALIDATOR_H
#define CERBERUS_METADATA_METADATA_VALIDATOR_H

/** @brief Validates event metadata against the schema, source identifiers and expected UTC start. Returns 1 if valid, 0 otherwise. Inputs remain caller-owned.
 * Valida i metadati evento rispetto allo schema, agli identificativi della sorgente e all’inizio UTC atteso. Restituisce 1 se validi, altrimenti 0. Gli input restano di proprietà del chiamante. */
int validate_metadata(
    const char *json,
    const char *expected_device_id,
    const char *expected_camera_id,
    const char *expected_started_at
);

#endif
