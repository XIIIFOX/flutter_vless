/* macOS channel regression. Link the same HEV and Xray registry for each
 * process. Only post-authentication setup, logging and lwIP are stubbed.
 * Both address families use the authenticated IPv4 SOCKS endpoint. */
#include <arpa/inet.h>
#include <assert.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <hev-task-system.h>
#include "hev-socks5-logger.h"
#include "hev-socks5-session-udp.c"

extern void fv_mac_channels_enable (int enabled);
extern uint64_t fv_tx_register (int fd);
extern void fv_tx_unregister (uint64_t token);
extern int fv_tx_push (uint64_t token, const void *buf, size_t len);
extern unsigned long long fv_udp_stat (int index);

enum { BURST = 8, GROUPS = 32, TOTAL = 1 + BURST * GROUPS };
static int enabled, ipv6, tx, rx, control, peer;
static struct sockaddr_in destination;
static unsigned received;
static struct pbuf packet;
static HevSocks5SessionUDP session;
static HevTaskMutex mutex;
static const unsigned char v4[] = {192, 0, 2, 42};
static const unsigned char v6[] = {0x20, 1, 0x0d, 0xb8, 0, 0x41, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x42};

static int bound (int type, struct sockaddr_in *address)
{
    socklen_t len = sizeof (*address);
    int fd = socket (AF_INET, type, 0);
    *address = (struct sockaddr_in) { .sin_family = AF_INET, .sin_addr.s_addr = htonl (INADDR_LOOPBACK) };
    assert (fd >= 0);
    assert (!bind (fd, (struct sockaddr *)address, len));
    assert (!getsockname (fd, (struct sockaddr *)address, &len));
    return fd;
}

static int mapped (int type, const struct sockaddr_in *server)
{
    struct sockaddr_in6 addr = { .sin6_family = AF_INET6, .sin6_port = server->sin_port };
    assert (inet_pton (AF_INET6, "::ffff:127.0.0.1", &addr.sin6_addr) == 1);
    int fd = socket (AF_INET6, type, 0), off = 0;
    assert (fd >= 0 && !setsockopt (fd, IPPROTO_IPV6, IPV6_V6ONLY, &off, sizeof (off)));
    assert (!connect (fd, (struct sockaddr *)&addr, sizeof (addr)));
    assert (!fcntl (fd, F_SETFL, O_NONBLOCK));
    return fd;
}

static void sockets (void)
{
    struct sockaddr_in origin;
    int listener = bound (SOCK_STREAM, &origin);
    assert (!listen (listener, 1));
    control = mapped (SOCK_STREAM, &origin);
    peer = accept (listener, NULL, NULL);
    assert (peer >= 0);
    close (listener);
    tx = bound (SOCK_DGRAM, &origin);
    rx = mapped (SOCK_DGRAM, &origin);
    struct sockaddr_in6 addr;
    socklen_t len = sizeof (addr);
    assert (!getsockname (rx, (struct sockaddr *)&addr, &len));
    origin.sin_port = addr.sin6_port;
    destination = origin;
    if (enabled) assert (!connect (tx, (struct sockaddr *)&origin, sizeof (origin)));
}

static size_t payload (unsigned id) { return id ? 1280 : (ipv6 ? 3952 : 3972); }

static void make_body (unsigned char *p, unsigned id)
{
    uint32_t seq = htonl (id);
    memcpy (p, &seq, sizeof (seq));
    for (size_t i = sizeof (seq); i < payload (id); ++i)
        p[i] = (unsigned char)(id * 17 + 31 * i);
}

static void emit (uint64_t token, unsigned id)
{
    unsigned char frame[4000] = {0};
    size_t header = ipv6 ? 22 : 10, len = header + payload (id);
    frame[3] = ipv6 ? 4 : 1;
    memcpy (frame + 4, ipv6 ? v6 : v4, header - 6);
    frame[header - 2] = 0xb2;
    frame[header - 1] = 0x6e;
    make_body (frame + header, id);
    assert (fv_tx_push (token, frame, len) == enabled);
    if (!enabled)
        assert (sendto (tx, frame, len, MSG_DONTWAIT, (struct sockaddr *)&destination,
                        sizeof (destination)) == (ssize_t)len);
}

static void sender (void *arg)
{
    assert (!!HEV_SOCKS5 (&session)->fv_rx_token == enabled);
    uint64_t token = fv_tx_register (tx);
    assert (!!token == enabled && fv_udp_stat (6) == enabled);
    for (unsigned group = 0, id = 0; group <= GROUPS; ++group) {
        unsigned end = 1 + group * BURST;
        while (id < end) emit (token, id++);
        /* A separate task gates the next group. No waits in the data path. */
        for (int i = 0; received != end && i < 500; ++i) hev_task_sleep (1);
        assert (received == end);
    }
    fv_tx_unregister (token);
    assert (!shutdown (peer, SHUT_WR));
}

struct pbuf *pbuf_alloc_reference (void *buf, u16_t len, pbuf_type type)
{
    assert (type == PBUF_REF && len == payload (received));
    packet.payload = buf;
    packet.len = len;
    return &packet;
}
u8_t pbuf_free (struct pbuf *p) { assert (p == &packet); return 1; }
err_t udp_sendfrom (struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *src, u16_t port)
{
    unsigned char expected[3972];
    make_body (expected, received);
    assert (port == 45678 && !memcmp (expected, p->payload, p->len));
    ++received;
    return ERR_OK;
}
int hev_socks5_addr_into_lwip (const HevSocks5Addr *addr, ip_addr_t *ip, u16_t *port)
{
    if (ipv6) {
        assert (addr->atype == HEV_SOCKS5_ADDR_TYPE_IPV6 && !memcmp (v6, addr->ipv6.addr, sizeof (v6)));
        *port = ntohs (addr->ipv6.port);
    } else {
        assert (addr->atype == HEV_SOCKS5_ADDR_TYPE_IPV4 && !memcmp (v4, addr->ipv4.addr, sizeof (v4)));
        *port = ntohs (addr->ipv4.port);
    }
    return 0;
}
static int getfd (HevSocks5UDP *self) { return rx; }
static void *iface (HevObject *obj, void *type)
{
    static HevSocks5UDPIface vtable = { .get_fd = getfd };
    return &vtable;
}
int hev_config_get_misc_udp_copy_buffer_nums (void) { return 10; }
HevListNode *hev_socks5_session_get_node (HevSocks5Session *s) { return NULL; }
void hev_socks5_tunnel_update_session (HevListNode *node) {}
void hev_logger_log (HevLoggerLevel level, const char *fmt, ...) {}
void hev_socks5_logger_log (HevSocks5LoggerLevel level, const char *fmt, ...) {}

static void receiver (void *arg)
{
    HevObjectClass klass = { .iface = iface };
    HEV_OBJECT (&session)->klass = &klass;
    HevSocks5 *s = HEV_SOCKS5 (&session);
    s->fd = control;
    s->type = HEV_SOCKS5_TYPE_UDP_IN_UDP;
    s->timeout = 3000;
    s->udp_associated = s->fv_authenticated = 1;
    session.data.task = hev_task_self ();
    assert (!hev_task_mutex_init (&mutex));
    session.mutex = &mutex;
    assert (!hev_task_add_fd (session.data.task, control, POLLIN | POLLOUT));
    HevTask *writer = hev_task_new (65536);
    assert (writer);
    hev_task_run (writer, sender, NULL);
    hev_socks5_session_udp_splice (HEV_SOCKS5_SESSION (&session));
    assert (!s->fv_rx_token);
    hev_task_del_fd (session.data.task, rx);
    hev_task_del_fd (session.data.task, control);
}

int main (int argc, char **argv)
{
    assert (argc == 3);
    enabled = !strcmp (argv[1], "on");
    ipv6 = !strcmp (argv[2], "ipv6");
    fv_mac_channels_enable (enabled);
    sockets ();
    assert (!hev_task_system_init ());
    HevTask *reader = hev_task_new (128 * 1024);
    assert (reader);
    hev_task_run (reader, receiver, NULL);
    hev_task_system_run ();
    hev_task_system_fini ();
    close (rx);
    close (tx);
    close (control);
    close (peer);
    assert (received == TOTAL);
    unsigned long long expected[] = {1 + GROUPS, TOTAL - 1 - GROUPS, TOTAL - 1 - GROUPS,
                                     0, 1 + GROUPS, 0, 0, BURST - 1, 0};
    for (int i = 0; i < 9; i++) assert (fv_udp_stat (i) == (enabled ? expected[i] : 0));
    printf ("HEV macOS channels=%s %s proof=%d exact=%u queued=%llu\n",
            argv[1], argv[2], ipv6 ? 3974 : 3982, received, fv_udp_stat (1));
    return 0;
}
