"""Summarize and time-align the hosted Intel controls. Never drop a failed interval."""
import argparse
from bisect import bisect_left
import csv
import hashlib
import json

from pathlib import Path
from statistics import mean, median

from intel_history import bounds, cdf, ms, require, spearman, windows


class Events:
    """One ordered thread, so at most one event before begin can overlap it."""
    def __init__(self, intervals):
        self.items = list(intervals)
        require(all(a < b for a, b in self.items) and
                all(v[1] <= w[0] for v, w in zip(self.items, self.items[1:])),
                'overlapping or reordered control events')

    def __iter__(self):
        return iter(self.items)

    def intersect(self, begin, end):
        first = max(0, bisect_left(self.items, (begin,)) - 1)
        return self.items[first:bisect_left(self.items, (end,))]


def overlap(intervals, begin, end):
    """Union of late time inside [begin,end), independent of the number of reports."""
    cursor, total, longest = begin, 0., 0.
    if isinstance(intervals, Events):
        intervals = intervals.intersect(begin, end)
    for a, b in intervals:
        if b <= cursor:
            continue
        if a >= end:
            break
        dt = min(end,b)-max(cursor,a)
        if dt > 0:
            longest = max(longest, dt)
            total += dt
            cursor = b
    return total, longest


def in_band(t):
    return 177 <= t % 1200 < 197


def background(intervals, begin, end, first, last):
    """Compare a gap to nonoverlapping, equal-duration intervals on this guest."""
    width = end-begin
    n = min(3600, int((last-first)/width))
    require(n >= 2, 'insufficient independent coverage')
    reference = []
    for i in range(n):
        a = first + i*(last-first)/n
        if a >= end or a+width <= begin:
            reference.append(overlap(intervals, a, a+width)[0])
    total, longest = overlap(intervals, begin, end)
    return dict(late_ms=ms(total), longest_ms=ms(longest), background_median_ms=ms(median(reference)),
                background_at_least_pct=round(100*sum(v>=total for v in reference)/len(reference),3))


class Controls:
    def __init__(self, folder):
        records = [json.loads(line) for line in (folder/'direct.jsonl').read_text().splitlines()]
        start, end = records[0],records[-1]
        require(start['kind']=='start' and end['kind']=='stop', 'missing direct coverage')
        self.start,self.end = start['t'],end['t']
        require(abs(start['t']-start['swift'])<.1, 'guest clocks disagree')
        self.samples = [r for r in records if r['kind']=='work']
        self.times = [r['from'] for r in self.samples]
        require(self.times == sorted(self.times), 'monotonic clock reversed')
        self.gaps = [r for r in records if r['kind']=='direct_gap']
        self.direct = Events((r['from']+1/80, r['to']) for r in self.gaps)
        self.late_ticks = [r for r in records if r['kind']=='late_tick']
        self.late = Events((r['due'],r['to']) for r in self.late_ticks)
        self.tick_count = sum(r['n'] for r in records if r['kind']=='ticks')
        self.full = [r for r in records if r['kind']=='direct']
        self.metadata = json.loads((folder/'direct.json').read_text())
        require(end['blocks']*65536 == self.metadata['bytes'] and
                all(r['blocks']==80*i for i,r in enumerate(self.full,1)) and
                abs(self.end-self.start-self.metadata['seconds'])<1e-6 and
                abs(end['peak_gap']-self.metadata['max_gap_s'])<1e-6 and
                end['blocks']//80 == len(self.full) and self.tick_count>0 and len(self.times)>0,
                'incomplete independent transfer')
        require(abs(self.metadata['mbit_s']-41.94304) <= .4194304, 'direct transfer rate')

    def work(self,a,b):
        return self.samples[bisect_left(self.times,a):bisect_left(self.times,b)]

    def describe(self):
        stalls = []
        for row in self.gaps:
            a,b = row['from'],row['to']
            if b-a >= .25:
                stalls.append(dict(index=row['index'], start=a, duration_ms=ms(b-a), in_band=in_band(b),
                                   pre_generation_ms=ms(max(0.,row['generated']-a)),
                                   wake_overlap_ms=ms(overlap(self.late,a,b)[0])))
        return dict(**self.metadata, start=self.start, end=self.end,
                    ticks=self.tick_count, work_samples=len(self.times),
                    work_median_us={k:round(median(r[k] for r in self.samples),3)
                                    for k in ('socket_us','hash_us')},
                    direct_ge_250ms=len(stalls),direct_ge_1s=sum(r['duration_ms']>=1000 for r in stalls),
                    in_band=sum(s['in_band'] for s in stalls),
                    slowest=sorted(stalls,key=lambda s:-s['duration_ms'])[:12],
                    wake_ge_250ms=sum(b-a>=.25 for a,b in self.late),
                    wake_ge_1s=sum(b-a>=1 for a,b in self.late))


def correlate(g, control):
    a, b = g['client_previous_progress_uptime_s'], g['client_verified_uptime_s']
    require(abs(b-a-g['gap_s'])<1e-6 and control.start<a<b<control.end, 'bad clock alignment')
    r = dict(block=g['block_index'], start=a, end=b, gap_ms=ms(b-a), in_band=in_band(b),
             clock=background(control.late,a,b,control.start,control.end),
             direct=background(control.direct,a,b,control.start,control.end),
             trace=g.get('utun_trace_status','missing'))
    if 'origin_payload_started_uptime_s' in g:
        pacing = g['origin_pacing_started_uptime_s']
        planned = g['origin_scheduled_uptime_s']
        payload = g['origin_payload_started_uptime_s']
        require(pacing <= payload <= g['origin_generated_uptime_s'], 'bad origin clock')
        r['wait_requested_ms'] = ms(max(0., planned-pacing))
        r['wait_elapsed_ms'] = ms(payload-pacing)
        r['origin_start_ms'] = ms(payload-a)
        r['wake_late_ms'] = ms(payload-planned) if planned > pacing else None
        if 'origin_send_returned_uptime_s' in g:
            r['post_send_ms'] = ms(b-g['origin_send_returned_uptime_s'])
    slow = g.get('client_slowest_recv_offset')
    if r['trace']!='complete' or 'hev_slowest_recv' not in g:
        r['unresolved'] = 'Missing HEV or utun history'
        return r
    u = g['utun_slowest_recv']
    h = g['hev_slowest_recv']
    require(g['stream_offset']==65536*g['block_index'] and g['stream_offset']<=slow<g['stream_offset']+65536
            and u['start_offset']<=slow<u['end_offset_exclusive'] and h['start']<=slow<h['end'],
            'stage offsets disagree')
    require(h['enter']<=h['read_start']<=h['read_end']<=h['output_end']
            and u['batch_uptime_s']<=u['write_started_uptime_s']<=u['write_completed_uptime_s'],
            'inconsistent stage clock')
    r['slow_byte_in_block']=slow-g['stream_offset']
    r['hev_output_errors']=h['errors']
    r['hev_acknowledged']=h['ack_bytes']
    r['recv_calls']=g['client_recv_count']
    # recv can return while send is still in progress. A batch can also
    # be read before the HEV producer records completion of tcp_output.
    # Preserve signed values relative to the last verified block.
    marks={k:g.get(k+'_uptime_s') for k in (
        'origin_previous_send_returned','origin_scheduled','origin_pacing_started',
        'origin_payload_started','origin_generated','origin_send_started','origin_send_returned',
        'client_slowest_recv_started','client_slowest_recv_returned','client_first_recv','client_last_recv')}
    marks.update({'hev_'+k:h.get(k) for k in (
        'previous_output','first_full_ring','last_empty_read','last_ack','read_start','read_end','output_end')})
    marks.update(utun_batch=u['batch_uptime_s'], utun_enter=u['write_started_uptime_s'],
                 utun_end=u['write_completed_uptime_s'])
    r['relative_ms']={k:ms(t-a) for k,t in marks.items() if t is not None}
    return r


def simultaneous_cost(rows, key):
    """Check exact alignment against cyclic shifts, keeping failure runs intact."""
    fails = [i for i, r in enumerate(rows) if r['residual_pct'] >= 50]
    if not fails:
        return None
    if any(r[key] is None for r in rows):
        return {'unresolved': 'window with no control samples'}
    values = [r[key] for r in rows]
    costs = [mean(values[(i+shift) % len(rows)] for i in fails) for shift in range(len(rows))]
    return dict(windows=[i+1 for i in fails], baseline_median_us=median(values),
                simultaneous_us=[values[i] for i in fails],
                percentiles=[cdf(values,values[i]) for i in fails],
                zero_shift_mean_us=costs[0], shifts_at_least=sum(x >= costs[0] for x in costs),
                shifts=len(costs))


def fixed_work(samples):
    fields = {}
    for k in ('socket_us', 'hash_us'):
        fields[k] = round(median(r[k] for r in samples), 3) if samples else None
        fields['mean_'+k] = round(mean(r[k] for r in samples), 6) if samples else None
    fields['mean_work_us'] = (round(mean(r['socket_us'] + r['hash_us'] for r in samples), 6)
                              if samples else None)
    return fields


def direct_hour(control):
    """Independent, complete five-second wall-clock bins starting at process start."""
    rows = []
    for index in range(min(720, int((control.end-control.start)/5))):
        a = control.start + 5*index
        b = a + 5
        samples = control.work(a, b)
        rows.append(dict(start=a, end=b, elapsed_s=5*(index+1), work_samples=len(samples),
                         **fixed_work(samples), direct_late_ms=ms(overlap(control.direct,a,b)[0]),
                         clock_late_ms=ms(overlap(control.late,a,b)[0])))
    require(len(rows)==720, 'incomplete direct-only hour')
    values = [r['mean_work_us'] for r in rows if r['work_samples']]
    require(values, 'missing direct work observations')
    return dict(windows=len(rows), sampled=len(values), baseline_median_us=median(values),
                maximum_us=max(values), max_over_median=max(values)/median(values),
                maximum_window=next(r for r in rows if r['mean_work_us']==max(values))), rows


def gc_envelope(p, start, end):
    """GC is cumulative. Include the complete sample interval at either edge."""
    samples = [p['go_runtime_start'], *p['go_runtime_windows'], p['go_runtime_end']]
    before = max((x for x in samples if x['elapsed_s'] <= start+1e-6),key=lambda x:x['elapsed_s'])
    after = min((x for x in samples if x['elapsed_s'] >= end-1e-6),key=lambda x:x['elapsed_s'])
    return ms(after['gc_cpu_seconds']-before['gc_cpu_seconds'])


def phase_summary(p, stream, aligned, controls):
    observed = [r['residual_pct'] for r in aligned]
    peak = max(aligned,key=lambda r:r['residual_pct'])
    # Median of independent work measurements started in
    # each window, assigned once by start. Never adjust the CPU gate.
    keys = ('socket_us','hash_us','mean_work_us','down_pps','up_pps','origin_pct','client_pct','hev_pct','process_system_pct')
    ok = [r for r in aligned if r['work_samples']>0]
    require(ok, 'no independent coverage')
    stats = {k:dict(median=round(median(r[k] for r in ok),4),
                    peak_value=peak[k], peak_percentile=cdf([r[k] for r in ok],peak[k]) if peak[k] is not None else None,
                    rho=spearman([r['residual_pct'] for r in ok], [r[k] for r in ok])) for k in keys}
    details=[correlate(g,controls) for g in p['longest_progress_gaps']]
    early,late = p['go_runtime_start'],p['go_runtime_end']
    cost_keys = ['mean_socket_us','mean_hash_us','mean_work_us']
    retained = [r for r in p['utun_downlink_longest_gaps'] if r['gap_s'] >= .25]
    return dict(bytes=p['verified_bytes'],mbit_s=p['mbit_s'],gap_ms=ms(p['maximum_verified_progress_gap_s']),
                origin_timer=p.get('origin_timer',{'mode':'relative_sleep'}),
                shifts={k:simultaneous_cost(aligned,k) for k in cost_keys},
                gaps_ge250ms=p['progress_gaps_at_least_250ms'], retained=details,
                gaps_ge1s_windows=sum(r['max_gap_ms']>=1000 for r in aligned),
                utun_ge250ms=p['utun_downlink_gaps_at_least_250ms'],
                utun_ge250ms_retained=len(retained),
                utun_ge250ms_in_band=sum(in_band(r['after_write_completed_uptime_s']) for r in retained),
                utun_resume_mod_1200=[round(r['after_write_completed_uptime_s']%1200,6) for r in retained],
                worker_cpu_pct=p['hev_cpu_one_core_percent'],rss_peak_mib=p['peak_rss_bytes']/2**20,
                gc_cycles=late['gc_cycles']-early['gc_cycles'],
                gc_cpu_pct=(late['gc_cpu_seconds']-early['gc_cpu_seconds'])*100/p['seconds'],
                cpu_mean=p['cpu_excluding_client_and_origin_percent'],
                cpu_peak=max(observed), windows=len(observed), cpu_ge50=sum(n>=50 for n in observed),
                process_mean=p['cpu_one_core_percent'], process_peak=max(r['process_pct'] for r in aligned),
                stats=stats, peak_window=peak, send_retries=p['send_retries_total'],
                bridge_waits=stream[-1]['bridge_backpressure_waits_total'],
                retransmitted_client_bytes=p['tcp_client_kernel_tx_retransmit_bytes'])


def paired(folder, controls):
    data = json.loads((folder/'vision-normal/native-tcp-utun.json').read_text())
    require(data['exact_transfer_verified'] and data['vision']['verified'] and data['worker_lifecycle_verified']
            and data['exact_owned_host_route_restored'], 'missing mandatory receipts')
    require([p['phase'] for p in data['phases']]==['first_connection','reconnected'] and
            len(data['windows'])==722 and data['expected_phase_seconds']=={'first_connection':3600,'reconnected':10},
            'incomplete phases')
    all_rows=[]
    results={}
    for p in data['phases']:
        _,first,_,end=bounds(p)
        label=p['phase']
        require(controls.start < first and controls.end > end, 'control not concurrent')
        require(p['verified_bytes']==data['expected_phase_seconds'][label]*5242880, 'missing bytes')
        require(p['utun_contiguous_payload_bytes']==p['verified_bytes']==
                p['last_verified_block_timing']['hev_last']['end'], 'missing stage evidence')
        records=[]
        raw=[w for w in data['windows'] if w['phase']==label]
        for i,(a,b,w) in enumerate(windows(data,p)):
            win=raw[i]
            samples=controls.work(a,b)
            row=dict(phase=label,start=a,end=b,elapsed_s=win['elapsed_s'],**w,**fixed_work(samples),
                     rss_mib=win['rss_bytes']/2**20, work_samples=len(samples),
                     gc_envelope_ms=gc_envelope(p,a-first,b-first),
                     direct_late_ms=ms(overlap(controls.direct,a,b)[0]),
                     clock_late_ms=ms(overlap(controls.late,a,b)[0]))
            records.append(row)
        require(len(records)==data['expected_phase_seconds'][label]//5, 'incomplete windows')
        all_rows+=records
        results[label]=phase_summary(p,raw,records,controls)
    return results,all_rows


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('input', type=Path)
    ap.add_argument('prefix', type=Path)
    args=ap.parse_args()
    controls=Controls(args.input)
    result=dict(direct=controls.describe())
    args.prefix.parent.mkdir(parents=True, exist_ok=True)
    if (args.input/'vision-normal').is_dir():
        result['phases'],rows=paired(args.input,controls)
    else:
        result['standalone_work'],rows=direct_hour(controls)
    with args.prefix.with_suffix('.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
        writer.writeheader()
        for row in rows:
            writer.writerow({k:round(v,6) if isinstance(v,float) else v for k,v in row.items()})
    result['sources']={str(p.relative_to(args.input)):hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in sorted(args.input.rglob('*.json*')) if p.is_file()}
    args.prefix.with_suffix('.json').write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':
    main()
