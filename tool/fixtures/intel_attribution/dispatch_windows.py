"""Join hosted Mac sender groups to the original forwarding CPU windows.

Usage: python3 -B dispatch_windows.py OUTPUT run:artifact_directory [...]
This is a descriptive report. Preserve failed trials and mixed windows,
including fractional tails. Never assign a packet to an individual wakeup.
Times in the CSV refer to intervals only. Group duration is the elapsed
time of eight send callbacks, including any preemption. P90 uses nearest
rank. A mixed window contains the first indication of fallback. Subsequent
native windows may still drain older queued data. Counter fields report
deltas unless identified as gauges or whole-trial results.
"""
import argparse
from bisect import bisect_right
import csv
import json
import math
from pathlib import Path
import statistics

from intel_history import require
from report_udp_comparison import extract as comparison
import sender_trace
from udp_spike import records
from udp_video import (BATCH_KEYS, CHANNEL_KEYS, CHANNEL_MODES, GROUP_ARMS, GROUP_KEYS,
                       GUARD_KEYS, PRESSURE_COMPARISONS, SPILL_ARMS,
                       QUEUE_WAIT_KEYS, READ8_ARMS, READ8_KEYS, SPILL_KEYS, check_pressure)


def groups(trace, start, windows):
    """Use completion time for the join, then cross-check the Swift sender lock.

    The verifier takes the CPU snapshot before locking VideoOrigin.sample().
    Groups completed in between are in Swift's counts but outside this CPU
    window. Check its peak separately, using that original sample boundary.
    """
    ends = [float(r[5]) - start for r in trace]
    require(all(a <= b for a, b in zip([0.] + ends, ends)), 'sender clock order')
    counts = [int(r[8]) for r in trace]
    durations = [(float(r[5]) - float(r[4])) * 1e6 for r in trace]
    previous = sampled = 0
    elapsed = 0.
    for i, w in enumerate(windows, 1):
        require(w['window'] == i and w['seconds'] > 0 and
                abs(w['elapsed_s'] - elapsed - w['seconds']) < 1e-6, 'video clock order')
        elapsed = w['elapsed_s']
        end = bisect_right(ends, elapsed, lo=previous)
        advanced = sampled + math.ceil(w['sent'] / 8)
        require(0 <= sampled <= advanced <= len(trace) and sum(counts[sampled:advanced]) == w['sent'],
                'sender window volume')
        require(abs(max(durations[sampled:advanced], default=0.) - w['max_burst_ms'] * 1000)
                < sender_trace.EPS * 1e6, 'sender window peak')
        # A preemption after recording end and before taking the sender
        # lock may leave one uncommitted group at the CPU boundary.
        require(end <= advanced + 1 and sampled <= end, 'sender snapshot drift')
        values = sorted(durations[previous:end])
        n = len(values)
        yield dict(groups=n, trace_sent=sum(counts[previous:end]), sample_lead_groups=advanced-end,
                   burst_mean_us=statistics.mean(values) if n else None,
                   burst_p90_us=values[math.ceil(.9*n)-1] if n else None,
                   burst_max_us=max(values, default=None), bursts_gt200us=sum(v > 200 for v in values))
        previous, sampled = end, advanced
    require(previous == sampled == len(trace), 'unmatched groups')


def counters(frames, arm, windows, *, pressure=False):
    """Subtract the setup exchange. Peak values are cumulative gauges.

    Native heads are physical sends, not a count of actual task wakeups.
    Atomics are sampled separately, so only reconcile volume after drain.
    """
    check_pressure(frames,arm,pressure)
    tagged = any(k in f['go'] for f in frames for k in BATCH_KEYS)
    keys = CHANNEL_KEYS + (BATCH_KEYS if tagged else ())
    grouped = arm in GROUP_ARMS or 'group_enabled' in frames[0]['go']
    read8 = arm in READ8_ARMS or 'read8_enabled' in frames[0]['go']
    spill = arm in SPILL_ARMS or 'spill_enabled' in frames[0]['go']
    guard = arm=='guard' or 'guard_enabled' in frames[0]['go']
    if grouped:
        keys += GROUP_KEYS
    if read8:
        keys += READ8_KEYS
    if spill:
        keys += tuple(k for k in SPILL_KEYS if k!='spill_pending')
    if guard:
        keys += GUARD_KEYS
    if 'queue_waits' in frames[0]['go']:
        keys += QUEUE_WAIT_KEYS
    first = frames[0]
    prev = first
    for f in frames:
        go = f['go']
        if grouped:
            require(go.get('group_enabled') is (arm in GROUP_ARMS), 'wrong grouping arm')
        if read8:
            require(go.get('read8_enabled') is (arm in READ8_ARMS), 'wrong read8 arm')
        if spill:
            require(go.get('spill_enabled') is (arm in SPILL_ARMS) and type(go.get('spill_pending')) is int
                    and go['spill_pending']>=0, 'wrong spill arm')
        if guard:
            require(go.get('guard_enabled') is (arm=='guard') and
                    (arm=='guard' or not any(go.get(k) for k in GUARD_KEYS)), 'wrong guard arm')
        require(type(go['queue_mode']) is int and go['queue_mode'] == CHANNEL_MODES[arm]
                and type(go['gomaxprocs']) is int and go['gomaxprocs'] == first['go']['gomaxprocs']
                and go['gomaxprocs'] > 0, 'scheduler or channel mode')
        require(all(type(go.get(k)) is int and go[k] >= prev['go'][k] >= 0 for k in keys),
                'incomplete or decreasing channel counter')
        prev = f
    active = [(f['time'] - first['time'], f) for f in frames[:-3]]
    prior = first
    for w in windows:
        matches = [f for t, f in active if abs(t - w['elapsed_s']) < 1e-6]
        require(len(matches) == 1, 'missing window boundary')
        current = matches[0]
        a, b = prior['go'], current['go']
        dt = current['time'] - prior['time']
        require(abs(dt - w['seconds']) < 1e-6 and dt > 0 and current['sys'] >= prior['sys'],
                'system CPU clock')
        state = ('native' if a['queue_errors'] else 'mixed' if b['queue_errors'] else 'channel')
        delta = {k: b[k] - a[k] for k in keys if k not in ('mb_max', 'queue_active', 'queue_peak', 'queue_wait_max_ns')}
        if grouped:
            delta['group_enabled'] = b['group_enabled']
        if read8:
            delta['read8_enabled'] = b['read8_enabled']
        if pressure:
            delta['pressure64_enabled'] = b['pressure64_enabled']
        if spill:
            delta.update(spill_enabled=b['spill_enabled'], spill_pending=b['spill_pending'],
                         spill_peak_to_date=b['spill_peak'])
            if state=='channel' and (a['spill_pending'] or b['spill_pending'] or
                                     any(delta[k] for k in SPILL_KEYS[:4])):
                state = 'spill'
            del delta['spill_peak']
        if guard:
            delta.update(guard_enabled=b['guard_enabled'], guard_max_ns_to_date=b['guard_max_ns'])
            del delta['guard_max_ns']
        if arm in ('relief','wake32') or 'runnable' in b or 'gc_pause' in b:
            from channel_latency import latency_delta
            delta.update(latency_delta(a,b))
        yield dict(path=state, gomaxprocs=b['gomaxprocs'], queue_mode=b['queue_mode'],
                   process_system_pct=(current['sys'] - prior['sys']) * 100 / dt,
                   queue_peak_to_date=b['queue_peak'], queue_active=b['queue_active'],
                   wait_max_ns_to_date=b.get('queue_wait_max_ns'), mb_max_to_date=b.get('mb_max'), heads_per_s=delta['queue_heads'] / dt, **delta)
        prior = current
    require(prior is frames[-4], 'missing end sample')


def extract(folder, run):
    # Reuse the same hash, byte, path, host-clock and original gate checks.
    trials, aligned, _ = comparison(folder, run)
    work = records((folder/'fanout-spike-control.log').read_text(), '')
    cases = json.loads((folder/'fanout-video.json').read_bytes())
    modes = [c['mode'] for c in cases]
    require(modes in (['ipv6-channels','ipv6-borrow','ipv4-borrow','ipv4-channels'],
                      ['ipv6-borrow','ipv6-single','ipv4-single','ipv4-borrow'],
                      ['ipv6-borrow','ipv6-relief','ipv4-relief','ipv4-borrow'],
                      ['ipv6-borrow','ipv6-grouped','ipv4-grouped','ipv4-borrow'],
                      ['ipv6-grouped','ipv6-read8','ipv4-read8','ipv4-grouped'],
                      ['ipv6-read8','ipv6-spill','ipv4-spill','ipv4-read8'],
                      ['ipv6-spill','ipv6-guard','ipv4-guard','ipv4-spill'],
                      ['ipv6-relief','ipv6-wake32','ipv4-wake32','ipv4-relief']), 'dispatch trials')
    rows = []
    require(len(trials) == len(cases), 'missing trial')
    for trial, case in zip(trials, cases):
        mode = trial['mode']
        log = (folder/f'fanout-video-{mode}.log').read_text()
        frames = records(log, 'FV_SPIKE=')
        windows = records(log, 'FV_UDP_VIDEO_WINDOW=')
        with (folder/f'fanout-sender-{mode}.csv').open() as stream:
            require(stream.readline().strip() == sender_trace.HEADER, 'sender header')
            trace = list(csv.reader(stream))
        origin = frames[0]['time']
        summary, _ = sender_trace.analyze(trace, origin, case['total'], work)
        sender_trace.policy(mode, log.splitlines(), summary)
        sent = list(groups(trace, origin, windows))
        channel = list(counters(frames, mode.split('-')[1], windows,
                                pressure=case.get('group_comparison') in PRESSURE_COMPARISONS))
        identified = [r for r in aligned if r['mode'] == mode]
        require(len(windows) == len(identified) == len(sent) == len(channel), 'missing window')
        peak = max(windows, key=lambda w: w['remaining_cpu_pct'])
        for w, source, times, path in zip(windows, identified, sent, channel):
            require(w['window'] == source['window'], 'misaligned video window')
            row = {k: v for k, v in source.items() if not k.startswith('go_') or k in ('go_live','go_runtime')}
            row['bridge_queue_peak'] = row.pop('queue_peak')
            row.update(peak_window=w is peak, short_tail=w is windows[-1] and w['seconds'] < 1,
                       trial_passed=trial['passed'], trial_issues=trial['issues'],
                       trial_peak_cpu_pct=trial['peak_cpu_pct'], trial_lost=trial['lost'],
                       trial_outside_queue=trial['writes_outside_queue'], trial_verified=trial['received'],
                       trial_channel_verified=trial['channel_verified'],
                       trial_dispatch_verified=trial.get('dispatch_verified'),
                       process_cpu_pct=w['cpu_pct'], write_batches=w['write_batches'],
                       flow_write_cpu_pct=w['flow_write_cpu_pct'], **times, **path)
            if 'spill_verified' in trial:
                row.update(trial_spill_verified=trial['spill_verified'],trial_spill_rearmed=trial['spill_rearmed'],
                           trial_writes_unaccounted=trial['writes_unaccounted'])
            if 'guard_verified' in trial:
                row.update(trial_guard_verified=trial['guard_verified'],trial_guard_exercised=trial['guard_exercised'])
            rows.append(row)
    return rows


def associations(rows):
    """Unweighted Pearson r across windows. Descriptive, not causal."""
    result = {}
    controls = ('socket_us', 'hash_us')
    for key in ('burst_mean_us','burst_p90_us','queue_heads','write_batches',
                'origin_cpu_pct','client_cpu_pct','process_system_pct','mb_one', *controls):
        pairs = [(r['cpu_pct'], r[key]) for r in rows if r.get(key) is not None
                 and (key not in controls or r.get('work_samples', 0) > 0)]
        if len(pairs) > 1:
            x, y = zip(*pairs)
            if min(x) != max(x) and min(y) != max(y):
                mx, my = statistics.mean(x), statistics.mean(y)
                cov = math.fsum((a-mx)*(b-my) for a,b in pairs) / (len(pairs)-1)
                result[key] = round(cov / statistics.stdev(x) / statistics.stdev(y), 4)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out', type=Path)
    parser.add_argument('inputs', nargs='+', help='run:artifact_directory, once per architecture')
    args = parser.parse_args()
    rows, seen = [], set()
    for entry in args.inputs:
        run, folder = entry.split(':', 1)
        batch = extract(Path(folder), run)
        key = (run, batch[0]['arch'])
        require(key not in seen, 'duplicate architecture for run')
        seen.add(key)
        rows.extend(batch)
        cohorts = [('all', batch), ('channel', [r for r in batch if r['path'] == 'channel'])]
        if any(r['short_tail'] for r in batch):
            cohorts.append(('excluding_short_tail', [r for r in batch if not r['short_tail']]))
        for label, sample in cohorts:
            print(*key, label, len(sample), json.dumps(associations(sample), sort_keys=True))
    args.out.mkdir(exist_ok=True, parents=True)
    with (args.out/'macos-dispatch.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, list(dict.fromkeys(k for r in rows for k in r)), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


if __name__ == '__main__':
    main()
