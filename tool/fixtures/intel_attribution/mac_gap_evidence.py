"""Reproduce the two separate arm64 events from the original hosted ZIP.

python3 -B tool/fixtures/intel_attribution/mac_gap_evidence.py \
    build/dec16-udp/gh-sustained/49674091041/default-release-macos-26-1.zip \
    doc/release/evidence/sustained-2026-12-16/macos-gap.json

Add --check to compare with the saved evidence without writing anything.
Only aggregate results and offsets from the trial start leave this reader.
"""
import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from zipfile import ZipFile

from channel_latency import latency_delta, latency_report
from intel_history import require
import sender_trace
from udp_drain_stats import counters
from udp_path import reconcile, udp_full
from udp_spike import aligned_windows, intervals, records
from udp_video import batch_receipt, buffer_path, relief_receipt, validate

RUN = 49674091041
MODE = 'ipv4-borrow'
SHA256 = '0d8309e18c6f26ef636b9626267591bf6cd875beeebe1edf561843029834a576'


def locate(total, starts, ends):
    """Bound a verification gap by ordered groups and their first-packet latency.

    The next verified group head must occur by next_start + max_latency.
    The preceding receipt cannot predate its own group's start. A gap
    between these receipts therefore requires adjacent starts separated
    by at least gap - max_latency. A sample inside all feasible gaps then
    pins down the last verified ID, even if the group was only partly read.
    """
    sent, lost = total['sent'], total['first_missing']
    require(total['reordered'] == total['duplicates'] == total['bad_packets'] == total['unsent'] == 0
            and total['lost'] == total['missing_ranges'] == total['longest_missing'] == 1
            and sent == total['received'] + 1 and lost == total['last_missing']
            and 0 <= lost < sent and lost % 8 != 0, 'need ordered data and one non-head loss')
    require(len(starts) == len(ends) == total['sample_count'] and sent == len(starts)*8,
            'missing first-packet coverage')
    require(all(a <= b for a,b in zip(starts,ends)) and
            all(a <= b for a,b in zip(ends,starts[1:])), 'group clocks')
    gap, bound = total['max_gap_ms']/1000, total['latency_p100_ms']/1000
    minimum = gap - bound
    candidates = [i for i in range(1,len(starts)) if starts[i]-starts[i-1] >= minimum]
    require(minimum > 0 and len(candidates) == 1, 'ambiguous gap location')
    i = candidates[0]
    left, right = starts[i-1], starts[i] + bound
    require(right-gap < left+gap and right < starts[lost//8], 'events not separated')
    return (left, right-gap), (left+gap, right), i


def control(events, epoch, lo, hi):
    """Intersect only the overdue portion of independent 10 ms timer checks."""
    spans = [(r['due']-epoch,r['to']-epoch) for r in events if r['kind']=='late_tick'
             and r['due']-epoch < hi and r['to']-epoch > lo]
    require(spans and all(a < b for a,b in spans) and
            all(x[1] <= y[0] for x,y in zip(spans,spans[1:])), 'independent timer coverage')
    overlap = sum(min(b,hi)-max(a,lo) for a,b in spans)
    done = sum(r['kind']=='work' and lo <= r['from']-epoch <= r['to']-epoch <= hi for r in events)
    return dict(late_ticks=len(spans), max_lateness_ms=1000*max(b-a for a,b in spans),
                overlap_ms=1000*overlap, completed_work_checks=done)


def runtime(frames, epoch, lo, hi):
    """Bracket the event with the nearest available process samples."""
    a = max((f for f in frames if f['time']-epoch <= lo),key=lambda f:f['time'])
    b = min((f for f in frames if f['time']-epoch >= hi),key=lambda f:f['time'])
    x,y = a['go'],b['go']
    changes = latency_delta(x,y)
    return dict(sample_range_s=[a['time']-epoch,b['time']-epoch],
                gc_cycles=y['gc_cycles']-x['gc_cycles'],
                gc_cpu_ms=(y['gc_cpu_seconds']-x['gc_cpu_seconds'])*1000,
                gc_pauses=changes['gc_pause_observations'],
                gc_pauses_ge_1048576ns=changes['gc_pause_ge_1048576ns'],
                runnable_samples=changes['runnable_observations'],
                runnable_ge_1048576ns=changes['runnable_ge_1048576ns'])


def balance(total, path, reads, go, full):
    check = reconcile('ipv4',total,path,full)
    require(check['full_xray_volume'] and check['matched_egress'] and check['matches_missing_ids'],
            'unreconciled path')
    sent = total['sent']
    # The setup probe belongs to the peer, dispatch and HEV read counts.
    # The bridge instead includes one IP control packet during measurement.
    heads, queued = go['queue_heads']-1, go['queue_queued']
    require(go['peer_writes'] == go['mb_packets'] == sent+1 and queued == go['queue_popped']
            and go['queue_stale'] == go['queue_disposed'] == reads['dropped'] == reads['blocked'] == 0
            and go['queue_peak'] == 256 and go['queue_overflow'] == go['queue_errors'] == 1
            and 0 < heads + queued < sent and total['control_packets'] == 1
            and reads['packets']-1 == total['received'], 'unreconciled queue or HEV')
    return dict(sent=sent, xray_payload_bytes=path['xray']['outbound>>>loopback>>>traffic>>>downlink'],
                xray_socks_bytes=path['xray']['inbound>>>hev>>>traffic>>>downlink'],
                peer_writes=go['peer_writes']-1, native_heads=heads, enqueued=queued,
                popped=go['queue_popped'], native_after_fallback=sent-heads-queued,
                hev_reads=reads['packets']-1, hev_counted_drops=reads['dropped'],
                bridge_payloads=path['bridge_packets']-total['control_packets'],
                verified=total['received'], host_udp_full_buffer_delta=full)


def extract(archive):
    raw = Path(archive).read_bytes()
    require(hashlib.sha256(raw).hexdigest()==SHA256, 'unexpected Actions artifact')
    with ZipFile(io.BytesIO(raw)) as z:
        def read(name):
            return z.read(name).decode('utf-8')
        require(read('runner.txt').splitlines()[0]=='arm64','runner architecture')
        stem = 'fanout-video-'+MODE
        log = read(stem+'.log')
        events = records(read('fanout-spike-control.log'),'')
        sender = io.StringIO(read('fanout-sender-'+MODE+'.csv'))
        require(sender.readline().strip()==sender_trace.HEADER,'sender trace header')
        trace = list(csv.reader(sender))
        full = udp_full(read(stem+'-after.txt')) - udp_full(read(stem+'-before.txt'))
        case, = [c for c in json.loads(read('fanout-video.json')) if c['mode']==MODE]
    total, = records(log,'FV_UDP_VIDEO=')
    windows = records(log,'FV_UDP_VIDEO_WINDOW=')
    frames = records(log,'FV_SPIKE=')
    epoch = frames[0]['time']
    require(total==case['total'] and not case['passed'] and
            set(validate(windows,total)) <= set(case['issues']), 'changed measurement gate')
    samples = list(intervals(frames,events,total))
    aligned = list(aligned_windows(samples,windows,events))
    require(latency_report(frames)==case['latency'] and batch_receipt(frames,total)==case['dispatch']
            and relief_receipt(frames,'borrow','default')==case['relief'], 'runtime mismatch')
    summary, _ = sender_trace.analyze(trace,epoch,total,events)
    sender_trace.policy(MODE,log.splitlines(),summary)
    starts = [float(r[4])-epoch for r in trace]
    ends = [float(r[5])-epoch for r in trace]
    left,right,i = locate(total,starts,ends)
    gap_window, = [w for w in aligned if w['max_gap_ms']==total['max_gap_ms']]
    require(gap_window['end_s']-gap_window['seconds'] < right[0] <= right[1] < gap_window['end_s']
            and gap_window['end_s'] < starts[-1], 'verification gap window')
    middle, = [f for f in frames if left[1] < f['time']-epoch < right[0]]
    require(middle['verified']==8*i and middle['go']['queue_errors']==0,'verified prefix')
    fallback = next(f for f in frames if f['go']['queue_overflow'])
    group = total['first_missing']//8
    require(fallback['time']-epoch < starts[group] and fallback['go']['peer_writes'] <= group*8+1
            and fallback['go']['queue_queued']==frames[-4]['go']['queue_queued'], 'loss order')
    require(abs(max(w['cpu_pct'] for w in aligned)-case['peak_cpu_pct']) < 1e-6, 'peak CPU mismatch')
    counts = balance(total,buffer_path(log,0,verify_capacity=False),
                     counters(log,True,total),frames[-4]['go'],full)
    return dict(run=RUN, artifact_sha256=SHA256, arch='arm64', mode=MODE, passed=False,
        timeline='Seconds from transfer start. IDs and group indices start at zero.',
        balance=counts, sender_s=total['sender_seconds'], measured_s=total['seconds'],
        drain_ms=total['drain_ms'], received_mbps=total['mbit_s'],
        forwarding_cpu_mean_pct=total['remaining_cpu_pct'], forwarding_cpu_peak_pct=case['peak_cpu_pct'],
        gap=dict(window=gap_window['window'], duration_ms=total['max_gap_ms'],
                 group_heads_measured=total['sample_count'], head_latency_max_ms=total['latency_p100_ms'],
                 minimum_start_gap_ms=total['max_gap_ms']-total['latency_p100_ms'],
                 adjacent_starts_s=starts[i-1:i+1], next_group=i, begin_bounds_s=left, end_bounds_s=right,
                 inside_sample_s=middle['time']-epoch, verified_prefix=middle['verified'],
                 control_inside_certain_gap=control(events,epoch,left[1],right[0]),
                 runtime=runtime(frames,epoch,left[0],right[1])),
        overflow=dict(previous_sample_s=middle['time']-epoch, first_observed_s=fallback['time']-epoch,
                      peak_frames=fallback['go']['queue_peak'], count=fallback['go']['queue_overflow']),
        loss=dict(packet_id=total['first_missing'], group=group, group_send_s=[starts[group],ends[group]],
                  control_during_group=control(events,epoch,starts[group],ends[group]),
                  runtime=runtime(frames,epoch,starts[group],ends[group])),
        limits=['Timer delays overlap both episodes. Independent work continued during the gap.',
                'Only the send group is timed. The drop time is unknown. Full-buffer counts are host-wide.',
                'Runtime samples bracket each episode. GC CPU and elapsed pauses measure different quantities.'])


def render(result):
    def rounded(x):
        if isinstance(x,dict):
            return {k:rounded(v) for k,v in x.items()}
        if isinstance(x,(tuple,list)):
            return [rounded(v) for v in x]
        return round(x,6) if isinstance(x,float) else x
    return json.dumps(rounded(result),indent=2,allow_nan=False)+'\n'


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('artifact',type=Path)
    parser.add_argument('output',type=Path)
    parser.add_argument('--check',action='store_true')
    args = parser.parse_args()
    evidence = render(extract(args.artifact))
    if args.check:
        require(args.output.read_text()==evidence,'evidence mismatch')
    else:
        args.output.write_text(evidence)
