/* Compile using test_channel_xray.py. Use real local UDP sockets and the
 * generated macOS registry, never the default iOS translation unit. */
#include <pthread.h>
static int observed_wait(pthread_cond_t *, pthread_mutex_t *, const struct timespec *);
static int observed_signal(pthread_cond_t *);
#define pthread_cond_signal observed_signal
#define pthread_cond_timedwait_relative_np observed_wait
#define main shared_regressions
#include "base_channel_test.h"
#undef main
#undef pthread_cond_timedwait_relative_np
#undef pthread_cond_signal

_Static_assert(FV_POOL == 256 && FV_PER_PAIR == 128 && FV_BYTES == 1536, "pool or proof budget changed");
_Static_assert(sizeof(fv) == 467296, "registry must match the original macOS footprint");
_Static_assert(sizeof(fv.channels[0].native_len) / sizeof(unsigned short) == 128, "proof slots changed");
_Static_assert(sizeof(fv_pressure) <= 128, "pressure bookkeeping grew");
_Static_assert(FV_WAIT_NSTATS == 8, "update ProbeWaitMetrics in the Go bridge");
_Static_assert(FV_RELEASE == 32, "unexpected batch threshold");

/* Intercept only signals from the compiled registry, under fv_lock. */
static unsigned signals, signalled_depth;
static int observed_signal(pthread_cond_t *cond)
{
    assert(cond == &fv_pressure.available);
    ++signals;
    signalled_depth = fv.in_use;
    return pthread_cond_signal(cond);
}

static unsigned threshold(void)
{
    return atomic_load(&fv_mac_mode) == 4 ? 32 : 1;
}

/* The ordinary deadline and wakeup tests run the real Darwin call. For
 * deterministic interleavings we also stop one sender inside its wait:
 * wait on the same condition until the production signal, then defer
 * re-locking until the reader has finished the requested transitions.
 * The outer process timeout detects missing signals in these tests. */
enum wait_kind { DEADLINE, REAL_WAKE, CONTROLLED };
static enum wait_kind wait_kind;
static pthread_cond_t entered = PTHREAD_COND_INITIALIZER;
static pthread_cond_t released = PTHREAD_COND_INITIALIZER;
static int started, resume, return_timeout;

static int observed_wait(pthread_cond_t *cond, pthread_mutex_t *mu, const struct timespec *limit)
{
    assert(cond == &fv_pressure.available && mu == &fv_lock);
    assert(!limit->tv_sec && limit->tv_nsec == 2000000);
    assert(fv_pressure.waiting && fv.stats[FV_ACTIVE] == 1);
    assert(fv.in_use > FV_POOL - threshold() && fv.in_use <= FV_POOL);
    if (wait_kind != DEADLINE) {
        started = 1;
        assert(!pthread_cond_signal(&entered));
    }
    if (wait_kind != CONTROLLED)
        return pthread_cond_timedwait_relative_np(cond, mu, limit);
    assert(!pthread_cond_wait(cond, mu));
    while (!resume) assert(!pthread_cond_wait(&released, mu));
    return return_timeout ? ETIMEDOUT : 0;
}

static unsigned long long stat_at(unsigned n)
{
    unsigned long long stats[FV_WAIT_NSTATS];
    fv_queue_wait_snapshot(stats);
    return stats[n];
}

/* The first frame is native and is deliberately not charged to the queue. */
static void backlog(struct link *l, unsigned count)
{
    assert(submit(l, 1, SIZE) == 1);
    for (unsigned i = 0; i < count; ++i) assert(submit(l, 2 + i, SIZE) == 1);
}

static void drain_prefix(struct link *l, unsigned count)
{
    take(l, 1, SIZE, NATIVE);
    for (unsigned i = 0; i < count; ++i) take(l, 2 + i, SIZE, LOCAL);
}

static void single_pair(unsigned limit)
{
    struct link l;
    setup(&l, 1);
    backlog(&l, limit);
    assert(fv.in_use == limit && fv_udp_stat(FV_PEAK) == limit);
    assert(fv_udp_stat(FV_FALLBACK) == 0);
    /* Queue entry limit+1 and all further replies go through the socket.
     * Both must arrive behind the old prefix, including the native head. */
    unsigned long long previous = fv_queue_overflow();
    assert(submit(&l, limit + 2, SIZE) == 0);
    assert(submit(&l, limit + 3, SIZE) == 0);
    assert(fv_queue_overflow() == previous + 1);
    assert(fv.in_use == limit && fv_udp_stat(FV_FALLBACK) == 1);
    drain_prefix(&l, limit);
    take(&l, limit + 2, SIZE, NATIVE);
    take(&l, limit + 3, SIZE, NATIVE);
    assert(!fv.in_use && fv_udp_stat(FV_POPPED) == limit);
    retire(&l);
}

static void proof_limit(void)
{
    struct link l;
    bind_pair(&l, 3);
    attach(&l);
    for (unsigned i = 0; i < FV_PER_PAIR; ++i) assert(submit(&l, i, 16) == 1);
    unsigned long long previous = fv_queue_overflow();
    assert(!submit(&l, FV_PER_PAIR, 16));
    assert(fv_queue_overflow() == previous);
    for (unsigned i = 0; i <= FV_PER_PAIR; ++i) take(&l, i, 16, NATIVE);
    assert(!fv.in_use);
    retire(&l);
}

static void change_owners(void)
{
    struct link a, b;
    setup(&a, 2);
    backlog(&a, 192);
    setup(&b, 3);
    assert(fv_udp_stat(FV_ACTIVE) == 2 && fv.in_use == 192);
    /* >128 was legal before B arrived. Stop admitting but do not discard. */
    assert(!submit(&a, 194, SIZE));
    backlog(&b, 64);
    assert(fv.in_use == FV_POOL && !submit(&b, 66, SIZE));
    drain_prefix(&a, 192);
    take(&a, 194, SIZE, NATIVE);
    drain_prefix(&b, 64);
    take(&b, 66, SIZE, NATIVE);
    retire(&a);
    retire(&b);

    setup(&a, 4);
    setup(&b, 5);
    backlog(&a, FV_PER_PAIR);
    assert(!submit(&a, 130, SIZE)); /* half the pool is still free */
    backlog(&b, FV_PER_PAIR);
    drain_prefix(&a, FV_PER_PAIR);
    take(&a, 130, SIZE, NATIVE);
    retire(&a);
    /* B is now the sole pair. It may immediately take the freed slots. */
    for (unsigned i = 130; i <= FV_POOL + 1; ++i) assert(submit(&b, i, SIZE) == 1);
    drain_prefix(&b, FV_POOL);
    retire(&b);

    setup(&a, 6);
    backlog(&a, 160);
    setup(&b, 7);
    fv_tx_unregister(a.tx); /* A is unpaired, its queued prefix still exists. */
    assert(fv_udp_stat(FV_ACTIVE) == 1);
    backlog(&b, 96);
    assert(fv.in_use == FV_POOL && !submit(&b, 98, SIZE));
    drain_prefix(&b, 96);
    take(&b, 98, SIZE, NATIVE);
    drain_prefix(&a, 160);
    retire(&a);
    retire(&b);
    assert(!fv.in_use);
}

static void *finish_large_burst(void *ctx)
{
    struct closing *r = ctx;
    backlog(&r->l, 160);
    r->accepted = 160;
    atomic_store(&r->gate, 1);
    while (atomic_load(&r->gate) != 2) sched_yield();
    for (unsigned i = 162; i <= FV_POOL + 1; ++i) {
        unsigned char packet[SIZE];
        fill(packet, r->l.id, i, SIZE);
        int rc = fv_tx_push(r->l.tx, packet, SIZE);
        if (rc != 1) {
            assert(rc == (r->close_tx ? -1 : 0));
            break;
        }
        ++r->accepted;
    }
    return NULL;
}

static void close_large_queue(void)
{
    for (unsigned i = 0; i < 32; ++i) {
        struct closing r;
        pthread_t sender;
        setup(&r.l, i);
        r.close_tx = i & 1;
        atomic_init(&r.gate, 0);
        uint64_t before = fv_udp_stat(FV_DISPOSED);
        assert(!pthread_create(&sender, NULL, finish_large_burst, &r));
        while (!atomic_load(&r.gate)) sched_yield();
        atomic_store(&r.gate, 2);
        if (i & 2) sched_yield();
        if (r.close_tx) fv_tx_unregister(r.l.tx);
        else fv_rx_unregister(r.l.rx);
        assert(!pthread_join(sender, NULL));
        assert(r.accepted >= 160 && r.accepted <= FV_POOL);
        if (r.close_tx) {
            drain_prefix(&r.l, r.accepted);
            assert(fv_udp_stat(FV_DISPOSED) == before);
        } else {
            assert(fv_udp_stat(FV_DISPOSED) - before == r.accepted);
        }
        retire(&r.l);
        assert(!fv.in_use && !fv_udp_stat(FV_ACTIVE));
    }
}

struct pending {
    pthread_t thread;
    struct link *link;
    unsigned seq;
    int status;
};

static void *blocked_submit(void *ctx)
{
    struct pending *p = ctx;
    p->status = submit(p->link, p->seq, SIZE);
    return NULL;
}

static void begin_wait(struct pending *p, struct link *l, unsigned seq, enum wait_kind kind)
{
    p->link = l;
    p->seq = seq;
    wait_kind = kind;
    started = resume = 0;
    assert(!pthread_mutex_lock(&fv_lock));
    assert(!pthread_create(&p->thread, NULL, blocked_submit, p));
    while (!started) assert(!pthread_cond_wait(&entered, &fv_lock));
    if (kind == CONTROLLED) assert(fv_pressure.waiting == l->tx);
    assert(!pthread_mutex_unlock(&fv_lock));
}

static int finish_wait(struct pending *p)
{
    if (wait_kind == CONTROLLED) {
        assert(!pthread_mutex_lock(&fv_lock));
        resume = 1;
        assert(!pthread_cond_signal(&released));
        assert(!pthread_mutex_unlock(&fv_lock));
    }
    assert(!pthread_join(p->thread, NULL));
    assert(!fv_pressure.waiting);
    wait_kind = DEADLINE;
    return p->status;
}

static void take_local(struct link *l, unsigned start, unsigned end)
{
    for (unsigned i = start; i <= end; ++i) take(l, i, SIZE, LOCAL);
}

static void fill_queue(struct link *l)
{
    setup(l, 7);
    backlog(l, FV_POOL);
    take(l, 1, SIZE, NATIVE);
}

static void actual_wakeup(void)
{
    /* A delayed scheduler may legitimately let the timeout win. Check
     * delivery on all attempts, and require an actual wake and resume. */
    unsigned woken = 0;
    for (unsigned i = 0; i < 16; ++i) {
        struct link l;
        struct pending p;
        fill_queue(&l);
        unsigned long long before = stat_at(FV_RESUMED);
        unsigned long long expired = stat_at(FV_EXPIRED);
        begin_wait(&p, &l, 258, REAL_WAKE);
        take_local(&l, 2, 1 + threshold());
        int rc = finish_wait(&p);
        assert(rc == 0 || rc == 1);
        take_local(&l, 2 + threshold(), 257);
        take(&l, 258, SIZE, rc ? LOCAL : NATIVE);
        assert(stat_at(FV_RESUMED) == before + rc);
        woken += rc && expired == stat_at(FV_EXPIRED);
        retire(&l);
    }
    assert(woken);
    printf("real full-queue resumes=%u/16 ordered=16/16\n", woken);
}

static void expiry_with_room(void)
{
    struct link l;
    struct pending p;
    fill_queue(&l);
    unsigned long long expired = stat_at(FV_EXPIRED), ok = stat_at(FV_RESUMED);
    unsigned long long fallback = stat_at(FV_TIMEOUTS);
    return_timeout = 1;
    unsigned notified = signals;
    begin_wait(&p, &l, 258, CONTROLLED);
    take(&l, 2, SIZE, LOCAL);
    if (threshold() > 1) {
        /* Simulate expiry after one slot was freed, before a batch signal.
         * The released slot must still be usable without another wait. */
        assert(!pthread_mutex_lock(&fv_lock));
        assert(signals == notified);
        assert(!pthread_cond_signal(&fv_pressure.available));
        assert(!pthread_mutex_unlock(&fv_lock));
    }
    assert(finish_wait(&p) == 1);
    return_timeout = 0;
    assert(stat_at(FV_EXPIRED) == expired + 1);
    assert(stat_at(FV_RESUMED) == ok + 1);
    assert(stat_at(FV_TIMEOUTS) == fallback);
    take_local(&l, 3, 258);
    retire(&l);
}

static void hysteresis(void)
{
    const unsigned slots = threshold();
    for (int drain = 0; drain < 2; ++drain) {
        struct link l;
        struct pending p;
        fill_queue(&l);
        unsigned long long before = stat_at(FV_WAITS), over = fv_queue_overflow();
        unsigned notified = signals;
        begin_wait(&p, &l, 258, CONTROLLED);
        take_local(&l, 2, slots);
        assert(signals == notified);
        take(&l, 1 + slots, SIZE, LOCAL);
        assert(signals == notified + 1 && signalled_depth == FV_POOL - slots);
        assert(finish_wait(&p) == 1 && fv.in_use == FV_POOL - slots + 1);
        for (unsigned i = 259; i <= 257 + slots; ++i) assert(submit(&l, i, SIZE) == 1);
        assert(fv.in_use == FV_POOL);
        assert(fv_queue_overflow() == over && stat_at(FV_WAITS) == before + 1);
        if (!drain) {
            /* A second saturation in the same episode does not wait. */
            assert(!submit(&l, 258 + slots, SIZE));
            assert(fv_queue_overflow() == over + 1 && stat_at(FV_WAITS) == before + 1);
            take_local(&l, 2 + slots, 257 + slots);
            take(&l, 258 + slots, SIZE, NATIVE);
        } else {
            take_local(&l, 2 + slots, 129 + slots);
            assert(fv.in_use == FV_PER_PAIR);
            for (unsigned i = 258 + slots; i <= 385 + slots; ++i) assert(submit(&l, i, SIZE) == 1);
            begin_wait(&p, &l, 386 + slots, CONTROLLED);
            take_local(&l, 130 + slots, 385 + slots);
            rearm(&l);
            /* HEV went idle before TX reacquired the lock. A local
             * enqueue here would leave it asleep indefinitely. */
            assert(finish_wait(&p) == 1);
            assert(stat_at(FV_WAITS) == before + 2 && fv_queue_overflow() == over);
            assert(submit(&l, 387 + slots, SIZE) == 1);
            take(&l, 386 + slots, SIZE, NATIVE);
            take(&l, 387 + slots, SIZE, LOCAL);
        }
        retire(&l);
    }
}

static void cancellation(void)
{
    enum { SPURIOUS, SECOND_PAIR, CLOSE_TX, CLOSE_RX, REUSE };
    for (int action = SPURIOUS; action <= REUSE; ++action) {
        struct link a, b;
        struct pending p;
        fill_queue(&a);
        unsigned long long before = stat_at(FV_CANCELLED), over = fv_queue_overflow();
        uint64_t disposed = fv_udp_stat(FV_DISPOSED);
        begin_wait(&p, &a, 258, CONTROLLED);
        if (action == SPURIOUS) {
            assert(!pthread_mutex_lock(&fv_lock));
            assert(!pthread_cond_signal(&fv_pressure.available));
            assert(!pthread_mutex_unlock(&fv_lock));
        } else if (action == SECOND_PAIR) {
            setup(&b, 8);
            take(&a, 2, SIZE, LOCAL); /* One slot free but A now exceeds 128. */
        } else if (action == CLOSE_TX) {
            fv_tx_unregister(a.tx);
        } else {
            fv_rx_unregister(a.rx);
            if (action == REUSE) {
                uint64_t tx = a.tx, rx = a.rx;
                fv_tx_unregister(a.tx);
                attach(&a);
                assert(tx != a.tx && rx != a.rx);
                assert(submit(&a, 300, SIZE) == 1);
            }
        }
        assert(finish_wait(&p) == (action >= CLOSE_TX ? -1 : 0));
        assert(stat_at(FV_CANCELLED) == before + 1);
        assert(fv_queue_overflow() == over + (action < CLOSE_TX));
        if (action <= CLOSE_TX) {
            take_local(&a, action == SECOND_PAIR ? 3 : 2, 257);
            if (action < CLOSE_TX) take(&a, 258, SIZE, NATIVE);
            assert(fv_udp_stat(FV_DISPOSED) == disposed);
        } else {
            assert(fv_udp_stat(FV_DISPOSED) == disposed + FV_POOL);
            if (action == REUSE) {
                take(&a, 300, SIZE, NATIVE);
                rearm(&a); /* no late native or enqueued data */
            }
        }
        if (action == SECOND_PAIR) retire(&b);
        retire(&a);
    }
}

static void between_attempts(void)
{
    /* The Go close mutex is released only on result 2. Simulate mutation
     * before the second cgo call, including an RX-only close. */
    for (int action = 0; action < 3; ++action) {
        struct link l;
        unsigned char packet[SIZE];
        fill_queue(&l);
        fill(packet, l.id, 258, SIZE);
        uint64_t token = l.tx;
        unsigned long long before = stat_at(FV_WAITS);
        unsigned long long retried = stat_at(FV_RETRIES);
        assert(fv_tx_offer(token, packet, SIZE, 0) == 2);
        assert(stat_at(FV_RETRIES) == retried + 1);
        if (action == 0) {
            take_local(&l, 2, threshold() + 1);
            assert(fv_tx_offer(token, packet, SIZE, 1) == 1);
            take_local(&l, 2 + threshold(), 258);
        } else {
            fv_rx_unregister(l.rx);
            if (action == 2) {
                fv_tx_unregister(l.tx);
                attach(&l);
            }
            assert(fv_tx_offer(token, packet, SIZE, 1) == -1);
        }
        assert(stat_at(FV_WAITS) == before);
        retire(&l);
    }
}

static void partial_batch(void)
{
    /* A pop can race the transition between the two Go calls. With 31
     * slots already free, admit on the real deadline if no more arrive. */
    struct link l;
    unsigned char packet[SIZE];
    fill_queue(&l);
    fill(packet, l.id, 258, SIZE);
    unsigned long long before = stat_at(FV_WAITS), ok = stat_at(FV_RESUMED);
    unsigned long long expired = stat_at(FV_EXPIRED), over = fv_queue_overflow();
    assert(fv_tx_offer(l.tx, packet, SIZE, 0) == 2);
    take_local(&l, 2, 32);
    assert(fv_tx_offer(l.tx, packet, SIZE, 1) == 1);
    assert(stat_at(FV_WAITS) == before + 1 && stat_at(FV_EXPIRED) == expired + 1);
    assert(stat_at(FV_RESUMED) == ok + 1 && fv_queue_overflow() == over);
    take_local(&l, 33, 258);
    retire(&l);
}

static void invalid_receiver(void)
{
    /* Invalid iov prevents a pop, so there is no capacity signal. The
     * fallback itself must notify, and earlier payloads still drain first. */
    struct link l;
    struct pending p;
    fill_queue(&l);
    unsigned long long before = stat_at(FV_CANCELLED), over = fv_queue_overflow();
    unsigned notified = signals;
    begin_wait(&p, &l, 258, CONTROLLED);
    assert(fv_rx_pop(l.rx, NULL) == -2);
    assert(signals == notified + 1 && signalled_depth == FV_POOL);
    assert(finish_wait(&p) == 0);
    assert(stat_at(FV_CANCELLED) == before + 1 && fv_queue_overflow() == over);
    take_local(&l, 2, 257);
    take(&l, 258, SIZE, NATIVE);
    retire(&l);
}

#ifdef GO_LOCK_TEST
/* Go drives the actual TX shim. Reuse the C fixture's authenticated
 * loopback receiver and its byte-for-byte assertions. In a controlled
 * test only the production notify may release the sender. */
static struct link go_link;
int go_bind(int controlled)
{
    memset(&go_link, 0, sizeof(go_link));
    bind_pair(&go_link, 7);
    go_link.rx = fv_rx_register(go_link.b);
    assert(go_link.rx);
    wait_kind = controlled ? CONTROLLED : DEADLINE;
    started = 0;
    resume = 1;
    return go_link.a;
}

void go_wait(void)
{
    assert(!pthread_mutex_lock(&fv_lock));
    while (!started) assert(!pthread_cond_wait(&entered, &fv_lock));
    assert(fv_pressure.waiting);
    assert(!pthread_mutex_unlock(&fv_lock));
}

void go_take(unsigned seq, int mode)
{
    take(&go_link, seq, 8, mode);
    if (!seq) rearm(&go_link);
}

void go_retire(void)
{
    retire(&go_link);
    assert(!fv.in_use && !fv_udp_stat(FV_ACTIVE));
}
#else
int main(int argc, char **argv)
{
    assert(argc == 2 && strlen(argv[1]) == 1);
    const int mode = argv[1][0] - '0';
    assert(mode >= 0 && mode <= 4);
    fv_mac_channels_enable(mode);
    printf("macOS mode=%d registry=%zu B pool=%d proof=%d\n", mode, sizeof(fv), FV_POOL, FV_PER_PAIR);
    if (!mode) {
        struct link l;
        bind_pair(&l, 1);
        assert(!fv_rx_register(l.b) && !fv_tx_register(l.a));
        close(l.a);
        close(l.b);
        return 0;
    }
    single_pair(mode >= 2 ? FV_POOL : FV_PER_PAIR);
    if (mode >= 3) {
        assert(stat_at(FV_WAITS) == 1 && stat_at(FV_TIMEOUTS) == 1 && stat_at(FV_EXPIRED) == 1);
        assert(stat_at(FV_WAIT_NS) == stat_at(FV_MAX_NS));
        assert(stat_at(FV_WAIT_NS) >= 1000000 && stat_at(FV_WAIT_NS) < 1000000000);
        printf("no-reader wait_ns=%llu additional storage=%zu B\n",
               stat_at(FV_WAIT_NS), sizeof(fv_pressure));
    }
    proof_limit();
    if (mode >= 2) {
        change_owners();
        close_large_queue();
    }
    assert(stat_at(FV_WAITS) == (mode >= 3));
    if (mode >= 3) {
        actual_wakeup();
        expiry_with_room();
        hysteresis();
        cancellation();
        between_attempts();
        if (mode == 4) {
            partial_batch();
            invalid_receiver();
        }
    }
    unsigned long long before = stat_at(FV_WAITS);
    assert(!shared_regressions());
    assert(before == stat_at(FV_WAITS));
    assert(before == stat_at(FV_RESUMED) + stat_at(FV_TIMEOUTS) + stat_at(FV_CANCELLED));
    assert(stat_at(FV_WAIT_NS) >= stat_at(FV_MAX_NS));
    if (mode < 3) {
        for (unsigned i = 0; i < FV_WAIT_NSTATS; ++i) assert(!stat_at(i));
    }
    return 0;
}
#endif
