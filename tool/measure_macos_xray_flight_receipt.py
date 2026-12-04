#!/usr/bin/env python3
"""Verify a fixed-policy macOS Vision flight-recorder experiment offline."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import stat
from statistics import median
import subprocess
import tempfile

from measure_macos_xray_gc import BLOCK_BYTES, FLOWS, MIB, SLOTS_PER_SECOND

LEGS = ('flight-off-before', 'flight-on', 'flight-off-repeat')
RSS_BUDGET_MIB = 8


def require(condition, message):
    if not condition:
        raise ValueError(message)


def rss_receipt(legs):
    """Use a separate baseline per process, preferably before tracing starts."""
    pre_arm = [leg['flight_recorder'].get('rss_before_arm_mib') for leg in legs]
    has_pre_arm = any(value is not None for value in pre_arm)
    require(not has_pre_arm or all(value is not None for value in pre_arm), 'Mixed RSS baselines')
    baselines = pre_arm if has_pre_arm else [leg['minutes'][0]['rss_start_mib'] for leg in legs]
    starts = [leg['minutes'][0]['rss_start_mib'] for leg in legs]
    peaks = [leg['client_rss_peak_mib'] for leg in legs]
    require(all(math.isfinite(value) and value > 0 for value in baselines + starts + peaks)
            and all(peak >= start for peak, start in zip(peaks, starts)), 'Invalid RSS samples')
    growth = [max(0, peak - baseline) for peak, baseline in zip(peaks, baselines)]
    difference = growth[1] - median((growth[0], growth[2]))
    return {
        'basis': 'before_arm' if has_pre_arm else 'traffic_start_legacy',
        'peak_growth_delta_mib': difference,
        'within_budget': difference <= RSS_BUDGET_MIB,
        'legs': [
            {'policy': leg['policy'], 'baseline_mib': baseline, 'traffic_start_mib': start,
             'peak_mib': peak, 'peak_growth_mib': increase, 'traffic_only_growth_mib': peak - start}
            for leg, baseline, start, peak, increase in zip(legs, baselines, starts, peaks, growth)
        ],
    }


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_trials(root, legs):
    require([leg['policy'] for leg in legs] == list(LEGS), 'Expected the complete off/on/off series')
    require([leg['flight_recorder']['enabled'] for leg in legs] == [False, True, False],
            'Recorder policy differs from the requested comparison')
    require(all(leg['https_inside_tunnel'] and leg['transport'] == 'vless-raw-reality-vision'
                and leg['balancer'] is None for leg in legs), 'Expected one Vision peer and HTTPS payloads')
    before = legs[0]
    settings = ('gogc', 'memory_limit', 'gomaxprocs', 'synthetic_heap_domains')
    require(all(leg[key] == before[key] for leg in legs for key in settings), 'Unmatched runtime policy')
    require(before['gogc'] == 100, 'Expected one fixed GOGC 100 policy')
    digest = before['xray_client_binary']['sha256']
    require(all(leg[side]['sha256'] == digest for leg in legs
                for side in ('xray_client_binary', 'xray_server_binary')), 'Binary changed within the series')

    slots_per_second = FLOWS * SLOTS_PER_SECOND
    seconds, remainder = divmod(before['new_connections'], slots_per_second)
    require(remainder == 0 and 60 <= seconds <= 2700, 'Invalid scheduled duration')
    for leg in legs:
        windows = leg['windows']
        require(seconds * 0.99 <= leg['seconds'] <= seconds * 1.01, 'Unmatched elapsed time')
        require(leg['new_connections'] == slots_per_second * seconds
                and leg['verified_bytes'] == BLOCK_BYTES * slots_per_second * seconds,
                'Incomplete exact payload verification')
        require(len(windows) == (seconds + 4) // 5 and all(window['verified_bytes'] > 0 for window in windows)
                and sum(window['verified_bytes'] for window in windows) == leg['verified_bytes'],
                'Incomplete per-window traffic')
        require(file_hash(root / leg['policy'] / 'client.json') == leg['client_config_sha256']
                == before['client_config_sha256'], 'Client configuration changed')
    for filename in ('fixture-peer-1.json', 'reality-target.json'):
        require(len({file_hash(root / leg / filename) for leg in LEGS}) == 1, 'Peer configuration changed')
    for label, leg in zip(LEGS, legs):
        if not leg['flight_recorder']['enabled']:
            require(leg['flight_recorder']['bytes'] == 0 and not (root / label / 'event.trace').exists(),
                    'Disabled recorder produced a trace')
    return {key: before[key] for key in settings}


def trace_receipt(root, go, active):
    trace = root / LEGS[1] / 'event.trace'
    metadata = trace.lstat()
    require(stat.S_ISREG(metadata.st_mode) and stat.S_IMODE(metadata.st_mode) == 0o600,
            'Expected a private regular trace file')
    require(0 < metadata.st_size <= 4 * MIB and metadata.st_size == active['flight_recorder']['bytes'],
            'Trace size is beyond the recorder cap or differs from the receipt')
    earliest = latest = trigger = None
    marks = []
    with tempfile.TemporaryFile(mode='w+t', dir=root) as parsed:
        subprocess.run([go, 'tool', 'trace', '-d=parsed', str(trace)], check=True, stdout=parsed, timeout=90)
        parsed.seek(0)
        for line in parsed:
            match = re.search(r'\bTime=(\d+)', line)
            if not match:
                continue
            tick = int(match[1])
            earliest = min(earliest, tick) if earliest is not None else tick
            latest = max(latest, tick) if latest is not None else tick
            if 'Category="owned-vision-fixture"' in line and 'Message="capture-trigger"' in line:
                require(trigger is None, 'Repeated capture marker')
                trigger = tick
            if 'RangeEnd ' in line and 'Name="GC concurrent mark phase"' in line:
                marks.append(tick)
    require(earliest is not None and trigger is not None and earliest < trigger <= latest,
            'Trace lacks the capture marker or timed history')
    return {'bytes': metadata.st_size, 'sha256': file_hash(trace),
            'lookback_seconds': (trigger - earliest) / 1e9,
            'completed_gc_marks_before_trigger': sum(earliest <= tick < trigger for tick in marks),
            'capture_and_stop_elapsed_ms': active['flight_recorder']['capture_and_stop_elapsed_ms']}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='Private output of measure_macos_xray_gc.py --compare-flight-trace')
    parser.add_argument('--go', default='go', help='Go toolchain that built the instrumented binary')
    args = parser.parse_args()
    root = args.directory.resolve()
    try:
        legs = json.loads((root / 'report.json').read_text())
        settings = validate_trials(root, legs)
        rss = rss_receipt(legs)
        trace = trace_receipt(root, args.go, legs[1])
        rates = [leg['mbit_s'] for leg in legs]
        cpu = [leg['client_cpu_percent_one_core'] for leg in legs]
        require(all(math.isfinite(value) and value > 0 for value in rates)
                and all(math.isfinite(value) and value >= 0 for value in cpu), 'Invalid resource measurement')
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f'{error}\n')

    ratio = min(rates) / max(rates)
    cpu_delta = cpu[1] - median((cpu[0], cpu[2]))
    offered_mbps = BLOCK_BYTES * FLOWS * SLOTS_PER_SECOND * 8 / 1e6
    checks = {'throughput': ratio >= 0.99 and min(rates) >= 0.99 * offered_mbps, 'cpu': cpu_delta <= 3,
              'rss_growth': rss['within_budget'], 'trace_lookback': trace['lookback_seconds'] >= 20}
    payload = [{'policy': leg['policy'], 'bytes': leg['verified_bytes'],
                'connections': leg['new_connections'], 'positive_windows': len(leg['windows']),
                'gc_cycles': leg['client_gc_events_during_run']} for leg in legs]
    receipt = {'settings': settings, 'binary_sha256': legs[0]['xray_client_binary']['sha256'],
               'offered_mbps': offered_mbps, 'payload': payload, 'mbit_s': rates, 'rate_ratio': ratio,
               'cpu_percent_one_core': cpu, 'cpu_delta_percentage_points': cpu_delta,
               'rss': rss, 'trace': trace, 'checks': checks}
    print(json.dumps(receipt, indent=2))
    return 0 if all(checks.values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
