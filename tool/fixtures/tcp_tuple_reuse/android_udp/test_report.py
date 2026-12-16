"""Offline negative controls for the owner-only UDP fixture."""
import json
from pathlib import Path
import tempfile
import unittest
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
