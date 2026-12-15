"""Compare session count and Xray placement on the published macOS libraries."""
import argparse
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

from fanout_report import COUNTS, SIZE
from intel_history import require


# Compare at equal packet counts per round, alternating process placement.
# Each leg starts a fresh process. The middle pair offers 41.94 Mbit/s total.
LEGS = [(16,4096,False), (16,4096,True), (1,4096,True), (1,4096,False),
        (16,2048,False), (16,2048,True), (1,4096,False), (1,4096,True),
        (16,4096,True), (16,4096,False)]
DURATION = 10
PROCS = [(16,0), (1,1), (16,2), (1,0), (16,1), (1,2)]
PROCS += PROCS[::-1]


def runtime_trial(before, after, requested):
    observed = before['gomaxprocs']
    require(observed == after['gomaxprocs'] and observed > 0 and
            (not requested or requested == observed), 'unexpected Go scheduling limit')
    for data in (before,after):
        require(data['gogc'] == 100 and data['memory_limit_bytes'] == 192*1024**2,
                'unexpected Go memory policy')
    require(after['gc_cycles'] >= before['gc_cycles'] and
            after['gc_cpu_seconds'] >= before['gc_cpu_seconds'], 'reversed Go counters')
    return dict(gomaxprocs=observed, gc_cycles=after['gc_cycles']-before['gc_cycles'],
                gc_cpu_ms=1000*(after['gc_cpu_seconds']-before['gc_cpu_seconds']),
                live_bytes=after['heap_live_bytes'], before=before, after=after)


def verify(leg, windows, total):
    sessions, pps, split = leg
    target = pps*SIZE*8/1e6
    issues = []
    require([w['window'] for w in windows] == [1,2], 'missing windows')
    require(total['stage'] == 'complete' and total['passed'] is True and not total['wall_limited']
            and total['planned_packets'] == pps*DURATION and total['unique_peers'] == sessions,
            'incomplete run')
    for r in [*windows, total]:
        n = pps*(DURATION if r is total else 5)
        require((r['streams'], r['target_pps'], r['xray_split']) == leg and
                (r['round_width'], r['mode'], r['mtu'], r['batch']) == (16,'ipv4',4000,10),
                'unexpected load or core configuration')
        require(all(r[k] == n for k in COUNTS) and r['bytes_each_direction'] == n*SIZE and
                r['seconds'] > 0 and abs(r['mbit_s']*r['seconds'] - n*SIZE*8/1e6) < 1e-5,
                'wrong packet count, bytes or timing')
        require(abs(r['cpu_pct']-r['local_cpu_pct']-r['xray_cpu_pct']) < 1e-6 and
                abs(r['remaining_cpu_pct']+r['client_cpu_pct']-r['cpu_pct']) < 1e-6 and
                r['local_cpu_pct'] >= r['client_cpu_pct'] > 0 and r['hev_cpu_pct'] > 0 and
                0 < r['rss_bytes'] <= r['peak_rss_bytes'], 'invalid local counters')
        require((r['xray_cpu_pct'] > 0 and 0 < r['xray_rss_bytes'] <= r['xray_peak_rss_bytes']) if split
                else (r['xray_cpu_pct'] == r['xray_rss_bytes'] == r['xray_peak_rss_bytes'] == 0),
                'invalid child accounting')
        if r is not total:
            if r['remaining_cpu_pct'] >= 50:
                issues.append(f"CPU >=50% in window {r['window']}")
            if r['max_gap_ms'] >= 1000:
                issues.append(f"gap >=1s in window {r['window']}")
    if abs(total['mbit_s']-target) > target*.01:
        issues.append('phase rate')
    elapsed = total['seconds']
    require(math.isclose(elapsed, sum(r['seconds'] for r in windows)), 'clock sum')
    for key in ('local_cpu_pct','xray_cpu_pct','client_cpu_pct','hev_cpu_pct','remaining_cpu_pct'):
        require(math.isclose(total[key]*elapsed, sum(r[key]*r['seconds'] for r in windows), abs_tol=1e-5),
                f'inconsistent CPU sum for {key}')
    require(total['flow_reads'] > 0 and total['flow_writes'] > 0 and
            total['flow_read_s'] > 0 and total['flow_write_s'] > 0, 'missing callback clock')
    flow = 100*(total['flow_read_s']+total['flow_write_s'])/elapsed
    other = total['remaining_cpu_pct'] - total['xray_cpu_pct'] - total['hev_cpu_pct'] - flow
    require(other >= 0, 'overlapping CPU attribution')
    return dict(flow_cpu_pct=flow, other_cpu_pct=other, target_mbit_s=target,
                residual_us_per_datagram=1e4*total['remaining_cpu_pct']*elapsed/(2*total['received']),
                peak_cpu_pct=max(r['remaining_cpu_pct'] for r in windows),
                issues=issues, passed=not issues)


def measure(root, run, procs=False):
    if run:
        require(os.getenv('GITHUB_JOB') == 'macos-released-default' and
                os.getenv('RUNNER_ENVIRONMENT') == 'github-hosted' and
                os.getenv('GITHUB_REF') == 'refs/heads/fr/macos-connected-progress-cpu',
                'requires an isolated runner')
    results = []
    legs = [(n,4096,False) for n,_ in PROCS] if procs else LEGS
    stem = 'fanout-procs' if procs else 'fanout-cost'
    for i, leg in enumerate(legs,1):
        sessions, pps, split = leg
        path = root/f'{stem}-{i:02}.log'
        requested = PROCS[i-1][1] if procs else 0
        if run:
            env = dict(os.environ, FV_UDP_SESSIONS=str(sessions), FV_UDP_STREAMS='16', FV_UDP_PPS=str(pps),
                       FV_UDP_SECONDS=str(DURATION), FV_UDP_SPLIT=str(int(split)), FV_UDP_DESKTOP='1',
                       FV_UDP_MTU='4000', FV_UDP_WALL_LIMIT='0')
            if procs:
                env['FV_UDP_RUNTIME_STUDY'] = '1'
                env.pop('GOMAXPROCS',None)
                if requested:
                    env['GOMAXPROCS'] = str(requested)
            with path.open('x') as out:
                status = subprocess.run([sys.executable,'tool/run_apple_runtime_probe.py','--timeout',
                    '90','--',root/'cost','ipv4','3972','3972'], env=env, stdout=out, stderr=subprocess.STDOUT).returncode
            path.with_suffix('.txt').write_text(str(status)+'\n')
        item = dict(leg=i, sessions=sessions, pps=pps, split=split, passed=False)
        try:
            item['status'] = int(path.with_suffix('.txt').read_text())
            log = path.read_text()
            item['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            def rows(marker):
                return [json.loads(v.split('=',1)[1]) for v in log.splitlines() if v.startswith(marker+'=')]
            windows, totals = rows('FV_UDP_WINDOW'), rows('FV_UDP_FANOUT')
            json.dumps([windows,totals], allow_nan=False)
            item['windows'] = windows
            total, = totals
            item['total'] = total
            if procs:
                item['requested'] = requested
                before, = rows('FV_GO_BEFORE')
                after, = rows('FV_GO_AFTER')
                item.update(runtime_trial(before,after,requested))
            require(item['status'] == 0 and 'PASS embedded UDP mode=ipv4' in log and
                    'UDP_POLICY=gogc=100 gomemlimit_bytes=201326592' in log and
                    'CORE=26.11.9 MODE=ipv4 MTU=4000 REQUEST=3972 REPLY=3972' in log, 'probe or policy failure')
            item.update(verify(leg, windows, total))
        except (ValueError, KeyError, TypeError, ArithmeticError, OSError) as exc:
            item['issues'] = [str(exc)]
        results.append(item)
        (root/f'{stem}.json').write_text(json.dumps(results,indent=2,allow_nan=False)+'\n')
        print(i, leg, item.get('issues') or 'PASS', flush=True)
    records = []
    for result in results:
        if 'total' in result and 'flow_cpu_pct' in result:
            records.append({k:v for k,v in {**result,**result['total']}.items()
                            if isinstance(v,(int,float,str)) and k != 'passed'})
    if records:
        with (root/f'{stem}.csv').open('w',newline='') as stream:
            writer = csv.DictWriter(stream,sorted(records[0]),lineterminator='\n')
            writer.writeheader()
            writer.writerows(records)
    return all(r['passed'] for r in results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--run', action='store_true')
    parser.add_argument('--procs', action='store_true', help='Compare the default with one and two Go execution slots')
    args = parser.parse_args()
    raise SystemExit(0 if measure(args.folder,args.run,args.procs) else 1)
