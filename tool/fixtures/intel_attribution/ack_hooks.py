"""Insert a bounded TCP ACK trace into the disposable, ordinary one-flow probe."""
from pathlib import Path
import shutil
import sys

from instrument import replace


def apply(root: Path, bridge: Path):
    src = root/'src'
    session = src/'hev-socks5-session-tcp.c'
    tunnel = src/'hev-socks5-tunnel.c'
    stage = src/'fv-stage.h'
    api = src/'hev-main.h'

    c = session.read_text()
    c = replace(c, '#include "fv-stage.h"', '#include "fv-stage.h"\n#include "fv-ack-hooks.h"')
    c = replace(c, '    fv_start();', '    fv_ack_begin(self->pcb->lastack);\n    fv_start();')
    c = replace(c, '    if (fv_now.end > fv_now.offset) fv_record(err);', '''    if (fv_now.end > fv_now.offset) {
        fv_record(err);
        fv_ack_full(self->pcb, hev_ring_buffer_get_use_size(self->buffer),
                    hev_ring_buffer_get_max_size(self->buffer));
    }''')
    c = replace(c, '    fv_now.last_ack = fv_clock();', '''    fv_ack_release(pcb, hev_ring_buffer_get_use_size(self->buffer), len);
    fv_now.last_ack = fv_clock();''')

    s = stage.read_text()
    s = replace(s, 'static void fv_record(int error) {', '''static void fv_ack_publish(void);

static void fv_record(int error) {''')
    s = replace(s, '    fv_spans[fv_index++ % FV_COUNT] = fv_now;', '''    fv_ack_publish();
    fv_spans[fv_index++ % FV_COUNT] = fv_now;''')

    t = tunnel.read_text()
    if 'fv_append (' in t:
        raise ValueError('ACK instrumentation requires the ordinary HEV path')
    t = replace(t, 'static int run;', '''extern void fv_ack_input(const struct pbuf *);
extern void fv_ack_tx(const struct pbuf *);
static int run;''')
    t = replace(t, '    hev_stats_add (&stat_rx_packets, 1);', '''    fv_ack_tx(p);
    hev_stats_add (&stat_rx_packets, 1);''')
    t = replace(t, '        if (netif.input (buf, &netif) != ERR_OK)', '''        fv_ack_input(buf);
        if (netif.input (buf, &netif) != ERR_OK)''')

    h = replace(api.read_text(), 'int fv_stage_for_byte(uint64_t, uint64_t *);',
                '''int fv_stage_for_byte(uint64_t, uint64_t *);
int fv_ack_for_byte(uint64_t, uint64_t *);
void fv_ack_bridge(const void *, size_t, uint64_t);''')
    swift = replace(bridge.read_text(), 'import Darwin', 'import Darwin\nimport HevSocks5Tunnel')
    swift = replace(swift, '            let written = frame.withUnsafeBytes { send(bridgeDescriptor, $0.baseAddress, $0.count, 0) }',
                    '''            let written = frame.withUnsafeBytes { bytes -> Int in
                let began = clock_gettime_nsec_np(CLOCK_UPTIME_RAW)
                let count = send(bridgeDescriptor, bytes.baseAddress, bytes.count, 0)
                if count == bytes.count { fv_ack_bridge(bytes.baseAddress, count, began) }
                return count
            }''')

    shutil.copyfile(Path(__file__).with_name('ack_hooks.h'), src/'fv-ack-hooks.h')
    session.write_text(c)
    stage.write_text(s)
    tunnel.write_text(t)
    api.write_text(h)
    bridge.write_text(swift)


if __name__ == '__main__':
    apply(Path(sys.argv[1]), Path(sys.argv[2]))
