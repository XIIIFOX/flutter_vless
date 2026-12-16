"""Synthetic controls. Never export these rows as device evidence."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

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
             hashes=report.ab.PINNED, gomaxprocs=dict(expected="1", inherited=True,
                                                     observed_env=dict.fromkeys(report.ROLES, "1")),
             cleanup=dict(policy_filters=0, workers_remaining=[], capture_routes_and_addresses_clear=True),
             samples={"udp": [sample(i) for i in range(count+1)], "post_load_idle": [sample(0)]})
    d["concurrent"]["transport"] = report.load.TCP
    for row in d["concurrent"]["go"]:
        row.update(started_s=row["offset"]+.01)
    for w in d["concurrent"]["waves"]:
        w.update(started_s=w["offset"]+.01, flows=[dict(duration_ms=320.)]*200)
    d["receive_buffer"].update(pid=5, status="ok", before=131072, requested=524288, burst=32, family=4)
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
    u["origin"].update(key=report.load.udp.ORIGIN_KEY, before_calibration=1292, before_load=2572,
                       after_drain=2572+1280*packets, unit_bytes=1280, delta_bytes=1280*packets,
                       before_counter_missing=0, after_counter_missing=0)
    u["timeline"].update(missing_ranges=[], receiver_pauses=[], pause_threshold_ms=report.load.udp.PAUSE * 1000)
    u["schedule"].update(valid=True, lost_events=0, windows=[
        dict(ms=5000, xray_ms=1000, tun2socks_ms=500, cpu_pct=30.) for _ in range(count)])
    u["checks"].update(scheduler_coverage=True, scheduler_cpu=True, origin_counter=True, id_balance=True)
    d["passed"] = report.load.assess(d, seconds)
    return d


def traced(first_cpu=(1., 1.), seconds=180):
    d = data(seconds, first_cpu=first_cpu)
    d.update(transport="udp-ipv6", udp_duration="checkpoint-ipv6" if seconds == 180 else "checkpoint60-ipv6",
             checkpoint_inputs=[f"{i:064x}" for i in range(1, 10)])
    d["receive_buffer"]["family"] = 6
    n = d["udp"]["sent"]
    stage = dict(count=n, missing=0, gaps=0, first_gaps=[], challenge=True,
                 calibrated=True, order_errors=0, bad=0)
    d["checkpoint"] = dict(valid=True, verified=True, pid=5, sent=n, ring_overflow=0, bad_checksum=0,
                           write_errors=0, tun_errors=0, read=stage, written=stage.copy(), tun=stage.copy())
    d["passed"] = report.load.assess(d, seconds)
    return d


def controlled(portable=False):
    p = report.phase
    if portable:
        import runtime_udp_portable
        d = data(first_cpu=(1.25, 1.296875))
        d.update(transport="udp-ipv6", udp_duration="portableclient2abba-ipv6", client_uplink_only_s=2,
                 portable=dict(arms={"B": dict(tun_sha256=d["tun_sha256"])}, runtime_socket_readback=False,
                               tests=list(runtime_udp_portable.TESTS)))
        del d["receive_buffer"]
        del d["udp"]["checks"]["receive_buffer"]
    else:
        d = traced((0., 1.))
        d["udp_duration"] = "checkpointabba-ipv6"
    d["phase_arm"] = "ABBA"
    d["concurrent"]["tcp_phases"] = True
    obs = dict(arm="ABBA", clock="first sendto return per group", observed=True,
               packets=737280, target_b_ms=p.NOMINAL_DELTA_MS, tolerance_ms=p.TOLERANCE_MS,
               windows=[dict(arm=a, groups=2560, delta_ms=[p.NOMINAL_DELTA_MS if a == "B" else 0]*5,
                             concentration=0 if a == "B" else 1.) for a in "ABBA"*9])
    d["udp"].update(phase=obs, clock_groups=32, max_recovery_rate=2)
    d["udp"]["checks"]["phase_observed"] = True
    d["passed"] = report.load.assess(d, 180)
    return d


class Tables(unittest.TestCase):
    def test_sweep_all_720_windows_and_unmodified_gates(self):
        for kind in ("portable", "checkpoint"):
            if kind == "portable":
                import runtime_udp_portable
                d = data(3600, first_cpu=(1., 1.))
                d["portable"] = dict(arms={"B": dict(tun_sha256=d["tun_sha256"])}, runtime_socket_readback=False,
                                     tests=list(runtime_udp_portable.TESTS))
                del d["receive_buffer"]
                del d["udp"]["checks"]["receive_buffer"]
            else:
                d = traced(seconds=3600)
            d.update(transport="udp-ipv6", udp_duration=kind+"60sweep-ipv6", phase_arm="SWEEP")
            d["concurrent"]["tcp_phases"] = True
            u = d["udp"]
            p = report.phase
            windows = [dict(arm="B", groups=2560, delta_ms=[p.NOMINAL_DELTA_MS]*5, concentration=0.)
                       for _ in range(720)]
            obs = dict(arm="SWEEP", clock="first sendto return per group", observed=True,
                       packets=14745600, target_b_ms=p.NOMINAL_DELTA_MS, tolerance_ms=p.TOLERANCE_MS,
                       windows=windows)
            u.update(phase=obs, clock_groups=32, max_recovery_rate=2)
            u["checks"]["phase_observed"] = True
            d["passed"] = report.load.assess(d, 3600)
            self.assertTrue(d["passed"])
            summary, samples, *_ = report.tables(d,"1","windows-2025")
            self.assertEqual(summary[0]["worker"],kind+"-sweep")
            self.assertEqual(report.abba_rows(d,samples),([],[]))
            rows, pairs = report.abba_rows(d,samples,sweep=True)
            self.assertEqual((len(rows),pairs),(720,[]))
            self.assertTrue(all(w["confirmed"] and w["phase"] == "B" for w in rows))
            empty = deepcopy(d)
            for sample in empty["samples"]["udp"]:
                sample["sent"] = 0
            for window in empty["udp"]["windows"]:
                window["sent"] = 0
            with self.assertRaisesRegex(ValueError, "sampled sender totals"):
                report.tables(empty, "1", "windows-2025")
            u["schedule"]["lost_events"] = 1
            with self.assertRaisesRegex(ValueError, "scheduler_coverage"):
                report.tables(d, "1", "windows-2025")
            u["schedule"]["lost_events"] = 0
            windows[-1]["delta_ms"][:2] = [0., 0.]
            self.assertFalse(report.load.assess(d,3600))
            u["checks"]["phase_observed"] = obs["observed"] = d["passed"] = False
            rows = report.abba_rows(d,report.tables(d,"1","windows-2025")[1],sweep=True)[0]
            self.assertFalse(rows[-1]["confirmed"])
            self.assertFalse(rows[0]["phase_control"])
            d["udp_duration"] = kind+"60-ipv6"
            with self.assertRaisesRegex(ValueError,"SWEEP"):
                report.tables(d,"1","windows-2025")

    def test_abba_preserves_zero_tick_and_peak_failures(self):
        for portable in (False, True):
            d = controlled(portable)
            summary, windows, *_ = report.tables(d, "1", "windows-2022" if portable else "windows-2025")
            self.assertFalse(summary[0]["passed"])
            self.assertIn("cpu" if portable else "worker_cpu_coverage", summary[0]["failures"].split())
            self.assertTrue(summary[0]["worker"].endswith("-abba"))
            rows, pairs = report.abba_rows(d, windows)
            self.assertEqual((len(rows), len(pairs)), (36, 9))
            self.assertTrue(all(r["confirmed"] and r["phase_control"] for r in rows))
            self.assertTrue(all(r["a_sent"] == r["b_verified"] == 40960 for r in pairs))
            self.assertTrue(any(r["tcp"] for r in pairs))
            self.assertTrue(any(not r["tcp"] for r in pairs))
            self.assertEqual(pairs[0]["a_zero_windows"], int(not portable))
            self.assertEqual(pairs[0]["a_process_ge50"], int(portable))
            self.assertEqual(pairs[0]["a_schedule_mean"], 30.)
            self.assertEqual(pairs[0]["b_minus_a_schedule_mean"], 0.)
            self.assertEqual(pairs[0]["a_process_peak"], 50.9375 if portable else 45.)
            self.assertEqual(pairs[0]["b_minus_a_process_mean"], -2.96875 if portable else 12.5)
            self.assertEqual(rows[0]["gap_pp"], 20.9375 if portable else -10.)
            self.assertFalse(rows[0]["trial_passed"])
            d["samples"]["udp"][1]["sent"] -= 7
            d["udp"]["windows"][0]["sent"] -= 7
            d["udp"]["windows"][1]["sent"] += 7
            # Move the deliveries with the seven late sends. They cannot
            # already have been verified in the preceding A interval.
            d["samples"]["udp"][1]["payload_bytes"] -= 7 * report.load.udp.SIZE
            d["udp"]["windows"][0]["verified"] -= 7
            d["udp"]["windows"][1]["verified"] += 7
            rows, pairs = report.abba_rows(d, report.tables(d, "1", "windows-2025")[1])
            self.assertEqual((rows[0]["other_arm_sent"], rows[1]["other_arm_sent"]), (0, 7))
            self.assertEqual(pairs[0]["b_other_arm_sent"], 7)

    def test_abba_without_real_shift_cannot_pass_or_hide(self):
        d = controlled()
        u = d["udp"]
        for obj, key in ((d, "phase_arm"), (u, "phase"), (u["checks"], "phase_observed"),
                         (u["checks"], "phase_control"), (u["phase"]["windows"][0], "groups")):
            old = obj.pop(key)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "ABBA"):
                report.tables(d, "1", "windows-2025")
            obj[key] = old
        u["phase"]["windows"][1]["delta_ms"] = [0]*5
        self.assertFalse(report.load.assess(d, 180))
        self.assertFalse(u["checks"]["phase_control"])
        with self.assertRaisesRegex(ValueError, "ABBA"):
            report.tables(d, "1", "windows-2025")
        u["phase"]["observed"] = u["checks"]["phase_observed"] = False
        rows, pairs = report.abba_rows(d, report.tables(d, "1", "windows-2025")[1])
        self.assertFalse(rows[1]["confirmed"])
        self.assertEqual(pairs[0]["b_confirmed"], 1)
        self.assertFalse(pairs[0]["phase_control"])
        self.assertEqual(report.abba_rows(traced(), []), ([], []))

    def test_partial_wave_keeps_all_tcp_timings(self):
        ticks = dict.fromkeys(report.load.churn.PHASES, 10.)
        flows = [dict(id=f"series-1-{i}",start_lag_ms=1,duration_ms=70,steps_ms=ticks.copy(),elapsed_ms=70,
                      tuple_index=i%180+1,origin_read_ms=25,origin_write_ms=39,origin_receipts=1)
                 for i in range(200)]
        flows[7].update(error="TimeoutError",failed_step="eof",elapsed_ms=60,winerror=10060)
        del flows[7]["steps_ms"]["close"]
        wave = dict(flows=flows,error="TimeoutError",connections=199,upload_bytes=199*5120,
                    download_bytes=199*8192,median_lifetime_ms=70,start_lag_max_ms=1)
        source = dict(transport="udp-ipv6",passed=False,concurrent=dict(tcp_phases=True,waves=[wave]))
        def export():
            return report.phase_rows(source,"9","windows-2022")
        rows = export()
        self.assertEqual(len(rows),200)
        self.assertEqual(rows[7]["origin_receipts"],1)
        self.assertEqual(rows[7]["failed_step"],"eof")
        self.assertEqual(rows[7]["winerror"],10060)
        self.assertIsNone(rows[7]["close_ms"])
        self.assertEqual(rows[180]["previous_attempt"],0)
        self.assertEqual(rows[-1]["close_ms"],10.)
        for obj,key,value in ((source,"passed",True),(wave,"connections",200),
            (source["concurrent"],"tcp_phases",False),(flows[7],"elapsed_ms",70),
            (flows[0],"tuple_index",2),(flows[1],"origin_receipts",0),
            (flows[2],"origin_write_ms",20),(flows[3],"id","series-1-2")):
            old=obj[key]
            obj[key]=value
            with self.subTest(key=key),self.assertRaises(ValueError):
                export()
            obj[key]=old
        del wave["error"]
        with self.assertRaises(ValueError):
            export()

    def test_checkpoint_counts_are_verified_separately(self):
        d = traced()
        def replay():
            return report.checkpoint_rows(d,'1','windows-2025')
        self.assertEqual(len(replay()),3)
        self.assertNotIn('pid',replay()[0])
        d['checkpoint']['tun'].update(count=d["udp"]["sent"]-507,missing=507,gaps=1,first_gaps=[[13,519]])
        with self.assertRaises(ValueError):
            replay()
        d['checkpoint']['verified']=False
        d["udp"]["checks"]["stage_coverage"] = False
        # A receiver cannot have all the packets supposedly lost before it.
        with self.assertRaises(ValueError):
            replay()
        d["udp"]["verified"] -= 507
        d["udp"]["timeline"]["missing_ranges"] = [dict(first_id=13, last_id=519)]
        self.assertEqual(replay()[-1]["missing"], 507)
        d["checkpoint"]["written"].update(count=d["udp"]["sent"]-1, missing=1, gaps=1, first_gaps=[[10, 10]])
        with self.assertRaisesRegex(ValueError, "gap mismatch"):
            replay()
        d["checkpoint"]["written"]["first_gaps"] = [[13, 13]]
        d["udp"]["timeline"]["missing_ranges"][0]["last_id"] = 518
        with self.assertRaisesRegex(ValueError, "reappeared"):
            replay()
        d['checkpoint']['pid']=7
        with self.assertRaises(ValueError):
            replay()

    def test_worker_profile_cannot_hide_missing_receipts(self):
        for key in ("checkpoint", "checkpoint_inputs", "stage_coverage"):
            d = traced()
            del (d["udp"]["checks"] if key == "stage_coverage" else d)[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                report.tables(d, "1", "windows-2025")
        for updates in (dict(checkpoint_inputs=[]), dict(checkpoint_inputs=["1"*64]*9),
                        dict(udp_duration="hour-ipv6"), dict(udp_duration="pilot-ipv6"),
                        dict(checkpoint_error="TimeoutError")):
            d = traced()
            d.update(updates)
            with self.subTest(updates=updates), self.assertRaises(ValueError):
                report.tables(d, "1", "windows-2025")
        d = data(first_cpu=(1., 1.))
        d["udp_duration"] = "checkpoint-ipv6"
        d["transport"] = "udp-ipv6"
        d["receive_buffer"]["family"] = 6
        with self.assertRaises(ValueError):
            report.tables(d, "1", "windows-2025")
        d = traced()
        del d["udp_duration"]  # Historical receipt, before the explicit profile.
        self.assertEqual(report.tables(d, "1", "windows-2025")[0][0]["worker"], "checkpoint")
        d["checkpoint"]["bad_checksum"] = 1
        with self.assertRaises(ValueError):
            report.tables(d, "1", "windows-2025")

    def test_failed_collection_stays_red(self):
        d = traced()
        del d["checkpoint"]
        d.update(checkpoint_error="TimeoutError", passed=False)
        d["udp"]["checks"]["stage_coverage"] = False
        self.assertEqual(report.checkpoint_rows(d, "1", "windows-2025"), [])
        self.assertEqual(report.tables(d, "1", "windows-2025")[0][0]["failures"], "stage_coverage")

    def test_reexport_removes_only_stale_optional_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            receipt = folder / "test.json"
            receipt.write_text(json.dumps(data(3600, first_cpu=(1., 1.))))
            for name in ("losses", "checkpoints", "abba", "abba-pairs", "sweep", "other"):
                (folder / f"windows-{name}.csv").write_text("previous")
            with patch("sys.argv", ["report", tmp, f"1:windows-2025:{receipt}"]):
                report.main()
            self.assertTrue((folder / "windows-sustained.csv").is_file())
            self.assertEqual((folder / "windows-other.csv").read_text(), "previous")
            for name in ("losses", "checkpoints", "abba", "abba-pairs", "sweep"):
                self.assertFalse((folder / f"windows-{name}.csv").exists())

    def test_missing_xray_snapshot_keeps_independent_measurements_only(self):
        for stage in ("before_calibration", "before_load", "after_drain"):
            d = data(first_cpu=(1., 1.))
            u = d["udp"]
            origin = dict(key=report.load.udp.ORIGIN_KEY, datagrams=None, failed_stage=stage, error="ValueError")
            for name in ("before_calibration", "before_load", "after_drain"):
                if stage == name:
                    break
                origin[name] = u["origin"][name]
            u["origin"] = origin
            u["checks"]["origin_counter"] = False
            d["passed"] = report.load.assess(d, 180)
            totals, windows, _, waves = report.tables(d, "7", "windows-2022")
            self.assertFalse(totals[0]["passed"])
            self.assertEqual(totals[0]["failures"], "exact_delivery origin_counter")
            self.assertEqual(totals[0]["counter_failed_stage"], stage)
            self.assertEqual((len(windows), len(waves), totals[0]["verified"]), (36, 3, 737280))
            self.assertIsNone(totals[0]["missing_before_counter"])
            self.assertIsNone(totals[0]["missing_after_counter"])
            for key, value in (("after_counter_missing", 0), ("datagrams", 737280), (stage, 0)):
                with self.subTest(stage=stage, key=key), self.assertRaises(ValueError):
                    report.tables({**d, "udp": {**u, "origin": {**origin, key: value}}}, "7", "windows-2022")
            for key in ("origin_counter", "exact_delivery"):
                u["checks"][key] = True
                with self.assertRaises(ValueError):
                    report.tables(d, "7", "windows-2022")
                u["checks"][key] = False

    def test_hidden_delivery_failures(self):
        for key in ("sender", "speed", "worker_environment", "integrity", "progress", "origin_counter", "id_balance"):
            d = data(first_cpu=(1., 1.))
            del d["udp"]["checks"][key]
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                report.tables(d, "1", "windows-2025")
        for key, value in (("duplicates", 1), ("bad", 1), ("reordered", 1), ("max_verification_gap_ms", 1000)):
            d = data(first_cpu=(1., 1.))
            d["udp"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                report.tables(d, "1", "windows-2025")
        d = data(first_cpu=(1., 1.))
        for row, key in ((d["udp"]["windows"][0], "sent"), (d["udp"]["origin"], "delta_bytes"),
                         (d["receive_buffer"], "pid"), (d["concurrent"]["go"][0], "started_s")):
            old, row[key] = row[key], -1
            with self.subTest(key=key), self.assertRaises(ValueError):
                report.tables(d, "1", "windows-2025")
            row[key] = old

    def test_sender_samples_cannot_disappear_or_trail_delivery(self):
        for missing in (1, 200):
            d = data(first_cpu=(1., 1.))
            d["samples"]["udp"][-1]["sent"] -= missing
            d["udp"]["windows"][-1]["sent"] -= missing
            with self.subTest(tail=missing), self.assertRaisesRegex(ValueError, "sampled sender totals"):
                report.tables(d, "1", "windows-2025")
        # A concurrent receive can precede the matching post-send increment
        # once, but the sole sender must increment before its next sendto.
        d = data(first_cpu=(1., 1.))
        for lag in (1, 2):
            d["samples"]["udp"][1]["sent"] -= 1
            d["udp"]["windows"][0]["sent"] -= 1
            d["udp"]["windows"][1]["sent"] += 1
            if lag == 1:
                self.assertTrue(report.tables(d, "1", "windows-2025")[0][0]["passed"])
            else:
                with self.assertRaisesRegex(ValueError, "receiver ahead"):
                    report.tables(d, "1", "windows-2025")

    def test_receiver_trace_cannot_hide_a_timeout(self):
        d = data(first_cpu=(1., 1.))
        u = d["udp"]
        pause = dict(first_id_after_gap=12345, gap_ms=1350., resumed_ms=3400.)
        u["timeline"]["receiver_pauses"] = [pause]
        with self.assertRaisesRegex(ValueError, "receiver pause"):
            report.tables(d, "1", "windows-2025")
        u["max_verification_gap_ms"] = pause["gap_ms"]
        u["checks"]["progress"] = d["passed"] = False
        self.assertEqual(report.tables(d, "1", "windows-2025")[0][0]["failures"], "progress")

    def test_invalid_tcp_wave_time(self):
        d = data(first_cpu=(1., 1.))
        wave = d["concurrent"]["waves"][0]
        wave["started_s"] = wave["ended_s"] + 1
        with self.assertRaisesRegex(ValueError, "TCP wave timing"):
            report.tables(d, "1", "windows-2025")

    def test_matching_etw_and_qpc_cannot_shorten_the_trial(self):
        d = data(3600, first_cpu=(1., 1.))
        u = d["udp"]
        # All 720 ETW windows have complete slices and correct integer tick
        # arithmetic, but 720 x 4 s cannot cover the one-hour deadlines.
        for i, sample in enumerate(d["samples"]["udp"]):
            sample["qpc_s"] -= i
            sample["scheduler_counter"] -= 100 * i
        for window, etw in zip(u["windows"], u["schedule"]["windows"]):
            window["qpc_seconds"] = 4.
            for worker in window["workers"].values():
                worker["qpc_cpu_pct"] = worker["cpu_seconds"] * 100 / 4
            window["qpc_cpu_pct"] = sum(w["qpc_cpu_pct"] for w in window["workers"].values())
            etw.update(ms=4000, cpu_pct=37.5)
        u["cpu_diagnostics"]["qpc_peak_pct"] = max(w["qpc_cpu_pct"] for w in u["windows"])
        self.assertTrue(report.schedule.validate(u["schedule"], seconds=3600))
        with self.assertRaisesRegex(ValueError, "early UDP sample boundary"):
            report.tables(d, "1", "windows-2025")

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
            self.assertEqual(summary[0]["failures"], "cpu qpc_cpu")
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
        self.assertEqual(summary[0]["failures"], "cpu qpc_cpu")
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

    def test_qpc_boundary_cannot_be_hidden_by_coarse_process_time(self):
        # The same 2.5 seconds of process work appear below 50% if the
        # coarse first interval is 5.015 s. QPC and ETW cover exactly 5 s.
        d = data(seconds=3600, first_cpu=(1.25, 1.25))
        u, samples = d["udp"], d["samples"]["udp"]
        samples[1]["seconds"] = 5.015
        for i in (0, 1):
            w = u["windows"][i]
            w["seconds"] = samples[i+1]["seconds"] - samples[i]["seconds"]
            w["end_s"] = samples[i+1]["seconds"]
            w["cpu_pct"] = sum(t["cpu_seconds"] for t in w["workers"].values()) * 100 / w["seconds"]
        u["peak_cpu_pct"] = max(w["cpu_pct"] for w in u["windows"])
        u["mean_cpu_pct"] = sum(w["cpu_pct"]*w["seconds"] for w in u["windows"])/3600
        u["checks"]["cpu"] = u["peak_cpu_pct"] < 50
        u["cpu_diagnostics"].update(peak_end_s=5.015, intervals_at_or_above_50=0)
        self.assertTrue(u["checks"]["cpu"])
        self.assertEqual(u["cpu_diagnostics"]["qpc_peak_pct"], 50.)
        d["passed"] = report.load.assess(d, 3600)
        self.assertFalse(d["passed"])
        self.assertEqual(report.tables(d, "7", "windows-2022")[0][0]["failures"], "qpc_cpu")
        d["passed"] = u["checks"]["qpc_cpu"] = True
        with self.assertRaisesRegex(ValueError, "inconsistent qpc_cpu"):
            report.tables(d, "7", "windows-2022")
        del u["checks"]["qpc_cpu"]
        with self.assertRaisesRegex(ValueError, "unreported QPC CPU"):
            report.tables(d, "7", "windows-2022")
        # A separate raw process failure cannot cover the hidden first interval.
        for sample in samples[2:]:
            for role in report.ROLES:
                worker = sample["processes"][role]
                worker["user_seconds"] += .125
                worker["cpu_seconds"] += .125
        w = u["windows"][1]
        w["cpu_pct"] = 250 / w["seconds"]
        u["peak_cpu_pct"] = w["cpu_pct"]
        u["mean_cpu_pct"] = sum(w["cpu_pct"]*w["seconds"] for w in u["windows"])/3600
        d["passed"] = u["checks"]["cpu"] = False
        report.load.Sustained(d["transport"], 3600, None).finish(d)
        with self.assertRaisesRegex(ValueError, "unreported QPC CPU"):
            report.tables(d, "7", "windows-2022")

    def test_legacy_qpc_replay_preserves_both_original_decisions(self):
        for first, expected in ((1., True), (1.25, False)):
            d = data(first_cpu=(first, first))
            del d["udp"]["checks"]["qpc_cpu"]
            summary, *_ = report.tables(d, "7", "windows-2025")
            self.assertIs(summary[0]["passed"], expected)
            self.assertEqual(summary[0]["failures"], "" if expected else "cpu")
            self.assertNotIn("qpc_cpu", d["udp"]["checks"])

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

    def test_etw_replay_rejects_fractional_worker_ticks_even_when_sum_and_cpu_match(self):
        d = data()
        # This trace uses a 100 Hz clock. Totals and the percentage remain
        # unchanged, but neither recorded worker slice is on the tick grid.
        d["udp"]["schedule"]["windows"][1].update(xray_ms=1001, tun2socks_ms=499)
        with self.assertRaisesRegex(ValueError, "worker_ticks"):
            report.tables(d, "1", "windows-2025")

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
