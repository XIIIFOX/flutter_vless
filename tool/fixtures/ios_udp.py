"""Generate an iOS-only probe using the existing packet, CPU, pacing and accounting checks."""
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / 'intel_attribution'))
from instrument import replace
from udp_video import validate


def section(text, start, end):
    if text.count(start) != 1 or text.count(end) != 1 or text.index(start) >= text.index(end):
        raise ValueError(f'Unexpected fixture between {start!r} and {end!r}')
    return text[text.index(start):text.index(end)]


def shared_source():
    packet = (HERE / 'macos_embedded_udp_probe.swift').read_text()
    shared = section(packet, 'private struct ProbeError:', '// Report only synthetic header facts')
    shared += section(packet, 'private func checkedSocketAddress', '// Only report address classes')
    origin = section(packet, 'private func originExchange(', '@main\nprivate struct EmbeddedUDPProbe')
    origin = replace(origin, 'collision: Bool, ', '')
    origin = replace(origin, section(origin, '    if collision {', '    let sourcePort ='), '    try send(reply)\n')
    origin = replace(origin, 'bytes.count, 0, $0, senderLength', 'bytes.count, MSG_DONTWAIT, $0, senderLength')
    origin = replace(origin, r'        print("ORIGIN reply=\(sent)")', '')
    # No exporting socket addresses. Only reply to the local Xray process.
    origin = replace(origin, '    func send(_ reply:', '''    let loopback = withUnsafeBytes(of: sender) {
        sender.ss_family == AF_INET && $0[4..<8].elementsEqual([127, 0, 0, 1])
    }
    guard loopback else { throw ProbeError("origin peer outside loopback") }
    func send(_ reply:''')

    bridge = (HERE / 'macos_packet_bridge_probe.swift').read_text()
    cpu = section(bridge, '    private static func threadCPU(', '    private static let calibratesCPU')
    cpu += section(bridge, '    final class ThreadCPU:', '        func report(after previous: Self,')
    cpu = replace(cpu, '        let hardwareCounters = PacketBridgeProbe.processHardwareCounters()', '')
    shared += origin + '\nprivate enum PacketBridgeProbe {\n' + cpu + '    }\n}\n'
    video = (HERE / 'intel_attribution/udp_video.swift').read_text()
    # Direct fd instead of Swift packet callbacks. Do not invent zero-valued callback counters.
    video = replace(video, section(video, '    typealias FlowSample =', '    let planned ='), '')
    video = replace(video, section(video, '            "flow_read_cpu_pct":', '            "rss_bytes":'), '')
    for remove in ('    let firstFlow = flow.fanoutCPU()', 'priorFlow = firstFlow, ',
                   '_ flowEnd: FlowSample, ', '        let flowStart = total ? firstFlow : priorFlow',
                   '            priorFlow = flowEnd', 'flow.fanoutCPU(), ', '    let finalFlow = flow.fanoutCPU()'):
        video = replace(video, remove, '')
    video = video.replace('report(end, finalFlow, ', 'report(end, ')
    video = video.replace('flow.pendingPackets().isEmpty', 'try flow.isEmpty()')
    video = replace(video, 'flow.receive(until: Date().addingTimeInterval(0.01), where: { _ in true })',
                    'try flow.receive()')
    video = replace(video, 'if isSolicitation(packet) { current.control += 1 }',
                    'if isSolicitation(packet) { flow.controlWireBytes += packet.count + 4; current.control += 1 }')
    return 'import Darwin\nimport Foundation\n' + shared + video + '\n'


def generate():
    fixture = (HERE / 'ios_udp.swift').read_text()
    return ('#if !os(iOS) || !targetEnvironment(simulator)\n#error("Simulator only")\n#endif\n'
            + shared_source() + fixture)


def analyze(folder, variant):
    from ios_udp_ab import reconcile
    lines = (folder / 'runtime.log').read_text(errors='replace').splitlines()
    def metrics(tag):
        return [json.loads(line[len(tag):]) for line in lines if line.startswith(tag)]
    windows = metrics('FV_UDP_VIDEO_WINDOW=')
    end, = metrics('FV_UDP_VIDEO=')
    report = dict(platform='ios-simulator', xray='v26.11.9-r2', hev='2.15.0', variant=variant,
                  mode='ipv4-socketpair', mtu=1500, windows=windows, total=end)
    issues = validate(windows, end)
    tail = metrics('IOS_UDP_TAIL=')
    if len(tail) == 1:
        report['post_delivery'] = tail[0]
    if end['passed'] and (len(tail) != 1 or tail[0]['seconds'] < 2 or tail[0]['unexpected'] != 0):
        issues.append('post-delivery check')
    if end['clock_groups'] != 32 or end['sender_failed'] or end['reordered']:
        issues.append('sender or delivery order')
    if lines.count('IOS_UDP_FINISHED') != 1 or 'PROBE_PROCESS_EXIT=status-0' not in lines:
        issues.append('probe did not complete successfully')
    try:
        report['path'], path_issues = reconcile(lines, variant, end, tail)
        issues.extend(path_issues)
        print('IOS_UDP_PATH', report['path'])
    except ValueError as exc:
        # Keep valid full-run and window metrics even when the path snapshot is incomplete.
        issues.append('invalid path receipt: ' + str(exc))
    report['issues'] = issues
    (folder / 'ios-udp.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n')
    print('IOS_UDP_RESULT', {key: end[key] for key in ('sent','received','lost','unsent','mbit_s',
          'remaining_cpu_pct','peak_rss_bytes','control_packets','drain_ms')}, 'issues=', issues)
    if issues:
        raise SystemExit(1)


if __name__ == '__main__':
    folder = Path(sys.argv[2])
    if sys.argv[1] == 'generate':
        (folder / 'main.swift').write_text(generate())
    elif sys.argv[1] == 'analyze':
        analyze(folder, sys.argv[3])
    else:
        raise SystemExit('expected generate or analyze')
