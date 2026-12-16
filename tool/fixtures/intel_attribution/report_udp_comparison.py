"""Recheck and export paired hosted Mac observations, including failed trials."""
import argparse
import csv
import json
from pathlib import Path

from intel_history import require
from udp_drain_stats import counters
from udp_path import trace
from udp_spike import aligned_windows, intervals, records
from udp_video import (BATCH_KEYS, CHANNEL_KEYS, CHANNEL_MODES, GROUP_COMPARISONS, GROUP_KEYS,
                       BUDGET_KEYS, CREDIT_COMPARISONS, GUARD_KEYS, PRESSURE_COMPARISONS, SPILL_ARMS, guard_receipt,
                       QUEUE_WAIT_KEYS, READ8_KEYS, SPILL_KEYS, batch_counters, batch_receipt, channel_receipt,
                       group_counters, group_receipt, pressure_pair, read8_counters, read8_receipt,
                       scheduler_receipt, relief_receipt, spill_receipt, validate, wait_receipt)


def observe_channel(trial, frames, arm):
    """Keep fallback evidence without granting a pass to mixed transport."""
    try:
        extra = channel_receipt(frames, arm, trial['total'],
                                pressure=trial.get('group_comparison') in PRESSURE_COMPARISONS)
    except ValueError as exc:
        require(not trial['passed'] and str(exc) in trial['issues'] and 'channels' not in trial,
                'unrecorded channel failure')
        observed = frames[-4]['go']
        extra = {k:observed[k] for k in CHANNEL_KEYS}
        if 'queue_mode' in observed:
            extra['queue_mode'] = observed['queue_mode']
        extra['channel_verified'] = False
    else:
        require(extra == trial['channels'], 'channel counters')
        extra['channel_verified'] = True
    extra['first_error_sample_s'] = next((f['time']-frames[0]['time'] for f in frames[:-3]
                                          if f['go']['queue_errors']),None)
    extra['writes_outside_queue'] = extra['peer_writes']-extra['queue_heads']-extra['queue_queued']
    return extra


def observe_spill(trial, frames, arm, channel):
    """Keep the original outside-queue count and identify confirmed spills separately."""
    pressure = trial.get('group_comparison') in PRESSURE_COMPARISONS
    try:
        detail = spill_receipt(frames, arm, trial['total'],pressure=pressure)
    except ValueError as exc:
        require(not trial['passed'] and str(exc) in trial['issues'] and 'spill' not in trial,
                'unrecorded spill failure')
        detail = {k:frames[-1]['go'][k] for k in ('spill_enabled',)+SPILL_KEYS}
        verified = False
    else:
        require(detail == trial.get('spill') and trial['spill']['spill_enabled'] is detail['spill_enabled']
                and all(type(trial['spill'][k]) is int for k in SPILL_KEYS), 'spill receipt')
        verified = True
    if pressure:
        detail['pressure64_enabled'] = all(f['go'].get('pressure64_enabled') is True for f in frames)
    remaining = channel['writes_outside_queue'] - detail['spill_sent']
    if arm in SPILL_ARMS and trial['passed']:
        require(verified and channel['channel_verified'] and remaining==0, 'unaccounted native writes')
    return dict(detail, spill_verified=verified, writes_unaccounted=remaining,
                spill_rearmed=verified and channel['channel_verified'] and detail['spill_resumed']>0)


def observe_guard(trial, frames, arm):
    """Keep wait outcomes visible even if the bounded wait was never exercised."""
    try:
        detail = guard_receipt(frames,arm,trial['group_comparison'])
    except ValueError as exc:
        require(trial['passed'] is False and str(exc) in trial['issues'] and 'guard' not in trial,
                'unrecorded guard failure')
        detail = {k:frames[-1]['go'][k] for k in ('guard_enabled',)+GUARD_KEYS}
        verified = False
    else:
        require(detail==trial.get('guard') and trial['guard']['guard_enabled'] is detail['guard_enabled']
                and all(type(trial['guard'][k]) is int for k in GUARD_KEYS), 'guard receipt')
        verified = True
    if trial['group_comparison'] in CREDIT_COMPARISONS:
        g = frames[-1]['go']
        detail.update({k:g[k] for k in ('guard_credit','reader_stall','reader_ns','pressure64_enabled')})
        detail.update({k:g[k] for k in BUDGET_KEYS if k in g})
    return dict(detail,guard_verified=verified,guard_exercised=detail['guard_waits']>0)


def observe_group(trial, frames, arm, *, read8):
    """Keep raw counters for a proven short input. Never lower the delivery target."""
    total = trial['total']
    if 'group' in trial:
        group = group_receipt(frames,arm,total)
        require(group==trial['group'] and trial['group']['group_enabled'] is group['group_enabled'],
                'grouping receipt')
        if read8:
            reads = read8_receipt(frames,arm,total)
            require(reads==trial.get('read8') and trial['read8']['read8_enabled'] is reads['read8_enabled'],
                    'read8 receipt')
            group.update(reads)
        return group

    # A missing receipt is only expected when the independently recorded
    # dispatch deficit fits the receiver's actual loss. Include the setup
    # packet in mb_packets. Reject corrupt counters even in a red trial.
    issues = set(trial['issues'])
    require(trial['passed'] is False and 'dispatch' not in trial and
            {'inexact delivery','inconsistent UDP dispatch volume','unreconciled UDP grouping'} <= issues,
            'missing grouping failure')
    actual = batch_counters(frames,spill=arm in SPILL_ARMS)['mb_packets'] - 1
    require(0 <= total['received'] <= actual < total['sent'] and
            total['lost']==total['sent']-total['received'], 'unexplained dispatch deficit')
    group = group_counters(frames,arm)
    require(group['group_enabled'], 'unexpected grouping failure')
    group.update(group_verified=False, dispatch_missing=total['sent']-actual)
    if read8:
        reads = read8_counters(frames,arm)
        # Older read8 runs put both receipts inside one try, so a failed
        # group check prevented even the disabled control from being saved.
        legacy = (trial.get('group_comparison') in ('read8','read8-single')
                  and 'read8_checked' not in trial and 'read8' not in trial)
        if not legacy:
            require(trial.get('read8_checked') is True, 'missing read8 attempt')
            if reads['read8_enabled']:
                require('read8' not in trial and 'unreconciled UDP read8' in issues, 'missing read8 failure')
            else:
                require(reads==trial.get('read8') and trial['read8']['read8_enabled'] is False,
                        'missing read8 control')
        group.update(reads,read8_verified=not legacy and not reads['read8_enabled'])
    return group


def recheck_gate(trial, windows, arm):
    """Recompute the original paired thresholds even if the probe reported success."""
    delivery = 'channel' if arm in CHANNEL_MODES else 'native wait'
    failures = validate(windows, trial['total'], delivery=delivery)
    require(all(f in trial['issues'] for f in failures) and trial['passed'] is (not trial['issues']),
            'inconsistent original gate')


def paired_variants(trials):
    variants = {v['mode'].split('-')[1] for v in trials}
    require(variants in ({'control','channels'}, {'drain','wait'}, {'whole','sliced'}, {'channels','borrow'},
                         {'borrow','single'}, {'borrow','relief'}, {'relief','wake32'},
                         {'borrow','grouped'}, {'grouped','read8'}, {'read8','spill'}, {'spill','guard'}),
            'unexpected builds')
    if variants & {'relief','grouped','spill'}:
        if variants & {'grouped','spill'}:
            selected = trials[0].get('group_comparison')
            require(selected in GROUP_COMPARISONS and
                    all(t.get('group_comparison')==selected for t in trials), 'group comparison mismatch')
        else:
            selected = 'wake32' if 'wake32' in variants else trials[0]['relief']['policy']
        cases, expected = pressure_pair(selected)
        require([v['mode'] for v in trials] == [ip+'-'+arm for ip,_,arm in cases]
                and {v['relief']['policy'] for v in trials}=={expected} and
                len({v['relief']['parallelism'] for v in trials})==1, 'relief comparison mismatch')
    if 'single' in variants:
        require([v['mode'] for v in trials] == ['ipv6-borrow','ipv6-single','ipv4-single','ipv4-borrow'],
                'scheduler order')
    return variants


def extract(folder, run):
    arch = (folder/'runner.txt').read_text().splitlines()[0]
    require(arch in ('arm64','x86_64') and run.isdecimal(), 'runner')
    paths = trace(folder)
    controls = records((folder/'fanout-spike-control.log').read_text(), '')
    trials = json.loads((folder/'fanout-video.json').read_bytes())
    variants = paired_variants(trials)
    require(set(paths) == {f'ipv{v}-{arm}' for v in [4,6] for arm in variants}, 'pairing')
    totals, samples, idle = [], [], []
    for trial in trials:
        mode = trial['mode']
        _, arm = mode.split('-')
        identity = dict(run=run, arch=arch, mode=mode)
        if variants & {'grouped','spill'}:
            identity['group_comparison'] = trial['group_comparison']
        log = (folder/f'fanout-video-{mode}.log').read_text()
        frames = records(log, 'FV_SPIKE=')
        windows = records(log, 'FV_UDP_VIDEO_WINDOW=')
        total = trial['total']
        raw = list(intervals(frames, controls, total))
        aligned = list(aligned_windows(raw, windows, controls))
        require(len(raw)>45 and sum(r['work_samples'] for r in raw)>0, 'no independent control')
        recheck_gate(trial, windows, arm)
        peak = max(w['remaining_cpu_pct'] for w in windows)
        require(peak == trial['peak_cpu_pct'] and counters(log, True, total) == trial['reads'], 'worker mismatch')
        if arm in CHANNEL_MODES:
            extra = observe_channel(trial, frames, arm)
            if variants & {'relief','grouped','spill'}:
                from channel_latency import latency_report
                detail = relief_receipt(frames,arm,trial['relief']['policy'])
                latency = latency_report(frames)
                require(trial['latency']==latency, 'Go latency evidence')
                extra.update(latency)
                require(detail==trial['relief'], 'relief receipt')
                if detail['queue_timeouts'] or detail['queue_cancelled']:
                    require(not trial['passed'] and 'incomplete relief wait' in trial['issues'], 'missed wait')
                extra.update(detail)
            if variants & {'grouped','spill'}:
                extra.update(observe_group(trial,frames,arm,read8=bool(variants & {'read8','guard'})))
            if 'spill' in variants:
                extra.update(observe_spill(trial,frames,arm,extra))
            if 'guard' in variants:
                extra.update(observe_guard(trial,frames,arm))
            if 'single' in variants:
                actual = scheduler_receipt(frames, arm)
                require(trial['parallelism']==actual, 'scheduler receipt')
                extra['parallelism'] = actual
            if 'mb_packets' in frames[-1]['go']:
                try:
                    dispatcher = batch_receipt(frames,total,spill=arm in SPILL_ARMS)
                except ValueError as exc:
                    require(not trial['passed'] and str(exc) in trial['issues'], 'missing dispatch error')
                    extra.update({k:frames[-1]['go'][k] for k in BATCH_KEYS},dispatch_verified=False)
                else:
                    require(dispatcher == trial['dispatch'], 'dispatch counters')
                    extra.update(dispatcher,dispatch_verified=True)
        else:
            extra = wait_receipt(log, 'wait' if arm in ('whole','sliced') else arm)
            require(extra == trial['native_wait'], 'native wait counters')
        item = dict(identity, passed=trial['passed'], issues=' | '.join(trial['issues']),
                    sha256=trial['sha256'], peak_cpu_pct=peak, raw_ge50=sum(w['cpu_pct']>=50 for w in aligned))
        for key in ('seconds','sender_seconds','sent','received','lost','unsent','reordered','duplicates',
                    'bad_packets','mbit_s','remaining_cpu_pct','hev_cpu_pct','peak_rss_bytes','max_gap_ms',
                    'cpu_pct','origin_cpu_pct','client_cpu_pct',
                    'max_send_gap_ms','max_lag_ms','latency_p99_ms','latency_p100_ms'):
            item[key] = total[key]
        for key in ('udp_full_buffer_delta','full_xray_volume','matched_egress','capacity_verified'):
            item[key] = paths[mode][key]
        item.update(extra)
        totals.append(item)
        for window, source in zip(aligned, windows):
            sample = dict(identity, **window)
            for key in ('sent','received','duplicates','reordered','bad_packets','origin_cpu_pct',
                        'client_cpu_pct','max_send_gap_ms','max_lag_ms','max_wake_lag_ms','max_burst_ms'):
                sample[key] = source[key]
            if arm in CHANNEL_MODES:
                end, = [f for f in frames[:-3] if abs(f['time']-frames[0]['time']-window['end_s']) < 1e-6]
                sample.update({'go_'+k:end['go'][k] for k in CHANNEL_KEYS})
                if variants & {'relief','grouped','spill'}:
                    sample.update({'go_'+k:end['go'][k] for k in QUEUE_WAIT_KEYS})
                if variants & {'grouped','spill'}:
                    sample.update({'go_'+k:end['go'][k] for k in ('group_enabled',)+GROUP_KEYS})
                if variants & {'read8','guard'}:
                    sample.update({'go_'+k:end['go'][k] for k in ('read8_enabled',)+READ8_KEYS})
                if 'spill' in variants:
                    sample.update({'go_'+k:end['go'][k] for k in ('spill_enabled',)+SPILL_KEYS})
                    if trial['group_comparison'] in PRESSURE_COMPARISONS:
                        sample['go_pressure64_enabled'] = end['go'].get('pressure64_enabled')
                if 'guard' in variants:
                    sample.update({'go_'+k:end['go'][k] for k in ('guard_enabled',)+GUARD_KEYS})
                    if trial['group_comparison'] in CREDIT_COMPARISONS:
                        sample.update({'go_'+k:end['go'][k] for k in
                                       ('guard_credit','reader_stall','reader_ns','pressure64_enabled')})
                        sample.update({'go_'+k:end['go'][k] for k in BUDGET_KEYS if k in end['go']})
                if 'mb_packets' in end['go']:
                    sample.update({'go_'+k:end['go'][k] for k in BATCH_KEYS})
            samples.append(sample)
        for r in raw:
            if r['state']=='idle':
                idle.append(dict(identity, **r))
    return totals, samples, idle


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('out',type=Path)
    parser.add_argument('inputs',nargs='+',help='run:artifact_directory, once per architecture')
    args = parser.parse_args()
    outputs = [[],[],[]]
    for entry in args.inputs:
        run, folder = entry.split(':',1)
        for group, rows in zip(outputs, extract(Path(folder),run)):
            group.extend(rows)
    require(len({(r['run'],r['arch'],r['mode']) for r in outputs[0]})==len(outputs[0]), 'duplicate trial')
    args.out.mkdir(exist_ok=True,parents=True)
    for name, rows in zip(('trials','intervals','idle'),outputs):
        with (args.out/f'macos-{name}.csv').open('w',newline='') as f:
            writer = csv.DictWriter(f, list(dict.fromkeys(k for row in rows for k in row)),lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)
    if not all(r['passed'] for r in outputs[0]):
        raise SystemExit('Failed gates retained in the Mac export')


if __name__ == '__main__':
    main()
