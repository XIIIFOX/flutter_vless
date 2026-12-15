"""Instrument only the disposable ProbeFlow protocol methods, never client I/O."""
from pathlib import Path
import sys


def instrument(text):
    start = 'final class ProbeFlow: TunnelPacketFlow {'
    end = '    func send(_ data: Data, family: Int32 = AF_INET) throws {'
    if text.count(start) != 1 or text.count(end) != 1 or 'func fanoutCPU(' in text:
        raise ValueError('Expected one uninstrumented ProbeFlow')
    prefix, methods = text.split(start)
    methods, client = methods.split(end)

    def replace(old, new):
        nonlocal methods
        if methods.count(old) != 1:
            raise ValueError(f'Unexpected ProbeFlow anchor: {old!r}')
        methods = methods.replace(old, new)

    anchor = '    private let condition = NSCondition()'
    replace(anchor, anchor + '''
    // Use the existing condition for the counters. Each method charges one
    // batch through its final broadcast, before unlocking. readPackets only
    // registers a callback. Its subsequent invocation belongs to client send.
    private var readNS: UInt64 = 0, writeNS: UInt64 = 0
    private var readBatches = 0, writeBatches = 0
#if FV_SPIKE
    private var queuePeak = 0
    func takeQueuePeak() -> (current: Int, peak: Int) {
        condition.lock()
        defer { condition.unlock() }
        let depth = packets.count
        let peak = queuePeak
        queuePeak = depth
        return (depth, peak)
    }
#endif

    func fanoutCPU() -> (readSeconds: Double, writeSeconds: Double,
                        readBatches: Int, writeBatches: Int) {
        condition.lock()
        let totals = (readNS, writeNS, readBatches, writeBatches)
        condition.unlock()
        return (Double(totals.0) / 1e9, Double(totals.1) / 1e9, totals.2, totals.3)
    }
''')
    replace('        condition.lock(); callback = completionHandler; condition.broadcast(); condition.unlock()',
            '''        let started = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)
        condition.lock()
        callback = completionHandler
        condition.broadcast()
        readNS += clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) - started
        readBatches += 1
        condition.unlock()''')
    anchor = '    func writePackets(_ packets: [Data], withProtocols protocols: [NSNumber]) -> Bool {'
    replace(anchor + '\n        condition.lock()', anchor + '''
        let started = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)
        condition.lock()
        defer {
            writeNS += clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) - started
            writeBatches += 1
            condition.unlock()
        }''')
    replace('        }) else { condition.unlock(); return false }', '        }) else { return false }')
    replace('        condition.broadcast(); condition.unlock()', '        condition.broadcast()')
    append = '        self.packets.append(contentsOf: packets)'
    replace(append, append + '''
#if FV_SPIKE
        queuePeak = max(queuePeak, self.packets.count)
#endif''')
    return prefix + start + methods + end + client


if __name__ == '__main__':
    source, output = map(Path, sys.argv[1:])
    if source.resolve() == output.resolve() or (output.exists() and output.samefile(source)):
        raise ValueError('A separate disposable Swift output is required')
    output.write_text(instrument(source.read_text()))
