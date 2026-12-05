#!/usr/bin/env python3
"""Repeat native TCP first-connect/reconnect with the same Xray, source, transport options and load."""
import json
from pathlib import Path
import subprocess
import sys

from test_hev_nagle_comparison import describe


def main(folder):
    results=[]
    # The r1 controls and the debugger receipt are already archived. Qualify
    # the exact release recipe, including its socket options, on fresh sessions.
    variants=('candidate',)*12
    for i,variant in enumerate(variants,1):
        trial=folder/f'heap-trial-{i:02}-{variant}'
        probe=folder/'tcp-heap/probe'
        rc=subprocess.run([sys.executable,'tool/run_macos_native_vision.py','--core',str(folder/'peer'),
             '--probe',str(probe),'--profile','normal','--endpoint','default','--output',str(trial)]).returncode
        raw=trial/'native-tcp-utun.json'
        entry={'trial':i,'variant':variant,'gates_passed':rc==0,'phases':{}}
        if raw.is_file():
            native=json.loads(raw.read_text())
            entry.update({k:native[k] for k in ('probe_status','exact_transfer_verified','exact_owned_host_route_restored',
                         'core_memory_policy_verified','worker_lifecycle_verified','throughput_and_gap_verified')})
            for p in native['phases']:
                values=describe(p,[w for w in native['windows'] if w['phase']==p['phase']])
                values.pop('tail_events')
                entry['phases'][p['phase']]=values
        results.append(entry)
        (folder/'heap-trials.json').write_text(json.dumps({'trials_per_variant':12,'trials':results,
              'baseline_run':47560852966},indent=2)+'\n')
        # A fresh process checks route/address ownership before opening its own isolated utun.
    counts={v:sum(r['gates_passed'] for r in results if r['variant']==v) for v in set(variants)}
    print('All gates passed per 12 trials:',counts)
    if any(v!=12 for v in counts.values()):
        raise SystemExit('One or more trials failed its original gates; sources and measurements have been retained.')


if __name__=='__main__':
    main(Path(sys.argv[1]).resolve())
