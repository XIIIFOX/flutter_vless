/* Included only by the disposable host Core. Fail before any byte is sent.
 * No injection entry points are compiled into the mobile library. */
#include <errno.h>
#include <sys/socket.h>
#include <stdatomic.h>

static _Atomic unsigned int failures;
static int code;
void fv_test_fail_send(int error, unsigned int count)
{
    code = error;
    atomic_store(&failures, count);
}

static ssize_t fv_test_send(int fd, const void *buf, size_t len, int flags)
{
    if (atomic_load(&failures)) {
        atomic_fetch_sub(&failures, 1);
        errno = code;
        return -1;
    }
    return send(fd, buf, len, flags);
}
#define send fv_test_send
