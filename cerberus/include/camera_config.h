#ifndef CERBERUS_CAMERA_CONFIG_H
#define CERBERUS_CAMERA_CONFIG_H

#define CAMERA_CONFIG_PATH ".private/camera.conf"

typedef struct {
    char rtsp_url[2048];
    char onvif_host[256];
    char onvif_port[6];
    char onvif_username[256];
    char onvif_password[512];
} CameraConfig;

/** @brief Loads camera settings from a private file owned by the current user.
 * Carica le impostazioni da un file privato di proprietà dell'utente corrente. */
int load_camera_config(const char *path, CameraConfig *config);

#endif
