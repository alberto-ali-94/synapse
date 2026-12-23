#ifndef CERBERUS_CORE_CERBERUS_CONFIG_H
#define CERBERUS_CORE_CERBERUS_CONFIG_H

#define CERBERUS_CONFIG_PATH ".private/cerberus.conf"

typedef struct {
    char rtsp_url[2048];
    char onvif_host[256];
    char onvif_port[6];
    char onvif_username[256];
    char onvif_password[512];
    char device_id[24];
    char camera_id[24];
    char upload_url[2048];
} CerberusConfig;

/** @brief Loads and validates the private Cerberus configuration (RTSP, ONVIF, device and camera IDs, upload URL). Returns 0 on success or -1 on error, leaving config unchanged.
 * Carica e valida la configurazione privata di Cerberus (RTSP, ONVIF, ID di dispositivo e camera, URL di upload). Restituisce 0 in caso di successo o -1 in caso di errore, lasciando config invariata. */
int load_cerberus_config(const char *path, CerberusConfig *config);

#endif
