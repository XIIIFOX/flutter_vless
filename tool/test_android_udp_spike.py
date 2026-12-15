"""Offline gates for the isolated Android UDP downlink and owned process counters."""
import json
from pathlib import Path
import sys
import unittest

from android_vless_resources import WORKERS

PLANNED = 4096 * 60


def check_downlink(receipt, samples):
    issues = []
    expected = dict(planned=PLANNED, size=1280, burst=8, rate=4096,
                    drain_limit_ms=2000, recovery_groups=32)
    if any(receipt[k] != v for k, v in expected.items()):
        raise ValueError("Unexpected downlink shape")
    sent, received = receipt['sent'], receipt['received']
    if not (0 <= received <= sent <= PLANNED and sent - received == receipt['lost']
            and PLANNED - sent == receipt['unsent']):
        raise ValueError("Inconsistent sequence accounting")
    for key, count in (('sent_by_100ms', sent), ('received_by_100ms', received)):
        if sum(receipt[key]) != count or any(x < 0 for x in receipt[key]):
            issues.append(key)
    for k in ('sender_failed', 'unsent', 'lost', 'duplicates', 'bad', 'missing_ranges', 'longest_missing'):
        if receipt[k] != 0:
            issues.append(k)
    start, elapsed = receipt['started_ms'], receipt['elapsed_ms']
    if not (start > 0 and 0 < receipt['sender_ms'] <= elapsed):
        raise ValueError("Missing or reversed load clock")
    for k in ('sender_ms', 'elapsed_ms'):
        if abs(60000 / receipt[k] - 1) > .01:
            issues.append(k)
    if receipt['max_gap_ms'] >= 1000:
        issues.append('gap >=1 s')
    load = [s for s in samples if start <= s['guest_uptime_ms'] <= start + elapsed]
    intervals = []
    for before, after in zip(load, load[1:]):
        dt = after['guest_uptime_ms'] - before['guest_uptime_ms']
        hz = after['ticks_per_second']
        if dt <= 0 or dt > 7500 or hz <= 0 or hz != before['ticks_per_second']:
            issues.append('invalid CPU interval')
            continue
        cpu, rss = {}, {}
        for role in WORKERS:
            a, b = before['workers'].get(role), after['workers'].get(role)
            if (not a or not b or (a['pid'], a['start_ticks']) != (b['pid'], b['start_ticks'])
                    or b['cpu_ticks'] < a['cpu_ticks'] or not b['rss_kib']):
                issues.append('missing or restarted ' + role)
                break
            cpu[role] = (b['cpu_ticks'] - a['cpu_ticks']) * 100000 / (hz * dt)
            rss[role] = b['rss_kib']
        else:
            intervals.append(dict(end_ms=after['guest_uptime_ms'] - start, dt_ms=dt,
                                  cpu_pct=cpu, total_cpu_pct=sum(cpu.values()), rss_kib=rss))
    covered = sum(r['dt_ms'] for r in intervals)
    if len(intervals) < 8 or covered < 45000:
        issues.append('insufficient CPU/RSS coverage')
    peak = max((x['total_cpu_pct'] for x in intervals), default=None)
    if peak is not None and peak >= 50:
        issues.append('at least one CPU interval >=50%')
    return dict(passed=not issues, issues=issues, sent=sent, unsent=receipt['unsent'],
                received=received, lost=receipt['lost'], verified_bytes=received * 1280,
                max_gap_ms=receipt['max_gap_ms'], mbit_s=received * 1280 * .008 / elapsed,
                cpu_coverage_ms=covered, peak_cpu_pct=peak,
                mean_cpu_pct=sum(x['total_cpu_pct'] * x['dt_ms'] for x in intervals) / covered if covered else None,
                intervals=intervals)


def report(path):
    def read(name):
        return json.loads((path / name).read_text())
    rows = [json.loads(v) for v in (path / 'vless-resources.jsonl').read_text().splitlines()]
    result = check_downlink(read('udp-spike.json'), rows)
    runtime = read('published-runtime.json')
    if runtime['version'] != '26.11.9-protect2' or runtime['tun_diagnostic_overlay'] or runtime['abi'] != 'x86_64':
        result['issues'].append('wrong runtime')
    summary = read('summary.json')
    if not summary['passed'] or summary['checks'] != [dict(name='owned-udp-spike', passed_tests=1, skipped_tests=0)]:
        result['issues'].append('instrumentation or cleanup failed')
    if read('vless-resource-coverage.json')['failed_samples']:
        result['issues'].append('incomplete process sampling')
    result['passed'] = not result['issues']
    (path / 'udp-spike-report.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print(json.dumps({k: v for k, v in result.items() if k != 'intervals'}))
    return result['passed']


class OwnedUdpSpikeTest(unittest.TestCase):
    def setUp(self):
        self.data = dict(started_ms=1000, elapsed_ms=60000, sender_ms=59999,
                         planned=PLANNED, rate=4096, size=1280, burst=8,
                         sent=PLANNED, received=PLANNED, unsent=0, lost=0,
                         sent_by_100ms=[PLANNED], received_by_100ms=[PLANNED],
                         recovery_groups=32, drain_limit_ms=2000, sender_failed=False,
                         duplicates=0, bad=0, missing_ranges=0, longest_missing=0, max_gap_ms=18)
        self.samples = [dict(guest_uptime_ms=1000 + i * 5000, ticks_per_second=100, workers={
            name: dict(pid=j + 10, start_ticks=20, cpu_ticks=50 * i, rss_kib=12000)
            for j, name in enumerate(WORKERS)}) for i in range(13)]

    def test_equal_traffic_and_cpu(self):
        r = check_downlink(self.data, self.samples)
        self.assertTrue(r['passed'])
        self.assertAlmostEqual(r['mbit_s'], 41.94304)
        self.assertEqual((r['peak_cpu_pct'], r['mean_cpu_pct']), (30, 30))
        self.samples[-1]['workers'][WORKERS[1]]['cpu_ticks'] += 100
        peak = check_downlink(self.data, self.samples)
        self.assertEqual(peak['peak_cpu_pct'], 50)
        self.assertFalse(peak['passed'])

    def test_incomplete_or_corrupt(self):
        for values in (dict(sent=PLANNED-1, received=PLANNED-1, unsent=1),
                       dict(received=PLANNED-1, lost=1), dict(bad=1), dict(duplicates=1),
                       dict(max_gap_ms=1000), dict(elapsed_ms=62000), dict(sender_failed=True)):
            self.assertFalse(check_downlink(dict(self.data, **values), self.samples)['passed'])
        with self.assertRaises(ValueError):
            check_downlink(dict(self.data, unsent=1), self.samples)
        self.assertFalse(check_downlink(self.data, self.samples[:5])['passed'])
        self.samples[3]['workers'][WORKERS[2]]['start_ticks'] += 1
        self.assertFalse(check_downlink(self.data, self.samples)['passed'])


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--report':
        raise SystemExit(0 if report(Path(sys.argv[2])) else 1)
    unittest.main()
