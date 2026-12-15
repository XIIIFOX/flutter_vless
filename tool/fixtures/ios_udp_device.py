"""Offline source generation and verification for an isolated iPhone UDP test."""
import argparse
import json
from pathlib import Path
import plistlib

from ios_udp import HERE, replace, shared_source, validate
from ios_udp_ab import reconcile
from intel_history import require
from udp_spike import cpu_context


def generate(diagnostic=False):
    base, marker, _ = (HERE / 'ios_udp.swift').read_text().partition('final class IOSUDPDelegate:')
    require(marker and 'UIApplicationMain(' not in base, 'expected a separate simulator launcher')
    code = shared_source() + base
    code = replace(code, '    let env = ProcessInfo.processInfo.environment',
                   '    let env = ["FV_VIDEO_SECONDS":"60"]')
    code = replace(code, '        let rssBytes: UInt64',
                   '        let rssBytes: UInt64\n        let chargedBytes: UInt64')
    code = replace(code, '            rssBytes = info.resident_size',
                   '            rssBytes = info.resident_size\n            chargedBytes = try footprint()')
    code = replace(code, '    var prior = first, peak = first.rssBytes',
                   '    var peakCharged = first.chargedBytes\n    var prior = first, peak = first.rssBytes')
    code = replace(code, '                peak = max(peak, snapshot.rssBytes)',
                   '                peak = max(peak, snapshot.rssBytes)\n'
                   '                peakCharged = max(peakCharged, snapshot.chargedBytes)')
    code = replace(code, '        peak = max(peak, end.rssBytes)',
                   '        peak = max(peak, end.rssBytes)\n        peakCharged = max(peakCharged, end.chargedBytes)')
    code = replace(code, '"rss_bytes": end.rssBytes,',
                   '"footprint_bytes": end.chargedBytes, "peak_footprint_bytes": peakCharged, "rss_bytes": end.rssBytes,')
    for needle, event in [('    XRaySetMemoryLimit()', 'xray_start'), ('    let flow = try ProbeFlow()', 'xray_ready'),
                          ('    try flow.sendRequest(', 'first_request'), ('    print("IOS_UDP_READY', 'first_response')]:
        code = replace(code, needle, '    mark("'+event+'")\n'+needle)
    if diagnostic:
        code = replace(code, '    XRaySetMemoryLimit()', '''    XRaySetMemoryLimit()
    guard let arg = CommandLine.arguments.first(where: { $0.hasPrefix("--policy=") }),
          XRaySetProbePolicy(String(arg.dropFirst("--policy=".count))) else {
        throw ProbeError("unknown CPU policy")
    }
    record("DEVICE_ARM=" + String(arg.dropFirst("--policy=".count)))''')
        code = replace(code, '    let first = try Sample(origin: sender.cpu, hev: worker)', '''
    func snapshotGo() {
        let process = ProcessInfo.processInfo
        record("DEVICE_STATE=\\(process.thermalState.rawValue),\\(process.isLowPowerModeEnabled)")
        record("DEVICE_GO=" + XRayGetProbeRuntimeMetrics())
    }
    snapshotGo()
    let first = try Sample(origin: sender.cpu, hev: worker)''')
        code = replace(code, '    func report(_ end: Sample, total: Bool) throws {',
                       '    func report(_ end: Sample, total: Bool) throws {\n        if !total { snapshotGo() }')
    return ('#if !os(iOS) || targetEnvironment(simulator) || !arch(arm64)\n'
            '#error("Requires an arm64 iPhone")\n#endif\n' + code.replace(' print(', ' record(') +
            (HERE / 'ios_udp_device.swift').read_text())


def prepare(folder, diagnostic=False):
    app = folder / 'Probe.app'
    app.mkdir(exist_ok=True, parents=True)
    (folder / 'main.swift').write_text(generate(diagnostic))
    plist = dict(CFBundleIdentifier='dev.tfox.fvOwnedUdpDec15', CFBundleExecutable='Probe',
                 CFBundleDisplayName='UDP Test', CFBundleName='UDP Test', CFBundleVersion='1',
                 CFBundleShortVersionString='1.0', CFBundlePackageType='APPL', UILaunchScreen={},
                 LSRequiresIPhoneOS=True, MinimumOSVersion='15.0', UIDeviceFamily=[1],
                 UIApplicationSceneManifest={'UIApplicationSupportsMultipleScenes': False,
                                             'UISceneConfigurations': {}})
    (app / 'Info.plist').write_bytes(plistlib.dumps(plist))


def analyze(path):
    lines = path.read_text().splitlines()
    def metrics(tag):
        return [json.loads(v[len(tag):]) for v in lines if v.startswith(tag)]
    events = [v.split('=',1)[1].split(',') for v in lines if v.startswith('DEVICE_EVENT=')]
    markers = {key:float(ms) for key, ms, thermal in events}
    names = ['entry','active','begin','xray_start','xray_ready','first_request','first_response','done']
    require([v[0] for v in events] == names and list(markers.values()) == sorted(markers.values()),
            'incomplete, interrupted or invalid foreground sample')
    require(len([v for v in lines if v.startswith('IOS_UDP_READY mtu=1500 setup_ns=')]) == 1
            and not any(v.startswith('IOS_UDP_FAILED') for v in lines), 'invalid startup or runtime')
    windows = metrics('FV_UDP_VIDEO_WINDOW=')
    end, = metrics('FV_UDP_VIDEO=')
    issues = validate(windows, end)
    tail = metrics('IOS_UDP_TAIL=')
    if end['passed'] and (len(tail)!=1 or tail[0]['seconds']<2 or tail[0]['unexpected']):
        issues.append('post-delivery check')
    if lines.count('IOS_UDP_FINISHED')!=1 or end['sender_failed'] or end['reordered'] or end['clock_groups']!=32:
        issues.append('incomplete transfer or invalid pacing')
    require(all(0 < w['footprint_bytes'] <= w['peak_footprint_bytes'] <= end['peak_footprint_bytes']
                for w in windows+[end]), 'bad footprint')
    require(len(end['sent_by_100ms']) == 600, 'short pacing history')
    counters, problems = reconcile(lines, 'stock', end, tail)
    issues.extend(problems)
    result = dict(platform='iphone-arm64', mode='ipv4-socketpair', mtu=1500, events_ms=markers,
                  thermal_states=[int(v[2]) for v in events], windows=windows, total=end,
                  cpu=cpu_context(windows), path=counters, post_delivery=tail, issues=issues)
    states = [v.split('=',1)[1] for v in lines if v.startswith('DEVICE_STATE=')]
    arms = [v.split('=',1)[1] for v in lines if v.startswith('DEVICE_ARM=')]
    samples = metrics('DEVICE_GO=')
    if arms or states or samples:
        arm, = arms
        require(arm in ('stock','p1','p2','gc50','p1gc50'), 'unexpected policy')
        require(len(samples) == len(states) == len(windows)+1, 'incomplete Go measurement')
        require(all(s in {f'{i},{v}' for i in range(4) for v in ('true','false')} for s in states),
                'invalid device state')
        procs = 1 if arm.startswith('p1') else 2 if arm == 'p2' else samples[0]['gomaxprocs']
        gc = 50 if arm.endswith('gc50') else 10
        require(procs > 0 and all(s['gomaxprocs']==procs and s['gogc']==gc and
                s['memory_limit_bytes']==30*1024**2 for s in samples), 'unexpected Go settings')
        require(all(a['gc_cycles']<=b['gc_cycles'] for a,b in zip(samples,samples[1:])), 'GC order')
        result.update(arm=arm, states=states, go=samples)
    path.with_suffix('.json').write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    print(path.stem, [end[k] for k in ('sent','received','lost','mbit_s','remaining_cpu_pct',
          'peak_rss_bytes','peak_footprint_bytes','max_gap_ms')], result['cpu'], issues)
    return not issues


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=['prepare','prepare-diagnostic','analyze'])
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    if args.mode.startswith('prepare'):
        prepare(args.path, args.mode == 'prepare-diagnostic')
    else:
        raise SystemExit(0 if analyze(args.path) else 1)
