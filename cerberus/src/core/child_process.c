#define _POSIX_C_SOURCE 200809L

#include "core/child_process.h"
#include <errno.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;

/** @brief Starts a child and returns its PID. Pass 1 and a pipe to redirect stdout.
 * Avvia un figlio e ne restituisce il PID. Passa 1 e una pipe per redirigere stdout. */
int run_child_pd(pid_t *pid, const char *path, char *const argv[],
                 int redirect_stdout, const int pipe_fd[2])
{
    sigset_t child_mask;
    if (sigprocmask(SIG_SETMASK, NULL, &child_mask) == -1 ||
        sigdelset(&child_mask, SIGINT) == -1 || sigdelset(&child_mask, SIGTERM) == -1) {
        perror("Cannot set child signal mask");
        return 1;
    }

    posix_spawn_file_actions_t actions;
    posix_spawn_file_actions_t *file_actions = NULL;
    int rc = 0;

    if (redirect_stdout == 1) {
        if (pipe_fd == NULL) {
            fprintf(stderr, "Cannot redirect child stdout without a pipe\n");
            return 1;
        }

        rc = posix_spawn_file_actions_init(&actions);
        if (rc != 0) {
            fprintf(stderr, "Cannot initialize spawn actions: %s\n", strerror(rc));
            return 1;
        }
        file_actions = &actions;

        rc = posix_spawn_file_actions_addclose(&actions, pipe_fd[0]);
        if (rc == 0) {
            rc = posix_spawn_file_actions_adddup2(&actions, pipe_fd[1], STDOUT_FILENO);
        }
        if (rc == 0 && pipe_fd[1] != STDOUT_FILENO) {
            rc = posix_spawn_file_actions_addclose(&actions, pipe_fd[1]);
        }
    }

    if (rc == 0) {
        posix_spawnattr_t attributes;
        rc = posix_spawnattr_init(&attributes);
        if (rc == 0) {
            rc = posix_spawnattr_setsigmask(&attributes, &child_mask);
            if (rc == 0) {
                rc = posix_spawnattr_setflags(&attributes, POSIX_SPAWN_SETSIGMASK);
            }
            if (rc == 0) {
                rc = posix_spawnp(pid, path, file_actions, &attributes, argv, environ);
            }
            posix_spawnattr_destroy(&attributes);
        }
        if (rc != 0) {
            fprintf(stderr, "Cannot start %s: %s\n", path, strerror(rc));
        }
    } else {
        fprintf(stderr, "Cannot configure child stdout: %s\n", strerror(rc));
    }

    if (file_actions != NULL) {
        int destroy_rc = posix_spawn_file_actions_destroy(file_actions);
        if (destroy_rc != 0) {
            fprintf(stderr, "Cannot destroy spawn actions: %s\n", strerror(destroy_rc));
        }
    }

    return rc == 0 ? 0 : 1;
}

/** @brief Sends SIGTERM to the child. Returns 0 if the signal was sent or the process is gone.
 * Invia SIGTERM al figlio. Restituisce 0 se invia il segnale o il processo è già terminato. */
int request_child_stop(pid_t pid, const char *name)
{
    if (kill(pid, SIGTERM) == -1 && errno != ESRCH) {
        fprintf(stderr, "Cannot stop %s: %s\n", name, strerror(errno));
        return 1;
    }
    return 0;
}

/** @brief Waits for the child and reaps it, retrying on EINTR. Returns 0 if waitpid succeeds.
 * Attende e raccoglie il figlio, riprovando su EINTR. Restituisce 0 se waitpid riesce. */
int reap_child(pid_t pid, const char *name)
{
    pid_t waited;
    do {
        waited = waitpid(pid, NULL, 0);
    } while (waited == -1 && errno == EINTR);

    if (waited == -1) {
        fprintf(stderr, "Cannot wait for %s: %s\n", name, strerror(errno));
        return 1;
    }
    return 0;
}

/** @brief Copies the published clip path and UTC start time into a new FIFO entry. Returns 0 or -1 on error.
 * Copia il percorso della clip pubblicata e l'orario di inizio UTC in una nuova voce FIFO. Restituisce 0 o -1 in caso di errore. */
int queue_recognition_job(RecognitionJob **first, RecognitionJob **last,
                          const char *clip_path, const char *started_at)
{
    RecognitionJob *job;
    if (strlen(started_at) != sizeof job->started_at - 1) {
        return -1;
    }
    job = malloc(sizeof *job + strlen(clip_path) + 1);
    if (job == NULL) {
        return -1;
    }
    job->next = NULL;
    strcpy(job->started_at, started_at);
    strcpy(job->clip_path, clip_path);
    if (*last != NULL) {
        (*last)->next = job;
    } else {
        *first = job;
    }
    *last = job;
    return 0;
}

/** @brief Removes the first clip from the recognition queue.
 * Rimuove la prima clip dalla coda di riconoscimento. */
void remove_recognition_job(RecognitionJob **first, RecognitionJob **last)
{
    RecognitionJob *job = *first;
    *first = job->next;
    if (*first == NULL) {
        *last = NULL;
    }
    free(job);
}
