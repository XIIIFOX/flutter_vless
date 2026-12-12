#!/usr/bin/env python3
"""Condense owned Intel A/B or hourly reports while retaining failed measurements."""
from collections import defaultdict
import json
import math
from pathlib import Path
from statistics import mean, median, pstdev
import sys

from check_macos_release_cpu_peaks import check

TARGET = 41.94304


def rounded(n):
    return round(n, 4)


def weighted(rows, field):
    return rounded(sum(w[field] * w['window_s'] for w in rows) / sum(w['window_s'] for w in rows))


def gap_timing(gap):
    """Where did this client gap fall relative to production of this exact block?"""
    previous = gap['client_previous_progress_uptime_s']
    created = gap['origin_generated_uptime_s']
    sent = gap['origin_send_returned_uptime_s']
    verified = gap['client_verified_uptime_s']
    first = gap['client_first_recv_uptime_s']
    if not (created <= sent and previous <= first <= verified and
            math.isclose(verified-previous, gap['gap_s'], abs_tol=.0001)):
        raise ValueError('inconsistent block times')
    # An earlier send may have completed before the previous verification.
    # The original full gap remains the only duration used by the gate.
    begin = min(verified, max(created, previous))
    end = min(verified, max(sent, previous))
    return dict(block=gap['block_index'], gap_ms=rounded(1000*gap['gap_s']),
                origin_lateness_ms=rounded(1000*(created-gap['origin_scheduled_uptime_s'])),
                before_generation_ms=rounded(1000*(begin-previous)),
                during_send_ms=rounded(1000*(end-begin)),
                after_send_ms=rounded(1000*(verified-end)),
                first_receive_to_verified_ms=rounded(1000*(verified-first)))


def summary(records):
    windows = [w for phase, samples in records for w in samples]
    phases = [p for p, samples in records]
    peak = max(windows, key=lambda w: w['remaining_cpu_one_core_percent'])
    cpu = sorted(w['remaining_cpu_one_core_percent'] for w in windows)
    duration = sum(p['seconds'] for p in phases)
    count = sum(p['verified_bytes'] for p in phases)
    slow = sum(abs(p['mbit_s'] - TARGET) > TARGET * .01 for p in phases)
    gc = sum(p['go_runtime_end']['gc_cpu_seconds'] - p['go_runtime_start']['gc_cpu_seconds'] for p in phases)
    return dict(
        phases=len(phases), windows=len(windows), seconds=rounded(duration), bytes=count,
        rate_mbit_s=rounded(count * 8e-6 / duration), slow_phases=slow,
        min_mbit_s=rounded(min(p['mbit_s'] for p in phases)),
        max_gap_ms=rounded(max(p['maximum_verified_progress_gap_s'] for p in phases)*1000),
        rss_peak_mib=rounded(max(p['peak_rss_bytes'] for p in phases)/2**20),
        gc_cycles=sum(p['go_runtime_end']['gc_cycles']-p['go_runtime_start']['gc_cycles'] for p in phases),
        gc_cpu_pct=rounded(gc*100/duration),
        residual_mean=weighted(windows, 'remaining_cpu_one_core_percent'),
        residual_p95=rounded(cpu[math.ceil(.95*len(cpu))-1]), residual_peak=rounded(cpu[-1]),
        residual_ge_50=sum(c >= 50 for c in cpu),
        whole_mean=weighted(windows, 'cpu_one_core_percent'),
        whole_peak=rounded(max(w['cpu_one_core_percent'] for w in windows)),
        hev_mean=weighted(windows, 'hev_cpu_one_core_percent'),
        system_mean=weighted(windows, 'system_cpu_one_core_percent'),
        # System time is a subset of whole CPU and includes the fixture.
        whole_system_at_residual_peak=rounded(peak['system_cpu_one_core_percent']),
        hev_at_residual_peak=rounded(peak['hev_cpu_one_core_percent']),
        bridge_waits=sum(ws[-1]['bridge_backpressure_waits_total'] for _, ws in records),
        retransmitted_client_bytes=sum(p['tcp_client_kernel_tx_retransmit_bytes'] for p in phases))


def report(folder):
    sources = sorted(folder.glob('transfer-*/native-tcp-utun.json'))
    if not sources:
        sources = [folder/'vision-normal/native-tcp-utun.json']
    if len(sources) > 1 or sources[0].parent.name.startswith('transfer-'):
        expected = ['control', 'batch', 'batch', 'control']*3 + ['batch', 'control']
        reverse = ['batch' if mode == 'control' else 'control' for mode in expected]
        observed = [p.parent.name for p in sources]
        if not any(observed == [f'transfer-{i:02d}-{mode}' for i, mode in enumerate(order, 1)]
                   for order in (expected, reverse)):
            raise ValueError('incomplete A/B sequence')
    cases = defaultdict(list)
    failures = {}
    gaps = {}
    host = folder/'host-observer.jsonl'
    observer = [json.loads(s) for s in host.read_text().splitlines()] if host.is_file() else []
    tracked = []
    for source in sources:
        data = json.loads(source.read_text())
        name = source.parent.name
        if not (data['exact_owned_host_route_restored'] and data['worker_lifecycle_verified']
                and data['exact_transfer_verified'] and data['vision']['verified']):
            raise ValueError(f'{name} lacks valid route, worker or integrity receipts')
        if sorted(p['phase'] for p in data['phases']) != ['first_connection', 'reconnected']:
            raise ValueError('incomplete phases')
        try:
            check(data)
        except ValueError as error:
            failures[name] = str(error)
        for phase in data['phases']:
            label = phase['phase']
            duration = data['expected_phase_seconds'][label]
            samples = [w for w in data['windows'] if w['phase'] == label]
            if len(samples) != duration//5 or phase['verified_bytes'] != 5242880*duration:
                raise ValueError('incomplete CPU or transfer coverage')
            if abs(phase['mbit_s']-TARGET) > TARGET*.01 or phase['maximum_verified_progress_gap_s'] >= 1:
                failures.setdefault(name, 'rate or gap')
            if phase['maximum_verified_progress_gap_s'] >= 1:
                late = [gap_timing(g) for g in phase['longest_progress_gaps'] if g['gap_s'] >= 1]
                if not late:
                    raise ValueError('missing timing for stalled transfer')
                gaps[name+'/'+label] = late
            mode = name.split('-')[-1]
            group = 'short' if name.startswith('transfer-') and int(name.split('-')[1]) <= 12 else 'sustained'
            cases[f'{mode}/{group}/{label}'].append((phase, samples))
            if not observer:
                continue
            previous = dict(down_packets=0, up_packets=0)
            for w in samples:
                end = phase['origin_first_block_generated_uptime_s'] + w['elapsed_s']
                points = [pt for pt in observer if end-w['window_s'] <= pt['uptime'] < end]
                if len(points) >= 3:
                    tracked.append((w['remaining_cpu_one_core_percent'],
                                    median(p['socket_ns'] for p in points),
                                    median(p['sha_ns'] for p in points),
                                    (w['down_packets']-previous['down_packets'])/w['window_s'],
                                    (w['up_packets']-previous['up_packets'])/w['window_s'],
                                    w['system_cpu_one_core_percent']))
                previous = w
    result = dict(failures=failures, long_gaps=gaps, by_phase={k:summary(v) for k,v in cases.items()})
    if tracked:
        # The fixed work runs outside the tunnel and never offsets a CPU reading.
        result['observer'] = {}
        count = math.ceil(len(tracked)/10)
        for name, rows in [('below_50', [r for r in tracked if r[0]<50]),
                           ('at_least_50', [r for r in tracked if r[0]>=50]),
                           ('lowest_decile', sorted(tracked)[:count]),
                           ('highest_decile', sorted(tracked)[-count:])]:
            if rows:
                result['observer'][name] = dict(
                    windows=len(rows), residual_median=rounded(median(r[0] for r in rows)),
                    socket_us=rounded(median(r[1] for r in rows)/1000),
                    sha_us=rounded(median(r[2] for r in rows)/1000),
                    down_pps=rounded(median(r[3] for r in rows)), up_pps=rounded(median(r[4] for r in rows)))
        corr = {}
        for i, metric in enumerate(('socket', 'sha', 'down_pps', 'up_pps', 'whole_system'), 1):
            x, y = zip(*[(row[0], row[i]) for row in tracked])
            scale = pstdev(x)*pstdev(y)
            if scale:
                a, b = mean(x), mean(y)
                corr[metric] = rounded(mean((u-a)*(v-b) for u,v in zip(x,y))/scale)
        result['observer']['pearson_with_residual'] = corr
    return result


if __name__ == '__main__':
    value = report(Path(sys.argv[1]))
    print(json.dumps(value, indent=2))
    sys.exit(bool(value['failures']))
