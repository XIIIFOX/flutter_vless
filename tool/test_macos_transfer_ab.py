"""Intel A/B with independent, low-duty-cycle host work. Keep even failing windows."""
import hashlib
import json
from pathlib import Path
import socket
import subprocess
import sys
import threading
import time

from check_macos_release_cpu_peaks import check
from test_hev_nagle_comparison import describe


def observe(path, stop):
    # Same kernel socket family as the Swift bridge, outside all measured processes.
    block = bytes(512 * 1024)
    packet = bytes(128)
    a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
    due = time.monotonic() + .5
    with a, b, path.open('x') as output:
        a.setblocking(False)
        b.setblocking(False)
        while not stop.wait(max(0, due - time.monotonic())):
            now = time.monotonic()
            start = time.thread_time_ns()
            for _ in range(256):
                if a.send(packet) != len(packet) or b.recv(256) != packet:
                    raise RuntimeError('observer datagram mismatch')
            mid = time.thread_time_ns()
            hashlib.sha256(block).digest()
            row = dict(uptime=now, wake_ms=(now-due)*1000, socket_ns=mid-start,
                       sha_ns=time.thread_time_ns()-mid)
            print(json.dumps(row), file=output, flush=True)
            due = max(due+1, time.monotonic()+.1)


def trial(folder, i, mode, endpoint):
    output = folder / f'transfer-{i:02d}-{mode}'
    cmd = [sys.executable, str(Path(__file__).with_name('run_macos_native_vision.py')),
           '--core', str(folder/'peer'), '--probe', str(folder/mode/'probe'), '--profile', 'normal',
           '--endpoint', endpoint, '--output', str(output)]
    rc = subprocess.run(cmd).returncode
    data = json.loads((output/'native-tcp-utun.json').read_text())
    if not (data['exact_owned_host_route_restored'] and data['exact_transfer_verified'] and
            data['worker_lifecycle_verified'] and data['vision']['verified']):
        raise RuntimeError('Incomplete route, worker, payload or Vision proof')
    stats = [json.loads(line.split('=', 1)[1]) for line in (output/'native-tcp-utun.log').read_text().splitlines()
             if line.startswith('FV_HEV_BATCH_STATS=')]
    if mode == 'batch':
        if len(stats) != 2 or not all(s['groups'] and s['packets'] > s['datagrams'] and
                                      not s['aborts'] and not s['cancelled'] for s in stats):
            raise RuntimeError(f'Invalid grouping receipts {stats}')
    elif stats:
        raise RuntimeError('Control enabled packet grouping')
    row = dict(index=i, mode=mode, endpoint=endpoint, exit_status=rc, groups=stats, phases={})
    for phase in data['phases']:
        label = phase['phase']
        windows = [w for w in data['windows'] if w['phase'] == label]
        row['phases'][label] = describe(phase, windows)
    try:
        check(data)
    except ValueError as error:
        row['failed_gate'] = str(error)
    row['passed'] = rc == 0 and 'failed_gate' not in row and all(
        p['rate_within_one_percent'] for p in row['phases'].values())
    return row


def main(folder):
    stop = threading.Event()
    observer = threading.Thread(target=observe, args=(folder/'host-observer.jsonl', stop))
    observer.start()
    records = []
    try:
        for i, mode in enumerate(['batch','control','control','batch'] * 3 + ['control','batch'], 1):
            row = trial(folder, i, mode, 'steady' if i > 12 else 'default')
            records.append(row)
            (folder/'transfer-summary.json').write_text(json.dumps(records, indent=2)+'\n')
            print('A/B', i, mode, row['passed'], row.get('failed_gate', ''), flush=True)
            if not observer.is_alive():
                raise RuntimeError('Missing host control')
    finally:
        stop.set()
        observer.join()
    if not all(r['passed'] for r in records):
        raise SystemExit('One or more Intel comparisons breached a gate, see transfer-summary.json')


if __name__ == '__main__':
    main(Path(sys.argv[1]).resolve())
