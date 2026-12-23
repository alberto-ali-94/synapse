#define _POSIX_C_SOURCE 200809L

#include "core/shutdown_signals.h"
#include <errno.h>
#include <signal.h>
#include <sys/signalfd.h>
#include <unistd.h>

/** @brief Creates a polling descriptor for SIGINT and SIGTERM.
 * Crea un descrittore da monitorare con poll per SIGINT e SIGTERM. */
int open_shutdown_signal_fd(void)
{
    sigset_t set;
    sigset_t previous_mask;
    if (sigemptyset(&set) == -1 ||
        sigaddset(&set, SIGINT) == -1 ||
        sigaddset(&set, SIGTERM) == -1 ||
        sigprocmask(SIG_BLOCK, &set, &previous_mask) == -1) {
        return -1;
    }
    int fd = signalfd(-1, &set, SFD_CLOEXEC);
    if (fd == -1) {
        int saved_errno = errno;
        sigprocmask(SIG_SETMASK, &previous_mask, NULL);
        errno = saved_errno;
    }
    return fd;
}

/** @brief Reads a shutdown event, retrying on EINTR.
 * Legge un evento di arresto, riprovando su EINTR. */
int read_shutdown_signal(int fd, ShutdownSignal *signal)
{
    struct signalfd_siginfo info;
    ssize_t count;
    do {
        count = read(fd, &info, sizeof info);
    } while (count == -1 && errno == EINTR);

    if (count == -1) {
        return -1;
    }
    if (count != (ssize_t)sizeof info) {
        errno = EIO;
        return -1;
    }
    signal->number = info.ssi_signo;
    signal->sender_pid = info.ssi_pid;
    return 0;
}
