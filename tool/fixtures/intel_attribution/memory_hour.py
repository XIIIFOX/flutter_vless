"""Inject memory observations and alternate the scope of report autorelease pools."""
from pathlib import Path
import sys
from textwrap import indent

from cpu_replay import prepare
from instrument import replace


def instrument(source, *, synchronous=False):
    swift = prepare(source, uniform_hour=True)
    helper = Path(__file__).with_name('memory_sample.swift').read_text() + """
private final class MemoryRecorder {
    let synchronous = SYNC_WALK
    // At most two receipts. No VM walk, JSON encoding or flushing between
    // nonce and first verification in the normal hour. Keep the original clocks.
    private var startup = [[String: Any]]()
    func point(_ phase: String, _ block: Int, _ mode: String, _ stage: String) {
        autoreleasepool {
            let t = ProcessInfo.processInfo.systemUptime
            var sample = residentBreakdown(walkRegions: synchronous || mode == "stopped")
            sample["phase"] = phase
            sample["blocks"] = block
            sample["scope"] = mode
            sample["point"] = stage
            sample["uptime_s"] = t
            if !synchronous && block == 0 {
                startup.append(sample)
            } else {
                emitReceipt("FV_MEMORY", sample)
            }
        }
    }

    func flushStartup() {
        autoreleasepool {
            for sample in startup { emitReceipt("FV_MEMORY", sample) }
            startup.removeAll()
        }
    }
}
""".replace('SYNC_WALK', 'true' if synchronous else 'false')
    anchor = 'private struct OriginDeadlines {'
    swift = replace(swift, anchor, helper + anchor)
    swift = replace(swift, '        let initialRuntimeMetrics = runtimeMetrics(elapsed: 0, pressure: pressure)',
                    '''        let memory = MemoryRecorder()
        memory.point(phase, 0, "setup", "ready")
        let initialRuntimeMetrics = runtimeMetrics(elapsed: 0, pressure: pressure)''')
    # One uninterrupted flow, timer, origin, HEV and Xray instance. Only the two
    # periodic JSON writes and the once-a-minute metrics read vary in scope.
    swift = replace(swift, '''                try autoreleasepool {
                    let sample = try PacketBridgeProbe.ProcessSample(origin: originCPU, hev: hevCPU)''',
                    '''                func writeReport() throws {
                    let sample = try PacketBridgeProbe.ProcessSample(origin: originCPU, hev: hevCPU)''')
    end = '''                    windowGap = 0
                }'''
    swift = replace(swift, end, end + '''
                if perWindow {
                    try autoreleasepool { try writeReport() }
                } else {
                    try writeReport()
                }
                if chunk + 1 == 5 * chunksPerSecond { memory.flushStartup() }
                if (chunk + 1) % (60 * chunksPerSecond) == 0 && chunk+1 != upper {
                    memory.point(phase, chunk+1, mode, "minute")
                }''')
    start = '        for chunk in 0..<chunks {'
    stop = '        var extra = UInt8(0)'
    loop = swift[swift.index(start):swift.index(stop, swift.index(start))]
    swift = replace(swift, loop, '''        let quarter = 900 * chunksPerSecond
        for lower in stride(from: 0, to: chunks, by: quarter) {
            let upper = min(chunks, lower + quarter)
            let perWindow = chunks < quarter || !(lower / quarter).isMultiple(of: 2)
            let mode = perWindow ? "window" : "quarter"
            memory.point(phase, lower, mode, "begin")
            try autoreleasepool {
''' + indent(loop.replace('0..<chunks', 'lower..<upper'), '        ') + '''
                memory.point(phase, upper, mode, "before_drain")
            }
            memory.point(phase, upper, mode, "after_drain")
        }
''')
    for seconds, label in [('first', 'first_connection'), ('reconnect', 'reconnected')]:
        call = f'''            try download(seconds: {seconds}, phase: "{label}", ifindex: ifindex,
                         flow: flow, gate: gate, soak: soak, vision: vision, sharedOrigin: sharedOrigin)'''
        swift = replace(swift, call, '''            try autoreleasepool {
''' + indent(call, '    ') + f'''
            }}
            if !endpoint {{
                MemoryRecorder().point("{label}", {seconds} * 80, "stopped", "stop")
                Thread.sleep(forTimeInterval: 15)
                MemoryRecorder().point("{label}", {seconds} * 80, "stopped", "idle")
            }}''')
    return swift


if __name__ == '__main__':
    source = Path(sys.argv[1])
    source.write_text(instrument(source.read_text(), synchronous='--synchronous' in sys.argv))
