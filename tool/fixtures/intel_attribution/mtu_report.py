"""Report the Intel window-673 ABBA trials or the sustained MTU candidate."""
import argparse
import csv
import json
import math
from pathlib import Path
from statistics import mean

import cpu_windows
from intel_history import require
from report import Controls, overlap
from startup_report import split


ABBA = (4000, 8000, 8000, 4000)
GROUPS = ('plain', 'group', 'group', 'plain')
WINDOW_BYTES = 25 * 1024**2
RATE = 41.94304
STAGES = ('steady', 'slow', 'intermediate', 'catchup', 'reconnected')


def stage(phase, window, hour=False):
    """Follow cpu_replay.swift, even if an actual catch-up was slower than scheduled."""
    if phase == 'reconnected':
        return 'reconnected'
    if hour and 36 < window <= 684:
        return 'steady'
    pair, position = divmod(window - 1, 6)
    if (position >= 3) != (pair % 2 == 0):
        return 'steady'
    return ('slow', 'intermediate', 'catchup')[position % 3]


def aggregate(rows):
    # Equal volumes, unequal durations. Count each independent work sample once.
    n = len(rows)
    elapsed = sum(w['seconds'] for w in rows)
    samples = sum(w['samples'] for w in rows)
    result = dict(windows=n, bytes=n*WINDOW_BYTES, seconds=elapsed,
                  mbit_s=n*WINDOW_BYTES*8/elapsed/1e6,
                  peak_cpu_pct=max(w['cpu_pct'] for w in rows),
                  peak_process_pct=max(w['process_pct'] for w in rows),
                  windows_ge50=sum(w['ge50'] for w in rows),
                  max_gap_ms=max(w['max_gap_ms'] for w in rows),
                  peak_rss_mib=max(w['rss_mib'] for w in rows),
                  down_packets=sum(w['down_packets'] for w in rows),
                  up_packets=sum(w['up_packets'] for w in rows),
                  control_samples=samples,
                  control_ms=sum(w['samples']*w['control_ms'] for w in rows)/samples)
    for metric in ('cpu', 'hev', 'adapter', 'process', 'client', 'origin'):
        cost = sum(w[metric+'_ms'] for w in rows)
        result[metric+'_pct'] = cost / (10*elapsed)
        result[metric+'_ms_per_25mib'] = cost / n
    return result


def groups(rows):
    result = {'first_connection': aggregate([w for w in rows if w['phase'] == 'first_connection'])}
    for name in STAGES:
        result[name] = aggregate([w for w in rows if w['stage'] == name])
    return result


def sensitivity(root, rows, variants=ABBA):
    """Post-hoc descriptive comparison. Never change the CSV, the gates or the pairing."""
    limits = dict(socket_us=1.10, hash_us=1.10, mbit_s=1.05)
    legs = []
    a_name, b_name = map(str, variants[:2])
    for i, variant in enumerate(variants, 1):
        trial_name = f'mtu-{i:02d}-{variant}'
        control = Controls(root/trial_name)
        leg = []
        for w in rows:
            if w['trial'] != trial_name or w['phase'] != 'first_connection':
                continue
            samples = control.work(w['start'], w['end'])
            require(len(samples) == w['samples'], 'control coverage changed')
            leg.append(dict(w, socket_us=mean(v['socket_us'] for v in samples),
                            hash_us=mean(v['hash_us'] for v in samples),
                            outside_adapter_ms=w['cpu_ms']-w['adapter_ms']))
        require(len(leg) == 36, 'incomplete first-connection comparison')
        legs.append(leg)

    pairs = []
    matched = []
    for a, b in ((legs[0], legs[1]), (legs[3], legs[2])):
        for x, y in zip(a, b):
            require(x['window'] == y['window'], 'misaligned ABBA pair')
            if all(0 < min(x[k], y[k]) and max(x[k], y[k]) <= limit*min(x[k], y[k])
                   for k, limit in limits.items()):
                pairs.append({f'trial_{a_name}':x['trial'], f'trial_{b_name}':y['trial'],
                              'window':x['window'], 'stage':x['stage'],
                              'ratios':{k:max(x[k],y[k])/min(x[k],y[k]) for k in limits}})
                matched.append((x, y))
    result = dict(scope='Post-hoc first-connection comparison only. The full gates remain unchanged.',
                  rule='Same window of adjacent AB and BA legs. Larger/smaller per-window means.',
                  max_ratios=limits, total_pairs=72, matched_pairs=len(pairs), pairs=pairs)
    if not matched:
        return result
    by_variant = {}
    for name, arm in zip((a_name, b_name), zip(*matched)):
        stats = aggregate(arm)
        stats['mean_window_control_ms'] = mean(w['control_ms'] for w in arm)
        outside = mean(w['outside_adapter_ms'] for w in arm)
        stats['outside_adapter_ms_per_25mib'] = outside
        stats['outside_adapter_pct'] = outside * len(arm) / (10*stats['seconds'])
        stats['outside_adapter_and_hev_ms_per_25mib'] = outside - stats['hev_ms_per_25mib']
        by_variant[name] = stats
    a, b = by_variant[a_name], by_variant[b_name]
    result['by_mtu' if variants == ABBA else 'by_variant'] = by_variant
    result['lower_cpu_pairs'] = sum(y['cpu_ms'] < x['cpu_ms'] for x, y in matched)
    result['lower_outside_adapter_pairs'] = sum(y['outside_adapter_ms'] < x['outside_adapter_ms']
                                                for x, y in matched)
    result[f'change_pct_{b_name}_vs_{a_name}'] = {
        k:100*(b[k]/v-1) for k,v in a.items() if k.endswith('_ms_per_25mib') and v > 0}
    return result


def aligned_send(phase, control):
    """Join a verified prefix to a recorded write only when byte counts and clocks agree."""
    read = phase['interior_reads']
    if read['max_s'] < 1 or phase['tcp_client_kernel_rx_out_of_order_bytes'] or (
            phase['utun_downlink_tcp_payload_bytes_written'] != phase['verified_bytes']):
        return None
    boundary = read['block']*65536 + read['prefix']
    for event in phase['utun_downlink_longest_gaps']:
        start = event['after_write_started_uptime_s']
        end = event['after_write_completed_uptime_s']
        if not (event['tcp_payload_bytes_after'] == boundary and
                0 <= event['tcp_payload_bytes_before'] < boundary and
                start <= read['start'] < end):
            continue
        # A receiver already has the prefix at the next recv. Wall time to
        # the sender's trailing marker cannot be interpreted as delivery time.
        return dict(write=event, block=read['block'], prefix=read['prefix'],
                    next_read_started_s=read['start'],
                    prefix_observed_within_ms=(read['start']-start)*1000,
                    write_span_ms=(end-start)*1000,
                    timer_late_ms=overlap(control.late, start, end)[0]*1000,
                    direct_late_ms=overlap(control.direct, start, end)[0]*1000)
    return None


def trial(folder, mtu, hour=False):
    native = json.loads((folder/'vision-normal/native-tcp-utun.json').read_text())
    # The long candidate reuses the hour receipt schema and its independent controls.
    report, rows = cpu_windows.read(folder, replay=not hour, published_hour=hour)
    require(len(native['windows']) == len(rows) == (722 if hour else 38), 'incomplete window coverage')
    issues = []
    for path in (folder.parent/'recovery.txt', folder/'recovery.txt'):
        if path.is_file():
            schedule = path.read_text().strip()
            if schedule != 'window-673':
                issues.append(f'unexpected recovery schedule {schedule!r}')
    for key in ('core_memory_policy_verified', 'runtime_variant_verified', 'verified_continuity',
                'throughput_and_gap_verified'):
        if native.get(key) is not True:
            issues.append(key)
    if native.get('runner_arch') != 'x86_64' or native.get('probe_status') != 0:
        issues.append('runner architecture or probe status')
    for phase in native['phases']:
        label = phase['phase']
        stats = report['phases'][label]
        stats.update(mtu=phase['tunnel_mtu'], mss=phase['tcp_client_snd_mss'],
                     kernel_rx_bytes=phase['tcp_client_kernel_rx_bytes'],
                     out_of_order_bytes=phase['tcp_client_kernel_rx_out_of_order_bytes'])
        if stats['mtu'] != mtu or stats['mss'] != mtu - 40:
            issues.append(f"{label}: expected IPv4 MTU/MSS {mtu}/{mtu-40}")
        if stats['kernel_rx_bytes'] != stats['bytes'] or phase['failed'] or not phase['qualified']:
            issues.append(f'{label}: incomplete transfer')
        # The source varies its rate within each phase, so the 1% gate is per phase.
        if (abs(stats['mbit_s'] - RATE) > .01*RATE or
                abs(stats['mbit_s'] - stats['bytes']*8/1e6/stats['seconds']) > 1e-6):
            issues.append(f'{label}: phase rate')
        if not 0 <= stats['gap_ms'] < 1000:
            issues.append(f'{label}: phase gap')
    for w, raw in zip(rows, native['windows']):
        require(w['phase'] == raw['phase'], 'unexpected phase order')
        w.update(stage=stage(w['phase'], w['window'], hour), mtu=mtu,
                 observed_mtu=report['phases'][w['phase']]['mtu'],
                 mss=report['phases'][w['phase']]['mss'], trial=folder.name,
                 process_pct=raw['cpu_one_core_percent'],
                 process_ms=raw['cpu_one_core_percent']*w['seconds']*10)
        require(all(math.isfinite(v) for v in w.values() if isinstance(v, float)),
                'non-finite window measurement')
        tag = f"{w['phase']} #{w['window']}"
        if not 0 <= w['cpu_pct'] < 50:
            issues.append(f'{tag}: CPU {w["cpu_pct"]:.4f}%')
        if not 0 <= w['max_gap_ms'] < 1000:
            issues.append(f'{tag}: gap {w["max_gap_ms"]:.4f} ms')
    report.update(groups=groups(rows), issues=issues)
    if hour:
        require((folder/'recovery.txt').read_text().strip() == 'window-673', 'missing recovery profile')
        udp = json.loads((folder/'mtu-udp.json').read_text())
        if udp.get('udp_batch') != 5 or not udp.get('passed') or len(udp['cases']) != 8:
            issues.append('missing bounded UDP verification')
        report['segments'] = {key:aggregate(rows[a:b]) for key,a,b in
                              [('early',0,36), ('uniform',36,684), ('late',684,720)]}
        report['quarters'] = [aggregate(rows[i:i+180]) for i in range(0,720,180)]
        report['uniform_cost_rho'] = cpu_windows.association(rows[36:684])
        report['recoveries'] = {key:aggregate([w for w in segment if w['stage']=='catchup'])
                                for key, segment in [('early',rows[:36]), ('late',rows[684:720])]}
        first, reconnect = native['phases']
        report['aligned_send'] = aligned_send(first, Controls(folder))
        report['reconnect_startup'] = split(reconnect)
        report['schedule'] = 'MTU 8000, 3 min replay / 54 min uniform / 3 min replay / 10 s reconnect'
        report['passed'] = not issues
    return report, rows


def check_grouping(folder, variant):
    import mtu_batch
    log = folder/'vision-normal/native-tcp-utun.log'
    receipts = [json.loads(line[len(mtu_batch.MARKER):]) for line in log.read_text().splitlines()
                if line.startswith(mtu_batch.MARKER)]
    phases = json.loads(log.with_suffix('.json').read_text())['phases']
    if variant == 'plain':
        require(not receipts, 'grouping active in control')
        return []
    require(len(receipts) == len(phases) == 2, 'missing grouped transfer or reconnect')
    return [mtu_batch.validate(s, phase) for s, phase in zip(receipts, phases)]


def collect(root, batch=False):
    trials, rows = {}, []
    variants = GROUPS if batch else ABBA
    for i, variant in enumerate(variants, 1):
        name = f'mtu-{i:02d}-{variant}'
        mtu = 8000 if batch else variant
        try:
            item, measurements = trial(root/name, mtu)
            if batch:
                try:
                    item['batch'] = check_grouping(root/name, variant)
                except (OSError, ValueError, KeyError, TypeError) as error:
                    item['issues'].append(f'batch accounting: {error}')
                for row in measurements:
                    row['variant'] = variant
            if rows and measurements[0]['start'] < rows[-1]['end']:
                item['issues'].append('reused or out-of-order guest interval')
            # Validate the leg before adding it, so a corrupt file cannot spoil the other three.
            json.dumps(item, allow_nan=False)
            rows.extend(measurements)
        except (OSError, ValueError, KeyError, TypeError, IndexError, ArithmeticError) as error:
            item = dict(issues=[f'{type(error).__name__}: {error}'])
        trials[name] = dict(mtu=mtu, passed=not item['issues'], **item)
    by_variant = {}
    for variant in variants[:2]:
        names = {f'mtu-{i:02d}-{v}' for i,v in enumerate(variants, 1) if v == variant}
        selected = [w for w in rows if w['trial'] in names]
        complete = len(selected) == 76
        passed = complete and all(trials[k]['passed'] for k in names)
        by_variant[str(variant)] = dict(complete=complete, passed=passed, groups=groups(selected) if complete else {})
    report = dict(passed=all(t['passed'] for t in by_variant.values()), trials=trials,
                  cpu_scope='Percent of one core excluding client and origin, including the utun adapter',
                  schedule='window-673', window_bytes=WINDOW_BYTES, phase_target_mbit_s=RATE)
    report['by_variant' if batch else 'by_mtu'] = by_variant
    try:
        report['sensitivity'] = sensitivity(root, rows, variants)
    except (OSError, ValueError, KeyError, TypeError, IndexError, ArithmeticError) as error:
        report['sensitivity'] = dict(unavailable=str(error))
    return report, rows


def write(root, prefix, hour=False, batch=False):
    report, rows = trial(root, 8000, True) if hour else collect(root, batch)
    prefix.parent.mkdir(parents=True, exist_ok=True)
    with prefix.with_suffix('.csv').open('w', newline='') as stream:
        fields = ['trial', 'mtu', 'mss', 'stage', 'phase', 'window']
        fields += sorted({k for w in rows for k in w} - set(fields) - {'control_samples'})
        writer = csv.DictWriter(stream, fields, lineterminator='\n', extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    prefix.with_suffix('.json').write_text(json.dumps(report, indent=2, allow_nan=False)+'\n')
    for name, item in report.get('trials', {'hour':report}).items():
        print(name, ' | '.join(item['issues']) or 'PASS')
    return report['passed']


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root', type=Path)
    parser.add_argument('prefix', type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--hour', action='store_true', help='Bounded MTU candidate with early and late recoveries')
    mode.add_argument('--batch', action='store_true', help='Single frames vs up to four frames per datagram')
    args = parser.parse_args()
    raise SystemExit(0 if write(args.root, args.prefix, args.hour, args.batch) else 1)
