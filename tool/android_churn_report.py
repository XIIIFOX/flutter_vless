#!/usr/bin/env python3
"""Verify Android churn receipts and align process and Go samples on guest uptime."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import statistics

from android_vless_resources import WORKERS
from summarize_android_worker_gc import collections, stats


def timeseries_pick(rows, key, time_ms, maximum_distance=5000):
    if not rows:
        raise ValueError(f"No {key} observations at {time_ms}")
    row = min(rows, key=lambda value: abs(value[key] - time_ms))
    if abs(row[key] - time_ms) > maximum_distance:
        raise ValueError(f"Missing observation within {maximum_distance} ms of {time_ms}")
    return row


def verify_waves(waves, peer):
    ids = set(range(800))
    observed = [int(value) for value in re.findall(r'^CHURN verified id=([0-9]+) up=5120 down=8192$', peer, re.M)]
    if Counter(observed) != Counter(ids):
        raise ValueError("Origin must verify and answer 200 distinct IDs per series, including direct")
    if len(waves) != 4:
        raise ValueError("Expected direct control plus three independent VPN series")
    for number, wave in enumerate(waves):
        rows = wave['connections']
        lag = sorted(r['start_lateness_ms'] for r in rows)
        if (wave['series'] != number or [r['id'] for r in rows] != list(range(number*200, (number+1)*200))
                or wave['verified_upload'] != 200*5120 or wave['verified_download'] != 200*8192
                or any(r.get('error_stage') or r.get('eof_ms',0) < 300 for r in rows)
                or min(r['lifetime_ms'] for r in rows) < 300 or min(lag) < 0
                or lag[189] > 250 or lag[-1] > 1000
                or any(r['start_ms'] != wave['start_ms'] + index*100 + r['start_lateness_ms']
                       for index, r in enumerate(rows))
                or number and wave['idle_end_ms'] - wave['end_ms'] < 60000):
            raise ValueError(f"Invalid TCP churn series {number}")
        if number and wave['start_ms'] < waves[number-1].get('idle_end_ms', waves[number-1]['end_ms']):
            raise ValueError("Overlapping measured series")


def report(directory):
    def read(name):
        return json.loads((directory / name).read_text())
    device = read('tcp-churn.json')
    waves = device['waves']
    gate_errors = []
    try:
        verify_waves(waves, (directory/'vless-peer.log').read_text())
    except ValueError as error:
        gate_errors.append(str(error))
    def successes(wave):
        return sum(not r.get('error_stage') and 'eof_ms' in r for r in wave['connections'])
    gc_lines = (directory / 'vless-tun-gc.log').read_text().splitlines()
    tun_gc = collections(gc_lines)
    lost_cycles = tun_gc[-1][1] - tun_gc[0][1] + 1 - len(tun_gc)
    if lost_cycles:
        raise ValueError(f"Missing {lost_cycles} tun2socks GC cycles")
    sys_stats = device['xray_stats']
    if any(b[k] < a[k] for a,b in zip(sys_stats, sys_stats[1:])
           for k in ('numgc','totalalloc','pausetotalns','mallocs','frees')):
        raise ValueError("Xray counters regressed")
    resources = [json.loads(line) for line in (directory / 'vless-resources.jsonl').read_text().splitlines()]
    coverage = read('vless-resource-coverage.json')
    diagnostics = [r for r in resources if all(w in r['workers'] for w in WORKERS)]
    wire = read('churn-peer-wire.json')
    if wire['kernel_drops'] != 0 or not any('syn_ack_ms' in f for f in wire['flows']):
        gate_errors.append('Outer TCP capture is incomplete')
    # Timestamp alignment derives from host ADB poll start and the paired Android /proc/uptime.
    # This is an approximate phase boundary; records keep the measured clock spread.
    offsets = [r['host_cpu_poll_start_monotonic_ms']-r['guest_uptime_ms'] for r in diagnostics]
    clock_offset = statistics.median(offsets)
    phases = []
    for wave in waves[1:]:
        start, end = wave['start_ms'], wave['end_ms']
        markers = {}
        for label, when in {'before':start, 'end':end, 'idle_5s':end+5000,
                            'idle_30s':end+30000,'idle_60s':end+60000}.items():
            go = timeseries_pick(sys_stats, 'at_ms', when)
            kernel = timeseries_pick(diagnostics, 'guest_uptime_ms', when)
            fd = timeseries_pick(device['tun_fds'],'at_ms',when)
            workers = {w:{name: kernel['workers'][w].get(name) for name in ('pid','start_ticks','rss_kib','rss_anon_kib','rss_file_kib','swap_kib')}
                       for w in WORKERS}
            markers[label] = {'target_ms':when, 'resource_at_ms':kernel['guest_uptime_ms'], 'xray_go':go, 'workers':workers,
                              'tun_socket_fds':fd}
        flows=[f for f in wire['flows'] if start+clock_offset <= f['syn_ms'] <= end+clock_offset]
        handshake=[f for f in flows if 'syn_ack_ms' in f]
        orderly=[f['fin_ms']-f['syn_ack_ms'] for f in handshake if 'fin_ms' in f]
        outer={'syn':len(flows),'syn_ack':len(handshake),'with_fin':len(orderly),
               'median_syn_ack_to_first_fin_ms':statistics.median(orderly) if orderly else None,
               'reset_before_fin':sum('reset_ms' in f and ('fin_ms' not in f or f['reset_ms'] < f['fin_ms']) for f in handshake)}
        stages = {k: [r[k] for r in wave['connections'] if k in r]
                  for k in ('connected_ms','tls_ready_ms','response_header_ms','verified_body_ms','eof_ms')}
        phases.append({'series':wave['series'],'verified_sockets':successes(wave),
                       'controlled_peer_outer_tcp':outer,
                       'errors_by_stage':dict(Counter(r['error_stage'] for r in wave['connections'] if 'error_stage' in r)),
                       'elapsed_since_launch_median_ms':{k:statistics.median(v) if v else None for k,v in stages.items()},
                       'median_socket_duration_ms':statistics.median(r['lifetime_ms'] for r in wave['connections']),
                       'actual_first_to_last_start_ms':wave['connections'][-1]['start_ms']-wave['connections'][0]['start_ms'],
                       'requested_rate':10, 'verified_upload_bytes':wave['verified_upload'],
                       'verified_download_bytes':wave['verified_download'], 'load':stats(resources,tun_gc,start,end),
                       'idle':stats(resources,tun_gc,end,wave['idle_end_ms']), 'markers':markers})
    generations = {w:{(m['workers'][w]['pid'],m['workers'][w]['start_ticks'])
                      for p in phases for m in p['markers'].values()} for w in WORKERS}
    if any(len(g)!=1 for g in generations.values()):
        raise ValueError("Worker generations changed across waves")
    return {'transport':device['transport'], 'runtime':read('published-runtime.json'),
            'underlay':device['underlay'], 'peer_uplink_only_seconds':0,
            'peer_wire':{'flow_count':len(wire['flows']),'capture_kernel_drops':wire['kernel_drops'],
                         'host_minus_guest_median_ms':clock_offset,'alignment_spread_ms':max(offsets)-min(offsets)},
            'integrity_gate_errors':gate_errors, 'direct_control_verified_sockets':successes(waves[0]),
            'vpn_verified_sockets':sum(successes(w) for w in waves[1:]), 'tun_gc_trace_cycles':len(tun_gc),
            'tun_gc_missing_cycles':lost_cycles, 'resource_sampler_failures':coverage['failed_samples'],
            'measurement':'Xray statssys from the serving Go runtime; alloc counts objects not yet freed, sys includes all runtime arenas. '
                          'tun2socks GC logs report rounded live MiB at collections. Its socket FD count includes baseline sockets and '
                          'can differ from internal gVisor sessions. HEV is not used on Android. Times are emulator elapsed realtime.',
            'phases':phases}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory',type=Path)
    path=parser.parse_args().directory
    summary=report(path)
    (path/'churn-memory.json').write_text(json.dumps(summary,indent=2,allow_nan=False)+'\n')
    if summary['integrity_gate_errors']:
        raise SystemExit('; '.join(summary['integrity_gate_errors']))
    print(f"{summary['transport']}: 200 direct controls + 600 verified VPN exchanges; {summary['tun_gc_trace_cycles']} TUN GC events.")
