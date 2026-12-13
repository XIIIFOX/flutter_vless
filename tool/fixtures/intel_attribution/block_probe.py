"""Additional clocks for the owned single-flow fixture. Never used by shipping builds."""
from pathlib import Path
import sys

from instrument import replace


def expose_socks(root):
    h = root/'src/hev-main.h'
    tcp = root/'src/hev-socks5-session-tcp.c'
    source = replace(tcp.read_text(), '#include "fv-stage.h"', '''#include "fv-stage.h"
static int fv_owned_socket = -1;
int fv_socks_descriptor(void) {
    return __atomic_load_n(&fv_owned_socket, __ATOMIC_ACQUIRE);
}''')
    source = replace(source, '    fv_start();', '''    fv_start();
    __atomic_store_n(&fv_owned_socket, HEV_SOCKS5 (self)->fd, __ATOMIC_RELEASE);''')
    source = replace(source, '    fv_finish();', '''    __atomic_store_n(&fv_owned_socket, -1, __ATOMIC_RELEASE);
    fv_finish();''')
    tcp.write_text(source)
    anchor = 'int fv_stage_for_byte(uint64_t, uint64_t *);'
    h.write_text(replace(h.read_text(),anchor,anchor+'\nint fv_socks_descriptor(void);'))


def instrument(probe, stride):
    if stride not in (1,16):
        raise ValueError('Unexpected pacing')
    def edit(old, new):
        nonlocal probe
        probe = replace(probe, old, new)
    def after(anchor, extra):
        edit(anchor, anchor+'\n'+extra)

    anchor = 'private struct BlockReceiveTiming {'
    code = Path(__file__).with_name('block_timing.swift').read_text()
    edit(anchor, code+'\n'+anchor)
    for field in ('slowestOffset','slowestBytes','slowestStart','slowestEnd'):
        edit('    let '+field+':','    var '+field+':')
    after('    let largestBetweenCalls: Double','    let interior: InteriorReceive?')
    after('    var lastReceiveAt = readStartedAt','    var interior: InteriorReceive?')
    after('        let returnedAt = ProcessInfo.processInfo.systemUptime', '''        if offset > 0 && returnedAt - startedAt > (interior?.elapsed ?? -1) {
            interior = InteriorReceive(offset: streamOffset+offset, bytes: count, start: startedAt, end: returnedAt)
        }''')
    edit('                              largestBetweenCalls: largestBetweenCalls)',
         '                              largestBetweenCalls: largestBetweenCalls, interior: interior)')
    after('    private var lastAck: (UInt32, UInt64)?', '''    private var ackTimes = AckTimes()

    func ackRead(number: UInt32, before: UInt64) -> UInt64? {
        lock.withLock { ackTimes.last(number: number, before: before) }
    }''')
    after('            lastAck = nil','            ackTimes = AckTimes()')
    after('            acks += 1\n            let now = DispatchTime.now().uptimeNanoseconds',
          '            ackTimes.add(number: segment.acknowledgement, uptime: now)')
    after('        let chunksPerSecond = 80', f'        let burstSize = {stride}')
    edit('                let scheduledAt = started + Double(index) / Double(chunksPerSecond)',
         '''                // Center each burst in its own interval to include transfer time in the budget.
                let slot = (index / burstSize) * burstSize + burstSize / 2
                let scheduledAt = started + Double(slot) / Double(chunksPerSecond)''')
    after('        var gapEvents = 0','        var interiorEvents = InteriorEvents()')
    after('            row["client_slowest_recv_offset"] = timing.slowestOffset','''            var ack = [UInt64](repeating: 0, count: 32)
            if fv_ack_for_byte(UInt64(timing.slowestOffset), &ack) == 1 {
                let keys = ["tx_start_offset","tx_end_offset","tx_seq","tx_return","full_since",
                            "release_start","release_end","ack_number","bridge_send","netif_input","callback",
                            "snd_wnd","cwnd","unsent","unacked","rto","rtime_plus_one","persist","used_before",
                            "ring_capacity","first_free","full_snd_wnd","full_cwnd","full_unsent","full_unacked"]
                var progress = Dictionary(uniqueKeysWithValues: zip(keys, ack))
                if ack[8] > 0, let t = flow.ackRead(number: UInt32(truncatingIfNeeded: ack[7]), before: ack[8]) {
                    progress["utun_ack_read"] = t
                }
                row["ack_path_ns"] = progress
            }''')
    after('            let gap = now - latestProgress','''            interiorEvents.record(chunk: chunk, timing: timing, previous: latestProgress)
            interiorEvents.drain(through: chunk-4, attach: attachBlockStages)''')
    after('        row["progress_gaps_at_least_250ms"] = gapEvents','''        interiorEvents.drain(through: chunks, attach: attachBlockStages)
        row["interior_receives"] = interiorEvents.receipt
        row["origin_burst_blocks"] = burstSize''')
    return probe


if __name__ == '__main__':
    root, swift = map(Path,sys.argv[1:3])
    expose_socks(root)
    swift.write_text(instrument(swift.read_text(),int(sys.argv[3])))
