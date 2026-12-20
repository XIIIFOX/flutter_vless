/* Exercise the native registry with independent readers and writers.
 * The Go race detector alone cannot check C frame ownership. */
#include <assert.h>
#include <poll.h>
#include <pthread.h>
#include <stdio.h>
#include "channel.c"

enum { WORKERS = 8, FRAMES = 4096 };
struct pair {
    int rx, tx;
    uint64_t reader, writer;
    pthread_t producer, consumer;
    unsigned id;
};

static const struct fv_udp_receiver_v1 *api;

static int loopback(struct sockaddr_in *address)
{
    int fd = socket(AF_INET, SOCK_DGRAM, IPPROTO_UDP);
    *address = (struct sockaddr_in) {
        .sin_len = sizeof(*address), .sin_family = AF_INET,
        .sin_addr.s_addr = htonl(INADDR_LOOPBACK)
    };
    assert(fd >= 0 && !bind(fd, (struct sockaddr *)address, sizeof(*address)));
    socklen_t len = sizeof(*address);
    assert(!getsockname(fd, (struct sockaddr *)address, &len));
    return fd;
}

static size_t payload(unsigned char *dst, unsigned id, unsigned seq)
{
    const size_t sizes[] = {1280, 1536, 1535, 12, 1290, 64};
    size_t size = sizes[seq % 6];
    memset(dst, seq ^ id, size);
    memcpy(dst, &seq, sizeof(seq));
    memcpy(dst + 4, &id, sizeof(id));
    return size;
}

static void *produce(void *arg)
{
    struct pair *p = arg;
    unsigned char data[FV_BYTES];
    for (unsigned seq = 0; seq < FRAMES; ++seq) {
        size_t n = payload(data, p->id, seq);
        assert(fv_ios_offer(p->writer, data, n) == 1);
        memset(data, 0, n);
    }
    return NULL;
}

static void *consume(void *arg)
{
    struct pair *p = arg;
    unsigned char data[FV_BYTES], want[FV_BYTES];
    struct pollfd read_fd = { .fd = p->rx, .events = POLLIN };
    for (unsigned seq = 0; seq < FRAMES; ) {
        struct iovec vec[] = {{data, 7}, {NULL, 0}, {data + 7, sizeof(data) - 7}};
        struct msghdr msg = { .msg_iov = vec, .msg_iovlen = 3 };
        int n = api->pop(p->reader, &msg);
        assert(n != -2);
        if (!n) {
            n = (int)recvmsg(p->rx, &msg, MSG_DONTWAIT);
            if (n < 0) assert(errno == EAGAIN);
            api->finish(p->reader, n < 0 ? NULL : &msg, n < 0 ? 0 : (size_t)n);
        }
        if (n < 0) {
            assert(poll(&read_fd, 1, 5000) == 1 && (read_fd.revents & POLLIN));
            continue;
        }
        assert((size_t)n == payload(want, p->id, seq) && memcmp(data, want, n) == 0);
        if (!(++seq % 131)) usleep(1000);
    }
    return NULL;
}

int main(void)
{
    api = flv_udp_receiver_v1();
    struct pair pairs[WORKERS] = {0};
    for (unsigned i = 0; i < WORKERS; ++i) {
        struct pair *p = pairs + i;
        p->id = i;
        struct sockaddr_in local, remote;
        p->tx = loopback(&local);
        p->rx = loopback(&remote);
        assert(!api->attach(p->rx)); /* must be connected */
        assert(!connect(p->rx, (struct sockaddr *)&local, sizeof(local)));
        p->reader = api->attach(p->rx);
        assert(p->reader && !api->attach(p->rx));
        p->writer = fv_tx_register(p->tx, ntohs(remote.sin_port));
        assert(p->writer && !fv_tx_register(p->tx, ntohs(remote.sin_port)));
        assert(!pthread_create(&p->producer, NULL, produce, p));
    }
    usleep(25000);
    for (unsigned i = 0; i < WORKERS; ++i)
        assert(!pthread_create(&pairs[i].consumer, NULL, consume, pairs + i));
    for (unsigned i = 0; i < WORKERS; ++i) {
        struct pair *p = pairs + i;
        assert(!pthread_join(p->producer, NULL));
        assert(!pthread_join(p->consumer, NULL));
        api->retire(p->reader);
        fv_tx_unregister(p->writer);
        close(p->rx);
        close(p->tx);
    }
    assert(!fv.in_use && !fv_udp_stat(FV_DISPOSED) && !fv_udp_stat(FV_ACTIVE));
    assert(!fv_udp_stat(FV_FALLBACK) && !fv_udp_stat(FV_SEND_ERRORS));
    assert(fv_udp_stat(FV_ENQUEUED) == fv_udp_stat(FV_POPPED));
    assert(fv_udp_stat(FV_HEADS) + fv_udp_stat(FV_POPPED) == WORKERS * FRAMES);
    assert(fv_udp_stat(FV_PEAK) <= FV_POOL && fv_ios.stats[PRESSURE_WAITS]);
    printf("PASS %u replies, peak %llu frames, %llu resumed waits\n", WORKERS * FRAMES,
           fv_udp_stat(FV_PEAK), fv_ios.stats[PRESSURE_RESUMED]);
}
