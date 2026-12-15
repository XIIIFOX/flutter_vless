"""Join UDP samples to an independent fixed-work process using guest uptime."""
import argparse
import csv
import json
import statistics
import subprocess
from pathlib import Path

from intel_history import require
from udp_video import measure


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


def report(folder):
    controls=records((folder/'fanout-spike-control.log').read_text(),'')
    rows=[]
    cases=json.loads((folder/'fanout-video.json').read_bytes())
    require(len(cases)==4,'missing UDP trials')
    for item in cases:
        mode=item['mode']
        log=(folder/f'fanout-video-{mode}.log').read_text()
        samples=records(log,'FV_SPIKE=')
        data=list(intervals(samples,controls,item['total']))
        require(len(data)>45 and sum(r['work_samples'] for r in data)>0,'missing measurements')
        rows.extend(dict(mode=mode,**v) for v in data)
    with (folder/'fanout-spike.csv').open('w',newline='') as stream:
        writer=csv.DictWriter(stream,rows[0].keys(),lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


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
    report(folder)
    return ok


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--run',action='store_true')
    args=parser.parse_args()
    if args.run:
        raise SystemExit(0 if run(args.folder) else 1)
    report(args.folder)
