"""Generate only a disposable probe in the Intel replay job."""
import argparse
from pathlib import Path

from adapter_cpu import instrument_adapter
from instrument import pace, replace


def time_receives(swift):
    """Count waits after a first positive read without modifying either archive."""
    swift = replace(swift, 'private struct BlockReceiveTiming {', '''private struct BlockReceiveTiming {
    let interior: Double
    let interiorStart: Double
    let interiorPrefix: Int''')
    swift = replace(swift, '    while offset < expected.count {', '''    var interior = 0.0, interiorStart = 0.0
    var interiorPrefix = 0
    while offset < expected.count {
        let begin = offset == 0 ? 0.0 : ProcessInfo.processInfo.systemUptime''')
    swift = replace(swift, '        if offset == 0 { firstReceiveAt = ProcessInfo.processInfo.systemUptime }',
                    '''        let returned = ProcessInfo.processInfo.systemUptime
        if offset == 0 { firstReceiveAt = returned }
        else if returned - begin > interior {
            interior = returned - begin
            interiorStart = begin
            interiorPrefix = offset
        }''')
    swift = replace(swift, 'return BlockReceiveTiming(readStartedAt: readStartedAt,',
                    '''return BlockReceiveTiming(interior: interior, interiorStart: interiorStart,
                              interiorPrefix: interiorPrefix, readStartedAt: readStartedAt,''')
    swift = replace(swift, '        var gapEvents = 0', '''        var gapEvents = 0
        var gapSeconds = 0, after100 = 0, after250 = 0, afterSecond = 0
        var slowest = 0.0, slowStart = 0.0
        var slowBlock = -1, slowPrefix = 0''')
    swift = replace(swift, '            if soak { windowGap = max(windowGap, gap) }', '''
            if soak { windowGap = max(windowGap, gap) }
            if gap >= 1 { gapSeconds += 1 }
            if timing.interior >= 0.1 { after100 += 1 }
            if timing.interior >= 0.25 { after250 += 1 }
            if timing.interior >= 1 { afterSecond += 1 }
            if timing.interior > slowest {
                slowest = timing.interior
                slowBlock = chunk
                slowStart = timing.interiorStart
                slowPrefix = timing.interiorPrefix
            }''')
    return replace(swift, '        row["progress_gaps_at_least_250ms"] = gapEvents',
                   '''        row["progress_gaps_at_least_250ms"] = gapEvents
        row["progress_gaps_at_least_1s"] = gapSeconds
        row["interior_reads"] = [
            "max_s": slowest, "start": slowStart, "block": slowBlock, "prefix": slowPrefix,
            "ge100ms": after100, "ge250ms": after250, "ge1s": afterSecond
        ] as [String: Any]''')


def prepare(source, uniform_hour=False, recovery='window-368', study_mtu=None):
    if study_mtu is not None:
        if uniform_hour or recovery != 'window-673' or study_mtu not in (4000, 8000):
            raise ValueError('MTU study requires the separate window-673 replay')
        source = replace(source, 'private let mtu = 4000', f'private let mtu = {study_mtu}')
    wait = '''let wait = scheduledAt - ProcessInfo.processInfo.systemUptime
                if wait > 0 { Thread.sleep(forTimeInterval: wait) }'''
    swift = replace(source, wait, wait + '''
                let payloadStartedAt = ProcessInfo.processInfo.systemUptime''')
    swift = pace(swift)
    if uniform_hour:
        return instrument_adapter(time_receives(swift))
    fast = {'window-368': 'false', 'window-673': 'true'}[recovery]
    swift = replace(swift, 'let scheduledAt = started + Double(index) / Double(chunksPerSecond)',
                    f'let scheduledAt = started + replayDeadline(index, total: chunks, window673: {fast})')
    schedule = Path(__file__).with_suffix('.swift').read_text()
    swift = replace(swift, 'private struct OriginDeadlines {', schedule + '\nprivate struct OriginDeadlines {')
    return instrument_adapter(swift)


def confirmation(source):
    source = prepare(source, recovery='window-673', study_mtu=8000)
    source = replace(source, '              tcp-buffer-size: 65536',
                     '              tcp-buffer-size: 65536\n              udp-copy-buffer-nums: 5')
    return time_receives(source)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('--study-mtu', type=int, choices=(4000, 8000))
    pacing = parser.add_mutually_exclusive_group()
    pacing.add_argument('--uniform-hour', action='store_true')
    pacing.add_argument('--mtu-hour', action='store_true')
    pacing.add_argument('--recovery', choices=('window-368', 'window-673'), default='window-368')
    args = parser.parse_args()
    if args.mtu_hour and args.study_mtu is not None:
        parser.error('The candidate hour uses a fixed MTU')
    swift = args.source.read_text()
    args.source.write_text(confirmation(swift) if args.mtu_hour else
                           prepare(swift, args.uniform_hour, args.recovery, args.study_mtu))
