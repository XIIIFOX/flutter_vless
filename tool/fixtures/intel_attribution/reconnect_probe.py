"""Replay a short cluster of sends. Do not insert any delay inside a block."""
import sys
from pathlib import Path

from instrument import replace


def instrument(s, mode='reconnect'):
    if mode not in ('aligned','reconnect'):
        raise ValueError('Unknown replay mode')
    def edit(old,new):
        nonlocal s
        s=replace(s,old,new)
    def after(anchor,text):
        edit(anchor,anchor+'\n'+text)

    after('    let interior: InteriorReceive?', '    let watched: InteriorReceive?')
    after('    var interior: InteriorReceive?', '''    var watched: InteriorReceive?
    let watch = streamOffset == 623 * 65536 ? 23736 : streamOffset == 626 * 65536 ? 31632 : -1''')
    after('        let returnedAt = ProcessInfo.processInfo.systemUptime','''        if offset <= watch && watch < offset + count {
            watched = InteriorReceive(offset: streamOffset+offset, bytes: count, start: startedAt, end: returnedAt)
        }''')
    edit('largestBetweenCalls: largestBetweenCalls, interior: interior)',
         'largestBetweenCalls: largestBetweenCalls, interior: interior, watched: watched)')
    # Three additional 65528-byte ring fills shift a packet edge by 24
    # bytes relative to 65536-byte blocks. Test the predicted alignment
    # without splitting a read, delaying an ACK or changing the receiver.
    starts = '620 : 623' if mode == 'aligned' else '623 : -1'
    after('        let chunksPerSecond = 80', '        let clusterStart = phase == "reconnected" ? '+starts)
    edit('                let scheduledAt = started + Double(slot) / Double(chunksPerSecond)',
         '''                // Keep the measured send time of block 623 and group the preceding
                // three blocks with it only for the alignment experiment.
                let replay = clusterStart >= 0 && (clusterStart...627).contains(index)
                let scheduledAt = started + (replay ? 623.0/80 + 0.052157976 : Double(slot)/Double(chunksPerSecond))''')
    after('        var interiorEvents = InteriorEvents()', '''        var watchedBlocks = [[String:Any]]()
        var watchQueue: [(Int, BlockReceiveTiming)] = []''')
    after('            let gap = now - latestProgress','''            if timing.watched != nil { watchQueue.append((chunk,timing)) }
            if let (index, original) = watchQueue.first, chunk >= index + 5, let part = original.watched {
                watchQueue.removeFirst()
                var selected = original
                let target = index * blockSize + (index == 623 ? 23736 : 31632)
                selected.slowestOffset = target
                selected.slowestBytes = part.bytes
                selected.slowestStart = part.start
                selected.slowestEnd = part.end
                var trace: [String:Any] = [
                    "watched_offset":target, "recv_offset":part.offset,
                    "recv_end_offset":part.offset+part.bytes, "client_verified_uptime_s":original.verifiedAt,
                    "client_first_recv_uptime_s":original.firstReceiveAt, "client_last_recv_uptime_s":original.lastReceiveAt]
                attachBlockStages(&trace, chunk:index, timing:selected)
                for key in ["offset","started_uptime_s","returned_uptime_s","bytes"] {
                    trace["watched_recv_"+key] = trace.removeValue(forKey:"client_slowest_recv_"+key)
                }
                for prefix in ["hev","utun"] {
                    trace[prefix+"_watched"] = trace.removeValue(forKey:prefix+"_slowest_recv")
                }
                watchedBlocks.append(trace)
            }''')
    after('        row["origin_burst_blocks"] = burstSize', '''        row["watched_blocks"] = watchedBlocks
        row["cluster_replay"] = clusterStart >= 0
        row["cluster_start"] = clusterStart''')
    return s


if __name__ == '__main__':
    path=Path(sys.argv[1])
    path.write_text(instrument(path.read_text(), sys.argv[2]))
