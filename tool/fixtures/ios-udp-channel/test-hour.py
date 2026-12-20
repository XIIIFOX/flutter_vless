"""Regression cases for the hourly phone receipt checker. No device required."""
import contextlib
import csv
import io
import json
from pathlib import Path
import runpy
import shutil
import statistics
import tempfile
import unittest

here = Path(__file__).resolve().parent
evidence = here.parents[2] / 'doc/release/evidence'
candidate = evidence / 'ios-164-2026-12-20'
report = runpy.run_path(str(here / 'check-hour.py'))['report']
exporter = runpy.run_path(str(here / 'export-hour.py'))


def read_csv(path):
    with path.open() as file:
        return list(csv.DictReader(file))


class PrivateExport(unittest.TestCase):
    def test_numeric_fields_only_and_one_verified_flow(self):
        source = json.loads((evidence / 'ios-162-2026-12-20/receipt.json').read_text())
        flow = dict(source, index=0, client='removed')
        source.update(phase='loopback-udp', stage='complete', sendErrno=0, receiveErrno=0,
                      perFlow=[flow], model='removed', path='removed', token='removed')
        output = exporter['summary'](source)
        self.assertEqual(output['received'], 14_745_600)
        self.assertNotIn('removed', json.dumps(output))
        with self.assertRaisesRegex(ValueError, 'Non-numeric'):
            exporter['summary'](dict(source, setupRTTMs='removed'))
        with self.assertRaisesRegex(ValueError, 'Inconsistent flow'):
            exporter['summary'](dict(source, perFlow=[dict(flow, received=1)]))
        with self.assertRaisesRegex(ValueError, 'socket error'):
            exporter['summary'](dict(source, sendErrno=1))

    def test_counter_deltas_resolve_references_and_reject_a_second_process(self):
        names = ['process', 'pid', 'recently-died', 'cpu-percent',
                 *exporter['time_fields'], *exporter['memory'], *exporter['events']]
        columns = ''.join(f'<col><mnemonic>{n}</mnemonic></col>' for n in names)
        first = '<p fmt="XrayTunnel (7)" id="1"/><n id="2">7</n>'
        second = '<p ref="1"/><n ref="2"/>'

        def row(process, time, user, system, events):
            values = [0, 25, time, user, system, 4096, 8192, 0, 14, *([events] * 5)]
            return '<row>' + process + ''.join(f'<n>{v}</n>' for v in values) + '</row>'

        xml = '<table>' + columns + row(first, 1, 10, 20, 1) + row(
            second, 1_000_000_001, 150_000_010, 100_000_020, 11) + '</table>'
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'process.xml'
            path.write_text(xml)
            output = io.StringIO()
            exporter['counters'](path, output)
            self.assertNotIn('XrayTunnel', output.getvalue())
            sample, = csv.DictReader(io.StringIO(output.getvalue()))
            self.assertEqual(float(sample['cpu_percent']), 25.0)
            self.assertEqual(int(sample['context_switch']), 10)
            self.assertNotIn('pid', sample)
            path.write_text(xml.replace('<n ref="2"/>', '<n>8</n>'))
            with self.assertRaisesRegex(ValueError, 'one XrayTunnel'):
                exporter['counters'](path, io.StringIO())


class ProfileEvidence(unittest.TestCase):
    def test_pilot_stacks_and_core_labels_count_the_same_samples(self):
        for name in ('component-check', 'component-check-165'):
            folder = candidate / name
            summary = json.loads((folder / 'pilot.json').read_text())
            receipt = json.loads((folder / 'receipt.json').read_text())
            self.assertEqual(summary['extension_sha256'], receipt['extension_sha256'])
            self.assertEqual(summary['sample_weight_ns'], 1_000_000)
            for marker in ('fv_tx_group', 'flv_udp_v1_rx_pop'):
                self.assertGreater(summary['markers'][marker], 0)
            stacks = read_csv(folder / 'pilot-stacks.csv')
            cores = read_csv(folder / 'pilot-cores.csv')
            expected = list(range(summary['time_start_s'], summary['time_end_s']))
            for rows in (stacks, cores):
                self.assertEqual([int(row['trace_second']) for row in rows], expected)
            counts = summary['counts']
            for key, n in counts.items():
                self.assertEqual(sum(int(row[key + '_samples']) for row in stacks), n)
            for stack, core in zip(stacks, cores):
                self.assertEqual(sum(int(stack[k + '_samples']) for k in counts),
                                 int(core['e_core_samples']) + int(core['s_core_samples']))

    def test_memory_windows_agree_with_the_original_hour(self):
        for build, folder in [(162, evidence / 'ios-162-2026-12-20'), (164, candidate)]:
            samples = exporter['check']['intervals'](folder)
            windows = read_csv(candidate / f'memory-{build}.csv')
            self.assertEqual([(int(w['start_s']), int(w['end_s'])) for w in windows],
                             [(s, s + 600) for s in range(0, 3600, 600)] + [(0, 3600)])
            for window in windows:
                segment = [r for r in samples if
                           int(window['start_s']) < r['end_s'] <= int(window['end_s'])]
                self.assertEqual(int(window['samples']), len(segment))
                for key, original in [('physical_footprint', 'footprint'),
                                      ('resident_size', 'rss'), ('compressed', 'compressed')]:
                    self.assertEqual(float(window[key + '_median_bytes']),
                                     statistics.median(r[original + '_bytes'] for r in segment))


class SignedPhoneHour(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.folder = Path(work.name) / 'record'
        shutil.copytree(evidence / 'ios-162-2026-12-20', self.folder)

    def test_delivery_alone_cannot_clear_the_162_cpu_regression(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            with self.assertRaisesRegex(ValueError, 'CPU outside target'):
                report(self.folder)
        self.assertIn('mean 76.045%', output.getvalue())
        self.assertIn('3072 intervals >= 50%', output.getvalue())

    def test_signed_164_hour_clears_the_same_delivery_and_cpu_checks(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            report(candidate)
        self.assertIn('14745600 packets', output.getvalue())
        self.assertIn('3511 intervals', output.getvalue())
        self.assertIn('mean 21.743%', output.getvalue())
        self.assertIn('p99 46.941%, peak 49.530%', output.getvalue())
        self.assertIn(' 0 intervals >= 50%', output.getvalue())

    def test_incomplete_or_corrupt_series(self):
        for file, column, expected in (
                ('intervals.csv', 'end_s', 'Non-contiguous'),
                ('intervals.csv', 'user_ns', 'CPU differs'),
                ('delivery.csv', 'packets_0ms', 'Incomplete packet counters')):
            with self.subTest(file=file, column=column):
                path = self.folder / file
                saved = path.read_bytes()
                with path.open() as f:
                    rows = list(csv.reader(f))
                rows[10][rows[0].index(column)] = '0'
                with path.open('w', newline='') as f:
                    csv.writer(f).writerows(rows)
                with self.assertRaisesRegex(ValueError, expected):
                    report(self.folder)
                path.write_bytes(saved)

    def test_one_second_without_packets_across_adjacent_rows(self):
        path = self.folder / 'delivery.csv'
        with path.open() as f:
            rows = list(csv.reader(f))
        # Five empty bins on each side of the row boundary, followed
        # by a compensating burst. Both one-second rows stay nonempty.
        dropped = 0
        for row, start in ((rows[5], 6), (rows[6], 1)):
            dropped += sum(map(int, row[start:start + 5]))
            row[start:start + 5] = ['0'] * 5
        rows[6][6] = str(int(rows[6][6]) + dropped)
        with path.open('w', newline='') as f:
            csv.writer(f).writerows(rows)
        with self.assertRaisesRegex(ValueError, 'One second without packets'):
            report(self.folder)

    def test_cannot_mix_an_hour_with_a_different_signed_extension(self):
        shutil.copy(candidate / 'binaries.json', self.folder)
        with self.assertRaisesRegex(ValueError, 'Extension differs'):
            report(self.folder)

    def test_complete_delivery_with_interrupted_usb_trace_is_inconclusive(self):
        with self.assertRaisesRegex(ValueError, 'Partial trace'):
            report(candidate / 'comparison-163')

    def test_no_hidden_loss_or_partial_cpu_capture(self):
        path = self.folder / 'receipt.json'
        record = json.loads(path.read_text())
        for key, value, failure in (
                ('lost', 1, 'Unexpected lost'),
                ('lost', False, 'Unexpected lost'),
                ('partialTrace', True, 'Partial trace'),
                ('maxGapMs', 1000, 'Delivery gap'),
                ('restored', False, 'Expected restored')):
            with self.subTest(field=key):
                path.write_text(json.dumps({**record, key: value}))
                with self.assertRaisesRegex(ValueError, failure):
                    report(self.folder)


if __name__ == '__main__':
    unittest.main()
