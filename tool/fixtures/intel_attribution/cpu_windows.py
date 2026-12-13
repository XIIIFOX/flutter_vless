"""Offline CPU attribution. Preserve all observed windows and the real 50% gate."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import mean, median

from intel_history import bounds, require, spearman, windows
from report import Controls, gc_envelope, overlap


def cost(row, samples):
    """A window always verifies 25 MiB. Its duration need not be five seconds."""
    dt = row['duration_s']
    require(dt > 0 and abs(row['mbit_s'] * dt - 209.7152) < .00001, 'unexpected window volume')
    residual = row['residual_pct']
    require(abs(row['process_pct'] - row['client_pct'] - row['origin_pct'] - residual) < 1e-6,
            'inconsistent CPU attribution')
    work = sorted((v['socket_us'] + v['hash_us']) / 1000 for v in samples)
    require(len(work) > 2 and min(work) > 0, 'insufficient fixed-work measurements')
    return dict(cpu_pct=residual, ge50=residual >= 50, cpu_ms=residual * dt * 10,
                above_50_ms=max(0, residual - 50) * dt * 10,
                hev_ms=row['hev_pct'] * dt * 10, other_ms=(residual - row['hev_pct']) * dt * 10,
                client_ms=row['client_pct'] * dt * 10, origin_ms=row['origin_pct'] * dt * 10,
                process_system_ms=row['process_system_pct'] * dt * 10,
                down_packets=round(row['down_pps'] * dt), up_packets=round(row['up_pps'] * dt),
                samples=len(work), control_ms=mean(work), median_sample_ms=median(work),
                max_sample_ms=max(work), drop_one_ms=mean(work[:-1]), drop_two_ms=mean(work[:-2]))


def receive_summary(phase, control):
    """Use measured guest uptime. A timer miss can overlap a TCP gap."""
    def coincident(a, b):
        require(control.start <= a <= b <= control.end, 'inconsistent guest time')
        return dict(longest_timer_late_ms=1000*overlap(control.late, a, b)[1],
                    longest_direct_late_ms=1000*overlap(control.direct, a, b)[1])

    middle = dict(phase['interior_reads'])
    longest = phase['maximum_verified_progress_gap_s']
    ge250 = phase['progress_gaps_at_least_250ms']
    ge1 = phase['progress_gaps_at_least_1s']
    require(0 <= middle['ge1s'] <= middle['ge250ms'] <= middle['ge100ms'] <= phase['verified_bytes']//65536
            and middle['ge250ms'] <= ge250 and middle['ge1s'] <= ge1 <= ge250
            and 0 <= middle['max_s'] <= longest + 1e-6, 'inconsistent receive counts')
    for count, threshold in [(ge1, 1), (ge250, .25)]:
        require((count > 0) == (longest >= threshold), 'inconsistent gap threshold')
    for key, threshold in [('ge100ms', .1), ('ge250ms', .25), ('ge1s', 1)]:
        require((middle[key] > 0) == (middle['max_s'] >= threshold), 'inconsistent receive threshold')
    if middle['max_s']:
        require(0 < middle['prefix'] < 65536 and 0 <= middle['block'] < phase['verified_bytes']//65536,
                'first read counted as an interior wait')
        middle.update(coincident(middle['start'], middle['start'] + middle['max_s']))
    gaps = []
    for event in phase['longest_progress_gaps']:
        a, b = event['client_previous_progress_uptime_s'], event['client_verified_uptime_s']
        require(abs(b-a-event['gap_s']) < 1e-6, 'gap clock disagreement')
        gaps.append(dict(**event, **coincident(a, b)))
    require((not gaps and not ge250) or (0 < len(gaps) <= ge250 and
            abs(max(g['gap_s'] for g in gaps) - longest) < 1e-6), 'missing worst gap')
    return dict(ge250ms=ge250, ge1s=ge1, interior=middle, longest_gaps=gaps,
                timer=phase['origin_timer'])


def read(folder, replay, published_hour=False):
    native = folder/'vision-normal/native-tcp-utun.json'
    control = Controls(folder)
    data = json.loads(native.read_text())
    require(data['exact_transfer_verified'] and data['vision']['verified'] and data['worker_lifecycle_verified']
            and data['exact_owned_host_route_restored'], 'incomplete transfer or cleanup')
    lengths = dict(first_connection=180 if replay else 3600, reconnected=10)
    require(data['expected_phase_seconds'] == lengths and
            [p['phase'] for p in data['phases']] == list(lengths), 'unexpected transfer')
    inputs = [native, folder/'direct.jsonl', folder/'direct.json']
    if replay or published_hour:
        inputs.append(native.with_name('adapter.json'))
        adapter = json.loads(inputs[-1].read_text())
        require(len(adapter) == sum(lengths.values())//5, 'incomplete adapter report')
    records = []
    phases = {}
    for p in data['phases']:
        label = p['phase']
        _, start, _, end = bounds(p)
        require(control.start <= start < end <= control.end, 'missing control')
        require(p['verified_bytes'] == lengths[label] * 5242880, 'bad volume')
        source = [w for w in data['windows'] if w['phase'] == label]
        phase_rows = []
        for i, (a, b, r) in enumerate(windows(data, p)):
            w = source[i]
            require(w['verified_bytes'] == 26214400, 'bad window size')
            samples = control.work(a, b)
            row = dict(phase=label, window=i+1, start=a, end=b, seconds=b-a, mbit_s=r['mbit_s'],
                       **cost(r, samples), rss_mib=w['rss_bytes']/2**20,
                       max_gap_ms=r['max_gap_ms'], waits=w['bridge_backpressure_waits_total'],
                       gc_envelope_ms=gc_envelope(p, a-start, b-start))
            if row['ge50'] and not replay:
                row['control_samples'] = [
                    dict(offset_s=round(v['from']-a, 9), wall_ms=round(1000*(v['to']-v['from']), 6),
                         socket_us=v['socket_us'], hash_us=v['hash_us']) for v in samples]
            if replay or published_hour:
                item = adapter[len(records)]
                require((item['phase'], item['window']) == (label, i+1) and
                        all(item[k] > 0 for k in ('read_cpu_ms','write_cpu_ms','read_batches','write_batches')),
                        'wrong adapter window')
                row.update(item)
                row['adapter_ms'] = item['read_cpu_ms'] + item['write_cpu_ms']
            if published_hour:
                row.update(process_pct=r['process_pct'], end_elapsed_s=w['elapsed_s'])
            records.append(row)
            phase_rows.append(row)
        integral = sum(r['cpu_ms'] for r in phase_rows)
        require(abs(integral / (10*p['seconds']) - p['cpu_excluding_client_and_origin_percent']) < .00001,
                'window costs do not reconstruct phase CPU')
        phases[label] = dict(bytes=p['verified_bytes'], mbit_s=p['mbit_s'], seconds=p['seconds'],
                             cpu_pct=p['cpu_excluding_client_and_origin_percent'],
                             peak_pct=max(r['cpu_pct'] for r in phase_rows),
                             rss_mib=p['peak_rss_bytes']/2**20, send_retries=p['send_retries_total'],
                             client_retransmitted=p['tcp_client_kernel_tx_retransmit_bytes'],
                             gap_ms=1000*p['maximum_verified_progress_gap_s'],
                             ge50=[r['window'] for r in phase_rows if r['ge50']])
        if published_hour:
            phases[label].update(receive=receive_summary(p, control),
                                 process_mean_pct=p['cpu_one_core_percent'],
                                 process_peak_pct=max(w['process_pct'] for w in phase_rows),
                                 gc_cycles=p['go_runtime_end']['gc_cycles']-p['go_runtime_start']['gc_cycles'],
                                 adapter_pct=sum(w['adapter_ms'] for w in phase_rows)/(10*p['seconds']))
    digests = {str(v.relative_to(folder)): hashlib.sha256(v.read_bytes()).hexdigest() for v in inputs}
    result = dict(phases=phases, sources=digests)
    if published_hour:
        result['control'] = control.describe()
        result['checks'] = {k:data[k] for k in ('core_memory_policy_verified', 'exact_transfer_verified',
            'throughput_and_gap_verified', 'verified_continuity', 'worker_lifecycle_verified',
            'exact_owned_host_route_restored')}
        result['checks']['all_windows_below_50'] = not any(r['ge50'] for r in records)
    if not replay:
        # The paired-hour parent waits 60 s before starting the Vision child.
        # Leave 5 s clear of that boundary, including the control's launch time.
        require(records[0]['start'] > control.start + 55, 'short lead-in')
        result['pre_transfer_control_ms'] = []
        for n in range(11):
            a = control.start + 5*n
            work = control.work(a, a+5)
            require(work and max(s['to'] for s in work) < records[0]['start'], 'control not isolated')
            result['pre_transfer_control_ms'].append(mean((s['socket_us']+s['hash_us'])/1000 for s in work))
    return result, records


def association(rows):
    """Rank costs on equal volumes. Compare simultaneous and neighboring intervals."""
    x = [r['cpu_ms'] for r in rows]
    y = [r['control_ms'] for r in rows]
    def changes(a):
        return [v - u for u, v in zip(a, a[1:])]
    return dict(same=spearman(x, y), previous=spearman(x[1:], y[:-1]), next=spearman(x[:-1], y[1:]),
                changes=spearman(changes(x), changes(y)))


def summarize(rows):
    cols = ('cpu_ms', 'hev_ms', 'other_ms', 'client_ms', 'origin_ms', 'down_packets', 'up_packets',
            'process_system_ms', 'control_ms', 'drop_one_ms', 'drop_two_ms')
    baseline = {k:median(r[k] for r in rows) for k in cols}
    breaches = []
    for i, r in enumerate(rows):
        if not r['ge50']:
            continue
        ranks = {k:1+sum(other[k] > r[k] for other in rows) for k in cols}
        before = rows[i-1] if i else None
        breaches.append(dict(**r, relative_to_median={k:r[k]/baseline[k] for k in cols},
                             descending_rank=ranks, previous=before))
    return dict(windows=len(rows), median=baseline, breaches=breaches, rho=association(rows))


def compare(rows):
    """Compare slot three on each side of the pair. Keep every measurement."""
    require(len(rows)==36, 'six pairs required')
    pairs = []
    cols = ('mbit_s', 'cpu_pct', 'cpu_ms', 'control_ms', 'adapter_ms', 'hev_ms', 'other_ms')
    for i in range(6):
        first, second = rows[6*i+2], rows[6*i+5]
        steady, recovery = (first, second) if i%2 == 0 else (second, first)
        pairs.append(dict(pair=i+1, steady=steady['window'], recovery=recovery['window'],
                          recovery_over_steady={k:recovery[k]/steady[k] for k in cols}))
    def pool(arm):
        selected = [rows[p[arm]-1] for p in pairs]
        seconds = sum(w['seconds'] for w in selected)
        cpu = sum(w['cpu_ms'] for w in selected)
        return dict(seconds=seconds, cpu_ms=cpu, cpu_pct=cpu/(seconds*10),
                    mean_fixed_work_ms=mean(w['control_ms'] for w in selected))
    return dict(pairs=pairs, median_ratio={k:median(p['recovery_over_steady'][k] for p in pairs)
                                          for k in cols}, steady=pool('steady'), recovery=pool('recovery'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('prefix', type=Path)
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument('--replay', action='store_true')
    profile.add_argument('--published-hour', action='store_true')
    args = parser.parse_args()
    result, rows = read(args.folder, args.replay, args.published_hour)
    first = [r for r in rows if r['phase']=='first_connection']
    result['attribution'] = summarize(first)
    args.prefix.parent.mkdir(exist_ok=True, parents=True)
    if args.replay:
        result['comparison'] = compare(first)
    if args.replay or args.published_hour:
        with args.prefix.with_suffix('.csv').open('w', newline='') as out:
            columns = [k for k in rows[0] if k != 'control_samples']
            writer = csv.DictWriter(out, columns, lineterminator='\n')
            writer.writeheader()
            writer.writerows({k:r[k] for k in columns} for r in rows)
    args.prefix.with_suffix('.json').write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    print(args.prefix.name, result['phases']['first_connection']['ge50'], result['attribution']['rho'])


if __name__ == '__main__':
    main()
