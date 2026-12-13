"""Attach the three-endpoint metadata sampler to a staged Swift test probe."""
from pathlib import Path
import sys


def install(code):
    def replace(anchor, updated):
        nonlocal code
        if code.count(anchor) != 1:
            raise ValueError(f'Missing or ambiguous socket clock anchor {anchor!r}')
        code = code.replace(anchor, updated)

    if 'private final class FixtureSocketClock' in code:
        raise ValueError('Socket clock already installed')
    anchor = 'private struct BlockReceiveTiming {'
    replace(anchor, Path(__file__).with_suffix('.swift').read_text() + '\n' + anchor)
    anchor = '        let originTiming = OriginTiming()'
    replace(anchor, anchor + '\n        let socketClock = FixtureSocketClock()')
    replace('            defer { close(connection) }',
            '            defer { socketClock.setOrigin(-1); close(connection) }')
    anchor = '            originReady.signal()'
    replace(anchor, '            socketClock.setOrigin(connection)\n' + anchor)
    anchor = '        let initialRuntimeMetrics = runtimeMetrics(elapsed: 0, pressure: pressure)'
    replace(anchor, '''        socketClock.start(client: client)
        defer { socketClock.stop() }
''' + anchor)
    anchor = '            row["client_recv_count"] = timing.calls'
    replace(anchor, anchor + '''
            let clockBegin = row["client_previous_progress_uptime_s"] as? Double ?? timing.readStartedAt
            if timing.verifiedAt - clockBegin >= 0.100 ||
               (timing.slowestOffset > offset && timing.slowestEnd - timing.slowestStart >= 0.040) {
                row["socket_clock"] = socketClock.receipt(from: clockBegin, to: timing.verifiedAt)
            }''')
    anchor = '        var extra = UInt8(0)\n        let tail = recv(client, &extra, 1, 0)'
    replace(anchor, '        socketClock.stop()\n' + anchor)
    return code


if __name__ == '__main__':
    path = Path(sys.argv[1])
    path.write_text(install(path.read_text()))
