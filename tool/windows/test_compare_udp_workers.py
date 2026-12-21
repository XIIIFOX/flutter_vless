"""Verify isolation and failure handling without starting a worker or a tunnel."""

import json
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import compare_udp_workers as subject
import release_ipv6_udp as udp


class CompareWorkersTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.base = root / "windows-runtime"
        self.base.mkdir()
        self.pair = root / "tun-udp-pair"
        self.args = SimpleNamespace(directory=self.base, seconds=180, sink=2, worker="pair")
        for name in (*subject.COMMON, "tun2socks.exe"):
            (self.base / name).write_bytes(name.encode())
        self.enterContext(patch.object(udp, "PINNED", {
            name: udp.digest(self.base / name) for name in udp.PINNED
        }))
        self.enterContext(patch.multiple(udp.published, CORE_SHA256=udp.PINNED["xray.exe"],
                                        MANIFEST_SHA256=udp.digest(
                                            self.base / "published-runtime-manifest-results.json")))
        (self.base / "published-runtime-results.json").write_text(json.dumps(dict(
            success=True, runtime_source="published", tag=udp.published.TAG,
            manifest_sha256=udp.published.MANIFEST_SHA256, archive_sha256=udp.published.ZIP_SHA256,
            core_sha256=udp.published.CORE_SHA256)))
        hashes = {}
        for flavor in ("control", "candidate"):
            path = self.pair / flavor / "tun2socks.exe"
            path.parent.mkdir(parents=True)
            path.write_bytes(flavor.encode())
            hashes[flavor] = udp.digest(path)
        self.enterContext(patch.object(udp, "TEST_WORKERS", hashes))
        self.manifest = self.pair / "manifest.json"
        self.manifest.write_text(json.dumps(dict(subject.SOURCE, success=True, published=False, sha256=hashes)))
        self.trial = self.enterContext(patch.object(udp, "trial", return_value=dict(success=True, cleanup=True)))
        self.enterContext(patch.object(subject.time, "sleep"))

    def test_isolated_variant_cannot_pass_shipping_gate(self):
        folder = self.pair / "test"
        subject.stage(self.base, self.pair, folder, "candidate")
        udp.verify_release(folder, "candidate")
        udp.verify_release(self.base)
        with self.assertRaisesRegex(AssertionError, "worker changed"):
            udp.verify_release(folder)
        with self.assertRaisesRegex(AssertionError, "Unknown test worker"):
            udp.verify_release(folder, "experimental")
        with self.assertRaises(FileExistsError):
            subject.stage(self.base, self.pair, folder, "control")

    def test_pressure_candidate_is_distinct_from_the_published_worker(self):
        manifest = self.base / "guard-results.json"
        image = self.base / "tun2socks.exe"
        image.write_bytes(b"guard")
        with patch.object(udp, "GUARDED_TUN", udp.digest(image)):
            data = dict(success=True, published=False, go_version="go1.27.5",
                        source_commit=subject.SOURCE["source_commit"], queue_slots=4096,
                        ring_bytes=16 * 2**20, sha256=udp.GUARDED_TUN)
            manifest.write_text(json.dumps(data))
            udp.verify_release(self.base, "guard")
            with self.assertRaisesRegex(AssertionError, "worker changed"):
                udp.verify_release(self.base)
            for key in data:
                with self.subTest(key=key):
                    manifest.write_text(json.dumps({**data, key: None}))
                    with self.assertRaisesRegex(AssertionError, "manifest"):
                        udp.verify_release(self.base, "guard")
            manifest.write_text(json.dumps(data))
            image.write_bytes(b"control")
            with self.assertRaisesRegex(AssertionError, "worker changed"):
                udp.verify_release(self.base, "guard")

    def test_source_pins_and_both_images_are_required(self):
        data = json.loads(self.manifest.read_bytes())
        for field in ("success", "published", *subject.SOURCE, "sha256"):
            with self.subTest(field=field):
                self.manifest.write_text(json.dumps({**data, field: None}))
                with self.assertRaisesRegex(AssertionError, "Unrecognized"):
                    subject.verify_pair(self.pair)
        self.manifest.write_text(json.dumps(data))
        (self.pair / "control" / "tun2socks.exe").write_bytes(b"candidate")
        with self.assertRaisesRegex(AssertionError, "Wrong control"):
            subject.stage(self.base, self.pair, self.pair / "test", "candidate")

    def test_dirty_release_is_not_a_source_for_a_comparison(self):
        (self.base / "tun2socks.exe").write_bytes(b"control")
        with self.assertRaisesRegex(AssertionError, "worker changed"):
            subject.stage(self.base, self.pair, self.pair / "test", "control")

    def test_requires_host_admission_before_staging(self):
        with self.assertRaisesRegex(AssertionError, "fresh hosted Windows runner"):
            subject.compare(self.args)
        self.assertFalse(list(self.pair.glob("trial-*")))

    @patch.object(udp, "require_host")
    def test_paired_runs_keep_first_failure_and_all_arms(self, admit):
        self.trial.side_effect = [dict(success=ok, cleanup=True) for ok in (False, True, True, True)]
        self.assertFalse(subject.compare(self.args))
        admit.assert_called_once_with(self.base.resolve())
        self.assertEqual(len(self.trial.call_args_list), 4)
        for i, (call, name) in enumerate(zip(self.trial.call_args_list,
                                             ("control", "candidate", "candidate", "control")), 1):
            path = (self.pair / f"trial-{i}-{name}").resolve()
            self.assertEqual(call.args, (path, 180, 2, "sweep", "native", name))
            udp.verify_release(path, name)
        udp.verify_release(self.base)

    @patch.object(udp, "require_host")
    def test_stop_if_workers_are_still_running(self, _):
        self.trial.return_value = dict(success=False, cleanup=False)
        with self.assertRaisesRegex(AssertionError, "did not stop"):
            subject.compare(self.args)
        self.trial.assert_called_once()

    @patch.object(udp, "require_host")
    def test_hour_is_separate_from_paired_comparison(self, _):
        self.args.seconds = 3600
        with self.assertRaisesRegex(AssertionError, "paired control"):
            subject.compare(self.args)
        self.args.worker = "candidate"
        self.args.sink = 8
        self.assertTrue(subject.compare(self.args))
        self.trial.assert_called_once()
        self.assertEqual(self.trial.call_args.args[1:], (3600, 8, "sweep", "native", "candidate"))


if __name__ == "__main__":
    unittest.main()
