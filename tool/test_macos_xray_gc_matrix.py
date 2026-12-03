#!/usr/bin/env python3
"""Compare macOS Xray GC pressure across pinned loopback VLESS configurations."""

import argparse
from contextlib import suppress
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import signal
import subprocess
import sys


SCENARIOS = {
    'vision': ('vless-raw-reality-vision', False),
    'websocket-tls': ('vless-websocket-tls', False),
    'xhttp-h2-tls': ('vless-xhttp-h2-tls', False),
    'heavy-routing-round-robin': ('vless-websocket-tls', True),
}
HEAP_DOMAINS = 480_000
PROCESSORS = 4
PAYLOAD_BYTES_PER_SECOND = 5 * 1024**2
CONNECTIONS_PER_SECOND = 16
MINIMUM_MATCHED_RATE = 0.99
MINIMUM_PRESSURE_CYCLES_PER_SECOND = 5
MAXIMUM_PRESSURE_FRACTION = 0.25
ROLES = (
    ('stock-96-before', 'desktop-96-before', '96MiB'),
    ('stock-192', 'desktop-experimental', '192MiB'),
    ('stock-96-repeat', 'desktop-96-repeat', '96MiB'),
    ('candidate-192', 'desktop-single', '192MiB'),
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def executable_sha256(path):
    digest = hashlib.sha256()
    with path.open('rb') as binary:
        for chunk in iter(lambda: binary.read(1024**2), b''):
            digest.update(chunk)
    return digest.hexdigest()


def measure(args, case_directory, transport, balancer, *, candidate):
    stage = case_directory / ('candidate-192' if candidate else 'stock-policy-comparison')
    command = [
        sys.executable, str(Path(__file__).with_name('measure_macos_xray_gc.py')),
        '--xray', str(args.core), '--transport', transport,
        '--seconds', str(args.seconds), '--heap-domains', str(HEAP_DOMAINS),
        '--gomaxprocs', str(PROCESSORS), '--output', str(stage),
    ]
    if balancer:
        command.append('--balancer')
    if candidate:
        command.extend(('--client-xray', str(args.candidate_core), '--only-limit', '192'))
    else:
        command.extend(('--compare-desktop-limit-mib', '192'))
    legs = 1 if candidate else 3
    with stage.with_suffix('.log').open('x') as log:
        with subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, start_new_session=True) as child:
            try:
                status = child.wait(timeout=legs * (args.seconds + 90))
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                # The session was created for this invocation and owns its loopback peers.
                if child.poll() is None:
                    with suppress(ProcessLookupError):
                        os.killpg(child.pid, signal.SIGKILL)
                raise
    require(status == 0, f'{stage.name} exited with status {status}. See {stage.with_suffix(".log").name}.')
    report = json.loads((stage / 'report.json').read_text())
    require(isinstance(report, list) and len(report) == legs, f'{stage.name} produced an incomplete report')
    return report


def qualify_leg(args, raw, role, transport, balancer, binary_hashes):
    label, policy, budget = role
    client = args.candidate_core if label == 'candidate-192' else args.core
    require(raw['policy'] == policy and raw['memory_limit'] == budget and raw['gogc'] == 100,
            f'{label} used unexpected Go settings')
    require(Path(raw['xray_client_executable']).resolve() == client and
            Path(raw['xray_server_executable']).resolve() == args.core, f'{label} used unexpected binaries')
    require(raw['xray_client_binary']['sha256'] == binary_hashes[client] and
            raw['xray_server_binary']['sha256'] == binary_hashes[args.core], f'{label} used changed Xray bytes')
    require(raw['transport'] == transport and raw['balancer'] == ('roundRobin' if balancer else None),
            f'{label} used unexpected routing or transport')
    require(raw['synthetic_heap_domains'] == HEAP_DOMAINS and raw['gomaxprocs'] == PROCESSORS,
            f'{label} used different routing pressure or Go parallelism')
    verified_bytes = args.seconds * PAYLOAD_BYTES_PER_SECOND
    connections = args.seconds * CONNECTIONS_PER_SECOND
    require(raw['verified_bytes'] == verified_bytes and raw['new_connections'] == connections,
            f'{label} did not verify {verified_bytes} bytes and {connections} sessions')
    windows = raw['windows']
    require(len(windows) == math.ceil(args.seconds / 5) and
            all(window['verified_bytes'] > 0 and window['window_s'] > 0 for window in windows) and
            sum(window['verified_bytes'] for window in windows) == verified_bytes,
            f'{label} reported an empty or incomplete transfer window')
    if balancer:
        endpoints = raw['endpoints']
        require(len(endpoints) == 2 and all(endpoint['connections'] == connections // 2 and
                endpoint['verified_bytes'] == verified_bytes // 2 for endpoint in endpoints.values()),
                f'{label} did not balance the verified payload evenly over two endpoints')
    seconds, rate, cpu, rss = (raw[name] for name in (
        'seconds', 'mbit_s', 'client_cpu_percent_one_core', 'client_rss_peak_mib',
    ))
    cycles = raw['client_gc_events_during_run']
    require(all(math.isfinite(value) for value in (seconds, rate, cpu, rss)) and
            seconds >= args.seconds * 0.98 and rate >= 40.5 and cpu >= 0 and rss > 0
            and isinstance(cycles, int) and cycles >= 0, f'{label} returned invalid runtime measurements')
    return {
        'leg': label, 'go_memory_limit': budget, 'seconds': seconds,
        'verified_bytes': verified_bytes, 'connections': connections, 'mbit_s': rate,
        'cpu_mean_pct_one_core': cpu, 'cpu_peak_pct_one_core': max(w['cpu_percent_one_core'] for w in windows),
        'rss_peak_mib': rss, 'gc_cycles': cycles, 'gc_cycles_per_second': cycles / seconds,
        'median_heap_after_gc_mib': raw['median_heap_after_gc_mib'],
        'windows': len(windows), 'endpoints': raw['endpoints'] if balancer else {},
    }


def pressure_failures(legs):
    first, roomy, repeated, candidate = legs
    rates = [leg['mbit_s'] for leg in legs]
    failures = []
    if min(rates) / max(rates) < MINIMUM_MATCHED_RATE:
        failures.append('Measured throughput differed by more than 1% across matched legs.')
    control_gc_rate = min(first['gc_cycles_per_second'], repeated['gc_cycles_per_second'])
    controls = (first, repeated)
    if control_gc_rate < MINIMUM_PRESSURE_CYCLES_PER_SECOND or any(
        leg['median_heap_after_gc_mib'] is None or leg['median_heap_after_gc_mib'] <= 96 for leg in controls
    ):
        failures.append('Both 96 MiB controls must reproduce pressure with reachable heap above the budget.')
    gc_ceiling = MAXIMUM_PRESSURE_FRACTION * control_gc_rate
    if roomy['gc_cycles_per_second'] > gc_ceiling:
        failures.append('The 192 MiB control did not suppress at least 75% of the GC cycles per second.')
    if candidate['gc_cycles_per_second'] > min(gc_ceiling, max(1, 2 * roomy['gc_cycles_per_second'])):
        failures.append('The candidate restored frequent GC under the 192 MiB budget.')
    return failures


def render_report(report):
    lines = [
        '# macOS loopback Xray GC regression',
        '',
        f"Xray 26.11.9 on {report['host_arch']}. {report['requested_seconds']} seconds per leg. "
        '5 MiB/s offered, 16 connections/s, 480,000 synthetic routing domains, GOMAXPROCS 4.',
        '',
        '| Case | Leg | Time, s | Speed, Mbit/s | Verified MiB | CPU mean/peak, % of one core | RSS peak, MiB | GC cycles (per s) |',
        '|---|---|---:|---:|---:|---:|---:|---:|',
    ]
    for scenario in report['scenarios']:
        for leg in scenario['legs']:
            lines.append(
                f"| {scenario['case']} | {leg['leg']} | {leg['seconds']:.2f} | {leg['mbit_s']:.2f} | "
                f"{leg['verified_bytes'] / 1024**2:.0f} | {leg['cpu_mean_pct_one_core']:.2f}/"
                f"{leg['cpu_peak_pct_one_core']:.2f} | {leg['rss_peak_mib']:.2f} | "
                f"{leg['gc_cycles']} ({leg['gc_cycles_per_second']:.2f}) |"
            )
    lines.extend(('', 'CPU and RSS are recorded as measurements. The gates compare exact payload, '
                     'throughput, nonempty windows, and GC collection frequency.'))
    for scenario in report['scenarios']:
        for failure in scenario['failures']:
            lines.append(f"- **{scenario['case']}** {failure}")
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--core', type=Path, required=True, help='Stock Xray executable for server and control legs')
    parser.add_argument('--candidate-core', type=Path, required=True, help='Patched Xray executable for candidate legs')
    parser.add_argument('--seconds', type=int, default=15, help='Duration of each measurement leg, from 5 to 600')
    parser.add_argument('--output', type=Path, required=True, help='New directory for the matrix and raw measurements')
    parser.add_argument('--case', choices=SCENARIOS, help='Run one configuration instead of the full matrix')
    args = parser.parse_args()
    args.core = args.core.resolve()
    args.candidate_core = args.candidate_core.resolve()
    require(5 <= args.seconds <= 600, 'Duration must be between 5 and 600 seconds')
    for binary in (args.core, args.candidate_core):
        require(binary.is_file() and os.access(binary, os.X_OK), f'Xray executable unavailable: {binary}')
    binary_hashes = {binary: executable_sha256(binary) for binary in (args.core, args.candidate_core)}
    stock_sha, candidate_sha = binary_hashes[args.core], binary_hashes[args.candidate_core]
    require(stock_sha != candidate_sha, 'The control and candidate must be different Xray binaries')
    args.output = args.output.resolve()
    args.output.mkdir(parents=True)
    report = {
        'host_arch': platform.machine(), 'requested_seconds': args.seconds,
        'stock_sha256': stock_sha, 'candidate_sha256': candidate_sha,
        'heap_domains': HEAP_DOMAINS, 'gomaxprocs': PROCESSORS,
        'gates': {
            'minimum_matched_rate_ratio': MINIMUM_MATCHED_RATE,
            'minimum_96_mib_gc_cycles_per_second': MINIMUM_PRESSURE_CYCLES_PER_SECOND,
            'maximum_192_mib_to_96_mib_gc_rate_ratio': MAXIMUM_PRESSURE_FRACTION,
        },
        'scenarios': [],
    }
    selected = (args.case,) if args.case else SCENARIOS
    for name in selected:
        transport, balancer = SCENARIOS[name]
        scenario = {'case': name, 'transport': transport, 'round_robin': balancer, 'legs': [], 'failures': []}
        report['scenarios'].append(scenario)
        case_directory = args.output / name
        case_directory.mkdir()
        print(f'Measuring {name}', flush=True)
        try:
            stock = measure(args, case_directory, transport, balancer, candidate=False)
            for role, raw in zip(ROLES[:3], stock):
                scenario['legs'].append(qualify_leg(args, raw, role, transport, balancer, binary_hashes))
            patched, = measure(args, case_directory, transport, balancer, candidate=True)
            scenario['legs'].append(qualify_leg(args, patched, ROLES[-1], transport, balancer, binary_hashes))
            scenario['failures'].extend(pressure_failures(scenario['legs']))
        except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
            scenario['failures'].append(str(error))
        scenario['passed'] = not scenario['failures']
        print(f'{name}: {"PASS" if scenario["passed"] else "FAIL"}', flush=True)
        (args.output / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
        (args.output / 'summary.md').write_text(render_report(report))
    return 0 if all(case['passed'] for case in report['scenarios']) else 1


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
