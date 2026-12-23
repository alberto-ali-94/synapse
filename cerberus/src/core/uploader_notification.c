#include "core/uploader_notification.h"

#include <errno.h>
#include <sys/socket.h>
#include <sys/un.h>

int notify_uploader(int fd)
{
    const struct sockaddr_un destination = {
        .sun_family = AF_UNIX,
        .sun_path = UPLOADER_SOCKET_PATH
    };
    const unsigned char wakeup = 1;
    ssize_t sent = sendto(fd, &wakeup, sizeof wakeup, 0,
                          (const struct sockaddr *)&destination, sizeof destination);
    if (sent == 1) return 0;
    if (sent == 0) errno = EIO;

    /* No retries, even on EINTR. The uploader also checks SQLite on timeout. */
    if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK ||
        errno == ENOBUFS || errno == ENOENT || errno == ECONNREFUSED) {
        return 1;
    }
    return -1;
}
