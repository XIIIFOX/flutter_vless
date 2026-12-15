/* Differential Darwin HEV test for udp_native_wait.py. The scheduler,
 * kqueue, timers, splice, SOCKS parser and loopback TCP / UDP sockets are
 * real. Interpose only to force orderings and observe system calls. The
 * configuration, lwIP output and post-handshake setup are test stubs. */
#include <arpa/inet.h>
#include <stdint.h>
#include <string.h>
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <sys/socket.h>
#include <unistd.h>
#include <hev-task-system.h>
#include <hev-task.h>
#include <hev-socks5-misc.h>
#include "hev-socks5-logger.h"


static ssize_t control_read (int, void *, size_t, int);
static int before_switch (HevTaskYieldType, void *);
static int watch_fd (HevTask *, int, unsigned);
static int modify_fd (HevTask *, int, unsigned);
#define hev_task_mod_fd modify_fd
#define recv control_read
#define hev_socks5_task_io_yielder before_switch
#define hev_task_add_fd watch_fd
#include "hev-socks5-session-udp.c"
#undef hev_task_add_fd
#undef hev_socks5_task_io_yielder
#undef hev_task_mod_fd
#undef recv

enum Case {
    PRE_WAIT, POST_EMPTY, AFTER_WAIT, REARM_UDP, REARM_TCP, FIN_FIRST,
    BYTES_FIN, BOTH, STOP_TASK, PRESSURE, BUDGET, UPLOAD, FAILED_CONTROL,
    FAILED_UDP, WATCH_RETRY, MALFORMED, EXPIRE
};
enum { LIMIT = 4, ROUNDS = 1024 };
static struct {
    enum Case mode;
    HevSocks5SessionUDP session;
    HevTaskMutex mutex;
    int ctl, peer, udp, source;
    unsigned target, sent, delivered, reads, empty, control, waits, yields;
    unsigned retried, armed, driver, positive, eof, stopped, expired, finished;
} t;

static int bound (int type, struct sockaddr_in *addr)
{
    int fd = socket (AF_INET, type, 0);
    assert (fd >= 0);
    *addr = (struct sockaddr_in) { .sin_family = AF_INET, .sin_addr.s_addr = htonl (INADDR_LOOPBACK) };
    assert (!bind (fd, (struct sockaddr *)addr, sizeof (*addr)));
    socklen_t len = sizeof (*addr);
    assert (!getsockname (fd, (struct sockaddr *)addr, &len));
    return fd;
}

static void sockets (void)
{
    struct sockaddr_in a, b;
    int listener = bound (SOCK_STREAM, &a);
    assert (!listen (listener, 1));
    t.ctl = socket (AF_INET, SOCK_STREAM, 0);
    assert (t.ctl >= 0 && !connect (t.ctl, (struct sockaddr *)&a, sizeof (a)));
    t.peer = accept (listener, NULL, NULL);
    assert (t.peer >= 0);
    close (listener);
    t.source = bound (SOCK_DGRAM, &a);
    t.udp = bound (SOCK_DGRAM, &b);
    assert (!connect (t.udp, (struct sockaddr *)&a, sizeof (a)));
    assert (!connect (t.source, (struct sockaddr *)&b, sizeof (b)));
    assert (!fcntl (t.ctl, F_SETFL, O_NONBLOCK) && !fcntl (t.udp, F_SETFL, O_NONBLOCK));
}

static void push (void)
{
    unsigned char frame[] = {0, 0, 0, 1, 192, 0, 2, 42, 0xb2, 0x6e, 0, 0};
    assert (t.sent < t.target);
    frame[10] = t.sent >> 8;
    frame[11] = t.sent++;
    assert (send (t.source, frame, sizeof (frame), MSG_DONTWAIT) == sizeof (frame));
    /* A loopback send can still be in the kernel when send returns. Force
     * the deterministic before-sleep cases to start with a pending edge.
     * The asynchronous test and packets queued in C must never poll here. */
    if (t.sent == 1 || t.mode == PRE_WAIT || t.mode == BOTH || t.mode == REARM_UDP) {
        struct pollfd p = { t.udp, POLLIN, 0 };
        assert (poll (&p, 1, 1000) == 1 && (p.revents & POLLIN));
    }
}

static void finish (void)
{
    if (t.finished) return;
    assert (!shutdown (t.peer, SHUT_WR));
    t.finished = 1;
    struct pollfd p = { t.ctl, POLLIN, 0 };
    assert (poll (&p, 1, 1000) == 1 && (p.revents & POLLIN));
}

static ssize_t control_read (int fd, void *b, size_t n, int flags)
{
    assert (fd == t.ctl && n == 1);
    ++t.control;
    ssize_t result = recv (fd, b, n, flags);
    if (!result) ++t.eof;
    if (result > 0) ++t.positive;
    return result;
}

static int modify_fd (HevTask *task, int fd, unsigned events)
{
    assert (fd == t.udp);
    if (t.mode == FAILED_UDP || t.mode == WATCH_RETRY) return -1;
    return hev_task_mod_fd (task, fd, events);
}
static int watch_fd (HevTask *task, int fd, unsigned events)
{
    if (fd == t.ctl) {
        assert (events == POLLIN && ++t.armed == 1);
        if (t.mode == FAILED_CONTROL) return -1;
    } else if (t.mode == FAILED_UDP) return -1;
    return hev_task_add_fd (task, fd, events);
}

/* This call is linked only to the host build of the actual socket shim. */
ssize_t trace_recvmsg (int fd, struct msghdr *msg, int flags)
{
    assert (fd == t.udp && flags == MSG_DONTWAIT);
    if (!t.sent) push ();
    ++t.reads;
    ssize_t result = recvmsg (fd, msg, flags);
    if (result > 0 && t.mode == MALFORMED) errno = EAGAIN;
    if (result >= 0 || errno != EAGAIN || !fv_turn) return result;
    ++t.empty;
    if (t.mode == POST_EMPTY && t.sent < t.target) push ();
    if (t.mode == REARM_UDP && t.sent < t.target) {
        HevTask *task = hev_task_self ();
        hev_task_del_fd (task, t.udp);
        push ();
        assert (!hev_task_add_fd (task, t.udp, POLLIN | POLLOUT));
    }
    if (t.mode == REARM_TCP) {
        HevTask *task = hev_task_self ();
        hev_task_del_fd (task, t.ctl);
        finish ();
        assert (!hev_task_add_fd (task, t.ctl, POLLIN));
    }
    if (t.mode == FIN_FIRST) finish ();
    if (t.mode == BYTES_FIN) {
        assert (send (t.peer, "ab", 2, 0) == 2);
        finish ();
    }
    if (t.mode == UPLOAD) t.session.frames = 1;
    errno = EAGAIN;
    return result;
}

static void after_switch (void *arg)
{
    /* A separate HEV task, like event_task_entry, sees the registered
     * session only after the receiving task has suspended. */
    hev_task_sleep (2);
    if (t.mode == STOP_TASK) {
        t.stopped++;
        hev_socks5_set_timeout (HEV_SOCKS5 (&t.session), 0);
        hev_task_wakeup (t.session.data.task);
    } else push ();
}

static int before_switch (HevTaskYieldType type, void *data)
{
    assert (t.yields + t.waits < 4 * (t.target + 8));
    if (type == HEV_TASK_YIELD) {
        ++t.yields;
        if (t.mode == UPLOAD) {
            assert (t.session.frames == 1);
            t.session.frames = 0;
        }
    } else {
        assert (type == HEV_TASK_WAITIO);
        ++t.waits;
        if (t.delivered < t.sent) {
            /* A spurious writable notification can precede the real head. */
        } else if (t.mode == EXPIRE) {
            /* Let the actual timer expire. */
        } else if (t.mode == STOP_TASK ||
                   (t.mode == AFTER_WAIT && t.sent < t.target)) {
            if (!t.driver++) {
                HevTask *task = hev_task_new (65536);
                assert (task);
                hev_task_run (task, after_switch, NULL);
            }
        } else if (t.mode == BOTH && t.sent < t.target) {
            push ();
            finish ();
        } else if (t.sent < t.target) {
            assert (t.mode == PRE_WAIT);
            push ();
        } else {
            assert (t.delivered == t.target);
            finish ();
        }
    }
    int res = hev_socks5_task_io_yielder (type, data);
    if (res < 0) {
        assert (t.mode == EXPIRE || (t.mode == STOP_TASK && t.stopped));
        ++t.expired;
    }
    return res;
}

static struct pbuf packet;
struct pbuf *pbuf_alloc_reference (void *payload, u16_t size, pbuf_type type)
{
    assert (size == 2 && type == PBUF_REF);
    packet.payload = payload;
    packet.len = size;
    return &packet;
}
u8_t pbuf_free (struct pbuf *p) { assert (p == &packet); return 1; }
err_t udp_sendfrom (struct udp_pcb *pcb, struct pbuf *p, const ip_addr_t *src, u16_t port)
{
    assert (p == &packet && port == 45678);
    unsigned char *payload = p->payload;
    assert (payload[0] * 256u + payload[1] == t.delivered);
    if (t.mode == PRESSURE && !t.retried++) return ERR_WOULDBLOCK;
    if (t.mode == MALFORMED && !t.delivered) {
        /* A malformed reply with stale errno must not authorize WAITIO. */
        const unsigned char bad[] = {0, 0, 0, 255, 0, 0};
        assert (send (t.source, bad, sizeof (bad), MSG_DONTWAIT) == sizeof (bad));
        struct pollfd ready = { t.udp, POLLIN, 0 };
        assert (poll (&ready, 1, 1000) == 1);
    }
    ++t.delivered;
    return ERR_OK;
}

static int getfd (HevSocks5UDP *self) { return t.udp; }
static void *iface (HevObject *obj, void *type)
{
    static HevSocks5UDPIface vtable = { .get_fd = getfd };
    return &vtable;
}
int hev_config_get_misc_udp_copy_buffer_nums (void) { return t.mode == BUDGET ? 1 : LIMIT; }
int hev_socks5_addr_into_lwip (const HevSocks5Addr *addr, ip_addr_t *ip, u16_t *port)
{
    *port = ntohs (addr->ipv4.port);
    return 0;
}
HevListNode *hev_socks5_session_get_node (HevSocks5Session *s) { return NULL; }
void hev_socks5_tunnel_update_session (HevListNode *node) {}
void hev_logger_log (HevLoggerLevel level, const char *fmt, ...) {}
void hev_socks5_logger_log (HevSocks5LoggerLevel level, const char *fmt, ...) {}

static void splice (void *arg)
{
    HevObjectClass klass = { .iface = iface };
    HEV_OBJECT (&t.session)->klass = &klass;
    HevSocks5 *s = HEV_SOCKS5 (&t.session);
    s->fd = t.ctl;
    s->type = HEV_SOCKS5_TYPE_UDP_IN_UDP;
    s->timeout = t.mode == EXPIRE ? 10 : 1000;
    s->udp_associated = 1;
    t.session.data.task = hev_task_self ();
    assert (!hev_task_mutex_init (&t.mutex));
    t.session.mutex = &t.mutex;
    assert (!hev_task_add_fd (t.session.data.task, t.ctl, POLLIN | POLLOUT));
    hev_socks5_session_udp_splice (HEV_SOCKS5_SESSION (&t.session));
    hev_task_del_fd (t.session.data.task, t.ctl);
    hev_task_del_fd (t.session.data.task, t.udp);
}

static void run (enum Case mode, unsigned target, unsigned yields)
{
    memset (&t, 0, sizeof (t));
    fv_eligible = fv_direct = fv_watch_errors = 0;
    fv_blocked = fv_dropped = fv_turn = 0;
    memset (fv_read_bins, 0, sizeof (fv_read_bins));
    t.mode = mode;
    t.target = target;
    sockets ();
    assert (!hev_task_system_init ());
    HevTask *task = hev_task_new (128 * 1024);
    assert (task);
    hev_task_run (task, splice, NULL);
    hev_task_system_run ();
    hev_task_system_fini ();
    close (t.ctl);
    close (t.peer);
    close (t.udp);
    close (t.source);
    if (t.yields != yields || t.delivered != target || (mode == PRE_WAIT && t.control + target != t.reads))
        fprintf (stderr, "case=%d sent=%u delivered=%u yields=%u expected=%u reads=%u control=%u waits=%u empty=%u\n",
                 mode, t.sent, t.delivered, t.yields, yields, t.reads, t.control, t.waits, t.empty);
    assert (t.delivered == target && t.sent == target);
    assert (t.yields == yields);
    if (mode == FAILED_UDP || mode == FAILED_CONTROL) {
        assert (fv_watch_errors == 1 && !t.reads && !t.waits && !fv_direct);
        return;
    }
    assert (!fv_watch_errors);
    if (mode == BUDGET || mode == PRESSURE || mode == UPLOAD || mode == MALFORMED ||
        mode == BYTES_FIN || mode == FIN_FIRST || mode == REARM_TCP)
        assert (!fv_direct);
    if (mode == WATCH_RETRY || mode == AFTER_WAIT || mode == BOTH ||
        mode == REARM_UDP || mode == POST_EMPTY) assert (fv_direct > 0);
    if (mode == STOP_TASK) assert (t.stopped == 1);
    else if (mode == EXPIRE) assert (t.expired == 1);
    else assert (t.eof == 1 && !t.expired);
    if (mode == BYTES_FIN) assert (t.positive == 2);
    if (mode == PRE_WAIT) {
        assert (t.empty == target && t.waits == target);
        assert (t.reads == 2 * target + yields + 1 && t.control + target == t.reads);
        printf ("packets=%u active_yields=%u native_udp_reads=%u control_reads=%u waits=%u\n",
                t.delivered, t.yields, t.reads, t.control, t.waits);
    }
}

int main (void)
{
#if !FV_HEV_NATIVE_WAIT
    run (PRE_WAIT, ROUNDS, ROUNDS);
#else
    run (PRE_WAIT, ROUNDS, 0);
    run (POST_EMPTY, ROUNDS, 0);
    run (REARM_UDP, ROUNDS, 0);
    run (AFTER_WAIT, 2, 0);
    run (REARM_TCP, 1, 0);
    run (FIN_FIRST, 1, 0);
    run (BYTES_FIN, 1, 2);
    run (BOTH, 2, 0);
    run (STOP_TASK, 1, 0);
    run (PRESSURE, 1, 1);
    run (BUDGET, 1, 1);
    run (UPLOAD, 1, 1);
    run (FAILED_CONTROL, 0, 0);
    run (FAILED_UDP, 0, 0);
    run (WATCH_RETRY, 1, 0);
    run (MALFORMED, 1, 1);
    run (EXPIRE, 1, 0);
    puts ("HEV native wait: 17 scheduler and kqueue cases passed");
#endif
    return 0;
}
