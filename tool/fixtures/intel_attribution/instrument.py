"""Insert diagnostics in a disposable, single-flow r2 tree only."""
from pathlib import Path
import shutil
import sys


def replace(text, target, new):
    if text.count(target) != 1:
        raise ValueError(f'Unexpected source, missing or ambiguous anchor {target!r}')
    return text.replace(target, new)


def pace(swift):
    clock = Path(__file__).with_name('pacing.swift').read_text()
    anchor = 'private final class OriginTiming: @unchecked Sendable {'
    swift = replace(swift, anchor, clock+'\n'+anchor+"""
    // Written only by the sender. Read only after serverDone.wait succeeds.
    var deadlines = OriginDeadlines()""")
    swift = replace(swift, """                if wait > 0 { Thread.sleep(forTimeInterval: wait) }
                let payloadStartedAt = ProcessInfo.processInfo.systemUptime""",
                    """                if wait > 0 { originTiming.deadlines.wait(until: scheduledAt) }
                let payloadStartedAt = ProcessInfo.processInfo.systemUptime
                if wait > 0 {
                    originTiming.deadlines.record(index: index, deadline: scheduledAt, resumed: payloadStartedAt)
                }""")
    anchor = '        let originFirstGenerated = originTiming.firstGeneration()'
    return replace(swift, anchor, anchor+'\n        row["origin_timer"] = originTiming.deadlines.receipt')


def instrument(root, swift):
    path = root/'src/hev-socks5-session-tcp.c'
    header = root/'src/hev-main.h'
    code = path.read_text()
    code = replace(code, '#include "hev-socks5-session-tcp.h"',
                   '#include "hev-socks5-session-tcp.h"\n#include "fv-stage.h"')
    code = replace(code, '    iovc = hev_ring_buffer_writing (self->buffer, iov);',
                   '''    fv_now.enter = fv_clock();
    iovc = hev_ring_buffer_writing (self->buffer, iov);
    if (!iovc && !fv_now.full) fv_now.full = fv_clock();''')
    code = replace(code, '        ssize_t s = readv (', '''        fv_now.before_read = fv_clock();
        ssize_t s = readv (''')
    code = replace(code, '            hev_ring_buffer_write_finish (self->buffer, s);',
                   '''            fv_now.after_read = fv_clock();
            fv_now.end += s;
            hev_ring_buffer_write_finish (self->buffer, s);''')
    i = code.index('        fv_now.before_read =')
    j = code.index('    hev_task_mutex_lock (self->mutex);', i)
    mid = replace(code[i:j], '                res = 0;', '''                { fv_now.empty = fv_clock(); res = 0; }''')
    code = code[:i]+mid+code[j:]
    code = replace(code, '    if (!self->pcb || (err != ERR_OK))',
                   '''    if (fv_now.end > fv_now.offset) fv_record(err);
    if (!self->pcb || (err != ERR_OK))''')
    code = replace(code, '    hev_ring_buffer_read_release (self->buffer, len);',
                   '''    fv_now.last_ack = fv_clock();
    fv_now.acknowledged += len;
    hev_ring_buffer_read_release (self->buffer, len);''')
    code = replace(code, '    for (;;) {\n        HevTaskYieldType type;',
                   '    fv_start();\n    for (;;) {\n        HevTaskYieldType type;')
    i = code.index('\n}',code.index('    while (self->pcb) {',code.index('    fv_start();')))
    code = code[:i]+'\n    fv_finish();'+code[i:]
    anchor = 'unsigned int hev_socks5_tunnel_flutter_vless_max_mtu (void);'
    h = replace(header.read_text(), anchor, anchor+'\n#include <stdint.h>\nint fv_stage_for_byte(uint64_t, uint64_t *);')
    swift_anchor = '            row["client_slowest_recv_offset"] = timing.slowestOffset'
    section = '''
            for (key, byte) in [("previous_last",offset-1), ("first",offset),
                                ("slowest_recv",timing.slowestOffset), ("last",offset+blockSize-1)] where byte >= 0 {
                var v = [UInt64](repeating: 0, count: 12)
                guard fv_stage_for_byte(UInt64(byte), &v) == 1 else { continue }
                let names = ["enter", "read_start", "read_end", "output_end", "previous_output",
                             "last_empty_read", "first_full_ring", "last_ack"]
                var receipt: [String: Any] = ["start":v[0], "end":v[1], "ack_bytes":v[10], "errors":v[11]]
                for (idx,name) in names.enumerated() where v[idx+2] != 0 {
                    receipt[name] = Double(v[idx+2])/1e9
                }
                row["hev_"+key] = receipt
            }'''
    ss = replace(swift.read_text(), swift_anchor, swift_anchor+section)
    shutil.copyfile(Path(__file__).with_name('hev_stage.h'), root/'src/fv-stage.h')
    path.write_text(code)
    header.write_text(h)
    swift.write_text(pace(ss))


if __name__ == '__main__':
    instrument(Path(sys.argv[1]), Path(sys.argv[2]))
