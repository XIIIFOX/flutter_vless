"""Instrument UDP queues in a disposable HEV tree for the Intel MTU fixture."""
from pathlib import Path
import sys

from instrument import replace


HEADER = '''
/* Per-process test counters. Bytes refer to live queue and batch allocations.
 * The slice cache, task stacks and other process allocations are separate. */
typedef struct {
    uint64_t sessions, peak_sessions;
    uint64_t queued, peak_queued, peak_per_session;
    uint64_t queue_drops, bridge_drops, alloc_drops;
    uint64_t enqueued, forwarded, discarded_on_close;
    uint64_t queued_bytes, peak_queued_bytes;
    uint64_t batch_bytes, peak_batch_bytes, byte_errors;
    uint64_t compact_attempts, compacted;
} fv_udp_queue_stats;

fv_udp_queue_stats fv_udp_queue_snapshot (void);
'''

# HEV returns an interior pointer. Recover the actual malloc base in the
# allocator's own translation unit, only for the expected slice allocator.
ALLOCATOR = '''
#include <malloc/malloc.h>

size_t
fv_udp_allocation_size (const void *ptr)
{
    if (hev_memory_allocator_default ()->alloc != _hev_memory_allocator_alloc)
        return 0;
    return malloc_size ((const HevMemorySlice *)ptr - 1);
}
'''

COUNTERS = '''
#include "hev-main.h"
#include <pthread.h>

#if !MEM_CUSTOM_ALLOCATOR || (LWIP_STATS && MEM_STATS)
#error "Expected r2 pbuf allocations with no statistics prefix"
#endif

extern size_t fv_udp_allocation_size (const void *ptr);
static pthread_mutex_t fv_lock = PTHREAD_MUTEX_INITIALIZER;
static fv_udp_queue_stats fv;

fv_udp_queue_stats
fv_udp_queue_snapshot (void)
{
    pthread_mutex_lock (&fv_lock);
    fv_udp_queue_stats result = fv;
    pthread_mutex_unlock (&fv_lock);
    return result;
}

/* Never hold the diagnostic lock across an allocator call, yield or I/O. */
static void
fv_count (uint64_t *counter)
{
    pthread_mutex_lock (&fv_lock);
    ++*counter;
    pthread_mutex_unlock (&fv_lock);
}

static void
fv_track (uint64_t *live, uint64_t *peak, uint64_t bytes, int add)
{
    if (add) {
        *live += bytes;
        if (*live > *peak)
            *peak = *live;
    } else {
        *live -= bytes;
    }
}

static void
fv_session (int add)
{
    pthread_mutex_lock (&fv_lock);
    fv_track (&fv.sessions, &fv.peak_sessions, 1, add);
    pthread_mutex_unlock (&fv_lock);
}

static void
fv_batch (const void *msgv, int add)
{
    size_t bytes = fv_udp_allocation_size (msgv);
    pthread_mutex_lock (&fv_lock);
    if (!bytes) fv.byte_errors++;
    fv_track (&fv.batch_bytes, &fv.peak_batch_bytes, bytes, add);
    pthread_mutex_unlock (&fv_lock);
}

/* A queue entry owns the frame and the complete unfragmented PBUF_RAM
 * allocation, even for short datagrams. Flag unexpected pbuf types. */
static void
fv_frame (HevSocks5UDPFrame *frame, unsigned depth, uint64_t *event)
{
    size_t node = fv_udp_allocation_size (frame);
    size_t payload = 0;
    struct pbuf *p = frame->data;
    if (!p->next && pbuf_match_allocsrc (p, PBUF_TYPE_ALLOC_SRC_MASK_STD_HEAP))
        payload = fv_udp_allocation_size (p);
    int add = event == &fv.enqueued;
    pthread_mutex_lock (&fv_lock);
    ++*event;
    if (!node || !payload) fv.byte_errors++;
    fv_track (&fv.queued, &fv.peak_queued, 1, add);
    fv_track (&fv.queued_bytes, &fv.peak_queued_bytes, node + payload, add);
    if (depth > fv.peak_per_session) fv.peak_per_session = depth;
    pthread_mutex_unlock (&fv_lock);
}
'''


def instrument(udp):
    if 'fv_udp_queue_snapshot' in udp:
        raise ValueError('UDP queue counters already installed')

    def after(anchor, extra):
        nonlocal udp
        udp = replace(udp, anchor, anchor + '\n' + extra)

    def before(anchor, extra):
        nonlocal udp
        udp = replace(udp, anchor, extra + '\n' + anchor)

    before('static int\ntask_io_yielder (HevTaskYieldType type, void *data)', COUNTERS)
    after('    self->data.self = self;', '    fv_session (1);')
    before('    HEV_SOCKS5_CLIENT_UDP_TYPE->destruct (base);', '    fv_session (0);')
    after('    if (self->frames > UDP_POOL_SIZE) {', '        fv_count (&fv.queue_drops);')
    after('    if (!frame) {', '        fv_count (&fv.alloc_drops);')
    after('    hev_list_add_tail (&self->frame_list, &frame->node);',
          '    fv_frame (frame, self->frames, &fv.enqueued);')
    after('        hev_list_del (&self->frame_list, node);',
          '        fv_frame (frame, 0, &fv.forwarded);')
    before('        pbuf_free (frame->data);',
           '        fv_frame (frame, 0, &fv.discarded_on_close);')
    before('    buf = (char *)(msgv + num);', '    fv_batch (msgv, 1);')
    before('    hev_free (msgv);', '    fv_batch (msgv, 0);')
    return replace(udp, '        if (err == ERR_WOULDBLOCK)\n            continue;',
                   '''        if (err == ERR_WOULDBLOCK) {
            fv_count (&fv.bridge_drops);
            continue;
        }''')


def prepare(root):
    header = root / 'src/hev-main.h'
    session = root / 'src/hev-socks5-session-udp.c'
    allocator = root / 'third-part/hev-task-system/src/mem/slice/hev-memory-allocator-slice.c'
    options = root / 'third-part/lwip/src/ports/include/lwipopts.h'
    if ['#define', 'MEM_CUSTOM_MALLOC', 'hev_malloc'] not in [
            line.split() for line in options.read_text().splitlines()]:
        raise ValueError('Expected the HEV allocator for lwIP')
    code = instrument(session.read_text())
    cap = 'unsigned int hev_socks5_tunnel_flutter_vless_max_mtu (void);'
    api = replace(header.read_text(), cap, cap + '\n' + HEADER)
    if '#include <stdint.h>' not in api:
        api = replace(api, '#include <stddef.h>', '#include <stddef.h>\n#include <stdint.h>')
    impl = allocator.read_text()
    if 'return slice + 1;' not in impl or 'fv_udp_allocation_size' in impl:
        raise ValueError('Unexpected HEV slice allocator')
    allocator.write_text(impl + ALLOCATOR)
    header.write_text(api)
    session.write_text(code)


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
