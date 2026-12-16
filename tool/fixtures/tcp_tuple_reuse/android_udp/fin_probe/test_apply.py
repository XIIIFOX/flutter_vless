"""Offline guard tests. Run the generated Go tests separately with
go test -race -count=20 -run '^TestFixtureFIN' ./proxy/vless/outbound
in a prepared temporary Core with Go 1.27.3.
"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest

SPEC = importlib.util.spec_from_file_location("fixture_fin", Path(__file__).with_name("apply.py"))
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


class FixtureFINTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve() / "Core"
        self.root.mkdir()

    def copy_inputs(self):
        pin = json.loads(probe.PIN.read_text())
        self.assertEqual(pin["core_commit"], probe.COMMIT)
        cache = Path(os.environ.get("GOMODCACHE", Path.home() / "go/pkg/mod"))
        source = cache / f'{pin["module"]}@{pin["module_version"]}'
        if not source.is_dir():
            self.skipTest("Pinned Go module missing from offline cache")
        for name in ("go.mod", *probe.INPUTS):
            target = self.root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, target)

    def test_refuse_checkouts_or_links(self):
        (self.root / ".git").mkdir()
        alias = self.root.parent / "alias"
        alias.mkdir()
        alias = alias / "Core"
        alias.symlink_to(self.root, target_is_directory=True)
        for root in (self.root, alias):
            with self.assertRaisesRegex(ValueError, "disposable"):
                probe.apply(root)

    def test_reject_drift_before_writes(self):
        self.copy_inputs()
        before = (self.root / probe.OUTBOUND).read_bytes()
        for name in probe.INPUTS:
            path = self.root / name
            data = path.read_bytes()
            path.write_bytes(data + b"\n")
            with self.assertRaisesRegex(ValueError, "Unexpected Core input"):
                probe.apply(self.root)
            path.write_bytes(data)
            self.assertEqual((self.root / probe.OUTBOUND).read_bytes(), before)
            self.assertFalse(any((self.root / f).exists() for f in probe.GENERATED))

    def test_reject_existing_probe(self):
        self.copy_inputs()
        last = self.root / probe.GENERATED[-1]
        last.write_bytes(b"reserved")
        with self.assertRaisesRegex(ValueError, "Unexpected probe output"):
            probe.apply(self.root)
        self.assertFalse((self.root / probe.GENERATED[0]).exists())
        self.assertEqual(last.read_bytes(), b"reserved")

    def test_scope_and_repeat(self):
        self.copy_inputs()
        before = {name: (self.root / name).read_bytes() for name in probe.INPUTS}
        probe.apply(self.root)
        after = {name: (self.root / name).read_bytes() for name in probe.INPUTS}
        self.assertEqual([name for name in before if before[name] != after[name]], [probe.OUTBOUND])
        self.assertEqual(after[probe.OUTBOUND].count(b"fixtureOnResponse("), 1)
        for name in probe.GENERATED:
            target = self.root / name
            self.assertEqual(target.read_bytes(), (probe.HERE / (target.name + ".in")).read_bytes())
        with self.assertRaisesRegex(ValueError, "Unexpected Core input"):
            probe.apply(self.root)
        self.assertEqual((self.root / probe.OUTBOUND).read_bytes(), after[probe.OUTBOUND])


if __name__ == "__main__":
    unittest.main()
