"""Count HEV reads per scheduler turn in a disposable, single-session probe."""
from pathlib import Path
import sys

from instrument import replace
from intel_history import require


def prepare(root):
    path = root/'src/hev-socks5-session-udp.c'
    code = path.read_text()
    if 'fv_read_bins' in code:
        raise ValueError('worker already instrumented')
    anchor = '#include "hev-socks5-session-udp.h"'
    code = replace(code, anchor, anchor + '''
#include <stdio.h>
/* One worker and one client per process. No reads on the control thread. */
static unsigned long long fv_read_bins[11], fv_turn, fv_blocked, fv_dropped;
''')
    anchor = '        if (res_f >= 0)'
    code = replace(code, anchor, '        fv_turn = 0;\n        if (res_f >= 0)')
    anchor = '        if (task_io_yielder (type, self))'
    code = replace(code, anchor, '''        if (fv_turn <= 10)
            fv_read_bins[fv_turn]++;
''' + anchor)
    anchor = '    res = hev_socks5_udp_recvmmsg (HEV_SOCKS5_UDP (self), msgv, num, 1);'
    code = replace(code, anchor, anchor + '''
    if (res > 0)
        fv_turn += res;''')
    anchor = '            hev_task_sleep (1);'
    code = replace(code, anchor, '            fv_blocked++;\n' + anchor)
    anchor = '        if (err == ERR_WOULDBLOCK)\n            continue;'
    code = replace(code, anchor, '''        if (err == ERR_WOULDBLOCK) {
            fv_dropped++;
            continue;
        }''')
    anchor = '    hev_free (msgv);'
    code = replace(code, anchor, anchor + r'''
    fprintf (stderr, "FV_HEV_TURNS=%llu,%llu", fv_blocked, fv_dropped);
    for (int j = 0; j <= 10; j++)
        fprintf (stderr, ",%llu", fv_read_bins[j]);
    fprintf (stderr, "\n");''')
    path.write_text(code)


def counters(log, candidate, total):
    text, = [s.split('=',1)[1] for s in log.splitlines() if s.startswith('FV_HEV_TURNS=')]
    blocked, dropped, *bins = map(int,text.split(','))
    require(len(bins)==11 and min(bins)>=0 and blocked>=dropped>=0, 'bad HEV histogram')
    require(bool(sum(bins[2:])) == candidate, 'unexpected HEV turn sizes')
    packets = sum(i*n for i,n in enumerate(bins))
    # One initial full-size boundary reply precedes the measured transfer.
    require(packets==total['received']+dropped+1, 'unreconciled HEV packets')
    return dict(blocked=blocked, dropped=dropped, packets=packets, turns=bins)


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
