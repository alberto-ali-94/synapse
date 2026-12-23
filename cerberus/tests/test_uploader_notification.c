#define _POSIX_C_SOURCE 200809L
#include "core/uploader_notification.h"

#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

#define CHECK(expr) do { \
    if (!(expr)) { \
        fprintf(stderr, "Line %d: %s (errno %d)\n", __LINE__, #expr, errno); \
        goto cleanup; \
    } \
} while (0)

int main(void)
{
    char directory[] = "/tmp/cerberus-notification-XXXXXX";
    struct sockaddr_un address = {.sun_family = AF_UNIX, .sun_path = UPLOADER_SOCKET_PATH};
    int sender = -1;
    int receiver = -1;
    int exit_code = 1;
    if (strcmp(address.sun_path, "uploader.sock") != 0 || !mkdtemp(directory)) return 1;
    if (chdir(directory) < 0) {
        rmdir(directory);
        return 1;
    }

    alarm(5);
    sender = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    CHECK(sender >= 0);
    int flags = fcntl(sender, F_GETFL);
    CHECK(flags >= 0 && (flags & O_NONBLOCK));
    flags = fcntl(sender, F_GETFD);
    CHECK(flags >= 0 && (flags & FD_CLOEXEC));
    CHECK(notify_uploader(sender) == 1 && errno == ENOENT);

    receiver = socket(AF_UNIX, SOCK_DGRAM, 0);
    CHECK(receiver >= 0);
    CHECK(bind(receiver, (struct sockaddr *)&address, sizeof address) == 0);
    CHECK(notify_uploader(sender) == 0);
    struct pollfd ready = {.fd = receiver, .events = POLLIN};
    CHECK(poll(&ready, 1, 0) == 1 && (ready.revents & POLLIN));
    unsigned char bytes[2];
    CHECK(recv(receiver, bytes, sizeof bytes, MSG_DONTWAIT) == 1);
    CHECK(poll(&ready, 1, 0) == 0);

    /* Stop at the first dropped datagram. The alarm catches a blocking send. */
    int rc = 0;
    for (int i = 0; i < 65536 && rc == 0; ++i) {
        rc = notify_uploader(sender);
    }
    CHECK(rc == 1 && (errno == EAGAIN || errno == EWOULDBLOCK || errno == ENOBUFS));
    CHECK(recv(receiver, bytes, sizeof bytes, MSG_DONTWAIT) == 1);
    CHECK(notify_uploader(sender) == 0);
    CHECK(close(receiver) == 0);
    receiver = -1;
    CHECK(notify_uploader(sender) == 1 && errno == ECONNREFUSED);
    CHECK(close(sender) == 0);
    CHECK(fcntl(sender, F_GETFD) == -1 && errno == EBADF);
    sender = -1;
    CHECK(notify_uploader(sender) == -1 && errno == EBADF);
    exit_code = 0;

cleanup:
    alarm(0);
    if (sender >= 0) close(sender);
    if (receiver >= 0) close(receiver);
    if (unlink(address.sun_path) < 0 && errno != ENOENT) exit_code = 1;
    if (chdir("/") < 0 || rmdir(directory) < 0) exit_code = 1;
    return exit_code;
}
