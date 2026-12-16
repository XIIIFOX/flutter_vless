"""Measure one UDP downlink on the released libraries without a per-round handshake."""
import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from instrument import replace
from intel_history import require
from udp_fifo_cpu import fifo_cpu

SECONDS = 60
PPS = 4096
PAYLOAD = 1280
TARGET = PPS*PAYLOAD*8/1e6
SOAK_PROFILES = {f'credit-{kind}-{variant}{family}': (seconds, family)
                 for kind, seconds in [('pilot', 180), ('hour', 3600)]
                 for variant in ('', 'gather-', 'extended-', 'fifo-', 'fifo-reserve-')
                 for family in ('ipv4', 'ipv6')}


def generate(buffers=False):
    src = Path(__file__).resolve().parents[1]/'macos_embedded_udp_probe.swift'
    code = src.read_text()
    code = replace(code, r'        print("ORIGIN reply=\(sent)")', '')
    code = replace(code, 'sendto(fd, bytes.baseAddress, bytes.count, 0, $0, senderLength)',
                   'sendto(fd, bytes.baseAddress, bytes.count, MSG_DONTWAIT, $0, senderLength)')
    code = replace(code, '        bridge.start()', '''        let workerCPU = PacketBridgeProbe.ThreadCPU()
        bridge.start()''')
    code = replace(code, '            let code = runProbeWorker(bridge, config: configuration)',
                   '''            workerCPU.start()
            let code = runProbeWorker(bridge, config: configuration)
            workerCPU.stop()''')
    anchor = '@main\nprivate struct EmbeddedUDPProbe'
    video = Path(__file__).with_suffix('.swift').read_text()
    video += '\n#if FV_SPIKE\n' + Path(__file__).with_name('udp_spike.swift').read_text() + '\n#endif\n'
    diagnostics = ''
    if buffers:
        code = replace(code, 'private struct UDPSocket {', '''private struct UDPSocket {
    let peer: UDPAddress?
    let capacity: Int32''')
        code = replace(code, '        result.append(UDPSocket(local: UDPAddress(local)', '''        var capacity: Int32 = -1
        guard getsockopt(fd, SOL_SOCKET, SO_RCVBUF, &capacity, &length) == 0 else { continue }
        result.append(UDPSocket(peer: connected ? UDPAddress(remote) : nil, capacity: capacity, local: UDPAddress(local)''')
        code = replace(code, '        let configuration = """', '''        guard diagnose, let requested = Int32(env["FV_VIDEO_RCVBUF"] ?? ""),
              [0, 2097152].contains(requested) else { throw ProbeError("unexpected receive buffer") }
        let baseConfiguration = """''')
        code = replace(code, '        let stopped = DispatchSemaphore(value: 0)', r'''        let configuration = baseConfiguration + (requested > 0 ? "\n  udp-recv-buffer-size: \(requested)\n" : "")
        let stopped = DispatchSemaphore(value: 0)''')
        video += '\n'+Path(__file__).with_name('udp_buffer.swift').read_text()
        diagnostics = '''        videoCapacity(origin.fd, peerPort, reservation.port, requested)
        videoCounters("BEFORE", bridge: bridge)
        defer { videoCounters("AFTER", bridge: bridge) }
'''
    code = replace(code, anchor, video + '\n' + anchor)
    anchor = '        print("PASS embedded UDP mode='
    return replace(code, anchor, diagnostics + '''        try runVideo(flow: flow, source: source, target: target,
                     worker: workerCPU, sendReply: sendAgain)
''' + anchor)


def validate(rows, end, *, delivery=None, seconds=SECONDS, fifo=False):
    issues = []
    require(type(seconds) is int and seconds in (SECONDS, 180, 3600), 'unknown UDP duration')
    n = seconds*PPS
    require(len(rows) >= seconds//5 and [w['window'] for w in rows] == list(range(1,len(rows)+1)),
            'incomplete five-second coverage')
    if 'clock_groups' in end:
        require(end['clock_groups'] in (4,8,32) and 0 <= end['drain_ms'] and
                sum(r['control_packets'] for r in rows) == end['control_packets'], 'bad sender receipt')
        require(0 <= end['missing_ranges'] <= end['lost'] and 0 <= end['longest_missing'] <= end['lost']
                and ((end['lost'] == end['longest_missing'] == end['missing_ranges'] == 0
                      and end['first_missing'] == end['last_missing'] == -1)
                     or (0 <= end['first_missing'] <= end['last_missing'] < end['sent']
                         and end['longest_missing'] * end['missing_ranges'] >= end['lost'] > 0)),
                'bad missing packet receipt')
        if end['timed_out']:
            issues.append('origin timeout')
        if end['lost'] > 0 and end['drain_ms'] < 2000:
            issues.append('short drain')
    require(end['planned_seconds'] == seconds and end['planned_packets'] == n, 'wrong target')
    require(sum(end['sent_by_100ms']) == end['sent'] and end['sent'] + end['unsent'] == n and
            end['sent'] - end['received'] == end['lost'], 'unknown delivery balance')
    require(abs(sum(w['seconds'] for w in rows)-end['seconds']) < 1e-5, 'invalid time coverage')
    for k in ('cpu_pct','origin_cpu_pct','client_cpu_pct','remaining_cpu_pct','hev_cpu_pct'):
        require(abs(sum(w['seconds']*w[k] for w in rows)-end['seconds']*end[k]) < 1e-4, k+' sum')
    for key in ('sent','received','bad_packets','duplicates','reordered'):
        require(all(type(w[key]) is int and w[key]>=0 for w in rows+[end]) and
                end[key] == sum(w[key] for w in rows), 'inconsistent '+key)
    for i, w in enumerate(rows+[end],1):
        require(w['seconds'] > 0 and w['received']*PAYLOAD == w['bytes'] and
                0 < w['rss_bytes'] <= w['peak_rss_bytes'], 'invalid volume, duration or RSS')
        require(abs(w['remaining_cpu_pct'] + w['client_cpu_pct'] + w['origin_cpu_pct'] -
                    w['cpu_pct']) < 1e-5, 'CPU arithmetic')
        require(abs(w['mbit_s']*w['seconds'] - w['bytes']*8/1e6) < 1e-5 and
                abs(w['offered_mbit_s']*w['seconds'] - w['sent']*PAYLOAD*8/1e6) < 1e-5,
                'speed mismatch')
        if not 0 <= w['remaining_cpu_pct'] < (300 if fifo else 50):
            issues.append(f'CPU limit in {i}' if w is not end else 'mean CPU limit')
        if not 0 <= w['max_gap_ms'] < 1000:
            issues.append(f'gap in {i}' if w is not end else 'phase gap')
    if fifo:
        _, failures = fifo_cpu(((r['seconds'], r['remaining_cpu_pct']) for r in rows), 5, seconds)
        issues.extend(failures)
    if not (end['sent'] == end['received'] == n and end['passed'] is True
            and end['lost'] == end['bad_packets'] == end['duplicates'] == end['reordered'] == 0):
        issues.append('inexact delivery')
    if end['sender_seconds'] <= 0 or abs(end['sent']*PAYLOAD*8/1e6/end['sender_seconds']-TARGET)>TARGET*.01:
        issues.append('origin send rate')
    require(delivery in (None,'channel','native wait'), 'unknown delivery target')
    # Older failed trials may only carry the generic rate failure. The
    # narrower paired floor still applies when the generic tolerance passes.
    if any(abs(end[k]-TARGET)>TARGET*.01 for k in ('offered_mbit_s','mbit_s')):
        issues.append('phase rate')
    elif delivery is not None and end['mbit_s'] < 41.93:
        issues.append(delivery+' delivery target')
    return issues


def valid_roles(roles, channels=False):
    # The channel owns a dup of the connected relay. Both descriptors must
    # name the HEV client. An ordinary unconnected relay has only one fd.
    count = 2 if channels else 1
    return len(roles)==1 and roles[0] in (f'1,1,{count},true,true', f'1,1,{count},false,true')


def buffer_path(log, requested, *, verify_capacity=True, channels=False):
    def fields(tag):
        return [s[len(tag)+1:] for s in log.splitlines() if s.startswith(tag+'=')]
    def numbers(tag):
        line, = fields(tag)
        return tuple(map(int,line.split(',')))
    outbound, request, granted = numbers('FV_UDP_PEER')
    require(request==requested, 'unexpected requested capacity')
    roles = fields('FV_UDP_ROLES')
    if roles and verify_capacity:
        require(valid_roles(roles,channels), 'ambiguous UDP roles')
    if verify_capacity:
        require(outbound>0 and granted==(requested or 524288), 'buffer mismatch')
    start = numbers('FV_UDP_PATH_BEFORE')
    end = numbers('FV_UDP_PATH_AFTER')
    require(len(start)==len(end)==3 and all(b>=a for a,b in zip(start,end)), 'path counters')
    def stats(phase):
        pairs = [s.rsplit('>>>',1) for s in fields('FV_UDP_XRAY_'+phase)]
        return {k:int(v) for k,v in pairs}
    prior, last = stats('BEFORE'),stats('AFTER')
    required = {'outbound>>>loopback>>>traffic>>>downlink','inbound>>>hev>>>traffic>>>downlink'}
    require(required <= prior.keys() and required <= last.keys() and
            all(v>=prior.get(k,0) for k,v in last.items()), 'missing or reversed Xray counters')
    return dict(xray_rcvbuf=outbound, requested=requested, hev_rcvbuf=granted,
                hev_packets=end[0]-start[0], hev_bytes=end[1]-start[1], bridge_packets=end[2]-start[2],
                xray={k:v-prior.get(k,0) for k,v in last.items()})


def wait_receipt(log, binary):
    values, = [line.split('=', 1)[1] for line in log.splitlines() if line.startswith('FV_HEV_NATIVE_WAIT=')]
    enabled, eligible, direct, failures = map(int, values.split(','))
    require(binary in ('drain', 'wait') and enabled == int(binary == 'wait'), 'wrong HEV wait build')
    require(failures == 0 and ((enabled and 0 < direct <= eligible) or
            (not enabled and eligible == direct == 0)), 'incomplete native wait evidence')
    return dict(enabled=bool(enabled), eligible=eligible, direct=direct, watch_errors=failures)


BATCH_KEYS = ('mb_empty','mb_one','mb_two_three','mb_four_seven','mb_eight_plus',
              'mb_packets','mb_chunks8','mb_max','queue_overflow')


def batch_counters(samples, *, spill=False):
    """Check atomic fields individually in motion and reconcile their final idle values."""
    require(len(samples)>=5 and samples[-1]['state']=='idle', 'batch sampling')
    previous = dict.fromkeys(BATCH_KEYS,0)
    for sample in samples:
        current = {k:sample['go'][k] for k in BATCH_KEYS}
        require(all(type(v) is int and v>=previous[k] for k,v in current.items()), 'invalid batch counter')
        previous = current
    _,one,two,four,eight,packets,chunks,peak,overflow = current.values()
    batches = one+two+four+eight
    require(0<peak<=packets and
            batches<=chunks<=packets<=8*chunks and
            one+2*two+4*four+8*eight<=packets<=one+3*two+7*four+peak*eight and
            (peak>=8)==(eight>0) and (peak>=4)==(four+eight>0) and (peak>=2)==(two+four+eight>0),
            'inconsistent UDP dispatch volume')
    last = samples[-1]['go']
    if spill:
        require(last.get('spill_enabled') is True and overflow==last.get('spill_started'),
                'unexplained spill overflow')
    else:
        require(overflow<=last['queue_errors'], 'unexplained overflow')
    return current


def batch_receipt(samples, total, *, spill=False):
    current = batch_counters(samples,spill=spill)
    require(current['mb_packets']==total['sent']+1, 'inconsistent UDP dispatch volume')
    return current


CHANNEL_MODES = {'control':0, 'channels':1, 'borrow':2, 'single':2, 'relief':3, 'wake32':4,
                 'grouped':2, 'read8':2, 'spill':2, 'guard':2}
CHANNEL_KEYS = ('peer_attempts','peer_success','peer_writes','queue_heads','queue_queued','queue_popped',
                'queue_errors','queue_empty','queue_stale','queue_active','queue_peak','queue_disposed')


def check_pressure(samples, arm, pressure):
    """Historical builds omit the flag. Both pressure arms must attest every sample."""
    require(not pressure or arm in READ8_ARMS, 'unexpected pressure arm')
    if arm=='guard' and not pressure:
        require(all(f['go'].get('guard_credit') is True for f in samples), 'guard without pressure')
    for frame in samples:
        g = frame['go']
        require(g.get('pressure64_enabled',False) is pressure, 'wrong queue pressure')
        if pressure:
            require(type(g.get('queue_peak')) is int and 0<=g['queue_peak']<=64, 'pressure queue limit')
    if pressure and samples[-1]['go']['queue_overflow']:
        require(samples[-1]['go']['queue_peak']==64, 'pressure overflow below limit')


def channel_receipt(samples, binary, total, *, check_mode=False, pressure=False):
    """Check the selected path through the entire transfer, including its initial proof."""
    require(binary in CHANNEL_MODES and len(samples)>=5 and
            samples[0]['state']=='start' and samples[-4]['state']=='end', 'missing channel samples')
    check_pressure(samples,binary,pressure)
    check_mode = check_mode or CHANNEL_MODES[binary]>=2 or any('queue_mode' in s['go'] for s in samples[:-3])
    before = None
    for sample in samples[:-3]:
        m = {k:sample['go'][k] for k in CHANNEL_KEYS}
        if check_mode:
            require(type(sample['go'].get('queue_mode')) is int and
                    sample['go']['queue_mode']==CHANNEL_MODES[binary], 'wrong queue mode')
        require(all(type(v) is int and v>=0 and (before is None or before[k]<=v)
                    for k,v in m.items()), 'invalid channel telemetry')
        if binary=='control':
            require(not any(m.values()), 'non-native control')
        else:
            require(m['peer_attempts']==m['peer_success']==m['queue_active']==1 and
                    m['queue_errors']==m['queue_stale']==m['queue_disposed']==0,
                    'inactive or invalid channel')
        before = m
    if binary!='control':
        # A reversible spill is separately confirmed by HEV. Never credit
        # overflow on the control path or infer delivery from a full queue.
        spilled = spill_counters(samples,binary,total,pressure=pressure)['spill_sent'] if binary in SPILL_ARMS else 0
        require(m['peer_writes']==m['queue_heads']+m['queue_queued']+spilled==total['sent']+1 and
                m['queue_queued']==m['queue_popped']>0 and m['queue_empty']>0 and
                m['queue_heads']>0 and 0<m['queue_peak']<=(256 if CHANNEL_MODES[binary]>=2 else 128),
                'unreconciled channel')
    if binary not in SPILL_ARMS:
        require(all(s['go'].get('spill_enabled', False) is False and
                    all(s['go'].get(k,0)==0 for k in SPILL_KEYS) for s in samples), 'unexpected socket spill')
    if binary!='guard':
        require(all(s['go'].get('guard_enabled',False) is False and
                    all(s['go'].get(k,0)==0 for k in GUARD_KEYS) for s in samples), 'unexpected spill guard')
    if check_mode:
        m['queue_mode'] = CHANNEL_MODES[binary]
    return m


QUEUE_WAIT_KEYS = ('queue_waits','queue_resumed','queue_timeouts','queue_cancelled',
                   'queue_wait_ns','queue_wait_max_ns','queue_expired','queue_retries')
GROUP_KEYS = ('group_calls','group_packets','group_offered','group_scalar')
READ8_KEYS = ('read8_calls','read8_packets','read8_multi','read8_errors')
SPILL_KEYS = ('spill_started','spill_sent','spill_seen','spill_resumed','spill_pending','spill_peak')
GUARD_KEYS = ('guard_waits','guard_resumed','guard_expired','guard_cancelled','guard_ns','guard_max_ns')
SPILL_ARMS = ('spill','guard')
READ8_ARMS = ('read8',) + SPILL_ARMS
GROUP_ARMS = ('grouped',) + READ8_ARMS
CREDIT_COMPARISONS = ('spill-credit','spill-credit-single','spill-credit-buffer')
PRESSURE_COMPARISONS = ('spill-pressure','spill-guard','spill-credit','spill-credit-buffer')
SPILL_COMPARISONS = ('spill-single','spill-credit-single') + PRESSURE_COMPARISONS
READ8_COMPARISONS = ('read8','read8-single') + SPILL_COMPARISONS
GROUP_COMPARISONS = ('grouped','grouped-single') + READ8_COMPARISONS


def mode2_counters(samples, switch, enabled, keys):
    """Reconcile the independent atomic counters only after the last idle sample."""
    require(len(samples)>=5 and samples[0]['state']=='start' and samples[-4]['state']=='end'
            and all(s['state']=='idle' for s in samples[-3:]), 'incomplete '+switch+' samples')
    previous = dict.fromkeys(keys,0)
    for sample in samples:
        g = sample['go']
        require(g.get(switch) is enabled and type(g.get('queue_mode')) is int
                and g['queue_mode']==2, 'wrong '+switch+' mode')
        current = {k:g.get(k) for k in keys}
        require(all(type(v) is int and v>=previous[k] for k,v in current.items()),
                'invalid '+switch+' counter')
        previous = current
    require(enabled or not any(current.values()), 'nonzero '+switch+' control')
    return current


def group_counters(samples, arm):
    require(arm=='borrow' or arm in GROUP_ARMS, 'unexpected group arm')
    enabled = arm in GROUP_ARMS
    current = mode2_counters(samples,'group_enabled',enabled,GROUP_KEYS)
    calls,packets,offered,scalar = current.values()
    if enabled:
        g = samples[-1]['go']
        require(0 < packets <= offered <= g['mb_packets']-g['mb_one']
                and 2*calls <= offered <= 8*calls and calls <= g['mb_chunks8']-g['mb_one']
                and packets+scalar == g['mb_packets'],
                'unreconciled UDP grouping')
    return dict(group_enabled=enabled, **current)


def group_receipt(samples, arm, total):
    counters = group_counters(samples,arm)
    require(not counters['group_enabled'] or samples[-1]['go']['mb_packets']==total['sent']+1,
            'unreconciled UDP grouping')
    return counters


def read8_counters(samples, arm):
    """Count the setup reply and allow one outstanding read at the idle boundary."""
    require(arm in GROUP_ARMS, 'unexpected read8 arm')
    enabled = arm in READ8_ARMS
    current = mode2_counters(samples,'read8_enabled',enabled,READ8_KEYS)
    calls,packets,multi,errors = current.values()
    if enabled:
        # Each completed read has at least one packet, each multi has one to seven extra.
        # The single association may still be blocked in its last read.
        require(0 < multi <= calls and calls+multi-1 <= packets <= calls+7*multi
                and 2*multi <= packets <= 8*calls and errors==0
                and packets == samples[-1]['go']['mb_packets'],
                'unreconciled UDP read8')
    return dict(read8_enabled=enabled, **current)


def read8_receipt(samples, arm, total):
    counters = read8_counters(samples,arm)
    require(not counters['read8_enabled'] or counters['read8_packets']==total['sent']+1,
            'unreconciled UDP read8')
    return counters


def spill_counters(samples, arm, total, *, pressure=False):
    """Distinguish confirmed socket delivery from a permanent channel fallback."""
    require(arm in READ8_ARMS, 'unexpected spill arm')
    enabled = arm in SPILL_ARMS
    # Pending can rise and fall. The remaining fields are cumulative.
    mode2_counters(samples,'spill_enabled',enabled,tuple(k for k in SPILL_KEYS if k!='spill_pending'))
    check_pressure(samples,arm,pressure)
    for frame in samples:
        g = frame['go']
        require(g.get('group_enabled') is True and g.get('read8_enabled') is True
                and type(g.get('gomaxprocs')) is int and g['gomaxprocs']==1,
                'wrong spill policy')
        # The six spill counters share a lock. Queue and Go counters are
        # separate reads, so reconcile those only after drain.
        started,sent,seen,resumed,pending,peak = (g.get(k) for k in SPILL_KEYS)
        require(type(pending) is int and 0<=pending==sent-seen<=peak<=sent and
                resumed<=started<=resumed+1 and (enabled or not pending),
                'inconsistent spill snapshot')
    require(not any(samples[0]['go'][k] for k in SPILL_KEYS), 'spill before measured transfer')
    if enabled:
        require(all(s['go']['queue_errors']==0 for s in samples)
                and g['queue_overflow']==started==resumed
                and pending==0 and sent==seen
                and ((started==sent==peak==0) or
                     (0<started<=sent and 0<peak<=sent-started+1 and g['queue_peak']==(64 if pressure else 256)))
                and g['peer_writes']==g['queue_heads']+g['queue_queued']+sent==total['sent']+1
                and g['queue_popped']==g['queue_queued'],
                'unreconciled UDP spill')
    return {k:g[k] for k in ('spill_enabled',)+SPILL_KEYS}


def spill_receipt(samples, arm, total, *, pressure=False):
    # Exercise is a separate requirement. A clean transfer without a spill
    # remains a valid channel measurement, but cannot prove recovery.
    counters = spill_counters(samples,arm,total,pressure=pressure)
    if pressure and arm in SPILL_ARMS:
        require(counters['spill_resumed']>0, 'spill pressure not exercised')
    return counters


BUDGET_KEYS = ('read8_buffer','read8_sockets','read8_before','read8_after','read8_failures')


def budget_receipt(samples, enlarge):
    """Keep earlier uninstrumented controls readable. Reject a partial receipt."""
    if not enlarge and not any(k in f['go'] for f in samples for k in BUDGET_KEYS):
        return {}
    first = {k:samples[0]['go'].get(k) for k in BUDGET_KEYS}
    for frame in samples:
        g = frame['go']
        require(g.get('read8_buffer') is enlarge and
                all(type(g.get(k)) is int and g[k]==first[k] for k in BUDGET_KEYS[1:]) and
                g['read8_sockets']==1 and g['read8_failures']==0 and g['read8_before']>0 and
                g['read8_after']==(max(g['read8_before'],1<<20) if enlarge else g['read8_before']),
                'unexpected UDP origin receive budget')
    return first


def guard_receipt(samples, arm, comparison='spill-guard', *, fifo=False, reserve=False):
    """Verify the bounded spill wait separately from delivery and HEV rearm."""
    capacity = 4096 if reserve else 1024
    require(not reserve or fifo, 'reserve requires FIFO')
    require(arm in SPILL_ARMS, 'unexpected guard arm')
    enabled = arm=='guard'
    current = mode2_counters(samples,'guard_enabled',enabled,GUARD_KEYS)
    require(comparison in ('spill-guard',)+CREDIT_COMPARISONS, 'unknown spill guard')
    check_pressure(samples,arm,comparison in PRESSURE_COMPARISONS)
    credit = comparison in CREDIT_COMPARISONS
    requested = (60000000,85000000,115000000)
    previous = [0,0,0]
    require(not any(samples[0]['go'][k] for k in GUARD_KEYS), 'guard before measured transfer')
    for index,frame in enumerate(samples):
        g = frame['go']
        require(g.get('fifo_enabled', False) is fifo, 'wrong FIFO mode')
        if fifo:
            require(enabled and credit and
                    all(type(g.get(k)) is int and g[k] == 0 for k in ('fifo_rejected', 'fifo_disposed'))
                    and type(g.get('fifo_used')) is int and 0 <= g['fifo_used'] <= capacity
                    and (not g['fifo_used'] or (index and frame['state'] != 'idle')),
                    'invalid FIFO delivery or occupancy')
        require(g.get('guard_credit',False) is (enabled and credit) and
                g.get('reader_stall',False) is credit, 'wrong reader policy')
        delays = g.get('reader_ns',None if credit else [0,0,0])
        require(type(delays) is list and len(delays)==3 and
                all(type(t) is int and (not old or old==t) and
                    (t==0 or (credit and index>0 and minimum<=t<1000000000))
                    for t,old,minimum in zip(delays,previous,requested)) and
                all(not t or i==0 or delays[i-1] for i,t in enumerate(delays)),
                'invalid reader pauses')
        previous = delays
        require(all(g.get(k) is True for k in ('group_enabled','read8_enabled','spill_enabled'))
                and type(g.get('gomaxprocs')) is int and g['gomaxprocs']==1, 'wrong guard policy')
        # A snapshot can include one outstanding wait on the sole association.
        waits,resumed,expired,cancelled,elapsed,longest = (g[k] for k in GUARD_KEYS)
        done = resumed+expired+cancelled
        require(done<=waits<=done+1 and
                ((done==elapsed==longest==0) or 0<longest<=elapsed<=done*longest),
                'inconsistent guard snapshot')
    if credit:
        require(all(previous), 'missing reader pause')
        current.update(guard_credit=enabled,reader_stall=True,reader_ns=previous)
        current.update(budget_receipt(samples,comparison=='spill-credit-buffer'))
    require(waits==resumed and not expired and not cancelled, 'incomplete spill guard')
    if fifo:
        require(g['spill_started'] > 0 and 0 < g['spill_peak'] <= capacity and
                (not waits or g['spill_peak'] == capacity) and waits <= g['spill_sent']
                and g['fifo_used'] == 0, 'unreconciled FIFO overflow')
        current.update(fifo_enabled=True, fifo_peak=g['spill_peak'])
    elif enabled:
        require(waits>0, 'spill guard not exercised')
        # Do not impose a time cap on the observed duration: a preemption
        # can delay a resumed sender beyond the requested wait deadline.
        require(g['spill_peak']==128 and waits<=g['spill_sent'], 'unreconciled spill guard')
    return dict(guard_enabled=enabled, **current)


def relief_receipt(samples, arm, policy):
    """Check all counters at rest after the final packet, never infer waits from queue occupancy."""
    require(arm in ('borrow','relief','wake32')+GROUP_ARMS and policy in ('default','single'), 'unknown queue comparison')
    require(len(samples)>=5 and samples[0]['state']=='start' and samples[-4]['state']=='end'
            and all(s['state']=='idle' for s in samples[-3:]), 'incomplete relief samples')
    actual = samples[0]['go']['gomaxprocs']
    require(type(actual) is int and (actual==1 if policy=='single' else actual>1),
            'wrong relief parallelism')
    prev = dict.fromkeys(QUEUE_WAIT_KEYS,0)
    for s in samples:
        g = s['go']
        require(g['queue_mode']==CHANNEL_MODES[arm] and g['gomaxprocs']==actual and
                g['gogc']==100 and g['memory_limit_bytes']==201326592, 'relief policy changed')
        now = {k:g[k] for k in QUEUE_WAIT_KEYS}
        require(all(type(v) is int and v>=prev[k] for k,v in now.items()), 'invalid relief counter')
        prev = now
    waits, resumed, timeouts, cancelled, elapsed, longest, expired, retries = now.values()
    require(waits==resumed+timeouts+cancelled and timeouts<=expired<=waits<=retries and
            (not retries or (arm in ('relief','wake32') and samples[-1]['go']['queue_peak']==256)) and
            ((waits==0 and elapsed==longest==0) or 0<longest<=elapsed<=waits*longest),
            'unreconciled relief counters')
    return dict(now,parallelism=actual,policy=policy)


def scheduler_receipt(samples, arm):
    """Confirm effective parallelism, including the idle samples, independently of queue success."""
    require(arm in ('borrow','single') and len(samples)>=5 and
            samples[0]['state']=='start' and samples[-4]['state']=='end' and
            all(s['state']=='idle' for s in samples[-3:]), 'missing scheduler samples')
    actual = samples[0]['go']['gomaxprocs']
    require(type(actual) is int and (actual==1 if arm=='single' else actual>1),
            'wrong effective parallelism')
    for s in samples:
        g = s['go']
        require(g['gomaxprocs']==actual and g['gogc']==100 and
                g['memory_limit_bytes']==201326592 and g['queue_mode']==2,
                'Go or queue policy changed')
    return actual


def pressure_pair(selected):
    require(selected in ('default','single','wake32')+GROUP_COMPARISONS, 'unknown queue comparison')
    if selected in ('spill-guard',)+CREDIT_COMPARISONS:
        a,b = SPILL_ARMS
    elif selected in SPILL_COMPARISONS:
        a,b = 'read8','spill'
    elif selected in READ8_COMPARISONS:
        a,b = 'grouped','read8'
    elif selected in GROUP_COMPARISONS:
        a,b = 'borrow','grouped'
    else:
        a,b = ('relief','wake32') if selected=='wake32' else ('borrow','relief')
    procs = 'single' if selected in PRESSURE_COMPARISONS or selected=='single' or selected.endswith('-single') else 'default'
    return [('ipv6',0,a),('ipv6',0,b),('ipv4',0,b),('ipv4',0,a)], procs


def channel_environment(env, arm, policy, *, pressure=False, credit=False):
    """Never let an inherited experimental switch turn a control into a candidate."""
    env['FV_MAC_CHANNELS'] = str(CHANNEL_MODES[arm]) if arm else '0'
    env.pop('FV_MAC_GROUP',None)
    env.pop('FV_MAC_READ8',None)
    env.pop('FV_MAC_GATHER',None)
    env.pop('FV_MAC_READ8_BUFFER', None)
    env.pop('FV_MAC_SPILL',None)
    env.pop('FV_MAC_SPILL_GUARD',None)
    env.pop('FV_MAC_SPILL_FIFO',None)
    env.pop('FV_MAC_PRESSURE64',None)
    env.pop('FV_MAC_CREDIT',None)
    env.pop('FV_MAC_READER_STALL',None)
    if credit:
        require(arm in SPILL_ARMS and policy=='single', 'invalid reader profile')
        env['FV_MAC_READER_STALL'] = '1'
        if arm=='guard':
            env['FV_MAC_CREDIT'] = '1'
    if pressure:
        require(arm in READ8_ARMS and policy=='single', 'invalid pressure profile')
        env['FV_MAC_PRESSURE64'] = '1'
    if arm in GROUP_ARMS:
        env['FV_MAC_GROUP'] = '1'
    if arm in READ8_ARMS:
        env['FV_MAC_READ8'] = '1'
    if arm in SPILL_ARMS:
        env['FV_MAC_SPILL'] = '1'
    if arm=='guard':
        require(pressure or credit, 'guard without pressure')
        env['FV_MAC_SPILL_GUARD'] = '1'
    if policy!='disabled':
        env.pop('GOMAXPROCS',None)
        if arm=='single' or policy=='single':
            env['GOMAXPROCS'] = '1'


def measure(folder, run, buffers=False, drain=False, recovery=False):
    if run:
        require(os.getenv('GITHUB_JOB') == 'macos-released-default' and
                os.getenv('RUNNER_ENVIRONMENT') == 'github-hosted' and
                os.getenv('GITHUB_REF') == 'refs/heads/fr/macos-connected-progress-cpu',
                'requires an isolated runner')
    results, rows = [], []
    native_wait = os.getenv('FV_UDP_NATIVE_WAIT') == 'true'
    channels = os.getenv('FV_UDP_CHANNELS') == 'true'
    if channels:
        require(drain and recovery and not buffers and not native_wait, 'channels require bounded recovery')
        cases = [('ipv4',0,'control'),('ipv4',0,'channels'),('ipv6',0,'channels'),('ipv6',0,'control')]
    elif native_wait:
        require(drain and recovery and not buffers, 'native wait requires bounded recovery')
        cases = [('ipv4',0,'drain'),('ipv4',0,'wait'),('ipv6',0,'wait'),('ipv6',0,'drain')]
    elif drain:
        cases = [('ipv4',0,'plain'),('ipv4',0,'drain'),('ipv6',0,'drain'),('ipv6',0,'plain')]
    elif buffers:
        cases = [('ipv4',0,'cost'),('ipv4',2097152,'cost'),('ipv6',2097152,'cost'),('ipv6',0,'cost')]
    else:
        cases = [('ipv4',None,'cost'),('ipv6',None,'cost')]
    tracing = os.getenv('FV_SENDER_TRACE') == 'true'
    if tracing:
        require(channels or native_wait, 'trace requires a paired recovery comparison')
        cases.reverse()
    slices = os.getenv('FV_SENDER_SLICES') == 'true'
    if slices and channels:
        require(tracing, 'paired channel limits require sender trace')
        cases = [('ipv6',0,'channels'),('ipv6',0,'borrow'),('ipv4',0,'borrow'),('ipv4',0,'channels')]
    elif slices:
        require(native_wait and tracing, 'sender comparison requires traced HEV wait')
        cases = [('ipv6',0,'whole'),('ipv6',0,'sliced'),('ipv4',0,'sliced'),('ipv4',0,'whole')]
    scheduling = os.getenv('FV_CHANNEL_PROCS') == 'true'
    if scheduling:
        require(channels and slices and tracing, 'scheduler comparison requires traced channel slices')
        cases = [('ipv6',0,'borrow'),('ipv6',0,'single'),('ipv4',0,'single'),('ipv4',0,'borrow')]
    relief = os.getenv('FV_QUEUE_RELIEF') or 'disabled'
    soak = relief if relief in SOAK_PROFILES else None
    seconds = SECONDS
    grouping = relief if relief in GROUP_COMPARISONS else None
    pressure = grouping in PRESSURE_COMPARISONS
    if relief!='disabled':
        require(channels and slices and tracing and not scheduling,
                'relief comparison requires exactly one scheduling policy')
        if soak:
            seconds, family = SOAK_PROFILES[soak]
            grouping, relief = 'spill-credit-single', 'single'
            cases = [(family, 0, 'guard')]
        else:
            cases, relief = pressure_pair(relief)
    for mode, capacity, arm in cases:
        binary = ('channels' if channels else 'wait') if slices else arm
        bound = '3972' if mode=='ipv4' else '3952'
        name = f'{mode}-{arm}' if drain else f'{mode}-{capacity}' if buffers else mode
        path = folder / f'fanout-video-{name}.log'
        if run:
            env = dict(os.environ, FV_UDP_DESKTOP='1', FV_VIDEO_SECONDS=str(seconds))
            env['FV_SENDER_SLICED'] = '1' if arm=='sliced' or (slices and channels) else '0'
            if soak:
                env.pop('FV_SENDER_TRACE_FILE', None)
            elif tracing:
                env['FV_SENDER_TRACE_FILE'] = str((folder/f'fanout-sender-{name}.csv').resolve())
            channel_environment(env, arm if channels else None, 'default' if scheduling else relief,
                                pressure=pressure,credit=grouping in CREDIT_COMPARISONS)
            if grouping=='spill-credit-buffer':
                env['FV_MAC_READ8_BUFFER'] = '1'
            if soak and '-gather-' in soak:
                env['FV_MAC_GATHER'] = '1'
            env.pop('FV_MAC_CREDIT_EXTENDED', None)
            if soak and '-extended-' in soak:
                env['FV_MAC_CREDIT_EXTENDED'] = '1'
            if soak and '-fifo-' in soak:
                env['FV_MAC_SPILL_FIFO'] = 'reserve' if '-fifo-reserve-' in soak else '1'
            if buffers or drain:
                env.update(FV_UDP_DIAGNOSE='1',FV_VIDEO_RCVBUF=str(capacity))
            def udp_stats(stage):
                with (folder / f'fanout-video-{name}-{stage}.txt').open('x') as out:
                    subprocess.run(['/usr/sbin/netstat','-s','-p','udp'],stdout=out,stderr=subprocess.STDOUT,
                                   check=True,timeout=10)
            udp_stats('before')
            with path.open('x') as out:
                status = subprocess.run([sys.executable,'tool/run_apple_runtime_probe.py','--timeout',
                    str(seconds+90),'--',folder/binary,mode,bound,bound],
                    env=env,stdout=out,stderr=subprocess.STDOUT).returncode
            path.with_suffix('.txt').write_text(str(status)+'\n')
            udp_stats('after')
        item = dict(mode=name, issues=[])
        if soak:
            item['soak'] = soak
        try:
            item['status'] = int(path.with_suffix('.txt').read_text())
            log = path.read_text()
            item['sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
            def extract(tag):
                return [json.loads(v.split('=',1)[1]) for v in log.splitlines() if v.startswith(tag+'=')]
            windows, totals = extract('FV_UDP_VIDEO_WINDOW'),extract('FV_UDP_VIDEO')
            json.dumps([windows,totals],allow_nan=False)
            rows.extend(dict(r,mode=name) for r in windows)
            if (item['status'] != 0 or f'PASS embedded UDP mode={mode}' not in log or
                f'CORE=26.11.9 MODE={mode} MTU=4000 REQUEST={bound} REPLY={bound}' not in log or
                'UDP_POLICY=gogc=100 gomemlimit_bytes=201326592' not in log):
                item['issues'].append('probe or policy failure')
            total, = totals
            item['total'] = total
            delivery = 'channel' if channels else 'native wait' if native_wait else None
            item['issues'].extend(validate(windows,total,delivery=delivery,seconds=seconds,
                                           fifo=bool(soak and '-fifo-' in soak)))
            item['peak_cpu_pct'] = max(r['remaining_cpu_pct'] for r in windows)
            if drain:
                from udp_drain_stats import counters
                item['reads'] = counters(log, binary in ('drain','wait','control','channels'),total)
                if channels:
                    frames = extract('FV_SPIKE')
                    if relief!='disabled':
                        try:
                            from channel_latency import latency_report
                            item['relief'] = relief_receipt(frames,arm,relief)
                            item['latency'] = latency_report(frames)
                            if item['relief']['queue_timeouts'] or item['relief']['queue_cancelled']:
                                item['issues'].append('incomplete relief wait')
                        except (ValueError, KeyError) as exc:
                            item['issues'].append(str(exc))
                    if grouping:
                        item['group_comparison'] = grouping
                        try:
                            item['group'] = group_receipt(frames,arm,total)
                        except (ValueError, KeyError) as exc:
                            item['issues'].append(str(exc))
                        if grouping in READ8_COMPARISONS:
                            if 'group' not in item:
                                item['read8_checked'] = True
                            try:
                                item['read8'] = read8_receipt(frames,arm,total)
                            except (ValueError, KeyError) as exc:
                                item['issues'].append(str(exc))
                        if grouping in SPILL_COMPARISONS:
                            try:
                                item['spill'] = spill_receipt(frames,arm,total,pressure=pressure)
                            except (ValueError, KeyError) as exc:
                                item['issues'].append(str(exc))
                        if grouping in ('spill-guard',)+CREDIT_COMPARISONS:
                            try:
                                item['guard'] = guard_receipt(frames,arm,grouping,
                                                              fifo=bool(soak and '-fifo-' in soak),
                                                              reserve=bool(soak and '-fifo-reserve-' in soak))
                            except (ValueError, KeyError) as exc:
                                item['issues'].append(str(exc))
                    if scheduling:
                        try:
                            item['parallelism'] = scheduler_receipt(frames,arm)
                        except (ValueError, KeyError) as exc:
                            item['issues'].append(str(exc))
                    try:
                        item['dispatch'] = batch_receipt(frames,total,spill=arm in SPILL_ARMS)
                    except (ValueError, KeyError) as exc:
                        item['issues'].append(str(exc))
                    try:
                        item['channels'] = channel_receipt(frames,arm,total,check_mode=True,pressure=pressure)
                    except (ValueError, KeyError) as exc:
                        if str(exc) not in item['issues']:
                            item['issues'].append(str(exc))
                if native_wait:
                    item['native_wait'] = wait_receipt(log, binary)
                lats = [total[f'latency_p{n}_ms'] for n in (50,95,99,100)]
                require(total['clock_groups']==(32 if recovery else 8) and sorted(lats)==lats and lats[0]>=0 and
                        0 < total['sample_count'] <= total['sent']//8 and
                        total['sent']//8-total['sample_count'] <= total['lost'], 'latency samples')
                if recovery:
                    require(0 < total['max_groups_10ms'] <= 32 and
                            total['max_groups_10ms'] <= total['max_groups_100ms'] <= 128,
                            'unbounded sender recovery')
            if buffers or drain:
                item['path'] = buffer_path(log,capacity,verify_capacity=False)
                if item['path']['xray_rcvbuf'] <= 0 or item['path']['hev_rcvbuf'] != (capacity or 524288):
                    item['issues'].append('buffer mismatch')
                elif not valid_roles([line.split('=',1)[1] for line in log.splitlines()
                                      if line.startswith('FV_UDP_ROLES=')], binary=='channels'):
                    item['issues'].append('unverified UDP listener')
        except (ValueError, KeyError, TypeError, ArithmeticError, OSError) as exc:
            item['issues'].append(str(exc))
        item['passed'] = not item['issues']
        results.append(item)
        (folder/'fanout-video.json').write_text(json.dumps(results,indent=2,allow_nan=False)+'\n')
        print(name,item['issues'] or 'PASS',flush=True)
    if rows:
        with (folder/'fanout-video.csv').open('w',newline='') as stream:
            writer = csv.DictWriter(stream, sorted(set().union(*(r.keys() for r in rows))),lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)
    return all(r['passed'] for r in results)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    parser.add_argument('--buffers',action='store_true')
    parser.add_argument('--drain',action='store_true')
    parser.add_argument('--recovery',action='store_true')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--generate',action='store_true')
    group.add_argument('--run',action='store_true')
    args = parser.parse_args()
    if args.recovery:
        args.drain = True
    if args.generate:
        (args.folder/'Cost.swift').write_text(generate(args.buffers or args.drain))
    else:
        raise SystemExit(0 if measure(args.folder,args.run,args.buffers,args.drain,args.recovery) else 1)
