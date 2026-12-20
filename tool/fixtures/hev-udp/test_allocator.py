"""Measure natural wildcard overlaps with ordinary pre-existing port-zero listeners."""
from collections import Counter
import json
import os
from pathlib import Path
import subprocess
import sys


def transaction(probe, index):
    wildcard = (index % 4) in (0, 3)
    mode = 'ipv4' if index % 2 == 0 else 'fakedns'
    label = 'wildcard' if wildcard else 'loopback'
    cmd = [sys.executable, 'tool/run_apple_runtime_probe.py', '--timeout', '30',
           '--', str(probe), mode, '3972', '3972']
    run = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                         env=dict(os.environ, FV_UDP_ALLOCATOR='1', FV_UDP_DESKTOP='1',
                                  FV_UDP_DIAGNOSE='1', FV_UDP_WILDCARD=str(int(wildcard))))
    required = ['UDP_ALLOCATOR listeners=160', 'ORIGIN reply=3972', f'UDP_BIND_MODE={label}',
                'UDP_POLICY=gogc=100 gomemlimit_bytes=201326592']
    success = [f'PASS embedded UDP mode={mode} exact request=3972 exact reply=3972', 'PROBE_PROCESS_EXIT=status-0']
    captured = ['UDP_ALLOCATOR captured_original=true captured_marker=true',
                'UDP_LATE original=false marker=false', 'UDP_TIMEOUT stage=reply ',
                'XRAY_COUNT stage=timeout outbound>>>loopback>>>traffic>>>downlink>>>0',
                'XRAY_COUNT stage=followup outbound>>>loopback>>>traffic>>>downlink>>>0',
                'FAIL Error Domain=NSPOSIXErrorDomain Code=60 ', 'PROBE_PROCESS_EXIT=status-1']
    result = 'unexpected'
    if all(item in run.stdout for item in required):
        if run.returncode == 0 and all(item in run.stdout for item in success):
            result = 'exact'
        elif wildcard and run.returncode == 1 and all(item in run.stdout for item in captured):
            result = 'collision'
    lines = [s for s in run.stdout.splitlines() if not s.startswith('UDP_SOCKET ') or 'matches_out_port=true' in s]
    return dict(index=index, mode=mode, bind=label, result=result, lines=[] if result == 'exact' else lines)


def main(folder):
    if os.getenv('GITHUB_JOB') != 'macos-released-udp' or os.getenv('RUNNER_ENVIRONMENT') != 'github-hosted':
        raise SystemExit('Requires hosted macOS')
    counts = Counter()
    # No other concurrent probe may hold the concrete port. Otherwise the
    # sibling process can exit with the datagram before we collect evidence.
    with (folder/'allocator.jsonl').open('x') as out:
        for index in range(1280):
            row = transaction(folder/'udp/probe', index)
            counts[row['bind'], row['result']] += 1
            print(json.dumps(row), file=out, flush=True)
            if (row['index']+1) % 128 == 0:
                print(row['index']+1, counts, flush=True)
    if (counts['loopback', 'exact'] != 640 or counts['wildcard', 'collision'] < 1 or
            counts['wildcard', 'exact'] + counts['wildcard', 'collision'] != 640):
        raise SystemExit('Missing natural collision proof or unexpected UDP failure')


if __name__ == '__main__':
    main(Path(sys.argv[1]))
