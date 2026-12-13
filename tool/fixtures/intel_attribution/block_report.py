"""Replay the owned flow's interior receives using the same byte at every stage."""
import argparse
import csv
import json
from pathlib import Path

from intel_history import ms, require
from report import Controls, background


def samples(event, endpoint, start, end):
    clock = event.get('socket_clock', {})
    points = (r.get(endpoint) for r in clock.get('samples', []))
    return [p for p in points if p and start <= p[0] <= p[1] <= end]


def queue_evidence(event, h, byte, start, end):
    # Darwin rxbytes can include repeated wire bytes on loopback. Never convert
    # that counter to an application offset. The sole reader advances h.start
    # only on readv success. A queue observation strictly between two reads
    # refers to the unread suffix starting at h.start.
    previous = h.get('previous_output', start)
    points = samples(event, 'hev', max(previous,start), min(h['read_start'],end))
    queued = [p for p in points if p[4] > byte-h['start']]
    absent = [p for p in points if 0 <= p[4] <= byte-h['start']]
    client = samples(event,'client',start,end)
    # The fixture client starts the download at offset zero. Require stable
    # counters, the exact unread suffix and no out-of-order indication.
    ready = [p for p in client if p[4]>0 and p[7]==0 and p[2]==p[9] and p[2]-p[4]==byte]
    return dict(hev_points=len(points), client_points=len(client),
                hev_queued_first_ms=ms(queued[0][1]-start) if queued else None,
                hev_queued_first_depth=queued[0][4] if queued else None,
                hev_missing_last_ms=ms(absent[-1][0]-start) if absent else None,
                client_target_first_ms=ms(ready[0][1]-start) if ready else None,
                client_target_first_depth=ready[0][4] if ready else None,
                client_positive_depths=sum(p[4] > 0 for p in client))


def examine(event, control=None):
    g = event
    start = g['client_slowest_recv_started_uptime_s']
    end = g['client_slowest_recv_returned_uptime_s']
    byte, offset = g['client_slowest_recv_offset'], g['stream_offset']
    require(offset==g['block_index']*65536 and offset<=byte<offset+65536, 'invalid application offset')
    require(g['client_previous_progress_uptime_s'] <= start < end <= g['client_verified_uptime_s'],
            'bad receive times')
    if 'mid_wait_s' in g:
        require(byte > offset and g['client_first_recv_uptime_s']<=start and
                abs(end-start-g['mid_wait_s'])<1e-6, 'initial read counted as an interior wait')
    item = dict(block=g['block_index'], start=start, end=end, offset=byte, bytes_before=byte-offset,
                recv_ms=ms(end-start), verify_gap_ms=ms(g['gap_s']))
    if control and end-start>=.04:
        require(control.start < start and control.end > end, 'separate guest clock')
        item['tick'] = background(control.late,start,end,control.start,control.end)
        item['direct'] = background(control.direct,start,end,control.start,control.end)
    ack = g.get('ack_path_ns')
    h, u = g.get('hev_slowest_recv'), g.get('utun_slowest_recv')
    if not ack or not h or not u or g.get('utun_trace_status')!='complete':
        item['missing'] = [k for k,v in [('HEV',h),('utun',u),('netif',ack)] if not v]
        item['trace_status'] = g.get('utun_trace_status','missing')
        return item
    require(h['start'] <= byte < h['end'] and
            ack['tx_start_offset']==u['start_offset']<=byte<u['end_offset_exclusive']==ack['tx_end_offset'],
            'native and utun segment mismatch')
    item['queue'] = queue_evidence(g,h,byte,start,end)
    item['worker_errors'] = h['errors']
    if 'worker_cpu_ns' in h:
        item['hev_splice_cpu_ms'] = round(h['worker_cpu_ns']/1e6,6)
        item['hev_splice_wall_ms'] = ms(h['output_end']-h['enter'])
    if 'worker_events' in g:
        item['worker_events'] = []
        for r in g['worker_events']:
            a,b = r['begin']/1e9,r['end']/1e9
            require(b>=a and r['packets']>=0, 'bad worker interval')
            item['worker_events'].append(dict(stage=r['stage'],start_ms=ms(a-start),
                end_ms=ms(b-start),wall_ms=ms(b-a),packets=r['packets'],
                inside_ms=ms(max(0,min(b,end)-max(a,start))),
                cpu_ms=round(r['cpu_ns']/1e6,6) if 'cpu_ns' in r else None))
    item['native'] = {k:ack[k] for k in ('full_cwnd','full_snd_wnd','full_unsent','full_unacked',
        'used_before','ring_capacity','first_free','unsent','unacked','persist','rto','rtime_plus_one')}
    if ack['callback']:
        require(ack['release_end']-ack['release_start']==ack['first_free']>0 and
                ack['used_before']==ack['ring_capacity'] and
                ack['release_start']+ack['ring_capacity']==h['start'] and
                ack['full_since']<=ack['callback'] and ack['callback']/1e9<=h['read_start']+1e-6,
                'inconsistent ring release')
    times = {key:ack[key]/1e9 for key in ('full_since','utun_ack_read','bridge_send','netif_input',
                                         'callback','tx_return') if ack.get(key)}
    times.update({key:g[key+'_uptime_s'] for key in ('origin_payload_started','origin_send_started',
        'origin_send_returned','client_first_recv') if key+'_uptime_s' in g})
    times.update({key:h[key] for key in ('previous_output','last_empty_read','last_ack','read_start',
                                         'read_end','output_end') if key in h})
    times.update(utun_batch=u['batch_uptime_s'], utun_send=u['write_started_uptime_s'],
                 utun_return=u['write_completed_uptime_s'])
    item['relative_ms'] = {k:ms(t-start) for k,t in times.items()}
    # Clip individual observed intervals to the syscall. Some overlap.
    # In particular, recv may return before send() returns in another thread.
    def clipped(a,b):
        if a not in times or b not in times:
            return None
        return ms(max(0.,min(times[b],end)-max(times[a],start)))
    times.update(receive_start=start, receive_end=end)
    item['during_recv_ms'] = {
        'full_ring':clipped('full_since','callback'),
        'full_to_utun_ack':clipped('full_since','utun_ack_read'),
        'ack_to_bridge':clipped('utun_ack_read','bridge_send'),
        'bridge_to_netif_input':clipped('bridge_send','netif_input'),
        'input_to_callback':clipped('netif_input','callback'),
        'callback_to_read':clipped('callback','read_start'),
        'empty_to_read':clipped('last_empty_read','read_start'),
        'read_syscall':clipped('read_start','read_end'),
        'read_to_netif_tx':clipped('read_end','tx_return'),
        'netif_to_batch':clipped('tx_return','utun_batch'),
        'batch_to_write':clipped('utun_batch','utun_send'),
        'write_to_recv':clipped('utun_send','receive_end')}
    return item


def analyze(path, phase_seconds, control=None):
    d=json.loads(path.read_text())
    require(d['exact_transfer_verified'] and d['vision']['verified'] and
            d['exact_owned_host_route_restored'] and d['worker_lifecycle_verified'], 'incomplete transfer')
    require(d['expected_phase_seconds']==dict(first_connection=phase_seconds,reconnected=10)
            and [p['phase'] for p in d['phases']]==['first_connection','reconnected'], 'incomplete phases')
    result={}
    for p in d['phases']:
        raw=p['interior_receives']
        phase=p['phase']
        expected=d['expected_phase_seconds'][phase]*5242880
        require(expected==p['verified_bytes']==p['utun_contiguous_payload_bytes']==
                p['last_verified_block_timing']['hev_last']['end'], 'incomplete ledger')
        events=raw['longest']
        waits=[e['mid_wait_s'] for e in events]
        require(raw['pending']==0 and len(events)==min(raw['split_blocks'],12) and
                len(set(e['block_index'] for e in events))==len(events) and waits==sorted(waits,reverse=True),
                'incomplete interior ledger')
        for k,v in [('ge_40ms',.04), ('ge_100ms',.1), ('ge_250ms',.25), ('ge_1s',1)]:
            require(sum(x>=v for x in waits)==min(raw[k],12), 'bad duration count')
        limits=[w['remaining_cpu_one_core_percent'] for w in d['windows'] if w['phase']==phase]
        result[phase]=dict(mbit_s=p['mbit_s'], exact_bytes=expected, residual_mean=p['cpu_excluding_client_and_origin_percent'],
            client_rx=p['tcp_client_kernel_rx_bytes'], client_out_of_order=p['tcp_client_kernel_rx_out_of_order_bytes'],
            peak_pct=max(limits), windows_ge50=sum(x>=50 for x in limits), rss_mib=p['peak_rss_bytes']/2**20,
            verified_max_ms=ms(p['maximum_verified_progress_gap_s']), burst=p['origin_burst_blocks'],
            hev_output_errors=p['last_verified_block_timing']['hev_last']['errors'],
            send_retries=p['send_retries_total'], client_retransmitted=p['tcp_client_kernel_tx_retransmit_bytes'],
            counts={k:v for k,v in raw.items() if k!='longest'},
            interior=[examine(g,control) for g in events],
            verification=[examine(g,control) for g in p['longest_progress_gaps']])
    return result


def watch(g, position):
    byte=g['watched_offset']
    require(byte==position and g['recv_offset']<=byte<g['recv_end_offset'] and
            g['hev_watched']['start']<=byte<g['hev_watched']['end'] and
            g['utun_watched']['start_offset']<=byte<g['utun_watched']['end_offset_exclusive'] and
            g['ack_path_ns']['tx_start_offset']<=byte<g['ack_path_ns']['tx_end_offset'],
            'could not trace historical byte in all stages')
    received=g['watched_recv_returned_uptime_s']
    return dict(position=byte, prefix=g['recv_offset']-g['stream_offset'],
                segment_prefix=g['utun_watched']['start_offset']-g['stream_offset'],
                segment_delta=byte-g['utun_watched']['start_offset'],
                recv_ms=ms(received-g['watched_recv_started_uptime_s']),
                from_first_ms=ms(received-g['client_first_recv_uptime_s']),
                from_source_return_ms=ms(received-g['origin_send_returned_uptime_s']),
                from_netif_tx_ms=ms(received-g['ack_path_ns']['tx_return']/1e9),
                from_hev_read_ms=ms(received-g['hev_watched']['read_start']),
                utun_start_from_origin_ms=ms(g['utun_watched']['write_started_uptime_s']-g['origin_send_returned_uptime_s']),
                full=bool(g['ack_path_ns']['callback']))


def replay(folder):
    controls = Controls(folder)
    trials = json.loads((folder/'replay.json').read_text())
    require([x['trial'] for x in trials]==list(range(1,13)), 'incomplete reconnect series')
    rows=[]
    for trial in trials:
        path=folder/f"endpoint-replay-{trial['trial']:02d}"/'native-tcp-utun.json'
        d=json.loads(path.read_text())
        phases=analyze(path,10,controls)
        for p in d['phases']:
            phase=p['phase']
            a=phases[phase]
            x,y=p['watched_blocks']
            cluster=p.get('cluster_start',623 if phase=='reconnected' else -1)
            require(p['cluster_replay']==(cluster>=0), 'wrong pacing')
            sends=ms(y['origin_send_returned_uptime_s']-x['origin_send_returned_uptime_s'])
            planned=ms(y['origin_scheduled_uptime_s']-x['origin_scheduled_uptime_s'])
            require(abs(planned-(0 if cluster>=0 else 37.5))<.001, 'schedule mismatch')
            w1=watch(x,623*65536+23736)
            w2=watch(y,626*65536+31632)
            rows.append(dict(trial=trial['trial'],phase=phase, cluster=cluster,
                             trial_pass=trial['status']==0 and trial['cpu_pass'] and trial['watched_verified'],
                             rate_pass=abs(a['mbit_s']-41.94304)<=.4194304,
                             mbit_s=a['mbit_s'],bytes=a['exact_bytes'],mean_pct=a['residual_mean'],
                             peak_pct=a['peak_pct'],peak_rss_mib=a['rss_mib'],gap_ms=a['verified_max_ms'],
                             mid_max_ms=a['interior'][0]['recv_ms'],split_blocks=a['counts']['split_blocks'],
                             mid_ge250=a['counts']['ge_250ms'],client_retransmit_bytes=a['client_retransmitted'],
                             separation_ms=sends,**{'b623_'+k:v for k,v in w1.items()},
                             **{'b626_'+k:v for k,v in w2.items()}))
    return rows


def cycles(control, interior):
    """Anchor once using only independent timer events in the first 20 minutes."""
    candidates = [e for e in control.late_ticks if e['to'] < control.start + 1200]
    if not candidates:
        return []
    anchor=max(candidates,key=lambda e:e['to']-e['from'])['to']
    groups=[]
    for index in range(3):
        center = anchor+1200*index
        def worst(events):
            hits=[e for e in events if abs(e['to']-center)<=5]
            if not hits:
                return None
            maximum=max(hits,key=lambda e:e['to']-e['from'])
            return dict(at=maximum['to'],duration_ms=ms(maximum['to']-maximum['from']))
        groups.append(dict(center=center, timer=worst(control.late_ticks), direct=worst(control.gaps),
                           interior_blocks=[g['block'] for g in interior if abs(g['start']-center)<=5]))
    return groups


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('folder',type=Path)
    ap.add_argument('output',type=Path)
    args=ap.parse_args()
    args.output.parent.mkdir(parents=True,exist_ok=True)
    if (args.folder/'replay.json').exists():
        rows=replay(args.folder)
        with args.output.open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=rows[0].keys(),lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)
        return
    name='native-tcp-utun.json'
    result=dict(short=analyze(args.folder/'endpoint-interior'/name,10))
    if (args.folder/'vision-normal'/name).exists():
        control=Controls(args.folder)
        result['hour']=analyze(args.folder/'vision-normal'/name,3600,control)
        result['cycles']=cycles(control,result['hour']['first_connection']['interior'])
    args.output.write_text(json.dumps(result,indent=2,allow_nan=False)+'\n')


if __name__=='__main__':
    main()
