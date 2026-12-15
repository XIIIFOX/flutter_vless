#!/usr/bin/env python3
"""Check the dedicated Darwin TCP benchmark and preserve its raw measurements."""
import argparse
import json
import math
from pathlib import Path


parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('output', type=Path)
parser.add_argument('probe_status', type=int)
parser.add_argument('first', type=int)
parser.add_argument('reconnect', type=int)
parser.add_argument('--legacy-30', action='store_true', help='Reanalyze older GOGC=10 / 30 MiB runs')
parser.add_argument('--vision', choices=('normal', 'pressure'), help='Verify the dedicated owned Vision profile')
parser.add_argument('--endpoint', choices=('default', 'nodelay', 'steady'), help='Check a separate diagnostic and ten-second reconnect')
parser.add_argument('--study-mtu', type=int, choices=(4000, 8000))
parser.add_argument('--shipped-runtime', action='store_true', help='Verify the published HEV and Xray comparison')
parser.add_argument('--long-shipped-normal', action='store_true', help='Verify the one-hour published normal profile')
parser.add_argument('--long-prepared-normal', action='store_true', help='Verify the one-hour prepared normal profile')
args = parser.parse_args()
if args.study_mtu and not (args.endpoint == 'steady' or (args.long_prepared_normal and args.study_mtu == 8000)):
    parser.error('An experimental MTU requires an endpoint replay or candidate hour')
if args.legacy_30 and args.vision:
    parser.error('The legacy policy is only available for the original native TCP fixture')
if args.shipped_runtime and not args.vision:
    parser.error('The published runtime comparison requires a Vision profile')
if args.long_shipped_normal and not (args.shipped_runtime and args.vision == 'normal'):
    parser.error('The long normal mode requires the published normal Vision profile')
if args.long_prepared_normal and (args.shipped_runtime or args.vision != 'normal'):
    parser.error('The long prepared mode requires the prepared normal Vision profile')
long_normal = args.long_shipped_normal or args.long_prepared_normal
if args.endpoint and (args.vision != 'normal' or long_normal or args.shipped_runtime):
    parser.error('Endpoint mode requires the normal released fixture')
if args.vision:
    if args.endpoint:
        expected_durations = (180, 10) if args.endpoint == 'steady' else (10, 10)
    elif long_normal:
        expected_durations = 3600, 10
    elif args.shipped_runtime:
        expected_durations = (90, 10) if args.vision == 'pressure' else (600, 10)
    else:
        expected_durations = (2700, 10) if args.vision == 'pressure' else (30, 5)
    if (args.first, args.reconnect) != expected_durations:
        parser.error('The Vision profile has fixed transfer and reconnect durations')
output, probe_status, first, reconnect = args.output, args.probe_status, args.first, args.reconnect
expected_policy = ('gogc=10 gomemlimit_bytes=31457280' if args.legacy_30 else
                   'gogc=100 gomemlimit_bytes=201326592')
soak = first == 2700 or long_normal or args.shipped_runtime
MIB = 1024**2
runner_receipt = output / 'runner.txt'
runner_arch = next(iter(runner_receipt.read_text().splitlines()), None) if runner_receipt.is_file() else None
lines = (output / 'native-tcp-utun.log').read_text().splitlines()
invalid_receipts = 0


def numeric(row, *keys):
    return all(type(row.get(key)) in (int, float) and math.isfinite(row[key]) for key in keys)


def receipts(prefix):
    global invalid_receipts
    parsed = []
    for line in lines:
        if line.startswith(prefix):
            try:
                row = json.loads(line[len(prefix):])
                if not isinstance(row, dict):
                    raise ValueError('Expected object')
                parsed.append(row)
            except ValueError:
                invalid_receipts += 1
    return parsed


def adaptive_policy_verified(row):
    prefix = 'gogc=100 gomemlimit_bytes='
    policy = row.get('core_memory_policy', '')
    suffix = policy[len(prefix):]
    if not policy.startswith(prefix) or not suffix.isascii() or not suffix.isdecimal():
        return False
    limit = int(suffix)
    return 192 * MIB <= limit <= 384 * MIB and limit % (32 * MIB) == 0

rows = receipts('MACOS_NATIVE_TCP_RESULT=')
windows = receipts('MACOS_HEV_PERF=')
route_cleanup = receipts('MACOS_NATIVE_TCP_ROUTE_CLEANUP=')
hev_exits = receipts('MACOS_NATIVE_TCP_HEV_EXIT=')
first_failures = receipts('MACOS_NATIVE_TCP_FIRST_FAILURE=')
failed_phases = receipts('MACOS_NATIVE_TCP_FAILED_PHASE=')
measurements = receipts('MACOS_NATIVE_TCP_MEASUREMENT=')
pass_marker = 'PASS native Darwin TCP, exact forwarding and reconnect, owned host route restored'
route_checks = ('closed_owned_fd', 'test_route_restored', 'default_ipv4_restored')
routes_restored = (len(route_cleanup) == 1 and route_cleanup[0].get('close_errno') == 0 and
                   all(route_cleanup[0].get(key) is True for key in route_checks))
phases = {'first_connection': first, 'reconnected': reconnect}
bytes_per_second = 5 * 1024**2
transfer_verified = ([row.get('phase') for row in rows] == list(phases) and
                     [row.get('verified_bytes') for row in rows] == [s * bytes_per_second for s in phases.values()])
if args.shipped_runtime:
    expected_policy = None
    memory_policy_verified = None
    policy_evidence_valid = (len(rows) == len(phases) and all(
        row.get('runtime_variant') == 'published' and row.get('tunnel_mtu') == 1500 and
        all(key in row and row[key] is None for key in ('core_memory_policy', 'go_runtime_start', 'go_runtime_end')) and
        row.get('go_runtime_windows') == [] for row in rows))
elif args.vision == 'pressure':
    expected_policy = 'gogc=100, adaptive memory limit in 32 MiB steps from 192 to 384 MiB'
    memory_policy_verified = len(rows) == len(phases) and all(adaptive_policy_verified(row) for row in rows)
    policy_evidence_valid = memory_policy_verified
else:
    memory_policy_verified = (len(rows) == len(phases) and
                              all(row.get('core_memory_policy') == expected_policy for row in rows))
    policy_evidence_valid = memory_policy_verified
    if args.long_prepared_normal or args.endpoint:
        policy_evidence_valid = memory_policy_verified and [row.get('phase') for row in rows] == list(phases) and all(
            row.get('runtime_variant') == 'prepared' and row.get('tunnel_mtu') == (args.study_mtu or 4000) and
            all(isinstance(row.get(key), dict) for key in ('go_runtime_start', 'go_runtime_end')) and
            isinstance(row.get('go_runtime_windows'), list) and
            len(row['go_runtime_windows']) == phases[row['phase']] // 60 for row in rows)
performance_verified = transfer_verified and all(
    numeric(row, 'mbit_s', 'maximum_verified_progress_gap_s') and
    abs(row['mbit_s'] - 41.94304) <= 0.4194304 and 0 <= row['maximum_verified_progress_gap_s'] < 1 for row in rows)
worker_lifecycle_verified = ([row.get('phase') for row in hev_exits] == list(phases) and
                             all(row.get('result') == 0 and row.get('stop_requested') is True for row in hev_exits))
report = {
    'scope': 'hosted macOS kernel TCP, owned utun and production HEV/Swift bridge',
    'runner_arch': runner_arch,
    'signed_network_extension': False,
    'exact_owned_host_route_restored': routes_restored,
    'expected_phase_seconds': phases,
    'exact_transfer_verified': transfer_verified,
    'expected_core_memory_policy': expected_policy,
    'core_memory_policy_verified': memory_policy_verified,
    'core_memory_policy_availability': 'unavailable_in_published_sdk' if args.shipped_runtime else 'instrumented',
    'runtime_variant_verified': policy_evidence_valid,
    'throughput_and_gap_verified': performance_verified,
    'worker_lifecycle_verified': worker_lifecycle_verified,
    'client_tcp_info_scope': 'Kernel counters for the bound client socket; exact application bytes are separate',
    'probe_status': probe_status,
    'phases': rows,
    'phase_measurements_before_gates': measurements,
    'windows': windows,
    'diagnostics': dict(hev_exits=hev_exits, first_failures=first_failures, failed_phases=failed_phases,
                        route_cleanup=route_cleanup, invalid_receipts=invalid_receipts),
}
continuity_verified = True
if soak or args.vision:
    continuity_verified = [row.get('phase') for row in windows] == [p for p, s in phases.items() for _ in range(s // 5)]
    for phase in phases:
        previous = 0
        for row in (row for row in windows if row.get('phase') == phase):
            if not numeric(row, 'window_s', 'elapsed_s', 'verified_bytes', 'rss_bytes') or (
                    soak and not numeric(row, 'maximum_verified_progress_gap_s')):
                continuity_verified = False
                continue
            duration, elapsed = row['window_s'], row['elapsed_s']
            continuity_verified &= (duration > 0 and math.isclose(elapsed - previous, duration, abs_tol=0.001) and
                                    row['verified_bytes'] == 5 * bytes_per_second and row['rss_bytes'] > 0 and
                                    (not soak or 0 <= row['maximum_verified_progress_gap_s'] < 1))
            previous = elapsed

    def cpu_summary(samples, field):
        if not samples or any(not numeric(row, 'window_s', field) or row['window_s'] <= 0 for row in samples):
            return None
        total = sum(row['window_s'] for row in samples)
        peak = max(row[field] for row in samples)
        tail_seconds = min(total, 60)
        remaining, tail_cpu = tail_seconds, 0
        for row in reversed(samples):
            overlap = min(row['window_s'], remaining)
            tail_cpu += row[field] * overlap
            remaining -= overlap
            if remaining <= 0:
                break
        return dict(mean=sum(row[field] * row['window_s'] for row in samples) / total,
                    last_60s=tail_cpu / tail_seconds, last_window_coverage_s=tail_seconds, peak=peak,
                    windows_ge_50=sum(row[field] >= 50 for row in samples), windows=len(samples))

    steady = [row for row in windows if row.get('phase') == 'first_connection']
    residual = cpu_summary(steady, 'remaining_cpu_one_core_percent')
    cpu_complete = (len(steady) == first // 5 and residual is not None and
                    (not soak or residual['last_window_coverage_s'] >= 60))
    report['verified_continuity'] = bool(continuity_verified)
    report['cpu'] = {
        'unit': 'percent of one core',
        'residual_scope': 'process minus client and origin, includes utun adapter',
        'whole_process': cpu_summary(steady, 'cpu_one_core_percent'),
        'residual': residual,
        'target_percent': 50,
        'residual_mean_and_last_60s_below_target': (
            residual['mean'] < 50 and residual['last_60s'] < 50 if cpu_complete else None),
    }
vision_verified = True
if args.vision:
    peer_path = output / 'vision-peer.json'
    peer_receipt = json.loads(peer_path.read_text()) if peer_path.is_file() else {}
    expected_transport = 'vless-raw-reality-vision'
    vision_verified = (len(rows) == len(phases) and all(row.get('transport') == expected_transport and
                                                      row.get('inner_tls') is False for row in rows) and
                       peer_receipt.get('transport') == expected_transport and peer_receipt.get('inner_tls') is False and
                       peer_receipt.get('profile') == args.vision and
                       peer_receipt.get('owned_peer_verified_acceptances') == len(phases) and
                       peer_receipt.get('peer_alive_at_probe_exit') is True)
    pressure_verified = None
    if args.vision == 'pressure' and not args.shipped_runtime:
        primary = next((row for row in rows if row.get('phase') == 'first_connection'), {})
        runtime = primary.get('go_runtime_windows', [])
        pressure_verified = (any(row.get('memory_limit_bytes', 0) > 192 * MIB for row in runtime) and
                             any(row.get('heap_live_bytes', 0) > 192 * MIB for row in runtime))
        vision_verified &= pressure_verified
    if args.shipped_runtime or args.long_prepared_normal:
        vision_verified &= peer_receipt.get('synthetic_heap_domains') == (770000 if args.vision == 'pressure' else 0)
    if args.endpoint:
        vision_verified &= all(row.get('origin_nodelay') is (args.endpoint == 'nodelay') and
                               0 < len(row.get('endpoint_tail_events', [])) <= 256 for row in rows)
    report['vision'] = {'peer': peer_receipt, 'verified': vision_verified, 'pressure_verified': pressure_verified}
(output / 'native-tcp-utun.json').write_text(json.dumps(report, indent=2) + '\n')
if (probe_status or invalid_receipts or first_failures or failed_phases or
    not (routes_restored and worker_lifecycle_verified and lines.count(pass_marker) == 1 and
         policy_evidence_valid and performance_verified and continuity_verified and vision_verified)):
    raise SystemExit('Native TCP did not qualify; raw windows and ownership receipts were retained.')

if (soak or args.vision) and report['cpu']['residual_mean_and_last_60s_below_target'] is not True:
    raise SystemExit('Residual CPU exceeded the 50% target or the final minute is incomplete.')
