#!/usr/bin/env python3
"""Compare the fixture origin's default TCP option and TCP_NODELAY with unchanged acceptance gates."""
import json
from pathlib import Path
import subprocess
import sys

TARGET = 41.94304
MODES = ('default', 'nodelay', 'nodelay', 'default', 'default', 'nodelay')


def metrics(p):
    last = p['last_verified_block_timing']
    def delta(a, b):
        return 1000*(last[b+'_uptime_s']-last[a+'_uptime_s'])
    first = p['phase_start_to_first_verified_block_ms']
    tail = p['endpoint_tail_events']
    base = last['client_verified_uptime_s']
    return {
        'verified_bytes': p['verified_bytes'], 'mbit_s': p['mbit_s'],
        'rate_within_one_percent': abs(p['mbit_s'] - TARGET) <= TARGET * 0.01,
        'max_progress_gap_ms': 1000*p['maximum_verified_progress_gap_s'], 'first_verified_ms': first,
        'first_recv_to_first_verified_ms': first-p['phase_start_to_first_recv_in_verified_block_ms'],
        'last_origin_lateness_ms': delta('origin_scheduled','origin_generated'),
        'last_origin_send_ms': delta('origin_generated','origin_send_returned'),
        'last_first_recv_to_verified_ms': delta('client_first_recv','client_verified'),
        'last_send_return_to_verified_ms': delta('origin_send_returned','client_verified'),
        'tcp_tx_retransmit_packets': p['tcp_client_kernel_tx_retransmit_packets'],
        'tcp_rx_out_of_order_bytes': p['tcp_client_kernel_rx_out_of_order_bytes'],
        'origin_nodelay': p['origin_nodelay'],
        'tail_events': [{**{k:v for k,v in e.items() if k != 'uptime_s'},
                         'ms_from_last_verify': round(1000*(e['uptime_s']-base),3)} for e in tail],
    }


def run(folder):
    tool = Path(__file__).with_name('run_macos_native_vision.py')
    records=[]
    counts={mode:{phase:0 for phase in ('first_connection','reconnected')} for mode in set(MODES)}
    for i,mode in enumerate(MODES,1):
        out=folder/f'endpoint-{i}-{mode}'
        rc=subprocess.run([sys.executable,str(tool),'--core',str(folder/'peer'),'--probe',str(folder/'tcp/probe'),
                           '--profile','normal','--endpoint',mode,'--output',str(out)]).returncode
        raw=out/'native-tcp-utun.json'
        if not raw.exists():
            raise SystemExit(f'Endpoint trial {i}: missing route and transfer receipts')
        data=json.loads(raw.read_text())
        record={'trial':i,'mode':mode,'all_gates_passed':rc==0,'phases':{}}
        records.append(record)
        for p in data['phases']:
            values=metrics(p)
            record['phases'][p['phase']]=values
            counts[mode][p['phase']]+=int(values['rate_within_one_percent'])
        summary={'target_mbit_s':TARGET,'duration_s_per_phase':10,'planned_trials_per_mode':3,
                 'rate_pass_count':counts,'trials':records}
        (folder/'endpoint-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
        if not (data['exact_owned_host_route_restored'] and data['exact_transfer_verified'] and
                data['worker_lifecycle_verified'] and data['vision']['verified']):
            raise SystemExit(f'Endpoint trial {i}: incomplete ownership, lifecycle or delivery proof')
    print('Endpoint trials with speed within 1%:',counts)
    if not all(r['all_gates_passed'] for r in records):
        raise SystemExit('One or more endpoint trials failed the original gates')


if __name__ == '__main__':
    run(Path(sys.argv[1]).resolve())
