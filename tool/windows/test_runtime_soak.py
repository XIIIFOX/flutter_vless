"""Offline controls for Wintun recovery, with one loopback transfer."""
from contextlib import ExitStack
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import runtime_smoke as runtime
import runtime_soak as soak


class WintunSoakRecoveryFixtureTest(unittest.TestCase):
    def test_recheck_selected_image_on_every_restart(self):
        report = dict(tun_build="guard", verified_generations=0)
        psutil = Mock()
        probe = Path("bundle") / "runtime_probe.exe"
        psutil.Process.return_value.exe.return_value = str(probe)
        with patch.object(soak.release, "workers_for", return_value={"tun2socks.exe": Mock()}) as verify, \
                patch.object(soak, "require_owned_worker") as check:
            soak.workers_for(psutil, 17, report)
            verify.assert_called_once_with(psutil, 17, probe.parent, "guard")
            check.side_effect = AssertionError("foreign worker")
            with self.assertRaisesRegex(AssertionError, "foreign worker"):
                soak.workers_for(psutil, 17, report)
        self.assertEqual(report["verified_generations"], 1)

    def test_partial_counter_after_restart_requires_entire_payload_within_original_deadline(self):
        baseline = dict(tick=24, running=True, protecting=True, upload=80, download=60,
                        upload_available=True, download_available=True)
        partial = dict(baseline, tick=25, upload=120, download=60 + soak.PAYLOAD_SIZE - 1)
        complete = dict(partial, tick=26, download=60 + soak.PAYLOAD_SIZE)
        for final in (complete, partial):
            now = [0.0]
            observed = [baseline]
            with self.subTest(final=final), tempfile.TemporaryDirectory() as work, \
                    patch.object(runtime.time, "monotonic", lambda: now[0]), \
                    patch.object(runtime.time, "sleep", lambda delay: now.__setitem__(0, now[0] + delay)), \
                    patch.object(runtime, "read_traffic_state", lambda path: partial if now[0] < 1 else final):
                def read():
                    return runtime.await_traffic_counters(
                        Path(work) / "state.json", baseline, True, True,
                        minimum_download=soak.PAYLOAD_SIZE, observations=observed)
                if final == complete:
                    self.assertEqual(read(), complete)
                    self.assertEqual(observed, [baseline, partial, complete])
                else:
                    with self.assertRaisesRegex(AssertionError, "payload gate"):
                        read()
                    self.assertEqual(observed, [baseline, partial])
                    self.assertAlmostEqual(now[0], 5.0)

    def observe(self, snapshots, *, process_code=None):
        clock = [0.0]

        def advance(duration):
            clock[0] += duration

        timeline = []
        child = Mock()
        child.poll.return_value = process_code
        with patch.object(soak.time, "monotonic", lambda: clock[0]), \
                patch.object(soak.time, "sleep", advance), \
                patch.object(soak.smoke, "read_traffic_state", side_effect=snapshots):
            elapsed_ms = soak.await_protected_recovery(None, child, 20, 0, timeline, timeout=0.25)
        return elapsed_ms, timeline

    def test_matching_xray_image_in_the_probe_private_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            bundle = directory / "bundle"
            bundle.mkdir()
            expected = bundle / "xray.exe"
            expected.write_bytes(b"fixture image")
            windows = directory / "windows"
            snapshot = windows / "Temp" / ("flutter-vless-protected-" + "0" * 64)
            snapshot.mkdir(parents=True)
            actual = snapshot / expected.name
            actual.write_bytes(expected.read_bytes())
            worker = Mock()
            worker.ppid.return_value = 41
            worker.exe.return_value = str(actual)
            probe = bundle / "runtime_probe.exe"
            self.assertFalse(actual.samefile(expected))
            with patch.dict(soak.os.environ, {"SystemRoot": str(windows)}):
                soak.require_owned_worker(probe, 41, worker, "xray")
                with self.assertRaisesRegex(AssertionError, "does not belong"):
                    soak.require_owned_worker(probe, 42, worker, "xray")
                actual.write_bytes(b"different image")
                with self.assertRaisesRegex(AssertionError, "differs"):
                    soak.require_owned_worker(probe, 41, worker, "xray")

    def test_payload_observations_correlate_the_verified_client_and_origin(self):
        with ExitStack() as servers:
            origin = runtime.start_profile_server(servers, soak.PayloadServer(("127.0.0.1", 0)))

            def transfer(request_id, receipt):
                return soak.fetch_payload(origin.server_address, "127.0.0.1", origin.token, request_id, receipt)

            client = soak.measure_transfer(transfer, "loopback-receipt")
        origin_receipt, = origin.transfer_observations({"loopback-receipt"})
        self.assertEqual(soak.PAYLOAD_SIZE, client["verified_bytes"])
        self.assertEqual(client["verified_bytes"], origin_receipt["written_bytes"])
        self.assertLessEqual(client["started_at"], client["validated_headers_at"])
        self.assertLessEqual(origin_receipt["accepted_at"], client["validated_headers_at"])
        self.assertLessEqual(origin_receipt["accepted_at"], origin_receipt["last_write_at"])

    def test_transport_profile_requires_the_restricted_tls_origin_route(self):
        outbound = {"protocol": "vless", "tag": "payload", "settings": {"address": "192.0.2.1"}}
        profile = soak.load_profile("192.0.2.1", 8443, 53, outbound)
        default_profile = soak.load_profile("192.0.2.1", 8443, 53)
        self.assertEqual(profile["outbounds"], [default_profile["outbounds"][0], outbound])
        self.assertEqual(profile["routing"]["rules"], [{"type": "field",
            "domain": ["full:" + soak.protocols.SERVER_NAME], "outboundTag": "payload"}])
        self.assertEqual(default_profile["routing"]["rules"][0]["domain"], ["full:" + soak.HOST])

    def test_timeout_preserves_other_transfers_and_readiness_with_no_retry(self):
        report = {"payload_bytes": 0, "samples": {}, "phases": {}}
        state = dict(running=True, protecting=True, tick=23)
        sample = dict(seconds=0, payload_bytes=0, processes={})
        began = set()

        def transfer(request_id, receipt):
            began.add(request_id)
            receipt["validated_headers_at"] = soak.time.monotonic()
            if request_id.endswith("-1"):
                receipt["received_bytes"] = len(soak.CHUNK)
                raise TimeoutError("synthetic transfer")
            receipt["received_bytes"] = soak.PAYLOAD_SIZE
            return soak.PAYLOAD_SIZE

        with patch.object(soak, "sample", return_value=sample), \
                self.assertRaisesRegex(AssertionError, "scheduled Wintun payload failed"):
            soak.run_phase(report, "middle_load", 5, {}, soak.time.monotonic(), transfer,
                           transfers_per_second=3, readiness=lambda: state,
                           origins=lambda request_ids: [dict(request_id=entry) for entry in sorted(request_ids)])
        failure = report["transfer_failure"]
        self.assertEqual(2 * soak.PAYLOAD_SIZE, report["payload_bytes"])
        self.assertEqual(3, len(began))
        self.assertEqual(state, failure["before"]["state"])
        self.assertEqual(state, failure["after"]["state"])
        self.assertEqual("TimeoutError", failure["client"][1]["error"])
        self.assertEqual(len(soak.CHUNK), failure["client"][1]["received_bytes"])
        self.assertEqual(["middle-load-0-0", "middle-load-0-1", "middle-load-0-2"],
                         [entry["request_id"] for entry in failure["origin"]])

    def test_running_sample_alone_does_not_count_as_recovery(self):
        old = dict(tick=20, running=False, protecting=True)
        still_connected = dict(tick=21, running=True, protecting=True)
        with self.assertRaisesRegex(AssertionError, "did not report protected recovery"):
            self.observe([old, still_connected, still_connected, still_connected, still_connected])

    def test_recovery_requires_a_newer_sample_after_forwarding_stops(self):
        old = dict(tick=20, running=False, protecting=True)
        stalled = dict(tick=21, running=False, protecting=True)
        recovered = dict(tick=22, running=True, protecting=True)
        elapsed_ms, timeline = self.observe([None, old, stalled, stalled, recovered])
        self.assertEqual(200, elapsed_ms)
        self.assertEqual([21, 22], [sample["tick"] for sample in timeline])
        self.assertEqual([False, True], [sample["running"] for sample in timeline])

    def test_recovery_fails_on_unprotected_state_or_process_exit(self):
        with self.assertRaisesRegex(AssertionError, "released WFP"):
            self.observe([dict(tick=21, running=False, protecting=False)])
        with self.assertRaisesRegex(AssertionError, "exited"):
            self.observe([], process_code=1)

    def test_soak_summary_keeps_cpu_spikes_separate_from_mean(self):
        samples = []
        for seconds, cpu in ((0.0, 0.0), (5.0, 10.0), (10.0, 10.5)):
            counters = dict(cpu_seconds=cpu, rss_bytes=50, private_bytes=100, handles=20, threads=30)
            samples.append(dict(seconds=seconds, payload_bytes=int(seconds * 10), processes={"xray": counters}))
        measured = soak.summarize(samples)["processes"]["xray"]
        self.assertEqual(105, measured["one_core_cpu_percent"])
        self.assertEqual(200, measured["peak_window_one_core_cpu_percent"])


if __name__ == "__main__":
    unittest.main()
