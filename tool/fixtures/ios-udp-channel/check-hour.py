#!/usr/bin/env python3
"""Replay one signed iPhone UDP hour from anonymized receipt and counter files."""
import argparse
import csv
import json
import math
from pathlib import Path
import re
import statistics

SECONDS = 3600
PACKETS = 4096 * SECONDS
MIB = 1024 * 1024


def require(condition, message):
    if not condition:
        raise ValueError(message)


def delivery(directory):
    receipt = json.loads((directory / 'receipt.json').read_text())
    digest = receipt['extension_sha256']
    require(re.fullmatch('[a-f0-9]{64}', digest), 'Invalid extension digest')
    binaries = directory / 'binaries.json'
    if binaries.exists():
        require(digest == json.loads(binaries.read_text())['extension_sha256'],
                'Extension differs from recorded build')
    for key, expected in {
        'loopbackTransport': 'ws-tls-udp', 'udpFlows': 1, 'payloadSize': 1280,
        'rate': 4096, 'burst': 8, 'planned': PACKETS, 'sent': PACKETS,
        'received': PACKETS, 'verifiedBytes': 1280 * PACKETS, 'udpStep': 'verified',
        'lost': 0, 'unsent': 0, 'reordered': 0, 'badPackets': 0,
        'duplicates': 0, 'wrongClient': 0, 'missingRanges': 0,
    }.items():
        require(type(receipt[key]) is type(expected) and receipt[key] == expected,
                f'Unexpected {key}: {receipt[key]}')
    for key in ('exact', 'rateOK', 'restored', 'disconnected'):
        require(receipt[key] is True, f'Expected {key}')
    require(abs(receipt['seconds'] - SECONDS) < 1, 'Wrong load duration')
    mbps = receipt['verifiedBytes'] * 8e-6 / receipt['seconds']
    require(math.isclose(mbps, receipt['mbps']) and mbps >= 41.93, 'Delivery rate')
    require(0 < receipt['maxGapMs'] < 1000, 'Delivery gap')
    require(0 < receipt['maxSendGapMs'] < 1000, 'Sender gap')
    require(not receipt.get('partialTrace'), 'Partial trace')
    seconds = packet_bins(directory / 'delivery.csv', receipt.get('drainPackets', 0))
    if 'sentAfterHour' in receipt or (directory / 'offered.csv').exists():
        packet_bins(directory / 'offered.csv', receipt['sentAfterHour'])
    return receipt, seconds


def packet_bins(path, tail):
    require(type(tail) is int and tail >= 0, 'Invalid drain count')
    seconds = []
    empty = 0
    with path.open() as file:
        reader = csv.reader(file)
        require(next(reader) == ['second'] + [f'packets_{i * 100}ms' for i in range(10)],
                'Unexpected bin columns')
        for index, row in enumerate(reader):
            values = list(map(int, row))
            require(len(values) == 11 and values[0] == index and min(values[1:]) >= 0,
                    f'Invalid packet bin at {index}')
            # A second of silence can straddle two rows. A later burst
            # preserves the count but cannot compensate for this gap.
            for packets in values[1:]:
                empty = empty + 1 if packets == 0 else 0
                require(empty < 10, f'One second without packets in {path.name} at {index}')
            seconds.append(values[1:])
    require(len(seconds) == SECONDS and sum(map(sum, seconds)) + tail == PACKETS,
            'Incomplete packet counters')
    return seconds


def intervals(directory):
    rows = []
    end = None
    with (directory / 'intervals.csv').open() as file:
        for record in csv.DictReader(file):
            row = {k: int(v) for k, v in record.items()
                   if k not in ('end_s', 'cpu_percent', 'sysmon_percent')}
            width = row['width_ns'] * 1e-9
            require(min(row.values()) >= 0 and 0.5 < width < 1.5, 'Invalid interval')
            require(row['footprint_bytes'] and row['rss_bytes'] and row['threads'],
                    'Missing process counters')
            row['end_s'] = float(record['end_s'])
            start = row['end_s'] - width
            # The export rounds each independent interval end to microseconds.
            if end is None:
                require(-1e-6 <= start < 1.5, 'Missing trace start')
            else:
                require(abs(start - end) < 1.01e-6, 'Non-contiguous trace')
            end = row['end_s']
            require(abs(cpu([row]) - float(record['cpu_percent'])) <= 0.0000051,
                    'CPU differs from time deltas')
            rows.append(row)
    require(rows and end >= SECONDS - 1.5, 'Missing trace end')
    require(sum(r['width_ns'] for r in rows if r['end_s'] <= SECONDS) >= (SECONDS - 3) * 1e9,
            'Insufficient coverage of first hour')
    return rows


def cpu(rows, *counters):
    counters = counters or ('user_ns', 'system_ns')
    return 100 * sum(row[key] for row in rows for key in counters) / sum(
        row['width_ns'] for row in rows)


def p99(values):
    return sorted(values)[math.ceil(len(values) * 0.99) - 1]


def median(rows, key):
    return statistics.median(row[key] for row in rows) / MIB


def report(directory):
    receipt, bins = delivery(directory)
    all_rows = intervals(directory)
    rows = [r for r in all_rows if r['end_s'] <= SECONDS]
    one = [cpu([r]) for r in rows]
    peak = rows[one.index(max(one))]
    rolling = [cpu(rows[i:i+5]) for i in range(len(rows) - 4)]
    print(f"{receipt['mbps']:.6f} Mbit/s, {receipt['received']} packets, "
          f"max gap {receipt['maxGapMs']:.3f} ms, "
          f"{sum(x == 0 for s in bins for x in s)} empty 100 ms bins")
    print(f"Trace {len(rows)} intervals, {len(all_rows) - len(rows)} tail, "
          f"{sum(r['width_ns'] for r in rows)*1e-9:.3f} s, "
          f"mean {cpu(rows):.3f}%, including tail {cpu(all_rows):.3f}%")
    crossings = sum(x >= 50 for x in one)
    print(f"p99 {p99(one):.3f}%, peak {max(one):.3f}% "
          f"over {peak['width_ns']*1e-9:.3f} s ending {peak['end_s']:.3f} s, "
          f"{crossings} interval{'s' if crossings != 1 else ''} >= 50%")
    print(f"Five samples, disjoint p99 {p99(rolling[::5]):.3f}%, "
          f"rolling peak {max(rolling):.3f}%")
    for key in ('footprint_bytes', 'rss_bytes'):
        print(f"{key} in MiB, first/last 60 medians {median(rows[:60], key):.2f} / "
              f"{median(rows[-60:], key):.2f}, peak {max(r[key] for r in all_rows)/MIB:.2f}")
    print('minutes | packets | user | system | total | peak | >=50 / n | footprint | RSS')
    for t in range(0, SECONDS, 600):
        window = [r for r in rows if t < r['end_s'] <= t + 600]
        values = [cpu([r]) for r in window]
        print(f"| {t//60}–{t//60+10} | {sum(map(sum, bins[t:t+600])):,} | "
              f"{cpu(window, 'user_ns'):.2f} | {cpu(window, 'system_ns'):.2f} | "
              f"{cpu(window):.2f} | {max(values):.2f} | "
              f"{sum(v >= 50 for v in values)} / {len(window)} | "
              f"{median(window, 'footprint_bytes'):.2f} | {median(window, 'rss_bytes'):.2f} |")
    # Flag even an isolated spike for review. Only human review can clear it.
    require(cpu(rows) < 35 and p99(one) < 50 and p99(rolling[::5]) < 50,
            'CPU outside target')
    require(max(one) < 50, 'Review peak against the performance criteria')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    try:
        report(parser.parse_args().directory)
    except (ValueError, KeyError, TypeError, StopIteration, FileNotFoundError) as error:
        raise SystemExit(f'Check failed: {error}')
