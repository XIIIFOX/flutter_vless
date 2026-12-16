"""Offline negative controls for the owner-only UDP fixture."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from build import sources
from observe import check_tcp_mode
from report import main, tcp_phases
from report import annotate_drops, audit, diagnostic, CANDIDATE_HASH, RATE, SIZE, NS


def fixture(seconds=5):
    rows = []
    for i in range(seconds + 2):
        j = min(i, seconds)
        rows.append(dict(ns=(i+1)*NS, read_ns=150000, verified_bytes=j*RATE*SIZE,
                         tun=dict(ticks=6*j, rss_pages=4096),
                         client=dict(ticks=5*j, rss_pages=8192),
                         server=dict(ticks=8*j, rss_pages=10240)))
    return dict(arm="patched", qualified=True, xray_ws=True, workerAlive=True,
                apk_sha256="1"*64, ticks_hz=100, page_bytes=4096, seconds=seconds,
                samples=rows, planned=seconds*RATE, sent=seconds*RATE, verified=seconds*RATE,
                highest=seconds*RATE-1, missing=0, firstMissing=seconds*RATE,
                bad=0, duplicates=0, reordered=0, start_ns=NS,
                end_ns=(seconds+1)*NS, last_ns=(seconds+1)*NS, send_gap_ns=2000000,
                max_gap_ns=3000000, sink_capacity=524288)


def combined(seconds=120):
    r = dict(fixture(seconds), arm="candidate", worker_sha256=CANDIDATE_HASH)
    for sample in r["samples"]:
        sample["sent"] = sample["verified_bytes"] // SIZE
    meter = dict(total=r["verified"], max10=88, max100=592)
    r["pressure"] = dict(mode="steady", server_request=262144, server_readback=None,
                         standalone_before=229376, standalone_after=524288, planned_pause_ms=0,
                         pause_ns=0, paced=True, send=meter, sink=meter)
    rows = []
    for wave, offset in enumerate((1200, 2400, 3300) if seconds == 3600 else (10, 40, 70)):
        for i in range(200):
            n = wave * 200 + i
            start = r["start_ns"] + offset * NS + i * 100000000 + 250000
            rows.append(dict(id=n, port=23000+n-(100 if 100 <= i < 120 else 0), start_ns=start,
                             connected_ns=start+250000, payload_ns=start+750000,
                             end_ns=start+1250000, verified=True))
    r["tcp"] = dict(replies=600, peerErrors=0, rows=rows)
    return r


def half_close(seconds=120):
    r = combined(seconds)
    r["tcp"]["client_half_close"] = True
    for row in r["tcp"]["rows"]:
        row.update(half_close_ns=row["connected_ns"]+100000, eof_ns=row["payload_ns"]+100000)
    return r


def write_fixture(path, name, data):
    receipt = path / (name + ".json")
    receipt.write_text(json.dumps(data))
    (path / (name + "-progress.jsonl")).write_text("".join(json.dumps(s)+"\n" for s in data["samples"]))
    live = dict(origin=0, server=0, client=0, tun=0, sink=0)
    (path / (name + "-drops.jsonl")).write_text("".join(
        json.dumps(dict(stage=s, InErrors=0, RcvbufErrors=0, drops=live if s == 6 else {})) + "\n"
        for s in ("before", 6, "after")))
    return receipt


class CombinedTests(unittest.TestCase):
    def test_client_timer_must_be_tcp_only_and_keeps_original_deadline(self):
        trial = combined()
        policy = dict(network="tcp", tcp_level=1, uplinkOnly=2, udp_level=0)
        trial["tcp"].update(client_control="client-uplink2", tcp_slots=32, client_tcp_policy=policy)
        row = trial["tcp"]["rows"][0]
        row["end_ns"] = row["payload_ns"] + 2*NS
        result, _ = audit("timer", trial)
        self.assertFalse(result["passed"])
        self.assertEqual(result["tcp_client_uplink_only_s"], 2)
        for mutation in (dict(network="udp"), dict(tcp_level=0), dict(udp_level=1), dict(uplinkOnly=1),
                         dict(udp_level=False), dict(tcp_level=True)):
            trial["tcp"]["client_tcp_policy"] = dict(policy, **mutation)
            with self.assertRaises(ValueError):
                audit("timer", trial)
        trial = half_close()
        trial["tcp"]["client_tcp_policy"] = policy
        with self.assertRaises(ValueError):
            audit("two-controls", trial)

    def test_matched_default_policy_and_tcp_parallelism(self):
        trial = combined()
        trial["tcp"].update(client_control="client-pool32", tcp_slots=32)
        result, _ = audit("matched", trial)
        self.assertEqual(result["tcp_slots"], 32)
        self.assertNotIn("tcp_client_uplink_only_s", result)
        self.assertTrue(result["passed"])
        for mutation in (dict(client_control="client-uplink2"), dict(tcp_slots=16),
                         dict(client_half_close=True), dict(client_tcp_policy={})):
            with self.assertRaises(ValueError):
                audit("conflict", dict(trial, tcp=dict(trial["tcp"], **mutation)))
        with tempfile.TemporaryDirectory() as out:
            baseline, timed = Path(out)/"base", Path(out)/"timed"
            baseline.mkdir()
            timed.mkdir()
            sources(baseline, True, False, True, combined=True, client_pool32=True)
            sources(timed, True, False, True, combined=True, client_uplink2=True)
            for name in ("LocalPeer.java", "LocalUdp.java", "Launch.java", "TupleVpn.java", "Pressure.java"):
                self.assertEqual((timed/name).read_bytes(), (baseline/name).read_bytes())
            self.assertIn("new ThreadPoolExecutor(33, 33,", (baseline/"LocalPeer.java").read_text())
            for folder in (baseline, timed):
                self.assertIn("newFixedThreadPool(32)", (folder/"TcpWaves.java").read_text())
            self.assertNotIn("ClientUplink", (baseline/"XrayChain.java").read_text())
            self.assertFalse((baseline/"ClientUplink.java").exists())

    def test_dedicated_policy_apk_has_ordinary_client_and_server_settings(self):
        marker = b"Ltest/vless/tuple/TcpWaves;"
        common = marker + b"\0client_control\0tcp_slots\0"
        timer = common + b"client-uplink2\0Ltest/vless/tuple/ClientUplink;\0client_tcp_policy\0fixture-tcp-uplink2"
        check_tcp_mode(common+b"client-pool32", True, False, False, True)
        check_tcp_mode(timer, True, False, True)
        for dex, half, enabled in ((timer, True, True), (marker, False, True),
                                   (timer[:-1], False, True), (timer, False, False)):
            with self.assertRaises(ValueError):
                check_tcp_mode(dex, True, half, enabled)
        with tempfile.TemporaryDirectory() as out:
            root = Path(out)
            with self.assertRaises(ValueError):
                sources(root, True, False, True, True, True, True)
            sources(root, True, False, True, True, False, True)
            chain = (root / "XrayChain.java").read_text()
            client = (root / "ClientUplink.java").read_text()
            waves = (root / "TcpWaves.java").read_text()
            self.assertIn('if ("server".equals(role)) config = Pressure.get().server(config);', chain)
            self.assertIn('if ("client".equals(role)) config = ClientUplink.configure(config);', chain)
            self.assertIn('new JSONObject(original.toString()).put("tag", TCP)', client)
            self.assertIn('user(tcp).put("level", 1)', client)
            self.assertIn('.put("network", "tcp").put("outboundTag", TCP)', client)
            self.assertIn('new JSONObject().put("uplinkOnly", 2)', client)
            self.assertIn('ClientUplink.report()', waves)
            self.assertNotIn("socket.shutdownOutput();", waves)
            self.assertIn("socket.setSoTimeout(8000);", waves)
            self.assertIn("if (reader.read() != -1)", waves)

    def test_half_close_and_eof_required_without_changing_deadline(self):
        trial = half_close()
        self.assertTrue(audit("client", trial)[0]["passed"])
        timing = next(tcp_phases("client", trial))
        self.assertEqual(timing["shutdown_ms"], 0.35)
        self.assertEqual(timing["eof_wait_ms"], 0.1)
        self.assertEqual(timing["local_close_ms"], 0.4)
        old = next(tcp_phases("old", combined()))
        self.assertEqual(timing["post_payload_ms"], old["post_payload_ms"])
        self.assertIsNone(old["eof_wait_ms"])
        self.assertIsNone(old["local_close_ms"])
        row = trial["tcp"]["rows"][220]
        row["end_ns"] = row["eof_ns"] = row["start_ns"] + NS
        self.assertFalse(audit("one-second", trial)[0]["passed"])
        for field in ("half_close_ns", "eof_ns"):
            r = half_close()
            r["tcp"]["rows"][17].pop(field)
            with self.assertRaises(ValueError):
                audit("missing", r)
            r["tcp"]["rows"][17][field] = 1
            with self.assertRaises(ValueError):
                audit("early", r)
        r = half_close()
        del r["tcp"]["client_half_close"]
        with self.assertRaises(ValueError):
            audit("relabelled", r)
        r = combined()
        r["tcp"]["client_half_close"] = True
        with self.assertRaises(ValueError):
            audit("wrong-apk", r)

    def test_dex_variant_and_source_order(self):
        old = b"Ltest/vless/tuple/TcpWaves;"
        new = old + b"\0client_half_close\0half_close_ns\0eof_ns"
        check_tcp_mode(new, True, True)
        check_tcp_mode(old, True, False)
        for dex, combined_mode, half in ((new, True, False), (old, True, True), (new, False, True),
                                         (new[:-6], True, True), (old, False, False)):
            with self.assertRaises(ValueError):
                check_tcp_mode(dex, combined_mode, half)
        for enabled in (False, True):
            with tempfile.TemporaryDirectory() as out:
                root = Path(out)
                sources(root, True, False, True, True, enabled)
                tcp = (root / "TcpWaves.java").read_text()
                self.assertEqual("socket.shutdownOutput();" in tcp, enabled)
                self.assertEqual("client_half_close" in tcp, enabled)
                self.assertIn("socket.setSoTimeout(8000);", tcp)
                self.assertIn("if (reader.read() != -1)", tcp)
                if enabled:
                    order = [tcp.index(token) for token in ("write(expected);", "socket.shutdownOutput();",
                             '"half_close_ns"', "reader.readFully(reply);", '"payload_ns"',
                             "reader.read() != -1", '"eof_ns"', '"verified"')]
                    self.assertEqual(order, sorted(order))

    def test_calendar_and_cpu_coverage(self):
        for seconds, starts in ((120, [10, 40, 70]), (3600, [1200, 2400, 3300])):
            groups = []
            trial, windows = audit("test", combined(seconds), groups)
            self.assertTrue(trial["passed"])
            self.assertEqual(trial["scope"], "hour" if seconds == 3600 else "screen")
            self.assertEqual([x["offset_s"] for x in groups], starts)
            self.assertEqual(trial["tcp_fresh_ok"], 540)
            self.assertEqual(trial["tcp_repeat_ok"], 60)
            self.assertEqual(trial["verified"], seconds * RATE)
            for step in (1, 5):
                samples = [w for w in windows if w["step_s"] == step]
                self.assertEqual(sum(w["tcp_attempts"] for w in samples), 600)
                self.assertEqual(sum(w["tcp_verified"] for w in samples), 600)
                self.assertEqual(sum(w["verified"] for w in samples), seconds*RATE)
                self.assertEqual(sum(w["wave"] > 0 for w in samples), 60//step)

    def test_timeout_and_skipped_slot_stay_visible(self):
        r = combined()
        tcp = r["tcp"]
        row = tcp["rows"][100]
        row.pop("verified")
        row.pop("connected_ns")
        row.pop("payload_ns")
        row.update(failure="connect", error="SocketTimeoutException", end_ns=row["start_ns"] + 8*NS)
        row = tcp["rows"][410]
        row.pop("verified")
        row.pop("connected_ns")
        row.pop("payload_ns")
        late = row["start_ns"] + NS//10
        row.update(failure="late", error="MissedSlot", start_ns=late, end_ns=late)
        tcp["replies"] -= 2
        trial, windows = audit("misses", r)
        self.assertFalse(trial["passed"])
        self.assertEqual(trial["tcp_waves_ok"], 1)
        self.assertEqual(trial["tcp_connect_timeouts"], 1)
        self.assertEqual(trial["tcp_missed_slots"], 1)
        self.assertEqual(trial["tcp_repeat_ok"], 59)
        self.assertEqual(sum(w["tcp_attempts"] for w in windows[:120]), 599)
        self.assertEqual(sum(w["tcp_verified"] for w in windows[:120]), 598)

    def test_reject_retimed_replaced_and_incomplete_attempts(self):
        for mutation in (dict(port=23100), dict(id=0), dict(payload_ns=2), dict(error="x"),
                         dict(start_ns=NS), dict(start_ns=21*NS+NS//10)):
            r = combined()
            r["tcp"]["rows"][100].update(mutation)
            with self.assertRaises(ValueError):
                audit("corrupt", r)
        r = combined()
        r["tcp"]["rows"].pop()
        with self.assertRaises(ValueError):
            audit("missing", r)
        r = combined()
        r.pop("pressure")
        with self.assertRaises(ValueError):
            audit("wrong-control", r)

    def test_either_transport_or_peer_can_fail_the_trial(self):
        for change in (dict(peerErrors=1), dict(replies=599)):
            r = combined()
            r["tcp"].update(change)
            self.assertFalse(audit("peer", r)[0]["passed"])
        r = combined()
        row = r["tcp"]["rows"][0]
        row["end_ns"] = row["start_ns"] + NS
        self.assertFalse(audit("stall", r)[0]["passed"])
        r = combined()
        for row in r["samples"][12:]:
            row["tun"]["ticks"] += 39
        trial, _ = audit("CPU", r)
        self.assertEqual(trial["tcp_waves_ok"], 2)
        self.assertFalse(trial["passed"])
        r = combined()
        r["bad"] += 1
        self.assertFalse(audit("UDP", r)[0]["passed"])
        r = combined()
        r["send_gap_ns"] = NS
        self.assertFalse(audit("sender", r)[0]["passed"])
        r = combined()
        r["samples"][12]["sent"] = 0
        with self.assertRaises(ValueError):
            audit("sender counters", r)
        r = combined()
        r["samples"][-1]["verified_bytes"] += 600*16
        with self.assertRaises(ValueError):
            audit("TCP counted as UDP", r)

    def test_hour_gate_rejects_screen_and_keeps_csv(self):
        with tempfile.TemporaryDirectory() as out:
            path = Path(out)
            receipt = write_fixture(path, "screen", combined())
            with patch("sys.argv", ["report.py", "--out", out, "--require-combined-hour", str(receipt)]):
                with patch("builtins.print"), self.assertRaisesRegex(SystemExit, "No complete"):
                    main()
            self.assertEqual(len((path / "android-udp-combined-waves.csv").read_text().splitlines()), 4)
            with (path / "android-udp-combined-tcp.csv").open() as stream:
                attempts = list(csv.DictReader(stream))
            self.assertEqual(len(attempts), 600)
            self.assertEqual(attempts[0]["kind"], "original")
            self.assertEqual(attempts[100]["kind"], "reuse")
            self.assertEqual(attempts[120]["kind"], "fresh")
            self.assertEqual(attempts[100]["sample_1s"], "21")
            self.assertEqual(attempts[100]["payload_ms"], "0.75")
            self.assertNotIn("port", attempts[0])
            self.assertNotIn("start_ns", attempts[0])
            self.assertFalse((path / "android-udp-pressure-trials.csv").exists())

    def test_half_close_hour_receipt_import(self):
        with tempfile.TemporaryDirectory() as out:
            path = Path(out)
            receipt = write_fixture(path, "synthetic-hour", half_close(3600))
            args = ["report.py", "--out", out, "--require-combined-hour", "--require-half-close", str(receipt)]
            with patch("sys.argv", args), patch("builtins.print"):
                main()
            def rows(table):
                with (path / f"android-udp-half-close-{table}.csv").open() as stream:
                    return list(csv.DictReader(stream))
            self.assertEqual(len(rows("windows")), 4320)
            self.assertEqual([row["offset_s"] for row in rows("waves")], ["1200", "2400", "3300"])
            attempts, phases = rows("tcp"), rows("phases")
            self.assertEqual(len(attempts), 600)
            self.assertEqual(len(phases), 600)
            for i, (tcp, phase) in enumerate(zip(attempts, phases)):
                wave, slot = divmod(i, 200)
                self.assertEqual((tcp["wave"], tcp["slot"]), (str(wave+1), str(slot)))
                self.assertEqual((phase["wave"], phase["slot"]), (tcp["wave"], tcp["slot"]))
                self.assertEqual(int(tcp["planned_ms"]), [1200000, 2400000, 3300000][wave] + slot*100)
                self.assertEqual(phase["client_half_close"], "True")
                self.assertEqual(phase["verified"], "True")
                self.assertEqual(phase["ge1s"], "False")
                self.assertEqual(phase["total_ms"], tcp["total_ms"])
                self.assertEqual(phase["eof_wait_ms"], "0.1")

    def test_combined_sources_do_not_change_control(self):
        for enabled in (False, True):
            with tempfile.TemporaryDirectory() as out:
                root = Path(out)
                sources(root, True, False, True, enabled)
                self.assertEqual((root / "TcpWaves.java").exists(), enabled)
                self.assertEqual((root / "LocalPeer.java").exists(), enabled)
                udp = (root / "LocalUdp.java").read_text()
                self.assertEqual("tcp.start(begin);" in udp, enabled)
                self.assertIn("Pressure.get().sent(now());", udp)
                self.assertIn("chain.delivered.addAndGet(SIZE);", udp)
                if enabled:
                    self.assertLess(udp.index("qualify(control,"), udp.index("new TcpWaves(listener,"))
                    self.assertIn("this.listener = listener;", (root / "LocalPeer.java").read_text())


class ReportTests(unittest.TestCase):
    def test_hour_does_not_wrap_or_include_server(self):
        r, rows = audit("hour", fixture(3600))
        self.assertEqual(len(rows), 4320)
        self.assertEqual(r["verified"] * SIZE, 18874368000)
        self.assertEqual(r["received_mbps"], 41.94304)
        self.assertEqual(r["mean_pct"], 11)
        self.assertEqual(r["peak_rss_mib"], 48)
        self.assertEqual(r["server_mean_pct"], 8)
        self.assertTrue(r["passed"])

    def test_tick_drop_or_missing_tail_is_invalid(self):
        r = fixture()
        r["samples"].pop()
        with self.assertRaises(ValueError):
            audit("bad", r)
        r = fixture()
        r["samples"][3]["client"]["ticks"] = 0
        with self.assertRaises(ValueError):
            audit("bad", r)

    def test_incomplete_or_corrupt_fails(self):
        for k in ("bad", "duplicates", "reordered"):
            r = fixture()
            r[k] = 1
            self.assertFalse(audit(k, r)[0]["passed"])
        r = fixture()
        r["missing"], r["firstMissing"] = 1, 200
        r["verified"] -= 1
        for row in r["samples"][1:]:
            row["verified_bytes"] -= SIZE
        self.assertFalse(audit("loss", r)[0]["passed"])

    def test_strict_limit_and_drain(self):
        r = fixture()
        r["samples"][-1]["client"]["ticks"] += 39
        self.assertFalse(audit("tail", r)[0]["passed"])
        r = fixture()
        for row in r["samples"][1:]:
            row["tun"]["ticks"] += 39
        self.assertFalse(audit("peak", r)[0]["passed"])

    def test_confirm_per_socket_and_pause(self):
        r = fixture()
        r.update(arm="guard", capacity=dict(mode="guard", before=229376, after=524288,
                                              window_us=8200, pause_us=40080))
        self.assertTrue(audit("guard", r)[0]["passed"])
        for key, value in (("after", 229376), ("pause_us", 0), ("window_us", 103000)):
            corrupt = dict(r, capacity=dict(r["capacity"], **{key: value}))
            with self.assertRaises(ValueError):
                audit("corrupt", corrupt)

    def test_per_socket_identity_and_reset(self):
        def snapshot(stage, n=0):
            row = dict(stage=stage, InErrors=100, RcvbufErrors=100)
            if isinstance(stage, int):
                row["drops"] = dict(origin=0, client=0, server=0, sink=0, tun=n)
            return row

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/"lost-drops.jsonl"
            def write(rows):
                path.write_text("".join(json.dumps(s)+"\n" for s in rows))
            values = [snapshot("before"), snapshot(6,68), snapshot(9,68), snapshot("after")]
            write(values)
            receipt = Path(temp)/"lost.json"
            self.assertEqual(diagnostic(receipt, {"arm":"pause"})[1]["socket_drop_total"], 68)
            values[2] = snapshot(9,0)
            write(values)
            with self.assertRaises(ValueError):
                diagnostic(receipt, {"arm":"pause"})
            values[2]["drops"]["foreign"] = 1
            write(values)
            with self.assertRaises(ValueError):
                diagnostic(receipt, {"arm":"pause"})

    def test_candidate_digest_and_no_diagnostic_injection(self):
        trial = dict(fixture(), arm="candidate", worker_sha256=CANDIDATE_HASH)
        row, windows = audit("c1", trial)
        self.assertTrue(row["passed"])
        self.assertEqual(row["tun_sha256"], CANDIDATE_HASH)
        self.assertEqual(windows[0]["tun_ticks"], 6)
        self.assertEqual(windows[0]["client_ticks"], 5)
        self.assertEqual(windows[0]["elapsed_ns"], NS)
        for data in (dict(trial, worker_sha256="7"*64), dict(trial, capacity={})):
            with self.assertRaises(ValueError):
                audit("wrong", data)

    def test_counter_types_and_exact_gate(self):
        r = fixture()
        r["samples"][2]["client"]["ticks"] = True
        with self.assertRaises(ValueError):
            audit("bad", r)
        r = fixture()
        for row in r["samples"][1:]:
            row["tun"]["ticks"] += 39
        trial, _ = audit("at-limit", r)
        self.assertEqual(trial["ge50_1s"], 1)
        self.assertEqual(trial["ge50_5s"], 0)
        self.assertFalse(trial["passed"])

    def test_guest_errors_separate_from_owned_socket_drops(self):
        row = dict(passed=True)
        annotate_drops(row, [])
        self.assertIsNone(row["last_live_socket_drops"])
        self.assertIsNone(row["guest_in_errors_delta"])
        observations = [dict(stage=k, guest_in_errors=i, guest_rcvbuf_errors=i, socket_drop_total=None)
                        for i, k in enumerate(("before", 5, "after"))]
        observations[1]["socket_drop_total"] = 0
        annotate_drops(row, observations)
        self.assertEqual(row["guest_in_errors_delta"], 2)
        self.assertTrue(row["passed"])
        observations[1]["socket_drop_total"] = 1
        annotate_drops(row, observations)
        self.assertFalse(row["passed"])

    def test_sender_pressure_and_deadline(self):
        trial = dict(fixture(), arm="candidate", worker_sha256=CANDIDATE_HASH)
        meter = dict(total=trial["verified"], max10=88, max100=592)
        control = dict(mode="both", server_request=262144, server_readback=None,
                       standalone_before=229376, standalone_after=524288, planned_pause_ms=45, pause_ns=45600000,
                       paced=True, send=meter, sink=meter)
        row, _ = audit("both", dict(trial, pressure=control))
        self.assertTrue(row["passed"])
        self.assertEqual(row["source_pause_ms"], 45.6)
        self.assertEqual(row["sink_max_10ms"], 88)
        long_pause = dict(control, planned_pause_ms=136, pause_ns=136800000)
        self.assertTrue(audit("long", dict(trial, pressure=long_pause))[0]["passed"])
        late = dict(trial, pressure=control, last_ns=trial["last_ns"]+1)
        self.assertFalse(audit("late", late)[0]["passed"])
        for change in (dict(server_readback=524288), dict(server_request=0), dict(pause_ns=0),
                       dict(send=dict(meter, total=100)), dict(sink=dict(meter, max10=700))):
            with self.assertRaises(ValueError):
                audit("corrupt", dict(trial, pressure=dict(control, **change)))


if __name__ == "__main__":
    unittest.main()
