"""Join UDP samples to an independent fixed-work process using guest uptime."""
import argparse
import csv
import json
import os
import statistics
import subprocess
from pathlib import Path

from intel_history import require
from udp_video import SOAK_PROFILES, measure


def records(log, tag):
    return [json.loads(v[len(tag):]) for v in log.splitlines() if v.startswith(tag)]


def intervals(samples, controls, total):
    require(len(samples) >= 5 and len(controls) >= 2, 'missing samples or independent control')
    require(samples[0]['state']=='start' and [r['state'] for r in samples[-4:]]==['end','idle','idle','idle'],
            'incomplete sample series')
    require(all(v['state']=='transfer' for v in samples[1:-4]),'unexpected transfer state')
    end = samples[-4]
    require(end['sent']==total['sent'] and end['verified']==total['received'] and
            abs(end['time']-samples[0]['time']-total['seconds'])<1e-5,'time or volume mismatch')
    require(samples[-1]['time']>=end['time']+14.9, 'missing idle interval')
    require(controls[0]['kind']=='start' and controls[-1]['kind']=='stop' and
            abs(controls[0]['t']-controls[0]['swift'])<.05 and
            controls[0]['t']<=samples[0]['time']<samples[-1]['time']<=controls[-1]['t'],
            'unbracketed host clock')
    for a,b in zip(samples,samples[1:]):
        dt=b['time']-a['time']
        require(dt>0 and b['verified']>=a['verified'] and b['sent']>=a['sent'], 'invalid sample order')
        # Only charge work begun and completed inside this interval.
        work=[v for v in controls if v['kind']=='work' and a['time']<=v['from']<=v['to']<=b['time']]
        ticks=[v['max_s'] for v in controls if v['kind']=='ticks' and a['time']<v['to']<=b['time']]
        x,y=a['go'],b['go']
        require(x['gogc']==y['gogc']==100 and x['memory_limit_bytes']==y['memory_limit_bytes']==192*1024**2
                and all(y[k]>=x[k] for k in ('gc_cycles','gc_cpu_seconds','heap_allocated_total_bytes',
                                            'gc_mark_assist_cpu_seconds')),
                'unexpected runtime policy or counters')
        def delta(k):
            return b[k]-a[k]
        def med(k):
            return statistics.median(v[k] for v in work) if work else None
        row=dict(state=b['state'],start_s=a['time']-samples[0]['time'],end_s=b['time']-samples[0]['time'],
                 uptime_s=b['time'],dt=dt,sent=delta('sent'),received=delta('verified'),
                 xray_received_bytes=b['xray']['loopback']-a['xray']['loopback'],
                 xray_relay_bytes=b['xray']['hev']-a['xray']['hev'],hev_frames=delta('hev_down'),
                 cpu_pct=(delta('process')-delta('origin')-delta('client'))*100/dt,
                 process_system_pct=100*delta('sys')/dt,hev_pct=100*delta('hev')/dt,
                 origin_pct=100*delta('origin')/dt,client_pct=100*delta('client')/dt,
                 rss_bytes=b['rss'],malloc_live=b['malloc_live'],malloc_allocated=b['malloc_allocated'],
                 queue_peak=b['queue_peak'],pending=b['pending'],go_runtime=y['runtime_memory_bytes'],
                 go_live=y['heap_live_bytes'],go_allocated=y['heap_allocated_total_bytes']-x['heap_allocated_total_bytes'],
                 goroutines=y['goroutines'],cycles=y['gc_cycles']-x['gc_cycles'],
                 gc_ms=(y['gc_cpu_seconds']-x['gc_cpu_seconds'])*1000,
                 assist_ms=(y['gc_mark_assist_cpu_seconds']-x['gc_mark_assist_cpu_seconds'])*1000,
                 gc_limiter=y['gc_limiter_last_enabled_cycle'],collection_ms=b['collection_ms'],
                 work_samples=len(work),socket_us=med('socket_us'),hash_us=med('hash_us'),
                 tick_report_max_ms=1000*max(ticks) if ticks else None)
        yield row


def aligned_windows(samples, windows, controls):
    """Keep the original video boundaries, including any fractional tail."""
    cursor = 0
    active = [r for r in samples if r['state'] != 'idle']
    for window in windows:
        start = cursor
        until = window['elapsed_s']
        while cursor < len(active) and active[cursor]['end_s'] <= until:
            cursor += 1
        rows = active[start:cursor]
        require(rows and abs(rows[-1]['end_s'] - until) < 1e-6 and
                abs(sum(r['dt'] for r in rows) - window['seconds']) < 1e-6,
                'video boundary missing from telemetry')
        # A sender can run between status() and sample(). The receiver
        # consumes nothing between these two snapshots.
        require(sum(r['received'] for r in rows) == window['received'], 'receiver drift')
        cpu = sum(r['cpu_pct'] * r['dt'] for r in rows) / window['seconds']
        require(abs(cpu - window['remaining_cpu_pct']) < 1e-5, 'CPU drift')
        lo = rows[0]['uptime_s'] - rows[0]['dt']
        hi = rows[-1]['uptime_s']
        work = [v for v in controls if v['kind']=='work' and lo<=v['from']<=v['to']<=hi]
        gaps = [min(hi, v['to']) - max(lo, v['due']) for v in controls
                if v['kind']=='late_tick' and v['due'] < hi and lo < v['to']]
        yield dict(window=window['window'], end_s=until, seconds=window['seconds'],
                   cpu_pct=cpu, hev_pct=window['hev_cpu_pct'], mbps=window['mbit_s'],
                   max_gap_ms=window['max_gap_ms'], work_samples=len(work),
                   socket_us=statistics.median(v['socket_us'] for v in work) if work else None,
                   hash_us=statistics.median(v['hash_us'] for v in work) if work else None,
                   max_late_tick_overlap_ms=max(gaps, default=0)*1000,
                   rss_bytes=rows[-1]['rss_bytes'], go_runtime=rows[-1]['go_runtime'],
                   go_live=rows[-1]['go_live'], malloc_live=rows[-1]['malloc_live'],
                   queue_peak=max(r['queue_peak'] for r in rows),
                   gc_ms=sum(r['gc_ms'] for r in rows), assist_ms=sum(r['assist_ms'] for r in rows),
                   gc_cycles=sum(r['cycles'] for r in rows),
                   gc_limiter=rows[-1]['gc_limiter'], allocated=sum(r['go_allocated'] for r in rows))
    require(cursor == len(active), 'unmatched transfer samples')


def cpu_context(windows):
    """Keep the original gate visible and identify subsecond final fragments."""
    require(len(windows) >= 2 and all(r['seconds'] > 0 for r in windows), 'bad CPU window length')
    top = max(windows, key=lambda r: r['remaining_cpu_pct'])
    result = dict(raw_peak=top['remaining_cpu_pct'], raw_peak_seconds=top['seconds'],
                  raw_peak_window=top['window'], trailing_fragment=windows[-1]['seconds'] < 1)
    if result['trailing_fragment']:
        pair = windows[-2:]
        seconds = sum(r['seconds'] for r in pair)
        combined = sum(r['remaining_cpu_pct'] * r['seconds'] for r in pair) / seconds
        # Also retain the prior window by itself. A tail cannot hide an earlier peak.
        result.update(combined_cpu=combined, combined_seconds=seconds,
                      contextual_peak=max(combined, max(w['remaining_cpu_pct'] for w in windows[:-1])))
    else:
        result['contextual_peak'] = result['raw_peak']
    return result


def report(folder):
    controls=records((folder/'fanout-spike-control.log').read_text(),'')
    rows, aligned, incomplete = [], [], []
    peaks = {}
    cases=json.loads((folder/'fanout-video.json').read_bytes())
    require(len(cases)==4,'missing UDP trials')
    for item in cases:
        mode=item['mode']
        if 'total' not in item:
            incomplete.append(mode)
            continue
        log=(folder/f'fanout-video-{mode}.log').read_text()
        samples=records(log,'FV_SPIKE=')
        data=list(intervals(samples,controls,item['total']))
        require(len(data)>45 and sum(r['work_samples'] for r in data)>0,'missing measurements')
        rows.extend(dict(mode=mode,**v) for v in data)
        windows = records(log, 'FV_UDP_VIDEO_WINDOW=')
        aligned.extend(dict(mode=mode, **v) for v in aligned_windows(data, windows, controls))
        peaks[mode] = cpu_context(windows)
    (folder/'fanout-peak-context.json').write_text(json.dumps(peaks, indent=2, allow_nan=False)+'\n')
    for name, result in [('fanout-spike.csv',rows), ('fanout-aligned.csv',aligned)]:
        if not result:
            continue
        with (folder/name).open('w',newline='') as stream:
            writer=csv.DictWriter(stream,result[0].keys(),lineterminator='\n')
            writer.writeheader()
            writer.writerows(result)
    require(not incomplete, 'missing video totals for ' + ', '.join(incomplete))


def run(folder):
    with (folder/'fanout-spike-control.log').open('x') as out, subprocess.Popen(
            [folder/'host-control'],stdin=subprocess.PIPE,stdout=out) as proc:
        try:
            ok=measure(folder,True,drain=True,recovery=True)
        finally:
            proc.stdin.close()
            try:
                status=proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise
            require(status==0,'independent control failed')
    if os.getenv('FV_QUEUE_RELIEF') in SOAK_PROFILES:
        from udp_soak import report as report_soak
        return report_soak(folder, os.environ['FV_QUEUE_RELIEF']) and ok
    report(folder)
    if os.getenv('FV_SENDER_TRACE') == 'true':
        from sender_trace import export
        export(folder)
    return ok


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--run',action='store_true')
    args=parser.parse_args()
    if args.run:
        raise SystemExit(0 if run(args.folder) else 1)
    report(args.folder)
