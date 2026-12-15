"""Report every trial, including CPU ranges and outliers."""
import json
from pathlib import Path
from statistics import fmean
import sys


def report(rows):
    if [r['ahead'] for r in rows] != [0, 16384, 16384, 0, 16384, 0, 0, 16384]:
        raise ValueError('Expected eight ABBA/BAAB readings')
    for arm in (0, 16384):
        subset = [r for r in rows if r['ahead'] == arm]
        print('ahead', arm)
        for key in ('calls', 'slow', 'small', 'big', 'cpu', 'sys', 'user', 'max_read', 'mbps'):
            values = [r[key] for r in subset]
            print(key, round(fmean(values), 6), 'range', round(min(values), 6), round(max(values), 6))
        print('mean bytes/read', sum(r['bytes'] for r in subset) / sum(r['calls'] for r in subset))
        print('peak gap_ms', max(r['gap_ms'] for r in subset))
        print('datagrams', sum(r['datagrams'] for r in subset))
    for key in ('calls', 'cpu', 'sys', 'user', 'slow'):
        a, b = [fmean(r[key] for r in rows if r['ahead'] == size) for size in (0, 16384)]
        print(key, 'delta', round(b-a, 6), 'relative', round(100*(b/a-1), 4) if a else 'NA')
    if any(r['datagrams'] != 40960 or abs(r['mbps']/41.94304-1) > 0.01 for r in rows):
        raise ValueError('Incomplete series or outside 1% of the target')


if __name__ == '__main__':
    report([json.loads(line) for line in Path(sys.argv[1]).read_text().splitlines()])
