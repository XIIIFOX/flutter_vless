"""Reconstruct retained bytes on an unbroken published-archive transfer."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from statistics import median

from intel_history import require


def schedule():
    for phase, size in [('first_connection', 288000), ('reconnected', 800)]:
        yield phase, 0, 'setup', 'ready'
        for part, start in enumerate(range(0, size, 72000)):
            end = min(start+72000, size)
            scope = 'window' if part % 2 or size == 800 else 'quarter'
            yield phase, start, scope, 'begin'
            for i in range(start+4800, end, 4800):
                yield phase, i, scope, 'minute'
            yield phase, end, scope, 'before_drain'
            yield phase, end, scope, 'after_drain'
        yield phase, size, 'stopped', 'stop'
        yield phase, size, 'stopped', 'idle'


def validate(samples):
    require([(r['phase'], r['blocks'], r['scope'], r['point']) for r in samples] == list(schedule()),
            'missing or misordered memory measurements')
    require(all(r['complete'] and r['rss_bytes'] > 0 and r['malloc_in_use_bytes'] > 0 for r in samples),
            'incomplete memory walk')
    for a, b in zip(samples, samples[1:]):
        require(b['uptime_s'] > a['uptime_s'], 'non-increasing clock')
        if b['point'] == 'idle':
            require(b['uptime_s'] - a['uptime_s'] >= 14.99, 'truncated idle observation')


def differences(first, last, keys):
    return {k:last[k]-first[k] for k in keys}


def control(samples):
    require([(s['window'], s['drained']) for s in samples] ==
            [(n, False) for n in range(0, 721, 180)] + [(720, True)], 'unmatched receipt observations')
    keys = ('in_use', 'blocks', 'reserved', 'rss')
    return dict(from_15_to_60=differences(samples[1], samples[4], keys),
                after_drain_vs_start=differences(samples[0], samples[-1], keys), samples=samples)


def summarize(samples):
    validate(samples)
    quarters = []
    fields = ('malloc_in_use_bytes','malloc_blocks','malloc_allocated_bytes','rss_bytes',
              'footprint_bytes','internal_bytes','compressed_bytes')
    for q in range(4):
        start = 1+17*q
        group = samples[start:start+17]
        first, before, after = group[0], group[-2], group[-1]
        quarters.append(dict(scope=first['scope'], quarter=q+1,
            growth=differences(first, before, fields),
            after_drain=differences(first, after, fields),
            freed_bytes=before['malloc_in_use_bytes']-after['malloc_in_use_bytes'],
            median_minute_growth_bytes=median(b['malloc_in_use_bytes']-a['malloc_in_use_bytes']
                                              for a,b in zip(group,group[1:-1]))))
    return quarters


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, help='extracted Actions artifact root')
    parser.add_argument('prefix', type=Path)
    args = parser.parse_args()
    base = args.folder/'vision-normal'
    hashes = {}
    def load(name):
        raw = (base/name).read_bytes()
        hashes[name] = hashlib.sha256(raw).hexdigest()
        return json.loads(raw)
    native = load('native-tcp-utun.json')
    require(native['exact_transfer_verified'] and native['worker_lifecycle_verified'] and
            native['exact_owned_host_route_restored'] and native['vision']['verified'] and
            [r['verified_bytes'] for r in native['phases']] == [18874368000,52428800], 'bad transfer')
    samples = load('memory.json')
    quarters = summarize(samples)
    controls = {f'{mode}_{scope}':control(load(f'receipts-{mode}-{scope}.json'))
                for mode in ('both','adapter','perf') for scope in ('pooled','unpooled')}
    metrics = native['phases'][0]['go_runtime_windows']
    require(len(metrics) == 60, 'missing minute samples')
    rows = []
    for sample in samples:
        row = {k:v for k,v in sample.items() if k != 'tags'}
        if row['phase']=='first_connection' and row['point'] in ('minute','before_drain'):
            point = metrics[row['blocks']//4800-1]
            row.update({k:point[k] for k in ('elapsed_s','heap_live_bytes','runtime_memory_bytes',
                                             'gc_cycles','goroutines')})
        rows.append(row)
    result = dict(arch=native['runner_arch'], quarters=quarters, controls=controls, sources=hashes)
    args.prefix.parent.mkdir(exist_ok=True, parents=True)
    args.prefix.with_suffix('.json').write_text(json.dumps(result, indent=2, allow_nan=False)+'\n')
    with args.prefix.with_suffix('.csv').open('w',newline='') as stream:
        writer = csv.DictWriter(stream, list(dict.fromkeys(k for row in rows for k in row)), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    print(result['arch'], 'malloc in-use change / freed at drain, KiB',
          [(r['scope'],round(r['growth']['malloc_in_use_bytes']/1024),round(r['freed_bytes']/1024))
           for r in quarters])


if __name__ == '__main__':
    main()
