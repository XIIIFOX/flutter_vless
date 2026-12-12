"""Cold r2 UDP transactions with independent Core and HEV boundary receipts."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys


def transaction(args):
    index, mode, request, reply, probe = args
    command = [sys.executable, 'tool/run_apple_runtime_probe.py', '--timeout', '20', '--',
               str(probe), mode, str(request), str(reply)]
    run = subprocess.run(command, stderr=subprocess.STDOUT, stdout=subprocess.PIPE, text=True,
                         env=dict(os.environ, FV_UDP_DESKTOP='1', FV_UDP_DIAGNOSE='1'))
    proof = f'PASS embedded UDP mode={mode} exact request={request} exact reply={reply}'
    ok = (run.returncode == 0 and proof in run.stdout and
          'UDP_POLICY=gogc=100 gomemlimit_bytes=201326592' in run.stdout)
    return dict(index=index, mode=mode, request=request, reply=reply, passed=ok,
                lines=[s for s in run.stdout.splitlines() if not ok or s.startswith(('XRAY_COUNT', 'UDP_PORT_MATCH', 'UDP_BIND_MODE', 'UDP_SOCKET'))])


def main(folder, variant='udp'):
    probe = folder / variant / 'probe'
    failed = total = 0
    with (folder / 'trace.jsonl').open('x') as out:
        for jobs, count in ((1, 256), (4, 1792)):
            # Each case owns fresh loopback sockets, relay, HEV worker and peer.
            # Spread both address families and DNS modes over both load levels.
            cases = []
            for i in range(count):
                mode = ('ipv4', 'ipv6', 'fakedns', 'fakedns6')[i % 4]
                size = 3952 if mode.endswith('6') else 3972
                cases.append((total+i, mode, 32 if i % 16 < 4 else size, size, probe))
            with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
                for row in pool.map(transaction, cases):
                    total += 1
                    row['workers'] = jobs
                    out.write(json.dumps(row)+'\n')
                    if not row['passed']:
                        failed += 1
                        print(row, flush=True)
                    if total % 128 == 0:
                        out.flush()
                        print(f'{total} checked, {failed} failures', flush=True)
    if failed or total != 2048:
        raise SystemExit(f'{failed} failures among {total} UDP exchanges')


if __name__ == '__main__':
    main(Path(sys.argv[1]), *sys.argv[2:])
