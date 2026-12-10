"""Summarize tun2socks GC and CPU from a diagnostic Android emulator transfer."""
import argparse
import json
import math
import re
from pathlib import Path

from android_vless_resources import WORKERS


def collections(lines):
    events = []
    for line in lines:
        if '): TunGc ' not in line:
            continue
        fields = dict(piece.split('=', 1) for piece in line.split('): TunGc ', 1)[1].split())
        cpu_times = [float(value) for value in re.split(r'[+/]', fields['cpuMs'])]
        if len(cpu_times) != 5 or any(not math.isfinite(value) or value < 0 for value in cpu_times):
            raise ValueError('Unexpected GC CPU fields')
        events.append((int(fields['elapsedMs']), int(fields['cycle']),
                       sum(cpu_times), int(fields['liveHeapMiB'])))
    if not events or any(b[0] < a[0] or b[1] <= a[1] for a, b in zip(events, events[1:])):
        raise ValueError('Expected one increasing GC trace from the owned worker')
    return events


def stats(samples, events, start, end):
    # Select only complete, adjacent sample intervals inside this phase.
    rows = []
    for before, after in zip(samples, samples[1:]):
        a, b = before['guest_uptime_ms'], after['guest_uptime_ms']
        if a < start or b > end or b <= a:
            continue
        if any(name not in row['workers'] for row in (before, after) for name in WORKERS):
            continue
        workers = after['workers']
        prev = before['workers']
        if any((prev[n]['pid'], prev[n]['start_ticks']) != (workers[n]['pid'], workers[n]['start_ticks'])
               for n in WORKERS):
            raise ValueError('Worker changed during the measured phase')
        cpu = {n: ((workers[n]['cpu_ticks'] - prev[n]['cpu_ticks']) * 1000 / after['ticks_per_second'])
               for n in WORKERS}
        rss = sum(workers[n]['rss_kib'] for n in WORKERS) / 1024
        rows.append((a, b, cpu, 100 * sum(cpu.values()) / (b-a), rss))
    if not rows:
        raise ValueError('No complete CPU windows during the requested phase')
    runtime = sum(b - a for a, b, *_ in rows)
    high = [r for r in rows if r[3] >= 50]
    peak_a, peak_b, peak_workers, peak, _ = max(rows, key=lambda r: r[3])
    completed = [e for e in events if start < e[0] <= end]
    peak_events = [e for e in completed if peak_a < e[0] <= peak_b]
    return dict(sampled_seconds=runtime / 1000, samples=len(rows),
                mean_cpu_percent=sum((b-a)*total for a,b,_,total,_ in rows)/runtime,
                peak_cpu_percent=peak, peak_from_phase_start_s=(peak_b-start)/1000,
                peak_interval_seconds=(peak_b-peak_a)/1000,
                peak_cpu_ms_by_worker=peak_workers,
                above_50_windows=len(high), above_50_seconds=sum(r[1]-r[0] for r in high)/1000,
                rss_peak_mib=max(r[-1] for r in rows), rss_end_mib=rows[-1][-1],
                gc_cycles=len(completed), gc_cpu_ms=sum(e[2] for e in completed),
                gc_live_heap_peak_mib=max((e[3] for e in completed), default=None),
                gc_cycles_logged_in_peak=len(peak_events), gc_cpu_ms_logged_in_peak=sum(e[2] for e in peak_events))


def summarize(directory):
    def read(name):
        return json.loads((directory / name).read_text())
    trace = collections((directory / 'vless-tun-gc.log').read_text().splitlines())
    transfer = read('vless-receipt.json')
    samples = [json.loads(line) for line in (directory / 'vless-resources.jsonl').read_text().splitlines()]
    coverage = read('vless-resource-coverage.json')
    start = transfer['started_ms']
    end = start + transfer['elapsed_ms']
    device = (directory / 'vless-device.log').read_text()
    idle, = re.findall(r'SustainedIdleStart seconds=120 startAt=(\d+)', device)
    idle = int(idle)
    if coverage['failed_samples'] or transfer['seconds'] != 2700 or transfer['verified_bytes'] != 2700 * 5 * 2**20:
        raise ValueError('Incomplete 45-minute load or failed resource observation')
    phases = {'load': (start, end), 'minute_42_to_44': (start+2520000, start+2640000),
              'connected_idle': (idle, idle+transfer['connected_idle_elapsed_ms'])}
    pins = directory / 'published-runtime.json'
    return dict(transfer=transfer, release=read(pins.name) if pins.exists() else None,
                gc_scope='tun2socks only, cycle attributed to the guest time at which its completion was logged',
                missing_trace_cycle_ids=trace[-1][1] - trace[0][1] + 1 - len(trace),
                tun=coverage['tun'],
                phases={key: stats(samples, trace, a, b) for key, (a, b) in phases.items()})


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('artifacts', type=Path)
    args = parser.parse_args()
    print(json.dumps(summarize(args.artifacts), indent=2, allow_nan=False))
