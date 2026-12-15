"""Measure one UDP downlink on the released libraries without a per-round handshake."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from instrument import replace
from intel_history import require

SECONDS = 60
PPS = 4096
PAYLOAD = 1280
TARGET = PPS*PAYLOAD*8/1e6


def generate():
    src = Path(__file__).resolve().parents[1]/'macos_embedded_udp_probe.swift'
    code = src.read_text()
    code = replace(code, r'        print("ORIGIN reply=\(sent)")', '')
    code = replace(code, 'sendto(fd, bytes.baseAddress, bytes.count, 0, $0, senderLength)',
                   'sendto(fd, bytes.baseAddress, bytes.count, MSG_DONTWAIT, $0, senderLength)')
    code = replace(code, '        bridge.start()', '''        let workerCPU = PacketBridgeProbe.ThreadCPU()
        bridge.start()''')
    code = replace(code, '            let code = runProbeWorker(bridge, config: configuration)',
                   '''            workerCPU.start()
            let code = runProbeWorker(bridge, config: configuration)
            workerCPU.stop()''')
    anchor = '@main\nprivate struct EmbeddedUDPProbe'
    video = Path(__file__).with_suffix('.swift').read_text()
    code = replace(code, anchor, video + '\n' + anchor)
    anchor = '        print("PASS embedded UDP mode='
    return replace(code, anchor, '''        try runVideo(flow: flow, source: source, target: target,
                     worker: workerCPU, sendReply: sendAgain)
''' + anchor)


def validate(rows, end):
    issues = []
    n = SECONDS*PPS
    require(len(rows) >= SECONDS//5 and [w['window'] for w in rows] == list(range(1,len(rows)+1)),
            'incomplete five-second coverage')
    if 'clock_groups' in end:
        require(end['clock_groups'] == 4 and 0 <= end['drain_ms'] and
                sum(r['control_packets'] for r in rows) == end['control_packets'], 'bad sender receipt')
        require(0 <= end['missing_ranges'] <= end['lost'] and 0 <= end['longest_missing'] <= end['lost']
                and ((end['lost'] == end['longest_missing'] == end['missing_ranges'] == 0
                      and end['first_missing'] == end['last_missing'] == -1)
                     or (0 <= end['first_missing'] <= end['last_missing'] < end['sent']
                         and end['longest_missing'] * end['missing_ranges'] >= end['lost'] > 0)),
                'bad missing packet receipt')
        if end['timed_out']:
            issues.append('origin timeout')
        if end['lost'] > 0 and end['drain_ms'] < 2000:
            issues.append('short drain')
    require(end['planned_seconds'] == SECONDS and end['planned_packets'] == n, 'wrong target')
    require(sum(end['sent_by_100ms']) == end['sent'] and end['sent'] + end['unsent'] == n and
            end['sent'] - end['received'] == end['lost'], 'unknown delivery balance')
    require(abs(sum(w['seconds'] for w in rows)-end['seconds']) < 1e-5, 'invalid time coverage')
    for k in ('cpu_pct','origin_cpu_pct','client_cpu_pct','remaining_cpu_pct','hev_cpu_pct'):
        require(abs(sum(w['seconds']*w[k] for w in rows)-end['seconds']*end[k]) < 1e-4, k+' sum')
    for key in ('sent','received','bad_packets','duplicates','reordered'):
        require(end[key] == sum(w[key] for w in rows), 'inconsistent '+key)
    for i, w in enumerate(rows+[end],1):
        require(w['seconds'] > 0 and w['received']*PAYLOAD == w['bytes'] and
                0 < w['rss_bytes'] <= w['peak_rss_bytes'], 'invalid volume, duration or RSS')
        require(abs(w['remaining_cpu_pct'] + w['client_cpu_pct'] + w['origin_cpu_pct'] -
                    w['cpu_pct']) < 1e-5, 'CPU arithmetic')
        require(abs(w['mbit_s']*w['seconds'] - w['bytes']*8/1e6) < 1e-5 and
                abs(w['offered_mbit_s']*w['seconds'] - w['sent']*PAYLOAD*8/1e6) < 1e-5,
                'speed mismatch')
        if not 0 <= w['remaining_cpu_pct'] < 50:
            issues.append(f'CPU limit in {i}' if w is not end else 'mean CPU limit')
        if not 0 <= w['max_gap_ms'] < 1000:
            issues.append(f'gap in {i}' if w is not end else 'phase gap')
    if not (end['sent'] == end['received'] == n and end['passed'] is True
            and end['lost'] == end['bad_packets'] == end['duplicates'] == 0):
        issues.append('inexact delivery')
    if end['sender_seconds'] <= 0 or abs(end['sent']*PAYLOAD*8/1e6/end['sender_seconds']-TARGET)>TARGET*.01:
        issues.append('origin send rate')
    if any(abs(end[k]-TARGET)>TARGET*.01 for k in ('offered_mbit_s','mbit_s')):
        issues.append('phase rate')
    return issues


def measure(folder, run):
    if run:
        require(os.getenv('GITHUB_JOB') == 'macos-released-default' and
                os.getenv('RUNNER_ENVIRONMENT') == 'github-hosted' and
                os.getenv('GITHUB_REF') == 'refs/heads/fr/macos-connected-progress-cpu',
                'requires an isolated runner')
    results, rows = [], []
    for mode, bound in [('ipv4','3972'),('ipv6','3952')]:
        path = folder / f'fanout-video-{mode}.log'
        if run:
            env = dict(os.environ, FV_UDP_DESKTOP='1', FV_VIDEO_SECONDS=str(SECONDS))
            def udp_stats(stage):
                with (folder / f'fanout-video-{mode}-{stage}.txt').open('x') as out:
                    subprocess.run(['/usr/sbin/netstat','-s','-p','udp'],stdout=out,stderr=subprocess.STDOUT,
                                   check=True,timeout=10)
            udp_stats('before')
            with path.open('x') as out:
                status = subprocess.run([sys.executable,'tool/run_apple_runtime_probe.py','--timeout',
                    str(SECONDS+60),'--',folder/'cost',mode,bound,bound],
                    env=env,stdout=out,stderr=subprocess.STDOUT).returncode
            path.with_suffix('.txt').write_text(str(status)+'\n')
            udp_stats('after')
        item = dict(mode=mode, issues=[])
        try:
            item['status'] = int(path.with_suffix('.txt').read_text())
            log = path.read_text()
            item['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            def extract(tag):
                return [json.loads(v.split('=',1)[1]) for v in log.splitlines() if v.startswith(tag+'=')]
            windows, totals = extract('FV_UDP_VIDEO_WINDOW'),extract('FV_UDP_VIDEO')
            json.dumps([windows,totals],allow_nan=False)
            rows.extend(dict(r,mode=mode) for r in windows)
            if (item['status'] != 0 or f'PASS embedded UDP mode={mode}' not in log or
                f'CORE=26.11.9 MODE={mode} MTU=4000 REQUEST={bound} REPLY={bound}' not in log or
                'UDP_POLICY=gogc=100 gomemlimit_bytes=201326592' not in log):
                item['issues'].append('probe or policy failure')
            total, = totals
            item['total'] = total
            item['issues'].extend(validate(windows,total))
            item['peak_cpu_pct'] = max(r['remaining_cpu_pct'] for r in windows)
        except (ValueError, KeyError, TypeError, ArithmeticError, OSError) as exc:
            item['issues'].append(str(exc))
        item['passed'] = not item['issues']
        results.append(item)
        (folder/'fanout-video.json').write_text(json.dumps(results,indent=2,allow_nan=False)+'\n')
        print(mode,item['issues'] or 'PASS',flush=True)
    if rows:
        with (folder/'fanout-video.csv').open('w',newline='') as stream:
            writer = csv.DictWriter(stream, sorted(set().union(*(r.keys() for r in rows))),lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)
    return all(r['passed'] for r in results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--generate',action='store_true')
    group.add_argument('--run',action='store_true')
    args = parser.parse_args()
    if args.generate:
        (args.folder/'Cost.swift').write_text(generate())
    else:
        raise SystemExit(0 if measure(args.folder,args.run) else 1)
