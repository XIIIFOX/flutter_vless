"""Offline checks for a clean app resolving the pinned Core and patched worker."""
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from verify_android_soak_runtime import ROOT, sha, verify_payload


class PackagedWorkerTest(unittest.TestCase):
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
            worker = root / 'android_runtime/xray_android/src/main/jniLibs' / abi / 'libtun2socks.so'
            worker.parent.mkdir(parents=True)
            worker.write_bytes(b'current')
            plugin = root / 'packages/flutter_vless_android/android'
            plugin.mkdir(parents=True)
            (plugin / 'tun2socks.sha256.json').write_text(json.dumps({abi: sha(worker.read_bytes())}))
            aar, apk = root / 'core.aar', root / 'app.apk'
            for path, prefix, tun in [(aar, 'jni', b'old'), (apk, 'lib', worker.read_bytes())]:
                with zipfile.ZipFile(path, 'w') as archive:
                    archive.writestr(f'{prefix}/{abi}/libxray.so', b'xray')
                    archive.writestr(f'{prefix}/{abi}/libtun2socks.so', tun)
                    archive.writestr('assets/geoip.dat', b'ip')
                    archive.writestr('assets/geosite.dat', b'site')
            result = verify_payload(aar, apk, abi, root)
            self.assertEqual(result['libtun2socks.so']['apk_sha256'], sha(b'current'))
            self.assertEqual(result['libtun2socks.so']['aar_sha256'], sha(b'old'))
            worker.write_bytes(b'old')
            with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                verify_payload(aar, apk, abi, root)


if __name__ == '__main__':
    unittest.main()
