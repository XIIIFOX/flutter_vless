// No interface, tunnel, HEV worker or network. Fake datagram sends.
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include <sys/socket.h>
static ssize_t fake_send (int, const void *, size_t, int);
#define FV_BATCH_SEND fake_send
#include "fv-tcp-batch.h"
#include <lwip/init.h>
#include <lwip/priv/tcp_priv.h>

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

/* Real lwIP control blocks, window and output routine. This netif is a
 * pure in-process callback. Nothing is routed through the host networking. */
static unsigned attempts, accepted;
static err_t
mock_output (struct netif *n, struct pbuf *p, const ip4_addr_t *dest)
{
    (void)n;
    (void)dest;
    assert (batch.active);
    ++attempts;
    int result = fv_append (&batch, 17, p);
    assert (result >= 0);
    if (result)
        return ERR_WOULDBLOCK;
    ++accepted;
    return ERR_OK;
}

static err_t
mock_init (struct netif *n)
{
    n->output = mock_output;
    n->mtu = 1500;
    return ERR_OK;
}

static void
test_lwip_pressure (unsigned segments)
{
    reset ();
    attempts = accepted = 0;
    struct tcp_pcb *pcb = tcp_new_ip_type (IPADDR_TYPE_V4);
    assert (pcb);
    IP_ADDR4 (&pcb->local_ip, 192, 0, 2, 1);
    IP_ADDR4 (&pcb->remote_ip, 192, 0, 2, 2);
    pcb->local_port = 1234;
    pcb->remote_port = 5678;
    pcb->mss = 1000;
    pcb->cwnd = pcb->snd_wnd = pcb->snd_wnd_max = 32000;
    pcb->snd_lbb = pcb->lastack = pcb->snd_nxt = 100;
    pcb->state = ESTABLISHED;
    tcp_nagle_disable (pcb);
    TCP_REG_ACTIVE (pcb);
    uint8_t payload[9000];
    for (unsigned i = 0; i < segments * 1000; ++i)
        payload[i] = (uint8_t)(1 + i / 1000);
    assert (tcp_write (pcb, payload, segments * 1000, 0) == ERR_OK);

    replies[0] = EAGAIN;
    replies[3] = ENOBUFS; // two singles accepted, then the socket fills
    assert (fv_emit (&batch, 17, pcb) == ERR_WOULDBLOCK);
    assert (saved == 2 && batch.count == 6 && batch.packets == 2);
    assert (pcb->unacked && pcb->snd_nxt == 8100);
    assert (!!pcb->unsent == (segments == 9));
    assert (!!(pcb->flags & TF_NAGLEMEMERR) == (segments == 9));
    assert (attempts == segments && accepted == 8);
    for (unsigned i = 0; i < 1000; ++i) {
        calls = 0;
        replies[0] = EAGAIN;
        replies[1] = ENOBUFS;
        assert (fv_emit (&batch, 17, pcb) == ERR_WOULDBLOCK);
        assert (calls == 2 && attempts == segments && accepted == 8);
        assert (saved == 2 && batch.count == 6 && !batch.active);
    }
    calls = 0;
    memset (replies, 0, sizeof (replies));
    replies[0] = EMSGSIZE; // force the remaining six to single datagrams
    assert (fv_emit (&batch, 17, pcb) == ERR_OK);
    assert (!pcb->unsent && pcb->snd_nxt == 100 + segments * 1000);
    assert (saved == segments && batch.count == 0 && batch.packets == segments);
    assert (attempts == (segments == 9 ? 10u : 8u) && accepted == segments);
    for (unsigned i = 0; i < segments; ++i) {
        assert (lengths[i] == 1044 && frames[i][4] == 0x45);
        assert (!memcmp (frames[i] + 44, payload + i * 1000, 1000));
    }
    tcp_abandon (pcb, 0);
}

static void
test_lwip (void)
{
    struct netif n = { 0 };
    lwip_init ();
    assert (netif_add_noaddr (&n, NULL, mock_init, ip_input));
    ip4_addr_t address, mask, gateway;
    IP4_ADDR (&address, 192, 0, 2, 1);
    IP4_ADDR (&mask, 255, 255, 255, 0);
    IP4_ADDR (&gateway, 0, 0, 0, 0);
    netif_set_addr (&n, &address, &mask, &gateway);
    netif_set_up (&n);
    netif_set_link_up (&n);
    netif_set_default (&n);
    test_lwip_pressure (8);
    test_lwip_pressure (9);
    netif_remove (&n);
    puts ("PASS actual lwIP tcp_output: 1000 blocked retries, unacked/unsent boundary, no replay, all bytes in order");
}

int
main (int argc, char **argv)
{
    assert (argc == 2);
    test_lwip ();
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
    assert (fv_flush (&batch, 17) == 1 && !batch.failed && saved == 1 && calls == 3);
    check_single (0, 20, 42, AF_INET);
    assert (batch.packets == 1 && batch.bytes == 24 && batch.fallbacks == 1);
    assert (fv_flush (&batch, 17) == 0 && calls == 4 && saved == 2);
    check_single (1, 40, 77, AF_INET6);

    for (int reply = -1; reply <= 1; ++reply) {
        reset ();
        for (unsigned i = 0; i < 8; ++i)
            replies[i] = reply < 0 ? -1 : (reply == 0 ? EPIPE : EINTR);
        two ();
        int status = fv_flush (&batch, 17);
        assert (!saved && !batch.packets);
        if (reply == 1) {
            assert (calls == 8 && status == 1 && !batch.failed && batch.count == 2);
            assert (fv_flush (&batch, 17) == 0 && saved == 1 && batch.packets == 2);
        } else
            assert (calls == 1 && status < 0 && batch.failed);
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
