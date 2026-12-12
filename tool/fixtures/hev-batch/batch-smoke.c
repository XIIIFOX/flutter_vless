// No interface, tunnel, HEV worker or network. Fake datagram sends.
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/socket.h>
static ssize_t fake_send (int, const void *, size_t, int);
#define FV_BATCH_SEND fake_send
#include "fv-tcp-batch.h"

static struct fv_batch batch;
static unsigned calls, saved;
static int replies[16];
static uint8_t frames[16][FV_BYTES];
static size_t lengths[16];

static ssize_t
fake_send (int fd, const void *p, size_t n, int flags)
{
    assert (fd == 17 && flags == MSG_DONTWAIT);
    assert (calls < 16 && n <= FV_BYTES);
    int reply = replies[calls++];
    if (reply < 0)
        return n - 1; // Force a short send; datagram send normally atomic.
    if (reply > 0) {
        errno = reply;
        return -1;
    }
    lengths[saved] = n;
    memcpy (frames[saved++], p, n);
    return n;
}

static void
reset (void)
{
    memset (&batch, 0, sizeof (batch));
    memset (replies, 0, sizeof (replies));
    saved = calls = 0;
}

static int
append (unsigned id, unsigned n, unsigned version)
{
    uint8_t bytes[FV_MTU + 1];
    assert (n >= 8 && n <= sizeof (bytes));
    memset (bytes, id, n);
    bytes[0] = (version << 4) | (version == 4 ? 5 : 0);
    struct pbuf last = { .payload = bytes + 7, .len = n - 7, .tot_len = n - 7 };
    struct pbuf first = { .payload = bytes, .len = 7, .tot_len = n, .next = &last };
    int result = fv_append (&batch, 17, &first);
    memset (bytes, 0xEF, n); // Original is not retained.
    return result;
}

static void
check_single (unsigned i, unsigned n, unsigned id, unsigned af)
{
    assert (lengths[i] == n + 4);
    uint32_t wire;
    memcpy (&wire, frames[i], 4);
    assert (ntohl (wire) == af);
    assert (frames[i][4] == (af == AF_INET ? 0x45 : 0x60));
    for (unsigned j = 5; j < n + 4; ++j)
        assert (frames[i][j] == id);
}

static void
two (void)
{
    assert (append (42, 20, 4) == 0);
    assert (append (77, 40, 6) == 0);
}

int
main (int argc, char **argv)
{
    assert (argc == 2);
    int pair[2], type = 0;
    struct sockaddr_storage peer = {0};
    socklen_t length = sizeof (peer), size = sizeof (type);
    assert (socketpair (AF_UNIX, SOCK_DGRAM, 0, pair) == 0);
    assert (getpeername (pair[0], (struct sockaddr *)&peer, &length) == 0);
    assert (length >= 2 && peer.ss_family == AF_UNIX);
    assert (getsockopt (pair[0], SOL_SOCKET, SO_TYPE, &type, &size) == 0 && type == SOCK_DGRAM);
    close (pair[0]);
    close (pair[1]);

    reset ();
    assert (fv_flush (&batch, 17) == 0 && !calls);
    for (unsigned i = 1; i <= 8; ++i)
        assert (append (i, FV_MTU, (i & 1) ? 4 : 6) == 0 && !calls);
    assert (batch.used == FV_BYTES);
    assert (append (9, 20, 4) == 0);
    assert (saved == 1 && lengths[0] == FV_BYTES && !memcmp (frames[0], "FVB1", 4));
    assert (fv_flush (&batch, 17) == 0 && saved == 2);
    check_single (1, 20, 9, AF_INET);
    assert (batch.packets == 9 && batch.bytes == (FV_MTU + 4) * 8 + 24);
    assert (batch.datagrams == 2 && batch.groups == 1 && !batch.fallbacks && !batch.failed);
    FILE *file = fopen (argv[1], "wb");
    assert (file && fwrite (frames[0], 1, FV_BYTES, file) == FV_BYTES && !fclose (file));

    reset ();
    replies[0] = EINTR;
    two ();
    assert (fv_flush (&batch, 17) == 0 && saved == 1 && calls == 2 && batch.packets == 2);
    assert (lengths[0] == 68 && frames[0][5] == 20 && frames[0][27] == 40);

    int full[] = { EAGAIN, ENOBUFS, EMSGSIZE };
    for (unsigned i = 0; i < 3; ++i) {
        reset ();
        replies[0] = full[i];
        two ();
        assert (fv_flush (&batch, 17) == 0 && calls == 3 && saved == 2);
        assert (batch.fallbacks == 1 && batch.packets == 2 && batch.bytes == 68 && !batch.groups);
        check_single (0, 20, 42, AF_INET);
        check_single (1, 40, 77, AF_INET6);
    }
    reset ();
    replies[0] = EAGAIN;
    replies[2] = ENOBUFS;
    two ();
    assert (fv_flush (&batch, 17) < 0 && batch.failed && saved == 1 && calls == 3);
    check_single (0, 20, 42, AF_INET);
    assert (batch.packets == 1 && batch.bytes == 24 && batch.fallbacks == 1);
    assert (fv_flush (&batch, 17) < 0 && calls == 3);
    assert (append (3, 20, 4) < 0 && calls == 3);

    for (int reply = -1; reply <= 1; ++reply) {
        reset ();
        for (unsigned i = 0; i < 4; ++i)
            replies[i] = reply < 0 ? -1 : (reply == 0 ? EPIPE : EINTR);
        two ();
        assert (fv_flush (&batch, 17) < 0 && batch.failed && !saved && !batch.packets);
        assert (calls == (reply == 1 ? 4u : 1u));
    }
    unsigned invalid[][2] = { {19,4}, {39,6}, {40,5}, {4001,4} };
    for (unsigned i = 0; i < 4; ++i) {
        reset ();
        assert (append (1, invalid[i][0], invalid[i][1]) < 0);
        assert (fv_flush (&batch, 17) < 0 && !calls);
    }
    reset ();
    uint8_t data[16] = {0};
    struct pbuf truncated = { .payload = data, .len = 16, .tot_len = 40 };
    assert (fv_append (&batch, 17, &truncated) < 0 && !calls);
    puts ("PASS HEV batch: bounds, split pbuf lifetime, wire bytes, accounting, EINTR, pressure, short and fatal sends");
    return 0;
}
