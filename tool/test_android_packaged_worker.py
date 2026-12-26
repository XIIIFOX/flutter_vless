"""Offline checks for a clean app resolving the pinned Core and patched worker."""
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from verify_android_soak_runtime import ROOT, VERSION, sha, verify_payload, worker_pins


class PackagedWorkerTest(unittest.TestCase):
    def test_reviewed_worker_sets_are_distinct(self):
        central = worker_pins('26.11.9-protect1')
        candidate = worker_pins(VERSION)
        self.assertEqual(candidate, worker_pins('26.11.9-protect3'))
        self.assertEqual(set(central), set(candidate))
        for abi in central:
            self.assertNotEqual(central[abi], candidate[abi])
        with self.assertRaises(ValueError):
            worker_pins('unreviewed')

    def test_complete_worker_set(self):
        android = ROOT / 'packages/flutter_vless_android/android'
        pins = json.loads((android / 'tun2socks.sha256.json').read_text())
        runtime = ROOT / 'android_runtime/xray_android'
        inputs = json.loads((runtime / 'runtime-inputs.sha256.json').read_text())
        self.assertEqual(set(pins), {'arm64-v8a', 'armeabi-v7a', 'x86', 'x86_64'})
        for abi, expected in pins.items():
            key = f'jniLibs/{abi}/libtun2socks.so'
            self.assertEqual(inputs[key], expected, abi)
            worker = runtime / 'src/main' / key
            self.assertEqual(sha(worker.read_bytes()), expected, abi)
        self.assertEqual(len(set(pins.values())), 4)

    def test_resolution(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            abi = 'arm64-v8a'
            plugin = root / 'packages/flutter_vless_android/android'
            plugin.mkdir(parents=True)
            pins = plugin / 'tun2socks.sha256.json'
            pins.write_text(json.dumps({abi: sha(b'current')}))
            aar, apk = root / 'core.aar', root / 'app.apk'
            stale = root / 'stale.aar'
            for path, prefix, tun in [(aar, 'jni', b'current'), (apk, 'lib', b'current'), (stale, 'jni', b'old')]:
                with zipfile.ZipFile(path, 'w') as archive:
                    archive.writestr(f'{prefix}/{abi}/libxray.so', b'xray')
                    archive.writestr(f'{prefix}/{abi}/libtun2socks.so', tun)
                    archive.writestr('assets/geoip.dat', b'ip')
                    archive.writestr('assets/geosite.dat', b'site')
            result = verify_payload(aar, apk, abi, root)
            self.assertEqual(result['libtun2socks.so']['apk_sha256'], sha(b'current'))
            self.assertEqual(result['libtun2socks.so']['aar_sha256'], sha(b'current'))
            # A matching checkout cannot hide an old worker in Maven.
            worker = root / 'android_runtime/xray_android/src/main/jniLibs' / abi / 'libtun2socks.so'
            worker.parent.mkdir(parents=True)
            worker.write_bytes(b'current')
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                verify_payload(stale, apk, abi, root)

            with zipfile.ZipFile(apk, 'a') as archive:
                with self.assertWarns(UserWarning):
                    archive.writestr(f'lib/{abi}/libtun2socks.so', b'current')
            with self.assertRaisesRegex(ValueError, 'Expected exactly one'):
                verify_payload(aar, apk, abi, root)


if __name__ == '__main__':
    unittest.main()
