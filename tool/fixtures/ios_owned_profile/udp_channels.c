/* Test-only Xray -> HEV transfer over already authenticated, connected UDP.
 * Register each end once. Unregister BEFORE disconnect/close/reconnect. Keep
 * the ordinary sender serialized through any fallback send. One HEV reader
 * checks pop before every nonblocking read and after every successful read.
 * No external buffer, Go pointer or caller-owned descriptor is retained for I/O.
 *
 * A real packet proves the connection. A real head then wakes each batch.
 * If a channel falls back, older enqueues drain before later socket reads.
 * No reactivation until both ends have unregistered and new tokens exist. */
#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdint.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/uio.h>
#include <unistd.h>

enum { FV_PAIRS = 16, FV_PER_PAIR = 128, FV_POOL = 256, FV_BYTES = 1536 };
enum fv_state { FV_NEW, FV_PROOF, FV_IDLE, FV_HEAD, FV_DRAIN };
enum {
    FV_HEADS, FV_ENQUEUED, FV_POPPED, FV_FALLBACK, FV_EMPTY, FV_STALE,
    FV_ACTIVE, FV_PEAK, FV_DISPOSED, FV_NSTATS
};

struct fv_frame {
    unsigned short len;
    unsigned short next; /* 1-based, zero means end of list */
    unsigned char data[FV_BYTES];
};

struct fv_channel {
    uint64_t tx, rx;
    uint16_t src, dst;
    int txfd, rxfd, owned; /* txfd and rxfd are only numeric registration keys */
    enum fv_state state;
    unsigned disabled, confirmed, pending;
    unsigned first, last, count;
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

static uint64_t fv_register(int fd, int tx)
{
    uint16_t src, dst;
    if (!fv_socket(fd, tx ? &src : &dst, tx ? &dst : &src)) return 0;
    uint64_t token = 0;
    struct fv_channel *match = NULL, *empty = NULL;
    pthread_mutex_lock(&fv_lock);
    for (unsigned i = 0; i < FV_PAIRS; i++) {
        struct fv_channel *s = &fv.channels[i];
        if (!s->tx && !s->rx) {
            if (!empty) empty = s;
            continue;
        }
        if ((s->tx && fd == s->txfd) || (s->rx && fd == s->rxfd)) goto end;
        if (s->src == src && s->dst == dst) {
            if (s->disabled || (tx ? s->tx : s->rx)) goto end;
            match = s;
        }
    }
    if (!match) match = empty;
    if (!match || fv.serial == UINT64_MAX / FV_PAIRS) goto end;
    int owned = tx ? fv_duplicate(fd) : -1;
    if (tx && owned < 0) goto end;
    token = ++fv.serial * FV_PAIRS + (uint64_t)(match - fv.channels);
    match->src = src;
    match->dst = dst;
    if (tx) {
        match->tx = token;
        match->txfd = fd;
        match->owned = owned;
    } else {
        match->rx = token;
        match->rxfd = fd;
    }
    if (match->tx && match->rx) fv.stats[FV_ACTIVE]++;
end:
    pthread_mutex_unlock(&fv_lock);
    return token;
}

uint64_t fv_tx_register(int fd) { return fv_register(fd, 1); }
uint64_t fv_rx_register(int fd) { return fv_register(fd, 0); }

static void fv_remove(struct fv_channel *s)
{
    unsigned index = s->first;
    struct fv_frame *frame = &fv.frames[index - 1];
    s->first = frame->next;
    if (!--s->count) s->last = 0;
    frame->next = fv.available;
    fv.available = index;
    fv.in_use--;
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
void fv_rx_unregister(uint64_t token) { fv_unregister(token, 0); }

static void fv_fallback(struct fv_channel *s)
{
    if (!s->disabled) fv.stats[FV_FALLBACK]++;
    s->disabled = 1;
}

/* Return 1 accepted, 0 use normal connected send, -1 obsolete token. */
int fv_tx_push(uint64_t token, const void *buf, size_t len)
{
    if (!token) return 0;
    int result = 0;
    pthread_mutex_lock(&fv_lock);
    struct fv_channel *s = &fv.channels[token % FV_PAIRS];
    if (s->tx != token) {
        fv.stats[FV_STALE]++;
        result = -1;
        goto end;
    }
    if (s->disabled) goto end;
    if (!s->rx || !buf || !len || len > FV_BYTES) {
        fv_fallback(s);
        goto end;
    }
    if (s->state == FV_DRAIN || s->state == FV_HEAD) {
        if (s->count == FV_PER_PAIR || fv.in_use == FV_POOL) {
            fv_fallback(s);
            goto end;
        }
        unsigned index = fv.available;
        if (index) fv.available = fv.frames[index - 1].next;
        else index = ++fv.next;
        struct fv_frame *frame = &fv.frames[index - 1];
        frame->next = 0;
        frame->len = (unsigned short)len;
        memcpy(frame->data, buf, len);
        if (s->last) fv.frames[s->last - 1].next = index;
        else s->first = index;
        s->last = index;
        s->count++;
        if (++fv.in_use > fv.stats[FV_PEAK]) fv.stats[FV_PEAK] = fv.in_use;
        fv.stats[FV_ENQUEUED]++;
    } else {
        /* No enqueue until a complete native reply has been matched. Count
         * simultaneous startup packets so none can be overtaken by a batch. */
        if (s->pending == FV_PER_PAIR ||
            send(s->owned, buf, len, MSG_DONTWAIT) != (ssize_t)len) {
            fv_fallback(s);
            goto end;
        }
        if (s->state != FV_PROOF) {
            memcpy(s->head.data, buf, len);
            s->head.len = (unsigned short)len;
            s->state = s->state == FV_NEW ? FV_PROOF : FV_HEAD;
        }
        ++s->pending;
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

void fv_rx_seen(uint64_t token, struct msghdr *msg, size_t actual)
{
    if (!token) return;
    pthread_mutex_lock(&fv_lock);
    struct fv_channel *s = &fv.channels[token % FV_PAIRS];
    if (s->rx != token) {
        fv.stats[FV_STALE]++;
    } else if (s->state == FV_PROOF || s->state == FV_HEAD) {
        if ((s->state == FV_HEAD || !s->confirmed) &&
            (actual != s->head.len || !fv_transfer(msg, &s->head, 0))) {
            /* Never expose a queued payload after a mismatched native head. */
            fv_fallback(s);
            fv_discard(s);
        } else {
            s->confirmed = 1;
            if (!--s->pending) s->state = FV_DRAIN;
        }
    } else if (s->state != FV_NEW || s->tx) {
        fv_fallback(s);
    }
    pthread_mutex_unlock(&fv_lock);
}

/* Positive payload, 0 native read, -1 one synthetic EAGAIN, -2 stale/invalid.
 * Only HEV's poll immediately after a successful receive can skip recvmsg.
 * A second, possibly spurious readiness callback in IDLE must try the socket. */
int fv_rx_pop(uint64_t token, struct msghdr *msg)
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
            if (!s->disabled && s->tx) {
                fv.stats[FV_EMPTY]++;
                result = -1;
            }
        } else {
            struct fv_frame *frame = &fv.frames[s->first - 1];
            if (!fv_transfer(msg, frame, 1)) {
                fv_fallback(s);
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
