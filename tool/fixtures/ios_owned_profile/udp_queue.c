/* Diagnostic only: one connected localhost SOCKS5 pair for one process lifetime.
 * The native head wakes the receiver. It must try pop before EVERY native read.
 * No pointer supplied by either caller outlives the call. */
#include <arpa/inet.h>
#include <netinet/in.h>
#include <pthread.h>
#include <stdint.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/uio.h>

enum { FV_CAPACITY = 128, FV_BYTES = 1536 };
struct fv_frame {
    size_t len;
    unsigned char bytes[FV_BYTES];
};

enum fv_phase { FV_IDLE, FV_WAIT_HEAD, FV_DRAIN, FV_FAILED };
static pthread_mutex_t fv_lock = PTHREAD_MUTEX_INITIALIZER;
static struct {
    enum fv_phase phase;
    int sender, receiver, registered, paired, disabled;
    uint16_t src, dst;
    struct fv_frame head, frames[FV_CAPACITY];
    unsigned first, count;
    unsigned long long stats[4];
} fv;

/* Ports remain in network byte order. IPv6 sockets on HEV use mapped v4. */
static uint16_t fv_port(const struct sockaddr_storage *storage, socklen_t len)
{
    if (storage->ss_family == AF_INET && len >= sizeof(struct sockaddr_in)) {
        const struct sockaddr_in *v4 = (const struct sockaddr_in *)storage;
        if (v4->sin_addr.s_addr == htonl(INADDR_LOOPBACK)) return v4->sin_port;
    }
    if (storage->ss_family == AF_INET6 && len >= sizeof(struct sockaddr_in6)) {
        const struct sockaddr_in6 *v6 = (const struct sockaddr_in6 *)storage;
        const unsigned char expected[16] = {0,0,0,0,0,0,0,0,0,0,255,255,127,0,0,1};
        if (!memcmp(&v6->sin6_addr, expected, sizeof(expected))) return v6->sin6_port;
    }
    return 0;
}

static int fv_pair(int fd, uint16_t *src, uint16_t *dst)
{
    struct sockaddr_storage local, peer;
    socklen_t a = sizeof(local), b = sizeof(peer);
    int kind;
    socklen_t k = sizeof(kind);
    if (getsockopt(fd, SOL_SOCKET, SO_TYPE, &kind, &k) || kind != SOCK_DGRAM ||
        getsockname(fd, (struct sockaddr *)&local, &a) ||
        getpeername(fd, (struct sockaddr *)&peer, &b)) return 0;
    *src = fv_port(&local, a);
    *dst = fv_port(&peer, b);
    return *src && *dst && *src != *dst;
}

static void fv_fail(void)
{
    fv.phase = FV_FAILED;
    fv.stats[3]++;
}

int fv_udp_push(int fd, const void *buf, size_t len)
{
    int result = -1;
    pthread_mutex_lock(&fv_lock);
    if (fv.phase == FV_FAILED) goto done;
    if (!buf || !len || fd < 0 || (fv.registered && fd != fv.sender)) {
        fv_fail();
        goto done;
    }
    if (fv.disabled || len > FV_BYTES || fv.count == FV_CAPACITY) {
        /* No more enqueues. The native fallback datagrams follow the head
         * in the socket and the receiver drains all older entries first. */
        if (!fv.disabled) fv.stats[3]++;
        fv.disabled = 1;
        result = 0;
        goto done;
    }
    if (fv.phase == FV_IDLE) {
        /* Fixture only: neither socket can close or reconnect during a run. */
        if (!fv.registered) {
            if (!fv_pair(fd, &fv.src, &fv.dst)) {
                fv_fail();
                goto done;
            }
            fv.sender = fd;
            fv.registered = 1;
        }
        memcpy(fv.head.bytes, buf, len);
        fv.head.len = len;
        /* Publish WAIT_HEAD only after a successful, nonblocking datagram.
         * A concurrent native receive must take this mutex before seen. */
        if (send(fd, buf, len, MSG_DONTWAIT) != (ssize_t)len) {
            fv_fail();
            goto done;
        }
        fv.phase = FV_WAIT_HEAD;
        fv.stats[0]++;
    } else {
        struct fv_frame *frame = &fv.frames[(fv.first + fv.count) % FV_CAPACITY];
        memcpy(frame->bytes, buf, len);
        frame->len = len;
        fv.count++;
        fv.stats[1]++;
    }
    result = 1;
done:
    pthread_mutex_unlock(&fv_lock);
    return result;
}

/* Validate all segments before writing any. Compare for seen, scatter for pop. */
static int fv_transfer(struct msghdr *msg, const struct fv_frame *frame, int write)
{
    if (!msg || !msg->msg_iov || msg->msg_iovlen <= 0 || msg->msg_name ||
        msg->msg_control || (!write && (msg->msg_flags & (MSG_TRUNC | MSG_CTRUNC))))
        return 0;
    size_t left = frame->len;
    for (size_t i = 0; i < (size_t)msg->msg_iovlen && left; ++i) {
        struct iovec *v = &msg->msg_iov[i];
        if (!v->iov_base && v->iov_len) return 0;
        left -= v->iov_len < left ? v->iov_len : left;
    }
    if (left) return 0;
    size_t offset = 0;
    for (size_t i = 0; offset < frame->len; ++i) {
        struct iovec *v = &msg->msg_iov[i];
        size_t n = frame->len - offset;
        if (n > v->iov_len) n = v->iov_len;
        if (!n) continue;
        if (write) memcpy(v->iov_base, frame->bytes + offset, n);
        else if (memcmp(v->iov_base, frame->bytes + offset, n)) return 0;
        offset += n;
    }
    return 1;
}

void fv_udp_seen(int fd, struct msghdr *msg, size_t actual)
{
    pthread_mutex_lock(&fv_lock);
    if (fv.phase == FV_WAIT_HEAD) {
        uint16_t src, dst;
        if (fd == fv.sender || (fv.paired && fd != fv.receiver) ||
            (!fv.paired && (!fv_pair(fd, &src, &dst) || src != fv.dst || dst != fv.src)) ||
            actual != fv.head.len || !fv_transfer(msg, &fv.head, 0)) {
            fv_fail();
        } else {
            fv.receiver = fd;
            fv.paired = 1;
#ifdef FV_UNTIL_EMPTY
            fv.phase = FV_DRAIN;
#else
            fv.phase = fv.count ? FV_DRAIN : FV_IDLE;
#endif
        }
    } else if (fv.phase == FV_DRAIN || (fv.phase == FV_IDLE && fv.registered && !fv.disabled)) {
        fv_fail();
    }
    pthread_mutex_unlock(&fv_lock);
}

int fv_udp_pop(int fd, struct msghdr *msg)
{
    int result = 0;
    pthread_mutex_lock(&fv_lock);
#ifdef FV_UNTIL_EMPTY
    /* A successful HEV receive guarantees another nonblocking poll before
     * WAITIO. Only that poll may rearm the native wakeup. A producer racing
     * the final poll either fills this batch or sends a real head. */
    if (fv.phase == FV_DRAIN && !fv.count) {
        if (fd == fv.receiver) fv.phase = FV_IDLE;
        else fv_fail();
    }
#endif
    if (fv.phase == FV_DRAIN) {
        const struct fv_frame *frame = &fv.frames[fv.first];
        if (fd != fv.receiver || !fv_transfer(msg, frame, 1)) {
            fv_fail();
        } else {
            result = (int)frame->len;
            msg->msg_flags = 0;
            msg->msg_controllen = 0;
            msg->msg_namelen = 0;
            fv.first = (fv.first + 1) % FV_CAPACITY;
            fv.stats[2]++;
#ifdef FV_UNTIL_EMPTY
            --fv.count;
#else
            /* Last pop and transition are atomic. A concurrent new batch
             * needs its own real head before ANY subsequent pop succeeds. */
            if (!--fv.count) fv.phase = FV_IDLE;
#endif
        }
    }
    pthread_mutex_unlock(&fv_lock);
    return result;
}

unsigned long long fv_udp_stat(int n)
{
    pthread_mutex_lock(&fv_lock);
    unsigned long long value = n >= 0 && n < 4 ? fv.stats[n] : 0;
    pthread_mutex_unlock(&fv_lock);
    return value;
}
