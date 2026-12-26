"""Offline checks for the Windows diagnostic producer. The producer runs the Go tests."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, HERE / file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


base = load("fv_base", "build.py")
with mock.patch.dict(sys.modules, {"build": base}):
    trace = load("fv_trace", "trace.py")


class TraceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.src = self.work / "src"
        self.src.mkdir()

    def test_refuse_overwrite_and_wrong_toolchain_before_download(self):
        with mock.patch.object(base, "prepare") as prepare:
            with self.assertRaisesRegex(ValueError, "fresh output"):
                trace.produce(self.src)
            with mock.patch.object(base, "run", return_value='{"GOVERSION":"go1.23.2"}'):
                with self.assertRaisesRegex(ValueError, "go1.23.1"):
                    trace.produce(self.work / "wrong")
            prepare.assert_not_called()

    def test_refuse_changed_sites_or_source(self):
        with self.assertRaisesRegex(ValueError, "instrumentation site"):
            trace.instrument(trace.WG, "package tun\nimport (\n)\n")
        with self.assertRaisesRegex(ValueError, "instrumentation site"):
            trace.replace("a a", "a", "b")
        with mock.patch.object(base, "sha", return_value="unexpected"):
            with self.assertRaisesRegex(ValueError, "Changed pinned source"):
                trace.check_source(self.src)

    def test_only_the_ring_size_changes(self):
        # Exercise the actual WireGuard edit against a minimal fixture, without
        # downloading third-party code or invoking a Windows system call.
        wg = self.src / trace.WG
        wg.parent.mkdir(parents=True)
        wg.write_bytes(b'''package tun
import (
)
wt.StartSession(0x800000) // Ring capacity, 8 MiB
packet, err := tun.session.AllocateSendPacket(packetSize)
switch err {
case nil:
    tun.session.SendPacket(packet)
case windows.ERROR_HANDLE_EOF:
    return i, os.ErrClosed
case windows.ERROR_BUFFER_OVERFLOW:
    continue // Dropping when ring is full.
default:
    return i, fmt.Errorf("Write failed: %w", err)
}
''')
        for path in (self.work / "socks5.go", self.src / trace.TUNNEL, self.src / trace.IO):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"fixture")
        (self.work / "udp_read_test.go").write_bytes(b"fixture")
        instrument = trace.instrument

        def edit(path, text):
            return instrument(path, text) if path == trace.WG else text

        with mock.patch.object(trace, "check_source"), mock.patch.object(trace, "instrument", edit):
            trace.overlays(self.src)
        mapping = [json.loads((self.work / (key + ".json")).read_bytes())["Replace"] for key in trace.RINGS]
        left, right = mapping
        self.assertEqual(set(left), set(right))
        self.assertEqual([path for path in left if left[path] != right[path]], [trace.WG])
        first, second = [(self.src / m[trace.WG]).read_text() for m in mapping]
        self.assertEqual(first.replace("0x800000) // Ring capacity, 8 MiB",
                                       "0x100000) // Stress only, 1 MiB"), second)
        self.assertEqual(first.count("AllocateSendPacket("), 1)
        self.assertEqual(first.count(".SendPacket("), 1)
        self.assertEqual(first.count("fvtrace.RingOverflow"), 1)
        self.assertEqual(first.count("fvtrace.RingError"), 2)
        self.assertLess(first.index(".SendPacket("), first.index("fvtrace.RingSent"))
        self.assertLess(first.index("fvtrace.RingOverflow"), first.index("continue // Dropping"))
        self.assertIn("0x800000", wg.read_text())
        self.assertNotIn("fvtrace", wg.read_text())
        previous = trace.overlay_hashes(self.src)
        (self.work / "small.go").write_bytes(b"tampered")
        self.assertNotEqual(trace.overlay_hashes(self.src), previous)

    def test_missing_go_assertion_is_a_failure(self):
        with mock.patch.object(base, "run", return_value="ok"):
            with self.assertRaisesRegex(ValueError, "Missing test"):
                trace.verify_tests(self.src, {})


if __name__ == "__main__":
    unittest.main()
