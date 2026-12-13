"""Start the independent control process on a hosted Intel runner, never locally."""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys


@contextmanager
def controls(folder):
    binary = folder / 'host-control'
    subprocess.run(['xcrun', 'clang', '-O2', '-Wall', '-Wextra', '-Werror',
                    'tool/fixtures/intel_attribution/host_control.m', '-framework', 'Foundation',
                    '-o', str(binary)], check=True)
    with (folder/'direct.jsonl').open('x') as log, subprocess.Popen(
            [str(binary)], stdin=subprocess.PIPE, stdout=log) as proc:
        try:
            yield proc
        finally:
            proc.stdin.close()
            try:
                status = proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                raise
            if status:
                raise RuntimeError(f'independent control failed with code {status}')


def pause(proc, seconds):
    try:
        proc.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        return
    raise RuntimeError('independent control exited early')


def main():
    import run_macos_native_vision as vision
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('direct', 'paired', 'smoke'))
    args = parser.parse_args()
    if args.mode == 'direct':
        if (os.getenv('GITHUB_JOB') != 'intel-direct-baseline' or os.getenv('GITHUB_EVENT_NAME') != 'workflow_dispatch'
                or os.getenv('GITHUB_REF') != 'refs/heads/fr/macos-connected-progress-cpu'):
            raise SystemExit('Wrong runner')
    else:
        vision.verify_runner()
    if (os.getenv('RUNNER_ENVIRONMENT') != 'github-hosted' or os.uname().machine != 'x86_64'
            or sys.platform != 'darwin' or os.geteuid() == 0):
        raise SystemExit('Requires hosted Intel macOS')
    folder = Path('build/default-runtime').resolve()
    folder.mkdir(exist_ok=True, parents=True)
    status = 0
    with controls(folder) as proc:
        if args.mode == 'direct':
            print('Direct loopback only, 3600 seconds', flush=True)
            pause(proc, 3600)
        else:
            smoke = args.mode == 'smoke'
            pause(proc, 5 if smoke else 60)
            cmd = [sys.executable, 'tool/run_macos_native_vision.py', '--core', str(folder/'peer'),
                   '--probe', str(folder/'tcp/probe'), '--profile', 'normal', '--output', str(folder/'vision-normal')]
            cmd += ['--endpoint', 'steady'] if smoke else ['--long-prepared-normal', '--calibrate-host']
            status = subprocess.run(cmd).returncode
            pause(proc, 5 if smoke else 60)
    with (folder/'direct.jsonl').open() as stream:
        samples = [json.loads(line) for line in stream]
    a, b = samples[0], samples[-1]
    assert a['kind'] == 'start' and b['kind'] == 'stop'
    assert abs(a['swift']-a['t']) < .1
    span = b['t']-a['t']
    result = dict(seconds=span, bytes=b['blocks']*65536, mbit_s=b['blocks']*65536*8/1e6/span,
                  cpu_pct=100*b['cpu_s']/span, max_gap_s=b['peak_gap'],
                  stalls=[r for r in samples if r['kind']=='direct_gap' and r['to']-r['from']>=1],
                  worst_wake_s=max(r['max_s'] for r in samples if r['kind']=='ticks'))
    # Retain timing evidence in the job log even if artifact upload fails.
    result['slowest_tick'] = max((r for r in samples if r['kind']=='late_tick'),
                                 key=lambda r:r['to']-r['from'], default=None)
    print(json.dumps(result), flush=True)
    (folder/'direct.json').write_text(json.dumps(result, indent=2)+'\n')
    if args.mode != 'direct':
        data = json.loads((folder/'vision-normal/native-tcp-utun.json').read_text())
        for phase in data['phases']:
            timer = phase['origin_timer']
            print('Sender clock',phase['phase'],json.dumps(timer),flush=True)
            if timer['mode'] != 'mach_wait_until' or timer['waits'] <= 0:
                raise SystemExit('Missing sender timing evidence')
    if abs(result['mbit_s']-41.94304) > .4194304:
        raise SystemExit('Direct rate outside one percent')
    if args.mode=='direct' and (span < 3599 or b['peak_gap'] >= 1):
        raise SystemExit('Standalone direct stream missed duration or progress target')
    sys.exit(status)


if __name__ == '__main__':
    main()
