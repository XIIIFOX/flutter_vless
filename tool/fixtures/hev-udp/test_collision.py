"""Prove which loopback socket received the original datagram, not just its send count."""
import os
from pathlib import Path
import subprocess
import sys


def compare(probe, out):
    failed = []
    for mode in ('ipv4', 'ipv6', 'fakedns', 'fakedns6'):
        size = 3952 if mode.endswith('6') else 3972
        for wildcard in (True, False):
            label = 'wildcard' if wildcard else 'loopback'
            name = f'collision-{label}-{mode}'
            cmd = [sys.executable, 'tool/run_apple_runtime_probe.py', '--timeout', '30',
                   '--', str(probe), mode, str(size), str(size)]
            run = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                 env=dict(os.environ, FV_UDP_DESKTOP='1', FV_UDP_DIAGNOSE='1',
                                          FV_UDP_WILDCARD=str(int(wildcard)), FV_UDP_COLLISION='1'))
            (out / (name+'.log')).write_text(run.stdout)
            required = [f'UDP_BIND_MODE={label}', f'ORIGIN reply={size}',
                        f'PROBE_PROCESS_EXIT=status-{int(wildcard)}']
            if wildcard:
                required.extend(['UDP_COLLISION bind=accepted', f'UDP_COLLISION captured=exact bytes={size}',
                                 'UDP_TIMEOUT stage=reply ', 'UDP_LATE original=false marker=true',
                                 'XRAY_COUNT stage=timeout outbound>>>loopback>>>traffic>>>downlink>>>0'])
            else:
                required.extend(['UDP_COLLISION bind=blocked errno=48',
                                 f'PASS embedded UDP mode={mode} exact request={size} exact reply={size}',
                                 f'XRAY_COUNT stage=success outbound>>>loopback>>>traffic>>>downlink>>>{size}'])
            missing = [s for s in required if s not in run.stdout]
            if run.returncode != int(wildcard) or missing:
                failed.append(name)
                print('FAIL', name, run.returncode, missing, flush=True)
            else:
                print('PASS', name, flush=True)
    if failed:
        raise SystemExit(f'Port collision proof failed in {failed}')


if __name__ == '__main__':
    if os.getenv('GITHUB_JOB') != 'macos-released-udp' or os.getenv('RUNNER_ENVIRONMENT') != 'github-hosted':
        raise SystemExit('Requires the hosted macos-released-udp job')
    compare(Path(sys.argv[1]), Path(sys.argv[2]))
