import csv
import gzip
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

import report_desktop_controls as controls


def proxy_fixture():
    rows = []
    for strategy in controls.PROXY_ORDER:
        rows.append(dict(strategy=strategy, phase="startup", first_verified_ms=40))
        for i in range(6):
            rows.append(dict(strategy=strategy, phase="load", start_s=i*10,
                             end_s=(i+1)*10, cpu_one_core=.079, memory_bytes=23*2**20,
                             verified_bytes=50*2**20, completed_total=50*(i+1),
                             target_bytes_per_second=5*2**20, max_gap_us=30_000,
                             last_read_us=(i+1)*10_000_000-20_000))
        if strategy in ("leastLoad", "leastPing"):
            rows.append(dict(strategy=strategy, phase="recovery", failover_ms=45, recovery_ms=58))
        rows.append(dict(strategy=strategy, phase="pass", verified_bytes=300*2**20))
        rows.append(dict(strategy=strategy, phase="stop", stop_ms=5))
    return rows


def tcp_fixture(transport=controls.TRANSPORTS[0], peer=None, failed=False):
    phases = ["baseline"] + [f"series-{i}-{s}" for i in range(1, 4)
              for s in ("load-5", "load-10", "load-15", "load-20", "idle-5", "idle-30", "idle-60")]
    series = []
    for i in range(1, 4):
        flows = [dict(id=f"series-{i}-{j}", start_lag_ms=1, duration_ms=1300) for j in range(200)]
        if peer or failed:
            for j, flow in enumerate(flows, 1):
                flow.update(tuple_index=(i-1)*200+j, origin_receipts=1, origin_read_ms=10,
                            origin_write_ms=296, elapsed_ms=1300, steps_ms=dict(
                                connect=2, handshake=5, write=2, headers=288, body=2, eof=1000, close=1))
        series.append(dict(flows=flows, connections=200, upload_bytes=200*5120, download_bytes=200*8192,
                           median_lifetime_ms=1300, start_lag_max_ms=1))
    samples = [dict(phase=s, seconds=5*i, payload_bytes=(i+2)//7*200*8192,
                    xray_go=dict(alloc=1, numgc=i, totalalloc=1024*(i+1)), processes={
        role: dict(pid=j, cpu_seconds=i*.125*j, rss_bytes=2**20)
        for j, role in enumerate(("xray", "tun2socks"), 1)}) for i, s in enumerate(phases)]
    d = dict(transport=transport, head="abc", passed=not failed, planned_worker_stalls=False,
             payload_bytes=600*8192, load_minutes=3, transfers_per_second=5,
             churn_series=series, churn_samples=samples)
    if not failed:
        d.update(cleanup=dict(policy_filters=0, workers_remaining=[]),
                 tunnel_downlink_bytes=600*8192, tunnel_uplink_bytes=600*5120)
    if peer or failed:
        d["tcp_phases"] = True
    if peer:
        d.update(peer_uplink_only_s=peer, tcp_peer_control=dict(
            freedom_user_level=1, clients=40, socket_timeout_s=6, series=3, rate=10, seconds=20,
            origin_hold_ms=320, request_bytes=5120, response_bytes=8192))
    if transport == "vless-xhttp-h2-tls":
        stages = controls.HEAP_STAGES[:1] if failed else controls.HEAP_STAGES
        d["xray_heap_profiles"] = {name: dict(HeapAlloc=1, HeapInuse=1, HeapIdle=0, HeapReleased=0,
                                                  HeapObjects=1, StackInuse=1, NumGC=i)
                                   for i, name in enumerate(stages)}
    return d


def receipt(folder, run, artifacts, **changes):
    root = folder / run
    root.mkdir(exist_ok=True)
    d = dict(id=run, status="completed", conclusion="success", head_sha="abc", runner="windows-2022",
             head_branch="fr/macos-connected-progress-cpu", artifacts=[])
    for name, files in artifacts:
        path = root / (name + ".zip")
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
            for filename, blob in files.items():
                z.writestr(filename, blob)
        d["artifacts"].append(dict(name=name, digest="sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()))
    d.update(changes)
    (folder / (run + ".json")).write_text(json.dumps(d))
    return d


def proxy_archives():
    proxies = []
    for runner in controls.RUNNERS:
        meta = dict(consumer="b7ae98ffa8b56822d889fdfdb7728025785d29f5",
                    paced_fixture=controls.SLOW_FIXTURE)
        if runner.startswith("windows"):
            meta.update(arch="AMD64", core_sha256=controls.WINDOWS_CORE, binary_sha256=controls.WINDOWS_CORE)
        else:
            meta.update(arch="arm64" if runner == "macos-26" else "x86_64",
                        static_library_sha256="899a0e0ec3f406764d97d0d25d0c8dcbcf6e29bde156111a50c2dbee4ef877e4")
        proxies.append(("released-proxy-" + runner, {"proxy-runtime.json": json.dumps(meta),
                        "results.jsonl": "\n".join(map(json.dumps, proxy_fixture()))}))
    return proxies


def aborted_wave(number, peer=None):
    d = tcp_fixture("vless-websocket-tls", peer, failed=True)
    d["payload_bytes"] = (number - 1)*200*8192
    d["churn_samples"] = d["churn_samples"][:7*number-2]
    d["churn_series"] = d["churn_series"][:number]
    w = d["churn_series"][-1]
    w.update(error="TimeoutError", connections=184, upload_bytes=184*5120, download_bytes=184*8192)
    for i in range(184, 200):
        w["flows"][i] = dict(id=f"series-{number}-{i}", start_lag_ms=1, duration_ms=6016,
                             error="TimeoutError", failed_step="connect", steps_ms={"connect": 6016},
                             origin_receipts=0, elapsed_ms=6016)
    return d


class ReportTests(unittest.TestCase):
    def test_cancelled_job_requires_zero_steps_and_absent_artifact(self):
        job = dict(id=45, runner="macos-26", conclusion="cancelled", steps=0)
        r = dict(id=11, conclusion="failure", unstarted_jobs=[job])
        names = {"released-proxy-windows-2022"}
        row, = controls.unstarted_proxy(r, names)
        self.assertEqual(row["reason"], "cancelled_before_steps")
        self.assertEqual(row["load_windows"], 0)
        with self.assertRaises(ValueError):
            list(controls.unstarted_proxy(r, names | {"released-proxy-macos-26"}))
        for bad in (dict(steps=1), dict(conclusion="failure"), dict(id=0)):
            with self.assertRaises(ValueError):
                list(controls.unstarted_proxy(dict(r, unstarted_jobs=[dict(job, **bad)]), names))

    def test_proxy_rate_gap_cpu_and_recovery(self):
        rows = list(controls.proxy(proxy_fixture(), "macos-26", "1", True))
        self.assertEqual(len(rows), 24)
        self.assertAlmostEqual(rows[0]["cpu_pct"], 7.9)
        self.assertAlmostEqual(rows[0]["mbit_s"], 41.94304)
        self.assertEqual(rows[0]["max_gap_ms"], 30)
        self.assertIsNone(rows[0]["recovery_ms"])
        self.assertEqual(rows[-1]["recovery_ms"], 58)

    def test_tampered_proxy_windows(self):
        for k, v in (("completed_total", 48), ("max_gap_us", 1_000_000), ("verified_bytes", 1),
                     ("start_s", .01), ("cpu_one_core", .5), ("last_read_us", 0)):
            with self.subTest(k=k):
                rows = proxy_fixture()
                rows[1][k] = v
                with self.assertRaises(ValueError):
                    list(controls.proxy(rows, "macos-26-intel", "1", True))

    def test_submillisecond_early_wake_still_fails(self):
        rows = proxy_fixture()
        rows[6]["end_s"] = 59.999831
        with self.assertRaisesRegex(ValueError, "unreported short"):
            list(controls.proxy(rows, "windows-2022", "1", True))
        observed = list(controls.proxy(rows, "windows-2022", "1", True, "failure"))
        self.assertEqual(sum(not w["duration_ok"] for w in observed), 6)
        self.assertEqual(observed[0]["strategy_s"], 59.999831)
        self.assertTrue(all(w["workflow"] == "failure" for w in observed))

    def test_slow_first_strategy_aborts_without_synthesizing_a_pass(self):
        rows = [r for r in proxy_fixture() if r["strategy"]=="random" and r["phase"]!="pass"]
        with self.assertRaises(ValueError):
            list(controls.proxy(rows, "macos-26", "1", True,"failure"))
        rows[6]["end_s"] = 60.023425
        partial = list(controls.proxy(rows, "macos-26", "1", True,"failure"))
        self.assertEqual(len(partial),6)
        self.assertEqual(partial[0]["matrix_size"],1)
        self.assertFalse(partial[0]["rate_ok"])
        self.assertFalse(partial[0]["completed"])

    def test_slow_continuation_and_legacy_abort_are_distinct(self):
        rows = proxy_fixture()
        rows[6]["end_s"] = 60.143718
        rows[7]["phase"] = "slow"
        result = list(controls.proxy(rows, "macos-26-intel", "1", True, "failure"))
        self.assertEqual(len(result), 24)
        self.assertTrue(all(r["completed"] and r["matrix_size"] == 4 for r in result))
        self.assertEqual(sum(not r["rate_ok"] for r in result), 6)
        for bad, conclusion in ((rows, "success"), (rows[:9], "failure"),
                                (rows[:6]+rows[7:], "failure"), (rows[9:]+rows[:9], "failure")):
            with self.assertRaises(ValueError):
                list(controls.proxy(bad, "macos-26", "1", True, conclusion))
        # Older emitter stops before the probe recovery event on leastPing.
        rows = proxy_fixture()[:25]
        rows[-1]["end_s"] = 60.143718
        rows.append(dict(strategy="leastPing", phase="stop", stop_ms=1))
        result = list(controls.proxy(rows, "macos-26", "1", True, "failure"))
        self.assertEqual(len(result), 18)
        self.assertIsNone(result[-1]["recovery_ms"])
        self.assertFalse(result[-1]["completed"])
        rows[7]["phase"] = "slow"
        rows[6]["end_s"] = 60.143718
        with self.assertRaisesRegex(ValueError, "partial proxy matrix"):
            list(controls.proxy(rows, "macos-26", "1", True, "failure"))

    def test_peer_settings_counters_and_heap_cannot_be_substituted(self):
        for edit in (lambda d: d.update(client_uplink_only_s=2),
                     lambda d: d.update(peer_uplink_only_s=True),
                     lambda d: d.update(peer_uplink_only_s=2),
                     lambda d: d.update(tunnel_downlink_bytes=1),
                     lambda d: d["tcp_peer_control"].update(clients=24),
                     lambda d: d["tcp_peer_control"].update(freedom_user_level=True),
                     lambda d: d["tcp_peer_control"].update(socket_timeout_s=8),
                     lambda d: d["churn_samples"][4]["xray_go"].update(numgc=0),
                     lambda d: d["churn_samples"][6].update(payload_bytes=0),
                     lambda d: d["xray_heap_profiles"]["after_gc_2"].update(NumGC=2),
                     lambda d: d["xray_heap_profiles"].pop("natural_end")):
            d = tcp_fixture("vless-xhttp-h2-tls", 1)
            edit(d)
            with self.assertRaises(ValueError):
                list(controls.churn(d, "7", "abc", d["transport"], "windows-2022", 1))

    def test_export_pair_and_profile_timeout_keep_real_failures(self):
        failed = "vless-xhttp-h2-tls-peer2"
        trace = ("in capture_xray_heap\nsubprocess.TimeoutExpired: Command '['go', 'tool', 'pprof', "
                 "'-top', '-base', 'xray-baseline.pprof', 'xray-natural_end.pprof']' timed out after 30.0 seconds")
        runtime = dict(success=True, tag="xray-windows-v26.11.9-r2", core_sha256=controls.WINDOWS_CORE)
        records = []
        for t in controls.TRANSPORTS:
            for p in (1, 2):
                key = f"{t}-peer{p}"
                files = {"published-runtime-results.json": json.dumps(runtime),
                         "soak-results.json": json.dumps(tcp_fixture(t, p, key == failed))}
                if key == failed:
                    profile = gzip.compress(b"synthetic")
                    files.update({"transport-console.log": trace, "xray-baseline.pprof": profile,
                                  "xray-natural_end.pprof": profile})
                records.append(("windows-wintun-" + key, files))
        proxies = proxy_archives()
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            receipt(folder, "1", proxies)
            d = receipt(folder, "2", records, conclusion="failure", failed_transports=[failed])
            controls.export(folder, ["1", "2"], folder)
            for csv_name, count in (("tcp-controls", 21), ("tcp-control-phases", 600)):
                with (folder / (csv_name + ".csv")).open(newline="") as stream:
                    rows = list(csv.DictReader(stream))
                self.assertEqual(len(rows), 6*count)
                self.assertEqual(sum(r["transport_passed"] == "False" for r in rows), count)
                self.assertEqual(sum(r["peer_uplink_only_s"] == "2" for r in rows), 3*count)
            for keys in ([], ["unknown"], [failed]*2):
                (folder / "2.json").write_text(json.dumps(dict(d, failed_transports=keys)))
                with self.assertRaisesRegex(ValueError, "transport conclusion"):
                    controls.export(folder, ["1", "2"], folder)
            (folder / "2.json").write_text(json.dumps(dict(d, artifacts=d["artifacts"][:-1])))
            with self.assertRaisesRegex(ValueError, "incomplete control set"):
                controls.export(folder, ["1", "2"], folder)
            dict(records)["windows-wintun-"+failed]["transport-console.log"] = "TimeoutError: recv"
            receipt(folder, "2", records, conclusion="failure", failed_transports=[failed])
            with self.assertRaisesRegex(ValueError, "unconfirmed XHTTP profiler"):
                controls.export(folder, ["1", "2"], folder)
            # A modern fixture must finish all four strategies, even on a
            # rate miss. The older partial-receipt exception cannot apply.
            rows = proxy_fixture()[:7]
            rows[-1]["end_s"] = 60.143718
            rows.append(dict(strategy="random", phase="stop", stop_ms=1))
            proxies[0][1]["results.jsonl"] = "\n".join(map(json.dumps, rows))
            receipt(folder, "1", proxies, conclusion="failure")
            with self.assertRaisesRegex(ValueError, "incomplete slow proxy evidence"):
                controls.export(folder, ["1"], folder)

    def test_failed_wave_keeps_every_task_but_no_unobserved_idle(self):
        for n in (1, 2, 3):
            d = aborted_wave(n, peer=1)
            rows = list(controls.churn(d, "7", "abc", d["transport"], "windows-2022", 1, True))
            self.assertEqual(len(rows), 7*(n-1)+4)
            self.assertEqual(rows[-1]["phase"], "load-20")
            self.assertEqual(rows[-1]["wave_attempts"], 200)
            self.assertEqual(rows[-1]["wave_connections"], 184)
            self.assertEqual(rows[-1]["wave_error"], "TimeoutError")
            self.assertEqual(rows[-1]["wave_download_bytes"], 184*8192)
            self.assertTrue(all(not r["transport_passed"] and not r["cleanup_confirmed"] for r in rows))
            phases = list(controls.stages(d, "7", "windows-2022"))
            self.assertEqual(len(phases), 200*n)
            self.assertEqual(sum(r["failed_step"] == "connect" for r in phases), 16)
        for edit in (lambda d: d.update(payload_bytes=184*8192),
                     lambda d: d["churn_series"][0].update(connections=200),
                     lambda d: d["churn_series"][0].update(error="ReceiptError"),
                     lambda d: d["churn_series"][0]["flows"].pop(),
                     lambda d: d["churn_samples"].pop(),
                     lambda d: d.update(passed=True)):
            d = aborted_wave(1)
            edit(d)
            with self.assertRaises(ValueError):
                list(controls.churn(d, "7", "abc", d["transport"], "windows-2025", failed=True))

    def test_peer_one_handshake_timeout_has_a_connection_but_no_eof(self):
        for transport, attempt in (("vless-websocket-tls", 150), ("vless-raw-reality-vision", 1)):
            d = tcp_fixture(transport, peer=1, failed=True)
            d.update(churn_samples=d["churn_samples"][:5], churn_series=d["churn_series"][:1], payload_bytes=0)
            w = d["churn_series"][0]
            w.update(error="TimeoutError", connections=199, upload_bytes=199*5120, download_bytes=199*8192)
            w["flows"][attempt] = dict(id=f"series-1-{attempt}", tuple_index=attempt+1, start_lag_ms=1,
                                       error="TimeoutError", failed_step="handshake", origin_receipts=0,
                                       steps_ms=dict(connect=95, handshake=6204), duration_ms=6300,
                                       elapsed_ms=6299)
            windows = list(controls.churn(d, "7", "abc", transport, "windows-2022", 1, True))
            self.assertEqual(len(windows), 4)
            self.assertTrue(all(v["wave_connections"] == 199 for v in windows))
            rows = list(controls.stages(d, "7", "windows-2022"))
            self.assertEqual(sum(v["eof_ms"] is not None for v in rows), 199)
            self.assertEqual(rows[attempt]["peer_uplink_only_s"], 1)
            self.assertEqual(rows[attempt]["handshake_ms"], 6204)
            self.assertIsNone(rows[attempt]["eof_ms"])
            w["flows"][attempt]["steps_ms"]["eof"] = 0
            with self.assertRaisesRegex(ValueError, "phase clocks"):
                list(controls.stages(d, "7", "windows-2022"))

    def test_first_proxy_start_stop_and_tcp_abort_are_preserved(self):
        proxies = proxy_archives()
        start = dict(phase="startup", strategy="random", ready_ms=515, first_verified_ms=534)
        stop = dict(phase="stop", strategy="random", stop_ms=6)
        proxies[0][1]["results.jsonl"] = "\n".join(map(json.dumps, (start, stop)))
        failed = "vless-websocket-tls"
        records = []
        for t in controls.TRANSPORTS:
            files = {"published-runtime-results.json": json.dumps(dict(
                success=True, tag="xray-windows-v26.11.9-r2", core_sha256=controls.WINDOWS_CORE)),
                "soak-results.json": json.dumps(aborted_wave(1) if t == failed else tcp_fixture(t))}
            if t == failed:
                files["transport-console.log"] = "AssertionError: TCP wave 1 failed: TimeoutError\n"
            records.append(("windows-wintun-" + t, files))
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            receipt(folder, "1", proxies)
            receipt(folder, "2", records, conclusion="failure", failed_transports=[failed])
            with self.assertRaisesRegex(ValueError, "incomplete slow proxy evidence"):
                controls.export(folder, ["1", "2"], folder)
            receipt(folder, "1", proxies, conclusion="failure")
            controls.export(folder, ["1", "2"], folder)
            with (folder / "proxy-incomplete.csv").open(newline="") as stream:
                row, = csv.DictReader(stream)
                self.assertEqual(row["reason"], "no_load_windows")
                self.assertEqual(row["load_windows"], "0")
                self.assertEqual(row["completed"], "False")
            with (folder / "proxy-controls.csv").open(newline="") as stream:
                rows = list(csv.DictReader(stream))
                self.assertEqual(len(rows), 3*24)
                self.assertNotIn("windows-2022", {w["runner"] for w in rows})
            records[0][1]["transport-console.log"] = "AssertionError: TCP wave 2 failed: TimeoutError\n"
            receipt(folder, "2", records, conclusion="failure", failed_transports=[failed])
            with self.assertRaisesRegex(ValueError, "unconfirmed Wintun TCP failure"):
                controls.export(folder, ["1", "2"], folder)

    def test_wintun_both_workers_and_duplicate_flow(self):
        sample = tcp_fixture()
        def replay():
            return list(controls.churn(sample, "1", "abc", sample["transport"], "windows-2025"))
        row = replay()[0]
        self.assertEqual((row["cpu_pct"], row["rss_mib"], row["wave_ge1s"]), (7.5, 2, 200))
        sample["churn_series"][1]["flows"][12]["id"] = "series-2-0"
        with self.assertRaisesRegex(ValueError, "volume"):
            replay()

    def test_unknown_period_and_worker_replacement(self):
        sample = tcp_fixture()
        sample["churn_samples"][4]["processes"]["xray"]["pid"] = 88
        with self.assertRaisesRegex(ValueError, "worker"):
            list(controls.churn(sample, "1", "abc", sample["transport"], "windows-2022"))
        sample["churn_samples"].pop()
        with self.assertRaisesRegex(ValueError, "phases"):
            list(controls.churn(sample, "1", "abc", sample["transport"], "windows-2022"))
