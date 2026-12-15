"""Validate and preserve each UDP run, even after a timeout or missing peer."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys


CASES = [(4000, 10, 'ipv4'), (8000, 5, 'ipv4'), (8000, 5, 'ipv6'), (4000, 10, 'ipv6')]
PACKETS = 4096
STREAMS = 16
SIZE = 1280
RATE = PACKETS * SIZE * 8 / 1e6
COUNTS = ('sent', 'origin_received', 'origin_sent', 'received')
DROPS = ('queue_drops', 'bridge_drops', 'alloc_drops', 'byte_errors', 'discarded_on_close')


def queue_clean(q, sent, stopped=False):
    if any(type(n) != int or n < 0 for n in q.values()):
        return False
    # The full-size startup datagram is outside the transmission clock.
    return (q['enqueued'] == q['forwarded'] == sent + 1 and
            q['peak_sessions'] == STREAMS and q['sessions'] == (0 if stopped else STREAMS) and
            q['peak_batch_bytes'] > 0 and
            q['batch_bytes'] == (0 if stopped else q['peak_batch_bytes']) and
            q['peak_queued_bytes'] > 0 and 1 <= q['peak_per_session'] <= q['peak_queued'] and
            all(q[k] == 0 for k in DROPS + ('queued', 'queued_bytes')))


def validate(case, duration, rows, end):
    mtu, batch, mode = case
    issues = []
    planned = duration * PACKETS
    delivered = len(rows)*5*PACKETS
    if [r['window'] for r in rows] != list(range(1, len(rows)+1)) or delivered > planned:
        issues.append('missing or duplicate windows')
    if end.get('wall_limited') and end['seconds'] >= duration and delivered < planned:
        issues.append('wall limit reached below target volume')
    elif delivered != planned or end.get('wall_limited'):
        issues.append('incomplete volume')
    if not (end['passed'] is True and end['stage'] == 'complete' and end['unique_peers'] == STREAMS
            and end['planned_seconds'] == duration and end['planned_packets'] == planned):
        issues.append('incomplete transfer')
    elapsed = 0
    for i, row in enumerate(rows + [end]):
        whole = i == len(rows)
        label = 'total' if whole else f'window {i+1}'
        packets = delivered if whole else 5 * PACKETS
        sent = delivered if whole else (i+1) * packets
        if not whole:
            elapsed += row['seconds']
        if (row['mtu'], row['batch'], row['mode'], row['streams']) != (*case, STREAMS):
            issues.append(label + ' wrong configuration')
        if not (all(row[k] == packets for k in COUNTS) and row['bytes_each_direction'] == packets*SIZE):
            issues.append(label + ' packet or byte mismatch')
        if not queue_clean(row['queue'], sent):
            issues.append(label + ' HEV queue mismatch')
        if not (row['seconds'] > 0 and abs(row['elapsed_s']-elapsed) < 1e-5 and
                abs(row['mbit_s']*row['seconds'] - packets*SIZE*8/1e6) < 1e-5 and
                0 < row['rss_bytes'] <= row['peak_rss_bytes'] and
                0 < row['hev_cpu_pct'] <= row['remaining_cpu_pct'] and row['client_cpu_pct'] > 0 and
                abs(row['cpu_pct']-row['client_cpu_pct']-row['remaining_cpu_pct']) < 1e-5):
            issues.append(label + ' invalid timing or resource counters')
        if not 0 <= row['max_gap_ms'] < 1000:
            issues.append(label + ' progress gap')
        if not 0 <= row['remaining_cpu_pct'] < 50:
            issues.append(label + ' CPU >=50%')
    if not queue_clean(end['queue_after_stop'], delivered, stopped=True):
        issues.append('unreleased sessions or queue data after stop')
    if not math.isclose(elapsed, end['seconds'], abs_tol=1e-5) or abs(end['mbit_s'] - RATE) > RATE*.01:
        issues.append('phase duration or goodput')
    return issues


def parse(case, duration, log, status):
    mtu, batch, mode = case
    boundary = mtu - (48 if mode == 'ipv6' else 28)
    lines = log.splitlines()
    checks = [f'CORE=26.11.9 MODE={mode} MTU={mtu} REQUEST={boundary} REPLY={boundary}',
              f'HEV_MAX_MTU={mtu}', 'UDP_POLICY=gogc=100 gomemlimit_bytes=201326592',
              f'PASS embedded UDP mode={mode} exact request={boundary} exact reply={boundary} transport checksums and reverse tuple']
    issues = [v for v in checks if lines.count(v) != 1]
    result = dict(mtu=mtu, batch=batch, mode=mode, status=status, issues=issues,
                  log_sha256=hashlib.sha256(log.encode()).hexdigest())
    rows, totals = [], []
    if status:
        issues.append(f'probe exit {status}')
    try:
        for line in lines:
            tag, _, value = line.partition('=')
            if tag in ('FV_UDP_WINDOW', 'FV_UDP_FANOUT'):
                record = json.loads(value)
                json.dumps(record, allow_nan=False)
                (rows if tag == 'FV_UDP_WINDOW' else totals).append(record)
        end, = totals
        result.update(summary=end, windows=len(rows))
        issues.extend(validate(case, duration, rows, end))
        if rows:
            result.update(cpu_peak_pct=max(r['remaining_cpu_pct'] for r in rows),
                          cpu_ge50=[r['window'] for r in rows if r['remaining_cpu_pct'] >= 50])
    except (ValueError, KeyError, TypeError, ArithmeticError) as error:
        issues.append('invalid receipt ' + str(error))
    result['passed'] = not issues
    return result, rows


def check_pressure(case, log, status):
    mtu, batch, mode = case
    result = dict(status=status, mtu=mtu, mode=mode, batch=batch, passed=False,
                  log_sha256=hashlib.sha256(log.encode()).hexdigest())
    try:
        end, = [json.loads(v.split('=',1)[1]) for v in log.splitlines() if v.startswith('FV_UDP_PRESSURE=')]
        json.dumps(end, allow_nan=False)
        result['summary'] = end
        n = 32 * STREAMS * 12
        q = end['queue']
        result['passed'] = (status == 0 and end['passed'] is True and end['stage'] == 'complete'
            and (end['mtu'],end['batch'],end['mode']) == case
            and end['streams'] == end['unique_peers'] == STREAMS
            and end['crossed_threshold'] is True and q['peak_per_session'] > 5
            and end['rounds'] == 32 and end['packets_per_port'] == 12
            and all(end[k] == n for k in COUNTS)
            and end['bytes_each_direction'] == end['origin_bytes'] == n*1240
            and queue_clean(q,n) and queue_clean(end['queue_after_stop'],n,True)
            and q['compact_attempts'] == q['compacted']
            and (q['compacted'] > 0 if mtu == 8000 else q['compacted'] == 0))
    except (ValueError, KeyError, TypeError) as error:
        result['error'] = str(error)
    return result


def collect(folder, seconds, run):
    data = dict(duration_s=seconds, target_mbit_s_each_way=RATE, streams=STREAMS,
                cpu_scope='Percent of one core excluding the synthetic client and origin thread',
                passed=False, cases=[])
    if run and not (os.getenv('GITHUB_JOB') == 'macos-released-default' and
                    os.getenv('RUNNER_ENVIRONMENT') == 'github-hosted' and
                    os.getenv('GITHUB_REF') == 'refs/heads/fr/macos-connected-progress-cpu'):
        raise RuntimeError('Only run on the isolated macOS job')
    pressure = []
    for case in CASES:
        mtu, batch, mode = case
        log = folder / f'fanout-pressure-{mtu}-{mode}.log'
        if run:
            size = str(mtu - (48 if mode == 'ipv6' else 28))
            env = dict(os.environ, FV_UDP_DESKTOP='1', FV_UDP_MTU=str(mtu), FV_UDP_PRESSURE='1')
            with log.open('x') as out:
                status = subprocess.run([sys.executable, 'tool/run_apple_runtime_probe.py',
                    '--timeout', '35', '--', folder/f'probe-{mtu}', mode, size, size],
                    env=env, stdout=out, stderr=subprocess.STDOUT).returncode
            log.with_suffix('.txt').write_text(str(status)+'\n')
        if log.exists():
            trial = check_pressure(case, log.read_text(), int(log.with_suffix('.txt').read_text()))
            print('pressure', mtu, mode, trial['passed'], flush=True)
            pressure.append(trial)
            (folder/'fanout-pressure.json').write_text(json.dumps(pressure, indent=2)+'\n')
    records = []
    for case in CASES:
        mtu, batch, mode = case
        log = folder / f'fanout-{mtu}-{mode}.log'
        size = str(mtu - (48 if mode == 'ipv6' else 28))
        if run:
            env = dict(os.environ, FV_UDP_DESKTOP='1', FV_UDP_MTU=str(mtu),
                       FV_UDP_WALL_LIMIT='1' if seconds == 300 else '0',
                       FV_UDP_SECONDS=str(seconds), FV_UDP_STREAMS=str(STREAMS))
            with log.open('x') as out:
                status = subprocess.run([sys.executable, 'tool/run_apple_runtime_probe.py',
                    '--timeout', str(seconds*1.5+25), '--', folder/f'probe-{mtu}', mode, size, size],
                    env=env, stdout=out, stderr=subprocess.STDOUT).returncode
            log.with_suffix('.txt').write_text(str(status)+'\n')
        status = int(log.with_suffix('.txt').read_text())
        result, rows = parse(case, seconds, log.read_text(), status)
        data['cases'].append(result)
        print(mtu, mode, 'windows', len(rows), result['issues'][:6] or 'PASS', flush=True)
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get('queue'), dict):
                records.append({**{k:v for k,v in row.items() if k != 'queue'}, **row['queue']})
        data['passed'] = len(data['cases']) == len(CASES) and all(t['passed'] for t in data['cases'])
        (folder/'fanout.json').write_text(json.dumps(data, indent=2, allow_nan=False)+'\n')
        if records:
            with (folder/'fanout.csv').open('w', newline='') as stream:
                writer = csv.DictWriter(stream, sorted(set().union(*(row.keys() for row in records))),
                                        lineterminator='\n')
                writer.writeheader()
                writer.writerows(records)
    return data['passed'] and ((not run and not pressure) or
                               (len(pressure)==len(CASES) and all(t['passed'] for t in pressure)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--seconds', required=True, choices=(15,300), type=int)
    parser.add_argument('--run', action='store_true', help='Launch the four probes in Actions')
    args = parser.parse_args()
    raise SystemExit(0 if collect(args.folder, args.seconds, args.run) else 1)
