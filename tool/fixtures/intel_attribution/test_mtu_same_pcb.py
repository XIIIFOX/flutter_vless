"""Replay ENOBUFS and an ACK on the *same* PCB using HEV tasks and lwIP.

Run after mtu_batch.py and rebuild_hev. Compile both treatments in a temporary
directory. The supplied HEV checkout and static archive stay untouched.
"""
import argparse
import json
from pathlib import Path
import subprocess
import tempfile

from instrument import replace


def guarded_sources(tunnel, lwip):
    """Proposed experiment. Hold only this session's output during an unsent suffix."""
    anchor = 'static struct fv_batch batch;'
    tunnel = replace(tunnel, anchor, anchor + '''

/* Accessed only under the lwIP mutex. The blocked task owns the session.
 * A TCP reset clears owner->pcb, so a newly reused address cannot match. */
static HevSocks5SessionTCP *fv_waiting;

int
fv_pending_output (const struct tcp_pcb *pcb, int retry)
{
    if (!fv_waiting || fv_waiting->pcb != pcb)
        return 0;
    if (retry)
        batch.resume_output = 1;
    return 1;
}''')
    anchor = '        batch.waits++;'
    tunnel = replace(tunnel, anchor, anchor + '''
        if (owner && batch.count)
            fv_waiting = self;''')
    anchor = '        hev_task_mutex_lock (self->mutex);'
    tunnel = replace(tunnel, anchor, anchor + '''
        if (owner)
            fv_waiting = NULL;''')
    anchor = '#include "lwip/priv/tcp_priv.h"'
    lwip = replace(lwip, anchor, anchor + '''
extern int fv_pending_output(const struct tcp_pcb *pcb, int retry);''')
    anchor = '  LWIP_ASSERT("tcp_output: invalid pcb", pcb != NULL);'
    lwip = replace(lwip, anchor, anchor + '''
  /* A pure ACK can still pass. Revisit new unsent data after draining. */
  if (pcb->unsent && fv_pending_output(pcb, 1)) return ERR_WOULDBLOCK;''')
    for function in ('tcp_rexmit_rto_prepare', 'tcp_rexmit'):
        anchor = f'  LWIP_ASSERT("{function}: invalid pcb", pcb != NULL);'
        lwip = replace(lwip, anchor, anchor + '''
  /* As for a busy netif pbuf, leave the original queues intact. */
  if (fv_pending_output(pcb, 0)) return ERR_VAL;''')
    return tunnel, lwip


def verify(root):
    tunnel = (root/'src/hev-socks5-tunnel.c').read_text()
    lwip = (root/'third-part/lwip/src/core/tcp_out.c').read_text()
    include = ('src', 'src/misc', 'src/core/include', 'third-part/lwip/src/include',
               'third-part/lwip/src/ports/include', 'third-part/hev-task-system/include')
    flags = [f'-I{root/path}' for path in include]
    archive = root.parent/'slice/libhev-socks5-tunnel.a'
    cases = {}
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        binary = folder/'replay'
        for name, pair in [('original', (tunnel, lwip)), ('guarded', guarded_sources(tunnel, lwip))]:
            (folder/'hev-socks5-tunnel.c').write_text(pair[0])
            (folder/'tcp_out.c').write_text(pair[1])
            subprocess.run(['xcrun', 'clang', '-O2', '-Wall', '-Werror', '-I', folder, *flags,
                            Path(__file__).with_suffix('.c'), folder/'tcp_out.c', archive, '-lresolv',
                            '-o', binary], check=True)
            for event in ('ack', 'window', 'rto'):
                row = json.loads(subprocess.check_output([binary, event], timeout=10, text=True))
                cases.setdefault(event, {})[name] = row
                original = [1, 2, 3, 3, 4] if event == 'rto' else [1, 2, 5, 3, 4]
                expected = [1, 2, 3, 4] if event == 'rto' else [1, 2, 3, 4, 5]
                if (row['order'] != (expected if name == 'guarded' else original)
                        or row['direct'] != int(name == 'original')
                        or row['nrtx'] != int(name == 'original' and event == 'rto')):
                    raise ValueError(f'Unexpected {name} {event}: {row}')
                print(name, event, row['order'], 'retransmits', row['nrtx'])
    return cases


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    result = verify(args.source.resolve())
    if args.output:
        args.output.write_text(json.dumps(result, indent=2) + '\n')
