#!/usr/bin/env python3
"""Package the verified iOS HEV device and simulator static archives for SwiftPM."""
import argparse
import json
from pathlib import Path
import plistlib
import re
import subprocess
import tempfile
import zipfile

from package_apple_core_preview import digest, git_bindings, tree

ROOT = Path(__file__).resolve().parents[1]
UPSTREAM = '00c7eb9ad7ca381b0f1fee880abc1077fe9b93be'
LIB = 'libhev-socks5-tunnel.a'
SIM = 'ios-arm64_x86_64-simulator'
INPUTS = [
    '.github/workflows/build-ios-hev.yml', 'third_party/hev-ios/hev-session-buffers.patch',
    'third_party/hev-macos-candidate/module.modulemap', 'third_party/hev-macos-candidate/hev-stats-atomic.patch',
    'tool/build_ios_hev.sh', 'tool/package_ios_hev.py', 'tool/test_macos_hev_atomic_stats.py',
    'tool/package_apple_core_preview.py', 'tool/test_ios_packet_bridge.sh', 'tool/fixtures/ios_hev_sessions.swift',
    'tool/fixtures/macos_packet_bridge_probe.swift', 'tool/run_apple_runtime_probe.py',
    'packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift',
]


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def package(build, device_log, simulator_log, out):
    framework = build / 'HevSocks5Tunnel.xcframework'
    files = tree(framework)
    layouts = {'ios-arm64': (['arm64'], None), SIM: (['arm64', 'x86_64'], 'simulator')}
    entries = plistlib.loads((framework / 'Info.plist').read_bytes())['AvailableLibraries']
    if (len(entries) != 2 or set(layouts) != {entry['LibraryIdentifier'] for entry in entries}):
        raise ValueError('Expected exactly one device and one simulator library')
    for entry in entries:
        arches, variant = layouts[entry['LibraryIdentifier']]
        if (entry['SupportedPlatform'] != 'ios' or entry.get('SupportedPlatformVariant') != variant
                or entry['SupportedArchitectures'] != arches or entry['LibraryPath'] != LIB
                or entry['HeadersPath'] != 'Headers'):
            raise ValueError('Invalid slice metadata')
    if files != {name: files[name] for name in ['Info.plist', 'THIRD_PARTY_NOTICES.txt',
                *(f'{layout}/{member}' for layout in layouts for member in
                  [LIB, 'Headers/module.modulemap', 'Headers/hev-socks5-tunnel.h'])]}:
        raise ValueError('Unexpected files in the HEV binary')
    head = output('git', '-C', ROOT, 'rev-parse', 'HEAD')
    sources = {p: digest(ROOT / p) for p in INPUTS}
    git_bindings(ROOT, head, sources)
    if output('git', '-C', build/'source', 'rev-parse', 'HEAD') != UPSTREAM:
        raise ValueError('Unexpected upstream HEV revision')
    tsan_log = build / 'counters' / 'tsan.log'
    tsan = tsan_log.read_text().splitlines()
    if ('Completed 4 concurrent statistics reader(s)' not in tsan or
            'PASS independent counters and reset after writer stop' not in tsan or
            any('WARNING: ThreadSanitizer' in line for line in tsan)):
        raise ValueError('Missing concurrent traffic counter validation')
    simulator = simulator_log.read_text()
    if ('PROBE_PHASE=ios-hev-compile-complete' not in device_log.read_text()
            or simulator.count('PASS bulk integrity: 8 MiB download') != 2
            or simulator.count('PASS shipped HEV: IPv6 TCP exact target and nonce') != 2
            or simulator.count('PASS shipped HEV: IPv6 UDP exact target and nonce') != 2
            or 'HEV_IOS_SIMULATOR_PACKET_BRIDGE_PASS' not in simulator
            or 'PASS 24 concurrent ordinary TCP sessions' not in simulator or 'FAIL' in simulator):
        raise ValueError('The iPhone link and simulator transfer must pass')
    for ordinal in (1, 2):
        sample = re.search(rf'IOS_HEV_TRANSFER connection={ordinal} elapsedSeconds=([\d.]+) '
                           r'cpuSeconds=([\d.]+) averageCpuPercent=([\d.]+)', simulator)
        if not sample or not all(float(value) > 0 for value in sample.groups()):
            raise ValueError(f'Missing transfer resource sample for connection {ordinal}')
    for phase, count in [('before', 0), ('active', 1), ('active', 8), ('active', 16), ('active', 24), ('stopped', 0)]:
        sample = re.search(rf'IOS_HEV_MEMORY phase={phase} sessions={count} rssBytes=(\d+) '
                           r'footprintBytes=(\d+) peakRssBytes=(\d+)', simulator)
        if not sample or not all(int(value) > 0 for value in sample.groups()):
            raise ValueError(f'Missing memory sample for phase {phase}, sessions {count}')
    slices = {}
    with tempfile.TemporaryDirectory() as tmp:
        for target in ['arm64-apple-ios15.0', 'arm64-apple-ios15.0-simulator', 'x86_64-apple-ios15.0-simulator']:
            source = build / target / LIB
            arch = target.split('-')[0]
            is_sim = target.endswith('-simulator')
            embedded = framework / ('ios-arm64' if not is_sim else SIM) / LIB
            thin = Path(tmp) / 'thin.a'
            if is_sim:
                subprocess.run(['xcrun', 'lipo', embedded, '-thin', arch, '-output', thin], check=True)
            if (output('xcrun', 'lipo', '-archs', source) != arch
                    or digest(thin if is_sim else embedded) != digest(source)):
                raise ValueError('Architecture or native bytes differ: ' + target)
            frames = (source.parent / 'stack.log').read_text().splitlines()
            numeric = [re.fullmatch(r'([\w-]+) maximum static frame (\d+) bytes', line) for line in frames]
            names = ('hev-socks5-session-tcp', 'hev-socks5-session-udp', 'hev-socks5-client')
            if (len(numeric) != 3 or not all(item and item.group(1) == name and 0 < int(item.group(2)) <= 2048
                                            for item, name in zip(numeric, names))):
                raise ValueError('Missing bounded stack check: ' + target)
            slices[target] = {'sha256': digest(source), 'bytes': source.stat().st_size,
                              'max_stack_frame_bytes': {m.group(1): int(m.group(2)) for m in numeric}}
    out.mkdir()
    archive = out / (framework.name + '.zip')
    with zipfile.ZipFile(archive, 'x') as packed:
        for name in sorted(files):
            entry = zipfile.ZipInfo(framework.name + '/' + name, (2000, 1, 1, 0, 0, 0))
            entry.external_attr = 0o100644 << 16
            packed.writestr(entry, (framework / name).read_bytes(), zipfile.ZIP_DEFLATED)
    sha = digest(archive)
    if output('swift', 'package', 'compute-checksum', archive) != sha:
        raise ValueError('SwiftPM checksum mismatch')
    manifest = dict(tag='hev-ios-v2.15.0-r1', platform='ios', head=head, hev_revision=UPSTREAM,
                    submodules=(build / 'submodules.txt').read_text().splitlines(), source_sha256=sources,
                    xcode=output('xcodebuild', '-version'), archive=archive.name, archive_sha256=sha,
                    framework_sha256=files, slices=slices, device_link_sha256=digest(device_log),
                    simulator_log_sha256=digest(simulator_log), counter_tsan_sha256=digest(tsan_log), simulator_runtime='arm64',
                    physical_device_tested=False)
    (out / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    (out / 'SHA256SUMS').write_text(f'{sha}  {archive.name}\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('build', type=Path)
    parser.add_argument('device_log', type=Path)
    parser.add_argument('simulator_log', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    package(args.build, args.device_log, args.simulator_log, args.output)
