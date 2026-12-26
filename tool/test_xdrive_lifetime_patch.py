#!/usr/bin/env python3
"""File-only regression against full reviewed upstream sources; never runs Go."""
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / 'tool/fixtures/xdrive-v26.12.22'
spec = importlib.util.spec_from_file_location('xdrive_lifetime_patch', ROOT / 'third_party/xray-native-dns/xdrive_lifetime_patch.py')
patch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(patch)


class XdriveLifetimePatchTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / 'Core'
        shutil.copytree(FIXTURE, self.root)
        self.calls = []

    def replace(self, path, before, after):
        self.assertIn(path, patch.PATHS)
        target = self.root / path
        original = target.read_text()
        self.assertEqual(original.count(before), 1)
        target.write_text(original.replace(before, after))
        self.calls.append(path)

    def snapshot(self):
        return {p: (self.root / p).read_bytes() for p in patch.PATHS}

    def test_full_fixture_is_bound_to_reviewed_official_module(self):
        receipt = json.loads((FIXTURE / 'manifest.json').read_text())
        self.assertEqual(receipt['core_commit'], 'cb0b20ee851d7fd68a903756b0c6ae3cd6486349')
        self.assertEqual(receipt['upstream_sha256'], patch.UPSTREAM_SHA256)
        for path, expected in receipt['upstream_sha256'].items():
            self.assertEqual(hashlib.sha256((FIXTURE / path).read_bytes()).hexdigest(), expected, path)

    def test_upstream_fixture_has_session_leases_and_process_cache(self):
        self.assertIn('shared   = make(map[string]*storageOwner)', (self.root / 'transport/internet/xdrive/storage.go').read_text())
        self.assertIn('context.WithoutCancel(ctx), streamSettings.FinalMask.OwnerCtx', (self.root / 'transport/internet/xdrive/xdrive.go').read_text())
        self.assertNotIn('nativeXdriveLifetime', (self.root / 'core/xray.go').read_text())

    def test_patched_core_owns_services_and_preserves_request_context(self):
        patch.apply(self.root, self.replace)
        core = (self.root / 'core/xray.go').read_text()
        self.assertIn('internet.ContextWithNativeServiceLifetime(s.Ctx)', core)
        self.assertNotIn('"github.com/xtls/xray-core/transport/internet/xdrive"', core)
        self.assertLess(core.index('s.AddComponents(services)'), core.index('if err := initInstanceWithConfig('))
        self.assertIn('if closeErr := s.Close(); closeErr != nil', core)
        source = (self.root / 'transport/internet/xdrive/xdrive.go').read_text()
        self.assertEqual(source.count('newNativeStorage(ctx,'), 2)
        self.assertEqual(source.count('nativeWorkerContext(maskCtx)'), 2)
        self.assertIn('listenerCtx, cancel := nativeWorkerContext(ctx)', source)
        self.assertIn('func NativeLifetimeCapability() int64 { return 2 }', source)
        self.assertNotIn('newConn(context.Background()', source)
        self.assertNotIn('newSlotConn(context.Background()', source)
        client = (self.root / 'transport/internet/xdrive/client.go').read_text()
        self.assertIn('context.AfterFunc(t.ctx', client)
        self.assertIn('context.WithCancel(nativeLifetimeContext(lifetime))', client)
        owned = client[client.index('closers := common.ChainedClosable{packet.PacketConn, tr}'):]
        self.assertEqual(owned.count('closers.Close()'), 2)
        storage = (self.root / 'transport/internet/xdrive/storage.go').read_text()
        self.assertIn('if len(lifetime) == 0 && config.Service != "local"', storage)
        self.assertEqual(storage.count('(streamSettings, config, lifetime...)'), 3)
        for file in ('s3', 'drive', 'template'):
            text = (self.root / f'transport/internet/xdrive/{file}.go').read_text()
            self.assertIn('nativeLifetimeContext(lifetime)', text)
            self.assertIn('nativeOperationContext(ctx,', text)

    def test_cloud_dial_never_promotes_a_logical_endpoint_to_physical_front(self):
        dial = self.root / 'transport/internet/xdrive/xdrive.go'
        self.assertIn('new(net.TCPDestination(dest.Address, dest.Port))', dial.read_text())
        patch.apply(self.root, self.replace)
        source = dial.read_text()
        self.assertNotIn('streamSettings.Destination =', source)
        self.assertEqual(source.count('newNativeStorage(ctx, streamSettings, config)'), 2)
        client = (self.root / 'transport/internet/xdrive/client.go').read_text()
        self.assertIn('if front := settings.Destination; front != nil', client)
        self.assertIn('target.Address, target.Port = front.Address, cmp.Or(front.Port, host.Port)', client)
        self.assertIn('return handshake(ctx, conn, host)', client)

    def test_all_boundaries_are_checked_before_any_write(self):
        for relative in {item[0] for item in patch.replacements()}:
            with self.subTest(path=relative):
                shutil.rmtree(self.root)
                shutil.copytree(FIXTURE, self.root)
                target = self.root / relative
                target.write_text('unreviewed future implementation')
                before = self.snapshot()
                with self.assertRaisesRegex(ValueError, 'boundary changed'):
                    patch.apply(self.root, self.replace)
                self.assertEqual(before, self.snapshot())
                self.assertEqual(self.calls, [])

    def test_reapplication_refused_without_partial_mutation(self):
        patch.apply(self.root, self.replace)
        before = self.snapshot()
        self.calls.clear()
        with self.assertRaisesRegex(ValueError, 'boundary changed'):
            patch.apply(self.root, self.replace)
        self.assertEqual(before, self.snapshot())
        self.assertEqual(self.calls, [])

    def test_source_symlink_is_refused_before_writing(self):
        target = self.root / patch.PATHS[-2]
        external = self.root / 'unrelated.go'
        target.rename(external)
        target.symlink_to(external)
        with self.assertRaisesRegex(ValueError, 'boundary changed'):
            patch.apply(self.root, self.replace)
        self.assertEqual(self.calls, [])

    def test_independent_prior_edits_compose_without_changing_boundaries(self):
        path = self.root / 'core/xray.go'
        path.write_text(path.read_text() + '\n// independent reviewed patch\n')
        patch.apply(self.root, self.replace)
        self.assertTrue(path.read_text().endswith('// independent reviewed patch\n'))


if __name__ == '__main__':
    unittest.main()
