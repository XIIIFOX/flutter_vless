"""Exercise the prepared HEV queues in memory, without a tunnel or sockets."""
from pathlib import Path
import subprocess
import sys
import tempfile

from mtu_queue import instrument


# Compile the actual queue code with a successful send stub and no scheduler.
# The same HEV archive provides the slice allocator, session classes and pbufs.
SOURCE = r'''
#include <assert.h>
#include <stdio.h>
#include <lwip/udp.h>
#include <hev-task.h>
#include <hev-task-mutex.h>
#include <hev-socks5-udp.h>
#include "mem/slice/hev-memory-allocator-slice.h"

#define hev_task_wakeup(task) ((void)0)
#define hev_task_mutex_lock(mutex) ((void)0)
#define hev_task_mutex_unlock(mutex) ((void)0)
#define udp_remove(pcb) ((void)0)
#define hev_socks5_udp_sendmmsg(self, msg, count) (count)
#include "hev-socks5-session-udp.c"

static void enqueue(HevSocks5SessionUDP *s, unsigned mtu)
{
    struct pbuf *p = pbuf_alloc(PBUF_RAW, mtu, PBUF_RAM);
    assert(p);
    /* Match a short datagram carried in an MTU-sized backing allocation. */
    p->len = p->tot_len = 1200;
    udp_recv_handler(s, s->pcb, p, NULL, 0);
}

int main(void)
{
    HevMemoryAllocator *allocator = hev_memory_allocator_slice_new();
    assert(allocator);
    HevMemoryAllocator *old = hev_memory_allocator_set_default(allocator);
    struct udp_pcb pcbs[2] = {0};
    HevSocks5SessionUDP *a = hev_socks5_session_udp_new(&pcbs[0], NULL);
    HevSocks5SessionUDP *b = hev_socks5_session_udp_new(&pcbs[1], NULL);
    assert(a && b && fv_udp_queue_snapshot().sessions == 2);
    unsigned mtu = hev_socks5_tunnel_flutter_vless_max_mtu();
    assert(mtu == 4000 || mtu == 8000);
    for (int i = 0; i < 514; i++) enqueue(a, mtu);
    enqueue(b, mtu);
    fv_udp_queue_stats s = fv_udp_queue_snapshot();
    assert(s.queued == 514 && s.peak_per_session == 513 && s.queue_drops == 1);
    assert(s.queued_bytes >= s.queued * mtu && !s.byte_errors);
    HevSocks5UDPMsg *msg = hev_malloc(5 * (sizeof(*msg) + UDP_SOCKS5_RECV_BUF_SIZE));
    assert(msg);
    fv_batch(msg, 1);
    assert(hev_socks5_session_udp_fwd_f(a, msg, 5) == 1);
    s = fv_udp_queue_snapshot();
    assert(s.forwarded == 5 && s.queued == 509 && s.queued_bytes < s.peak_queued_bytes);
    assert(s.batch_bytes >= 5 * UDP_SOCKS5_RECV_BUF_SIZE);
    fv_batch(msg, 0);
    hev_free(msg);
    hev_object_unref(HEV_OBJECT(a));
    assert(fv_udp_queue_snapshot().queued == 1);
    hev_object_unref(HEV_OBJECT(b));
    s = fv_udp_queue_snapshot();
    assert(!s.sessions && !s.queued && !s.queued_bytes && !s.batch_bytes);
    assert(s.peak_sessions == 2 && s.peak_queued == 514 && s.peak_batch_bytes);
    assert(s.enqueued == 514 && s.discarded_on_close == 509);
    assert(!s.alloc_drops && !s.bridge_drops && !s.byte_errors);
    printf("Offline MTU %u, 514 queued across two sessions, peak %llu bytes, one pool drop, fully drained\n",
           mtu, (unsigned long long)s.peak_queued_bytes);
    hev_memory_allocator_set_default(old);
    hev_memory_allocator_unref(allocator);
    return 0;
}
'''


def verify(root):
    session = (root/'src/hev-socks5-session-udp.c').read_text()
    try:
        instrument(session)
    except ValueError as error:
        if 'already installed' not in str(error):
            raise
    else:
        raise ValueError('Expected an instrumented UDP session')
    include = ('src', 'src/misc', 'src/core/include', 'third-part/lwip/src/include',
               'third-part/lwip/src/ports/include', 'third-part/hev-task-system/include',
               'third-part/hev-task-system/src')
    flags = [f'-I{root/path}' for path in include]
    archive = root.parent/'slice/libhev-socks5-tunnel.a'
    with tempfile.TemporaryDirectory() as tmp:
        test = Path(tmp)/'queue.c'
        binary = Path(tmp)/'queue'
        test.write_text(SOURCE)
        subprocess.run(['xcrun', 'clang', '-O2', '-Wall', '-Werror', *flags, test, archive,
                        '-o', binary], check=True)
        subprocess.run([binary], check=True, timeout=10)


if __name__ == '__main__':
    verify(Path(sys.argv[1]).resolve())
