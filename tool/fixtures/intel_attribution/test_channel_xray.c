/* Compile using test_channel_xray.py. Use real local UDP sockets and the
 * generated macOS registry, never the default iOS translation unit. */
#define main shared_regressions
#include "base_channel_test.h"
#undef main

_Static_assert(FV_POOL == 256 && FV_PER_PAIR == 128 && FV_BYTES == 1536, "pool or proof budget changed");
_Static_assert(sizeof(fv) == 467296, "registry must match the original macOS footprint");
_Static_assert(sizeof(fv.channels[0].native_len) / sizeof(unsigned short) == 128, "proof slots changed");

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

int main(int argc, char **argv)
{
    assert(argc == 2 && strlen(argv[1]) == 1);
    const int mode = argv[1][0] - '0';
    assert(mode >= 0 && mode <= 2);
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
    single_pair(mode == 2 ? FV_POOL : FV_PER_PAIR);
    proof_limit();
    if (mode == 2) {
        change_owners();
        close_large_queue();
    }
    return shared_regressions();
}
