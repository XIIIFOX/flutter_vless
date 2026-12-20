"""Regression cases for the hourly phone receipt checker. No device required."""
import contextlib
import csv
import io
import json
from pathlib import Path
import runpy
import shutil
import tempfile
import unittest

here = Path(__file__).resolve().parent
evidence = here.parents[2] / 'doc/release/evidence'
report = runpy.run_path(str(here / 'check-hour.py'))['report']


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

    def test_no_hidden_loss_or_partial_cpu_capture(self):
        path = self.folder / 'receipt.json'
        record = json.loads(path.read_text())
        for key, value, failure in (
                ('lost', 1, 'Unexpected lost'),
                ('partialTrace', True, 'Partial trace'),
                ('maxGapMs', 1000, 'Delivery gap'),
                ('restored', False, 'Expected restored')):
            with self.subTest(field=key):
                path.write_text(json.dumps({**record, key: value}))
                with self.assertRaisesRegex(ValueError, failure):
                    report(self.folder)


if __name__ == '__main__':
    unittest.main()
