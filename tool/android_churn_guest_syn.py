"""Summarize only generated app-side TCP handshakes at the Android tun0 boundary."""
import json
from pathlib import Path
import sys


def summarize(lines, waves):
    flows = {}
    ready = dropped = received = capture_end = None
    for line in lines:
        fields = line.strip().split()
        if not fields:
            continue
        if fields[0] == 'ready':
            ready = int(fields[1])
            continue
        if fields[0] == 'capture':
            received, dropped, capture_end = map(int, fields[1:])
            continue
        at, outgoing, port, flags, sequence = map(int, fields)
        if outgoing and flags & 0x12 == 2:
            flow = flows.setdefault((port, sequence), {'first': at, 'syn': 0, 'ack': 0, 'refused': False})
            flow['syn'] += 1
        elif not outgoing and flags & 0x12 == 0x12:
            flow = flows.get((port, (sequence - 1) & 0xffffffff))
            if flow is not None:
                flow['ack'] += 1
        elif not outgoing and flags & 0x14 == 0x14:
            flow = flows.get((port, (sequence - 1) & 0xffffffff))
            if flow is not None and not flow['ack']:
                flow['refused'] = True
    if (ready is None or dropped != 0 or received is None or not flows or ready > waves[1]['start_ms']
            or capture_end < waves[-1]['end_ms']):
        raise ValueError(f'Guest capture coverage incomplete (ready={ready}, dropped={dropped})')
    series = []
    for wave in waves[1:]:
        seen = [flow for flow in flows.values() if wave['start_ms'] <= flow['first'] <= wave['end_ms']]
        unanswered = [flow for flow in seen if not flow['ack']]
        failures = [r for r in wave['connections'] if r.get('error_stage') == 'connect']
        # Only label an app failure when exactly one first SYN was observed nearby.
        # Both event sources use CLOCK_BOOTTIME in this guest, independent of host timing.
        def nearby(f, e): return abs(f['first'] - e['start_ms']) <= 30
        associations = []
        for e in failures:
            candidates = [f for f in seen if nearby(f, e)]
            if len(candidates) == 1:
                f = candidates[0]
                associations.append({'id':e['id'],'first_syn_offset_ms':f['first']-e['start_ms'],
                                     'syn_packets':f['syn'],'syn_ack_packets':f['ack']})
        series.append({'series':wave['series'],'app_attempts':len(wave['connections']),
                       'app_connect_timeouts':len(failures),'distinct_guest_syn':len(seen),
                       'guest_syn_ack_received':len(seen)-len(unanswered),
                       'guest_no_syn_ack':len(unanswered),'guest_rst_acked_initial_syn':sum(f['refused'] for f in unanswered),
                       'all_syn_retransmits':sum(f['syn']-1 for f in seen),
                       'unanswered_syn_retransmits':sum(f['syn']-1 for f in unanswered),
                       'uniquely_matched_failures_within_30ms':associations})
    return {'capture':'fixed 34-byte IPv4/TCP prefix on tun0, 10.0.2.2:18083 only; no payload stored',
            'ready_at_guest_ms':ready,'end_at_guest_ms':capture_end,'socket_packets':received,'socket_drops':dropped,'series':series}


if __name__ == '__main__':
    raw = Path(sys.argv[1])
    folder = Path(sys.argv[2])
    report = summarize(raw.read_text().splitlines(), json.loads((folder/'tcp-churn.json').read_text())['waves'])
    (folder/'churn-guest-syn.json').write_text(json.dumps(report,indent=2)+'\n')
