"""Check the evidence from the original three-wave TCP churn fixture."""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path

MIB = 1024 * 1024
FIELD_FOOTPRINT_GROWTH_BYTES = round(17.06 * MIB)
GO_FIELDS = ('heap_live_bytes', 'runtime_memory_bytes', 'heap_allocated_total_bytes',
             'gc_cycles', 'gc_cpu_seconds', 'goroutines')
MEMORY_FIELDS = ('footprint_bytes', 'rss_bytes', 'malloc_in_use_bytes', 'malloc_allocated_bytes',
                 'hev_ring_bytes', 'hev_live', 'bridge_queued_bytes')
GO_CLASSES = ('/memory/classes/heap/objects:bytes', '/memory/classes/heap/free:bytes',
              '/memory/classes/heap/unused:bytes', '/memory/classes/heap/released:bytes',
              '/memory/classes/heap/stacks:bytes', '/memory/classes/total:bytes',
              '/gc/heap/frees:bytes', '/gc/heap/objects:objects')


def receipts(lines, label):
    prefix = label + '='
    return [json.loads(line[len(prefix):]) for line in lines if line.startswith(prefix)]


def brief(row):
    return {**{k: row[k] for k in MEMORY_FIELDS}, **{k: row['go'][k] for k in GO_FIELDS},
            **row.get('go_classes', {})}


def analyze(samples, traffic):
    errors = []
    rounds = []
    if not samples or len({r.get('pid') for r in samples}) != 1:
        errors.append('Missing samples or process changed')
    if not samples or samples[0]['stage'] != 'baseline_start' or len([r for r in samples if r['stage']=='baseline']) != 5:
        errors.append('Missing natural baseline')
    if any(not all(isinstance(r['go'].get(k), (int, float)) for k in GO_FIELDS) for r in samples):
        return {'errors': errors + ['Missing Go metrics'], 'rounds': rounds}
    for prev, row in zip(samples, samples[1:]):
        if (row['elapsed_s'] <= prev['elapsed_s'] or row['process_cpu_s'] < prev['process_cpu_s'] or
                any(row['go'][k] < prev['go'][k] for k in ('gc_cycles','gc_cpu_seconds','heap_allocated_total_bytes'))):
            errors.append('Non-monotonic resource sample')
            break
    if any(r['hev_created']-r['hev_destroyed']!=r['hev_live'] or r['hev_live']<0 or r['hev_ring_bytes']<0
           for r in samples):
        errors.append('Inconsistent HEV session lifecycle')
    if len(traffic) != 3 or [r.get('round') for r in traffic] != [1,2,3]:
        errors.append('Missing or duplicated series receipt')
    for seq in range(1,4):
        rows = [r for r in samples if r['round']==seq and not r['stage'].startswith('after_')]
        stage = {r['stage']:r for r in rows}
        load = [r for r in rows if r['stage']=='burst']
        required = ('before_burst','drain_0','drain_5','drain_30','drain_60')
        if not load or any(sum(r['stage']==k for r in rows)!=1 for k in required):
            errors.append(f'Round {seq}: missing measured load or drain checkpoint')
            continue
        before, drained = stage['before_burst'], stage['drain_60']
        if (len(load) < 30 or len(rows) < 90 or
                any(b['elapsed_s']-a['elapsed_s'] > 3 for a,b in zip(rows,rows[1:]))):
            errors.append(f'Round {seq}: gaps in burst or cooldown memory sampling')
        if not (19.9 <= stage['drain_0']['elapsed_s']-before['elapsed_s'] < 40):
            errors.append(f'Round {seq}: incorrect burst observation duration')
        if any(abs(stage[f'drain_{sec}']['elapsed_s']-stage['drain_0']['elapsed_s']-sec)>1.5 for sec in (5,30,60)):
            errors.append(f'Round {seq}: incorrect natural drain timing')
        tr = next((r for r in traffic if r.get('round')==seq), {})
        if (any(tr.get(k)!=200 for k in ('connections','origin_verified','client_verified_eof')) or
                tr.get('upload_bytes')!=200*5120 or tr.get('download_bytes')!=200*8192 or
                tr.get('duration_s')!=20 or tr.get('offered_connections_per_s')!=10 or
                tr.get('hold_s')!=0.32 or not 19.4<=tr.get('launch_span_s',0)<=20.4 or
                not 0<=tr.get('max_schedule_error_s',99)<=0.5 or
                not 0.30<=tr.get('median_connection_lifetime_s',0)<6):

            errors.append(f'Round {seq}: pacing or end-to-end TCP integrity failed')
        wire = tr.get('outer_tcp',{})
        timing = tr.get('application_median_s',{})
        # The field observation was an external kernel TCP socket. Application
        # wait-for-EOF can include extra time in the proxy after useful data.
        if (any(wire.get(k)!=200 for k in ('syn','syn_ack','with_fin')) or
                wire.get('capture_kernel_drops')!=0 or wire.get('reset_before_fin')!=0 or
                not 0.20<=(wire.get('median_syn_ack_to_first_fin_s') or 0)<=0.8 or
                not 0.30<=timing.get('first_byte',0)<=timing.get('last_byte',0)<=timing.get('eof',0)<6):
            errors.append(f'Round {seq}: outer TCP lifetime or application receipt timing failed')
        if (drained['hev_created']-before['hev_created']!=200 or
                drained['hev_destroyed']-before['hev_destroyed']!=200 or
                drained['hev_live']!=0 or drained['hev_ring_bytes']!=0 or
                max(r['hev_live'] for r in load)==0 or max(r['hev_ring_bytes'] for r in load)==0 or
                drained['bridge_queued_bytes']!=0 or
                drained['bridge_up_packets']<=before['bridge_up_packets'] or
                drained['bridge_down_packets']<=before['bridge_down_packets']):
            errors.append(f'Round {seq}: session or ring retention, missing counter coverage, or no bridge progress')
        full = [before,*load,stage['drain_0']]
        rss_peaks = {k:max(r[k] for r in full) for k in MEMORY_FIELDS}
        detailed = all('go_classes' in r and all(k in r['go_classes'] for k in GO_CLASSES) for r in full)
        if any('go_classes' in r for r in full) and not detailed:
            errors.append(f'Round {seq}: incomplete diagnostic Go memory classes')
        rounds.append({'round':seq,'traffic':tr,'checkpoints':{k:brief(stage[k]) for k in required},
                       'load_peaks':rss_peaks,'load_gc_cycles':stage['drain_0']['go']['gc_cycles']-before['go']['gc_cycles'],
                       'load_gc_cpu_s':stage['drain_0']['go']['gc_cpu_seconds']-before['go']['gc_cpu_seconds'],
                       'load_allocated_bytes':stage['drain_0']['go']['heap_allocated_total_bytes']-before['go']['heap_allocated_total_bytes'],
                       'load_process_cpu_pct':100*(stage['drain_0']['process_cpu_s']-before['process_cpu_s'])/(stage['drain_0']['elapsed_s']-before['elapsed_s']),
                       'peak_footprint_increase_bytes':rss_peaks['footprint_bytes']-before['footprint_bytes'],
                       'cooled_footprint_increase_bytes':drained['footprint_bytes']-before['footprint_bytes'],
                       'natural_peak_footprint_bytes':max(r['footprint_bytes'] for r in rows),
                       'diagnostic_go_classes':detailed})
    cooled = [r['checkpoints']['drain_60']['footprint_bytes'] for r in rounds]
    warmed = {}
    if len(cooled)==3:
        # Compare with the last fully cooled process. Check transient, retained
        # and cumulative growth independently. The initial warmup is reported
        # above, but is not charged to a process that has already served traffic.
        warmed['rounds'] = []
        for previous, current, row in zip(cooled, cooled[1:], rounds[1:]):
            peak_delta = row['natural_peak_footprint_bytes'] - previous
            cooled_delta = current - previous
            warmed['rounds'].append({'round':row['round'], 'peak_delta_bytes':peak_delta,
                                     'cooled_delta_bytes':cooled_delta})
            if cooled_delta >= FIELD_FOOTPRINT_GROWTH_BYTES:
                errors.append(f"Round {row['round']}: warmed post-cooldown footprint jumped by the field threshold")
            elif peak_delta >= FIELD_FOOTPRINT_GROWTH_BYTES:
                errors.append(f"Round {row['round']}: warmed natural footprint peaked above the field threshold")
        warmed['first_to_last_cooled_delta_bytes'] = cooled[-1] - cooled[0]
        if warmed['first_to_last_cooled_delta_bytes'] >= FIELD_FOOTPRINT_GROWTH_BYTES:
            errors.append('Warmed cumulative footprint growth reached the field threshold across rounds')
    interventions = [r for r in samples if r['stage'].startswith('after_')]
    if any(r.get('go_classes') for r in samples):
        expected = ['after_gc','after_gc_5s','after_return_pages','after_return_pages_5s','after_malloc_relief']
        if [r['stage'] for r in interventions]!=expected or samples[-len(expected):]!=interventions:
            errors.append('Missing intervention or diagnostic intervention preceded natural measurements')
    return {'errors':errors,'rounds':rounds,'warmed_footprint':warmed,
            'post_observation_interventions':{r['stage']:brief(r) for r in interventions}}


def write_report(folder, exit_status, peer, *, output_dir=None):
    folder = Path(folder)
    dest = folder if output_dir is None else Path(output_dir)
    dest.mkdir(parents=True, exist_ok=True)
    lines = (folder/'native-tcp-utun.log').read_text(errors='replace').splitlines()
    samples = receipts(lines,'MACOS_TCP_CHURN_SAMPLE')
    traffic = receipts(lines,'MACOS_TCP_CHURN_TRAFFIC')
    report = analyze(samples,traffic)
    if (exit_status or len(traffic)!=3 or peer.get('owned_peer_verified_acceptances')!=600 or
            peer.get('peer_post_response_uplink_grace_s')!=0 or not peer.get('peer_alive_at_probe_exit')):
        report['errors'].append('Native fixture status or exact controlled Vision peer accept count failed')
    cleanup = receipts(lines,'MACOS_NATIVE_TCP_ROUTE_CLEANUP')
    if len(cleanup)!=1 or any(cleanup[0].get(k) is not True for k in ('closed_owned_fd','test_route_restored','default_ipv4_restored')):
        report['errors'].append('The owned route cleanup receipt is missing')
    exits = receipts(lines,'MACOS_NATIVE_TCP_HEV_EXIT')
    if len(exits)!=1 or exits[0].get('result')!=0 or exits[0].get('stop_requested') is not True:
        report['errors'].append('HEV did not survive the series and stop normally')
    if any('go_classes' in row for row in samples):
        profiles = receipts(lines,'MACOS_TCP_CHURN_PROFILE')
        labels = ['baseline', 'natural_end', 'after_gc', 'after_return_pages']
        if [row.get('label') for row in profiles] != labels:
            report['errors'].append('Incomplete heap profile receipts')
        report['heap_profiles'] = profiles
        control_path = folder/'idle-control.log'
        control_lines = control_path.read_text(errors='replace').splitlines() if control_path.is_file() else []
        control = receipts(control_lines,'MACOS_TCP_CHURN_SAMPLE')
        control_routes = receipts(control_lines,'MACOS_NATIVE_TCP_ROUTE_CLEANUP')
        control_exits = receipts(control_lines,'MACOS_NATIVE_TCP_HEV_EXIT')
        if (len(control)<2 or control[-1].get('stage')!='idle_control_after_gc' or
                control[-1]['go']['gc_cycles']<=control[0]['go']['gc_cycles'] or
                any(r.get('hev_created')!=0 or r.get('pid')==samples[0].get('pid') for r in control) or
                len(control_routes)!=1 or not all(control_routes[0].get(k) is True for k in ('closed_owned_fd','test_route_restored','default_ipv4_restored')) or
                len(control_exits)!=1 or control_exits[0].get('result')!=0 or not control_exits[0].get('stop_requested')):
            report['errors'].append('Fresh zero-traffic post-GC control failed')
        if control:
            report['idle_control_after_gc'] = brief(control[-1])
        vm_rows = receipts(lines,'MACOS_TCP_CHURN_VM')
        idle_vm_rows = receipts(control_lines,'MACOS_TCP_CHURN_VM')
        if vm_rows or idle_vm_rows or peer.get('darwin_vm_regions_expected'):
            from macos_churn_vm_report import vm_accounting
            try:
                report['darwin_vm'] = vm_accounting(vm_rows, idle_vm_rows, samples[0]['pid'],
                                                    control[0]['pid'] if control else None)
            except (KeyError, ValueError, TypeError) as error:
                report['errors'].append(f'Could not verify Darwin VM accounting: {error}')
            (dest/'tcp-churn-vm-snapshots.json').write_text(json.dumps({'measured':vm_rows, 'idle_control':idle_vm_rows},indent=2)+'\n')
        for label in [*labels,'idle_natural','idle_after_gc']:
            target = folder/f'churn-{label}.pprof'
            if not target.is_file() or target.stat().st_size==0:
                report['errors'].append('Missing heap profile: '+label)
                continue
            command = ['go', 'tool', 'pprof', '-top', '-nodecount=40', '-sample_index=inuse_space', '-unit=bytes']
            # Compare at matched GC state. Heap profiles are sampled
            # allocation-site estimates; totals need not equal heap_live_bytes.
            if label in ('after_gc', 'after_return_pages'):
                command.append('-base='+str(folder/'churn-idle_after_gc.pprof'))
            elif label=='natural_end':
                command.append('-base='+str(folder/'churn-baseline.pprof'))
            try:
                result = subprocess.run([*command,str(target)], capture_output=True, text=True, timeout=60)
            except (OSError, subprocess.TimeoutExpired) as error:
                report['errors'].append(f'Could not render sampled allocation sites for {label}: {error}')
                continue
            (dest/f'heap-{label}-inuse.txt').write_text(result.stdout)
            if result.returncode:
                report['errors'].append('Could not render sampled allocation sites: '+label)
    report.update(qualified=not report['errors'], peer=peer, probe_exit_status=exit_status,
                  route_cleanup=cleanup, hev_exit=exits, sample_count=len(samples),
                  field_footprint_growth_bytes=FIELD_FOOTPRINT_GROWTH_BYTES,
                  malloc_relief=receipts(lines,'MACOS_TCP_CHURN_MALLOC_RELIEF'))
    (dest/'tcp-churn-summary.json').write_text(json.dumps(report,indent=2)+'\n')
    (dest/'tcp-churn-samples.jsonl').write_text(''.join(json.dumps(r,separators=(',',':'))+'\n' for r in samples))
    if report['errors']:
        raise SystemExit('; '.join(report['errors']))
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Recheck an archived macOS TCP churn run without modifying its evidence.')
    parser.add_argument('--recheck', type=Path, required=True, metavar='RESULTS_DIRECTORY')
    parser.add_argument('--output-dir', type=Path, help='Keep regenerated reports in a separate directory')
    args = parser.parse_args()
    peer = json.loads((args.recheck/'vision-peer.json').read_text())
    exit_status = peer.get('probe_exit_status')
    if exit_status is None:
        original = args.recheck/'tcp-churn-summary.json'
        if not original.is_file():
            parser.error('No recorded probe exit status in this artifact')
        exit_status = json.loads(original.read_text())['probe_exit_status']
    if args.output_dir and args.output_dir.resolve()==args.recheck.resolve():
        parser.error('Use a separate output directory to preserve the original measurements')
    with tempfile.TemporaryDirectory() as temp_dir:
        result = write_report(args.recheck, exit_status, peer, output_dir=args.output_dir or temp_dir)
    print(json.dumps({'qualified':result['qualified'],'samples':result['sample_count'],
                      'warmed_footprint':result['warmed_footprint']}))
