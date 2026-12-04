#!/usr/bin/env python3
"""Compare release packet-bridge builds on one runner with the same traffic."""

import argparse
import json
import os
from pathlib import Path
import signal
from statistics import median
import subprocess
import time


MIB = 1024 * 1024
RATE_MIB = 5
MARKER = 'MACOS_HEV_PERF='


def run(binary, log, duration, profile=None, mss=1460):
    with log.open('w') as stream:
        environment = os.environ.copy()
        for variable in ('GOMEMLIMIT', 'GOGC'):
            environment.pop(variable, None)
        environment['GODEBUG'] = 'gctrace=1'
        process = subprocess.Popen(
            [str(binary.resolve()), '--sustained-seconds', str(duration), 'xray-limited', str(RATE_MIB), str(mss)],
            env=environment, stdout=stream, stderr=subprocess.STDOUT, start_new_session=True,
        )
    try:
        if profile:
            limit = time.monotonic() + 25
            while 'MACOS_HEV_FIRST_PACKET phase=steady' not in log.read_text():
                if process.poll() is not None or time.monotonic() >= limit:
                    break
                time.sleep(0.25)
            if process.poll() is None:
                time.sleep(16)
                with profile.with_suffix('.log').open('w') as messages:
                    try:
                        subprocess.run(['sample', str(process.pid), '4', '5', '-file', str(profile)],
                                       stdout=messages, stderr=subprocess.STDOUT, timeout=15, check=False)
                    except subprocess.TimeoutExpired:
                        messages.write('Sampling timed out. The traffic measurement continued.\n')
        if process.wait(timeout=duration + 60):
            raise RuntimeError(f'{log.name} exited with status {process.returncode}')
    finally:
        if process.poll() is None:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait()

    lines = log.read_text().splitlines()
    if 'PASS sustained macOS HEV traffic, idle and restart' not in lines:
        raise ValueError(f'{log.name} lacks successful restart proof')
    if f'MACOS_HEV_FIXTURE_MSS={mss}' not in lines:
        raise ValueError(f'{log.name} did not use the requested MSS')
    rows = [json.loads(line[len(MARKER):]) for line in lines if line.startswith(MARKER)]
    expected = ['steady'] * (duration // 10) + ['idle_after_stop', 'restarted']
    if [row['phase'] for row in rows] != expected:
        raise ValueError(f'{log.name} has unexpected measurement windows')
    steady = rows[:-2]
    if sum(row['verified_bytes'] for row in steady) != duration * RATE_MIB * MIB:
        raise ValueError(f'{log.name} lost traffic during the main session')
    if rows[-1]['verified_bytes'] != 10 * RATE_MIB * MIB:
        raise ValueError(f'{log.name} lost traffic after restart')
    elapsed = sum(row['window_s'] for row in steady)
    speed = sum(row['verified_bytes'] for row in steady) * 8 / 1e6 / elapsed
    if abs(speed / (RATE_MIB * MIB * 8 / 1e6) - 1) > 0.05:
        raise ValueError(f'{log.name} did not hold the target throughput')

    def statistic(field):
        return {
            'median': median(row[field] for row in steady),
            'early': median(row[field] for row in steady[1:4]),
            'late': median(row[field] for row in steady[-3:]),
            'peak': max(row[field] for row in steady),
        }

    return {'seconds': elapsed, 'mbit_s': speed, 'fixture_mss': mss,
            'payload_packets_per_second': (steady[-1]['down_packets'] - steady[0]['down_packets']) / sum(row['window_s'] for row in steady[1:]),
            'verified_bytes': sum(row['verified_bytes'] for row in steady),
            'process_cpu': statistic('cpu_one_core_percent'),
            'client_cpu': statistic('client_cpu_one_core_percent'),
            'origin_cpu': statistic('origin_cpu_one_core_percent'),
            'remaining_cpu': statistic('remaining_cpu_one_core_percent'),
            'rss_bytes': statistic('rss_bytes'),
            'idle_cpu_percent': rows[-2]['cpu_one_core_percent'],
            'restart_mbit_s': rows[-1]['mbit_s'], 'windows': rows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', required=True, type=Path)
    parser.add_argument('--candidate', required=True, type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--seconds', default=300, type=int, choices=(60, 120, 300))
    parser.add_argument('--profile', action='store_true')
    parser.add_argument('--skip-legacy-fixture', action='store_true',
                        help='Keep this run at the matched MSS for profiling')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    result = {}
    result_path = args.output / 'comparison.json'
    for variant, binary in [('baseline', args.baseline), ('candidate', args.candidate)]:
        entry = run(binary, args.output / f'{variant}.log', args.seconds)
        result[variant] = entry
        result_path.write_text(json.dumps(result, indent=2) + '\n')
        print(variant, {key: value for key, value in entry.items() if key != 'windows'}, flush=True)
    rate_ratio = result['candidate']['mbit_s'] / result['baseline']['mbit_s']
    if rate_ratio < 0.98:
        raise ValueError(f'Candidate throughput fell by {(1 - rate_ratio) * 100:.2f}%')
    if args.profile:
        for variant, binary in [('baseline', args.baseline), ('candidate', args.candidate)]:
            stacks = args.output / f'{variant}-stacks.txt'
            run(binary, args.output / f'{variant}-profile.log', 60, stacks)
            if not stacks.is_file() or stacks.stat().st_size == 0:
                raise ValueError(f'{variant} stack capture is missing')
    if not args.skip_legacy_fixture:
        result['legacy_fixture'] = run(args.baseline, args.output / 'baseline-without-mss.log', 60, mss=0)
        result_path.write_text(json.dumps(result, indent=2) + '\n')
    summary_path = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary_path:
        with open(summary_path, 'a', encoding='utf-8') as summary:
            summary.write('### macOS packet bridge CPU comparison\n\n'
                          'Both builds used the same Xray SDK, HEV and loopback source. '
                          'Remaining CPU excludes the client and origin fixture threads.\n\n')
            if 'legacy_fixture' in result:
                summary.write('The standalone legacy-fixture control uses a SYN without MSS.\n\n')
            summary.write(
                          '| Build | Rate, Mbit/s | Whole CPU median / peak | Fixture client median | '
                          'Fixture origin median | Remaining CPU median / peak | Peak RSS MiB |\n'
                          '|---|---:|---:|---:|---:|---:|---:|\n')
            for name, row in result.items():
                cpu = row['process_cpu']
                remaining = row['remaining_cpu']
                summary.write(f"| {name} | {row['mbit_s']:.2f} | {cpu['median']:.2f} / {cpu['peak']:.2f} | "
                              f"{row['client_cpu']['median']:.2f} | {row['origin_cpu']['median']:.2f} | "
                              f"{remaining['median']:.2f} / {remaining['peak']:.2f} | {row['rss_bytes']['peak'] / MIB:.2f} |\n")


if __name__ == '__main__':
    main()
