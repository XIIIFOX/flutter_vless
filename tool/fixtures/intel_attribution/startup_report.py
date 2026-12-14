"""Verify the startup timeline and keep every A/B endpoint, including failed gates."""
import argparse
import csv
import json
from pathlib import Path
from statistics import median

from intel_history import bounds, ms, require
from report import Controls, overlap


def split(phase):
    t = phase['startup_uptime_s']
    began, bulk, _, _ = bounds(phase)
    client = ['phase_started', 'client_connect_started', 'client_connected', 'client_nonce_started',
              'client_nonce_sent', 'client_ready_wait_started', 'client_ready_wait_returned',
              'client_bulk_signal', 'client_first_read_started', 'client_first_recv', 'client_first_verified']
    server = ['origin_accept_started', 'origin_accepted', 'origin_nonce_read_started', 'origin_nonce_read',
              'origin_ready_signal', 'origin_bulk_wait_started', 'origin_bulk_wait_returned', 'origin_first_generated']
    for keys in (client, server):
        require(all(t[a] <= t[b] for a, b in zip(keys, keys[1:])), 'reversed startup clock')
    # bulk is reconstructed from the last block and two time differences.
    require(t['client_ready_wait_returned'] - 1e-9 <= bulk <= t['client_bulk_signal'] + 1e-9 and
            t['origin_ready_signal'] <= t['client_ready_wait_returned'] <= t['client_bulk_signal']
            <= t['origin_bulk_wait_returned'] <= t['origin_first_generated'] <= t['client_first_recv'],
            'inconsistent synchronization')
    start, end = t['client_nonce_started'], t['client_first_verified']
    require(t['client_connected'] == start and abs(t['phase_started'] - began) < 1e-6 and
            abs(ms(bulk-start)-phase['nonce_to_bulk_ready_ms']) < .001 and
            abs(ms(end-began)-phase['phase_start_to_first_verified_block_ms']) < .001 and
            end-start <= phase['maximum_verified_progress_gap_s'] + 1e-6, 'changed verification clock')
    # The origin and client run concurrently. Only the client spans are additive.
    intervals = [start, t['client_nonce_sent'], t['client_ready_wait_returned'],
                 t['client_bulk_signal'], t['client_first_read_started'], t['client_first_recv'], end]
    fields = ['write_ms', 'ready_wait_ms', 'setup_ms', 'pre_read_ms', 'recv_ms', 'check_ms']
    row = {key: ms(b-a) for key, a, b in zip(fields, intervals, intervals[1:])}
    return dict(nonce_start_s=start, verified_s=end, phase_to_first_ms=ms(end-began),
                connect_ms=ms(start-t['client_connect_started']), gap_ms=ms(end-start), **row,
                accept_relative_to_nonce_ms=ms(t['origin_accepted']-start),
                origin_read_ms=ms(t['origin_nonce_read']-t['origin_nonce_read_started']),
                ready_wake_ms=ms(t['client_ready_wait_returned']-t['origin_ready_signal']),
                origin_wake_ms=ms(t['origin_bulk_wait_returned']-t['client_bulk_signal']))


def observations(folder):
    control = Controls(folder)
    handshakes = [r for line in (folder/'direct.jsonl').read_text().splitlines()
                  if (r := json.loads(line))['kind'] == 'handshake']
    require(handshakes and all(r['due'] <= r['from'] <= r['connected'] <= r['accepted'] <=
            r['received'] <= r['to'] for r in handshakes), 'missing loopback handshake control')
    trials = json.loads((folder/'startup-pairs.json').read_text())
    phases = ('first_connection', 'reconnected')
    order = [(pair, variant, label) for pair in range(1, 7)
             for variant in (('sync', 'tcp') if pair % 2 else ('tcp', 'sync')) for label in phases]
    require([(r['pair'], r['variant'], r['phase']) for r in trials] == order, 'incomplete or misordered pairs')
    base = folder/'vision-normal'
    samples = json.loads((base/'memory.json').read_text())
    require(len(samples) == 77 and all(s['regions_sampled'] == (s['scope'] == 'stopped')
            and s['complete'] for s in samples), 'unexpected VM sampling')
    for label in phases:
        setup = [s for s in samples if s['phase'] == label and s['blocks'] == 0]
        require([s['point'] for s in setup] == ['ready', 'begin'], 'missing startup samples')
        trials.append(dict(pair=0, variant='tcp', phase=label, sample_ms=[s['sample_ms'] for s in setup]))
    for trial in trials:
        pair, arm, label = trial['pair'], trial['variant'], trial['phase']
        path = folder / f'endpoint-startup-{pair}-{arm}' if pair else base
        data = json.loads((path/'native-tcp-utun.json').read_text())
        require(data['exact_owned_host_route_restored'] and data['exact_transfer_verified'] and
                data['worker_lifecycle_verified'] and data['vision']['verified'], 'incomplete trial')
        p = data['phases'][phases.index(label)]
        require(p['phase'] == label and p['verified_bytes'] == (18874368000 if not pair and
                label == phases[0] else 52428800), 'wrong phase or volume')
        spans = split(p)
        a, b = spans['nonce_start_s'], spans['verified_s']
        require(control.start <= a < b <= control.end and
                abs(spans['gap_ms']-trial.get('gap_ms', spans['gap_ms'])) < .001, 'missing startup coverage')
        # A once-per-second handshake usually falls outside the measured interval.
        # Keep its offset so a nearby observation cannot be mistaken for an overlap.
        near = min(handshakes, key=lambda r: abs(r['from']-a))
        windows = [w for w in data['windows'] if w['phase'] == label]
        yield dict(pair=pair, sampler='walk' if arm == 'sync' else 'light', phase=label,
                   status=trial.get('status', ''), **spans,
                   ready_sample_ms=trial['sample_ms'][0], begin_sample_ms=trial['sample_ms'][1],
                   late_timer_overlap_ms=ms(overlap(control.late, a, b)[0]),
                   late_direct_overlap_ms=ms(overlap(control.direct, a, b)[0]),
                   control_offset_ms=ms(near['from']-a), control_duration_ms=ms(near['to']-near['from']),
                   max_gap_ms=ms(p['maximum_verified_progress_gap_s']), mbit_s=p['mbit_s'],
                   mean_cpu_pct=p['cpu_excluding_client_and_origin_percent'],
                   peak_cpu_pct=max(w['remaining_cpu_one_core_percent'] for w in windows),
                   peak_rss_mib=p['peak_rss_bytes']/2**20, bytes=p['verified_bytes'],
                   retransmit_bytes=p['tcp_client_kernel_tx_retransmit_bytes'])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    rows = list(observations(args.folder))
    args.output.parent.mkdir(exist_ok=True, parents=True)
    with args.output.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    for label in ('first_connection', 'reconnected'):
        for arm in ('walk', 'light'):
            group = [r for r in rows if r['pair'] and r['phase'] == label and r['sampler'] == arm]
            print(label, arm, 'median first block ms', median(r['gap_ms'] for r in group),
                  'median setup + pre-read ms', median(r['setup_ms']+r['pre_read_ms'] for r in group))


if __name__ == '__main__':
    main()
