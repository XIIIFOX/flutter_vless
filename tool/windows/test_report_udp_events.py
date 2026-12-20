"""Replay CPU spikes, asynchronous counters, queue backlogs and delivery failures."""

import unittest

import release_ipv6_udp as udp
import report_udp_events as events


def fixture():
    seconds = 180
    count = seconds * udp.RATE
    rows = []
    bins = [409, 410, 410, 410, 409] * (2 * seconds) + [0] * 20
    unit = len(udp.HEADER) + udp.SIZE
    for i in range(seconds + 1):
        extra = int(i >= 90)
        tcp = {"in": 3 * i + extra * 20000, "out": 2 * i, "retransmit": 0}
        progress = udp.RATE * i
        worker = dict(cpu=i / 16, user=i / 32, system=i / 32, cycles=i * 100, rss=1000, private=500)
        rows.append(dict(
            elapsed=i, verified=progress, sample_ms=.3, queue=dict(bytes=0, full=0),
            tcp4=tcp, tcp6=dict(tcp), managed=dict(download_available=True, tick=i // 2 + 1, download=100 * i),
            wintun=dict(bytes_recv=progress * events.IP_BYTES + extra * 20000000,
                        packets_recv=progress + extra * 15000, bytes_sent=i * 100),
            **{"xray.exe": dict(worker, pid=1),
               "tun2socks.exe": dict(worker, pid=2, cpu=i / 16 + extra, user=i / 32 + extra,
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
                unsent=0, sent_missing=0, first_lost_ranges=[], corrupt=0, duplicates=0, reordered=0,
                max_gap_ms=40, max_gap_end_s=13.2, success=True, delivery_success=True)
    data.update(udp.summarize(rows, seconds))
    data["timing"] = udp.timing(data)
    data["review"] = udp.review(data)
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
        self.assertEqual([m["peak_cpu"] for m in result["minutes"]], [12.5, 112.5, 12.5])
        self.assertTrue({88, 89, 90, 91, 92, 14} <= {r["second"] for r in result["events"]})
        self.assertEqual(data["review"], ["peak"])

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
        bins[639] += 300
        rows = events.peer_windows(data)
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[4]["protocol"], "tcp")
        self.assertEqual(rows[4]["delay_ms"], 1703)
        self.assertEqual([rows[4][k] for k in ("before", "peak", "at_read", "after_1s")],
                         [29, 329, 329, 29])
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
        data = fixture()
        data["received_100ms"][-21] -= 1
        data["samples"][-1]["verified"] -= 1
        data["verified"] -= 1
        data["sent_missing"] = 1
        data["verified_bytes"] -= udp.SIZE
        data["mbps"] = data["verified_bytes"] * 8 / data["seconds"] / 1e6
        data["delivery_success"] = data["success"] = False
        events.inspect(data)
        data["success"] = True
        with self.assertRaisesRegex(AssertionError, "verdict"):
            events.inspect(data)

    def test_reject_inconsistent_receipts(self):
        data = fixture()
        for field, value in dict(tun_build="candidate", peak_cpu=10, mean_cpu=1, sent_missing=2,
                                 sent_100ms=[], max_queued_bytes=1, delivery_success=False).items():
            with self.subTest(field=field), self.assertRaises(AssertionError):
                events.inspect({**data, field: value})


if __name__ == "__main__":
    unittest.main()
