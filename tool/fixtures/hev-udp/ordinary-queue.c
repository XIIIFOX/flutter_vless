/* Darwin black-box UDP recovery test. Only the public HEV ABI, socketpairs
 * and a loopback SOCKS server in the default configuration. The optional
 * iOS check calls the matched Xray archive's sender after SOCKS setup.
 * TEST-NET addresses stay inside the fixture. Neither archive has any
 * syscall overrides. */
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/event.h>
#include <sys/socket.h>
#include <sysexits.h>
#include <time.h>
#include <unistd.h>

/* Stable public ABI from hev-socks5-tunnel.h. Accept bare .a files, too. */
extern int hev_socks5_tunnel_main_from_str(const unsigned char *, unsigned, int);
extern void hev_socks5_tunnel_quit(void);

#define CHECK(expr) do { if (!(expr)) { \
    fprintf(stderr, "fixture failed at %d: %s (errno=%d)\n", __LINE__, #expr, errno); \
    exit(2); \
} } while (0)

enum { DATA = 1280, ROUNDS = 8, REMOTE_PORT = 443 };
typedef unsigned char byte;
static int pairfd[2], listener;
#ifdef FV_CHECK_IOS_CHANNEL
extern uint64_t fv_tx_register(int, uint16_t);
extern void fv_tx_unregister(uint64_t);
extern int fv_ios_offer(uint64_t, const void *, size_t);
extern int fv_tx_group(uint64_t, const void *, size_t, size_t,
    const void *, size_t, const void *, size_t, const void *, size_t, const void *, size_t,
    const void *, size_t, const void *, size_t, const void *, size_t, const void *, size_t);
static unsigned pairs;
#else
static int shared_relay;
static unsigned shared_port;
#endif
static char config[768];
static size_t iplen, addrlen;
static byte src[16], dst[16];
static int family;

struct flow {
    int control, relay;
#ifdef FV_CHECK_IOS_CHANNEL
    uint64_t tx;
#endif
    unsigned srcport;
    struct sockaddr_in peer;
};

static void *worker(void *unused) {
    (void)unused;
    int rc = hev_socks5_tunnel_main_from_str((const byte *)config,
                                            (unsigned)strlen(config), pairfd[1]);
    return (void *)(intptr_t)rc;
}

static int readable(int fd, int timeout_ms) {
    struct pollfd p = {fd, POLLIN, 0};
    int n = poll(&p, 1, timeout_ms);
    CHECK(n >= 0);
    if (n) CHECK(p.revents == POLLIN);
    return n;
}

static void put16(byte *p, unsigned n) {
    p[0] = (byte)(n >> 8);
    p[1] = (byte)n;
}

static unsigned get16(const byte *p) {
    return p[0] * 256u + p[1];
}

/* IPv4 + IPv6 UDP pseudoheaders have the same nonzero length/protocol
 * words for these small packets. */
static unsigned sum16(unsigned sum, const byte *p, size_t n) {
    for (size_t i = 0; i < n; i += 2) sum += get16(p + i);
    while (sum >> 16) sum = (sum & 65535) + (sum >> 16);
    return sum;
}

static size_t packet_size(void) { return 4 + iplen + 8 + DATA; }

static void make_request(byte *pkt, unsigned port, byte id) {
    byte *ip = pkt + 4, *udp = ip + iplen;
    memset(pkt, 0, packet_size());
    pkt[3] = (byte)family;
    if (family == AF_INET) {
        ip[0] = 0x45;
        put16(ip + 2, (unsigned)iplen + 8 + DATA);
        ip[8] = 64;
        ip[9] = IPPROTO_UDP;
    } else {
        ip[0] = 0x60;
        put16(ip + 4, 8 + DATA);
        ip[6] = IPPROTO_UDP;
        ip[7] = 64;
    }
    memcpy(udp - 2*addrlen, src, addrlen);
    memcpy(udp - addrlen, dst, addrlen);
    if (family == AF_INET) put16(ip + 10, ~sum16(0, ip, iplen));
    put16(udp, port);
    put16(udp + 2, REMOTE_PORT);
    put16(udp + 4, 8 + DATA);
    memset(udp + 8, id, DATA);
    unsigned sum = sum16(IPPROTO_UDP + 8 + DATA, udp - 2*addrlen, 2*addrlen + 8 + DATA);
    put16(udp + 6, sum == 65535 ? 65535 : ~sum);
}

static int bind_local(int type, unsigned *port) {
    int fd = socket(AF_INET, type, 0);
    struct sockaddr_in a = { .sin_len = sizeof(a), .sin_family = AF_INET,
                             .sin_addr.s_addr = htonl(INADDR_LOOPBACK) };
    socklen_t len = sizeof(a);
    CHECK(fd >= 0 && !bind(fd, (struct sockaddr *)&a, len));
    CHECK(!getsockname(fd, (struct sockaddr *)&a, &len));
    *port = ntohs(a.sin_port);
    return fd;
}

static void read_exact(int fd, byte *buf, size_t n) {
    CHECK(readable(fd, 2000));
    CHECK(recv(fd, buf, n, MSG_WAITALL) == (ssize_t)n);
}

static int associate(unsigned relay_port) {
    CHECK(readable(listener, 3000));
    int fd = accept(listener, NULL, NULL);
    CHECK(fd >= 0);
    byte b[256];
    read_exact(fd, b, 2);
    CHECK(b[0] == 5 && b[1] > 0);
    int methods = b[1];
    read_exact(fd, b, (size_t)methods);
    CHECK(memchr(b, 2, (size_t)methods));
    CHECK(send(fd, "\5\2", 2, 0) == 2);
    /* Match the provider's password-authenticated, non-pipelined ASSOCIATE. */
    read_exact(fd, b, 13);
    CHECK(!memcmp(b, "\1\5probe\5local", 13));
    CHECK(send(fd, "\1\0", 2, 0) == 2);
    read_exact(fd, b, 4);
    CHECK(b[0] == 5 && b[1] == 3 && !b[2] && (b[3] == 1 || b[3] == 4));
    read_exact(fd, b, b[3] == 1 ? 6 : 18);
    byte reply[] = {5,0,0,1,127,0,0,1,0,0};
    put16(reply + 8, relay_port);
    CHECK(send(fd, reply, sizeof(reply), 0) == sizeof(reply));
    return fd;
}

/* Require every uplink, with its original SOCKS association and source
 * port. The test server answers locally, reversing no other traffic. */
static void exchange(struct flow *f, byte id) {
    byte pkt[1500], buf[1500];
    make_request(pkt, f->srcport, id);
    CHECK(send(pairfd[0], pkt, packet_size(), 0) == (ssize_t)packet_size());
    if (f->control < 0) {
#ifdef FV_CHECK_IOS_CHANNEL
        /* Xray dedicates a connected UDP relay to each accepted endpoint. */
        unsigned port;
        f->relay = bind_local(SOCK_DGRAM, &port);
        f->control = associate(port);
#else
        f->relay = shared_relay;
        f->control = associate(shared_port);
#endif
    }
    int relay = f->relay;
    CHECK(readable(relay, 2000));
    struct sockaddr_in peer;
    socklen_t len = sizeof(peer);
    ssize_t n = recvfrom(relay, buf, sizeof(buf), 0, (struct sockaddr *)&peer, &len);
    CHECK(n == (ssize_t)(6 + addrlen + DATA));
    CHECK(peer.sin_family == AF_INET && peer.sin_addr.s_addr == htonl(INADDR_LOOPBACK));
    if (!f->peer.sin_port) f->peer = peer;
    CHECK(f->peer.sin_port == peer.sin_port);
    CHECK(!buf[0] && !buf[1] && !buf[2] && buf[3] == (family == AF_INET ? 1 : 4));
    CHECK(!memcmp(buf + 4, dst, addrlen) && get16(buf + 4 + addrlen) == REMOTE_PORT);
    CHECK(!memcmp(buf + 6 + addrlen, pkt + packet_size() - DATA, DATA));
    memset(buf + 6 + addrlen, id ^ 0xff, DATA);
#ifdef FV_CHECK_IOS_CHANNEL
    if (!f->tx) {
        f->tx = fv_tx_register(relay, ntohs(peer.sin_port));
        CHECK(f->tx);
    }
    if (id == 10 || id == 50) {
        /* Prove grouping still works after pressure on the original pair
         * and the unrelated neighbour. The second payload must come out
         * of the linked FIFO. A socket-only implementation fails here. */
        byte extra[DATA];
        memset(extra, (id + 100) ^ 0xff, DATA);
        CHECK(fv_tx_group(f->tx, buf, 6 + addrlen, 2, buf + 6 + addrlen, DATA,
                          extra, DATA, NULL, 0, NULL, 0, NULL, 0, NULL, 0,
                          NULL, 0, NULL, 0) == 2);
        ++pairs;
    } else {
        CHECK(fv_ios_offer(f->tx, buf, (size_t)n) == 1);
    }
#else
    CHECK(sendto(relay, buf, (size_t)n, 0, (struct sockaddr *)&peer, len) == n);
#endif
}

static int next_frame(byte pkt[1500], int wait_ms) {
    ssize_t actual;
    do {
        if (!readable(pairfd[0], wait_ms)) return 0;
        actual = recv(pairfd[0], pkt, 1500, 0);
        /* lwIP probes its own IPv6 address while the interface starts. */
    } while (actual == 68 && pkt[3] == AF_INET6 && pkt[10] == IPPROTO_ICMPV6 && pkt[44] == 135);
    CHECK(actual == (ssize_t)packet_size());
    return 1;
}

static int receive_reply(struct flow *f, byte id, int wait_ms) {
    byte pkt[1500];
    if (!next_frame(pkt, wait_ms)) return 0;
    byte *ip = pkt + 4, *udp = ip + iplen;
    CHECK(!pkt[0] && !pkt[1] && !pkt[2] && pkt[3] == family);
    CHECK(ip[0] == (family == AF_INET ? 0x45 : 0x60));
    CHECK(ip[family == AF_INET ? 9 : 6] == IPPROTO_UDP);
    CHECK(!memcmp(udp - 2*addrlen, dst, addrlen) && !memcmp(udp - addrlen, src, addrlen));
    CHECK(get16(udp) == REMOTE_PORT && get16(udp + 2) == f->srcport && get16(udp + 4) == DATA + 8);
    for (unsigned i = 0; i < DATA; ++i) CHECK(udp[8+i] == (id ^ 0xff));
    return 1;
}

/* Fill only HEV -> bridge, using datagrams of exactly the response size.
 * The peer still forwards the ordinary uplink. No use of private HEV FDs. */
static int pressure(struct flow *target, unsigned hold_ms, uint64_t *held_ns) {
    /* An ordinary usleep(100 ms) on a hosted runner has held
     * the queue for 219 ms. Ask Darwin for a single low-leeway test timer
     * and still measure the elapsed time. This does not change HEV timers. */
    int timer = kqueue();
    CHECK(timer >= 0);
    struct kevent request, event;
    EV_SET(&request, 1, EVFILT_TIMER, EV_ADD | EV_ONESHOT, NOTE_CRITICAL, hold_ms, NULL);
    byte fill[1500], got[1500];
    memset(fill, 0xa5, sizeof(fill));
    unsigned count = 0;
    ssize_t n;
    while ((n = send(pairfd[1], fill, packet_size(), 0)) >= 0) {
        CHECK(n == (ssize_t)packet_size() && ++count < 8192);
    }
    CHECK(count && (errno == EAGAIN || errno == ENOBUFS));
    printf("filled=%u refused_errno=%d ", count, errno);
    exchange(target, 3);
    uint64_t start = clock_gettime_nsec_np(CLOCK_MONOTONIC);
    CHECK(kevent(timer, &request, 1, &event, 1, NULL) == 1);
    uint64_t awake = clock_gettime_nsec_np(CLOCK_MONOTONIC);
    CHECK(event.filter == EVFILT_TIMER && !(event.flags & EV_ERROR));
    *held_ns = awake - start;
    for (unsigned i = 0; i < count; ++i) {
        CHECK(next_frame(got, 0));
        CHECK(!memcmp(got, fill, packet_size()));
    }
    uint64_t drained = clock_gettime_nsec_np(CLOCK_MONOTONIC);
    int delivered = receive_reply(target, 3, 100);
    uint64_t end = clock_gettime_nsec_np(CLOCK_MONOTONIC);
    printf("hold_ms=%.2f drain_ms=%.2f reply_or_timeout_ms=%.2f ",
           (awake - start) / 1e6, (drained - awake) / 1e6, (end - drained) / 1e6);
    close(timer);
    return delivered;
}

int main(int argc, char **argv) {
    CHECK((argc == 3 || argc == 4) && (!strcmp(argv[1], "4") || !strcmp(argv[1], "6")));
    const char *mtu = argc == 4 ? argv[3] : "1500";
    CHECK(!strcmp(mtu, "4000") || !strcmp(mtu, "1500"));
    int expect_stall = !strcmp(argv[2], "stall");
    int no_pressure = !strcmp(argv[2], "control");
    int recover = !strcmp(argv[2], "recover");
    CHECK(expect_stall || no_pressure || recover || !strcmp(argv[2], "lossless"));
    setbuf(stdout, NULL);
    alarm(20);
    family = *argv[1] == '4' ? AF_INET : AF_INET6;
    iplen = family == AF_INET ? 20 : 40;
    addrlen = family == AF_INET ? 4 : 16;
    CHECK(inet_pton(family, family == AF_INET ? "10.0.85.2" : "fd00:198:18::2", src) == 1);
    CHECK(inet_pton(family, family == AF_INET ? "203.0.113.42" : "2001:db8::42", dst) == 1);
    unsigned port;
    listener = bind_local(SOCK_STREAM, &port);
#ifndef FV_CHECK_IOS_CHANNEL
    shared_relay = bind_local(SOCK_DGRAM, &shared_port);
#endif
    CHECK(!listen(listener, 2));
    CHECK(!socketpair(AF_UNIX, SOCK_DGRAM, 0, pairfd));
    for (int i = 0; i < 2; ++i) {
        int fd = pairfd[i], size = 512 * 1024;
        CHECK(fcntl(fd, F_SETFL, O_NONBLOCK) == 0);
        CHECK(!setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &size, sizeof(size)));
        CHECK(!setsockopt(fd, SOL_SOCKET, SO_SNDBUF, &size, sizeof(size)));
    }
    snprintf(config, sizeof(config),
             "tunnel:\n  mtu: %s\n"
             "socks5:\n  address: 127.0.0.1\n  port: %u\n  udp: udp\n  pipeline: false\n"
             "  username: probe\n  password: local\n"
             "misc:\n  task-stack-size: 86016\n  tcp-buffer-size: 65536\n  max-session-count: 512\n"
             "  connect-timeout: 5000\n  tcp-read-write-timeout: 300000\n"
             "  udp-read-write-timeout: 60000\n  log-level: error\n", mtu, port);
    pthread_t thread;
    CHECK(!pthread_create(&thread, NULL, worker, NULL));
    struct flow a = {.control = -1, .srcport = 49154}, b = {.control = -1, .srcport = 49155};
    printf("IPv%s mtu=%s ", argv[1], mtu);
    exchange(&a, 1);
    CHECK(receive_reply(&a, 1, 2000));
    exchange(&b, 2);
    CHECK(receive_reply(&b, 2, 2000));
    CHECK(a.peer.sin_port != b.peer.sin_port);
    int delivered;
    uint64_t held_ns = 0;
    if (no_pressure) {
        exchange(&a, 3);
        delivered = receive_reply(&a, 3, 2000);
    } else {
        delivered = pressure(&a, recover ? 350 : 100, &held_ns);
    }
    printf("pressure_delivery=%d ", delivered);
    unsigned ok = 0;
    for (unsigned i = 0; i < ROUNDS; ++i) {
        exchange(&a, (byte)(10 + i));
        ok += receive_reply(&a, (byte)(10 + i), 200);
#ifdef FV_CHECK_IOS_CHANNEL
        if (!i) CHECK(receive_reply(&a, 110, 2000));
#endif
        exchange(&b, (byte)(50 + i));
        CHECK(receive_reply(&b, (byte)(50 + i), 2000));
#ifdef FV_CHECK_IOS_CHANNEL
        if (!i) CHECK(receive_reply(&b, 150, 2000));
#endif
    }
    CHECK(!readable(listener, 0) && !readable(a.control, 0) && !readable(b.control, 0));
    byte extra[1500];
    CHECK(!next_frame(extra, 50));
    hev_socks5_tunnel_quit();
    void *result;
    CHECK(!pthread_join(thread, &result) && !result);
    close(a.control); close(b.control);
    close(pairfd[0]); close(pairfd[1]);
    close(listener);
#ifdef FV_CHECK_IOS_CHANNEL
    CHECK(pairs == 2);
    printf("linked_fifo_replies=%u ", pairs);
    fv_tx_unregister(a.tx); fv_tx_unregister(b.tx);
    close(a.relay); close(b.relay);
#else
    close(shared_relay);
#endif
    printf("post_uplink=%u target_replies=%u neighbor_replies=%u same_pair=1\n", ROUNDS, ok, ROUNDS);
    if (expect_stall) return ok || delivered;
    if (ok != ROUNDS) return 1;
    /* A descheduled test thread can hold a full queue longer than HEV's
     * entire 191 ms retry budget. Require a real 100-125 ms stimulus, even
     * when the held reply arrived. Never retry a broken association. */
    if (!recover && !no_pressure &&
        (held_ns < 100000000 || held_ns > 125000000)) {
        printf("invalid_hold=1 requested_ms=100 measured_ms=%.2f\n", held_ns / 1e6);
        return EX_TEMPFAIL;
    }
    return !delivered && !recover;
}
