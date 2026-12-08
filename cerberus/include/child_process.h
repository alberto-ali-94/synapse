#ifndef CHILD_PROCESS_H
#define CHILD_PROCESS_H

#include <sys/types.h>

/** @brief Starts a child and leaves the pipe and wait to the caller. Redirects stdout only if the flag is 1.
 * Avvia un figlio e lascia al chiamante pipe e attesa. Redirige stdout solo con flag a 1. */
int run_child_pd(pid_t *pid, const char *path, char *const argv[],
                 int redirect_stdout, const int pipe_fd[2]);

/** @brief Sends SIGTERM to the child. Returns 0 if the signal was sent or the process is gone.
 * Invia SIGTERM al figlio. Restituisce 0 se invia il segnale o il processo è già terminato. */
int request_child_stop(pid_t pid, const char *name);
/** @brief Waits for the child and reaps it, retrying on EINTR. Returns 0 if waitpid succeeds.
 * Attende e raccoglie il figlio, riprovando su EINTR. Restituisce 0 se waitpid riesce. */
int reap_child(pid_t pid, const char *name);

#endif
