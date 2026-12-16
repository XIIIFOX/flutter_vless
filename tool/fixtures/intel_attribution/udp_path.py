"""Reconcile loss across the single-flow synthetic UDP path, independently of CPU gates."""
import argparse
import hashlib
import json
from pathlib import Path
import re

from intel_history import require
from udp_video import PAYLOAD, buffer_path


def udp_full(text):
    counter, = re.findall(r'^\s*(\d+) dropped due to full socket buffers\s*$', text, re.M)
    return int(counter)


def reconcile(mode, total, path, drops):
    """Only for the fixed 1280-byte reverse SOCKS and utun workload."""
    require(mode in ('ipv4','ipv6') and drops >= 0, 'invalid mode or UDP counter reset')
    socks_header, frame_header = (10,32) if mode=='ipv4' else (22,52)
    sent, verified = total['sent'],total['received']
    require(0 <= verified <= sent and sent-verified==total['lost'], 'packet balance')
    socks = path['xray']['inbound>>>hev>>>traffic>>>downlink']
    payload = path['xray']['outbound>>>loopback>>>traffic>>>downlink']
    control = total['control_packets']
    # Preserve the measured byte counters. Only divide exact multiples.
    payload_count, payload_remainder = divmod(payload,PAYLOAD)
    relay_count, relay_remainder = divmod(socks,PAYLOAD+socks_header)
    frame_count = path['hev_packets']-control
    complete_xray = payload_count==relay_count==sent and payload_remainder==relay_remainder==0
    complete_bridge = (path['bridge_packets']==path['hev_packets'] and frame_count==verified and
                       path['hev_bytes']==verified*(PAYLOAD+frame_header)+control*68)
    return dict(udp_full_buffer_delta=drops, matches_missing_ids=(drops==sent-verified),
                full_xray_volume=complete_xray, matched_egress=complete_bridge, **path)


def trace(folder):
    result = {}
    for item in json.loads((folder/'fanout-video.json').read_bytes()):
        name = item['mode']
        require(re.fullmatch(r'ipv[46]-(?:0|2097152|plain|drain|wait|control|channels|whole|sliced|borrow|single|relief|wake32|grouped|read8|spill|guard)',name) and name not in result, 'case')
        stem = folder/('fanout-video-'+name)
        log = stem.with_suffix('.log').read_bytes()
        require(hashlib.sha256(log).hexdigest()==item['sha256'], 'log hash')
        raw, = [json.loads(v.split('=',1)[1]) for v in log.decode().splitlines() if v.startswith('FV_UDP_VIDEO=')]
        require(raw==item['total'], 'report differs from probe')
        before, after = [udp_full((folder/(stem.name+'-'+stage+'.txt')).read_text()) for stage in ('before','after')]
        mode, variant = name.split('-')
        requested = 2097152 if variant=='2097152' else 0
        path = buffer_path(log.decode(),requested,verify_capacity=False)
        row = reconcile(mode,raw,path,after-before)
        row['capacity_verified'] = path['hev_rcvbuf']==(requested or 524288) and path['xray_rcvbuf']>0
        if 'reads' in item:
            row['reads'] = item['reads']
        result[name] = row
    require(len(result)==4,'expected four trials')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder',type=Path)
    print(json.dumps(trace(parser.parse_args().folder),indent=2,sort_keys=True))
