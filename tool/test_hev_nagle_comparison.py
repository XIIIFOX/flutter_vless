#!/usr/bin/env python3
"""Compare two verified HEV binaries with the same Xray, Swift bridge and default origin socket."""
import json
import os
from pathlib import Path
import subprocess
import sys

from test_macos_vision_endpoint import metrics


def describe(row,windows):
    wall=sum(w['window_s'] for w in windows)
    m=metrics(row)
    m['cpu_one_core_percent']={}
    for label,field in [('whole','cpu_one_core_percent'),('residual','remaining_cpu_one_core_percent'),('hev','hev_cpu_one_core_percent')]:
        m['cpu_one_core_percent'][label]=dict(mean=sum(w[field]*w['window_s'] for w in windows)/wall,
                                              peak=max(w[field] for w in windows))
    m['rss_mib']={'peak':max(w['rss_bytes'] for w in windows)/2**20,'end':windows[-1]['rss_bytes']/2**20}
    m.update(down_packets_per_s=row['down_packets_per_second'],up_packets_per_s=row['up_packets_per_second'],
             pure_ack_packets=row['pure_ack_packets'],elapsed_s=row['seconds'])
    return m


def run(folder):
    tool=Path(__file__).with_name('run_macos_native_vision.py')
    names=('published','nodelay')
    short=[names[i] for i in [0,1,1,0,0,1]]
    # Reverse the order of the longer pair on the other architecture.
    long=names if os.environ.get('RUNNER_ARCH')=='X64' else reversed(names)
    measured=[(s,10) for s in short]+[(s,180) for s in long]
    counts={s:{p:0 for p in ('first_connection','reconnected')} for s in names}
    records=[]
    for i,(name,seconds) in enumerate(measured,1):
        out=folder/f'hev-compare-{i}-{name}'
        probe=folder/('tcp/probe' if name=='published' else 'tcp-nodelay/probe')
        rc=subprocess.run([sys.executable,str(tool),'--core',str(folder/'peer'),'--probe',str(probe),
                           '--profile','normal','--endpoint','default' if seconds==10 else 'steady','--output',str(out)]).returncode
        raw=out/'native-tcp-utun.json'
        if not raw.exists():
            raise SystemExit(f'HEV trial {i}: missing route and transfer receipts')
        data=json.loads(raw.read_text())
        r=dict(trial=i,hev=name,first_s=seconds,reconnect_s=10,all_gates_passed=rc==0,phases={})
        records.append(r)
        for p in data['phases']:
            phase=p['phase']
            m=describe(p,[w for w in data['windows'] if w['phase']==phase])
            assert m['origin_nodelay'] is False
            r['phases'][phase]=m
            if seconds==10:
                counts[name][phase]+=int(m['rate_within_one_percent'])
        summary={'target_mbit_s':41.94304,'short_rate_pass_count':counts,'short_pairs_per_group':3,'trials':records}
        (folder/'hev-nagle-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
        if not (data['exact_owned_host_route_restored'] and data['exact_transfer_verified'] and
                data['worker_lifecycle_verified'] and data['vision']['verified']):
            raise SystemExit(f'HEV trial {i}: incomplete ownership, lifecycle or delivery proof')
    print('HEV trials with both phases timed separately within 1%:',counts)
    if not all(r['all_gates_passed'] for r in records):
        raise SystemExit('One or more HEV trials failed the original gates')


if __name__=='__main__':
    run(Path(sys.argv[1]).resolve())
