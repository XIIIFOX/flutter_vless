#!/usr/bin/env python3
"""Replay owned VLESS/REALITY Vision traffic on GitHub-hosted macOS only.

The historical probe calls the metrics-enabled ABI "prepared". The source of
both current libraries is verified separately, before and after the replay.
Only the loopback server and its decoy use an upstream CLI.
"""
import argparse
import csv
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import urllib.request
import zipfile

import install_published_apple_runtime as sdk
from test_protocol_runtime_matrix import VERSION

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'build/macos-hour'
PLUGIN = ROOT / 'packages/flutter_vless_macos/macos'
VENDOR = PLUGIN / 'flutter_vless_macos/Vendor'
SLICE = 'macos-arm64_x86_64'
HEV = VENDOR / 'HevSocks5Tunnel.xcframework' / SLICE
XRAY = PLUGIN / 'XRay.xcframework' / SLICE
REPOSITORY = 'XIIIFOX/flutter_vless'
HISTORY = 'b07c2e312953e4d4ddf2e4baa667a80fb6491ded'
FILES = {
    'fixtures/macos_hev_stopped_state.h': '3ae3de7735d98f3e540140045b32034b86a78de585c8519619ca66c07dba63be',
    'fixtures/macos_native_tcp_utun_probe.h': '3e62c3540f0fb9e69d91dd3a22ec258e4e3f451b2e7fa0f09fdce38d251a9a60',
    'fixtures/macos_native_tcp_utun_probe.swift': '939f733b41e944b6b5da320c7bbc2fbba7a88d183ea4546c3d9b88f0754b0f35',
    'fixtures/macos_packet_bridge_probe.swift': '5a11dd7ad9ee727f0e45232253a814ab445cd60af6a34d5fd76f2d6ed0f63f0f',
    'run_macos_native_vision.py': '8d1382602cf87080869ce32533191f09d934dbc1b5d0af0bf34c0e32ac3c4df1',
    'summarize_macos_native_tcp_utun.py': '90e22dda799f3a10bec99d2d873aea15a398e821fd1d056d87a24a0515c9261e',
    'test_macos_packet_bridge.sh': '274c8ea0aadce1419ab6f5491478062b620bdffb44ebaf21e5ef9f3d0a4a03ec',
}
PEERS = {
    'x86_64': ('Xray-macos-64.zip', 'feb840618e02b5df981a920f19b00222c5ff939dfde8e56ac2f7b2cf5a91e6da'),
    'arm64': ('Xray-macos-arm64-v8a.zip', 'c3557df4142391c5d10e9f05ef35bd7ed5ea0bb6e6d847eeb03ec350db2f130d'),
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def verify_runner():
    expected = dict(CI='true', GITHUB_ACTIONS='true', RUNNER_ENVIRONMENT='github-hosted',
                    GITHUB_REPOSITORY=REPOSITORY, GITHUB_REF='refs/heads/main',
                    GITHUB_WORKFLOW='macOS published Vision replay', GITHUB_JOB='macos-release-hour',
                    GITHUB_EVENT_NAME='workflow_dispatch', RUNNER_OS='macOS')
    require(all(os.environ.get(key) == value for key, value in expected.items()) and
            sys.platform == 'darwin' and os.geteuid() != 0 and
            {'ARM64': 'arm64', 'X64': 'x86_64'}.get(os.environ.get('RUNNER_ARCH')) == os.uname().machine,
            'Use the dedicated main workflow_dispatch job on GitHub-hosted macOS')


def verify_inputs():
    require((sdk.CORE_VERSION, sdk.REVISION) == (VERSION, 'r1') and VERSION == '26.12.22',
            'Publish the new SDKs and update the consumer pins first')
    source = ROOT / 'build/published_apple_runtime/macos'
    document = sdk.verify_archive('macos', source / 'XRay.xcframework.zip', source / 'manifest.json')
    sdk.verify_producer(ROOT, document['source_sha256'])
    sdk.verify_installed(ROOT, 'macos', document)
    subprocess.run(['shasum', '-a', '256', '-c', 'HEV-SHA256SUMS'], check=True, cwd=VENDOR)
    return dict(runtime_source='published', producer=sdk.HEAD, sdk_pins=sdk.PINS['macos'],
                core_version=VERSION, core_commit=sdk.CORE_COMMIT, signed_network_extension=False,
                xray=sdk.digest(XRAY / 'libXRay.a'), hev=sdk.digest(HEV / 'libhev-socks5-tunnel.a'),
                bridge=sdk.digest(PLUGIN / 'flutter_vless_macos/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift'))


def download(url, path, digest, limit):
    with urllib.request.urlopen(url, timeout=60) as response, path.open('xb') as stream:
        while chunk := response.read(1024 * 1024):
            require(stream.tell() + len(chunk) <= limit, 'Download exceeds its allowed size')
            stream.write(chunk)
    require(sdk.digest(path) == digest, f'Checksum mismatch for {path.name}')


def adapt_fixture(tools):
    # Update only the private copies. Preserve the Swift ownership checks,
    # including the exclusive host route, UID, architecture and default route.
    for name in FILES:
        require(sdk.digest(tools / name) == FILES[name], f'Unexpected fixture {name}')

    def edit(name, old, new):
        path = tools / name
        source = path.read_text()
        require(source.count(old) == 1, f'Unexpected guard in {name}')
        path.write_text(source.replace(old, new))

    launcher = 'run_macos_native_vision.py'
    native = 'fixtures/macos_native_tcp_utun_probe.swift'
    for name in (launcher, native):
        edit(name, 'refs/heads/fr/macos-connected-progress-cpu', 'refs/heads/main')
    edit(launcher, "not in ('macos-intel-desktop-vpn-soak', 'macos-released-default', 'macos-tcp-churn')",
         "!= 'macos-release-hour' or churn")
    edit(native, 'guard expected.allSatisfy', '''guard env["GITHUB_JOB"] == "macos-release-hour",
              env["GITHUB_WORKFLOW"] == "macOS published Vision replay",
              arguments.count == 6, arguments[0] == "--owned-vision", arguments[4] == "normal",
              ["--endpoint-steady", "--long-prepared-normal"].contains(arguments[5]),
              expected.allSatisfy''')
    edit(launcher, 'if args.calibrate_host:\n                capture.enter_context',
         "if args.calibrate_host or args.endpoint == 'steady':\n                capture.enter_context")
    # Keep the short and long samples subject to the same per-window progress checks.
    edit('summarize_macos_native_tcp_utun.py', 'soak = first == 2700 or long_normal or args.shipped_runtime',
         'soak = True')


def prepare(work, arch):
    tools = work / 'tool'
    (tools / 'fixtures').mkdir(parents=True)
    for name, digest in FILES.items():
        url = f'https://raw.githubusercontent.com/{REPOSITORY}/{HISTORY}/tool/{name}'
        download(url, tools / name, digest, 256 * 1024)
    adapt_fixture(tools)
    for name in ('run_apple_runtime_probe.py', 'test_protocol_runtime_matrix.py'):
        shutil.copyfile(ROOT / 'tool' / name, tools / name)
    for name in ('packages', 'example'):
        (work / name).symlink_to(ROOT / name, target_is_directory=True)
    peer, digest = PEERS[arch]
    download(f'https://github.com/XTLS/Xray-core/releases/download/v{VERSION}/{peer}',
             work / peer, digest, 128 * 1024 * 1024)
    with zipfile.ZipFile(work / peer) as archive:
        require(archive.namelist().count('xray') == 1, 'Expected one server CLI')
        archive.extract('xray', work)
    (work / 'xray').chmod(0o700)
    subprocess.run(['bash', tools / 'test_macos_packet_bridge.sh', HEV,
                    '--compile-native-tcp-utun', XRAY, work], check=True)
    return dict(history=HISTORY, fixtures=FILES, peer_archive=peer, peer_archive_sha256=digest,
                peer_cli=sdk.digest(work / 'xray'), probe=sdk.digest(work / 'probe'))


def gap_table(phases):
    """Split the observed gaps without changing the continuous delivery gate."""
    events = [(phase['phase'], event) for phase in phases
              for event in phase.get('longest_progress_gaps', [])]
    if not events:
        return []
    lines = ['', 'Up to eight progress gaps ≥250 ms per phase. Source lateness is relative to the '
             'pacing deadline. It can overlap earlier work. Time after generation includes send, '
             'transport and verification. Neither value is subtracted from the gap.', '',
             '|Phase|Block|End, s|Gap, ms|Source late, ms|Generation to verification, ms|',
             '|---|---:|---:|---:|---:|---:|']
    for phase, event in events:
        # A busy sender can overwrite its bounded timing history before the
        # reader catches up. Preserve the observed gap even without that record.
        generated = event.get('origin_generated_uptime_s')
        scheduled = event.get('origin_scheduled_uptime_s')
        late = after = '—'
        if generated is not None:
            after = f"{1000 * (event['client_verified_uptime_s'] - generated):.2f}"
            if scheduled is not None:
                late = f"{1000 * (generated - scheduled):.2f}"
        lines.append(f"|{phase}|{event['block_index']}|{event['verified_at_elapsed_s']:.3f}|"
                     f"{1000 * event['gap_s']:.2f}|{late}|{after}|")
    return lines


def audit(results, seconds):
    lines = (results / 'native-tcp-utun.log').read_text().splitlines()
    require(lines.count('MACOS_HEV_XRAY_VERSION=' + VERSION) == 2, 'Wrong embedded SDK version')
    samples = [json.loads(row) for row in (results / 'host-calibration.jsonl').read_text().splitlines()]
    require(len(samples) >= seconds // 30 - 1 and all(
        'error' not in row and row['datagrams'] == 4096 and row['sha256_bytes'] == 8388608 and
        row['socket_thread_cpu_ns'] > 0 and row['sha256_thread_cpu_ns'] > 0 for row in samples),
        'Insufficient independent host calibration')
    report = json.loads((results / 'native-tcp-utun.json').read_text())
    require(report['expected_phase_seconds'] == dict(first_connection=seconds, reconnected=10),
            'Wrong phase durations')
    require([row['phase'] for row in report['phases']] == ['first_connection', 'reconnected'],
            'Incomplete measurement phases')
    with (results / 'windows.csv').open('x', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=['phase', 'elapsed_s', 'window_s', 'verified_bytes', 'mbit_s',
                                                    'maximum_verified_progress_gap_s', 'rss_bytes', 'cpu_one_core_percent',
                                                    'remaining_cpu_one_core_percent', 'hev_cpu_one_core_percent'],
                                extrasaction='ignore')
        writer.writeheader()
        writer.writerows(report['windows'])
    table = ['|Phase|Verified bytes|Mbit/s|Longest gap, ms|CPU mean / peak, %|5s windows ≥50%|RSS first / last / peak, MiB|',
             '|---|---:|---:|---:|---:|---:|---:|']
    for row in report['phases']:
        windows = [w for w in report['windows'] if w['phase'] == row['phase']]
        cpu = [w['remaining_cpu_one_core_percent'] for w in windows]
        rss = [w['rss_bytes'] / 2**20 for w in windows]
        require(len(cpu) == report['expected_phase_seconds'][row['phase']] // 5 and
                all(math.isfinite(x) for x in cpu), 'Missing CPU measurements')
        table.append(f"|{row['phase']}|{row['verified_bytes']}|{row['mbit_s']:.5f}|"
                     f"{1000 * row['maximum_verified_progress_gap_s']:.2f}|"
                     f"{row['cpu_excluding_client_and_origin_percent']:.2f} / {max(cpu):.2f}|"
                     f"{sum(x >= 50 for x in cpu)}|{rss[0]:.2f} / {rss[-1]:.2f} / {max(rss):.2f}|")
    table.extend(gap_table(report['phases']))
    with Path(os.environ['GITHUB_STEP_SUMMARY']).open('a') as summary:
        summary.write('Published Xray + HEV on an owned utun. CPU excludes client and origin threads. '
                      'The fixture includes the Swift bridge and does not launch a signed Network Extension.\n\n')
        summary.write('\n'.join(table) + '\n')
    # Keep failed timing evidence visible even when the probe delivered all bytes.
    for row in report['phases'] + report['windows']:
        require(0 <= row['maximum_verified_progress_gap_s'] < 1,
                f"Progress gap outside [0, 1) seconds in {row['phase']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', required=True, type=int, choices=(180, 3600))
    seconds = parser.parse_args().seconds
    verify_runner()
    work, results = OUT / 'work', OUT / 'results'
    inputs = verify_inputs()
    details = prepare(work, os.uname().machine)
    (OUT / 'inputs.json').write_text(json.dumps({**inputs, **details}, indent=2) + '\n')
    flags = ['--long-prepared-normal', '--calibrate-host'] if seconds == 3600 else ['--endpoint', 'steady']
    command = [sys.executable, work / 'tool/run_macos_native_vision.py', '--profile', 'normal',
               '--core', work / 'xray', '--probe', work / 'probe', '--output', results, *flags]
    try:
        completed = subprocess.run(command)
    finally:
        require(verify_inputs() == inputs, 'SDK, HEV or bridge changed during the replay')
    if (results / 'native-tcp-utun.json').is_file():
        audit(results, seconds)
    else:
        raise ValueError('Missing native TCP receipts')
    completed.check_returncode()


if __name__ == '__main__':
    main()
