"""Synthetic controls. Never export these rows as device evidence."""
from types import SimpleNamespace
import unittest

import report_udp_sustained as report
from test_runtime_udp_sustained import receipt


def data(seconds=180, first_cpu=(1.375, 1.375), first_cycles=(100, 100)):
    d = receipt(seconds)
    count = seconds // 5

    def sample(i):
        processes = {}
        for j, role in enumerate(report.ROLES):
            cpu = first_cpu[j] + (i-1)*1.125 if i else 0
            cycles = first_cycles[j] + (i-1)*100 if i else 0
            processes[role] = dict(pid=4+j, rss_bytes=(5+i)*1024**2, private_bytes=1024,
                                   handles=20, threads=2, cpu_seconds=cpu, user_seconds=cpu/2,
                                   kernel_seconds=cpu/2, cycles=cycles)
        return dict(seconds=i*5., qpc_s=100.+i*5, scheduler_counter=10000+i*500, sample_ms=1.,
                    sent=i*5*4096, payload_bytes=i*5*4096*1280, processes=processes)

    d.update(load_minutes=seconds//60, arm="B", transport="udp-ipv4", head="test", tun_sha256="test",
             hashes=report.ab.PINNED, gomaxprocs=dict(expected="1", inherited=True),
             cleanup=dict(policy_filters=0, workers_remaining=[], capture_routes_and_addresses_clear=True),
             samples={"udp": [sample(i) for i in range(count+1)], "post_load_idle": [sample(0)]})
    d["concurrent"]["transport"] = report.load.TCP
    for w in d["concurrent"]["waves"]:
        w.update(started_s=w["offset"]+.01, flows=[dict(duration_ms=320.)]*200)
    d["receive_buffer"].update(status="ok", before=131072, requested=524288, burst=32, family=4)
    d["origin_socket"].update(requested=524288, xray_readback=None)
    # Use the runner's socket-free summarizers to produce a real receipt shape,
    # including distinct per-window objects and the original CPU failures.
    packets = seconds * 4096
    sender = SimpleNamespace(end=seconds, sent=packets, began=[0.], error=None)
    rx = SimpleNamespace(last=seconds, received=packets, delays=[.006], gap=.008,
                         duplicates=0, bad=0, reordered=0, highest=packets-1)
    u = d["udp"]
    with report.load.duration(seconds):
        u.update(report.load.udp.summarize(0., sender, rx, d["samples"]["udp"]))
    report.load.Sustained(d["transport"], seconds, None).finish(d)
    u["origin"].update(before_counter_missing=0, after_counter_missing=0)
    u["schedule"].update(valid=True, lost_events=0, windows=[
        dict(ms=5000, xray_ms=1000, tun2socks_ms=500, cpu_pct=30.) for _ in range(count)])
    u["checks"].update(scheduler_coverage=True, scheduler_cpu=True)
    d["passed"] = report.load.assess(d, seconds)
    return d


class Tables(unittest.TestCase):
    def test_checkpoint_counts_are_verified_separately(self):
        stage = dict(count=600,missing=0,gaps=0,first_gaps=[],challenge=True,calibrated=True,order_errors=0,bad=0)
        d = dict(load_minutes=3,transport='udp-ipv6',checkpoint_inputs=['1'*64],
                 samples={'udp':[dict(processes={'tun2socks':dict(pid=8)})]},
                 udp=dict(sent=600,verified=600,origin=dict(datagrams=600)),
                 checkpoint=dict(valid=True,verified=True,pid=8,ring_overflow=0,bad_checksum=0,
                                 write_errors=0,tun_errors=0,read=stage,written=stage,tun=stage.copy()))
        def replay():
            return report.checkpoint_rows(d,'1','windows-2025')
        self.assertEqual(len(replay()),3)
        self.assertNotIn('pid',replay()[0])
        d['checkpoint']['tun'].update(count=93,missing=507,gaps=1,first_gaps=[[13,519]])
        with self.assertRaises(ValueError):
            replay()
        d['checkpoint']['verified']=False
        self.assertEqual(replay()[-1]['missing'],507)
        d['checkpoint']['pid']=7
        with self.assertRaises(ValueError):
            replay()

    def test_loss_runs_and_pause_alignment(self):
        r = dict(transport='udp-ipv6',udp=dict(sent=600,missing=507,reordered=0,
                 timeline=dict(missing_ids=507,receiver_pauses=[dict(first_id_after_gap=520,
                 gap_ms=125.,resumed_ms=1000.)],missing_ranges=[dict(first_id=13,last_id=519,
                 first_send_ms=875.,last_send_ms=998.,prior_pause_ms=None,since_resume_ms=None)])))
        def replay():
            return report.loss_rows(r,'2','windows-2025')[0]
        self.assertEqual(replay()['missing_bytes'],648960)
        self.assertEqual(replay()['receive_gap_ms'],125.)
        r['udp']['reordered']=1
        self.assertIsNone(replay()['receive_gap_ms'])
        r['udp']['timeline']['missing_ranges'] *= 2
        with self.assertRaises(ValueError):
            replay()

    def test_synthetic_hour_and_shorter_controls(self):
        for seconds in (180, 3600):
            summary, windows, go, waves = report.tables(data(seconds), "1", "windows-2022")
            self.assertEqual(len(windows), seconds//5)
            self.assertEqual(len(go), len(report.load.stats_times(seconds))+3)
            self.assertEqual(len(waves), 3)
            self.assertEqual(summary[0]["etw_mean"], 30.)
            self.assertEqual(summary[0]["peak_cpu_pct"], 55.)
            self.assertEqual(summary[0]["raw_ge50"], 1)
            self.assertEqual(summary[0]["failures"], "cpu")
            self.assertFalse(summary[0]["passed"])
            self.assertEqual(windows[-1]["rss_mib"], 2*(seconds//5 + 5))
            self.assertEqual({w["wave"] for w in windows}, {0, 1, 2, 3})

    def test_portable_arm_has_no_diagnostic_queue_file(self):
        import runtime_udp_portable
        for mode, cpu, passed in (("portable-ipv4", (1.375, 1.375), False),
                                  ("portable60-ipv4", (1.375, 1.375), False),
                                  ("portable60-ipv6", (1., 1.), True)):
            seconds, family = report.load.profile(mode)
            d = data(seconds, first_cpu=cpu)
            d["transport"] = family
            del d["receive_buffer"]
            del d["udp"]["checks"]["receive_buffer"]
            d["portable"] = dict(arms={"B": dict(tun_sha256=d["tun_sha256"])}, runtime_socket_readback=False,
                                 tests=list(runtime_udp_portable.TESTS))
            self.assertIs(report.load.assess(d, seconds), passed)
            self.assertTrue(d["udp"]["checks"]["portable_build"])
            summary, *_ = report.tables(d, "3", "windows-2022")
            self.assertEqual(summary[0]["worker"], "portable")
            self.assertIs(summary[0]["passed"], passed)
            self.assertEqual(summary[0]["duration_s"], seconds)
            d["portable"]["tests"] = []
            with self.assertRaises(ValueError):
                report.tables(d, "3", "windows-2022")

    def test_incomplete_scheduler_does_not_report_cpu(self):
        d = data()
        u = d["udp"]
        u["schedule"]["lost_events"] = 1
        u["checks"].update(scheduler_coverage=False, scheduler_cpu=False)
        report.load.assess(d, 180)
        summary, windows, _, _ = report.tables(d, "2", "windows-2025")
        self.assertIsNone(summary[0]["etw_peak"])
        self.assertIsNone(windows[0]["schedule_cpu_pct"])
        self.assertGreater(windows[0]["process_cpu_pct"], 0)

    def test_zero_ticks_do_not_hide_delivery_or_replace_cpu_with_etw(self):
        for cpu, cycles, failures in (
                ((0., 1.), (100, 100), "worker_cpu_coverage"),
                ((0., 0.), (100, 100), "cpu_coverage worker_cpu_coverage"),
                ((0., 1.), (0, 100), "cycle_coverage worker_cpu_coverage"),
                ((1., 1.), (0, 100), "cycle_coverage")):
            with self.subTest(cpu=cpu, cycles=cycles):
                d = data(first_cpu=cpu, first_cycles=cycles)
                summary, windows, *_ = report.tables(d, "2", "windows-2025")
                self.assertEqual(summary[0]["failures"], failures)
                self.assertFalse(summary[0]["passed"])
                self.assertEqual(windows[0]["xray_zero_ticks"], cpu[0] == 0 and cycles[0] > 0)
                self.assertEqual(windows[0]["process_cpu_pct"], sum(cpu)*20)
                self.assertEqual(windows[0]["schedule_cpu_pct"], 30.)
                self.assertEqual(windows[0]["verified"], 20480)

    def test_exactly_fifty_fails_each_clock(self):
        d = data(first_cpu=(1.25, 1.25))
        summary, *_ = report.tables(d, "1", "windows-2022")
        self.assertEqual(summary[0]["failures"], "cpu")
        self.assertEqual(summary[0]["raw_ge50"], 1)
        d = data(first_cpu=(1., 1.))
        self.assertTrue(report.tables(d, "1", "windows-2022")[0][0]["passed"])
        d["udp"]["schedule"]["windows"][0].update(xray_ms=2000, cpu_pct=50.)
        with self.assertRaisesRegex(ValueError, "scheduler_cpu"):
            report.tables(d, "1", "windows-2022")
        d["udp"]["checks"]["scheduler_cpu"] = False
        d["passed"] = report.load.assess(d, 180)
        summary, *_ = report.tables(d, "1", "windows-2022")
        self.assertEqual(summary[0]["failures"], "coverage scheduler_cpu")
        self.assertEqual(summary[0]["etw_ge50"], 1)

    def test_gates_cannot_be_overridden_even_with_matching_passed(self):
        for gate in ("cpu", "cpu_coverage", "worker_cpu_coverage", "cycle_coverage",
                     "scheduler_coverage", "scheduler_cpu"):
            with self.subTest(gate=gate):
                d = data(first_cpu=(0., 1.)) if gate == "worker_cpu_coverage" else data()
                checks = d["udp"]["checks"]
                checks[gate] = not checks[gate]
                d["passed"] = report.load.assess(d, 180)
                with self.assertRaisesRegex(ValueError, "inconsistent " + gate):
                    report.tables(d, "1", "windows-2022")

    def test_inconsistent_cpu_evidence_is_rejected(self):
        def corruptions(d):
            u, sample = d["udp"], d["samples"]["udp"][2]
            w = u["windows"][1]
            yield sample, "scheduler_counter"
            yield sample["processes"]["xray"], "cpu_seconds"
            yield sample["processes"]["tun2socks"], "cycles"
            yield w, "cpu_pct"
            yield w, "cpu_covered"
            yield w, "qpc_cpu_pct"
            yield w["workers"]["xray"], "cpu_seconds"
            yield w["workers"]["tun2socks"], "zero_ticks_with_cycles"
            yield w["workers"]["tun2socks"], "cycles"
            yield u, "mean_cpu_pct"
            yield u, "peak_cpu_pct"
            yield u["cycles"]["total"], "xray"
            yield u["cpu_diagnostics"], "incomplete_windows"
        d = data()
        for record, key in corruptions(d):
            with self.subTest(key=key):
                old = record[key]
                record[key] = not old if type(old) is bool else old + 1
                with self.assertRaises(ValueError):
                    report.tables(d, "1", "windows-2022")
                record[key] = old
        d = data(first_cpu=(0., 1.))
        d["udp"]["cycles"]["zero_tick_windows"]["xray"].clear()
        with self.assertRaisesRegex(ValueError, "cycle summary"):
            report.tables(d, "1", "windows-2022")

    def test_inconsistent_totals_are_rejected(self):
        for field in ("missing", "verified", "received_mbps"):
            d = data()
            d["udp"][field] += 1
            with self.assertRaises(ValueError):
                report.tables(d, "1", "windows-2025")
        d = data()
        d["samples"]["udp"][5]["processes"]["xray"]["pid"] += 1
        with self.assertRaises(ValueError):
            report.tables(d, "1", "windows-2025")
        for sample in d["samples"]["udp"]:
            sample["processes"]["xray"]["pid"] = sample["processes"]["tun2socks"]["pid"]
        with self.assertRaises(ValueError):
            report.tables(d, "1", "windows-2025")


if __name__ == "__main__":
    unittest.main()
