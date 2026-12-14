"""Start the independent control process on a hosted Mac, never locally."""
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


def replay(folder, proc):
    trials = []
    for i in range(12):
        if proc.poll() is not None:
            raise RuntimeError('independent control stopped during replay')
        output = folder/f'endpoint-replay-{i+1:02d}'
        status = subprocess.run([sys.executable,'tool/run_macos_native_vision.py',
            '--core',str(folder/'peer'),'--probe',str(folder/'tcp/probe'),'--profile','normal',
            '--endpoint','default','--output',str(output)]).returncode
        data = json.loads((output/'native-tcp-utun.json').read_text())
        if not (data['exact_owned_host_route_restored'] and data['worker_lifecycle_verified']):
            raise RuntimeError('incomplete session cleanup')
        checked = data['exact_transfer_verified'] and data['vision']['verified'] and len(data['phases'])==2
        for phase in data['phases']:
            watched = phase['watched_blocks']
            checked &= (phase['cluster_replay'] == (phase['cluster_start'] >= 0) and
                        [g['watched_offset'] for g in watched]==[623*65536+23736,626*65536+31632] and
                        all(g['recv_offset']<=g['watched_offset']<g['recv_end_offset'] and
                            g['utun_trace_status']=='complete' and g.get('ack_path_ns',{}).get('tx_return',0)>0
                            for g in watched))
        checked &= [p['cluster_start'] for p in data['phases']] in ([-1,623],[623,620])
        cpu = len(data['windows'])==4 and all(w['remaining_cpu_one_core_percent']<50 for w in data['windows'])
        trials.append(dict(trial=i+1, status=status, watched_verified=checked, cpu_pass=cpu))
        (folder/'replay.json').write_text(json.dumps(trials,indent=2)+'\n')
    return int(any(r['status'] or not r['watched_verified'] or not r['cpu_pass'] for r in trials))


def main():
    import run_macos_native_vision as vision
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('direct', 'paired', 'smoke', 'reconnect', 'memory'))
    args = parser.parse_args()
    if args.mode == 'direct':
        if (os.getenv('GITHUB_JOB') != 'intel-direct-baseline' or os.getenv('GITHUB_EVENT_NAME') != 'workflow_dispatch'
                or os.getenv('GITHUB_REF') != 'refs/heads/fr/macos-connected-progress-cpu'):
            raise SystemExit('Wrong runner')
    else:
        vision.verify_runner()
    supported = ('x86_64', 'arm64') if args.mode == 'memory' else ('x86_64',)
    if (os.getenv('RUNNER_ENVIRONMENT') != 'github-hosted' or os.uname().machine not in supported
            or sys.platform != 'darwin' or os.geteuid() == 0):
        raise SystemExit('Requires a supported GitHub-hosted Mac')
    folder = Path('build/default-runtime').resolve()
    folder.mkdir(exist_ok=True, parents=True)
    status = 0
    with controls(folder) as proc:
        if args.mode == 'direct':
            print('Direct loopback only, 3600 seconds', flush=True)
            pause(proc, 3600)
        elif args.mode == 'reconnect':
            pause(proc, 5)
            status = replay(folder, proc)
            pause(proc, 5)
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
    if args.mode in ('paired','smoke','memory'):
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
