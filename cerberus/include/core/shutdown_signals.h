#ifndef CERBERUS_CORE_SHUTDOWN_SIGNALS_H
#define CERBERUS_CORE_SHUTDOWN_SIGNALS_H

typedef struct {
    unsigned int number;
    unsigned int sender_pid;
} ShutdownSignal;

/** @brief Blocks SIGINT and SIGTERM in the caller and opens a descriptor to receive them.
 * Blocca SIGINT e SIGTERM nel chiamante e apre un descrittore per riceverli. */
int open_shutdown_signal_fd(void);

/** @brief Reads one signal from a ready descriptor. Returns 0 on success or -1 on error.
 * Legge un segnale dal descrittore pronto. Restituisce 0 in caso di successo o -1 in caso di errore. */
int read_shutdown_signal(int fd, ShutdownSignal *signal);

#endif
