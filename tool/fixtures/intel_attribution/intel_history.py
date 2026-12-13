#!/usr/bin/env python3
"""Read saved Intel Actions measurements. No tracing, networking or external dependencies.

Run from the performance checkout. --build points at the extracted Actions trees.
Only files in --out (default build/intel-history) are written.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import median

AB = [49021961284, 49023783602]
HOURS = [49022210364, 49025695315]
OLD = 49004556741
BLOCK = 65536
CPU = 'remaining_cpu_one_core_percent'


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def ms(seconds):
    return round(1000 * seconds, 6)


def stamp(uptime):
    return round(uptime, 9)


def cdf(xs, value):
    """Inclusive empirical percentile, not a population quantile."""
    return round(100 * sum(x <= value for x in xs) / len(xs), 4)


def ranks(seq):
    order = sorted(range(len(seq)), key=seq.__getitem__)
    ranks = [None] * len(seq)
    i = 0
    while i < len(seq):
        j = i + 1
        while j < len(seq) and seq[order[i]] == seq[order[j]]:
            j += 1
        for k in order[i:j]:
            ranks[k] = (i + 1 + j) / 2
        i = j
    return ranks


def spearman(left, right):
    """Pearson coefficient of ranks with average ranks for ties."""
    if len(left) != len(right) or len(left) < 2:
        return None
    a = [x - (len(left)+1)/2 for x in ranks(left)]
    b = [x - (len(left)+1)/2 for x in ranks(right)]
    scale = math.sqrt(sum(x*x for x in a)*sum(x*x for x in b))
    return round(sum(x*y for x, y in zip(a,b)) / scale, 5) if scale else None


def bounds(p):
    # The first generated block follows the initial CPU sample. Its time
    # cannot be used as the exact boundary. Reconstruct via shared anchors.
    last = p['last_verified_block_timing']['client_verified_uptime_s']
    bulk = last + (p['nonce_to_bulk_ready_ms'] - p['nonce_to_last_verified_block_ms']) / 1000
    phase = p['origin_first_block_generated_uptime_s'] - p['phase_start_to_origin_first_block_generated_ms'] / 1000
    companion = phase + (p['phase_start_to_connect_ms'] + p['nonce_to_bulk_ready_ms'])/1000
    require(abs(companion-bulk) < 0.000001, 'clock anchors disagree')
    for g in p['longest_progress_gaps']:
        require(abs(g['client_verified_uptime_s']-g['verified_at_elapsed_s']-bulk) < 0.000001, 'bad gap anchor')
    require(phase <= bulk <= last <= bulk+p['seconds'], 'bad phase ordering')
    return phase, bulk, last, bulk+p['seconds']


def host_fields(points):
    require(points, 'missing host evidence')
    return dict(host_socket_ms=round(median(v['socket_ns'] for v in points)/1e6,6),
                host_sha_ms=round(median(v['sha_ns'] for v in points)/1e6,6),
                host_wake_ms=round(median(v['wake_ms'] for v in points),6))


def fields(window, previous):
    dt = window['window_s']
    def rate(key):
        return (window[key] - previous.get(key, 0)) / dt
    resident = window['cpu_one_core_percent'] - window['origin_cpu_one_core_percent'] - window['client_cpu_one_core_percent']
    require(abs(resident-window[CPU]) < 1e-6, 'bad residual')
    return dict(duration_s=dt, residual_pct=window[CPU], process_pct=window['cpu_one_core_percent'],
        process_system_pct=window['system_cpu_one_core_percent'], hev_pct=window['hev_cpu_one_core_percent'],
        client_pct=window['client_cpu_one_core_percent'], origin_pct=window['origin_cpu_one_core_percent'],
        down_pps=rate('down_packets'), up_pps=rate('up_packets'), mbit_s=window['mbit_s'],
        switches_per_s=window['involuntary_context_switches']/dt, max_gap_ms=ms(window['maximum_verified_progress_gap_s']))


def windows(d, p):
    _, t0, _, tend = bounds(p)
    previous = {}
    end = t0
    rows = [w for w in d['windows'] if w['phase']==p['phase']]
    require(len(rows)==d['expected_phase_seconds'][p['phase']]//5, 'incomplete window data')
    for w in rows:
        a, end = end, t0+w['elapsed_s']
        require(abs((end-a)-w['window_s']) < 1e-6, 'inconsistent CPU window')
        yield a, end, fields(w, previous)
        previous = w
    require(abs(tend-end)<1e-6, 'truncated CPU phase')


def summarize(rows, keys):
    return dict(n=len(rows), **{k:round(median(r[k] for r in rows),6) for k in keys})


def block_match(g, writes):
    # The receipts are *cumulative application bytes*, not a modulo-2^32 TCP
    # seq. Use the entire 64-bit offset and a half-open block interval. Also
    # require temporal overlap. A matching low word alone is insufficient.
    index, offset = g['block_index'], g['stream_offset']
    require(offset == index * BLOCK, 'truncated or inconsistent stream offset')
    candidates = [w for w in writes if offset <= w['tcp_payload_bytes_before'] < offset + BLOCK
       and w['after_write_completed_uptime_s'] > g['client_previous_progress_uptime_s']
       and w['before_write_completed_uptime_s'] < g['client_verified_uptime_s']]
    require(len(candidates)==1, 'missing or ambiguous utun receipt')
    return candidates[0]


def stall(p, g, d, host):
    require(p['utun_downlink_tcp_payload_bytes_written']==p['verified_bytes'], 'unreconciled payload count')
    require(p['tcp_client_kernel_rx_out_of_order_bytes']==0, 'unexpected out-of-order bytes')
    w=block_match(g,p['utun_downlink_longest_gaps'])
    start, end = g['client_previous_progress_uptime_s'],g['client_verified_uptime_s']
    gen, sent = g['origin_generated_uptime_s'],g['origin_send_returned_uptime_s']
    before=w['before_write_completed_uptime_s']
    utun, complete = w['after_write_started_uptime_s'],w['after_write_completed_uptime_s']
    first = g['client_first_recv_uptime_s']
    require(abs((complete-before)-w['gap_s'])<1e-6 and abs((end-start)-g['gap_s'])<1e-6,'duration mismatch')
    receipt = dict(phase=p['phase'],block=g['block_index'],stream_offset=g['stream_offset'],
        full_4GiB_boundaries=g['stream_offset']//2**32,utun_bytes_before=w['tcp_payload_bytes_before'],
        block_bytes_already_written=w['tcp_payload_bytes_before']-g['stream_offset'],
        utun_resume_size=w['tcp_payload_bytes_after']-w['tcp_payload_bytes_before'],utun_gap_ms=ms(complete-before),
        elapsed_s=stamp(g['verified_at_elapsed_s']),gap_ms=ms(end-start),
        origin_late_ms=ms(gen-g['origin_scheduled_uptime_s']), origin_generated_vs_prev_verified_ms=ms(gen-start),
        origin_send_ms=ms(sent-gen), prev_verified_to_recv_start_ms=ms(g['client_read_started_uptime_s']-start),
        send_return_to_utun_resume_start_ms=ms(utun-sent),utun_write_ms=ms(complete-utun),
        utun_resume_to_verified_ms=ms(end-complete), first_recv_to_verified_ms=ms(end-first),
        utun_resume_to_first_recv_ms=ms(first-complete) if first>=complete else None,
        first_recv_preceded_resume=first<complete,
        bridge_write_retries=p['send_retries_total'],client_tcp_tx_retransmits=p['tcp_client_kernel_tx_retransmit_packets'],
        times_s={k:stamp(v) for k,v in dict(previous_verified=start,origin_scheduled=g['origin_scheduled_uptime_s'],
          origin_generated=gen,origin_sent=sent,previous_utun_write=before,utun_resume_begin=utun,
          utun_resume_end=complete,first_client_recv=first,verified=end).items()})
    cpu = [(a,b,r) for a,b,r in windows(d,p) if start < b and end >= a]
    receipt['cpu_windows']=[dict(start=stamp(a),end=stamp(b),residual_pct=round(r['residual_pct'],5),
                              max_gap_ms=r['max_gap_ms']) for a,b,r in cpu]
    if host:
        samples = [(pt['started_monotonic_ns']/1e9,pt['finished_monotonic_ns']/1e9) for pt in host]
        receipt['overlapping_host_checks']=sum(a<end and b>start for a,b in samples)
        receipt['nearest_host_start_relative_to_verification_s']=[stamp(max(a for a,b in samples if a<start)-end),
                                                                 stamp(min(a for a,b in samples if a>end)-end)]
    return receipt


def run(build, out):
    sources={}
    def read(path, lines=False):
        raw=path.read_bytes()
        sources[str(path.relative_to(build))]=hashlib.sha256(raw).hexdigest()
        return list(map(json.loads,raw.splitlines())) if lines else json.loads(raw)
    data={}
    observations={}
    for runid in AB:
        root=build/f'intel-ab-{runid}'/'intel'
        observations[runid]=read(root/'host-observer.jsonl',True)
        for path in sorted(root.glob('transfer-*/native-tcp-utun.json')):
            d=read(path)
            require(d['exact_transfer_verified'] and d['vision']['verified'], 'invalid transfer')
            for p in d['phases']:
                data[(runid,path.parent.name,p['phase'])]=(d,p)
    rows=[]
    for (runid,name,phase),(d,p) in data.items():
        for a,b,values in windows(d,p):
            pts=[v for v in observations[runid] if a<=v['uptime']<b]
            require(len(pts)>=3,'sparse 1-Hz samples')
            rows.append(dict(run=runid,trial=name,phase=phase,begin_s=stamp(a),end_s=stamp(b),
                             host_samples=len(pts),**host_fields(pts),**values))
    require(len(rows)==248, 'incomplete A/B comparison')
    peak=max(rows,key=lambda w:w['residual_pct'])
    require(peak['run']==AB[1] and peak['trial']=='transfer-13-control' and 52.35<peak['residual_pct']<52.36, 'wrong peak')
    key=(peak['run'],peak['trial'])
    p=data[(*key,'first_connection')][1]
    phase,bulk,last,end=bounds(p)
    nextphase,nextbulk,nextlast,nextend=bounds(data[(*key,'reconnected')][1])
    obs=observations[peak['run']]
    hostkeys=list(host_fields(obs))
    keys=hostkeys+list(rows[0])[list(rows[0]).index('duration_s'):]
    subsets={'run_A': [r for r in rows if r['run']==AB[0]],
             'run_B': [r for r in rows if r['run']==AB[1]],
             'all_AB':rows,
             'run_B_control_180s': [r for r in rows if (r['run'],r['trial'])==key and r['phase']=='first_connection']}
    rankings={}
    for name,subset in subsets.items():
        summary=summarize(subset,keys)
        rankings[name]=dict(median=summary,peak_percentile={k:cdf([r[k] for r in subset],peak[k]) for k in keys}
           if name!='run_A' else {},rho_with_residual={k:spearman([r['residual_pct'] for r in subset],[r[k] for r in subset]) for k in keys})
    pre=[r for r in subsets['run_B_control_180s'] if r['end_s']<=peak['begin_s']+1e-6]
    before=summarize(pre,keys)
    after=summarize([r for r in rows if (r['run'],r['trial'])==key and r['phase']=='reconnected'],keys)
    times={}
    for label,a,b in [('prior_60s_ending_10s_before_last',last-70,last-10),
                      ('peak_window',peak['begin_s'],end),('after_last_before_reconnect',last,nextphase),
                      ('reconnect_bulk',nextbulk,nextend)]:
        pts=[v for v in obs if a<=v['uptime']<b]
        times[label]=dict(start_s=stamp(a),end_s=stamp(b),samples=len(pts),**host_fields(pts))
    samples=[]
    for pt in obs:
        if last-10<=pt['uptime']<nextend:
            label='before_peak' if pt['uptime']<peak['begin_s'] else 'peak' if pt['uptime']<last else 'after_last' if pt['uptime']<nextphase else 'reconnect'
            samples.append(dict(uptime_s=stamp(pt['uptime']),relative_to_last_s=stamp(pt['uptime']-last),
                                stage=label,**host_fields([pt])))
    require(any(r['relative_to_last_s']>=1 and r['stage']=='after_last' for r in samples), 'missing post-load stamp')
    post_points=[r for r in samples if r['stage']=='after_last']
    for point in post_points:
        for group,seq in [('run_B',obs),('all_AB',sum(observations.values(),[]))]:
            point[group+'_cdf']=dict(n=len(seq), **{
                tag:cdf([round(pt[tag+'_ns']/1e6,6) for pt in seq], point['host_'+tag+'_ms'])
                for tag in ('socket','sha')})
    gaps={}
    for runid in HOURS+[OLD]:
        if runid==OLD:
            path=build/f'reconnect-{OLD}'/'intel-repeat'/'heap-trial-07-published';host=[]
        else:
            path=build/f'intel-hour-{runid}'/'intel'/'vision-normal'
            host=read(path/'host-calibration.jsonl',True)
        d=read(path/'native-tcp-utun.json')
        require(d['exact_transfer_verified'] and d['vision']['verified'], 'invalid gap receipt')
        entries=[stall(q,g,d,host) for q in d['phases'] for g in q['longest_progress_gaps'] if g['gap_s']>=1]
        require(len(entries)==1,'wrong number of stalls')
        gaps[runid]=entries[0]
    doc=dict(method={'clock':'systemUptime and Python monotonic, seconds from runner boot, compare only inside one job',
        'host':'1-Hz timestamps just before 256 socketpair datagrams and SHA-256 of 512 KiB, thread CPU durations in ms. Windows include points by start.',
        'percentile':'100 x count(x <= peak value) / n. Spearman via average ranks for ties. Descriptive only, no p-values.',
        'limitations':'The after_last interval is free of new verified bulk traffic but may include EOF, cleanup or other work. Hourly 30s calibration did not overlap either gap. The two A/B runs used different hosts. System CPU includes fixture threads and overlaps residual.',
        'offsets':'Unwrapped byte counts. Exact final payload reconciliation, no client out-of-order bytes, time and half-open block overlap required.'},
        peak=peak,rankings=rankings,prior_35_windows=before,next_reconnect_2_windows=after,
        peak_vs_prior_median={k:round(peak[k]/before[k],5) if before[k] else None for k in keys},
        boundaries=dict(first_phase_start_s=stamp(phase),bulk_start_s=stamp(bulk),last_verified_s=stamp(last),
                        sample_end_s=stamp(end),reconnect_phase_s=stamp(nextphase),reconnect_bulk_s=stamp(nextbulk),
                        after_last_before_reconnect_s=stamp(nextphase-last)),
        host_segments=times,host_points=samples,gaps=gaps,sha256=sources)
    out.mkdir(parents=True,exist_ok=True)
    (out/'history.json').write_text(json.dumps(doc, indent=2, allow_nan=False)+'\n')
    with (out/'windows.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    return doc


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--build',type=Path,default=Path('build'))
    ap.add_argument('--out',type=Path,default=Path('build/intel-history'))
    a=ap.parse_args()
    doc=run(a.build,a.out)
    print('PASS: 248 CPU windows, three matched stalls, peak',doc['peak']['residual_pct'])
