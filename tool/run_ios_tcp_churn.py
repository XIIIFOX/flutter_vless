"""Observe the serving iOS Xray using its StatsService during the simulator HEV fixture."""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import sys
import time
from uuid import UUID

from xray_churn_stats import go_stats


def acknowledge_observer(directory, token):
    # The path is from simctl after installing this particular fixture. Only the
    # challenge from the current launch can open its first measured burst.
    if str(UUID(token)).upper() != token:
        raise ValueError('Unexpected simulator observer challenge')
    container = Path((directory / 'simulator-data-dir').read_text().strip())
    if not container.is_absolute():
        raise ValueError('simctl did not return an absolute data container')
    receipt = container / 'tmp' / f'churn-go-{token}.ready'
    with receipt.open('x', encoding='ascii') as stream:
        stream.write(token)


def run(core, directory, command):
    # The fixture prints its dynamically allocated port when its loopback
    # Xray API is ready. Track its own phase markers independently of wall time.
    directory.mkdir(parents=True, exist_ok=True)
    stats_path=directory/'xray-go-samples.jsonl'
    with stats_path.open('x') as out, subprocess.Popen(command) as child:
        log=directory/'runtime.log'
        port=None
        observer_token=None
        acknowledged=False
        last_phase=None
        offset=0
        pending=''
        samples=[]
        start=time.monotonic()
        try:
            while child.poll() is None:
                if time.monotonic()-start>720:
                    raise TimeoutError('Simulator TCP fixture exceeded twelve minutes')
                if log.exists():
                    with log.open(encoding='utf-8',errors='replace') as stream:
                        stream.seek(offset)
                        pending+=stream.read()
                        offset=stream.tell()
                    complete=pending.split('\n')
                    pending=complete.pop()
                    for line in complete:
                        match=re.search(r'IOS_CHURN_API_PORT=(\d+)\b',line)
                        if match:
                            discovered=int(match[1])
                            if not 0<discovered<65536 or port not in (discovered,None):
                                raise ValueError('Simulator API port changed')
                            port=discovered
                        match=re.search(r'IOS_CHURN_OBSERVER_TOKEN=([A-F0-9-]{36})\b',line)
                        if match:
                            if observer_token not in (match[1], None):
                                raise ValueError('Simulator observer challenge changed')
                            observer_token=match[1]
                        marker='IOS_CHURN_SAMPLE='
                        if marker in line:
                            last_phase=json.loads(line.split(marker,1)[1])
                if port is None:
                    time.sleep(.25)
                    continue
                stamp=dict(host_utc=datetime.now(timezone.utc).isoformat(), elapsed_s=time.monotonic()-start,
                           last_simulator_marker=last_phase)
                try:
                    stamp['xray_go']=go_stats(core,port)
                except (OSError,ValueError,subprocess.SubprocessError) as error:
                    stamp['error']=type(error).__name__
                if observer_token and 'xray_go' in stamp and not acknowledged:
                    acknowledge_observer(directory, observer_token)
                    acknowledged=True
                samples.append(stamp)
                print(json.dumps(stamp,separators=(',',':')),file=out,flush=True)
                time.sleep(2)
        finally:
            if child.poll() is None:
                child.terminate()
                try:
                    child.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
    if child.returncode:
        raise SystemExit(child.returncode)
    if not acknowledged:
        raise AssertionError('The observer did not acknowledge the simulator warmup')
    valid=[r for r in samples if 'xray_go' in r]
    if len(valid)<60:
        raise AssertionError(f'Only {len(valid)} valid simulator Xray Go measurements')
    load_samples = Counter()
    for row in valid:
        marker = row.get('last_simulator_marker') or {}
        if marker.get('phase') == 'burst':
            age = datetime.fromisoformat(row['host_utc']).timestamp() - marker['wall_epoch_s']
            if -1 <= age <= 3:
                load_samples[marker['series']] += 1
    if any(load_samples[series] < 2 for series in (1, 2, 3)):
        raise AssertionError(f'Insufficient Go observations during active TCP bursts: {load_samples}')
    for left,right in zip(valid,valid[1:]):
        if any(right['xray_go'][f]<left['xray_go'][f] for f in ('numgc','totalalloc','pausetotalns')):
            raise AssertionError('The Go counters indicate a serving core restart')
    print(f'{len(valid)} measurements from the iOS Xray StatsService; {len(samples)-len(valid)} unavailable.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--core',required=True,type=Path)
    parser.add_argument('--results',required=True,type=Path)
    parser.add_argument('command',nargs=argparse.REMAINDER)
    args=parser.parse_args()
    if not args.command or args.command[0]!='--' or len(args.command)<2:
        parser.error('Pass the simulator fixture command after --')
    run(args.core.resolve(),args.results.resolve(),args.command[1:])
