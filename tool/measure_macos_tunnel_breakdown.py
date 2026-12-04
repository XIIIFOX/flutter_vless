#!/usr/bin/env python3
"""Run ordered loopback HEV and Xray cases on one macOS runner."""

import argparse
import json
import math
import os
from pathlib import Path
import re
import signal
from statistics import median
import subprocess
import sys

from run_apple_runtime_probe import stop_owned


MIB = 1024 * 1024
RATE_MIB = 5
DEFAULT_MTU = 1500
FIXTURE_MTUS = (DEFAULT_MTU, 4000)
CPU_TARGET_PERCENT = 50
MIN_RATE_RATIO = 0.99
POLICIES = ('hev', 'xray-default', 'xray-limited', 'xray-desktop')
GO_MEMORY_POLICIES = {'xray-limited': 'gogc=10 gomemlimit_bytes=31457280',
                      'xray-desktop': 'gogc=100 gomemlimit_bytes=100663296'}
CPU_FIELDS = {
    'process': 'cpu_one_core_percent',
    'client': 'client_cpu_one_core_percent',
    'origin': 'origin_cpu_one_core_percent',
    'hev': 'hev_cpu_one_core_percent',
}
MEASUREMENT_PREFIX = 'MACOS_HEV_PERF='
KQUEUE_PROFILE_PREFIX = 'HEV_KQUEUE_PROFILE='
COMPONENTS = (*CPU_FIELDS, 'residual_without_hev')


def read_cases(value):
    cases = []
    for token in value.split(','):
        parts = token.strip().split(':')
        if (len(parts) not in (2, 3) or parts[0] not in POLICIES or parts[1] not in ('1', '2') or
                (len(parts) == 3 and parts[2] not in ('1500', '4000'))):
            raise argparse.ArgumentTypeError('Cases use policy:ack[:mtu], with ACK 1 or 2 and MTU 1500 or 4000')
        mtu = int(parts[2]) if len(parts) == 3 else DEFAULT_MTU
        cases.append((parts[0], int(parts[1]), mtu))
    return cases


def require(qualified, message):
    if not qualified:
        raise ValueError(message)


def fixture_mss(mtu, advertised_mss=None):
    require(mtu in FIXTURE_MTUS, 'Fixture MTU must be 1500 or 4000')
    maximum = mtu - 40  # IPv4 and TCP headers without options.
    if advertised_mss is None:
        return maximum
    require(536 <= advertised_mss <= maximum, 'Fixture MSS exceeds the permitted IPv4 TCP payload range')
    return advertised_mss


def numeric(row, name):
    value = row.get(name)
    require(type(value) in (int, float) and math.isfinite(value), f'Invalid measurement: {name}')
    return value


def read_windows(log_path, policy, segments, seconds, *, mtu=DEFAULT_MTU, rate_mib=RATE_MIB, calibrate=False,
                 advertised_mss=None, verify_memory_policy=False, verify_tcp_ack=False, ack_batch_limit=None):
    lines = log_path.read_text(encoding='utf-8').splitlines()
    for name, value in (('SOAK_POLICY', policy), ('FIXTURE_MSS', fixture_mss(mtu, advertised_mss)), ('FIXTURE_SEGMENTS_PER_ACK', segments)):
        prefix = f'MACOS_HEV_{name}='
        require([line for line in lines if line.startswith(prefix)] == [f'{prefix}{value}'], f'Unexpected {name} marker')
    mtu_markers = [line for line in lines if line.startswith('MACOS_HEV_FIXTURE_MTU=')]
    if mtu_markers or mtu != DEFAULT_MTU:
        require(mtu_markers == [f'MACOS_HEV_FIXTURE_MTU={mtu}'], 'Missing or unexpected fixture MTU marker')
    rate_markers = [line for line in lines if line.startswith('MACOS_HEV_FIXTURE_RATE_MIB=')]
    if rate_markers or rate_mib != RATE_MIB:
        require(rate_markers == [f'MACOS_HEV_FIXTURE_RATE_MIB={rate_mib}'], 'Missing or unexpected fixture rate marker')
    if ack_batch_limit is not None:
        marks = [line for line in lines if line.startswith('MACOS_HEV_FIXTURE_ACK_BATCH_LIMIT=')]
        require(marks == [f'MACOS_HEV_FIXTURE_ACK_BATCH_LIMIT={ack_batch_limit}'], 'Unexpected ACK delivery mode')
    require(lines.count('PASS sustained macOS HEV traffic, idle and restart') == 1, 'No complete transfer receipt')
    versions = [line for line in lines if line.startswith('MACOS_HEV_XRAY_VERSION=')]
    if policy == 'hev':
        require(not versions, 'HEV control unexpectedly ran Xray')
    else:
        require(versions == ['MACOS_HEV_XRAY_VERSION=26.11.9'] * 2, 'Unexpected embedded Xray version or missing restart')
    memory_prefix = 'MACOS_HEV_XRAY_MEMORY_POLICY='
    memory_markers = [line[len(memory_prefix):] for line in lines if line.startswith(memory_prefix)]
    if policy == 'xray-desktop' or verify_memory_policy or memory_markers:
        expected = GO_MEMORY_POLICIES.get(policy)
        require(expected is not None and memory_markers == [expected] * 2,
                'Unexpected effective Go memory policy or missing restart attestation')
    first_packets = [re.fullmatch(r'MACOS_HEV_FIRST_PACKET phase=(steady|restarted) ms=([0-9]+)', line)
                     for line in lines if line.startswith('MACOS_HEV_FIRST_PACKET')]
    require(len(first_packets) == 2 and all(first_packets), 'Missing initial or restarted packet receipt')
    require([match[1] for match in first_packets] == ['steady', 'restarted'] and
            all(int(match[2]) < 5000 for match in first_packets), 'Invalid initial or restarted packet time')
    rows = [json.loads(line[len(MEASUREMENT_PREFIX):]) for line in lines if line.startswith(MEASUREMENT_PREFIX)]
    require(all(isinstance(row, dict) for row in rows), 'Expected measurement objects')
    require([row.get('phase') for row in rows] == ['steady'] * (seconds // 10) + ['idle_after_stop', 'restarted'],
            'Unexpected number or order of sample windows')
    if calibrate or any('cpu_calibration' in row for row in rows):
        for row in rows[:-2]:
            control = row.get('cpu_calibration')
            require(isinstance(control, dict), 'Missing fixture CPU calibration')
            require(0 < numeric(control, 'thread_ns') <= numeric(control, 'wall_ns'), 'Invalid fixture CPU calibration duration')
            require(0 < numeric(control, 'socket_thread_ns') <= numeric(control, 'socket_wall_ns'),
                    'Invalid fixture socket calibration duration')

    counters = {'up_packets': 0, 'down_packets': 0}
    previous_elapsed = 0
    system_cpu_available = all('system_cpu_one_core_percent' in row for row in rows)
    for row in rows:
        elapsed = numeric(row, 'elapsed_s')
        duration = numeric(row, 'window_s')
        require(elapsed > previous_elapsed and duration > 0, 'Non-increasing sample timestamps or invalid window duration')
        previous_elapsed = elapsed
        for field in ('verified_bytes', 'rss_bytes', *counters):
            require(type(row.get(field)) is int and row[field] >= 0, f'Invalid counter: {field}')
        require(row['rss_bytes'] > 0, 'Missing resident memory sample')
        require(row['phase'] == 'idle_after_stop' or row['verified_bytes'] > 0, 'No verified progress during a download window')
        if verify_tcp_ack and row['phase'] != 'idle_after_stop':
            for name in ('tcp_data_ack_packets', 'tcp_verified_progress_checkpoints'):
                require(type(row.get(name)) is int and row[name] > 0, f'Missing positive {name}')
            require(0 < numeric(row, 'tcp_max_verified_progress_gap_s') < 10,
                    'At least ten seconds elapsed between verified byte checkpoints')
        if ack_batch_limit is not None and row['phase'] != 'idle_after_stop':
            fields = ('tcp_ack_delivery_frames', 'tcp_ack_delivery_groups', 'tcp_ack_delivery_timeout_flushes',
                      'tcp_ack_delivery_max_group')
            require(all(type(row.get(field)) is int for field in fields), 'Missing ACK delivery counters')
            frames, groups, timeouts, max_group = (row[field] for field in fields)
            require(0 <= timeouts <= groups <= frames <= groups * ack_batch_limit and groups > 0 and
                    1 <= max_group <= ack_batch_limit, 'Invalid ACK delivery counters')
            require(0 <= numeric(row, 'tcp_ack_delivery_max_queue_wait_s') <=
                    numeric(row, 'tcp_ack_delivery_max_submit_wait_s'), 'Invalid ACK delivery delay')
        rate = row['verified_bytes'] * 8 / duration / 1_000_000
        require(math.isclose(numeric(row, 'mbit_s'), rate, rel_tol=0.001), 'Reported throughput differs from captured bytes and time')
        cpu = {role: numeric(row, field) for role, field in CPU_FIELDS.items()}
        require(all(value >= 0 for value in cpu.values()), 'Negative measured CPU time')
        if system_cpu_available:
            cpu['system'] = numeric(row, 'system_cpu_one_core_percent')
            require(0 <= cpu['system'] <= cpu['process'], 'System CPU lies outside process CPU')
        if 'process_hardware_counters' in row:
            hardware = row['process_hardware_counters']
            require(isinstance(hardware, dict), 'Invalid process hardware counters')
            for field in ('instructions', 'cycles'):
                require(type(hardware.get(field)) is int and hardware[field] >= 0, f'Invalid hardware counter: {field}')
        for field, previous in counters.items():
            require(row[field] >= previous, f'Counter regressed: {field}')
            row[f'{field}_delta'] = row[field] - previous
            counters[field] = row[field]
        cpu['residual_without_hev'] = cpu['process'] - cpu['client'] - cpu['origin'] - cpu['hev']
        require(cpu['residual_without_hev'] >= -1, 'Thread measurements exceed process CPU by more than one percentage point')
        row['cpu_breakdown_one_core_percent'] = cpu
    return rows, {match[1]: int(match[2]) for match in first_packets}, memory_markers


def aggregate(rows):
    duration = sum(row['window_s'] for row in rows)
    verified = sum(row['verified_bytes'] for row in rows)
    upstream = sum(row['up_packets_delta'] for row in rows)
    downstream = sum(row['down_packets_delta'] for row in rows)
    roles = (*COMPONENTS, 'system') if 'system' in rows[0]['cpu_breakdown_one_core_percent'] else COMPONENTS
    cpu_seconds = {role: sum(row['cpu_breakdown_one_core_percent'][role] * row['window_s'] / 100 for row in rows)
                   for role in roles}
    result = {
        'seconds': duration,
        'start_elapsed_s': rows[0]['elapsed_s'] - rows[0]['window_s'],
        'end_elapsed_s': rows[-1]['elapsed_s'],
        'verified_bytes': verified,
        'mbit_s': verified * 8 / duration / 1_000_000,
        'up_packets': upstream,
        'down_packets': downstream,
        'cpu_seconds': cpu_seconds,
        'cpu_one_core_percent': {role: elapsed * 100 / duration for role, elapsed in cpu_seconds.items()},
        'tunnel_cpu_one_core_percent': (cpu_seconds['process'] - cpu_seconds['client'] - cpu_seconds['origin']) * 100 / duration,
        'cpu_ms_per_mib': {role: elapsed * 1000 * MIB / verified for role, elapsed in cpu_seconds.items()} if verified else None,
        'cpu_ms_per_1000_down_packets': {role: elapsed * 1_000_000 / downstream for role, elapsed in cpu_seconds.items()} if downstream else None,
        'rss_start_bytes': rows[0]['rss_bytes'],
        'rss_end_bytes': rows[-1]['rss_bytes'],
        'rss_peak_bytes': max(row['rss_bytes'] for row in rows),
    }
    if all('cpu_calibration' in row for row in rows):
        fields = ('thread_ns', 'wall_ns', 'socket_thread_ns', 'socket_wall_ns')
        result['median_calibration_ns'] = {field: median(row['cpu_calibration'][field] for row in rows) for field in fields}
    if all('tcp_data_ack_packets' in row for row in rows):
        ack_packets = sum(row['tcp_data_ack_packets'] for row in rows)
        result['tcp_data_ack_packets'] = ack_packets
        result['tcp_data_ack_packets_per_second'] = ack_packets / duration
        result['tcp_verified_progress_checkpoints'] = sum(row['tcp_verified_progress_checkpoints'] for row in rows)
        result['tcp_max_verified_progress_gap_s'] = max(row['tcp_max_verified_progress_gap_s'] for row in rows)
    if all('tcp_ack_delivery_frames' in row for row in rows):
        for field in ('tcp_ack_delivery_frames', 'tcp_ack_delivery_groups', 'tcp_ack_delivery_timeout_flushes'):
            result[field] = sum(row[field] for row in rows)
        for field in ('tcp_ack_delivery_max_group', 'tcp_ack_delivery_max_queue_wait_s', 'tcp_ack_delivery_max_submit_wait_s'):
            result[field] = max(row[field] for row in rows)
    has_instruction_data = all(row.get('process_hardware_counters', {}).get('instructions', 0) > 0 for row in rows)
    if verified and has_instruction_data and cpu_seconds['process'] > 0:
        mib = verified / MIB
        instructions = sum(row['process_hardware_counters']['instructions'] for row in rows)
        cycles = sum(row['process_hardware_counters']['cycles'] for row in rows)
        result['process_work'] = {
            'instructions_per_mib': instructions / mib,
            'cycles_per_mib': cycles / mib,
            'cycles_per_instruction': cycles / instructions,
            'cycles_per_process_cpu_second': cycles / cpu_seconds['process'],
        }
    return result


def summarize(log_path, policy, segments, seconds, *, mtu=DEFAULT_MTU, rate_mib=RATE_MIB, calibrate=False,
              advertised_mss=None, verify_memory_policy=False, verify_tcp_ack=False, ack_batch_limit=None):
    rows, first_packets, memory_markers = read_windows(log_path, policy, segments, seconds, mtu=mtu,
        rate_mib=rate_mib, calibrate=calibrate, advertised_mss=advertised_mss, verify_memory_policy=verify_memory_policy,
        verify_tcp_ack=verify_tcp_ack, ack_batch_limit=ack_batch_limit)
    mss = fixture_mss(mtu, advertised_mss)
    steady_rows = rows[:-2]
    # Use one minute on each end of a long run, with a shorter warm-up and
    # non-overlapping windows for the 60-second smoke and other short runs.
    warmup = min(3, max(1, len(steady_rows) // 10))
    width = min(6, (len(steady_rows) - warmup) // 2)
    groups = {
        'steady': aggregate(steady_rows),
        'early': aggregate(steady_rows[warmup:warmup + width]),
        'late': aggregate(steady_rows[-width:]),
        'idle': aggregate(rows[-2:-1]),
        'restart': aggregate(rows[-1:]),
    }
    for phase, expected_bytes in (('steady', seconds * rate_mib * MIB), ('restart', 10 * rate_mib * MIB)):
        require(groups[phase]['verified_bytes'] == expected_bytes, f'{phase} did not verify the required {expected_bytes} bytes')
        require(groups[phase]['down_packets'] * mss >= expected_bytes, f'{phase} packet counter cannot account for the verified bytes')
        if verify_tcp_ack:
            require(groups[phase]['tcp_verified_progress_checkpoints'] * 64 * 1024 == expected_bytes,
                    f'{phase} TCP progress checkpoints do not cover the expected bytes')
        groups[phase]['expected_bytes'] = expected_bytes
        groups[phase]['unverified_bytes'] = expected_bytes - groups[phase]['verified_bytes']
    if ack_batch_limit is not None:
        forwarded = []
        for phase in ('steady', 'restart'):
            group = groups[phase]
            frames = group['tcp_ack_delivery_frames']
            require(frames == group['tcp_data_ack_packets'], f'{phase} did not submit every generated ACK')
            require(group['up_packets'] == frames + 3, f'{phase} bridge did not forward each ACK plus the opening packets')
            require((group['tcp_ack_delivery_timeout_flushes'] > 0 and group['tcp_ack_delivery_max_group'] > 1)
                    if ack_batch_limit > 1 else group['tcp_ack_delivery_timeout_flushes'] == 0,
                    f'{phase} did not exercise the requested ACK delivery mode')
            forwarded.append(f'MACOS_HEV_ACK_DELIVERY_FORWARDED={frames + 3}')
        marks = [line for line in log_path.read_text(encoding='utf-8').splitlines()
                 if line.startswith('MACOS_HEV_ACK_DELIVERY_FORWARDED=')]
        require(marks == forwarded, 'Missing exact bridge forwarding receipt')
    require(groups['idle']['verified_bytes'] == 0 and 14 <= groups['idle']['seconds'] <= 18, 'Missing 15-second idle interval after stopping')
    target_mbit = rate_mib * MIB * 8 / 1_000_000
    for phase in ('steady', 'early', 'late', 'restart'):
        rate = groups[phase]['mbit_s']
        require(abs(rate - target_mbit) <= target_mbit * 0.05, f'{phase} throughput {rate:.2f} Mbit/s outside the 5% target band')
    result = {'mtu': mtu, 'fixture_mss': mss, **groups, 'first_packet_ms': first_packets, 'windows': rows}
    if memory_markers:
        result['effective_go_memory_policy'] = dict(zip(('startup', 'restart'), memory_markers))
        result['go_gc_trace_events_total'] = sum(line.startswith('gc ') for line in log_path.read_text().splitlines())
    return result


def read_kqueue_profiles(log_path, stride):
    profiles = [json.loads(line[len(KQUEUE_PROFILE_PREFIX):])
                for line in log_path.read_text(encoding='utf-8').splitlines() if line.startswith(KQUEUE_PROFILE_PREFIX)]
    require(len(profiles) == (2 if stride else 0), 'Unexpected HEV kqueue profile count')
    for profile in profiles:
        require(isinstance(profile, dict) and profile.get('schema') == 1 and profile.get('sample_stride') == stride,
                'Unexpected HEV kqueue profile schema or sampling stride')
        for field in ('run_monotonic_ns', 'run_worker_cpu_ns', 'idle_zero_deadline_polls'):
            require(type(profile.get(field)) is int and profile[field] >= 0, f'Invalid HEV profile field: {field}')
        require(0 < profile['run_worker_cpu_ns'] <= profile['run_monotonic_ns'], 'Invalid HEV profile duration')
        for mode in ('nonblocking', 'blocking'):
            poll = profile.get(mode)
            require(isinstance(poll, dict), f'Missing HEV {mode} poll counters')
            for field in ('polls', 'empty', 'events', 'errors', 'samples', 'sampled_empty',
                          'sampled_monotonic_ns', 'sampled_worker_cpu_ns', 'sampled_empty_monotonic_ns',
                          'sampled_empty_worker_cpu_ns', 'clock_failures'):
                require(type(poll.get(field)) is int and poll[field] >= 0, f'Invalid HEV {mode} field: {field}')
            require(0 <= poll['polls'] - poll['empty'] - poll['errors'] <= poll['events']
                    and poll['samples'] + poll['clock_failures'] == poll['polls'] // stride
                    and poll['sampled_empty'] <= min(poll['samples'], poll['empty']),
                    f'Inconsistent HEV {mode} poll counters')
            for unit in ('monotonic_ns', 'worker_cpu_ns'):
                require(poll[f'sampled_empty_{unit}'] <= poll[f'sampled_{unit}'],
                        f'Invalid sampled HEV {mode} {unit}')
            require(poll['clock_failures'] == 0, f'Unable to sample HEV {mode} poll duration')
        require(profile['nonblocking']['polls'] > 0 and profile['blocking']['polls'] > 0
                and profile['nonblocking']['samples'] + profile['blocking']['samples'] > 0
                and profile['nonblocking']['events'] + profile['blocking']['events'] > 0,
                'HEV kqueue profile observed no poll activity')
        require(profile['idle_zero_deadline_polls'] <= profile['nonblocking']['polls'],
                'Invalid zero-deadline idle poll count')
    return dict(zip(('steady', 'restart'), profiles))


def run_probe(binary, log_path, policy, segments, seconds, *, mtu=DEFAULT_MTU, rate_mib=RATE_MIB, calibrate=False,
              advertised_mss=None, kqueue_sample_stride=None, verify_tcp_ack=False, ack_batch_limit=None):
    environment = dict(os.environ, GODEBUG='gctrace=1')
    for key in ('GOGC', 'GOMEMLIMIT', 'FV_HEV_KQUEUE_PROFILE'):
        environment.pop(key, None)
    if kqueue_sample_stride:
        environment['FV_HEV_KQUEUE_PROFILE'] = str(kqueue_sample_stride)
    environment['FLVLESS_CPU_CALIBRATION'] = '1' if calibrate else '0'
    environment['FLVLESS_TCP_ACK_MODE_DIAGNOSTICS'] = '1' if verify_tcp_ack else '0'
    environment.pop('FLVLESS_TCP_ACK_BATCH_LIMIT', None)
    if ack_batch_limit is not None:
        environment['FLVLESS_TCP_ACK_BATCH_LIMIT'] = str(ack_batch_limit)
    command = [str(binary), '--sustained-seconds', str(seconds), policy, str(rate_mib),
               str(fixture_mss(mtu, advertised_mss)), str(segments), str(mtu)]
    with log_path.open('x') as log:
        child = subprocess.Popen(command, env=environment, stdout=log, stderr=subprocess.STDOUT)
        try:
            result = child.wait(timeout=seconds + 55)
        finally:
            stop_owned(child)
    require(result == 0, f'Probe exited with status {result}')


def compare_candidate(runs):
    reference_before, candidate, reference_after = runs
    references = (reference_before, reference_after)
    phases = ('steady', 'late')
    rate_ratios = {phase: candidate[phase]['mbit_s'] / max(run[phase]['mbit_s'] for run in references) for phase in phases}
    cpu = {phase: candidate[phase]['tunnel_cpu_one_core_percent'] for phase in phases}
    peak_cpu = max(row['cpu_one_core_percent'] - row['client_cpu_one_core_percent'] - row['origin_cpu_one_core_percent']
                   for row in candidate['windows'] if row['phase'] == 'steady')
    return {
        'reference_rates_mbit_s': [run['steady']['mbit_s'] for run in references],
        'reference_tunnel_cpu_one_core_percent': [run['steady']['tunnel_cpu_one_core_percent'] for run in references],
        'candidate_rate_mbit_s': candidate['steady']['mbit_s'],
        'candidate_rate_ratios': rate_ratios,
        'minimum_rate_ratio': MIN_RATE_RATIO,
        'matched_rate': all(ratio >= MIN_RATE_RATIO for ratio in rate_ratios.values()),
        'candidate_tunnel_cpu_one_core_percent': {**cpu, 'peak_window': peak_cpu},
        'cpu_target_percent': CPU_TARGET_PERCENT,
        'below_sustained_cpu_target': all(value < CPU_TARGET_PERCENT for value in cpu.values()),
    }


def markdown(report):
    successful = [run for run in report['runs'] if run['status'] == 'success']
    system_cpu_available = bool(successful) and all('system' in run['steady']['cpu_one_core_percent'] for run in successful)
    system_title = ' System CPU % |' if system_cpu_available else ''
    system_column = '---:|' if system_cpu_available else ''
    lines = [
        '### macOS tunnel CPU breakdown', '',
        'Percentages are shares of one core. Residual CPU covers all threads other than the client, origin and main HEV worker.', '',
        'This loopback probe runs the HEV bridge and embedded Xray in one test process with local fixtures.', '',
        '| Case | MTU | Window | Mbit/s | Process CPU % | Client CPU % | HEV worker CPU % | Residual CPU % | Process ms/MiB | Residual ms/MiB | Peak RSS MiB |' + system_title,
        '|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|' + system_column,
    ]
    for run in successful:
        for name in ('steady', 'early', 'late', 'idle', 'restart'):
            window = run[name]
            cpu = window['cpu_one_core_percent']
            normalized = window['cpu_ms_per_mib']
            work = '— | —' if normalized is None else f'{normalized["process"]:.2f} | {normalized["residual_without_hev"]:.2f}'
            system = f' {cpu["system"]:.2f} |' if system_cpu_available else ''
            lines.append(f'| {run["index"]} {run["policy"]}:{run["segments_per_ack"]} | {run["mtu"]} | {name} | {window["mbit_s"]:.2f} | '
                         f'{cpu["process"]:.2f} | {cpu["client"]:.2f} | {cpu["hev"]:.2f} | {cpu["residual_without_hev"]:.2f} | {work} | '
                         f'{window["rss_peak_bytes"] / MIB:.2f} |{system}')
    if report.get('memory_policy_comparison'):
        lines += ['', f'TCP fixture advertises MSS {report["fixture_mss"]} bytes.']
        for run in successful:
            if policy := run.get('effective_go_memory_policy'):
                lines.append(f'- Case {run["index"]} verified {run["steady"]["verified_bytes"]:,} bytes at load '
                             f'and {run["restart"]["verified_bytes"]:,} bytes after restart. '
                             f'Go reported `{policy["startup"]}` at both starts.')
    if report.get('tcp_ack_mode') or report.get('tcp_ack_delivery'):
        lines += ['', '### Synthetic TCP receiver ACK cadence', '',
                  'ACKs emitted for data are counted separately from all uplink packets. Verified payload checkpoints are 64 KiB apart.', '',
                  '| Case | ACK after segments | ACKs sent | ACKs/s | Uplink packets/s | Downlink packets/s | Largest verified progress gap (s) |',
                  '|---|---:|---:|---:|---:|---:|---:|']
        for run in successful:
            phase = run['steady']
            elapsed = phase['seconds']
            lines.append(f'| {run["index"]} | {run["segments_per_ack"]} | {phase["tcp_data_ack_packets"]:,} | '
                         f'{phase["tcp_data_ack_packets_per_second"]:.1f} | {phase["up_packets"] / elapsed:.1f} | '
                         f'{phase["down_packets"] / elapsed:.1f} | {phase["tcp_max_verified_progress_gap_s"]:.3f} |')
    if report.get('tcp_ack_delivery'):
        lines += ['', '### ACK-only callback delivery', '',
                  '| Case | Group limit | Callbacks | Timeout flushes | Largest group | Max queue wait (ms) | Max wait through submit (ms) |',
                  '|---|---:|---:|---:|---:|---:|---:|']
        for run in successful:
            phase = run['steady']
            lines.append(f'| {run["index"]} | {run["ack_batch_limit"]} | {phase["tcp_ack_delivery_groups"]:,} | '
                         f'{phase["tcp_ack_delivery_timeout_flushes"]:,} | {phase["tcp_ack_delivery_max_group"]} | '
                         f'{phase["tcp_ack_delivery_max_queue_wait_s"] * 1000:.3f} | '
                         f'{phase["tcp_ack_delivery_max_submit_wait_s"] * 1000:.3f} |')
    for run in successful:
        if 'median_calibration_ns' not in run['steady']:
            continue
        early = run['early']['median_calibration_ns']
        late = run['late']['median_calibration_ns']
        lines += ['', f'- Case {run["index"]} fixed-work CPU time, early to late: '
                   f'{early["thread_ns"] / 1000:.1f} → {late["thread_ns"] / 1000:.1f} µs (integer), '
                   f'{early["socket_thread_ns"] / 1000:.1f} → {late["socket_thread_ns"] / 1000:.1f} µs (datagrams).']
        if 'process_work' in run['early'] and 'process_work' in run['late']:
            before = run['early']['process_work']
            after = run['late']['process_work']
            lines.append(f'- Case {run["index"]} process instructions/MiB: '
                         f'{before["instructions_per_mib"]:,.0f} → {after["instructions_per_mib"]:,.0f}.')
    for run in report['runs']:
        if run['status'] != 'success':
            lines.append(f'\nCase {run["index"]} failed. See `{run["raw_log"]}`.')
    if report.get('hev_kqueue_sample_stride'):
        lines += [
            '', '### HEV kqueue timing samples', '',
            'Timed samples measure the HEV worker thread and elapsed time independently.', '',
            '| Case | Run | Poll | Calls | Empty | Events | Samples | Mean wall ns | Mean worker CPU ns |',
            '|---|---|---|---:|---:|---:|---:|---:|---:|',
        ]
        for run in successful:
            for phase, profile in run['hev_kqueue_profiles'].items():
                for mode in ('nonblocking', 'blocking'):
                    poll = profile[mode]
                    samples = poll['samples']
                    wall_ns = f'{poll["sampled_monotonic_ns"] / samples:.0f}' if samples else '—'
                    worker_ns = f'{poll["sampled_worker_cpu_ns"] / samples:.0f}' if samples else '—'
                    lines.append(f'| {run["index"]} | {phase} | {mode} | {poll["polls"]:,} | {poll["empty"]:,} | '
                                 f'{poll["events"]:,} | {samples:,} | {wall_ns} | {worker_ns} |')
    if comparison := report.get('candidate_comparison'):
        cpu = comparison['candidate_tunnel_cpu_one_core_percent']
        rates = comparison['candidate_rate_ratios']
        lines += [
            '', '### Candidate between two reference runs', '',
            'Tunnel CPU excludes the client and origin fixture threads. The peak covers individual 10-second windows.',
            '', f'- Throughput relative to the faster reference: {rates["steady"]:.2%} sustained and {rates["late"]:.2%} at the end.',
            f'- Candidate tunnel CPU: {cpu["steady"]:.2f}% sustained, {cpu["late"]:.2f}% in the final sample group, '
            f'{cpu["peak_window"]:.2f}% peak.',
        ]
    return '\n'.join(lines) + '\n'


def interrupted(_signum, _frame):
    raise KeyboardInterrupt


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', type=Path, required=True)
    parser.add_argument('--candidate-binary', type=Path, help='Use this executable for MTU 4000 in a matched 1500/4000/1500 comparison')
    parser.add_argument('--output', type=Path, required=True, help='New or empty report directory')
    parser.add_argument('--seconds', type=int, default=300)
    parser.add_argument('--memory-policy-controls-seconds', type=int,
                        help='Measure the middle xray-desktop case for --seconds and run shorter matched xray-limited controls')
    parser.add_argument('--bridge-controls-seconds', type=int,
                        help='Use the same policy and MTU for a shorter A/B/A Swift bridge comparison')
    parser.add_argument('--ack-controls-seconds', type=int,
                        help='Use shorter ACK:1 controls around a sustained ACK:2 case in the same binary')
    parser.add_argument('--ack-delivery-comparison', action='store_true',
                        help='Compare immediate and bounded-group delivery with ACK:1 in the same binary')
    parser.add_argument('--fixture-mss', type=int, help='Use this TCP MSS with each case MTU')
    parser.add_argument('--rate-mib-per-second', type=int, default=RATE_MIB, help='Offered download rate from 2 to 20 MiB/s')
    parser.add_argument('--calibrate-cpu', action='store_true', help='Record fixed-work CPU and wall time in each steady sample')
    parser.add_argument('--hev-kqueue-sample-stride', type=int, choices=(64, 128),
                        help='Require one sampled kqueue profile per HEV start; needs a profiling-enabled HEV archive')
    parser.add_argument('--cases', type=read_cases, default='xray-limited:1,hev:1,xray-limited:2',
                        help='Comma-separated policy:ack[:mtu] cases (default MTU: 1500)')
    args = parser.parse_args(argv)
    if not 60 <= args.seconds <= 1200 or args.seconds % 10:
        parser.error('--seconds must be a multiple of 10 between 60 and 1200')
    memory_controls = args.memory_policy_controls_seconds
    bridge_controls = args.bridge_controls_seconds
    ack_controls = args.ack_controls_seconds
    delivery = args.ack_delivery_comparison
    requested_controls = [value for value in (memory_controls, bridge_controls, ack_controls,
                                               args.seconds if delivery else None) if value is not None]
    if len(requested_controls) > 1:
        parser.error('Choose one of the bridge, memory policy or TCP ACK comparisons')
    controls = requested_controls[0] if requested_controls else None
    if bridge_controls is not None:
        if not 60 <= bridge_controls <= args.seconds or bridge_controls % 10:
            parser.error('--bridge-controls-seconds must be a multiple of 10 from 60 through --seconds')
        bridge_cases = [[(policy, 1, 4000)] * 3 for policy in ('xray-limited', 'xray-desktop')]
        if not args.candidate_binary or args.cases not in bridge_cases:
            parser.error('The bridge comparison requires two binaries and three identical Xray cases at MTU 4000')
    if memory_controls is not None:
        if not 60 <= controls <= args.seconds or controls % 10:
            parser.error('--memory-policy-controls-seconds must be a multiple of 10 from 60 through --seconds')
        expected_cases = [(policy, 1, 4000) for policy in ('xray-limited', 'xray-desktop', 'xray-limited')]
        if args.candidate_binary or args.cases != expected_cases:
            parser.error('A memory policy comparison requires xray-limited:1:4000,xray-desktop:1:4000,xray-limited:1:4000 and one binary')
    if ack_controls is not None or delivery:
        if ack_controls is not None and (not 60 <= ack_controls <= args.seconds or ack_controls % 10):
            parser.error('--ack-controls-seconds must be a multiple of 10 from 60 through --seconds')
        expected_acks = (1, 1, 1) if delivery else (1, 2, 1)
        expected_cases = [('xray-limited', segments, 4000) for segments in expected_acks]
        if args.candidate_binary or args.cases != expected_cases or args.fixture_mss != 1460 or args.rate_mib_per_second != RATE_MIB:
            cases = ','.join(f'xray-limited:{segments}:4000' for segments in expected_acks)
            parser.error(f'A TCP ACK comparison requires one binary, cases {cases}, MSS 1460 and 5 MiB/s')
    if not 2 <= args.rate_mib_per_second <= 20:
        parser.error('--rate-mib-per-second must be between 2 and 20')
    try:
        for _, _, mtu in args.cases:
            fixture_mss(mtu, args.fixture_mss)
    except ValueError as error:
        parser.error(str(error))
    binary = args.binary.resolve()
    if not binary.is_file() or not os.access(binary, os.X_OK):
        parser.error('--binary must name an executable file')
    candidate_binary = args.candidate_binary.resolve() if args.candidate_binary else None
    if candidate_binary:
        if not candidate_binary.is_file() or not os.access(candidate_binary, os.X_OK) or os.path.samefile(candidate_binary, binary):
            parser.error('--candidate-binary must be a separate executable file')
        expected_cases = [('xray-limited', 1, mtu) for mtu in (1500, 4000, 1500)]
        if bridge_controls is None and args.cases != expected_cases:
            parser.error('A binary comparison requires xray-limited:1,xray-limited:1:4000,xray-limited:1 in that order')
    args.output.mkdir(parents=True, exist_ok=True)
    if any(args.output.iterdir()):
        parser.error('--output must be empty')

    mtus = sorted({mtu for _, _, mtu in args.cases})
    rate_mib = args.rate_mib_per_second
    report = {'steady_seconds_per_case': args.seconds if controls is None else None,
              'target_mib_per_second': rate_mib, 'fixture_mtus': mtus,
              'cpu_calibration_enabled': args.calibrate_cpu,
              'fixture_mss': fixture_mss(mtus[0], args.fixture_mss) if len(mtus) == 1 or args.fixture_mss else None,
              'runs': []}
    if args.hev_kqueue_sample_stride:
        report['hev_kqueue_sample_stride'] = args.hev_kqueue_sample_stride
    ack_key = 'tcp_ack_delivery' if delivery else 'tcp_ack_mode' if ack_controls is not None else None
    if controls is not None:
        key = ack_key or (
            'bridge_comparison' if bridge_controls is not None else 'memory_policy_comparison')
        report[key] = {'control_steady_seconds': controls, 'candidate_steady_seconds': args.seconds}
    if ack_key:
        report[ack_key].update(target_mbit_s=RATE_MIB * MIB * 8 / 1_000_000,
                               minimum_steady_mbit_s=41.52, maximum_steady_rate_error=0.01)
    previous_handler = signal.signal(signal.SIGTERM, interrupted)
    try:
        for index, (policy, segments, mtu) in enumerate(args.cases, 1):
            log_path = args.output / f'{index:02d}-{policy}-ack{segments}-mtu{mtu}.log'
            if controls is not None:
                candidate_case = index == 2
            else:
                candidate_case = candidate_binary is not None and mtu == 4000
            seconds = controls if controls is not None and not candidate_case else args.seconds
            run = {'index': index, 'policy': policy, 'segments_per_ack': segments, 'mtu': mtu,
                   'fixture_mss': fixture_mss(mtu, args.fixture_mss), 'raw_log': log_path.name, 'status': 'failed',
                   'requested_steady_seconds': seconds,
                   'binary_role': 'candidate' if candidate_case else 'reference'}
            ack_batch_limit = (4 if candidate_case else 1) if delivery else None
            if delivery:
                run['ack_batch_limit'] = ack_batch_limit
            report['runs'].append(run)
            print(f'Running case {index}/{len(args.cases)} {policy}:{segments}:{mtu} for {seconds}s', flush=True)
            try:
                settings = dict(mtu=mtu, rate_mib=rate_mib, calibrate=args.calibrate_cpu,
                                advertised_mss=args.fixture_mss, verify_tcp_ack=bool(ack_key),
                                ack_batch_limit=ack_batch_limit)
                run_probe(candidate_binary if candidate_binary and candidate_case else binary, log_path, policy, segments,
                          seconds, kqueue_sample_stride=args.hev_kqueue_sample_stride, **settings)
                verify_policy = (memory_controls is not None or ack_key is not None or
                                 (bridge_controls is not None and policy == 'xray-desktop'))
                run.update(summarize(log_path, policy, segments, seconds, verify_memory_policy=verify_policy, **settings))
                if args.hev_kqueue_sample_stride:
                    run['hev_kqueue_profiles'] = read_kqueue_profiles(log_path, args.hev_kqueue_sample_stride)
                run['status'] = 'success'
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                run['error'] = str(error)
                print(f'Case {index} failed. {error}', file=sys.stderr, flush=True)
        if (candidate_binary or controls is not None) and all(run['status'] == 'success' for run in report['runs']):
            report['candidate_comparison'] = compare_candidate(report['runs'])
        if ack_key:
            ack_mode = report[ack_key]
            ack_mode['integrity_verified'] = all(run['status'] == 'success' for run in report['runs'])
            ack_mode['fixed_rate_verified'] = ack_mode['integrity_verified'] and all(
                run['steady']['mbit_s'] >= ack_mode['minimum_steady_mbit_s'] and
                abs(run['steady']['mbit_s'] - ack_mode['target_mbit_s']) <=
                ack_mode['target_mbit_s'] * ack_mode['maximum_steady_rate_error']
                for run in report['runs'])
        if delivery and ack_mode['integrity_verified']:
            before, candidate, after = [run['steady'] for run in report['runs']]
            ratios = {name: [(candidate[name] / candidate['seconds']) / (ref[name] / ref['seconds'])
                             for ref in (before, after)] for name in ('tcp_data_ack_packets', 'down_packets')}
            ack_mode['actual_packet_rate_ratios'] = ratios
            ack_mode['matched_packet_rates'] = all(abs(ratio - 1) <= 0.01 for values in ratios.values() for ratio in values)
    except KeyboardInterrupt:
        return 130
    finally:
        signal.signal(signal.SIGTERM, previous_handler)
        (args.output / 'report.json').write_text(json.dumps(report, indent=2, allow_nan=False) + '\n', encoding='utf-8')
        summary = markdown(report)
        (args.output / 'summary.md').write_text(summary, encoding='utf-8')
        print(summary)
    return int(any(run['status'] != 'success' for run in report['runs']))


if __name__ == '__main__':
    sys.exit(main())
