"""Offline tests for the Go/HEV thread attribution report."""
import json
from pathlib import Path
import tempfile
import unittest

from report_udp_cpu import group_delivery, queue_delivery, series, summary, validate_flows, write


def samples():
    # 10% HEV and 40% Go. 1% of the process is deliberately unattributed.
    return [dict(uptime_ns=i * 5_000_000_000, hev=1, go=3, missed=0, left=0, added=0,
                 hev_us=i * 500_000, go_us=i * 2_000_000, user_us=i * 800_000,
                 system_us=i * 1_750_000, hev_sys_us=i * 300_000, go_sys_us=i * 1_400_000)
            for i in range(14)]


class Attribution(unittest.TestCase):
    def test_only_full_windows_and_independent_totals(self):
        rows = series(samples(), 1, 61)
        self.assertEqual(len(rows), 11)
        self.assertEqual((rows[0]["start_s"], rows[-1]["end_s"]), (4, 59))
        for w in rows:
            self.assertEqual((w["cpu"], w["other"], w["go"], w["hev"]), (51, 1, 40, 10))
            self.assertEqual((w["go_sys"], w["hev_sys"]), (28, 6))

    def test_counts_have_actual_wall_time_denominator(self):
        data = samples()
        data[4]["uptime_ns"] += 500_000_000
        self.assertAlmostEqual(series(data, 0, 60)[3]["cpu"], 51 * 5 / 5.5)

    def test_reject_incomplete_thread_counts(self):
        for key, value in (("go", 0), ("hev", 2), ("missed", 1), ("go_us", 0),
                           ("system_us", 1), ("hev_sys_us", 4_000_000)):
            data = samples()
            data[6][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                series(data, 1, 61)

    def test_no_interpolation(self):
        data = samples()
        del data[4]
        with self.assertRaises(ValueError):
            series(data, 1, 61)
        with self.assertRaises(ValueError):
            series(samples(), 1, 41)

    def test_abort_after_three_sends_keeps_bytes_and_no_fictitious_cpu(self):
        metrics = dict(gomaxprocs=6, gogc=10, memory_limit_bytes=30*1024**2, gc_cycles=0,
                       gc_cpu_seconds=0, heap_allocated_total_bytes=0, heap_live_bytes=0, runtime_memory_bytes=0)
        poll = dict(metrics=metrics, cpu=samples()[:2], arm="stock", generation=3, pid=7)
        bins = [3] + [0]*699
        r = dict(phase="loopback-udp", disconnected=True, udpStep="verified", goBefore=poll, goAfter=poll,
                 goArm="stock", stage="failed", transferStartedAt=1., lastBodyAt=1.01, planned=245760,
                 sent=3, received=3, unsent=245757, verifiedBytes=3840, lost=0, sendErrno=55, receiveErrno=0,
                 sentBy100ms=bins, receivedBy100ms=bins, payloadSize=1280, seconds=.01, setupRTTMs=5.,
                 maxGapMs=10., maxSenderLagMs=1., maxSendGapMs=5., duplicates=0, reordered=0, badPackets=0,
                 offeredMbps=3.072, mbps=3.072, exact=False, rateOK=False)
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)/"s01"
            path.mkdir()
            (path/"provider.csv").write_text("pid,generation,footprint_bytes\n7,3,20000000\n")
            def read(**changes):
                (path/"receipt.json").write_text(json.dumps({**r, **changes}))
                return summary(path)
            row, windows = read()
            self.assertEqual((row["sent"], row["unsent"], row["send_errno"]), (3, 245757, 55))
            self.assertEqual((row["cpu"], row["cpu_peak"], row["at_least_50"]), (None, None, None))
            self.assertFalse(row["passed"])
            self.assertEqual(windows, [])
            previous = path / "iphone-windows.csv"
            previous.write_text("stale")
            write(previous, windows)
            self.assertFalse(previous.exists())
            for wrong in (dict(sentBy100ms=[0]*700), dict(stage="complete"), dict(sendErrno=0), dict(lost=-1)):
                with self.subTest(wrong=next(iter(wrong))), self.assertRaises(ValueError):
                    read(**wrong)

    def test_partial_attribution_preserves_process_peak(self):
        data = samples()
        data[4]["missed"] = 1
        rows = series(data, 1, 61, keep_incomplete=True)
        self.assertEqual(sum(bool(r["missed_at_edges"]) for r in rows), 2)
        self.assertEqual(max(r["cpu"] for r in rows), 51)


def receipt(count=4):
    def flow(index):
        return dict(index=index, sent=245760 // count, received=245760 // count,
                    unsent=0, lost=0, duplicates=0, reordered=0, badPackets=0, wrongClient=0,
                    verifiedBytes=314572800 // count, setupRTTMs=9, maxGapMs=12.4 + index)
    return dict(flow(0), udpFlows=count, planned=245760, payloadSize=1280,
                perFlow=[flow(i) for i in range(count)], sent=245760, received=245760, verifiedBytes=314572800)


class FlowTests(unittest.TestCase):
    def test_exact_split_and_legacy(self):
        for count in (1, 4, 8):
            self.assertEqual(validate_flows(receipt(count)), (count, 12.4 + (count - 1)))
        self.assertEqual(validate_flows({"maxGapMs": 22}), (1, 22))

    def test_flow_imbalance(self):
        for key in ("index", "sent", "received", "lost", "duplicates", "reordered", "wrongClient", "verifiedBytes"):
            r = receipt()
            r["perFlow"][0][key] += 1
            with self.subTest(key=key), self.assertRaises(ValueError):
                validate_flows(r)
        r = receipt()
        r["perFlow"][0]["maxGapMs"] = float("nan")
        with self.assertRaises(ValueError):
            validate_flows(r)
        with self.assertRaises(ValueError):
            validate_flows(receipt(2))

    def test_grouped_sdk_counts_only_accepted_prefix(self):
        before = dict(group_enabled=True, group_calls=0, group_packets=0, group_offered=0, group_scalar=0)
        after = dict(group_enabled=True, group_calls=30, group_packets=100, group_offered=117, group_scalar=28)
        def check(a=before, b=after, arm="queue", variant="channels-wait-group"):
            return group_delivery(a, b, arm, variant, 124, 4)
        self.assertTrue(check())
        self.assertTrue(check(variant="channels-group"))
        self.assertTrue(check({}, {}, variant="channels"))
        for changes in (dict(group_scalar=11), dict(group_packets=117), dict(group_calls=14),
                        dict(group_calls=59), dict(group_offered=125), dict(group_offered=99),
                        dict(group_packets=0, group_scalar=128)):
            with self.subTest(changes=changes):
                self.assertFalse(check(b=dict(after, **changes)))
        for changes in (dict(group_calls=1), dict(group_scalar=True), dict(group_enabled=False)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                check(a=dict(before, **changes))
        with self.assertRaises(ValueError):
            check(variant="channels-wait")
        with self.assertRaises(ValueError):
            check(b={})
        zero = dict(before, group_enabled=False)
        self.assertTrue(check(zero, zero, "peer"))
        self.assertFalse(check(zero, dict(zero, group_scalar=1), "peer"))

    def test_native_proof_per_association(self):
        metrics = dict(queue_heads=45764, queue_queued=200000, queue_popped=200000, queue_errors=0,
                       queue_empty=45762, queue_active=4, queue_peak=18, queue_stale=0,
                       queue_disposed=0, peer_writes=245764)
        self.assertTrue(queue_delivery(metrics, "queue", receipt(), 4, True))
        self.assertFalse(queue_delivery(metrics, "peer", receipt(), 4, True))
        for key, value in (("queue_heads", 45760), ("queue_queued", 199999), ("peer_writes", 245763),
                           ("queue_disposed", 1), ("queue_errors", 1), ("queue_stale", 1),
                           ("queue_peak", 257), ("queue_active", 3), ("queue_empty", 0)):
            m = dict(metrics)
            m[key] = value
            with self.subTest(key=key):
                self.assertFalse(queue_delivery(m, "queue", receipt(), 4, True))
        metrics["queue_heads"] = 45760
        self.assertTrue(queue_delivery(metrics, "queue", receipt(1), 1, False))


if __name__ == "__main__":
    unittest.main()
