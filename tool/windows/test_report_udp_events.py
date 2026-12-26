"""Replay CPU spikes, asynchronous counters, queue backlogs and delivery failures."""

import unittest

import release_ipv6_udp as udp
import report_udp_events as events


def fixture(seconds=180, spike=1):
    count = seconds * udp.RATE
    rows = []
    bins = [409, 410, 410, 410, 409] * (2 * seconds) + [0] * 20
    unit = len(udp.HEADER) + udp.SIZE
    for i in range(seconds + 1):
        extra = (i + 90) // 180
        tcp = {"in": 3 * i + extra * 20000, "out": 2 * i, "retransmit": 0}
        progress = udp.RATE * i
        worker = dict(cpu=i / 16, user=i / 32, system=i / 32, cycles=i * 100, rss=1000, private=500)
        rows.append(dict(
            elapsed=i, verified=progress, sample_ms=.3, queue=dict(bytes=0, full=0),
            tcp4=tcp, tcp6=dict(tcp), managed=dict(download_available=True, tick=i // 2 + 1, download=100 * i),
            wintun=dict(bytes_recv=progress * events.IP_BYTES + extra * 20000000,
                        packets_recv=progress + extra * 15000, bytes_sent=i * 100),
            **{"xray.exe": dict(worker, pid=1),
               "tun2socks.exe": dict(worker, pid=2, cpu=i / 16 + extra * spike, user=i / 32 + extra * spike,
                                     cycles=i * 100 + extra * 900)}))
    interface = {"flutter_vless_tun": dict(errin=0, errout=0, dropin=0, dropout=0)}
    data = dict(seconds=seconds, schedule="sweep", reader="native", live_sha256=udp.PINNED,
                tag=udp.published.TAG, sink_mib=2, sink_bytes=2**21, samples=rows,
                sent=count, verified=count, planned=count, origin_packets=count,
                sent_100ms=bins, received_100ms=bins.copy(), origin_bytes=[0, unit, (count + 1) * unit],
                interface_start=interface, interface_end=interface, same_association=True,
                cleanup=True, max_sender_lag_ms=30, min_group_ms=1.5, max_queued_bytes=0,
                full_queue_samples=0, phase_ms=[1.71] * seconds, last_sent_s=seconds - .002,
                last_verified_s=seconds - .001, measurement_s=seconds, mbps=41.94304,
                verified_bytes=count * udp.SIZE, tunnel_bytes=count * unit + 19000000,
                unsent=0, sent_missing=0, missing=0, first_missing=-1, first_lost_ranges=[],
                corrupt=0, duplicates=0, reordered=0,
                max_gap_ms=40, max_gap_end_s=13.2, success=True, delivery_success=True)
    data.update(udp.summarize(rows, seconds))
    data["timing"] = udp.timing(data)
    data["review"] = udp.review(data)
    return data


def interrupted(unsent=0, lost_offsets=()):
    """Use the native reader's ledger format for losses in the last 100 ms."""
    data = fixture()
    sent = data["planned"] - unsent
    ledger = udp.Ledger(data["planned"], b"", 0)
    ledger.seen[:sent] = b"\x01" * sent
    for offset in lost_offsets:
        ledger.seen[sent - 1 - offset] = 0
    ledger.good = ledger.seen.count(1)
    ledger.last, ledger.gap = data["last_verified_s"], data["max_gap_ms"] / 1000
    data.update(ledger.result(sent, data["seconds"], 0))
    data["origin_bytes"][2] -= unsent * data["origin_bytes"][1]
    data["origin_packets"] = sent
    data["sent_100ms"][-21] -= unsent
    data["received_100ms"][-21] -= data["missing"]
    data["samples"][-1]["verified"] = ledger.good
    if unsent:
        # A partial final second has no phase measurement.
        data["phase_ms"].pop()
        data["timing"] = udp.timing(data)
        data["review"] = udp.review(data)
    data["delivery_success"] = data["success"] = False
    return data


class EventReports(unittest.TestCase):
    def test_isolated_peak_kept_with_secondary_counters(self):
        data = fixture()
        result = events.inspect(data)
        summary = result["summary"]
        self.assertEqual(summary["peak_second"], 90)
        self.assertEqual(summary["tun_cycles_at_peak_ratio"], 10)
        self.assertEqual(summary["tcp4_at_peak"], 20003)
        self.assertEqual(summary["wintun_residual_at_peak"], 20000000)
        self.assertEqual(summary["other_managed_bytes"], 19000000)
        self.assertEqual(summary["cpu_5s_p99"], 32.5)
        self.assertEqual(summary["cpu_5s_p99_verdict"], "below_limit")
        self.assertEqual([m["peak_cpu"] for m in result["minutes"]], [12.5, 112.5, 12.5])
        self.assertTrue({88, 89, 90, 91, 92, 14} <= {r["second"] for r in result["events"]})
        self.assertEqual(data["review"], ["peak"])

    def test_hourly_five_second_gate_preserves_original_success(self):
        # Twenty spikes affect fewer than 1% of 1 s windows but over 1%
        # of the 720 non-overlapping 5 s windows.
        data = fixture(seconds=3600, spike=2)
        summary = events.inspect(data)["summary"]
        self.assertEqual((data["p99_cpu"], data["high_intervals"]), (12.5, 20))
        self.assertTrue(data["success"])
        self.assertEqual(summary["cpu_5s_p99"], 52.5)
        self.assertEqual(summary["cpu_5s_p99_verdict"], "blocked")
        data.update(tun_build="guard", live_sha256=udp.worker_hashes("guard"))
        with self.assertRaisesRegex(AssertionError, "Five-second"):
            events.check_hour(data, events.inspect(data), "steady")

    def test_strict_hour_checks_actual_workload_and_keeps_review_flags(self):
        data = fixture(seconds=3600)
        data.update(tun_build="guard", live_sha256=udp.worker_hashes("guard"))
        report = events.inspect(data)
        events.check_hour(data, report, "steady")
        self.assertIn("peak", data["review"])
        with self.assertRaisesRegex(AssertionError, "Wrong hourly"):
            events.check_hour(data, report, "mixed")
        data["phase_ms"][:2] = [0, 0]
        data["timing"] = udp.timing(data)
        data["review"] = udp.review(data)
        with self.assertRaisesRegex(AssertionError, "unconfirmed"):
            events.check_hour(data, events.inspect(data), "steady")

    def test_mixed_hour_distinguishes_overlap_from_final_tcp_totals(self):
        data = fixture(seconds=3600)
        data.update(tun_build="guard", live_sha256=udp.worker_hashes("guard"),
                    delayed_reads=True, mixed=True, side_replies=[])
        for t, protocol, ms in udp.udp_side_flow.schedule(3600):
            row = dict(protocol=protocol, delay_ms=ms, sent_s=t, read_s=t + ms / 1000,
                       done_s=t + ms / 1000 + .01, verified=31 if protocol == "tcp" else 43)
            if protocol == "tcp" and ms in udp.udp_side_flow.BURST_HOLDS_MS:
                row["burst"] = dict(verified=7_500_000, before_read=7_500_000,
                                    sent_s=t+.01, first_s=t+.02, sent_done_s=t+.06, done_s=t+.1)
            data["side_replies"].append(row)
        data["side_replies"][6]["burst"].update(before_read=1, done_s=91)
        report = events.inspect(data)
        events.check_hour(data, report, "mixed")
        self.assertEqual([r["completed_before_read"] for r in report["overlap"]], [20, 19, 20])
        self.assertEqual(report["overlap"][1]["min_before_read"], 1)
        self.assertEqual(sum(r["verified_bytes"] for r in report["overlap"]), 450_000_000)
        with self.assertRaisesRegex(AssertionError, "Wrong hourly"):
            events.check_hour(data, report, "delayed-peer")

    def test_rolling_peak_is_reviewed_separately_from_aligned_blocks(self):
        data = fixture()
        # Two pulses straddle the boundary at 90 s.
        for row in data["samples"][91:]:
            row["tun2socks.exe"]["cpu"] += 1
            row["tun2socks.exe"]["user"] += 1
        data.update(udp.summarize(data["samples"], data["seconds"]))
        data["review"] = udp.review(data)
        data["success"] = udp.passes(data)
        summary = events.inspect(data)["summary"]
        self.assertIn("sustained", data["review"])
        self.assertEqual(data["rolling_5s_peak"], 52.5)
        self.assertEqual(summary["cpu_5s_p99"], 32.5)
        self.assertEqual(summary["cpu_5s_p99_verdict"], "below_limit")

    def test_five_second_threshold_and_unconfirmed_intervals(self):
        data = fixture(spike=1.875)
        summary = events.inspect(data)["summary"]
        self.assertEqual(summary["cpu_5s_p99"], 50)
        self.assertEqual(summary["cpu_5s_p99_verdict"], "blocked")
        for reason in ("clock", "phase", "late"):
            with self.subTest(reason=reason):
                data = fixture()
                if reason == "clock":
                    data["samples"][3]["elapsed"] += 0.6
                    data.update(udp.summarize(data["samples"], data["seconds"]))
                elif reason == "phase":
                    data["phase_ms"][:2] = [0, 0]
                else:
                    data["last_sent_s"] = data["seconds"] + .01
                data["timing"] = udp.timing(data)
                data["review"] = udp.review(data)
                data["delivery_success"] = udp.delivery_passes(data)
                data["success"] = udp.passes(data)
                self.assertEqual(events.inspect(data)["summary"]["cpu_5s_p99_verdict"], "unconfirmed")
        data = fixture()
        data["samples"].pop()
        with self.assertRaisesRegex(AssertionError, "Missing one-second"):
            events.inspect(data)

    def test_receiver_backlog_can_cancel_in_a_longer_window(self):
        data = fixture()
        data["samples"][14]["verified"] -= 500
        result = events.inspect(data)
        rows = {r["second"]: r for r in result["events"]}
        self.assertEqual(rows[14]["wintun_rx_residual"], 500 * events.IP_BYTES)
        self.assertEqual(rows[15]["wintun_rx_residual"], -500 * events.IP_BYTES)
        self.assertEqual(result["minutes"][0]["wintun_rx_residual"], 0)

    def test_slow_peer_backlog_can_drain_without_erasing_earlier_loss(self):
        data = fixture()
        data["delayed_reads"] = True
        data["side_replies"] = [
            dict(protocol=p, delay_ms=ms, sent_s=t, read_s=t + ms / 1000, done_s=t + ms / 1000 + .01,
                 verified=31 if p == "tcp" else 43)
            for t, p, ms in udp.udp_side_flow.PLAN]
        bins = data["received_100ms"]
        bins[110] -= 29
        bins[635] -= 300
        bins[637] += 300  # Drain between the two grid points bracketing the read.
        rows = events.peer_windows(data)
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[4]["protocol"], "tcp")
        self.assertEqual(rows[4]["delay_ms"], 1703)
        self.assertEqual([rows[4][k] for k in ("before", "peak", "read_floor", "read_ceil", "after_1s")],
                         [29, 329, 329, 29, 29])
        self.assertEqual((rows[4]["read_floor_s"], rows[4]["read_ceil_s"]), (63.7, 63.8))
        self.assertEqual(rows[0]["read_floor_s"], rows[0]["read_ceil_s"])
        self.assertEqual(rows[5]["peak"], 29)
        data["side_replies"].pop()
        with self.assertRaisesRegex(AssertionError, "Incomplete side"):
            events.peer_windows(data)

    def test_missing_and_stale_counters_stay_unknown(self):
        a, b = fixture()["samples"][:2]
        a["wintun"] = None
        a["tcp4"]["in"] = 2 ** 32 - 1
        row = events.window(a, b)
        self.assertEqual(row["tcp4_in"], 4)
        self.assertIsNone(row["managed_download"])
        self.assertIsNone(row["wintun_rx_residual"])

    def test_a_real_loss_is_replayable_but_cannot_be_hidden(self):
        data = interrupted(lost_offsets=[1])
        events.inspect(data)
        data["success"] = True
        with self.assertRaisesRegex(AssertionError, "verdict"):
            events.inspect(data)

    def test_unsent_tail_is_never_a_loss_range(self):
        data = interrupted(unsent=5)
        self.assertEqual(events.inspect(data)["summary"]["cpu_5s_p99_verdict"], "unconfirmed")
        self.assertEqual(data["first_missing"], data["sent"])
        self.assertEqual(data["first_lost_ranges"], [])
        data = interrupted(unsent=5, lost_offsets=[1, 2, 4])
        events.inspect(data)
        n = data["sent"]
        self.assertEqual(data["first_missing"], n - 5)
        for ranges in ([], [[n - 5, n - 3], [n - 3, n - 2]], [[n - 5, n - 3], [n - 4, n - 3]],
                       [[n - 5, n - 4], [n, n + 2]], [[n - 5, n - 3]], [[n - 5, n - 5]]):
            with self.subTest(ranges=ranges), self.assertRaisesRegex(AssertionError, "loss range"):
                events.inspect({**data, "first_lost_ranges": ranges})

    def test_truncated_ledger_requires_room_for_the_hidden_suffix(self):
        data = interrupted(unsent=2, lost_offsets=range(0, 130, 2))
        self.assertEqual((len(data["first_lost_ranges"]), data["sent_missing"]), (64, 65))
        events.inspect(data)
        data["first_lost_ranges"][-1] = [data["sent"] - 2, data["sent"] - 1]
        with self.assertRaisesRegex(AssertionError, "loss ranges"):
            events.inspect(data)

    def test_reject_inconsistent_receipts(self):
        data = fixture()
        for field, value in dict(tun_build="candidate", peak_cpu=10, mean_cpu=1, sent_missing=2,
                                 missing=997, first_missing=0, first_lost_ranges=[[0, 997]],
                                 sent_100ms=[], max_queued_bytes=1, delivery_success=False).items():
            with self.subTest(field=field), self.assertRaises(AssertionError):
                events.inspect({**data, field: value})


if __name__ == "__main__":
    unittest.main()
