/* No socket is opened. Link this with the prepared HEV SOCKS and task sources.
 * Only the system calls and the scheduler/lwIP host boundaries are faked.
 * The splice loop, SOCKS header parsing and Darwin's recvmsg path are real. */
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/uio.h>
#include "hev-socks5-session-udp.c"
#include "hev-socks5-logger.h"
#include "hev-tunnel-macos.h"

enum Mode { GOOD, EMPTY, INTERRUPT_RX, INTERRUPT_CTL, CONTROL_EOF, WOULD_BLOCK, STUCK, HARD_ERROR, MAPDNS, STOP,
            TX_FIRST, TX_SECOND, TX_CONTROL, WRITE_EINTR, WRITE_EAGAIN, WRITE_ENOBUFS,
            EARLY, BUSY, TX_FULL, TX_PREFIX, TX_STOP, TX_STUCK };
static enum Mode mode;
static int attempts, committed;
static int reads, sent, writes, delivered, polls, waits, yields, broken, interruptions;
static int suspended, control_eof, lock_held, sleeps, valid_mapdns;
static struct pbuf packet;
#ifdef TEST_APPLE_UDP_RECOVERY
static const unsigned int delays[] = {1, 2, 4, 8, 16, 32, 32, 32, 32, 32};
#define RETRIES (sizeof (delays) / sizeof (delays[0]))
#else
#define RETRIES 1
#endif

ssize_t fake_recv (int fd, void *dst, size_t cap, int flags)
{
    assert (fd == 9911 && cap == 1 && flags == 0);
    ++polls;
    if (mode == CONTROL_EOF) { ++control_eof; return 0; }
    if ((mode == INTERRUPT_CTL || mode == TX_CONTROL) && polls == 1) {
        ++interruptions;
        errno = EINTR;
    } else errno = EAGAIN;
    return -1;
}

ssize_t fake_recvmsg (int fd, struct msghdr *msg, int flags)
{
    static const unsigned char frame[] = { 0, 0, 0, 1, 192, 0, 2, 42, 0xb2, 0x6e, 0xa5, 0x5a };
    assert (fd == 9912 && (flags & MSG_DONTWAIT));
    assert (msg->msg_iovlen == 1 && msg->msg_iov[0].iov_len >= sizeof(frame));
    ++reads;
    assert (reads < 16);
    if (mode == INTERRUPT_RX && reads == 1) {
        ++interruptions;
        errno = EINTR;
        return -1;
    }
    if (mode == HARD_ERROR) { errno = EBADF; return -1; }
    if (mode == EMPTY || (mode == INTERRUPT_CTL && !waits) ||
        (mode == CONTROL_EOF && !waits) || sent >= (mode == WOULD_BLOCK || mode == STUCK ? 2 : 1)) {
        errno = EAGAIN;
        return -1;
    }
    memcpy (msg->msg_iov[0].iov_base, frame, sizeof(frame));
    msg->msg_flags = 0;
    ++sent;
    return sizeof(frame);
}

ssize_t fake_sendmsg (int fd, const struct msghdr *msg, int flags)
{
    assert (fd == 9912 && !flags && msg->msg_iovlen == 3);
    assert (msg->msg_iov[0].iov_len == 3 && msg->msg_iov[1].iov_len == 7);
    assert (msg->msg_iov[2].iov_len == 1 && *(uint8_t *)msg->msg_iov[2].iov_base == committed);
    ++attempts;
    assert (attempts <= 4);
    if ((mode == TX_FIRST && attempts == 1) || (mode == TX_SECOND && attempts == 2)) {
        ++interruptions;
        errno = EINTR;
        return -1;
    }
    if (mode == TX_CONTROL && attempts == 1) {
        errno = EAGAIN;
        return -1;
    }
    if ((mode == TX_PREFIX && attempts == 2) ||
        ((mode == TX_FULL || mode == TX_STOP) && attempts == 1) || mode == TX_STUCK) {
        errno = ENOBUFS;
        return -1;
    }
    ++committed;
    return 11;
}

ssize_t fake_writev (int fd, const struct iovec *iov, int n)
{
    assert (fd == 9913 && n == 2 && iov[0].iov_len == 4 && iov[1].iov_len == 1);
    assert (*(uint32_t *)iov[0].iov_base == htonl (AF_INET));
    assert (*(uint8_t *)iov[1].iov_base == 0x45);
    ++attempts;
    assert (attempts <= 2);
    if (attempts == 1) {
        errno = mode == WRITE_EINTR ? EINTR : mode == WRITE_ENOBUFS ? ENOBUFS : EAGAIN;
        return -1;
    }
    return 5;
}

int hev_socks5_task_io_yielder (HevTaskYieldType type, void *data)
{
    assert (waits + yields < 12);
    if (type == HEV_TASK_YIELD) {
        ++yields;
        return 0;
    }
    assert (type == HEV_TASK_WAITIO);
    if (mode == INTERRUPT_RX && !sent) ++suspended;
    ++waits;
    return waits >= 3; /* wake the session twice, then expire the fake timer */
}

struct pbuf *pbuf_alloc_reference (void *payload, u16_t length, pbuf_type type)
{
    assert (length == 2 && type == PBUF_REF);
    packet.payload = payload;
    packet.len = length;
    return &packet;
}
u8_t pbuf_free (struct pbuf *p) { assert (p == &packet); return 1; }
err_t udp_sendfrom (struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *src, u16_t port)
{
    assert (port == 45678 && p == &packet && p->len == 2);
    assert (!memcmp (p->payload, "\xa5\x5a", 2));
    ++writes;
    if (mode == MAPDNS) {
        valid_mapdns = IP_GET_TYPE(src) == IPADDR_TYPE_V4 &&
                       ip_2_ip4(src)->addr == htonl(0xc613002a);
        printf("mapdns family=%u expected=%u\n", IP_GET_TYPE(src), IPADDR_TYPE_V4);
    }
    if (mode == STOP) return ERR_WOULDBLOCK;
    if (mode == BUSY || (mode == EARLY && writes <= 2)) return ERR_WOULDBLOCK;
    if ((mode == WOULD_BLOCK && writes == 1) || (mode == STUCK && writes <= RETRIES + 1)) return ERR_WOULDBLOCK;
    ++delivered;
    return ERR_OK;
}

int hev_socks5_addr_from_sockaddr6 (HevSocks5Addr *addr, struct sockaddr_in6 *saddr) { abort (); }
int hev_socks5_addr_into_sockaddr6 (const HevSocks5Addr *addr, struct sockaddr_in6 *saddr, int *family) { abort (); }
HevSocks5AddrFamily hev_socks5_get_addr_family (HevSocks5 *self) { abort (); }
int hev_socks5_get_udp_copy_buffer_nums (void) { return 4; }
static int getfd (HevSocks5UDP *self) { return 9912; }
static void *iface (HevObject *self, void *type)
{
    static HevSocks5UDPIface udp_iface = { .get_fd = getfd };
    return &udp_iface;
}
int hev_socks5_addr_len (const HevSocks5Addr *addr)
{
    assert (addr->atype == HEV_SOCKS5_ADDR_TYPE_IPV4); return 7;
}
int hev_socks5_addr_into_lwip (const HevSocks5Addr *addr, ip_addr_t *ip, u16_t *port)
{
    *port = ntohs (addr->ipv4.port); return 0;
}
void *hev_malloc (size_t n) { return malloc (n); }
void hev_free (void *ptr) { free (ptr); }
void hev_socks5_set_timeout (HevSocks5 *sock, int ms) { sock->timeout = ms; ++broken; }
int hev_config_get_misc_udp_copy_buffer_nums (void) { return 4; }
HevTask *hev_task_self (void) { return NULL; }
int hev_task_mod_fd (HevTask *t, int fd, unsigned int e) { assert (fd == 9912); return 0; }
int hev_task_add_fd (HevTask *t, int fd, unsigned int e) { abort (); }
int hev_task_mutex_lock (HevTaskMutex *t) { assert (!lock_held); lock_held = 1; return 0; }
int hev_task_mutex_unlock (HevTaskMutex *t) { assert (lock_held); lock_held = 0; return 0; }
static HevSocks5 *active;
unsigned int hev_task_sleep (unsigned int ms)
{
    assert (!lock_held);
#ifdef TEST_APPLE_UDP_RECOVERY
    if (mode == EARLY) {
        /* First wait completes, second returns one millisecond early. */
        assert (++sleeps <= 3 && ms == (sleeps == 2 ? 2 : 1));
        return sleeps == 2;
    }
    if (mode == BUSY) {
        assert (++sleeps <= RETRIES + 16);
        return ms;
    }
    assert (sleeps < RETRIES && ms == delays[sleeps]);
#else
    assert (ms == 1);
#endif
    ++sleeps;
    if (mode == STOP || mode == TX_STOP) active->timeout = 0;
    return 0;
}
void hev_task_yield (HevTaskYieldType type) { abort (); }
HevListNode *hev_socks5_session_get_node (HevSocks5Session *s) { return NULL; }
void hev_socks5_tunnel_update_session (HevListNode *node) {}
void hev_logger_log (HevLoggerLevel level, const char *fmt, ...) {}
void hev_socks5_logger_log (HevSocks5LoggerLevel level, const char *fmt, ...) {}

static int run (enum Mode m, const char *label)
{
    HevObjectClass klass = { .iface = iface };
    HevSocks5SessionUDP session = { 0 };
    HEV_OBJECT (&session)->klass = &klass;
    HEV_SOCKS5 (&session)->fd = 9911;
    HEV_SOCKS5 (&session)->timeout = 60000;
    HEV_SOCKS5 (&session)->type = HEV_SOCKS5_TYPE_UDP_IN_UDP;
    HEV_SOCKS5 (&session)->udp_associated = 1;
    mode = m;
    active = HEV_SOCKS5 (&session);
    if (mode == MAPDNS) {
        session.addr = htonl (0xc613002a);
        session.port = 45678;
    }
    sleeps = valid_mapdns = 0;
    reads = sent = writes = delivered = polls = waits = yields = broken = interruptions = 0;
    suspended = control_eof = 0;
    attempts = committed = 0;
    if (mode == WRITE_EINTR || mode == WRITE_EAGAIN || mode == WRITE_ENOBUFS) {
        uint8_t header = 0x45;
        struct pbuf p = { .payload = &header, .len = 1 };
        ssize_t res = hev_tunnel_write (9913, &p);
        int ok = mode == WRITE_EINTR ? (res == 5 && attempts == 2) :
                                      (res == -1 && attempts == 1 && errno == EAGAIN);
        printf ("%s mode=%s attempts=%d bytes=%zd\n", ok ? "PASS" : "FAIL", label, attempts, res);
        return !ok;
    }
    if (mode == TX_FIRST || mode == TX_SECOND || mode == TX_CONTROL || mode >= TX_FULL) {
        HevSocks5Addr addr = { .atype = HEV_SOCKS5_ADDR_TYPE_IPV4 };
        uint8_t data[] = { 0, 1, 2 };
        HevSocks5UDPMsg msgs[3] = { 0 };
        for (int i = 0; i < 3; i++) {
            msgs[i].addr = &addr;
            msgs[i].buf = &data[i];
            msgs[i].len = 1;
        }
        int res = hev_socks5_udp_sendmmsg (HEV_SOCKS5_UDP (&session), msgs, 3);
        int ok = res == 3 && committed == 3 && attempts == 4 && interruptions == 1 &&
                 !broken && waits == (mode == TX_CONTROL);
        if (mode == TX_FULL) ok = res == 3 && committed == 3 && attempts == 4 && sleeps == 1;
        if (mode == TX_PREFIX) ok = res == 1 && committed == 1 && attempts == 2 && !sleeps;
        if (mode == TX_STOP) ok = res == -1 && !committed && attempts == 1 && sleeps == 1;
        if (mode == TX_STUCK) ok = res == -1 && !committed && attempts == 2 && sleeps == 1;
        printf ("%s mode=%s attempts=%d sent=%d waitio=%d broken=%d\n",
                ok ? "PASS" : "FAIL", label, attempts, committed, waits, broken);
        return !ok;
    }
    hev_socks5_session_udp_splice (HEV_SOCKS5_SESSION (&session));
    assert (!lock_held);
    int ok = delivered == 1 && !suspended && !broken && !sleeps;
    if (mode == MAPDNS) ok &= valid_mapdns;
    if (mode == STOP) ok = writes == 1 && sleeps == 1 && !delivered && !waits;
    if (mode == WOULD_BLOCK) ok = delivered == 2 && writes == 3 && sleeps == 1;
    if (mode == STUCK) ok = delivered == 1 && writes == RETRIES + 2 && sleeps == RETRIES;
    if (mode == EARLY) ok = delivered == 1 && writes == 3 && sleeps == 3;
    if (mode == BUSY) ok = !delivered && writes == RETRIES + 1 && sleeps == RETRIES + 16;
    if (mode == EMPTY) ok = !delivered && reads == waits && waits == 3 && !yields;
    if (mode == CONTROL_EOF) ok = !delivered && !waits && control_eof && broken == 1;
    if (mode == HARD_ERROR) ok = !delivered && reads == 1 && !yields && !waits;
    if (mode == INTERRUPT_RX || mode == INTERRUPT_CTL) ok &= interruptions == 1;
    printf ("%s mode=%s recvmsg=%d waitio=%d yielded=%d broken=%d packets=%d writes=%d delivered=%d\n",
            ok ? "PASS" : "FAIL", label, reads, waits, yields, broken, sent, writes, delivered);
    return !ok;
}

int main (void)
{
    int failures = 0;
    failures += run (GOOD, "ordinary datagram");
    failures += run (EMPTY, "EAGAIN");
    failures += run (CONTROL_EOF, "control EOF");
    failures += run (HARD_ERROR, "EBADF");
    failures += run (INTERRUPT_RX, "recvmsg EINTR");
    failures += run (INTERRUPT_CTL, "control recv EINTR");
    failures += run (WOULD_BLOCK, "bridge ERR_WOULDBLOCK");
    failures += run (STUCK, "continued backpressure");
    failures += run (STOP, "quit during backpressure");
    failures += run (MAPDNS, "mapped source address");
    failures += run (TX_FIRST, "sendmsg EINTR at start");
    failures += run (TX_SECOND, "sendmsg EINTR during batch");
    failures += run (TX_CONTROL, "sendmsg EAGAIN followed by control recv EINTR");
    failures += run (WRITE_EINTR, "tunnel writev EINTR");
    failures += run (WRITE_EAGAIN, "tunnel writev EAGAIN");
    failures += run (WRITE_ENOBUFS, "tunnel writev ENOBUFS");
#ifdef TEST_APPLE_UDP_RECOVERY
    assert (hev_socks5_tunnel_flutter_vless_udp_recovery () == 1);
    failures += run (EARLY, "early I/O wake during backpressure");
    failures += run (BUSY, "continuous wakes have bounded retries");
    failures += run (TX_FULL, "sendmsg ENOBUFS before first packet");
    failures += run (TX_PREFIX, "sendmsg ENOBUFS after committed prefix");
    failures += run (TX_STOP, "quit during send backpressure");
    failures += run (TX_STUCK, "persistent send backpressure");
#endif
    return failures ? 1 : 0;
}
