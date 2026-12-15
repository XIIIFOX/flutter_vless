"""Socket-free negative controls for long hosted Wintun trials."""
import unittest
from unittest.mock import patch

import runtime_udp_downlink as udp
import runtime_udp_sustained as load


def receipt(seconds):
    def stats(offset):
        return dict(offset=offset, alloc=350000, totalalloc=offset + 1, numgc=offset // 2)
    windows = seconds // 5
    packets = seconds * udp.RATE
    return dict(concurrent=dict(before=stats(0), after=stats(seconds), idle=stats(seconds + 15),
        go=[stats(offset) for offset in load.stats_times(seconds)],
        waves=[dict(offset=n, ended_s=n + 21, connections=200, flows=[None]*200, start_lag_max_ms=10)
               for n in load.WAVES[seconds]]),
        origin_socket=dict(before=True, after=True), receive_buffer=dict(after=524288),
        payload_bytes=packets * udp.SIZE, udp=dict(verified=packets, sent=packets, missing=0,
        origin=dict(datagrams=packets), timeline=dict(missing_ids=0), cycles=dict(sampled_packets=packets),
        checks=dict(cpu=True, scheduler_coverage=True, scheduler_cpu=True),
        limited=False, received_mbps=41.94, windows=[{}]*windows, schedule=dict(windows=[{}]*windows)))


class SustainedTests(unittest.TestCase):
    def test_isolated_durations(self):
        for size in (180, 3600):
            with self.assertRaises(TimeoutError), load.duration(size):
                self.assertEqual(udp.COUNT, size * 4096)
                with self.assertRaises(ValueError), load.duration(size):
                    pass
                raise TimeoutError
            self.assertEqual((udp.COUNT, udp.SECONDS), (245760, 60))
        for mode in ("", "hour", "test-ipv4", "hour-ipv6-limited", "comparison"):
            with self.assertRaises(ValueError):
                load.profile(mode)
        self.assertEqual(load.profile("hour-ipv6"), (3600, "udp-ipv6"))
        self.assertEqual(load.profile("pilot-ipv4"), (180, "udp-ipv4"))
        self.assertEqual(load.profile("portable-ipv6"), (180, "udp-ipv6"))
        for family in ("ipv4", "ipv6"):
            self.assertEqual(load.profile("portable60-" + family), (3600, "udp-" + family))
        with self.assertRaises(ValueError):
            load.profile("portable60-ipv6-limited")

    def test_peer_eof_probe_only_on_diagnostic_profile(self):
        import runtime_transport_fixture as fixture
        self.assertEqual(load.profile("portablepeer2-ipv6"),(180,"udp-ipv6"))
        with self.assertRaises(ValueError):
            load.profile("portablepeer2-ipv4")
        outbound = dict(protocol="freedom",settings={"redirect":"127.0.0.1:12345"})
        peer = dict(inbounds=[dict(protocol="vless")], outbounds=[outbound])
        with self.assertRaises(ValueError):
            fixture.isolate_tcp_eof(peer,fixture.VISION)
        fixture.isolate_tcp_eof(peer,load.TCP)
        self.assertEqual(peer["policy"], {"levels":{"0":{"uplinkOnly":2}}})
        self.assertEqual(peer["outbounds"][0]["settings"]["redirect"],"127.0.0.1:12345")
        with self.assertRaises(ValueError):
            fixture.isolate_tcp_eof(peer,load.TCP)
        r = receipt(180)
        r.update(udp_duration="portablepeer2-ipv6", tun_sha256="abc", peer_uplink_only_s=2,
                 portable=dict(runtime_socket_readback=False,arms={"B":{"tun_sha256":"abc"}}))
        r["concurrent"]["tcp_phases"] = True
        self.assertTrue(load.assess(r,180))
        r["peer_uplink_only_s"] = 1
        self.assertFalse(load.assess(r,180))

    def test_checkpoints_are_additive_and_only_for_ipv6(self):
        for mode, seconds in (("checkpoint",180),("checkpoint60",3600)):
            self.assertEqual(load.profile(mode+"-ipv6"),(seconds,"udp-ipv6"))
            with self.assertRaises(ValueError):
                load.profile(mode+"-ipv4")
            r = receipt(seconds)
            r.update(checkpoint_inputs=["1"*64],checkpoint=dict(valid=True,verified=True))
            self.assertTrue(load.assess(r,seconds))
            for key in ("valid","verified"):
                r["checkpoint"][key] = False
                self.assertFalse(load.assess(r,seconds))
                r["checkpoint"][key] = True
            r["udp"]["checks"]["integrity"] = False
            self.assertFalse(load.assess(r,seconds))

    def test_checkpoint_error_is_sanitized_and_preserves_delivery(self):
        for error in (TimeoutError, ValueError, TypeError, KeyError):
            r = receipt(180)
            r.update(udp_duration="checkpoint-ipv6", checkpoint_inputs=["1"*64])
            with patch("runtime_udp_checkpoint.collect", side_effect=error("sensitive content")):
                load.collect_checkpoint(None, r)
            self.assertEqual(r["checkpoint_error"], error.__name__)
            self.assertNotIn("sensitive content", str(r))
            self.assertNotIn("checkpoint", r)
            self.assertFalse(load.assess(r, 180))
            self.assertTrue(r["udp"]["checks"]["exact_delivery"])
            self.assertFalse(r["udp"]["checks"]["stage_coverage"])
            r["checkpoint"] = dict(valid=True, verified=True)
            self.assertFalse(load.assess(r, 180))
            del r["checkpoint_inputs"], r["checkpoint_error"]
            self.assertFalse(load.assess(r, 180))

    def test_missing_data_or_failed_original_gate_stay_red(self):
        for seconds in (180, 3600):
            self.assertTrue(load.assess(receipt(seconds), seconds))
            for key, value in (("verified", 0), ("sent", 0), ("missing", 1), ("received_mbps", 41.92),
                               ("schedule", {"windows": [{}]*12}), ("limited", True)):
                report = receipt(seconds)
                report["udp"][key] = value
                self.assertFalse(load.assess(report, seconds))
            for key in ("cpu", "scheduler_cpu", "scheduler_coverage", "cycle_coverage", "progress"):
                report = receipt(seconds)
                report["udp"]["checks"][key] = False
                self.assertFalse(load.assess(report, seconds))

    def test_wave_and_heap_evidence(self):
        for seconds in (180, 3600):
            for due in load.WAVES[seconds]:
                self.assertTrue({due-3, due+9, due+23}.issubset(load.stats_times(seconds)))
            for key in ("waves", "go"):
                for broken in ("remove", "error"):
                    report = receipt(seconds)
                    rows = report["concurrent"][key]
                    if broken == "remove":
                        rows.pop()
                    else:
                        rows[0]["error"] = "TimeoutError"
                    self.assertFalse(load.assess(report, seconds))
            report = receipt(seconds)
            report["concurrent"]["go"][-1]["numgc"] = 0
            self.assertFalse(load.assess(report, seconds))

    def test_early_exit_and_wave_failure(self):
        t = load.Sustained("udp-ipv4", 180, None)
        data = {"waves": []}
        t.stop.set()
        t.ready.set()
        t.waves(data, None, None, None)
        self.assertEqual(data["waves"], [])
        t.stop.clear()
        t.epoch = 0
        with patch.object(load.churn, "burst", side_effect=TimeoutError), patch.object(load.time, "monotonic", return_value=200):
            t.waves(data, None, None, None)
        self.assertEqual([r["error"] for r in data["waves"]], ["TimeoutError"] * 3)


if __name__ == "__main__":
    unittest.main()
