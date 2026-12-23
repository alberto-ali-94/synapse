#ifndef CERBERUS_NETWORK_UPLOAD_CLIENT_H
#define CERBERUS_NETWORK_UPLOAD_CLIENT_H

/** @brief Sends event metadata and MP4 to the upload server via multipart PUT and reports the HTTP status. Returns 0 when the transfer completes, nonzero on error.
 * Invia al server di upload i metadati dell'evento e la clip MP4 tramite PUT multipart e restituisce lo stato HTTP in http_status. Restituisce 0 se il trasferimento termina, un valore diverso da zero in caso di errore. */
int send_event(
    const char *upload_url,
    const char *event_id,
    const char *metadata_json,
    const char *clip_path,
    long *http_status
);

#endif
