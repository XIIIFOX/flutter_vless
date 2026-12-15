"""Offline gates for the isolated Android UDP downlink and owned process counters."""
import json
import re
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

from android_vless_resources import WORKERS
from fixtures import android_udp_mtu as mtu_pair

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


def mtu_evidence(receipt, samples, expected_mtu=4000):
    """Fail closed on fragmentation, truncation or unrelated traffic in a TUN snapshot."""
    proof = receipt['mtu_probe']
    link = proof['before']
    if (expected_mtu not in (1500, 4000) or link != proof['after'] or link['mtu'] != expected_mtu or link['index'] <= 0
            or not re.fullmatch(r'tun[0-9]+', link['name'])):
        raise ValueError('wrong or replaced active VPN interface')
    batches = proof['batches']
    if [batch['size'] for batch in batches] != [1280, expected_mtu - 48]:
        raise ValueError('missing MTU boundary case')
    checks = []
    for batch in batches:
        size = batch['size']
        if batch['requests'] != 8 or batch['replies'] != 8:
            raise ValueError('incomplete bidirectional payload check')
        if any(len(row) != 8 or any(type(x) is not int or x < 0 for x in row)
               for row in (batch['start'], batch['end'])):
            raise ValueError('invalid TUN counters')
        delta = [b - a for a, b in zip(batch['start'], batch['end'])]
        # IPv6 40 + UDP 8. An extra fragment or extension header cannot
        # satisfy both packet and byte totals, even with correct reassembly.
        expected = [8 * (size + 48), 8, 0, 0]
        if delta != expected * 2:
            raise ValueError(f'not an isolated unfragmented TUN exchange at {size} bytes: {delta}')
        checks.append(dict(payload=size, ipv6_bytes=size + 48, each_way=8,
                           rx_bytes=delta[0], tx_bytes=delta[4]))
    start, end = receipt['started_ms'], receipt['started_ms'] + receipt['elapsed_ms']
    owned = [r for r in samples if start <= r['guest_uptime_ms'] <= end and r.get('tun')]
    if len(owned) < 2 or owned[-1]['guest_uptime_ms'] - owned[0]['guest_uptime_ms'] < 45000:
        raise ValueError('missing worker-owned TUN coverage')
    for row in owned:
        tun, proc = row['tun'], row['workers']['libtun2socks.so']
        if (tun['ifname'] != link['name'] or tun['ifindex'] != link['index']
                or tun['sysfs_identity'] != owned[0]['tun']['sysfs_identity']
                or (tun['worker_pid'], tun['worker_start_ticks']) != (proc['pid'], proc['start_ticks'])):
            raise ValueError('kernel TUN identity mismatch')
    return dict(link=link, batches=checks, owned_tun_samples=len(owned))


def missing_ranges(receipt):
    ranges = receipt['first_missing_ranges']
    count = receipt['missing_ranges']
    if len(ranges) != min(20, count):
        raise ValueError('incomplete missing range sample')
    prior, total, longest = -2, 0, 0
    for first, last in ranges:
        if not (type(first) is int and type(last) is int and prior + 1 < first <= last < receipt['sent']):
            raise ValueError('invalid missing sequence range')
        prior = last
        total += last - first + 1
        longest = max(longest, last - first + 1)
    if (total + count - len(ranges) > receipt['lost'] or longest > receipt['longest_missing'] or
            (count <= 20 and (total != receipt['lost'] or longest != receipt['longest_missing']))):
        raise ValueError('inconsistent missing sequence ranges')
    return ranges


def report(path, mtu=False, expected_mtu=4000):
    def read(name):
        return json.loads((path / name).read_text())
    rows = [json.loads(v) for v in (path / 'vless-resources.jsonl').read_text().splitlines()]
    receipt = read('udp-spike.json')
    result = check_downlink(receipt, rows)
    if mtu:
        try:
            result['mtu_probe'] = mtu_evidence(receipt, rows, expected_mtu)
            if 'first_missing_ranges' in receipt:
                result['first_missing_ranges'] = missing_ranges(receipt)
        except (KeyError, TypeError, ValueError) as error:
            result['issues'].append(f'UDP MTU proof failed: {error}')
        if receipt.get('reordered') != 0:
            result['issues'].append('UDP order changed')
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


def report_pair(root):
    trials, runtimes, issues = {}, [], []
    previous_end = 0
    for trial in mtu_pair.TRIALS:
        folder = root / trial
        try:
            passed = report(folder, mtu=True, expected_mtu=int(trial[-4:]))
            phase = json.loads((folder / 'udp-spike-report.json').read_text())
            trials[trial] = {k: v for k, v in phase.items() if k != 'intervals'}
            if not passed:
                issues.append(trial + ': failed gates')
            summary = json.loads((folder / 'summary.json').read_text())
            mtu_pair.check_cleanup(folder, summary['exit_code'])
            data = json.loads((folder / 'udp-spike.json').read_text())
            if data['started_ms'] <= previous_end or data['mtu_probe']['delivery_check_failed'] != bool(summary['exit_code']):
                issues.append(trial + ': inconsistent run order or delivery verdict')
            previous_end = data['started_ms'] + data['elapsed_ms']
            missing_ranges(data)
            runtime = json.loads((folder / 'published-runtime.json').read_text())
            runtimes.append([runtime[k] for k in ('consumer', 'aar_sha256', 'entries')])
        except (KeyError, ValueError, TypeError, OSError) as error:
            issues.append(f'{trial}: {error}')
    if len(runtimes) != 2 or runtimes[0] != runtimes[1]:
        issues.append('missing or different published runtimes')
    result = dict(passed=not issues, issues=issues, trials=trials)
    (root / 'comparison.json').write_text(json.dumps(result, indent=2, allow_nan=False) + '\n')
    print('Android UDP MTU comparison:', issues or 'passed')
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

    def test_mtu_boundary_requires_wire_evidence(self):
        link = dict(name='tun0', index=18, mtu=4000)
        batches = [dict(size=size, requests=8, replies=8, start=[0]*8,
                        end=[8*(size+48), 8, 0, 0]*2) for size in (1280, 3952)]
        proof = dict(before=link, after=link.copy(), batches=batches)
        self.data['mtu_probe'] = proof
        for row in self.samples:
            worker = row['workers']['libtun2socks.so']
            row['tun'] = dict(ifname='tun0', ifindex=18, sysfs_identity='1:20',
                              worker_pid=worker['pid'], worker_start_ticks=worker['start_ticks'])
        self.assertEqual(mtu_evidence(self.data, self.samples)['batches'][1]['ipv6_bytes'], 4000)
        for key, value in (('after', dict(link, index=19)), ('before', dict(link, mtu=1500)),
                           ('batches', batches[:1]),
                           ('batches', [batches[0], dict(batches[1], requests=7)])):
            trial = dict(self.data, mtu_probe=dict(proof, **{key: value}))
            with self.assertRaises(ValueError):
                mtu_evidence(trial, self.samples)
        for field in range(8):
            batches[1]['end'][field] += 1
            with self.assertRaises(ValueError):
                mtu_evidence(self.data, self.samples)
            batches[1]['end'][field] -= 1
        self.samples[4]['tun']['sysfs_identity'] = '1:21'
        with self.assertRaises(ValueError):
            mtu_evidence(self.data, self.samples)

    def test_udp_pair_preserves_loss_and_requires_cleanup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            series = root / 'build/android-udp-mtu'
            series.parent.mkdir(parents=True)
            calls = []

            def launch(command, *, cwd, env):
                trial = env['ANDROID_UDP_MTU_TRIAL']
                calls.append(trial)
                folder = series / trial
                folder.mkdir()
                mtu = int(trial[-4:])
                status = int(mtu == 1500)
                lost = 229 * status
                start = 1000 if status else 100000
                link = dict(name='tun0', index=18, mtu=mtu)
                batches = [dict(size=k, requests=8, replies=8, start=[0]*8,
                                end=[8*(k+48), 8, 0, 0]*2) for k in (1280, mtu-48)]
                proof = dict(before=link, after=link.copy(), batches=batches, delivery_check_failed=bool(status))
                data = dict(self.data, started_ms=start, mtu_probe=proof, lost=lost, received=PLANNED-lost,
                            received_by_100ms=[PLANNED-lost], reordered=0, missing_ranges=2*status,
                            longest_missing=132*status, first_missing_ranges=[[0,131],[900,996]] if status else [])
                summary = dict(emulator='emulator-5554', exit_code=status, passed=not status,
                               last_phase='owned-udp-spike' if status else 'complete',
                               checks=[] if status else [dict(name='owned-udp-spike', passed_tests=1, skipped_tests=0)])
                runtime = dict(consumer='f'*40, aar_sha256='a'*64, entries={'libxray.so': 'ok'},
                               version='26.11.9-protect2', abi='x86_64', tun_diagnostic_overlay=False)
                for key, value in [('summary', summary), ('udp-spike', data), ('published-runtime', runtime),
                                   ('vless-resource-coverage', dict(failed_samples=0))]:
                    (folder / (key+'.json')).write_text(json.dumps(value))
                (folder / 'cleanup-verified.log').write_text('verified\n')
                rows = []
                for i, row in enumerate(self.samples):
                    proc = row['workers']['libtun2socks.so']
                    tun = dict(ifname='tun0', ifindex=18, sysfs_identity='1:20',
                               worker_pid=proc['pid'], worker_start_ticks=proc['start_ticks'])
                    rows.append(json.dumps(dict(row, guest_uptime_ms=start+i*5000, tun=tun)))
                (folder / 'vless-resources.jsonl').write_text('\n'.join(rows))
                return mock.Mock(returncode=status)

            with mock.patch.object(mtu_pair, 'ROOT', root), mock.patch.object(mtu_pair.subprocess, 'run', launch), \
                    mock.patch('builtins.print'):
                self.assertEqual(mtu_pair.run(), 1)
                self.assertEqual(calls, list(mtu_pair.TRIALS))
                self.assertFalse(report_pair(series))
            result = json.loads((series / 'comparison.json').read_text())
            self.assertEqual(result['issues'], ['01-1500: failed gates'])
            self.assertEqual(result['trials']['01-1500']['lost'], 229)
            self.assertEqual(result['trials']['01-1500']['mtu_probe']['batches'][1]['payload'], 1452)
            self.assertTrue(result['trials']['02-4000']['passed'])
            first = series / '01-1500'
            (first / 'cleanup-verified.log').write_text('incomplete')
            with self.assertRaises(ValueError):
                mtu_pair.check_cleanup(first, 1)

    def test_range_sample(self):
        data = dict(sent=1000, lost=24, missing_ranges=24, longest_missing=1,
                    first_missing_ranges=[[2*i, 2*i] for i in range(20)])
        self.assertEqual(len(missing_ranges(data)), 20)
        data['first_missing_ranges'][1] = [1, 1]
        with self.assertRaises(ValueError):
            missing_ranges(data)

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
    if len(sys.argv) == 3 and sys.argv[1] == '--report-mtu-pair':
        raise SystemExit(0 if report_pair(Path(sys.argv[2])) else 1)
    if len(sys.argv) == 3 and sys.argv[1] in ('--report', '--report-mtu'):
        raise SystemExit(0 if report(Path(sys.argv[2]), mtu=sys.argv[1] == '--report-mtu') else 1)
    unittest.main()
