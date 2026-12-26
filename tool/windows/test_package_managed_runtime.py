#!/usr/bin/env python3
"""File-only packaging controls; no Windows or Core executable is run."""
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch
import zipfile

import package_managed_runtime as subject
from fixtures.xhttp_listener_provenance import bind as bind_xhttp_cleanup


class Packaging(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.runtime = self.root/'runtime'; self.runtime.mkdir()
        self.output = self.root/'package'
        data = bytearray(128); data[:2] = b'MZ'; data[60:64] = (64).to_bytes(4, 'little'); data[64:70] = b'PE\x00\x00\x64\x86'
        (self.runtime/'xray.exe').write_bytes(data)
        for name in ('geoip.dat', 'geosite.dat'):
            source = self.root/'android_runtime/xray_android/src/main/assets'/name
            source.parent.mkdir(parents=True, exist_ok=True); source.write_bytes(b'full project data')
            (self.runtime/name).write_bytes(source.read_bytes())
        rows = [dict(host=host, actual=result, passed=True) for host in ('2ip.ru','2ip.io','myip.com') for result in ('DIRECT-FIXTURE','PROXY-FIXTURE')]
        rows += [dict(check='owned traffic counter sample', passed=True)]*2
        self.rows = self.runtime/'proxy-results.json'; self.rows.write_text(json.dumps(rows))
        for name in ('tool/windows/package_managed_runtime.py', 'tool/windows/test_package_managed_runtime.py',
                     '.github/workflows/windows-runtime.yml', 'tool/fixtures/xdrive-v26.10.29/LICENSE', 'tool/package_apple_core_preview.py'):
            path = self.root/name; path.parent.mkdir(parents=True, exist_ok=True); path.write_text('source fixture')
        self.report = dict(success=True, source_snapshot_unchanged=True, module_cache_source_unchanged=True,
                           core_copy_unchanged=True, mobile_copy_unchanged=True, xdrive_lifetime_applied=True,
                           geodata_lifetime_applied=True, tags='flutter_vless_vpn_routing_cli,flutter_vless_vpn_routing,flutter_vless_managed_service_lifetimes',
                           goos='windows', goarch='amd64', artifact_sha256=subject.digest(self.runtime/'xray.exe'),
                           core_module='github.com/xtls/xray-core',
                           core_commit='cb0b20ee851d7fd68a903756b0c6ae3cd6486349',
                           core_version='v1.260327.1-0.20261222153708-cb0b20ee851d',
                           module_sum='h1:fKiNm8MvviHMyYHbkBGort9bV0C5zzbIeDYP7h1Inaw=',
                           go_version='go1.27.5', cgo_enabled=False,
                           input_sha256={'fixture.py':'a'*64})
        self.cache, self.copied = self.root/'cache/Core', self.root/'copied/Core'
        bind_xhttp_cleanup(self.root, self.cache, self.copied, self.report,
                           self.report['input_sha256'], upstream_key='module_source_sha256')
        self.report.update(core_source=str(self.cache), core_replacement=str(self.copied),
                           lifetime_patch_scope=['classic_dns', 'xhttp_h3_dial', 'xdrive_services', 'geodata_updater', 'xhttp_h2_listener_cleanup'])
        self.producer = self.root/'producer.json'
        self.producer.write_text(json.dumps(self.report))
        self.capability = {'stage':'capabilities','code':0,'managed_service_lifetimes':7}
        self.balancer_capability = {'stage':'capabilities','code':0,'capability':1}

    def package(self):
        self.producer.write_text(json.dumps(self.report))
        with patch.object(subject, 'git_bindings') as binding, patch.object(
                subject, 'capabilities', side_effect=[self.capability, self.balancer_capability]) as probe:
            value = subject.package(self.runtime, self.producer, self.output, 'b'*40, self.root)
            self.assertEqual(binding.call_count, 2)
            expected = [call(self.runtime/'xray.exe')]
            if self.report['tags'] == subject.BALANCER_TAGS:
                expected.append(call(self.runtime/'xray.exe', 'native-balancer'))
            self.assertEqual(probe.call_args_list, expected)
            return value

    def test_exact_core_and_full_geodata_archive(self):
        value = self.package()
        self.assertTrue(value['success']); self.assertFalse(value['published'])
        self.assertEqual(value['runtime_revision'], '26.12.22-preview')
        self.assertEqual(value['core'], '26.12.22')
        self.assertEqual(value['core_commit'], self.report['core_commit'])
        with zipfile.ZipFile(self.output/value['archive']) as packed:
            self.assertEqual(set(packed.namelist()), {'xray.exe','geoip.dat','geosite.dat','LICENSE.xray-core'})
            for name in ('xray.exe','geoip.dat','geosite.dat'): self.assertEqual(packed.read(name), (self.runtime/name).read_bytes())

    def test_old_body_cannot_be_relabelled(self):
        (self.runtime/'xray.exe').write_bytes(b'old body')
        with self.assertRaisesRegex(ValueError, 'executable differs'): self.package()
        self.assertFalse(self.output.exists())

    def test_old_core_producer_cannot_be_relabelled(self):
        self.report['core_commit'] = '676eaf66f8f05d4d558ee7a74b4736623d3feeb9'
        with self.assertRaisesRegex(ValueError, 'release Core commit'):
            self.package()
        self.assertFalse(self.output.exists())

    def test_wrong_module_or_compiler_cannot_be_packaged(self):
        for key in ('core_module', 'core_version', 'module_sum', 'go_version', 'cgo_enabled'):
            with self.subTest(key=key), patch.dict(self.report, {key: None}):
                with self.assertRaisesRegex(ValueError, 'module or toolchain'):
                    self.package()
                self.assertFalse(self.output.exists())

    def test_balancer_candidate_has_release_revision_and_verified_capability(self):
        self.report.update(tags=subject.BALANCER_TAGS, balancer_diagnostics_capability_expected=1)
        self.report['input_sha256'].update(dict.fromkeys(subject.BALANCER_INPUTS, 'b'*64))
        value = self.package()
        self.assertEqual(value['runtime_revision'], '26.12.22-r1')
        for key in ('core_version', 'module_sum', 'go_version'):
            self.assertEqual(value[key], self.report[key])
        self.assertEqual(value['balancer_diagnostics_capabilities'], self.balancer_capability)
        self.assertFalse(value['published'])
        self.output = self.root/'second'
        os.utime(self.runtime/'xray.exe', (1700000000, 1700000000))
        self.assertEqual(self.package()['archive_sha256'], value['archive_sha256'])

    def test_balancer_candidate_requires_provenance_and_exact_claim(self):
        self.report['balancer_diagnostics_capability_expected'] = 1
        with self.assertRaisesRegex(ValueError, 'Ordinary producer'):
            self.package()
        self.report['tags'] = subject.BALANCER_TAGS
        with self.assertRaisesRegex(ValueError, 'Incomplete balancer'):
            self.package()
        self.report['input_sha256'].update(dict.fromkeys(subject.BALANCER_INPUTS, 'b'*64))
        self.report['balancer_diagnostics_capability_expected'] = True
        with self.assertRaisesRegex(ValueError, 'Incomplete balancer'):
            self.package()
        self.assertFalse(self.output.exists())

    def test_missing_managed_source_gate_refuses_before_packaging(self):
        self.report['xdrive_lifetime_applied'] = False
        with self.assertRaisesRegex(ValueError, 'Incomplete'): self.package()
        self.assertFalse(self.output.exists())

    def test_unqualified_routing_or_cleanup_refuses(self):
        self.rows.write_text('[{"passed":false}]')
        with self.assertRaisesRegex(ValueError, 'acceptance'): self.package()
        self.assertFalse(self.output.exists())

    def test_lite_or_mutated_geodata_is_not_packaged(self):
        (self.runtime/'geoip.dat').write_bytes(b'lite bundle')
        with self.assertRaisesRegex(ValueError, 'GeoDAT'): self.package()
        self.assertFalse(self.output.exists())

    def test_runtime_execution_is_never_available_on_this_host(self):
        with patch.object(subject.sys, 'platform', 'darwin'), patch.object(subject.subprocess, 'run', side_effect=AssertionError('must never run')):
            with self.assertRaisesRegex(ValueError, 'Windows CI'): subject.capabilities(self.runtime/'xray.exe')

    def test_capability_command_is_bounded_and_requires_both_services(self):
        from subprocess import CompletedProcess
        for payload in [b'{"stage":"capabilities","code":0,"managed_service_lifetimes":1}', b'{"stage":"capabilities","code":0,"managed_service_lifetimes":3}', b'{"stage":"capabilities","code":false,"managed_service_lifetimes":7}', b'{}', b'x'*4097]:
            with self.subTest(payload=payload[:50]), patch.object(subject.sys, 'platform', 'win32'), patch.object(subject.subprocess, 'run', return_value=CompletedProcess([],0,payload,b'')) as child:
                with self.assertRaises(ValueError): subject.capabilities(self.runtime/'xray.exe')
                self.assertEqual(child.call_args.kwargs['timeout'], 10)

    def test_balancer_capability_requires_exact_private_abi(self):
        from subprocess import CompletedProcess
        for entry in (True, 0, 1):
            payload = json.dumps(dict(stage='capabilities', code=0, capability=entry)).encode()
            with self.subTest(entry=entry), patch.object(subject.sys, 'platform', 'win32'), patch.object(
                    subject.subprocess, 'run', return_value=CompletedProcess([], 0, payload, b'')) as child:
                if type(entry) is int and entry == 1:
                    self.assertEqual(subject.capabilities(self.runtime/'xray.exe', 'native-balancer')['capability'], 1)
                else:
                    with self.assertRaises(ValueError):
                        subject.capabilities(self.runtime/'xray.exe', 'native-balancer')
                self.assertEqual(child.call_args.args[0][1:], ['native-balancer', 'capabilities'])


if __name__ == '__main__': unittest.main()
