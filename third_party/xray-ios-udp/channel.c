/* iOS packet tunnel. One bounded registry in the Xray archive. HEV
 * registers its connected, authenticated loopback endpoint before upload.
 * Only matching SOCKS replies can enqueue. Real UDP datagrams wake HEV.
 * No pointer to a Go buffer survives the call. Descriptor numbers are
 * private to one registration generation and removed before close. */
#include "flv_udp_receiver.h"
#include <errno.h>
#include <sys/ioctl.h>
#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdint.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/uio.h>
#include <time.h>
#include <unistd.h>

enum { FV_PAIRS = 16, FV_PER_PAIR = 128, FV_POOL = 256, FV_BYTES = 1536 };
enum fv_state { FV_NEW, FV_PROOF, FV_IDLE, FV_HEAD, FV_DRAIN };
enum {
    FV_HEADS, FV_ENQUEUED, FV_POPPED, FV_FALLBACK, FV_EMPTY, FV_STALE,
    FV_ACTIVE, FV_PEAK, FV_DISPOSED, FV_GROUPS, FV_SEND_ERRORS,
    FV_LOST_HEADS, FV_NSTATS
};

struct fv_frame {
    unsigned short len;
    unsigned short next; /* 1-based, zero means end of list */
    unsigned char data[FV_BYTES];
};

struct fv_channel {
    uint64_t tx, rx, sent_ns;
    uint16_t src, dst;
    int txfd, rxfd, owned; /* owned is a duplicate of the connected sender */
    enum fv_state state;
    unsigned disabled, confirmed, exhausted, reading;
    unsigned first, last, count;
    uint64_t native_tail; /* oversized packet and subsequent native replies */
    struct fv_frame head;
};

/* Fixed storage, allocated on first touch. One lock covers token validation,
 * the head send and empty transition. No lock is held across an idle wait. */
static pthread_mutex_t fv_lock = PTHREAD_MUTEX_INITIALIZER;
static struct {
    uint64_t serial;
    unsigned next, available, in_use;
    unsigned long long stats[FV_NSTATS];
    struct fv_channel channels[FV_PAIRS];
    struct fv_frame frames[FV_POOL];
} fv;
_Static_assert(sizeof(fv) < 448 * 1024, "UDP memory limit");

/* Hold unaccepted replies at the serialized Go writer when the FIFO is full. */
enum { FV_IOS_WAIT_NS = 750000000 };
enum { PRESSURE_WAITS, PRESSURE_RESUMED, PRESSURE_EXPIRED, PRESSURE_CANCELLED,
       PRESSURE_REJECTED, PRESSURE_NSTATS };
static struct {
    pthread_cond_t available;
    unsigned waiting;
    unsigned long long stats[PRESSURE_NSTATS];
} fv_ios = { .available = PTHREAD_COND_INITIALIZER };
_Static_assert(sizeof(fv) + sizeof(fv_ios) + sizeof(fv_lock) < 448 * 1024, "iOS UDP budget");

void fv_ios_pressure_stats(unsigned long long *dst)
{
    pthread_mutex_lock(&fv_lock);
    memcpy(dst, fv_ios.stats, sizeof(fv_ios.stats));
    pthread_mutex_unlock(&fv_lock);
}

static void fv_ios_notify(void)
{
    /* A pop on a different pair can free the final shared slot. */
    if (fv_ios.waiting) pthread_cond_broadcast(&fv_ios.available);
}

static int fv_ios_queues(const struct fv_channel *s)
{
    /* Withhold the startup tail until the first native proof matches.
     * More native sends here could overflow the socket and permanently
     * strand the association in PROOF with pending reads that never arrive. */
    return s->state == FV_PROOF || s->state == FV_HEAD || s->state == FV_DRAIN;
}

static int fv_ios_full(const struct fv_channel *s)
{
    return fv_ios_queues(s) && (s->count >= FV_PER_PAIR || fv.in_use >= FV_POOL);
}

/* Called under fv_lock. Return 1 to re-evaluate the *current* channel
 * state and admit exactly once. Never send a native tail behind a full
 * FIFO. Time alone cannot complete a read or a write. */
static int fv_ios_admit(struct fv_channel *s)
{
    if (!fv_ios_full(s)) {
        s->exhausted = 0;
        return 1;
    }
    if (s->exhausted) {
        ++fv_ios.stats[PRESSURE_REJECTED];
        return -2;
    }

    uint64_t tx = s->tx, rx = s->rx;
    uint64_t start = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    ++fv_ios.stats[PRESSURE_WAITS];
    ++fv_ios.waiting;
    int rc = 0;
    for (;;) {
        uint64_t spent = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - start;
        if (spent >= FV_IOS_WAIT_NS) break;
        struct timespec limit = { .tv_nsec = (long)(FV_IOS_WAIT_NS - spent) };
        rc = pthread_cond_timedwait_relative_np(&fv_ios.available, &fv_lock, &limit);
        if (rc || s->tx != tx || s->rx != rx || s->disabled || !fv_ios_full(s)) break;
    }
    --fv_ios.waiting;
    if (s->tx != tx || s->rx != rx || s->disabled) {
        ++fv_ios.stats[PRESSURE_CANCELLED];
        return -1;
    }
    if (fv_ios_full(s)) {
        /* Bound a non-reading peer to one wait until capacity returns.
         * A refused datagram is an explicit error and has no write credit. */
        s->exhausted = 1;
        ++fv_ios.stats[PRESSURE_EXPIRED];
        ++fv_ios.stats[PRESSURE_REJECTED];
        return -2;
    }
    ++fv_ios.stats[PRESSURE_RESUMED];
    return 1;
}

static uint16_t fv_port(const struct sockaddr_storage *addr, socklen_t len)
{
    if (addr->ss_family == AF_INET && len == sizeof(struct sockaddr_in)) {
        const struct sockaddr_in *v4 = (const struct sockaddr_in *)addr;
        if (v4->sin_addr.s_addr == htonl(INADDR_LOOPBACK)) return v4->sin_port;
    }
    if (addr->ss_family == AF_INET6 && len == sizeof(struct sockaddr_in6)) {
        const struct sockaddr_in6 *v6 = (const struct sockaddr_in6 *)addr;
        static const uint8_t mapped[16] = {0,0,0,0,0,0,0,0,0,0,255,255,127,0,0,1};
        if (!v6->sin6_scope_id && !memcmp(&v6->sin6_addr, mapped, sizeof(mapped)))
            return v6->sin6_port;
    }
    return 0;
}

static int fv_socket(int fd, uint16_t *src, uint16_t *dst)
{
    struct sockaddr_storage local, peer;
    int type;
    socklen_t a = sizeof(local), b = sizeof(peer), c = sizeof(type);
    if (fd < 0 || getsockopt(fd, SOL_SOCKET, SO_TYPE, &type, &c) || type != SOCK_DGRAM ||
        getsockname(fd, (struct sockaddr *)&local, &a) ||
        getpeername(fd, (struct sockaddr *)&peer, &b)) return 0;
    *src = fv_port(&local, a);
    *dst = fv_port(&peer, b);
    return *src && *dst && *src != *dst;
}

static int fv_duplicate(int fd)
{
#ifdef F_DUPFD_CLOEXEC
    return fcntl(fd, F_DUPFD_CLOEXEC, 0);
#else
    int copy = dup(fd);
    if (copy >= 0 && fcntl(copy, F_SETFD, FD_CLOEXEC)) {
        close(copy);
        return -1;
    }
    return copy;
#endif
}

static uint64_t fv_token(struct fv_channel *s)
{
    return ++fv.serial * FV_PAIRS + (uint64_t)(s - fv.channels);
}

static uint64_t flv_udp_v1_rx_register(int fd)
{
    uint16_t src, dst;
    if (!fv_socket(fd, &dst, &src)) return 0;
    uint64_t token = 0;
    struct fv_channel *empty = NULL;
    pthread_mutex_lock(&fv_lock);
    for (unsigned i = 0; i < FV_PAIRS; i++) {
        struct fv_channel *s = &fv.channels[i];
        if (!s->tx && !s->rx) {
            if (!empty) empty = s;
        } else if ((s->src == src && s->dst == dst) ||
                   (s->rx && s->rxfd == fd) || (s->tx && s->txfd == fd)) {
            goto end;
        }
    }
    if (!empty || fv.serial == UINT64_MAX / FV_PAIRS) goto end;
    empty->src = src;
    empty->dst = dst;
    empty->rxfd = fd;
    empty->rx = token = fv_token(empty);
end:
    pthread_mutex_unlock(&fv_lock);
    return token;
}

/* Called from UDPConn.SyscallConn.Control after Xray accepted the first
 * upstream datagram. Do not connect any other SOCKS client, including
 * sessions above the fixed pair limit. Control pins the Go descriptor. */
uint64_t fv_tx_register(int fd, uint16_t port)
{
    struct sockaddr_in local, remote = {0};
    socklen_t len = sizeof(local);
    if (!port || fd < 0 || getsockname(fd, (struct sockaddr *)&local, &len) ||
        len != sizeof(local) || local.sin_family != AF_INET || !local.sin_port ||
        local.sin_addr.s_addr != htonl(INADDR_LOOPBACK)) return 0;
    remote.sin_len = sizeof(remote);
    remote.sin_family = AF_INET;
    remote.sin_addr = local.sin_addr;
    remote.sin_port = htons(port);
    uint64_t token = 0;
    pthread_mutex_lock(&fv_lock);
    for (unsigned i = 0; i < FV_PAIRS; i++) {
        struct fv_channel *s = &fv.channels[i];
        if (!s->rx || s->tx || s->disabled || s->src != local.sin_port ||
            s->dst != remote.sin_port || s->rxfd == fd) continue;
        if (fv.serial == UINT64_MAX / FV_PAIRS) break;
        int owned = fv_duplicate(fd);
        if (owned < 0) break;
        if (connect(owned, (struct sockaddr *)&remote, sizeof(remote)) < 0) {
            uint16_t src, dst;
            if (!fv_socket(owned, &src, &dst) || src != s->src || dst != s->dst) {
                close(owned);
                break;
            }
        }
        s->owned = owned;
        s->txfd = fd;
        s->tx = token = fv_token(s);
        ++fv.stats[FV_ACTIVE];
        break;
    }
    pthread_mutex_unlock(&fv_lock);
    return token;
}

static void fv_remove(struct fv_channel *s)
{
    unsigned index = s->first;
    struct fv_frame *frame = &fv.frames[index - 1];
    s->first = frame->next;
    if (!--s->count) s->last = 0;
    frame->next = fv.available;
    fv.available = index;
    fv.in_use--;
    s->exhausted = 0;
    fv_ios_notify();
}

static void fv_discard(struct fv_channel *s)
{
    fv.stats[FV_DISPOSED] += s->count;
    while (s->count) fv_remove(s);
    s->state = FV_NEW;
}

static void fv_unregister(uint64_t token, int tx)
{
    if (!token) return;
    pthread_mutex_lock(&fv_lock);
    struct fv_channel *s = &fv.channels[token % FV_PAIRS];
    if ((tx ? s->tx : s->rx) == token) {
        fv_ios_notify();
        if (s->tx && s->rx) fv.stats[FV_ACTIVE]--;
        s->disabled = 1;
        if (tx) {
            /* A native head already sent can still arrive at the old RX. */
            s->tx = 0;
            close(s->owned);
        } else {
            s->rx = 0;
            fv_discard(s);
        }
        if (!s->tx && !s->rx) memset(s, 0, sizeof(*s));
    }
    pthread_mutex_unlock(&fv_lock);
}

void fv_tx_unregister(uint64_t token) { fv_unregister(token, 1); }
static void flv_udp_v1_rx_unregister(uint64_t token) { fv_unregister(token, 0); }

static void fv_fallback(struct fv_channel *s)
{
    fv_ios_notify();
    if (!s->disabled) fv.stats[FV_FALLBACK]++;
    s->disabled = 1;
}

/* The receive fd remains registered until HEV calls unregister under
 * this same lock. A successful send is not proof of receipt. If a native
 * head disappeared and the socket stayed empty for two seconds, retire
 * only the stalled association. Never replay a possibly consumed packet.
 * A slow reader with the original head still pending may resume normally. */
static int fv_missing_head(const struct fv_channel *s)
{
    /* pop marks the entire native read, including the interval after the
     * kernel dequeues a packet and before HEV acknowledges its contents. */
    if (s->reading || (s->state != FV_PROOF && s->state != FV_HEAD)) return 0;
    if (clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - s->sent_ns < 2000000000ULL) return 0;
    int bytes = -1;
    return ioctl(s->rxfd, FIONREAD, &bytes) == 0 && bytes == 0;
}

/* Called with fv_lock held. Only EINTR can retry in place. The Go sender
 * handles transient socket pressure outside the shared lock. */
static int fv_send(const struct fv_channel *s, const void *buf, size_t len)
{
    ssize_t sent;
    do {
        sent = send(s->owned, buf, len, MSG_DONTWAIT);
    } while (sent < 0 && errno == EINTR);
    if (sent == (ssize_t)len) return 1;
    ++fv.stats[FV_SEND_ERRORS];
    return -1000 - (sent < 0 ? errno : EIO);
}

/* Both producers check the pair and pool budgets under this same lock. */
static void fv_enqueue(struct fv_channel *s, const void *header, size_t hlen,
                       const void *data, size_t len)
{
    unsigned index = fv.available;
    if (index) fv.available = fv.frames[index - 1].next;
    else index = ++fv.next;
    struct fv_frame *frame = &fv.frames[index - 1];
    frame->next = 0;
    frame->len = (unsigned short)(hlen + len);
    if (hlen) memcpy(frame->data, header, hlen);
    memcpy(frame->data + hlen, data, len);
    if (s->last) fv.frames[s->last - 1].next = index;
    else s->first = index;
    s->last = index;
    s->count++;
    s->exhausted = 0;
    if (++fv.in_use > fv.stats[FV_PEAK]) fv.stats[FV_PEAK] = fv.in_use;
    ++fv.stats[FV_ENQUEUED];
}

/* 1 accepted, -1 closed, -2 full,
 * -3 missing wakeup, other failures use the negated errno below -1000. */
int fv_ios_offer(uint64_t token, const void *buf, size_t len)
{
    if (!token) return -1;
    int result = 0;
    pthread_mutex_lock(&fv_lock);
    struct fv_channel *s = &fv.channels[token % FV_PAIRS];
    if (s->tx != token) {
        fv.stats[FV_STALE]++;
        result = -1;
        goto end;
    }
    if (!s->rx) {
        result = -1;
        goto end;
    }
    if (!buf || !len) {
        result = -1000 - EINVAL;
        goto end;
    }
    if (fv_missing_head(s)) {
        ++fv.stats[FV_LOST_HEADS];
        result = -3;
        goto end;
    }
    /* Already queued replies precede any socket fallback. Serialize even
     * the send itself with RX retirement. A stale sender must never write
     * to a port which now belongs to a different association. */
    if (s->disabled || s->native_tail || len > FV_BYTES) {
        result = fv_send(s, buf, len);
        /* Keep large frames on the socket. Do not mix a fresh accelerated
         * head with a pending native tail. A lost tail keeps this association
         * on normal UDP, never on a blocked FIFO. */
        if (result == 1 && !s->disabled) {
            if (s->native_tail == UINT64_MAX) fv_fallback(s);
            else ++s->native_tail;
        }
        goto end;
    }
    result = fv_ios_admit(s);
    if (result != 1) goto end;
    result = 0;
    if (fv_ios_queues(s)) {
        fv_enqueue(s, NULL, 0, buf, len);
    } else {
        /* Only the first datagram of an idle burst goes through the
         * socket. An unsuccessful write commits nothing. */
        result = fv_send(s, buf, len);
        if (result != 1) goto end;
        memcpy(s->head.data, buf, len);
        s->head.len = (unsigned short)len;
        s->sent_ns = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        s->state = s->state == FV_NEW ? FV_PROOF : FV_HEAD;
        fv.stats[FV_HEADS]++;
    }
    result = 1;
end:
    pthread_mutex_unlock(&fv_lock);
    return result;
}

/* Validate all segments before modifying any. Never retain the message. */
static int fv_transfer(struct msghdr *msg, const struct fv_frame *frame, int write)
{
    if (!msg || !msg->msg_iov || msg->msg_iovlen <= 0 ||
        msg->msg_name || msg->msg_control ||
        (!write && (msg->msg_flags & (MSG_TRUNC | MSG_CTRUNC)))) return 0;
    size_t left = frame->len;
    for (size_t i = 0; i < (size_t)msg->msg_iovlen && left; ++i) {
        struct iovec *v = &msg->msg_iov[i];
        if (!v->iov_base && v->iov_len) return 0;
        left -= v->iov_len < left ? v->iov_len : left;
    }
    if (left) return 0;
    for (size_t i = 0, total = 0; total < frame->len; ++i) {
        struct iovec *v = &msg->msg_iov[i];
        size_t n = v->iov_len < frame->len - total ? v->iov_len : frame->len - total;
        if (!n) continue;
        if (write) memcpy(v->iov_base, frame->data + total, n);
        else if (memcmp(v->iov_base, frame->data + total, n)) return 0;
        total += n;
    }
    return 1;
}

static void flv_udp_v1_rx_finish(uint64_t token, struct msghdr *msg, size_t actual)
{
    if (!token) return;
    pthread_mutex_lock(&fv_lock);
    struct fv_channel *s = &fv.channels[token % FV_PAIRS];
    if (s->rx != token) {
        fv.stats[FV_STALE]++;
        goto end;
    }
    s->reading = 0;
    if (!msg) goto end; /* HEV got no datagram. */
    if (s->state == FV_PROOF || s->state == FV_HEAD) {
        if (actual != s->head.len || !fv_transfer(msg, &s->head, 0)) {
            /* Never expose a queued payload after a mismatched native head. */
            fv_fallback(s);
            fv_discard(s);
        } else {
            s->confirmed = 1;
            s->exhausted = 0;
            fv_ios_notify();
            s->state = FV_DRAIN;
        }
    } else if (s->native_tail) {
        /* Only the sole HEV reader advances the native tail. The next
         * burst must establish a new byte-for-byte proof before grouping. */
        if (!--s->native_tail) {
            s->confirmed = 0;
            s->state = FV_NEW;
        }
    } else if (s->state != FV_NEW || s->tx) {
        fv_fallback(s);
    }
end:
    pthread_mutex_unlock(&fv_lock);
}

/* Positive payload, 0 native read, -1 one synthetic EAGAIN, -2 stale/invalid.
 * Only HEV's poll immediately after a successful receive can skip recvmsg.
 * A second, possibly spurious readiness callback in IDLE must try the socket. */
static int flv_udp_v1_rx_pop(uint64_t token, struct msghdr *msg)
{
    if (!token) return 0;
    int result = 0;
    pthread_mutex_lock(&fv_lock);
    struct fv_channel *s = &fv.channels[token % FV_PAIRS];
    if (s->rx != token) {
        fv.stats[FV_STALE]++;
        result = -2;
    } else if (s->state == FV_DRAIN) {
        if (!s->count) {
            /* The next producer observes IDLE and sends a real head. */
            s->state = FV_IDLE;
            s->exhausted = 0;
            fv_ios_notify();
            if (!s->disabled && !s->native_tail && s->tx) {
                fv.stats[FV_EMPTY]++;
                result = -1;
            }
        } else {
            struct fv_frame *frame = &fv.frames[s->first - 1];
            if (!fv_transfer(msg, frame, 1)) {
                fv_fallback(s);
                fv_discard(s);
                result = -2;
            } else {
                msg->msg_flags = 0;
                msg->msg_namelen = msg->msg_controllen = 0;
                result = frame->len;
                fv_remove(s);
                fv.stats[FV_POPPED]++;
            }
        }
    }
    /* The sole consumer must pair every native read with rx_finish, even
     * when recvmsg returns no bytes. The socket call stays outside the lock. */
    if (result == 0) s->reading = 1;
    pthread_mutex_unlock(&fv_lock);
    return result;
}

unsigned long long fv_udp_stat(int n)
{
    pthread_mutex_lock(&fv_lock);
    unsigned long long count = n >= 0 && n < FV_NSTATS ? fv.stats[n] : 0;
    pthread_mutex_unlock(&fv_lock);
    return count;
}

/* Submit up to eight already available datagrams for the same target.
 * The caller serializes the whole send, including the unaccepted suffix.
 * The return value counts datagrams already consumed. The scalar path owns
 * proof, errors, overflow policy, stale counters and any socket fallback.
 * All payload pointers are borrowed only for this call. */
int fv_tx_group(uint64_t token, const void *header, size_t hlen, size_t num,
                const void *p0, size_t n0, const void *p1, size_t n1,
                const void *p2, size_t n2, const void *p3, size_t n3,
                const void *p4, size_t n4, const void *p5, size_t n5,
                const void *p6, size_t n6, const void *p7, size_t n7)
{
    const unsigned char *h = header;
    if (!token || !h || !num || num > 8 || (hlen != 10 && hlen != 22) ||
        h[0] || h[1] || h[2] || h[3] != (hlen == 10 ? 1 : 4)) return 0;
    const void *payload[] = {p0, p1, p2, p3, p4, p5, p6, p7};
    const size_t size[] = {n0, n1, n2, n3, n4, n5, n6, n7};
    unsigned valid = 0;
    while (valid < num && payload[valid] && size[valid] && size[valid] <= FV_BYTES - hlen)
        ++valid;
    if (!valid) return 0;

    unsigned accepted = 0;
    pthread_mutex_lock(&fv_lock);
    struct fv_channel *s = &fv.channels[token % FV_PAIRS];
    if (s->tx != token || !s->rx || s->disabled || s->native_tail || !s->confirmed ||
        (s->state != FV_IDLE && s->state != FV_HEAD && s->state != FV_DRAIN)) goto done;
    if (fv_missing_head(s)) goto done;
    const unsigned limit = FV_PER_PAIR;

    if (s->state == FV_IDLE) {
        /* This wakeup is a real SOCKS reply. Keep the matching bytes until
         * flv_udp_v1_rx_finish validates them. A failed send leaves IDLE unchanged. */
        size_t len = hlen + n0;
        memcpy(s->head.data, header, hlen);
        memcpy(s->head.data + hlen, p0, n0);
        if (fv_send(s, s->head.data, len) != 1) goto done;
        s->head.len = (unsigned short)len;
        s->state = FV_HEAD;
        s->sent_ns = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        ++fv.stats[FV_HEADS];
        accepted = 1;
    }

    if (s->count >= limit || fv.in_use >= FV_POOL) goto done;
    unsigned count = valid - accepted;
    if (count > limit - s->count) count = limit - s->count;
    if (count > FV_POOL - fv.in_use) count = FV_POOL - fv.in_use;
    for (unsigned end = accepted + count; accepted < end; ++accepted)
        fv_enqueue(s, header, hlen, payload[accepted], size[accepted]);
done:
    if (accepted > 1) ++fv.stats[FV_GROUPS];
    pthread_mutex_unlock(&fv_lock);
    return (int)accepted;
}

const struct fv_udp_receiver_v1 *flv_udp_receiver_v1(void)
{
    static const struct fv_udp_receiver_v1 receiver = {
        .attach = flv_udp_v1_rx_register,
        .retire = flv_udp_v1_rx_unregister,
        .pop = flv_udp_v1_rx_pop,
        .finish = flv_udp_v1_rx_finish,
    };
    return &receiver;
}
