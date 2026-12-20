#!/usr/bin/env python3
"""Verify the console and the independent receipt of one simulator launch."""
import argparse
from pathlib import Path
import re
import uuid


def require(condition, error):
    if not condition:
        raise ValueError(error)


def verify(text, directory, token, sessions):
    require(str(uuid.UUID(token)).upper() == token, 'Invalid launch token')
    prefix = directory / ('hev-' + token)
    done = prefix.with_suffix('.done')
    require(done.is_file() and not done.is_symlink() and done.stat().st_size == len(token)
            and done.read_bytes() == token.encode('ascii'), 'Missing app acknowledgement')
    lines = text.splitlines()
    require('FAIL' not in text, 'HEV packet proof reported failure')
    require([line for line in lines if line.startswith('PROBE_PROCESS_EXIT=')] ==
            ['PROBE_PROCESS_EXIT=status-0'], 'Launcher did not finish cleanly')
    require([line for line in lines if line.startswith('HEV_OUTPUT_END=')] ==
            ['HEV_OUTPUT_END=' + token], 'Missing or duplicate launch marker')
    require(lines.count('HEV_IOS_SIMULATOR_PACKET_BRIDGE_PASS') == 1,
            'Missing or duplicate completion')
    require(lines.index('HEV_IOS_SIMULATOR_PACKET_BRIDGE_PASS') < lines.index('HEV_OUTPUT_END=' + token)
            < lines.index('PROBE_PROCESS_EXIT=status-0'),
            'Premature launch marker')
    transfers = 2 if sessions else 1
    for marker in (
            'PASS bulk integrity: 8 MiB download',
            'PASS shipped HEV: IPv6 TCP exact target and nonce through IPv4 SOCKS and AF_INET6 packetFlow',
            'PASS shipped HEV: IPv6 UDP exact target and nonce through IPv4 SOCKS and AF_INET6 packetFlow',
            'PASS shipped HEV: packetFlow -> owned datagram bridge -> HEV TCP -> loopback SOCKS -> packetFlow; clean shutdown'):
        require(sum(line.startswith(marker) for line in lines) == transfers, 'Missing or duplicate ' + marker)
    delays = [int(m[1]) for m in re.finditer(
        r'^HEV_TCP_VERIFIED download=8388608 upload=8388608 readPauseMs=(\d+) windowWaits=\d+\r?$',
        text, re.MULTILINE)]
    require(delays == ([0, 300] if sessions else [0]), 'Incomplete 8 MiB transfer or wrong read pause')
    if sessions:
        require(lines.count('PASS 24 concurrent ordinary TCP sessions held through exact 1 KiB requests and 64 KiB responses') == 1,
                'Missing or duplicate 24-session receipt')
        counts = [int(m[1]) for m in re.finditer(r'^IOS_HEV_MEMORY phase=active sessions=(\d+) ', text, re.MULTILINE)]
        require(counts == [1, 8, 16, 24] and text.count('IOS_HEV_MEMORY phase=stopped sessions=0 ') == 1,
                'Incomplete session lifecycle')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('log', type=Path)
    parser.add_argument('directory', type=Path)
    parser.add_argument('token')
    parser.add_argument('--sessions', action='store_true')
    args = parser.parse_args()
    try:
        verify(args.log.read_text(), args.directory, args.token, args.sessions)
    except (ValueError, OSError) as exc:
        raise SystemExit(f'HEV simulator receipt failed: {exc}')
    print('PASS iOS simulator HEV binary with test adapter: IPv4 TCP bulk, IPv6 TCP/UDP over IPv4 proxy, clean shutdown')
