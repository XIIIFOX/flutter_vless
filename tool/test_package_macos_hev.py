#!/usr/bin/env python3
"""Verify that r1 receipts and incomplete r2 checks cannot qualify a native slice."""
from pathlib import Path
import tempfile
import unittest

from package_macos_hev import R2_PATCHES, check_patch_receipt, digest, native_checks


class HevPackageTests(unittest.TestCase):
    def test_patch_receipt_binds_the_complete_r2_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            patches = [Path(tmp) / name for name in sorted(R2_PATCHES | {'old.patch'})]
            for patch in patches:
                patch.write_text(patch.name)
            lines = [digest(patch) + '  ' + patch.name for patch in patches]
            check_patch_receipt(lines, patches)
            with self.assertRaisesRegex(ValueError, 'r2 release'):
                check_patch_receipt(lines, [patches[-1]])
            for invalid in (lines[1:], [*lines, lines[0]], ['0' * 64 + '  ' + patches[0].name, *lines[1:]]):
                with self.subTest(receipt=invalid), self.assertRaisesRegex(ValueError, 'mismatched patch'):
                    check_patch_receipt(invalid, patches)

    def test_native_checks_require_each_completed_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            logs = {
                'stack.log': 'PASS bounded HEV session stack',
                'stats.log': 'PASS independent counters and reset after writer stop',
                'packets.log': 'PASS macOS shipped HEV: IPv4 TCP bulk, IPv6 TCP/UDP over IPv4 proxy, clean shutdown',
            }
            for filename, marker in logs.items():
                (root / filename).write_text(marker + '\n')
            self.assertEqual(native_checks(root), {name: digest(root / name) for name in logs})
            for filename, marker in logs.items():
                with self.subTest(filename=filename):
                    (root / filename).write_text(marker + ' incomplete\n')
                    with self.assertRaisesRegex(ValueError, filename):
                        native_checks(root)
                    (root / filename).write_text(marker + '\n')


if __name__ == '__main__':
    unittest.main()
