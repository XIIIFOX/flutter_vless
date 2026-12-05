#!/usr/bin/env python3
import argparse
import csv
import json
from pathlib import Path


COUNTERS = ('gc_cycles', 'gc_cpu_seconds', 'gc_mark_assist_cpu_seconds', 'gc_mark_dedicated_cpu_seconds',
            'gc_mark_idle_cpu_seconds', 'go_cpu_total_seconds', 'go_cpu_idle_seconds', 'heap_allocated_total_bytes')
GAUGES = ('memory_limit_bytes', 'gogc', 'runtime_memory_bytes', 'heap_live_bytes', 'heap_goal_bytes',
          'heap_scannable_bytes', 'stack_scannable_bytes', 'goroutines', 'gomaxprocs')
KEYS = ('uptime_ns', 'pid', 'generation')


def load(csv_path, go_path):
    with csv_path.open(newline='') as stream:
        resources = [dict((key, int(value)) for key, value in row.items()) for row in csv.DictReader(stream)]
    go = {}
    with go_path.open() as stream:
        for line in stream:
            record = json.loads(line)
            key = tuple(record[name] for name in KEYS)
            if key in go or set(COUNTERS + GAUGES + ('gc_limiter_last_enabled_cycle',)) - record['go'].keys():
                raise ValueError('Invalid Go metric record')
            go[key] = record['go']
    united = [(proc, go[ids]) for proc in resources if (ids := tuple(proc[name] for name in KEYS)) in go]
    return united, len(resources), len(go)


def summarize(data):
    eligible = []
    for (a, ga), (b, gb) in zip(data, data[1:]):
        seconds = (b['uptime_ns'] - a['uptime_ns']) / 1e9
        if (b['pid'], b['generation']) == (a['pid'], a['generation']) and 0 < seconds <= 10 and b['cpu_us'] >= a['cpu_us'] and all(gb[k] >= ga[k] for k in COUNTERS):
            eligible.append((seconds, b['cpu_us'] - a['cpu_us'], {k: gb[k]-ga[k] for k in COUNTERS}))
    duration = sum(w[0] for w in eligible)
    if not duration:
        return {'observedRows': len(data), 'windows': 0}
    totals = {k: sum(w[2][k] for w in eligible) for k in COUNTERS}
    busy = totals['go_cpu_total_seconds'] - totals['go_cpu_idle_seconds']
    return {'observedRows': len(data), 'windows': len(eligible), 'seconds': duration,
            'processCPUOneCorePct': sum(w[1] for w in eligible) / duration / 10_000,
            'goGCCPUOneCoreEstimatePct': 100 * totals['gc_cpu_seconds'] / duration,
            'goAssistCPUOneCoreEstimatePct': 100 * totals['gc_mark_assist_cpu_seconds'] / duration,
            'gcShareOfGoBusyEstimatePct': 100 * totals['gc_cpu_seconds'] / busy if busy > 0 else None,
            'gcCyclesPerMinute': 60 * totals['gc_cycles'] / duration,
            'heapAllocatedBytesPerSecond': totals['heap_allocated_total_bytes'] / duration,
            'limiterLastEnabledCycle': data[-1][1]['gc_limiter_last_enabled_cycle'],
            'gauges': {k: {'min': min(g[k] for _,g in data), 'max': max(g[k] for _,g in data)} for k in GAUGES}}


parser = argparse.ArgumentParser()
parser.add_argument('resources', type=Path)
parser.add_argument('runtime', type=Path)
parser.add_argument('--receipt', type=Path)
parser.add_argument('--require-mobile-limit', action='store_true')
args = parser.parse_args()
rows, proc_count, go_count = load(args.resources,args.runtime)
if not rows:
    raise SystemExit('No samples share exact monotonic time and process generation')
ready = [(proc, go) for proc, go in rows if proc['ready'] == 1 and proc['hev_running'] == 1]
if args.require_mobile_limit and (not ready or any(go['memory_limit_bytes'] != 30 * 1024**2 for _, go in ready)):
    raise SystemExit('Expected the original 30 MiB in every ready HEV sample')
report = {'processSamples': proc_count, 'goSamples': go_count, 'matchingSamples': len(rows),
          'session': summarize(rows), 'readySession': summarize(ready)}
if args.receipt:
    receipt=json.loads(args.receipt.read_text())
    start,end=receipt['transferStartedAt'],receipt['transferEndedAt']
    intervals = [('first60', start, min(start + 60, end)), ('last60', max(start, end - 60), end),
                 ('at42to44', start + 2520, min(start + 2640, end))]
    if end - start >= 2700:
        intervals.extend((f'minutes{minute}to{minute + 15}', start + minute * 60, start + (minute + 15) * 60)
                         for minute in (0, 15, 30))
    for name, lo, hi in intervals:
        report[name] = summarize([(proc, go) for proc, go in rows if lo <= proc['uptime_ns'] / 1e9 <= hi])
print(json.dumps(report,indent=2))
