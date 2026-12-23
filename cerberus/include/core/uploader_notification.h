#ifndef CERBERUS_CORE_UPLOADER_NOTIFICATION_H
#define CERBERUS_CORE_UPLOADER_NOTIFICATION_H

#ifndef UPLOADER_SOCKET_PATH
#define UPLOADER_SOCKET_PATH "/run/cerberus/uploader.sock"
#endif

/** @brief Send one wake-up byte on a nonblocking Unix datagram socket.
 * Restituisce 0 se inviato, 1 se perso per un errore previsto, -1 per altri errori.
 * In entrambi i casi di errore errno indica la causa. */
int notify_uploader(int fd);

#endif
