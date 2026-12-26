#!/usr/bin/env python3
"""Export ten-minute and whole-hour medians from the matching sysmon table."""
import argparse
import csv
from pathlib import Path
import runpy
import statistics
import sys

export = runpy.run_path(str(Path(__file__).with_name('export-hour.py')))
require = export['require']
fields = ['physical-footprint', 'resident-size', 'compressed',
          'real-private', 'real-shared', 'anonymous']


def windows(process_xml, directory, output):
    rows = export['check']['intervals'](directory)
    samples = [row for row in export['table'](process_xml) if row['recently-died'].text != '1']
    require(len(samples) == len(rows) + 1 and
            len({int(s['pid'].text) for s in samples}) == 1 and
            all(s['process'].get('fmt', '').startswith('XrayTunnel (') for s in samples),
            'Expected the original extension trace')
    data = []
    for sample, row in zip(samples[1:], rows):
        memory = [int(sample['memory-' + key].text) for key in fields]
        require(min(memory) >= 0 and
                abs(int(sample['time'].text) * 1e-9 - row['end_s']) < 1.01e-6 and
                memory[:3] == [row[k + '_bytes'] for k in ('footprint', 'rss', 'compressed')],
                'Memory counters do not match the hour')
        data.append((row['end_s'], memory))
    writer = csv.writer(output, lineterminator='\n')
    writer.writerow(['start_s', 'end_s', 'samples'] +
                    [k.replace('-', '_') + '_median_bytes' for k in fields])
    for start, end in [(s, s + 600) for s in range(0, 3600, 600)] + [(0, 3600)]:
        segment = [values for t, values in data if start < t <= end]
        require(segment, 'Missing memory samples')
        writer.writerow([start, end, len(segment), *map(statistics.median, zip(*segment))])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('process_xml', type=Path)
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    windows(args.process_xml, args.directory, sys.stdout)
