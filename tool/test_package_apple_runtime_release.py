#!/usr/bin/env python3
"""Synthetic files and mocked Git/lipo/nm only; no SDK or Core execution."""
import copy
import json
from pathlib import Path
import plistlib
import tempfile
import unittest
from unittest.mock import patch

import package_apple_runtime_release as builder
from fixtures.xhttp_listener_provenance import bind as bind_xhttp_cleanup


class CanonicalPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.head = 'a'*40
        self.core, self.copied = self.root/'cache/Core', self.root/'work/Core'
        for p in (self.core, self.copied):
            p.mkdir(parents=True); (p/'go.mod').write_text('inert pinned source')
        self.pin = {'module': 'fixture.invalid/core', 'module_version': 'v1.0.0',
                    'module_sum': 'h1:fixture', 'core_commit': 'b'*40}
        expected_commit = patch.object(builder, 'CORE_COMMIT', self.pin['core_commit'], create=True)
        expected_commit.start()
        self.addCleanup(expected_commit.stop)
        self.report = {'module': self.pin['module'], 'version': self.pin['module_version'],
                       'sum': self.pin['module_sum'], 'core_commit': self.pin['core_commit'],
                       'success': True, 'stage': 'post-build-verified', 'h3_lifetime_applied': True,
                       'darwin_interface_binding_source_applied': True, 'module_cache_source_unchanged': True,
                       'core_copy_unchanged': True, 'routing_capability_expected': 1,
                       'darwin_interface_binding_capability_expected': 1, 'runtime_executed': False,
                       'published': False, 'lifetime_patch_scope': ['classic_dns', 'xhttp_h3_dial', 'xdrive_services', 'geodata_updater', 'xhttp_h2_listener_cleanup'],
                       'go_version': 'go1.27.5', 'root_ca_filter_toolchain_minimum': 'go1.27.3',
                       'h2buf_cap_kib': 128, 'core_source': str(self.core), 'replacement': str(self.copied),
                       'module_cache_before_sha256': builder.tree(self.core),
                       'core_copy_sha256': builder.tree(self.copied)}
        names = ['tool/prepare_apple_classic_core.py', 'third_party/xray-vpn-routing/apply.py',
                 'third_party/xray-vpn-routing/pin-manifest.json',
                 'third_party/xray-native-dns/classic_lifetime_patch.py',
                 'third_party/xray-native-dns/h3_lifetime_patch.py',
                 'third_party/xray-native-dns/darwin_interface_bind_patch.py',
                 'third_party/xray-native-dns/pin-manifest.json',
                 'third_party/xray-native-dns/overlay/app/dns/native_classic_lifetime.go',
                 'third_party/xray-native-dns/overlay/app/dns/native_classic_lifetime_test.go']
        names += ['third_party/xray-native-dns/xdrive_lifetime_patch.py',
                  'third_party/xray-native-dns/geodata_lifetime_patch.py',
                  'third_party/xray-native-dns/overlay/main/native_services_cli.go',
                  'third_party/xray-native-dns/overlay/transport/internet/xdrive/native_lifetime.go',
                           'third_party/xray-native-dns/overlay/transport/internet/native_service_lifetime.go']
        names.extend(builder.TRANSPORT_DEADLINE_INPUTS)
        extra = ['ios/build_xray_ios.sh', 'packages/flutter_vless_macos/macos/build_xray_macos.sh',
                 '.github/workflows/apple-runtime-build.yml', 'tool/package_apple_runtime_release.py',
                 'tool/package_apple_core_preview.py', 'third_party/xray-mobile/go.mod',
                 'third_party/xray-mobile/go.sum', 'third_party/xray-mobile/wrapper.go']
        for name in names+extra:
            p=self.root/name; p.parent.mkdir(parents=True, exist_ok=True);p.write_text('source '+name)
        (self.root/'third_party/xray-vpn-routing/pin-manifest.json').write_text(json.dumps(self.pin))
        self.report['source_sha256'] = {name: builder.digest(self.root/name) for name in names}
        self.report.update(xdrive_lifetime_applied=True, geodata_lifetime_applied=True,
                           managed_service_lifetime_capabilities_expected={'xdrive':2,'geodata':1},
                           xdrive_lifetime_patch_sha256=builder.digest(self.root/'third_party/xray-native-dns/xdrive_lifetime_patch.py'),
                           geodata_lifetime_patch_sha256=builder.digest(self.root/'third_party/xray-native-dns/geodata_lifetime_patch.py'))
        bind_xhttp_cleanup(self.root, self.core, self.copied, self.report, self.report['source_sha256'])
        self.receipt = self.root/'producer.json'
        self.bad_symbol = None
        self.exports = builder.EXPORTS

    def diagnostic_framework(self, platform='ios'):
        self.exports = (*builder.EXPORTS, *builder.BALANCER_DIAGNOSTICS_EXPORTS)
        for name in builder.BALANCER_DIAGNOSTICS_INPUTS:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('diagnostic input '+name)
            self.report['source_sha256'][name] = builder.digest(path)
        self.report['balancer_diagnostics_capability_expected'] = 1
        return self.framework(platform)

    def framework(self, platform):
        path = self.root/(platform+'-XRay.xcframework');path.mkdir()
        libraries=[]
        variants=[('ios-arm64', ['arm64'], None), ('ios-arm64_x86_64-simulator', ['arm64','x86_64'], 'simulator')] \
            if platform=='ios' else [('macos-arm64_x86_64',['arm64','x86_64'],None)]
        for identifier,arches,variant in variants:
            library={'LibraryIdentifier':identifier,'SupportedPlatform':platform,
                     'SupportedArchitectures':arches,'LibraryPath':'XRay.framework' if platform=='ios' else 'libXRay.a'}
            if variant:library['SupportedPlatformVariant']=variant
            if platform=='macos':library['HeadersPath']='Headers'
            binary=path/identifier/library['LibraryPath']
            if platform=='ios':binary=binary/'XRay'
            binary.parent.mkdir(parents=True);binary.write_bytes(b'inert fixture archive')
            header=binary.parent/'Headers/XRay.objc.h' if platform=='ios' else path/identifier/'Headers/XRay.objc.h'
            header.parent.mkdir();header.write_text('\n'.join('int '+name+'(void);' for name in self.exports))
            libraries.append(library)
        (path/'Info.plist').write_bytes(plistlib.dumps({'AvailableLibraries':libraries}))
        return path

    def output(self, command, root):
        if command==['git','rev-parse','HEAD']:return self.head+'\n'
        if command[:3]==['xcrun','lipo','-archs']:
            return 'arm64\n' if '/ios-arm64/' in command[-1] else 'arm64 x86_64\n'
        if command[:2]==['xcrun','nm']:
            return '\n'.join('---------------- (LTO,CODE) external _'+name for name in self.exports if name!=self.bad_symbol)
        self.fail('Unexpected real-tool boundary')

    def run_package(self, platform, framework):
        self.receipt.write_text(json.dumps(self.report))
        def bind(repository, head, sources):
            self.assertEqual(head,self.head)
            for name,checksum in sources.items():self.assertEqual(builder.digest(repository/name),checksum)
        with patch.object(builder,'output',side_effect=self.output),patch.object(builder,'git_bindings',side_effect=bind):
            return builder.package(platform,framework,self.receipt,self.root/('packed-'+platform),self.head,self.root)

    def test_both_platforms_require_balancer_diagnostics(self):
        for platform in ('ios', 'macos'):
            with self.subTest(platform=platform):
                framework = self.framework(platform)
                with self.assertRaisesRegex(ValueError, 'balancer diagnostics producer receipt'):
                    self.run_package(platform, framework)
                self.assertFalse((self.root / ('packed-' + platform)).exists())

    def test_matching_old_pin_and_producer_cannot_relabel_the_release(self):
        self.pin['core_commit'] = 'c'*40
        self.report['core_commit'] = self.pin['core_commit']
        (self.root/'third_party/xray-vpn-routing/pin-manifest.json').write_text(json.dumps(self.pin))
        with self.assertRaisesRegex(ValueError, 'release Core commit'):
            self.run_package('ios', self.ios_udp_framework())
        self.assertFalse((self.root/'packed-ios').exists())

    def test_old_CA_toolchain_wrong_capability_or_h2buf_refused(self):
        framework=self.ios_udp_framework();original=copy.deepcopy(self.report)
        for key,value in [('go_version','go1.27.2'),('routing_capability_expected',0),
                          ('darwin_interface_binding_capability_expected',True),
                          ('managed_service_lifetime_capabilities_expected',{'xdrive':1,'geodata':1}),
                          ('h2buf_cap_kib',512),('success',False)]:
            self.report=copy.deepcopy(original);self.report[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):self.run_package('ios',framework)
        self.assertFalse((self.root/'packed-ios').exists())

    def test_missing_actual_strong_symbol_refused(self):
        self.bad_symbol='XRayDarwinInterfaceBindingCapability'
        with self.assertRaisesRegex(ValueError,'strong ABI missing'):
            self.run_package('ios',self.ios_udp_framework())

    def ios_udp_framework(self):
        framework = self.diagnostic_framework()
        for name in builder.IOS_UDP_INPUTS:
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('UDP input ' + name)
            self.report['source_sha256'][name] = builder.digest(path)
        self.report['ios_udp_capability_expected'] = 1
        self.exports = (*self.exports, builder.IOS_UDP_ENTRY, *builder.IOS_UDP_BRIDGE)
        for header in framework.rglob('XRay.objc.h'):
            header.write_text(header.read_text() + '\nvoid ' + builder.IOS_UDP_ENTRY + '(void);')
        return framework

    def test_ios_archive_has_udp_and_balancer_exports(self):
        result = self.run_package('ios', self.ios_udp_framework())
        self.assertEqual(result['runtime_revision'], 'r1')
        self.assertEqual(result['release_version'], '26.12.22')
        self.assertEqual(result['go_version'], 'go1.27.5')
        self.assertEqual(result['archive_sha256'], builder.digest(self.root/'packed-ios'/'XRay.xcframework.zip'))
        self.assertIs(result['published'], False)
        self.assertEqual(result['ios_udp_capability_expected'], 1)
        self.assertEqual(len(result['strong_exports']), 3)
        for exports in result['strong_exports'].values():
            self.assertEqual(set(exports), set(self.exports))

    def test_udp_requires_both_abis_and_producer_inputs(self):
        framework = self.ios_udp_framework()
        for symbol in (builder.IOS_UDP_ENTRY, *builder.IOS_UDP_BRIDGE):
            self.bad_symbol = symbol
            with self.assertRaisesRegex(ValueError, 'strong ABI missing'):
                self.run_package('ios', framework)
        self.bad_symbol = None
        for name in builder.IOS_UDP_INPUTS:
            original = self.report['source_sha256'].pop(name)
            with self.assertRaisesRegex(ValueError, 'source set differs'):
                self.run_package('ios', framework)
            self.report['source_sha256'][name] = original

    def test_udp_is_required_on_ios_and_forbidden_on_macos(self):
        framework = self.ios_udp_framework()
        with self.assertRaisesRegex(ValueError, 'Invalid iOS UDP'):
            self.run_package('macos', framework)
        self.report['ios_udp_capability_expected'] = True
        with self.assertRaisesRegex(ValueError, 'Invalid iOS UDP'):
            self.run_package('ios', framework)
        del self.report['ios_udp_capability_expected']
        with self.assertRaisesRegex(ValueError, 'Invalid iOS UDP'):
            self.run_package('ios', framework)

    def test_macos_rejects_stray_udp_entry_and_hidden_bridge(self):
        framework = self.diagnostic_framework('macos')
        header, = framework.rglob('XRay.objc.h')
        original = header.read_text()
        header.write_text(original + '\nvoid ' + builder.IOS_UDP_ENTRY + '(void);')
        with self.assertRaisesRegex(ValueError, 'requires its own producer receipt'):
            self.run_package('macos', framework)
        header.write_text(original)
        self.exports = (*self.exports, *builder.IOS_UDP_BRIDGE)
        with self.assertRaisesRegex(ValueError, 'Unexpected iOS packet tunnel symbol'):
            self.run_package('macos', framework)

    def test_ios_diagnostics_alone_cannot_be_released(self):
        with self.assertRaisesRegex(ValueError, 'Invalid iOS UDP'):
            self.run_package('ios', self.diagnostic_framework())

    def test_diagnostic_ios_archive_requires_actual_symbols_and_source_bindings(self):
        framework = self.ios_udp_framework()
        self.bad_symbol = 'XRayReadBalancerDiagnostics'
        with self.assertRaisesRegex(ValueError, 'strong ABI missing'):
            self.run_package('ios', framework)
        self.bad_symbol = None
        del self.report['source_sha256'][builder.BALANCER_DIAGNOSTICS_INPUTS[0]]
        with self.assertRaisesRegex(ValueError, 'source set differs'):
            self.run_package('ios', framework)

    def test_diagnostic_macos_archive_has_strong_exports(self):
        result = self.run_package('macos', self.diagnostic_framework('macos'))
        self.assertEqual(result['runtime_revision'], 'r1')
        self.assertEqual(result['release_version'], '26.12.22')
        self.assertEqual(result['archive_sha256'], builder.digest(self.root/'packed-macos'/'XRay.xcframework.zip'))
        self.assertEqual(result['balancer_diagnostics_capability_expected'], 1)
        self.assertEqual(len(result['strong_exports']), 2)
        for exports in result['strong_exports'].values():
            self.assertEqual(set(exports), set(self.exports))

    def test_diagnostic_exports_require_producer_receipt(self):
        original = copy.deepcopy(self.report)
        framework = self.diagnostic_framework()
        self.report = original
        with self.assertRaisesRegex(ValueError, 'balancer diagnostics producer receipt'):
            self.run_package('ios', framework)

    def test_omitted_producer_source_cannot_be_hidden_in_receipt(self):
        del self.report['source_sha256']['third_party/xray-native-dns/h3_lifetime_patch.py']
        with self.assertRaisesRegex(ValueError,'source set differs'):
            self.run_package('ios',self.ios_udp_framework())

    def test_changed_copied_Core_or_symlink_framework_refused(self):
        (self.copied/'go.mod').write_text('changed during compiler')
        framework = self.ios_udp_framework()
        with self.assertRaisesRegex(ValueError,'source changed'):
            self.run_package('ios',framework)
        (self.copied/'go.mod').write_text('inert pinned source')
        (framework/'linked').symlink_to(self.core/'go.mod')
        with self.assertRaisesRegex(ValueError,'links'):
            self.run_package('ios',framework)

    def test_wrong_architecture_metadata_refused(self):
        framework=self.ios_udp_framework();info=plistlib.loads((framework/'Info.plist').read_bytes())
        info['AvailableLibraries'][1]['SupportedArchitectures']=['arm64']
        (framework/'Info.plist').write_bytes(plistlib.dumps(info))
        with self.assertRaisesRegex(ValueError,'architecture metadata'):
            self.run_package('ios',framework)


if __name__=='__main__':unittest.main()
