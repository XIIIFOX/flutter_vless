"""Replay a single owned Mac UDP pilot/hour. The matched four-arm test stays separate."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import statistics

from channel_latency import latency_delta
from intel_history import require
from sender_trace import policy
from udp_fifo_cpu import fifo_cpu
from udp_path import reconcile, udp_full
from udp_spike import aligned_windows, cpu_context, intervals, records
from udp_video import PAYLOAD, PPS, SOAK_PROFILES, measure, validate


def sender_receipt(log, seconds, windows, total):
    """No per-group trace in the soak. Check online receipts and raw 100 ms counts."""
    lines = log.splitlines()
    receipt, = [v.split('=', 1)[1] for v in lines if v.startswith('FV_SOAK_SENDER=')]
    groups, calls, aborted, bad = map(int, receipt.split(','))
    require(groups == seconds * PPS // 8 and 0 <= aborted <= calls and calls > 0 and bad == 0,
            'invalid sliced sender')
    sliced = policy('guard', lines, dict(calls=calls))
    for k in ('sent', 'received'):
        values = total[k + '_by_100ms']
        require(len(values) == (seconds + 90)*10 and sum(values) == total[k]
                and all(type(v) is int and v >= 0 for v in values), 'invalid ' + k + ' bins')
        require(not any(values[math.floor(total['seconds'] * 10) + 1:]), 'late ' + k + ' bin')
    hist = total['latency_100us']
    require(len(hist) == 10001 and all(type(v) is int and v >= 0 for v in hist)
            and sum(hist) == total['sample_count'] == groups and total['latency_missing'] == 0,
            'incomplete latency samples')
    maximum = total['latency_p100_ms']
    require(0 <= maximum < 1000 and math.ceil(maximum * 10) == max(i for i, n in enumerate(hist) if n),
            'group latency maximum')
    for p in (50, 95, 99):
        remaining = (groups * p + 99) // 100
        for i, n in enumerate(hist):
            remaining -= n
            if remaining <= 0:
                require(total[f'latency_p{p}_ms'] == min(i / 10, maximum), 'latency percentile')
                break
    for k in ('max_send_gap_ms', 'max_burst_ms', 'max_lag_ms', 'max_wake_lag_ms', 'max_gap_ms'):
        require(all(0 <= w[k] < 1000 for w in windows) and max(w[k] for w in windows) == total[k],
                'stall or inconsistent ' + k)
    require(0 <= total['tail_ms'] < 1000 and not total['sender_failed'], 'incomplete sender')
    return dict(groups=groups, calls=calls, interrupted=aborted, shortened=sliced,
                latency_bucket_us=100, exact_maximum_ms=maximum)


def enrich(samples, data):
    """Attribute pauses by first *observed completion*, not nominal second."""
    pauses = []
    for i, (a, b, row) in enumerate(zip(samples, samples[1:], data)):
        x, y = a['go'], b['go']
        row.update(latency_delta(x, y))
        row['mbit_s'] = row['received'] * PAYLOAD * 8 / 1e6 / row['dt']
        row['non_hev_pct'] = row['cpu_pct'] - row['hev_pct']
        row['reader_ms'] = (sum(y['reader_ns']) - sum(x['reader_ns'])) / 1e6
        row['reader_completed'] = sum(t > 0 for t in y['reader_ns'])
        row['reader_context'] = 'idle' if row['state'] == 'idle' else 'steady'
        for k in ('guard_waits', 'guard_resumed', 'guard_expired', 'guard_cancelled', 'guard_ns',
                  'spill_started', 'spill_sent', 'spill_seen', 'spill_resumed', 'queue_overflow',
                  'queue_queued', 'queue_popped', 'queue_heads', 'read8_packets', 'mb_packets',
                  'gc_mark_dedicated_cpu_seconds', 'gc_mark_idle_cpu_seconds',
                  'go_cpu_total_seconds', 'go_cpu_idle_seconds'):
            row[k] = y[k] - x[k]
        row.update(queue_high_water=y['queue_peak'], spill_pending=y['spill_pending'],
                   heap_goal=y['heap_goal_bytes'], heap_scannable=y['heap_scannable_bytes'])
        if row['reader_ms']:
            pauses.append(i)
    for i in pauses:
        for j, phase in [(i-1, 'before'), (i, 'completed'), (i+1, 'after')]:
            if 0 <= j < len(data):
                data[j]['reader_context'] = phase
    return pauses


def interval_gate(data, seconds, *, fifo=False):
    active = [r for r in data if r['state'] != 'idle']
    issues = []
    if (len(active) < seconds or active[-1]['end_s'] < seconds - .1 or
            any(not (0 < r['dt'] <= 1.5) for r in active) or
            any(not (i <= r['end_s'] <= i + .5) for i, r in enumerate(active[:-1], 1))):
        issues.append('incomplete one-second clock')
    for i, r in enumerate(active, 1):
        if not 0 <= r['cpu_pct'] < (300 if fifo else 50):
            issues.append(f'CPU limit in sample {i}')
        if r['dt'] >= 1 and (not r['sent'] or not r['received']):
            issues.append(f'empty sample {i}')
    return issues


def overview(data, seconds):
    active = [r for r in data if r['state'] != 'idle']
    def summary(rows):
        if not rows:
            return None
        dt = sum(r['dt'] for r in rows)
        peak = max(rows, key=lambda r: r['cpu_pct'])
        med = {k: statistics.median(r[k] for r in rows)
               for k in ('rss_bytes', 'go_live', 'go_runtime', 'malloc_live', 'goroutines')}
        return dict(samples=len(rows), seconds=dt, median=med,
                    cpu_pct=sum(r['cpu_pct']*r['dt'] for r in rows)/dt,
                    hev_pct=sum(r['hev_pct']*r['dt'] for r in rows)/dt,
                    peak_pct=peak['cpu_pct'], peak_end_s=peak['end_s'], peak_dt=peak['dt'],
                    peak_rss_bytes=max(r['rss_bytes'] for r in rows),
                    gc_cpu_pct=sum(r['gc_ms'] for r in rows)/(10*dt),
                    gc_cycles=sum(r['cycles'] for r in rows),
                    allocated_bytes=sum(r['go_allocated'] for r in rows))
    return dict(active=summary(active), warm=summary([r for r in active if 60 < r['end_s'] <= 120]),
                late=summary([r for r in active if r['end_s'] > seconds-60]),
                idle=summary(data[-3:]), reader_context={phase: summary(
                    [r for r in active if r['reader_context'] == phase])
                    for phase in ('before', 'completed', 'after', 'steady')})


def gather_receipt(samples, enabled):
    keys = ('gather_calls','gather_joined','gather_extra','gather_ns','gather_max')
    if not enabled and not any('gather_enabled' in f['go'] for f in samples):
        require(not any(k in f['go'] for f in samples for k in keys), 'incomplete gather mode')
        return None
    before = [0]*len(keys)
    for i, sample in enumerate(samples):
        g = sample['go']
        values = [g.get(k) for k in keys]
        require(g.get('gather_enabled') is enabled and
                all(type(n) is int and last <= n for n,last in zip(values,before)) and
                ((i and enabled) or not any(values)), 'invalid gather mode or clock')
        before = values
    # A tick can straddle the per-counter atomics. Reconcile only at idle.
    calls, joined, extra, elapsed, longest = before
    if enabled:
        # A joined retry must finish as a multi. A miss remains a singleton.
        # Read8 calls include a possible final blocked read. Between two
        # retries gatherPolicy consumes >=4 packets, >=65 after a miss.
        # Do not require any cooldown after the final retry.
        misses = calls - joined
        min_packets = 1 + 4*(calls-1) + 61*max(0, misses-1)
        require(0 < joined <= calls <= g['read8_calls'] and joined <= extra <= joined*7
                and joined <= g['read8_multi'] <= g['read8_calls'] - misses
                and max(calls+extra, min_packets) <= g['read8_packets']
                and 50000 <= longest < 10**9
                and longest + (calls-1)*50000 <= elapsed <= calls*longest, 'unverified gather retry')
    return dict(zip(keys,before))


def fifo_log(total, go, reads):
    """Keep numeric boundary counts in CI even when archive upload fails."""
    groups = (
        (total, 'sent received unsent lost duplicates reordered bad_packets mbit_s max_gap_ms '
                'max_send_gap_ms remaining_cpu_pct peak_rss_bytes'),
        (go, 'read8_packets peer_writes queue_heads queue_queued queue_popped queue_errors '
             'queue_disposed queue_overflow spill_started spill_resumed spill_sent spill_seen '
             'spill_pending spill_peak fifo_used fifo_disposed fifo_rejected guard_waits '
             'guard_resumed guard_expired guard_cancelled'),
        (reads, 'packets dropped'),
    )
    return {key: obj[key] for obj, names in groups for key in names.split()
            if isinstance(obj, dict) and (type(obj.get(key)) is int or
                (type(obj.get(key)) is float and math.isfinite(obj[key])))}


def export(folder, profile, result):
    seconds, family = SOAK_PROFILES[profile]
    item, = json.loads((folder/'fanout-video.json').read_bytes())
    mode = family + '-guard'
    require(item['mode'] == mode and item['soak'] == profile, 'wrong UDP run')
    result['issues'].extend(item['issues'])
    stem = 'fanout-video-' + mode
    raw = (folder/(stem + '.log')).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == item['sha256'], 'log hash')
    log = raw.decode()
    markers = [line for line in log.splitlines() if line.startswith('FV_CREDIT_EXTENDED_NS=')]
    require(markers == (['FV_CREDIT_EXTENDED_NS=750000000'] if '-extended-' in profile else []),
            'credit budget mismatch')
    fifo_markers = [line for line in log.splitlines() if line.startswith('FV_SPILL_FIFO=')]
    expected = '4096,4096' if '-fifo-reserve-' in profile else '1024,2048'
    require(fifo_markers == ([f'FV_SPILL_FIFO={expected},750000000'] if '-fifo-' in profile else []),
            'FIFO mode or budget mismatch')
    samples = records(log, 'FV_SPIKE=')
    windows = records(log, 'FV_UDP_VIDEO_WINDOW=')
    total, = records(log, 'FV_UDP_VIDEO=')
    require(total == item['total'], 'probe totals differ')
    result['total'] = {k: v for k, v in total.items() if not isinstance(v, list)}
    result['log_sha256'] = item['sha256']
    if '-fifo-' in profile and samples:
        counts = fifo_log(total, samples[-1].get('go'), item.get('reads'))
        print('FV_FIFO_BOUNDARIES=' + json.dumps(counts, sort_keys=True), flush=True)
    controls = records((folder/'fanout-spike-control.log').read_text(), '')
    data = list(intervals(samples, controls, total))
    pauses = enrich(samples, data)
    aligned = list(aligned_windows(data, windows, controls))
    result['five_second_cpu'] = cpu_context(windows)
    result['overview'] = overview(data, seconds)
    result['reader_completions'] = [data[i] for i in pauses]
    for name, rows in [('fanout-spike.csv', data), ('fanout-aligned.csv', aligned)]:
        with (folder/name).open('w', newline='') as stream:
            writer = csv.DictWriter(stream, ['mode', *rows[0]], lineterminator='\n')
            writer.writeheader()
            writer.writerows(dict(mode=mode, **r) for r in rows)
    # Write the time series before evaluating the limits so failed runs keep
    # their full peak, timing and GC context. No host-stall exemption.
    fifo = '-fifo-' in profile
    result['issues'].extend(interval_gate(data, seconds, fifo=fifo))
    if fifo:
        active = ((r['dt'], r['cpu_pct']) for r in data if r['state'] != 'idle')
        one, issues = fifo_cpu(active, 1, seconds)
        five, _ = fifo_cpu(((r['seconds'], r['remaining_cpu_pct']) for r in windows), 5, seconds)
        result['issues'].extend(issues)
        result['fifo_cpu'] = dict(one_second=one, five_seconds=five,
                                  mean_target_warning=total['remaining_cpu_pct'] >= 35)
    for issue in validate(windows, total, delivery='channel', seconds=seconds, fifo=fifo):
        if issue not in result['issues']:
            result['issues'].append(issue)
    before, after = [udp_full((folder/f'{stem}-{t}.txt').read_text()) for t in ('before', 'after')]
    path = reconcile(family, total, item['path'], after-before)
    result['path'] = path  # netstat counts the whole host and cannot identify the socket
    if not (path['full_xray_volume'] and path['matched_egress']):
        result['issues'].append('incomplete Xray or HEV path')
    result['sender'] = sender_receipt(log, seconds, windows, total)
    retry = gather_receipt(samples, '-gather-' in profile)
    if retry is not None:
        result['gather'] = retry
    require(item['status'] == 0 and item['group_comparison'] == 'spill-credit-single'
            and item['passed'] and all(k in item for k in (
                'reads', 'channels', 'group', 'guard', 'read8', 'spill', 'latency', 'dispatch', 'relief')),
            'incomplete channel receipts')
    require(item['reads']['dropped'] == 0 and item['channels']['queue_peak'] == 256
            and item['guard']['read8_buffer'] is False
            and item['guard']['read8_after'] == path['xray_rcvbuf']
            and all(s['go']['pressure64_enabled'] is False for s in samples)
            and len(pauses) == 3 and all(data[i]['state'] == 'transfer' for i in pauses),
            'incomplete normal-limit recovery')
    require(all(r['work_samples'] > 0 for r in aligned if r['seconds'] >= 1)
            and any(r['tick_report_max_ms'] is not None for r in data), 'missing host reference')
    require(samples[0]['sent'] == samples[0]['verified'] == 0 and
            sum(r['xray_received_bytes'] for r in data) == total['bytes'] and
            sum(r['xray_relay_bytes'] for r in data) == path['xray']['inbound>>>hev>>>traffic>>>downlink']
            and sum(r['hev_frames'] for r in data) == path['hev_packets']
            and all(r['sent'] == r['received'] == r['pending'] == 0 for r in data[-3:]),
            'unreconciled transfer samples')


def report(folder, profile):
    result = dict(profile=profile, issues=[])
    try:
        export(folder, profile, result)
    except (ValueError, KeyError, TypeError, ArithmeticError, IndexError, OSError) as exc:
        result['issues'].append(str(exc))
    result['passed'] = not result['issues']
    (folder/'fanout-soak.json').write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    if 'fifo_cpu' in result:
        print('FV_FIFO_CPU=' + json.dumps(result['fifo_cpu'], sort_keys=True), flush=True)
    print(profile, result['issues'] or 'PASS', result.get('overview', {}).get('active'), flush=True)
    return result['passed']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('profile', choices=SOAK_PROFILES)
    args = parser.parse_args()
    # Rebuild the same intermediate channel receipts from raw artifacts.
    os.environ.update(FV_UDP_NATIVE_WAIT='false', FV_UDP_CHANNELS='true', FV_SENDER_TRACE='true',
                      FV_SENDER_SLICES='true', FV_CHANNEL_PROCS='false', FV_QUEUE_RELIEF=args.profile)
    ok = measure(args.folder, False, drain=True, recovery=True)
    raise SystemExit(0 if report(args.folder, args.profile) and ok else 1)
