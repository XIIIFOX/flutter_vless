"""Verify an hour of measured field-rate video with three overlapping TCP bursts."""
import argparse
from bisect import bisect_left
import hashlib
import json
from math import isfinite
from pathlib import Path
from statistics import median
import subprocess

from macos_churn_vm_report import GROUP, MEASURES, TASK, region_delta
from summarize_macos_tcp_churn import FIELD_FOOTPRINT_GROWTH_BYTES, GO_CLASSES, GO_FIELDS, receipts

MIB = 1024**2
WAVES = (3300, 3420, 3551)
STATIC_PROFILES = {
    'warm': 1200, **{f'periodic{t}':t for t in range(1500,3300,300)}, 'pre1': 3299, 'mid1': 3310, 'pre2': 3419, 'mid2': 3430,
    'pre3': 3550, 'mid3': 3561, 'stream_end': 3600, 'natural_end': 3660,
}
POST = ('after_gc', 'after_return_pages')
FIELDS = ('footprint_bytes', 'rss_bytes', 'malloc_in_use_bytes', 'malloc_allocated_bytes',
          'hev_live', 'hev_ring_bytes', 'bridge_queued_bytes')
COUNTERS = ('process_cpu_s', 'hev_created', 'hev_destroyed', 'hev_peak', 'hev_ring_peak_bytes',
            'bridge_up_packets', 'bridge_down_packets')
LEVELS = {'4':4*MIB, '8':8*MIB, '13':13*MIB, '17':FIELD_FOOTPRINT_GROWTH_BYTES}
DYNAMIC = {prefix+level:limit for prefix in ('early_rise','rise','pre_rise') for level,limit in LEVELS.items()}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def numeric(value):
    return type(value) in (float, int) and isfinite(value)


def closest(times, time):
    right = bisect_left(times, time)
    return min((i for i in (right-1, right) if 0 <= i < len(times)),
               key=lambda i: abs(times[i] - time))


def point(row):
    return {'video_elapsed_s': row['video_elapsed_s'], **{k: row[k] for k in FIELDS},
            **{k: row['go'][k] for k in GO_FIELDS},
            **{k: row[k] for k in ('process_cpu_s','hev_created','hev_destroyed')},
            'go_memory_classes':row['go_classes']}


def window(left, right):
    delta = right['footprint_bytes'] - left['footprint_bytes']
    return {'duration_s': right['video_elapsed_s']-left['video_elapsed_s'],
            'delta_footprint_bytes': delta, 'reached_field_delta': delta >= FIELD_FOOTPRINT_GROWTH_BYTES,
            'fraction_of_field_delta':delta/FIELD_FOOTPRINT_GROWTH_BYTES,
            'from': point(left), 'to': point(right)}


def memory_interpretation(natural):
    """One real observation nearest to t-50 for each endpoint; never interpolate footprints."""
    times = [r['video_elapsed_s'] for r in natural]
    def at(t):
        return natural[closest(times, t)]
    def maximum(rows, field='footprint_bytes'):
        return max(rows, key=lambda r:r[field])
    def largest_50s(start, stop):
        best = None
        for end in natural:
            t = end['video_elapsed_s']
            if t < start+50 or t > stop:
                continue
            begin = at(t-50)
            span = t - begin['video_elapsed_s']
            if begin['video_elapsed_s'] < start or abs(span-50)>1.5:
                continue
            delta = end['footprint_bytes']-begin['footprint_bytes']
            if best is None or delta > best[0]:
                best = (delta,begin,end)
        check(best is not None, f'Missing measured 50-second windows between {start} and {stop}')
        return window(best[1],best[2])
    warmed = [r for r in natural if r['video_elapsed_s']>=1200]
    low = warmed[0]
    largest = (0, low, low)
    for row in warmed:
        d = row['footprint_bytes']-low['footprint_bytes']
        if d > largest[0]:
            largest = (d, low, row)
        if row['footprint_bytes'] < low['footprint_bytes']:
            low=row
    pre1 = at(WAVES[0]-1)
    end = natural[-1]
    result = {
        'field_reference_bytes': FIELD_FOOTPRINT_GROWTH_BYTES,
        'cold_to_natural_peak': window(natural[0],maximum(natural)),
        'cold_to_natural_end': window(natural[0],end),
        'warm_to_natural_peak': window(at(1200),maximum(warmed)),
        'pre1_to_natural_peak': window(pre1,maximum([r for r in natural if r['video_elapsed_s']>=pre1['video_elapsed_s']])),
        'pre1_to_natural_end': window(pre1,end),
        'largest_drawup_after_20min': window(largest[1],largest[2]),
        'largest_50s_during_video_after_20min': largest_50s(1200,3600),
        'largest_50s_after_20min_including_final_drain': largest_50s(1200,end['video_elapsed_s']),
        'waves': []
    }
    for i, t in enumerate(WAVES,1):
        before=at(t-1)
        during=[r for r in natural if t<=r['video_elapsed_s']<=t+50]
        result['waves'].append({'round':i,'start_s':t,'pre_to_50s':window(before,at(t+50)),
                                'pre_to_peak_through_50s':window(before,maximum(during)),
                                'pre_to_60s_after_last_launch':window(before,at(t+80)),
                                'gc_cycles_over_first_20s':at(t+20)['go']['gc_cycles']-before['go']['gc_cycles']})
    return result


def verify_samples(rows):
    check(len(rows)>=3600,'Insufficient one-second process samples for an hour')
    check(len({r['pid'] for r in rows})==1 and rows[0]['pid']>0,'Missing stable native process identity')
    for row in rows:
        for obj,keys in ((row,(*FIELDS,*COUNTERS,'video_elapsed_s','seq')),
                         (row['go'],GO_FIELDS), (row['go_classes'],GO_CLASSES)):
            check(all(numeric(obj[k]) and (obj[k]>=0 or k=='video_elapsed_s') for k in keys),
                  'Missing or invalid native, Go, or Darwin resource measurement')
        check(row['footprint_bytes']>0 and row['rss_bytes']>0 and row['go']['runtime_memory_bytes']>0 and
              row['hev_created']-row['hev_destroyed']==row['hev_live'] and row['hev_live']<=row['hev_peak']
              and row['hev_ring_bytes']<=row['hev_ring_peak_bytes'],'Invalid session, ring or memory accounting')
    for a,b in zip(rows,rows[1:]):
        check(b['seq']==a['seq']+1 and b['video_elapsed_s']>a['video_elapsed_s'],
              'Gaps or reversed chronology in resource samples')
        check(all(b[k]>=a[k] for k in COUNTERS) and
              all(b['go'][k]>=a['go'][k] for k in ('gc_cycles','gc_cpu_seconds','heap_allocated_total_bytes')),
              'Resource counters reversed or process restarted')


def verify_vm(rows, labels, pid):
    by_label={}
    for row in rows:
        label=row['stage']
        groups=row['groups']
        check(label not in by_label and row['pid']==pid and row['page_size'] in (4096,16384)
              and row['capture_ns']>0 and row['leaf_count']>0 and sum(g['regions'] for g in groups)==row['leaf_count']
              and len({tuple(g[k] for k in GROUP) for g in groups})==len(groups)
              and all(numeric(g[k]) and g[k]>=0 for g in groups for k in MEASURES)
              and all(numeric(row['task'][k]) and row['task'][k]>=0 for k in TASK)
              and row['task']['phys_footprint']>0, 'Incomplete or inconsistent same-process VM snapshot '+label)
        by_label[label]=row
    check(set(by_label)==set(labels),'VM / heap labels disagree')
    return by_label


def verify_profiles(profiles, rows):
    labels=[p['label'] for p in profiles]
    check(len(set(labels))==len(labels) and set(labels)<=set(('cold',*STATIC_PROFILES,*DYNAMIC,*POST))
          and set(('cold',*STATIC_PROFILES,*POST))<=set(labels), 'Missing, unexpected or duplicate heap snapshots')
    check([k for k in labels if k not in DYNAMIC]==['cold',*STATIC_PROFILES,*POST],
          'Natural snapshots or post-GC interventions are out of sequence')
    times=[r['video_elapsed_s'] for r in rows]
    prev=None
    for p in profiles:
        label=p['label']; t=p['video_elapsed_s']
        check(p['pid']==rows[0]['pid'] and numeric(t) and (prev is None or t>=prev),
              'Profiles did not follow one process in chronological order')
        prev=t
        check(abs(times[closest(times,t)]-t)<=3.5,'Heap/VM checkpoint lacks a contemporaneous resource reading')
        if label in STATIC_PROFILES:
            check(abs(t-STATIC_PROFILES[label])<=4.0,'Off-schedule heap/VM checkpoint '+label)
        elif label in DYNAMIC:
            check(1200<=t<=3664,'A dynamic snapshot was taken before warmup or after intervention')
        elif label=='cold':
            check(t<=0,'Missing cold measurement before video started')
    return {p['label']:p for p in profiles}


def verify_thresholds(profiles, rows):
    # Recompute the first crossing of each threshold directly from raw samples.
    # A single pprof/VM pair can serve multiple events on the same measurement.
    by_seq={p['seq']:p for p in profiles.values()}
    check(len(by_seq)==len(profiles), 'Duplicate snapshots for the same resource observation')
    times=[r['video_elapsed_s'] for r in rows]
    seen=set()
    pre=None
    for i,r in enumerate(rows):
        t=r['video_elapsed_s']
        profile=by_seq.get(r['seq'])
        late_reference=r['scheduled_tick_s']>=WAVES[0]-1
        if r['scheduled_tick_s']==WAVES[0]-1:
            pre=r
        expected={}
        if r['phase']!='intervention':
            # Swift considers any eligible earlier sample, including when a
            # t<1200 sample is closer but falls just outside the late period.
            idx=bisect_left(times,t-50)
            candidates=[j for j in (idx-1,idx,idx+1) if 0<=j<i and times[j]>=1200 and abs(times[j]-t+50)<=1.5]
            rolling=rows[min(candidates,key=lambda j:abs(times[j]-t+50))] if candidates else None
            refs=[('late_rolling50','rise',rolling),('from_pre1','pre_rise',pre)] if late_reference else [
                  ('early_rolling50','early_rise',rolling)]
            for scope,prefix,source in refs:
                if source is None: continue
                delta=r['footprint_bytes']-source['footprint_bytes']
                for level,limit in LEVELS.items():
                    label=prefix+level
                    if label not in seen and delta>=limit:
                        expected[label]=(scope,limit,source,delta)
                        seen.add(label)
        if expected: check(profile is not None, 'Missing snapshot during an observed threshold crossing')
        if not profile: continue
        check(profile['footprint_bytes']==r['footprint_bytes'] and abs(profile['video_elapsed_s']-t)<.001 and
              profile['after_intervention']==(r['phase']=='intervention') and
              t-.001<=profile['profile_start_video_s']<=profile['profile_end_video_s'] and
              all(numeric(profile[k]) and profile[k]>=0 for k in ('heap_write_s','vm_read_s','post_profile_footprint_bytes')),
              'Profile timestamp, resource owner, intervention status or observer cost mismatch')
        events=profile['threshold_events']
        check(profile['crossed_labels']==[e['label'] for e in events] and len(events)==len(expected) and
              set(profile['crossed_labels'])==set(expected), 'Missing or unexpected threshold receipts')
        for e in events:
            scope,limit,source,delta=expected[e['label']]
            check(e['scope']==scope and e['threshold_bytes']==limit and e['delta_bytes']==delta and
                  e['source_bytes']==source['footprint_bytes'] and abs(e['source_elapsed_s']-source['video_elapsed_s'])<.001,
                  'Threshold receipt disagrees with independently observed reference and delta')
    return sorted(seen)


def verify_natural_coverage(rows, profiles):
    end=profiles['natural_end']['video_elapsed_s']
    natural=[r for r in rows if r['video_elapsed_s']<=end and r.get('phase')!='intervention']
    check(natural[0]['video_elapsed_s']<=0 and natural[-1]['video_elapsed_s']>=3658,
          'Missing baseline, full video hour or 60-second natural cooldown')
    video=[r for r in natural if 0<=r['video_elapsed_s']<=3600]
    in_test=[r for r in natural if r['video_elapsed_s']>=0]
    check(len(video)>=3500 and len(natural)>=3590 and
          max(b['video_elapsed_s']-a['video_elapsed_s'] for a,b in zip(in_test,in_test[1:]))<=4.0,
          'Video memory samples have gaps or insufficient coverage')
    check(natural[-1]['hev_live']==0 and natural[-1]['hev_ring_bytes']==0 and natural[-1]['bridge_queued_bytes']==0
          and natural[-1]['hev_created']-natural[0]['hev_created']==601
          and natural[-1]['hev_destroyed']-natural[0]['hev_destroyed']==601,
          'Did not drain exactly 601 forwarding sessions and their buffers')
    times=[r['video_elapsed_s'] for r in natural]
    for i,t in enumerate(WAVES,1):
        before=natural[closest(times,t-2)]
        after=natural[closest(times,t+26)]
        active=[r for r in natural if t+2<r['video_elapsed_s']<t+19]
        check(after['hev_created']-before['hev_created']==200 and
              all(r['hev_live']>=1 for r in active) and max(r['hev_live'] for r in active)>1 and
              max(r['hev_ring_bytes'] for r in active)>before['hev_ring_bytes'] and
              after['bridge_down_packets']>before['bridge_down_packets'] and
              after['bridge_up_packets']>before['bridge_up_packets'],
              f'Round {i} missing simultaneous ongoing video and HEV connection churn')
    return natural


def process_resources(natural):
    times=[r['video_elapsed_s'] for r in natural]
    def interval(start,end):
        rows=natural[closest(times,start):closest(times,end)+1]
        left,right=rows[0],rows[-1]
        elapsed=right['video_elapsed_s']-left['video_elapsed_s']
        cpu_samples=[100*(b['process_cpu_s']-a['process_cpu_s'])/(b['video_elapsed_s']-a['video_elapsed_s'])
                     for a,b in zip(rows,rows[1:]) if b['video_elapsed_s']-a['video_elapsed_s']>=0.5]
        ordered=sorted(cpu_samples)
        return {'observed_seconds':elapsed,'samples':len(rows),'cpu_one_core_mean_pct':
                100*(right['process_cpu_s']-left['process_cpu_s'])/elapsed,
                'cpu_interval_median_pct':median(ordered),'cpu_interval_p95_pct':ordered[(95*len(ordered)+99)//100-1],
                'cpu_interval_max_pct':max(ordered),'max':{k:max(r[k] for r in rows) for k in FIELDS},
                'gc_cycles':right['go']['gc_cycles']-left['go']['gc_cycles'],
                'go_allocated_bytes':right['go']['heap_allocated_total_bytes']-left['go']['heap_allocated_total_bytes']}
    return {'video_hour':interval(0,3600), 'hours_last_20_minutes':interval(2400,3600),
            'short_tcp_rounds':[interval(start,start+20) for start in WAVES],
            'final_no_video_observation':interval(3600,3660)}


def verify_traffic(traffic, canonical):
    check(traffic['source_csv_sha256']==canonical['source_csv_sha256'] and traffic['duration_s']==3600 and traffic['bin_s']==5 and traffic['origin_accepted']==601
          and traffic['outer_capture_kernel_drops']==0, 'Incorrect video duration, combined connection count or capture loss')
    video=traffic['video']
    check(video['connections']==1 and video['client_verified_eof'] is True and video['origin_verified_eof'] is True,
          'Video must be one independently verified stream with EOF at both ends')
    expected=canonical['windows']; observed=video['windows']
    check(len(expected)==len(observed)==720,'Missing five-second video windows')
    for idx, (window, budgets) in enumerate(zip(observed, expected)):
        check(window['seq']==idx and window['unobserved_ms']==budgets[2],'Video windows reordered or duplicated')
        for d, n in zip(('up','down'),budgets):
            check(window['expected_'+d]==window['verified_'+d]==n,'Per-window transferred bytes differ from field traffic')
            last=window['last_'+d+'_s']
            check((n==0 and last is None) or (n>0 and numeric(last) and idx*5<=last<=(idx+1)*5+2),
                  'Video bytes outside intended five-second delivery window')
    for i, d in enumerate(('upload','download')):
        digest=video[d+'_sha256']
        check(isinstance(digest,str) and len(digest)==64 and all(c in '0123456789abcdef' for c in digest)
              and video['origin_'+d+'_sha256']==digest and video[d+'_bytes']==sum(w[i] for w in expected),
              f'End-to-end {d} hash or total byte count mismatch')
    outer=video['outer_tcp']
    check(all(outer[k]==1 for k in ('syn','syn_ack','with_fin')) and outer['reset_before_fin']==0 and
          3597<=outer['syn_ack_to_first_fin_s']<=3610,'Outer video TCP lifetime invalid')
    check(0<=video['max_send_lateness_s']<=1.0,
          f"Video application pacing invalid (max lateness {video['max_send_lateness_s']:.3f}s)")
    rounds=traffic['rounds']
    check(len(rounds)==3,'Missing TCP rounds')
    for idx,(r,t) in enumerate(zip(rounds,WAVES),1):
        wire=r['outer_tcp']; timing=r['application_median_s']
        check(r['round']==idx and r['start_s']==t and abs(r['actual_start_s']-t)<=1.0 and
              all(r[k]==200 for k in ('connections','origin_verified','client_verified_eof')) and
              r['duration_s']==20 and r['offered_connections_per_s']==10 and r['hold_s']==0.32 and
              r['upload_bytes']==200*5120 and r['download_bytes']==200*8192 and
              19.4<=r['launch_span_s']<=20.4 and 0<=r['max_schedule_error_s']<=0.5 and
              0.3<=r['median_connection_lifetime_s']<6 and
              all(wire[k]==200 for k in ('syn','syn_ack','with_fin')) and
              wire['reset_before_fin']==0 and 0.20<=wire['median_syn_ack_to_first_fin_s']<=0.8 and
              0.3<=timing['first_byte']<=timing['last_byte']<=timing['eof']<6,
              f'Round {idx}: pacing, identity, payload, EOF or outer TCP integrity failed')


def profile_diffs(folder, dest, profiles, vm):
    """Render overlapping Go profile estimates and independent Darwin ledger deltas."""
    files={label:folder/f'video-{label}.pprof' for label in profiles}
    for path in files.values():
        check(path.is_file() and path.stat().st_size>0, 'Missing Go heap profile '+path.name)
    comparisons=[('cold','warm'),('cold','natural_end'),('warm','pre1'),('pre1','stream_end'),
                 ('pre1','natural_end'),('stream_end','natural_end'),
                 ('natural_end','after_gc'),('after_gc','after_return_pages')]
    comparisons.extend((f'pre{n}',f'mid{n}') for n in (1,2,3))
    last='cold'
    for label in profiles:
        if profiles[label]['crossed_labels'] or label.startswith('periodic'):
            comparisons.append((last,label))
            if profiles[label]['video_elapsed_s']>=profiles['pre1']['video_elapsed_s'] and last!='pre1':
                comparisons.append(('pre1',label))
        last=label
    ordered=list(dict.fromkeys(comparisons))
    vm_diffs={}
    for left,right in ordered:
        stem=f'{left}-to-{right}'
        vm_diffs[stem]=region_delta(vm[left],vm[right])
        for kind in ('inuse_space','alloc_space'):
            report=dest/f'video-heap-{stem}-{kind}.txt'
            run=subprocess.run(['go','tool','pprof','-top','-nodecount=40','-unit=bytes',
                                '-sample_index='+kind, '-base='+str(files[left]),str(files[right])],
                                text=True,capture_output=True,timeout=60)
            check(run.returncode==0 and ('Showing nodes accounting for' in run.stdout or 'Showing nodes accounting for' in run.stderr),
                  f'Cannot read {kind} profile delta {stem}: {run.stderr[:300]}')
            report.write_text(run.stdout)
    return {'darwin_vm_deltas': vm_diffs, 'compared_heap_profiles': [list(pair) for pair in ordered],
            'profile_sha256': {k:hashlib.sha256(p.read_bytes()).hexdigest() for k,p in files.items()}}


def write_report(folder, exit_status, peer, output_dir=None):
    """Analyze the CI capture or a downloaded artifact. Fails if evidence is incomplete."""
    folder=Path(folder)
    dest=Path(output_dir) if output_dir else folder
    dest.mkdir(parents=True,exist_ok=True)
    report={'qualified':False,'probe_exit_status':exit_status,'errors':[], 'peer':peer}
    try:
        lines=(folder/'native-tcp-utun.log').read_text(errors='replace').splitlines()
        def single(name):
            found=receipts(lines,name)
            check(len(found)==1,'Expected one '+name+' receipt')
            return found[0]
        rows=receipts(lines,'MACOS_VIDEO_CHURN_SAMPLE')
        (dest/'video-churn-samples.jsonl').write_text(''.join(json.dumps(r,separators=(',',':'))+'\n' for r in rows))
        check(exit_status==0 and peer['owned_peer_verified_acceptances']==601 and peer['peer_alive_at_probe_exit'] is True
              and peer['peer_post_response_uplink_grace_s']==0,'Serving core exit or exact peer count mismatch')
        cleanup=single('MACOS_NATIVE_TCP_ROUTE_CLEANUP'); exited=single('MACOS_NATIVE_TCP_HEV_EXIT')
        check(all(cleanup.get(k) is True for k in ('closed_owned_fd','test_route_restored','default_ipv4_restored'))
              and exited['result']==0 and exited['stop_requested'] is True,'Missing route or HEV cleanup')
        clock=single('MACOS_VIDEO_CHURN_CLOCK')
        check(clock['duration_s']==3600 and clock['scheduled_burst_s']==list(WAVES) and
              clock['start_unix_s']>0 and clock['start_uptime_s']>0,'Missing common replay clock')
        traffic=json.loads((folder/'video-traffic.json').read_text())
        profile_path=Path(__file__).resolve().parent/'fixtures'/'macos_video_field_profile.json'
        check(traffic['profile_sha256']==hashlib.sha256(profile_path.read_bytes()).hexdigest()
              =='352d6fd71983e9b5a50bd6857ca8c5d6e65e7b0f09172c3ad601d13a9ab8cf3e',
              'Video offered shape differs from the checked-in field profile')
        verify_traffic(traffic,json.loads(profile_path.read_text()))
        verify_samples(rows)
        check(clock['pid']==rows[0]['pid'],'Wrong monotonic clock owner')
        profiles=verify_profiles(receipts(lines,'MACOS_VIDEO_CHURN_PROFILE'),rows)
        vm=verify_vm(receipts(lines,'MACOS_TCP_CHURN_VM'),profiles,rows[0]['pid'])
        seen=verify_thresholds(profiles,rows)
        natural=verify_natural_coverage(rows,profiles)
        forced=[r for r in rows if r['phase']=='intervention']
        check([r['intervention'] for r in forced]==list(POST) and forced[0]['go']['gc_cycles']>natural[-1]['go']['gc_cycles']
              and min(r['video_elapsed_s'] for r in forced)>natural[-1]['video_elapsed_s']+4,
              'Missing separately recorded post-workload forced collection / page-return measurements')
        analysis=memory_interpretation(natural)
        analyses=profile_diffs(folder,dest,profiles,vm)
        report.update(process_resources=process_resources(natural),sample_count=len(rows),pid=rows[0]['pid'],clock=clock,profiles=profiles,
                      route_cleanup=cleanup,hev_exit=exited,natural_footprint=analysis,verified_threshold_snapshots=seen,
                      intervention_effects={'gc':window(natural[-1],forced[0]),'return_pages':window(forced[0],forced[1])},
                      **analyses)
        report['traffic']={**traffic,'video':{k:v for k,v in traffic['video'].items() if k!='windows'}}
        report['qualified']=True
    except (OSError,ValueError,TypeError,KeyError,IndexError,subprocess.TimeoutExpired) as error:
        report['errors'].append(str(error))
    (dest/'video-churn-summary.json').write_text(json.dumps(report,indent=2)+'\n')
    if not report['qualified']:
        raise SystemExit('Invalid hour replay evidence: '+'; '.join(report['errors']))
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--recheck',type=Path,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args()
    check(args.recheck.resolve()!=args.output_dir.resolve(),'Choose a separate output directory for recheck')
    peer=json.loads((args.recheck/'vision-peer.json').read_text())
    out=write_report(args.recheck,peer['probe_exit_status'],peer,args.output_dir)
    print(json.dumps({'qualified':out['qualified'],'samples':out['sample_count']}))
