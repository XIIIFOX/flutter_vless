"""Replay 16 HEV UDP queues offline, with real pbufs and stubbed I/O."""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from instrument import replace
from mtu_compact import CANDIDATE, HELPER, ORIGINAL


CASES = ('shallow', 'short', 'mixed', 'oom', 'copy_error', 'close')

# Separate processes give each arm a fresh HEV slice cache. Only the optional
# compaction allocation/copy can be faulted. The original packets always exist.
SOURCE = r'''
#include <assert.h>
#include <errno.h>
#include <malloc/malloc.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <lwip/udp.h>
#include <hev-task.h>
#include <hev-task-mutex.h>
#include <hev-socks5-udp.h>
#include "mem/slice/hev-memory-allocator-slice.h"

enum { STREAMS = 16, DEPTH = 513 };
static int mixed, oom, copy_error, attempts, copies, expected, verified;
static int stream, sequence;

static unsigned length(int i, int j)
{
    const unsigned sizes[] = {1, 1200, 1280, 3952, 4000, 4001, 7952, i % 2 ? 7952 : 7972};
    return mixed ? sizes[(i + j) % 8] : 1280;
}

static unsigned char pattern(int i, int j, unsigned k)
{
    if (k == 0) return (unsigned char)j;
    if (k == 1) return (unsigned char)(j >> 8);
    return (unsigned char)(i * 3 + j * 7 + k * 31);
}

/* HEV's real sender constructs these message vectors. Check each vector,
 * then return a successful partial send to exercise the unsent suffix. */
static int verify_batch(HevSocks5UDPMsg *msg, int count)
{
    assert(count > 0 && count <= 5);
    int sent = count == 5 && sequence % 7 == 0 ? 3 : count;
    for (int n = 0; n < sent; n++) {
        unsigned len = length(stream, sequence);
        assert(msg[n].len == len && msg[n].addr);
        const HevSocks5Addr *address = msg[n].addr;
        if (stream % 2) {
            assert(address->atype == HEV_SOCKS5_ADDR_TYPE_IPV6);
            assert(lwip_ntohs(address->ipv6.port) == 4000 + stream);
        } else {
            assert(address->atype == HEV_SOCKS5_ADDR_TYPE_IPV4);
            assert(lwip_ntohs(address->ipv4.port) == 4000 + stream);
        }
        for (unsigned k = 0; k < len; k++)
            assert(((unsigned char *)msg[n].buf)[k] == pattern(stream, sequence, k));
        sequence++;
        verified++;
    }
    return sent;
}

#if COMPACT
static struct pbuf *try_alloc(pbuf_layer layer, u16_t len, pbuf_type type)
{
    attempts++;
    if (oom) { errno = ENOMEM; return NULL; }
    struct pbuf *p = pbuf_alloc(layer, len, type);
    assert(p);
    return p;
}

static err_t try_copy(struct pbuf *to, const struct pbuf *from)
{
    if (copy_error) { errno = EIO; return ERR_MEM; }
    err_t status = pbuf_copy(to, from);
    assert(status == ERR_OK);
    copies++;
    return status;
}
#define pbuf_alloc try_alloc
#define pbuf_copy try_copy
#endif

#define hev_task_wakeup(task) ((void)0)
#define hev_task_mutex_lock(mutex) ((void)0)
#define hev_task_mutex_unlock(mutex) ((void)0)
#define udp_remove(pcb) ((void)0)
#define hev_socks5_udp_sendmmsg(self, msg, count) verify_batch(msg, count)
#include "under-test.c"
#undef pbuf_alloc
#undef pbuf_copy

static void enqueue(HevSocks5SessionUDP *s, int i, int j)
{
    const unsigned len = length(i, j);
    const unsigned headers = i % 2 ? 48 : 28;
    struct pbuf *p = pbuf_alloc(PBUF_RAW, 8000, PBUF_RAM);
    assert(p && len + headers <= 8000);
    p->len = p->tot_len = len + headers;
    assert(pbuf_remove_header(p, headers) == 0);
    p->if_idx = i + 1;
    p->flags = PBUF_FLAG_PUSH;
    for (unsigned k = 0; k < len; k++)
        ((unsigned char *)p->payload)[k] = pattern(i, j, k);
    int shared = mixed && j % 32 == 19;
    if (shared) pbuf_ref(p);
    int eligible = j >= 5 && j < DEPTH && len <= 4000 && !shared;
    expected += COMPACT && eligible;
    uintptr_t original = (uintptr_t)p;
    udp_recv_handler(s, s->pcb, p, NULL, 0);
    if (j == DEPTH) return; /* Original queue guard owns the rejected packet. */
    HevSocks5UDPFrame *tail = container_of(s->frame_list.tail, HevSocks5UDPFrame, node);
    struct pbuf *q = tail->data;
    assert(q->if_idx == i+1 && q->flags == PBUF_FLAG_PUSH && q->tot_len == len && q->len == len);
    assert(((uintptr_t)q != original) == (COMPACT && eligible && !oom && !copy_error));
    if (shared) { assert(q->ref == 2); pbuf_free(p); }
}

static size_t in_use(void)
{
    malloc_statistics_t stats;
    malloc_zone_statistics(NULL, &stats);
    return stats.size_in_use;
}

int main(int argc, char **argv)
{
    assert(argc == 2);
#if COMPACT
    /* Unsupported layouts must return unchanged before touching payload. */
    struct pbuf edge = {.ref = 1};
    assert(fv_compact_udp_packet(&edge) == &edge);
    edge.len = edge.tot_len = 2;
    edge.flags = PBUF_FLAG_IS_CUSTOM;
    assert(fv_compact_udp_packet(&edge) == &edge);
    edge.flags = 0;
    struct pbuf tail = {0};
    edge.next = &tail;
    assert(fv_compact_udp_packet(&edge) == &edge);
    edge.next = NULL;
    edge.len = 1;
    assert(fv_compact_udp_packet(&edge) == &edge);
    assert(!attempts);
#endif
    mixed = !strcmp(argv[1], "mixed");
    oom = !strcmp(argv[1], "oom");
    copy_error = !strcmp(argv[1], "copy_error");
    int close_early = !strcmp(argv[1], "close");
    int depth = !strcmp(argv[1], "shallow") ? 5 : DEPTH;
    HevMemoryAllocator *allocator = hev_memory_allocator_slice_new();
    assert(allocator);
    HevMemoryAllocator *old = hev_memory_allocator_set_default(allocator);
    assert(hev_socks5_tunnel_flutter_vless_max_mtu() == 8000);
    struct udp_pcb pcbs[STREAMS] = {0};
    HevSocks5SessionUDP *sessions[STREAMS];
    for (int i = 0; i < STREAMS; i++) {
        pcbs[i].local_ip.type = i % 2 ? IPADDR_TYPE_V6 : IPADDR_TYPE_V4;
        pcbs[i].local_port = 4000 + i;
        sessions[i] = hev_socks5_session_udp_new(&pcbs[i], NULL);
        assert(sessions[i]);
    }
    size_t before = in_use();
    for (int j = 0; j < depth + (depth == DEPTH); j++)
        for (int i = 0; i < STREAMS; i++)
            enqueue(sessions[i], i, j);
    fv_udp_queue_stats s = fv_udp_queue_snapshot();
    size_t full = in_use();
    assert(s.queued == STREAMS * depth && s.peak_per_session == depth);
    assert(s.queue_drops == (depth == DEPTH ? STREAMS : 0));
    assert(s.queued_bytes && s.queued_bytes == s.peak_queued_bytes && !s.byte_errors);
    assert(attempts == expected && copies == ((oom || copy_error) ? 0 : expected));
    assert(s.compact_attempts == (unsigned)attempts && s.compacted == (unsigned)copies);
    HevSocks5UDPMsg msg[5];
    for (stream = 0; stream < STREAMS; stream++) {
        HevSocks5SessionUDP *session = sessions[stream];
        sequence = 0;
        while (session->frames && !(close_early && sequence))
            assert(hev_socks5_session_udp_fwd_f(session, msg, 5) == 1);
        assert(sequence == (close_early ? 3 : depth));
        hev_object_unref(HEV_OBJECT(session));
    }
    s = fv_udp_queue_snapshot();
    assert(s.peak_sessions == STREAMS && !s.sessions && !s.queued && !s.queued_bytes);
    assert(s.forwarded == verified && s.discarded_on_close + s.forwarded == s.enqueued);
    assert(!s.alloc_drops && !s.byte_errors && !s.bridge_drops);
    size_t drained = in_use();
    hev_memory_allocator_set_default(old);
    hev_memory_allocator_unref(allocator);
    size_t released = in_use();
    printf("{\"sessions\":16,\"frames_each\":%d,\"peak_queued_bytes\":%llu,"
           "\"queued_bytes_after\":%llu,\"verified\":%d,\"discarded_on_close\":%llu,"
           "\"extra_packets_rejected\":%llu,\"attempts\":%d,\"copies\":%d,"
           "\"malloc_before\":%zu,\"malloc_full\":%zu,\"malloc_drained\":%zu,"
           "\"malloc_after_allocator_release\":%zu}\n", depth, (unsigned long long)s.peak_queued_bytes,
           (unsigned long long)s.queued_bytes, verified, (unsigned long long)s.discarded_on_close,
           (unsigned long long)s.queue_drops, attempts, copies, before, full, drained, released);
    return 0;
}
'''


def verify(root):
    code = (root/'src/hev-socks5-session-udp.c').read_text()
    original = replace(replace(code, HELPER, ''), CANDIDATE, ORIGINAL)
    include = ('src', 'src/misc', 'src/core/include', 'third-part/lwip/src/include',
               'third-part/lwip/src/ports/include', 'third-part/hev-task-system/include',
               'third-part/hev-task-system/src')
    flags = [f'-I{root/path}' for path in include]
    archive = root.parent/'slice/libhev-socks5-tunnel.a'
    cases = {case: {} for case in CASES}
    with tempfile.TemporaryDirectory() as tmp:
        test = Path(tmp)/'compact.c'
        binary = Path(tmp)/'compact'
        test.write_text(SOURCE)
        for arm, source in [('baseline', original), ('candidate', code)]:
            (Path(tmp)/'under-test.c').write_text(source)
            subprocess.run(['xcrun', 'clang', '-O2', '-Wall', '-Werror', *flags,
                            f'-DCOMPACT={int(arm == "candidate")}', test, archive, '-o', binary],
                           check=True)
            for name, row in cases.items():
                output = subprocess.check_output([binary, name], text=True, timeout=30)
                row[arm] = json.loads(output)
    for name, row in cases.items():
        a = row['baseline']['peak_queued_bytes']
        b = row['candidate']['peak_queued_bytes']
        if (b >= a if name in ('short', 'mixed', 'close') else b != a):
            raise ValueError(f'Unexpected queued allocation for {name}: {a} versus {b}')
        row['saved_bytes'] = a - b
        print(f'{name} queue bytes {a} -> {b}, verified {row["candidate"]["verified"]}')
    return dict(scope='Offline HEV queues at MTU 8000, no sockets. Allocator bytes, not RSS.', cases=cases)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = verify(args.source.resolve())
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + '\n')
