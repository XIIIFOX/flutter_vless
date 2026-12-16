"""Account for gaps in the hosted UDP generator without changing its pacing."""
import bisect
import csv
import json
import math
from pathlib import Path
import sys

from intel_history import require

HEADER = 'ideal,due,before,after,began,end,waits,aborted,sent'
EPS = 2e-6


def analyze(rows, start, total, work):
    """Align the clocks and rederive every recovery deadline and completion bin."""
    require(rows and len(rows) <= total['planned_packets']//8, 'trace length')
    require(0 < total['sent'] <= len(rows)*8, 'missing sender volume')
    started = []
    bins = [0]*len(total['sent_by_100ms'])
    spans = sorted((r['from'],r['to']) for r in work if r['kind']=='work')
    require(spans and all(a<=b for a,b in spans) and
            all(a[1]<=b[0] for a,b in zip(spans,spans[1:])), 'independent control')
    last = done = start
    late = []
    waited = admitted = limited = interrupted = 0
    long_requests = long_late = short_late = calls = multiple = max_waits = 0
    peak = dict(max_lag_ms=0.,max_wake_lag_ms=0.,max_send_gap_ms=0.,max_burst_ms=0.)
    for i, row in enumerate(rows):
        ideal,due,before,after,began,end = map(float,row[:6])
        waits,aborted,sent = map(int,row[6:])
        require(all(math.isfinite(x) for x in (ideal,due,before,after,began,end)), 'clock')
        expected = max(ideal,started[i-32]+1/32) if i>=32 else ideal
        require(abs(ideal-start-i/512)<EPS and abs(due-expected)<EPS, 'wrong pacing')
        require(done<=before+EPS and before<=after and after<=began+EPS and
                due<=after+EPS and began<=end<=start+total['sender_seconds']+EPS, 'clock reversal')
        require(0<=aborted<=waits and ((waits and before<due+EPS) or
                (not waits and before==after and before+EPS>=due)), 'wait loop')
        require((sent==8 or (i==len(rows)-1 and 0<=sent<8)), 'partial burst')
        at = int((end-start)*10)
        require(0<=at<len(bins), 'sender ran outside bins')
        bins[at] += sent
        waited += waits>0
        calls += waits
        multiple += waits>1
        max_waits = max(max_waits,waits)
        if waits and due-before>1/512:
            long_requests += 1
            long_late += after-due>=.040
        elif waits:
            short_late += after-due>=.040
        interrupted += aborted
        admitted += due>ideal+EPS
        limited += waits>0 and due>ideal+EPS
        peak['max_lag_ms'] = max(peak['max_lag_ms'],(began-ideal)*1000)
        peak['max_wake_lag_ms'] = max(peak['max_wake_lag_ms'],(began-due)*1000)
        peak['max_send_gap_ms'] = max(peak['max_send_gap_ms'],(began-last)*1000)
        peak['max_burst_ms'] = max(peak['max_burst_ms'],(end-began)*1000)
        if max(began-last,end-began)>=.040:
            pos = bisect.bisect_left(spans,(before,))
            late.append(dict(group=i,offset_s=began-start,gap_ms=(began-last)*1000,
                previous_group_ms=(done-last)*1000,before_check_ms=(before-done)*1000,
                requested_wait_ms=max(0.,due-before)*1000,wait_ms=(after-before)*1000,
                oversleep_ms=max(0.,after-due)*1000 if waits else 0.,
                after_check_ms=(began-after)*1000,burst_ms=(end-began)*1000,
                late_before_check_ms=max(0.,before-due)*1000,waits=waits,aborted=aborted,
                paced_by_cap=due>ideal+EPS,other_work_during_wait=pos<len(spans) and spans[pos][1]<=after))
        started.append(began)
        last,done = began,end
    require(bins==total['sent_by_100ms'] and sum(bins)==total['sent'], 'sender bins')
    require(all(abs(total[k]-v)<EPS*1000 for k,v in peak.items()), 'sender maxima')
    gaps = [r for r in late if r['gap_ms']>=40]
    slow = [r for r in gaps if r['oversleep_ms']>=40]
    return (dict(groups=len(rows),waited=waited,interrupted=interrupted,cap_deadlines=admitted,
                 calls=calls,multiple=multiple,max_waits=max_waits,long_requests=long_requests,long_late=long_late,short_late=short_late,
                 cap_waits=limited,gaps_40ms=len(gaps),late_waits_40ms=len(slow),
                 late_cap_waits_40ms=sum(r['paced_by_cap'] for r in slow),
                 independent_work_inside=sum(r['other_work_during_wait'] for r in slow),
                 stalled_bursts=sum(r['burst_ms']>=40 for r in late),empty_bins=bins.count(0),**peak),late)


def policy(mode, log, summary):
    line, = [v for v in log if v.startswith('FV_SENDER_POLICY=')]
    active, n, limit, scale = line.split('=',1)[1].split(',')
    sliced = not mode.endswith('-whole')
    require(active==str(int(sliced)) and math.isfinite(float(scale)) and float(scale)>=512,
            'unexpected sender arm')
    require(int(limit)==(math.ceil(float(scale)/512) if sliced else 2**64-1), 'slice limit')
    require(0<=int(n)<=summary['calls'] and (sliced or int(n)==0), 'slice count')
    return int(n)


def export(folder):
    cases = json.loads((folder/'fanout-video.json').read_text())
    require(len(cases)==4 and [r['mode'][:4] for r in cases]==['ipv6','ipv6','ipv4','ipv4'], 'order')
    work = [json.loads(v) for v in (folder/'fanout-spike-control.log').read_text().splitlines()]
    result, gaps = [], []
    for case in cases:
        mode = case['mode']
        require(mode in {f'ipv{n}-{arm}' for n in (4,6) for arm in ('control','channels','drain','wait','whole','sliced','borrow','single','relief','wake32','grouped','read8','spill','guard')}
                and all(r['mode']!=mode for r in result), 'mode')
        log = (folder/f'fanout-video-{mode}.log').read_text().splitlines()
        first = next(json.loads(v.split('=',1)[1]) for v in log if v.startswith('FV_SPIKE='))
        require(first['state']=='start', 'clock origin')
        with (folder/f'fanout-sender-{mode}.csv').open() as f:
            require(f.readline().strip()==HEADER, 'sender header')
            summary, details = analyze(list(csv.reader(f)),first['time'],case['total'],work)
        paired = any(v['mode'].endswith(('-borrow','-wake32','-read8','-spill','-guard')) for v in cases)
        summary['shortened'] = policy(mode,log,summary) if paired or mode.endswith(('-whole','-sliced')) else None
        result.append(dict(mode=mode, **summary))
        gaps.extend(dict(mode=mode, **r) for r in details)
    for name,rows in [('summary',result),('gaps',gaps)]:
        if rows:
            with (folder/f'fanout-sender-{name}.csv').open('w',newline='') as out:
                writer = csv.DictWriter(out, list(rows[0]), lineterminator='\n')
                writer.writeheader()
                writer.writerows(rows)
    return result


if __name__=='__main__':
    print(json.dumps(export(Path(sys.argv[1])),indent=2))
