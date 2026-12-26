"""File-only published-byte and workflow controls; never execute a Core binary."""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import call, patch
import zipfile

import install_published_runtime as subject


class PublishedRuntime(unittest.TestCase):
    def setUp(self):
        pe = bytearray(128)
        pe[:2] = b'MZ'; pe[60:64] = (64).to_bytes(4, 'little'); pe[64:70] = b'PE\0\0\x64\x86'
        self.files = {'xray.exe': bytes(pe), 'geoip.dat': b'full geoip',
                      'geosite.dat': b'full geosite', 'LICENSE.xray-core': b'license'}
        packed = io.BytesIO()
        with zipfile.ZipFile(packed, 'w', zipfile.ZIP_DEFLATED) as target:
            for name, data in self.files.items(): target.writestr(name, data)
        self.archive = packed.getvalue()
        self.doc = dict(success=True, head=subject.PRODUCER_HEAD, platform='windows-amd64',
                        core='26.12.22', core_version='v1.260327.1-0.20261222153708-cb0b20ee851d',
                        module_sum='h1:fKiNm8MvviHMyYHbkBGort9bV0C5zzbIeDYP7h1Inaw=', go_version='go1.27.5',
                        core_commit=subject.CORE_COMMIT, runtime_revision='26.12.22-r1',
                        archive=subject.ARCHIVE, archive_sha256=hashlib.sha256(self.archive).hexdigest(),
                        files_sha256={name: hashlib.sha256(data).hexdigest() for name, data in self.files.items()},
                        lifetime_patch_scope=list(subject.LIFETIME_PATCH_SCOPE),
                        xhttp_listener_cleanup_applied=True,
                        xhttp_listener_cleanup_patch_sha256=subject.XHTTP_PATCH_SHA256,
                        xhttp_listener_cleanup_source_sha256=subject.XHTTP_SOURCE_SHA256,
                        source_sha256={subject.XHTTP_PATCH: subject.XHTTP_PATCH_SHA256,
                                       subject.PROBE_PATCH: subject.PROBE_PATCH_SHA256},
                        balancer_diagnostics_capabilities={'stage': 'capabilities', 'code': 0, 'capability': 1},
                        capabilities={'stage': 'capabilities', 'code': 0, 'managed_service_lifetimes': 7})
        self.manifest = json.dumps(self.doc).encode()
        pins = patch.multiple(subject, ZIP_SHA256=self.doc['archive_sha256'],
                              CORE_SHA256=self.doc['files_sha256']['xray.exe'],
                              MANIFEST_SHA256=hashlib.sha256(self.manifest).hexdigest())
        pins.start(); self.addCleanup(pins.stop)

    def test_exact_pinned_archive_preserves_all_public_files(self):
        with patch.object(subject.subprocess, 'run', side_effect=AssertionError('no execution')):
            manifest, files = subject.verify(self.archive, self.manifest)
        self.assertEqual(files, self.files)
        self.assertEqual(manifest, self.doc)

    def test_byte_tampering_refuses_before_install_or_execution(self):
        for archive, manifest in [(self.archive + b'x', self.manifest), (self.archive, self.manifest + b' ')]:
            with self.subTest(archive=archive == self.archive), self.assertRaises(ValueError):
                subject.verify(archive, manifest)

    def test_pinned_metadata_must_match_release_and_extracted_files(self):
        changes = [{'go_version': 'go1.26.0'}, {'core_version': 'stale'}, {'module_sum': 'wrong'},
                   {'head': 'b' * 40}, {'core': '26.10.31'}, {'runtime_revision': '26.11.9-r2'},
                   {'archive_sha256': 'b' * 64}, {'files_sha256': dict(self.doc['files_sha256'], **{'geoip.dat': 'b' * 64})},
                   {'capabilities': {'stage': 'capabilities', 'code': False, 'managed_service_lifetimes': 7}},
                   {'balancer_diagnostics_capabilities': {'stage': 'capabilities', 'code': 0, 'capability': True}},
                   {'balancer_diagnostics_capabilities': {}}]
        for change in changes:
            document = json.dumps(dict(self.doc, **change)).encode()
            with self.subTest(change=change), patch.object(subject, 'MANIFEST_SHA256', hashlib.sha256(document).hexdigest()), self.assertRaises(ValueError):
                subject.verify(self.archive, document)

    def test_cleanup_claim_cannot_be_missing_untyped_or_from_another_source(self):
        changes = [{'lifetime_patch_scope': subject.LIFETIME_PATCH_SCOPE[:-1]},
                   {'xhttp_listener_cleanup_applied': False}, {'xhttp_listener_cleanup_applied': 1},
                   {'xhttp_listener_cleanup_patch_sha256': '0'*64},
                   {'xhttp_listener_cleanup_source_sha256': '0'*64}, {'source_sha256': {}},
                   {'source_sha256': {subject.XHTTP_PATCH: subject.XHTTP_PATCH_SHA256}}]
        for change in changes:
            document = json.dumps(dict(self.doc, **change)).encode()
            with self.subTest(change=change), patch.object(subject, 'MANIFEST_SHA256', hashlib.sha256(document).hexdigest()), self.assertRaisesRegex(ValueError, 'cleanup provenance'):
                subject.verify(self.archive, document)
        missing = dict(self.doc); del missing['xhttp_listener_cleanup_applied']
        document = json.dumps(missing).encode()
        with patch.object(subject, 'MANIFEST_SHA256', hashlib.sha256(document).hexdigest()), self.assertRaisesRegex(ValueError, 'cleanup provenance'):
            subject.verify(self.archive, document)

    def test_host_cannot_install_or_execute_a_core(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder) / 'absent'
            with patch.object(subject.sys, 'platform', 'darwin'), patch.object(subject.subprocess, 'run') as child:
                with self.assertRaisesRegex(ValueError, 'Windows CI'):
                    subject.install(directory, self.archive, self.manifest)
            child.assert_not_called(); self.assertFalse(directory.exists())

    def test_install_probes_actual_version_and_capability_then_records_public_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = Path(folder)
            version = b'Xray 26.12.22 (Xray, Penetrates Everything.) Custom (fixture)\r\n'
            with patch.object(subject.sys, 'platform', 'win32'), \
                    patch.object(subject.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, version, b'')) as child, \
                    patch.object(subject, 'capabilities', side_effect=[
                        self.doc['capabilities'], self.doc['balancer_diagnostics_capabilities']]) as capability:
                result = subject.install(directory, self.archive, self.manifest)
            self.assertEqual(child.call_args.args[0], [str(directory/'xray.exe'), 'version'])
            self.assertEqual(child.call_args.kwargs['timeout'], 10)
            self.assertEqual(capability.call_args_list, [
                call(directory/'xray.exe'), call(directory/'xray.exe', 'native-balancer')])
            self.assertEqual(result['balancer_diagnostics_capabilities'], self.doc['balancer_diagnostics_capabilities'])
            self.assertEqual(result['core_sha256'], hashlib.sha256(self.files['xray.exe']).hexdigest())
            self.assertEqual(result['runtime_source'], 'published')
            self.assertEqual(result['producer_head'], subject.PRODUCER_HEAD)
            self.assertEqual(result['lifetime_patch_scope'], subject.LIFETIME_PATCH_SCOPE)
            self.assertIs(result['xhttp_listener_cleanup_applied'], True)
            self.assertEqual(result['xhttp_listener_cleanup_source_sha256'], subject.XHTTP_SOURCE_SHA256)
            self.assertEqual(json.loads((directory/'published-runtime-results.json').read_text()), result)
            self.assertEqual((directory/'published-runtime-manifest-results.json').read_bytes(), self.manifest)
            for name, data in self.files.items(): self.assertEqual((directory/name).read_bytes(), data)

    def test_old_prefix_or_failed_version_never_reaches_capability_or_success_receipt(self):
        for output in [b'Xray 26.10.31 (old)', b'Xray 26.12.220 (prefix)', b'Xray 26.12.22-custom (suffix)', b'']:
            with tempfile.TemporaryDirectory() as folder:
                directory = Path(folder)
                with patch.object(subject.sys, 'platform', 'win32'), \
                        patch.object(subject.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0, output, b'')), \
                        patch.object(subject, 'capabilities') as capability, self.assertRaises(ValueError):
                    subject.install(directory, self.archive, self.manifest)
                capability.assert_not_called()
                self.assertFalse((directory/'published-runtime-results.json').exists())


class PublishedWorkflow(unittest.TestCase):
    def test_fixed_public_asset_identity(self):
        self.assertEqual(subject.TAG, 'xray-windows-v26.12.22-r1')
        self.assertEqual(subject.ZIP_SHA256, 'ac122dae05eac8bab93c932507189fc2601606e306d8c77e0b90cfe89f42045f')
        self.assertEqual(subject.CORE_SHA256, 'b91586a41b30c025300482467aa252db980a0e85e1781a6de21f0140c8d1bfc5')
        self.assertEqual(subject.MANIFEST_SHA256, '9e794e0e26f793dc5f45adfe711ce5fa8c5a7f3170f8b307b54f5294933cb59a')
        self.assertEqual(subject.PRODUCER_HEAD, '05b40410badcd5f1b1b64cde2b06e45393fc3256')
        self.assertEqual(subject.XHTTP_SOURCE_SHA256, 'd5d71ee1674d846969612c45e38f84dfbe3936afce4926acbeacbf6d97ee6e6e')

    def test_published_mode_never_builds_or_repackages_the_runtime(self):
        text = (Path(__file__).resolve().parents[2]/'.github/workflows/windows-runtime.yml').read_text()
        self.assertIn('options: [build, published]', text)
        self.assertIn('default: build', text)
        steps = text.split('\n      - ')
        for marker in ['uses: actions/setup-go@v6', 'name: Build unpublished routing runtime',
                       'name: Package the exact managed Core', 'name: Upload the newly built managed runtime']:
            matching = [step for step in steps if step.startswith(marker)]
            self.assertEqual(len(matching), 1, marker)
            self.assertIn("if: ${{ inputs.runtime_source != 'published' }}", matching[0])
        install = next(step for step in steps if step.startswith('name: Install the checksum-pinned published managed runtime'))
        self.assertIn("if: ${{ inputs.runtime_source == 'published' }}", install)
        self.assertIn('python tool/windows/install_published_runtime.py --directory build/windows-runtime', install)
        self.assertLess(text.index('name: Install the checksum-pinned published managed runtime'),
                        text.index('name: Build and run native configuration'))
        for name in ['build-and-proxy:', 'example-build:', 'vpn-routing:']:
            self.assertIn('\n  '+name, text)
        self.assertEqual(text.count('os: [windows-2022, windows-2025]'), 3)
        self.assertIn('Copy-Item build/windows-runtime/xray.exe build/windows-runtime/xray-official.exe', text)

    def test_source_bundle_matches_setup_and_the_qualified_candidate(self):
        import release_ipv6_udp as udp
        setup = Path(__file__).resolve().parents[2] / 'lib/src/setup'
        text = (setup / 'windows.dart').read_text(encoding='utf-8')
        archive = setup / 'windows/tun2socks-windows-amd64.zip'
        root = setup.parents[2]
        self.assertIn('!' + archive.relative_to(root).as_posix(),
                      (root / '.pubignore').read_text(encoding='utf-8').splitlines())
        self.assertIn(udp.digest(archive), text)
        with zipfile.ZipFile(archive) as packed:
            self.assertEqual(packed.namelist(), ['tun2socks.exe', 'LICENSE.tun2socks'])
            self.assertEqual(hashlib.sha256(packed.read('tun2socks.exe')).hexdigest(), udp.GUARDED_TUN)
            self.assertIn(hashlib.sha256(packed.read('LICENSE.tun2socks')).hexdigest(), text)
        self.assertIn(udp.GUARDED_TUN, text)
        self.assertIn(udp.PINNED['tun2socks.exe'], text)

    def test_only_the_explicit_pressure_candidate_can_replace_tun2socks(self):
        text = (Path(__file__).resolve().parents[2]/'.github/workflows/windows-runtime.yml').read_text()
        steps = text.split('\n      - ')
        gate = "if: inputs.udp_worker == 'guard' && inputs.runtime_source == 'published'"
        self.assertIn('options: [published, pair, candidate, trace, guard]\n        default: published', text)
        guarded = [step for step in steps if gate in step]
        self.assertEqual(len(guarded), 4)
        self.assertIn('uses: actions/setup-go@v6', guarded[0])
        self.assertIn("go-version: '1.27.5'", guarded[0])
        self.assertIn('python third_party/tun2socks-windows/pressure.py', guarded[1])
        copy = 'Copy-Item build/tun-guard/tun2socks.exe build/windows-runtime/tun2socks.exe'
        self.assertEqual(text.count(copy), 1)
        self.assertLess(guarded[1].index("udp.verify_release(Path('build/windows-runtime'))"),
                        guarded[1].index(copy))
        self.assertLess(guarded[1].index(copy),
                        guarded[1].index("udp.verify_release(Path('build/windows-runtime'), 'guard')"))
        self.assertIn('--verify-bundle lib/src/setup/windows/tun2socks-windows-amd64.zip', guarded[1])
        self.assertIn('build/tun-guard/manifest.json', guarded[2])
        self.assertIn('archive.Hash -ne $expected.setup_archive_sha256', guarded[3])
        self.assertNotIn('Copy-Item', guarded[3])
        self.assertNotIn('build/windows-runtime/tun2socks.exe windows/xray', text)
        self.assertIn('if (Test-Path "$stage/.custom-runtime")', text)
        self.assertIn('$expected.notices_sha256', text)
        self.assertIn("if: inputs.udp_worker != 'guard' && inputs.runtime_source == 'published'", text)
        self.assertEqual(text.count('uses: actions/setup-go@v6'), 3)


if __name__ == '__main__': unittest.main()
