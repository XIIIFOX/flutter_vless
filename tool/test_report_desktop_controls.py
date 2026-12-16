import unittest

import report_desktop_controls as controls


def proxy_fixture():
    rows = []
    for strategy in controls.STRATEGIES:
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


def tcp_fixture():
    phases = ["baseline"] + [f"series-{i}-{s}" for i in range(1, 4)
              for s in ("load-5", "load-10", "load-15", "load-20", "idle-5", "idle-30", "idle-60")]
    series = []
    for i in range(1, 4):
        flows = [dict(id=f"series-{i}-{j}", start_lag_ms=1, duration_ms=1300) for j in range(200)]
        series.append(dict(flows=flows, connections=200, upload_bytes=200*5120, download_bytes=200*8192,
                           median_lifetime_ms=1300, start_lag_max_ms=1))
    samples = [dict(phase=s, seconds=5*i, xray_go=dict(alloc=1, numgc=i), processes={
        role: dict(pid=j, cpu_seconds=i*.125*j, rss_bytes=2**20)
        for j, role in enumerate(("xray", "tun2socks"), 1)}) for i, s in enumerate(phases)]
    return dict(transport=controls.TRANSPORTS[0], head="abc", passed=True,
                cleanup=dict(policy_filters=0, workers_remaining=[]),
                churn_series=series, churn_samples=samples)


class ReportTests(unittest.TestCase):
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
