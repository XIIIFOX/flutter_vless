"""Summarize only generated app-side TCP handshakes at the Android tun0 boundary."""
import json
from pathlib import Path
import sys


def summarize(lines, waves, observed_tun_indices):
    flows = {}
    ready = dropped = received = capture_end = ifindex = None
    malformed = 0
    for line in lines:
        fields = line.strip().split()
        if not fields:
            continue
        try:
            if fields[0] == 'ready':
                ready, ifindex = map(int, fields[1:])
                continue
            if fields[0] == 'capture':
                received, dropped, capture_end = map(int, fields[1:])
                continue
            at, outgoing, port, flags, sequence = map(int, fields)
        except ValueError:
            malformed += 1
            continue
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
    errors = []
    if not waves[1:]:
        errors.append('no VPN wave receipt')
    if not flows:
        errors.append('no outbound fixture SYN')
    if ready is None or ifindex is None or sorted(observed_tun_indices) != [ifindex]:
        errors.append('observer and measured TUN ifindex do not match')
    if waves[1:] and (ready is None or ready > waves[1]['start_ms'] or capture_end is None or capture_end < waves[-1]['end_ms']):
        errors.append('capture does not span all measured VPN waves')
    if received is None or dropped != 0 or malformed:
        errors.append('missing packet statistics, kernel drops or invalid observer records')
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
        verified = sum('eof_ms' in r and 'error_stage' not in r for r in wave['connections'])
        if len(seen)-len(unanswered) < verified:
            errors.append(f"wave {wave['series']}: fewer guest handshakes than verified app streams")
        series.append({'series':wave['series'],'app_attempts':len(wave['connections']),
                       'app_connect_timeouts':len(failures),'distinct_guest_syn':len(seen),
                       'guest_syn_ack_received':len(seen)-len(unanswered),
                       'guest_no_syn_ack':len(unanswered),'guest_rst_acked_initial_syn':sum(f['refused'] for f in unanswered),
                       'all_syn_retransmits':sum(f['syn']-1 for f in seen),
                       'unanswered_syn_retransmits':sum(f['syn']-1 for f in unanswered),
                       'uniquely_matched_failures_within_30ms':associations})
    return {'capture':'fixed 34-byte IPv4/TCP prefix on tun0, 10.0.2.2:18083 only; no payload stored',
            'coverage_errors':errors,'observer_tun_ifindex':ifindex,'sampled_tun_indices':sorted(observed_tun_indices),
            'ready_at_guest_ms':ready,'end_at_guest_ms':capture_end,'socket_packets':received,'socket_drops':dropped,
            'malformed_records':malformed,'series':series}


if __name__ == '__main__':
    raw = Path(sys.argv[1])
    folder = Path(sys.argv[2])
    def rows(name):
        path = folder / name
        return path.read_text().splitlines() if path.is_file() else []
    device = folder / 'tcp-churn.json'
    waves = json.loads(device.read_text())['waves'] if device.is_file() else []
    samples = (json.loads(line) for line in rows('vless-resources.jsonl') if line.strip())
    indices = {r['tun']['ifindex'] for r in samples if r.get('tun')}
    report = summarize(raw.read_text(errors='replace').splitlines() if raw.is_file() else [], waves, indices)
    (folder/'churn-guest-syn.json').write_text(json.dumps(report,indent=2)+'\n')
    if report['coverage_errors']:
        raise SystemExit('; '.join(report['coverage_errors']))
