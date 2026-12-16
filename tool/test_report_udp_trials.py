"""Regression checks for the cross-platform UDP measurement index."""
import csv
import tempfile
import unittest
from pathlib import Path
from report_udp_trials import ANDROID_COMBINED, ANDROID_FIN_CLIENT, added_phones, android_fin, phone_controls, phone_soak

from report_udp_trials import (WINDOWS_KEY, android_coverage, android_series, android_tcp, collect, mac_coverage,
                               mac_mode, paired, phone_coverage, read, row, render, windows_coverage,
                               windows_second_peak)


def trial(seconds=3600, **changes):
    count = seconds * 4096
    fields = dict(sent=count, unsent=0, duplicates=0, reordered=0, passed="True")
    data = dict(verified=count, missing=0, bad=0, speed=41.94304, gap=999.999,
                mean=20., peak=49.99, memory=55, windows=[49.98, 25.], rates=[41.8, 42.1])
    for key, value in changes.items():
        (fields if key in fields else data)[key] = value
    return row("example", "1", "test", fields, seconds, **data)


class TrialIndexTests(unittest.TestCase):
    def test_strict_boundaries_and_original_failures(self):
        for change, code in ((dict(peak=50.), "cpu"), (dict(peak=51., windows=[50.]), "cpu"),
                             (dict(scheduler_peak=50.), "cpu"), (dict(short_peak=50.), "cpu"),
                             (dict(speed=41.929999), "speed"), (dict(gap=1000.), "stall"),
                             (dict(reordered=1), "delivery"), (dict(bad=1), "delivery"),
                             (dict(tcp="200/TimeoutError/200"), "tcp"), (dict(passed="False"), "source"),
                             (dict(worker_gaps=1), "worker_coverage")):
            with self.subTest(change=change):
                self.assertIn(code, trial(**change)["flags"].split())
        self.assertNotIn("speed", trial(speed=41.93)["flags"].split())
        self.assertIn("cpu", trial(peak=49.999999, windows=[50.])["flags"].split())

    def test_aggregate_speed_does_not_hide_low_windows(self):
        result = trial(60, peak=100., windows=[45., 48.])
        self.assertIn("short", result["flags"].split())
        self.assertIn("cpu", result["flags"].split())
        self.assertEqual((result["cpu_full_peak_pct"], result["cpu_full_ge50"]), (48., 0))
        self.assertEqual((result["min_full_mbit_s"], result["full_below_41_93"]), (41.8, 1))
        self.assertEqual(next(csv.DictReader(render([result]).splitlines()))["etw_peak_pct"], "")

    def test_missing_and_unsent_are_distinct(self):
        result = trial(60, sent=245755, verified=245751, missing=4, unsent=5)
        self.assertEqual((result["missing"], result["unsent"]), (4, 5))
        self.assertIn("delivery", result["flags"].split())
        for change in (dict(missing=4), dict(sent=0), dict(speed=float("nan")), dict(windows=[51.]),
                       dict(rates=[]), dict(passed="unknown"), dict(scheduler_peak=float("inf"))):
            with self.subTest(change=change), self.assertRaises(ValueError):
                trial(**change)

    def test_reduced_queue_is_not_an_ordinary_trial(self):
        r = dict(mode="ipv4-read8")
        self.assertEqual(mac_mode(r), "ipv4-read8")
        limited = dict(r, group_comparison="spill-pressure", pressure64_enabled="True")
        self.assertEqual(mac_mode(limited), "ipv4-read8/pressure64")
        for bad in (dict(r, pressure64_enabled="True"), dict(limited, pressure64_enabled="False")):
            with self.assertRaises(ValueError):
                mac_mode(bad)

    def test_guard_must_be_confirmed_and_pressure_matched(self):
        r = dict(mode="ipv4-guard", group_comparison="spill-guard", pressure64_enabled="True",
                 guard_enabled="True")
        self.assertEqual(mac_mode(r), "ipv4-guard/pressure64")
        control = dict(r, mode="ipv4-spill", guard_enabled="False")
        self.assertEqual(mac_mode(control), "ipv4-spill/pressure64")
        for bad in (dict(r, guard_enabled="False"), dict(control, guard_enabled="True"),
                    dict(r, pressure64_enabled="False"), dict(r, group_comparison="spill-pressure")):
            with self.assertRaises(ValueError):
                mac_mode(bad)

    def test_job_alone_is_not_a_mac_trial_id(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            fields = ["run", "arch", "mode"]
            table = "run,arch,mode\n1,arm64,ipv4\n1,x86_64,ipv4\n1,arm64,ipv6\n"
            (folder/"windows.csv").write_text(table)
            (folder/"trials.csv").write_text(table)
            self.assertEqual(len(list(paired(folder, "trials", "windows", fields))), 3)
            for path in ("trials", "windows"):
                (folder/(path+".csv")).write_text(table + "1,arm64,extra\n")
                with self.assertRaises(ValueError):
                    list(paired(folder, "trials", "windows", fields))
                (folder/(path+".csv")).write_text(table)


class SourceCoverageTests(unittest.TestCase):
    """Mutate in-memory copies of the precise rows that exposed the coverage gaps."""

    evidence = Path(__file__).resolve().parents[1] / "doc/release/evidence"
    folder = evidence / "sustained-2026-12-16"
    additional = evidence / "udp-progress-2026-12-16"
    phone = evidence / "udp-attribution-2026-12-16"

    def assert_rejected(self, verify, changes):
        verify()
        for obj, key, value in changes:
            with self.subTest(key=key, value=value):
                old = obj[key]
                try:
                    obj[key] = value
                    with self.assertRaises(ValueError):
                        verify()
                finally:
                    obj[key] = old

    def test_mac_guard_timeout_without_loss_and_loss_after_timeout(self):
        rows = [pair for pair in paired(self.folder, "macos-trials", "macos-intervals", ["run","arch","mode"])
                if pair[0]["run"] == "49695860996" and pair[0]["mode"].endswith("-guard")]
        self.assertEqual(len(rows), 4)
        for r,w in rows:
            self.assertEqual(len(mac_coverage(r,w)), 12)
            self.assert_rejected(lambda: mac_coverage(r,w), [
                (w[0], "end_s", "0"), (w[1], "cpu_pct", "0"), (r, "peak_cpu_pct", "0"),
                (w[-1], "go_guard_waits", "0"), (r, "guard_exercised", "False")])
            if r["arch"] == "x86_64" and r["mode"] == "ipv4-guard":
                self.assertEqual((r["lost"],r["spill_pending"],r["guard_expired"]), ("44","44","2"))
            if r["arch"] == "arm64" and r["mode"] == "ipv6-guard":
                self.assertEqual((r["lost"],r["spill_pending"],r["guard_expired"]), ("0","0","1"))
            if int(r["guard_expired"]):
                with self.assertRaisesRegex(ValueError, "guard outcome"):
                    mac_coverage(dict(r, passed="True", issues=""), w)

    def test_credit_has_three_pauses_and_an_explicit_queue_limit(self):
        cases = list(paired(self.additional, "macos-trials", "macos-intervals", ["run","arch","mode"]))
        self.assertTrue(any(r["lost"] == "20" and r["mode"] == "ipv4-guard" for r,_ in cases))
        for r,w in cases:
            label = mac_mode(r)
            self.assertIn("/reader-stalls", label)
            self.assertEqual("/pressure64" in label, r["pressure64_enabled"] == "True")
            self.assert_rejected(lambda: mac_coverage(r,w), [
                (w[-1],"go_reader_ns","[0,0,0]"), (w[1],"go_guard_credit",""),
                (r,"reader_ns","[1,2,3]"), (r,"reader_stall","False")])
            if r.get("read8_sockets"):
                self.assert_rejected(lambda: mac_coverage(r,w), [
                    (w[0],"go_read8_after","0"), (r,"read8_sockets","2")])

    def test_all_new_desktop_trials_and_old_records_survive(self):
        prior = list(collect(self.folder, self.phone))
        current = list(collect(self.folder, self.phone, progress_dir=self.additional))
        by_key = {(r["platform"], r["trial"], r["mode"]):r for r in current}
        self.assertEqual(len(current), len(by_key))
        for r in prior:
            self.assertEqual(r,by_key[r["platform"],r["trial"],r["mode"]])
        for r in read(self.additional,"windows-sender"):
            matches = [v for v in current if v["platform"] == r["runner"] and v["trial"] == r["run"]]
            self.assertEqual(len(matches), 1)
            self.assertTrue(matches[0]["mode"].endswith("/"+r["sender"]))
            self.assertEqual("source" in matches[0]["flags"].split(), r["passed"] == "False")

    def phone_progress(self, name="s41"):
        folder = self.additional/("phone-soak" if name == "s41" else "phone")
        def table(suffix):
            return [r for r in read(folder, "iphone-"+suffix) if r["trial"] == name]
        r, = table("udp")
        sides = ("windows","flows","provider") + (("brackets","go","minutes") if name == "s41" else ())
        return r, {k:table(k) for k in sides}

    def test_new_phone_partial_trials_remain_failed(self):
        phones = {r["trial"]:r for r in added_phones(self.additional, set(), {})}
        for label in ("s37","s38"):
            r = phones[label]
            self.assertEqual((r["source_passed"],r["worker_gap_windows"]),("False",2))
            self.assertEqual(set(r["flags"].split()),{"source","short","worker_coverage"})
        self.assertEqual(phones["s41"]["target_s"],180)
        self.assertEqual(phones["s41"]["flags"],"short")
        self.assertEqual(phones["s33"]["cpu_peak_pct"],48.004959)
        with self.assertRaisesRegex(ValueError,"duplicate"):
            list(added_phones(self.additional, {"s41"}, {}))

    def test_new_phone_client_and_second_provider_clock(self):
        r,d = self.phone_progress("s34")
        verify = lambda: phone_controls(r,d["windows"],60,d["flows"],d["provider"])
        self.assert_rejected(verify, [(d["flows"][3],"flow","1"),(d["flows"][2],"sent","0"),
            (d["flows"][1],"verifiedBytes","1280"),(d["provider"][3],"provider_dt","1"),
            (d["provider"][0],"down_bytes","0"),(d["provider"][0],"missed","1"),
            (d["provider"][2],"ready","False"),(d["provider"][4],"shift_start_ms","1000")])
        with self.assertRaises(ValueError):
            phone_controls(r,d["windows"],3600,d["flows"],d["provider"])

    def test_phone_soak_journal_must_surround_all_packets(self):
        r,d = self.phone_progress()
        def verify():
            return phone_soak(r,d["windows"],180,float(r["provider_peak_pct"]),d["brackets"],d["go"],d["minutes"])
        b, g, m = d["brackets"], d["go"], d["minutes"]
        self.assert_rejected(verify, [(b[0],"start_s","0.1"), (b[0],"overlaps","False"),
            (b[-1],"overlaps","True"), (b[-2],"end_s","179.1"), (b[2],"go","0"), (g[2],"seq","24"),
            (g[2],"gc_cycles","1"), (g[1],"udp_pairs","0"), (g[2],"elapsed_s","140"),
            (r,"provider_clock_ok","False"), (r,"provider_cpu_ok","False"), (g[2],"group_packets","1"),
            (g[0],"elapsed_s","0.1"), (g[-1],"elapsed_s","179.1"),
            (m[0],"tail","True"),(m[2],"sent","0"),(m[1],"mbit_s","0"),(r,"sample_rows","720")])
        m.append(dict(m[-1], minute="4",tail="True",sent="0",received="0",mbit_s=""))
        with self.assertRaisesRegex(ValueError,"tail"):
            verify()
        m.pop()
        b[0].update(cpu="50",system=str(50-float(b[0]["user"])))
        r.update(bracket_peak_pct="50")
        with self.assertRaisesRegex(ValueError,"independent CPU limits"):
            verify()
        r["passed"] = "False"
        with self.assertRaisesRegex(ValueError,"independent CPU limits"):
            verify()
        r["process_cpu_ok"] = "False"
        self.assertEqual(verify(), (50.,0))
        b[0]["missed_at_edges"] = r["bracket_partial"] = "1"
        self.assertEqual(verify(), (50.,1))

    def test_phone_channel_missing_workers_leave_process_cpu_visible(self):
        r,w = next((r,w) for r,w in paired(self.phone,"iphone-udp","iphone-windows",["trial"])
                   if r["trial"] == "s26")
        r.update(hev_build="channels-wait",flows="4",partial_attribution="3")
        w[0].update(go_threads="0",go="",go_sys="",other="")
        w[1]["left"] = "1"
        w[2]["hev_sys"] = ""
        self.assert_rejected(lambda: phone_coverage(r,w), [
            (r,"partial_attribution","0"), (r,"flows","2"), (w[0],"other","0"),
            (w[0],"cpu","1"), (w[1],"left","0"), (r,"passed","True")])

    def test_phone_duplicate_clocks_bad_bins_and_missing_attribution(self):
        trials = {r["trial"]:(r,w) for r,w in paired(self.phone,"iphone-udp","iphone-windows",["trial"])}
        r,w = trials["s01"]
        self.assert_rejected(lambda: phone_coverage(r,w), [
            (r,"active_s","59"),(r,"windows","10"),(r,"verifiedBytes","1280"),
            (w[1],"received_in_bins","0"),(w[1],"first_bin","0"),(w[1],"user","0"),
            (w[1],"go_threads","0"),(r,"cpu_peak","49")])
        w[1] = w[0].copy()
        with self.assertRaises(ValueError):
            phone_coverage(r,w)
        r,w = trials["s27"]
        self.assert_rejected(lambda: phone_coverage(r,w), [(r,"partial_attribution","0"),(r,"passed","True")])

    def android_mixed(self, mode, label):
        def table(suffix):
            return [r for r in read(self.additional, f"android-udp-{mode}-{suffix}") if r["trial"] == label]
        r, = table("trials")
        samples = table("windows")
        full = android_coverage(r, samples)
        sides = {k:table(k) for k in ("waves","phases","tcp","drops")}
        return r, samples, full, sides

    def test_android_exchange_deadline_survives_exact_tcp_and_udp_volume(self):
        r, w, full, sides = self.android_mixed("combined", "mixed120")
        verify = lambda: android_tcp("combined", r, w, full, **sides)
        self.assertEqual(verify(), "200/200/200")
        self.assertEqual(r["passed"], "False")
        # Ten delayed EOFs per wave arrive after the 20 s scheduling window.
        tail = [v for v in full if v["wave"] == "0" and v["tcp_overlap"]]
        self.assertEqual([v["tcp_verified"] for v in tail], ["10","10","10"])
        self.assert_rejected(verify, [(r, "passed", "True"), (r, "tcp_waves_ok", "3"),
            (sides["waves"][0],"passed","True"), (sides["phases"][2],"ge1s","False"),
            (sides["tcp"][100],"kind","fresh"), (sides["tcp"][100],"planned_ms","19900"),
            (sides["tcp"][100],"sample_1s","1"), (w[10],"tcp_attempts","0"),
            (tail[0],"tcp_verified","0"), (w[10],"wave","2")])

    def test_android_half_close_needs_all_phase_and_delivery_checks(self):
        r, w, full, sides = self.android_mixed("half-close", "half-close120")
        verify = lambda: android_tcp("half-close", r, w, full, **sides)
        self.assertEqual(verify(), "200/200/200")
        a = sides["phases"][0]
        self.assert_rejected(verify, [(a,"eof_wait_ms",""), (a,"shutdown_ms",""), (a,"local_close_ms","1000"),
            (a,"verified","False"), (a,"client_half_close","False"), (r,"tcp_client_half_close","False"),
            (r,"tcp_replies","599"), (r,"tcp_peer_errors","1"), (r,"scope","hour"), (r,"verified","1"),
            (r,"max_send_gap_ms","1000"), (sides["waves"][0],"repeat_ok","19"),
            (sides["drops"][1],"origin_drops","1"), (full[1],"tcp_attempts","20")])
        for key in sides:
            with self.subTest(key=key), self.assertRaises(ValueError):
                android_tcp("half-close", r, w, full, **dict(sides, **{key:sides[key][:-1]}))

    def test_android_control_labels_do_not_mix(self):
        r,w,full,sides = self.android_mixed("combined", "mixed120")
        for mode in ("client-pool32","client-uplink2"):
            control = dict(r, tcp_client_control=mode, tcp_slots="32")
            if mode == "client-uplink2":
                control.update(tcp_client_uplink_only_s="2")
            self.assertEqual(android_tcp(mode, control, w, full, **sides), "200/200/200")
            for label in ("combined", "half-close", "client-pool32", "client-uplink2"):
                if label != mode:
                    with self.assertRaises(ValueError):
                        android_tcp(label, control, w, full, **sides)
            with self.assertRaises(ValueError):
                android_tcp(mode,dict(control,tcp_slots="16"),w,full,**sides)

    def test_android_optional_sets_preserve_original_index(self):
        original = list(collect(self.folder,self.phone))
        combined = list(collect(self.folder,self.phone,self.additional))
        merged = {r["trial"]:r for r in combined if r["platform"] == "Android emulator"
                  and r["mode"] in ("candidate/"+m for m in ANDROID_COMBINED)}
        self.assertEqual(render([r for r in combined if r not in merged.values()]), render(original))
        self.assertEqual(merged["mixed120"]["tcp_waves"], "200/200/200")
        self.assertEqual(set(merged["mixed120"]["flags"].split()), {"source","tcp","short"})
        self.assertEqual(merged["half-close120"]["flags"], "short")
        with tempfile.TemporaryDirectory() as name:
            path = Path(name)
            (path/"android-udp-combined-tcp.csv").touch()
            with self.assertRaisesRegex(ValueError, "incomplete Android evidence"):
                list(android_series(self.folder,path))

    def test_fin_probe_cannot_be_substituted_for_the_published_client(self):
        trial = dict(fin_mode="fin-on",fin_ok="600",fin_errors="0",passed="True",
                     fin_client_sha256=ANDROID_FIN_CLIENT)
        name = "client-pool32-fin-on"
        self.assertEqual(android_fin(name,trial),"client-pool32")
        for unexpected in ("client-pool32","client-pool32-fin-off","combined-fin-on"):
            with self.assertRaises(ValueError):
                android_fin(unexpected, trial)
        self.assert_rejected(lambda: android_fin(name, trial), [
            (trial,"fin_ok","599"), (trial,"fin_errors","1"), (trial,"fin_client_sha256","wrong")])

    def test_android_rollup_retains_drain_and_checks_both_series(self):
        old = paired(self.folder,"android-udp-trials","android-udp-windows",["trial"])
        r,w = next((r,w) for r,w in old if r["trial"]=="pilot")
        self.assertEqual(int(r["after_last_sample"]),5)
        self.assertEqual(len(android_coverage(r,w)),2)
        pressure = paired(self.folder,"android-udp-pressure-trials","android-udp-pressure-windows",["trial"])
        r,w = next((r,w) for r,w in pressure if r["trial"]=="steady-hour")
        self.assert_rejected(lambda: android_coverage(r,w), [
            (r,"complete","False"),(r,"by_deadline","False"),(r,"cpu_windows","1"),(r,"cpu_elapsed_s","1"),
            (r,"after_last_sample","-1"),(w[0],"verified","0"),(w[1],"arm","other"),(w[0],"tun_ticks","0"),
            (w[2],"elapsed_ns","1"),(w[-1],"verified","1"),(w[-1],"client_ticks","0"),
            (w[-1],"cpu_pct","0"),(r,"peak_5s_pct","1"),(r,"mean_pct","1"),(r,"drain_ticks","100")])
        w[0]["verified"],w[5]["verified"] = str(int(w[0]["verified"])-1),str(int(w[5]["verified"])+1)
        with self.assertRaisesRegex(ValueError,"1s/5s"):
            android_coverage(r,w)

    def windows_trial(self, run):
        trials = paired(self.folder,"windows-sustained","windows-intervals",WINDOWS_KEY)
        r,w = next((r,w) for r,w in trials if r["run"]==run)
        tcp = [x for x in read(self.folder,"windows-waves") if x["run"]==run]
        return r,w,tcp

    def test_one_second_etw_preserves_peak_even_if_a_five_second_mean_passes(self):
        trial = dict(run="42", runner="windows-2022", worker="portable", ip="udp-ipv6",
                     failures="scheduler_second_cpu", passed="False", etw_valid="True")
        windows = [dict(schedule_ms="5000",xray_sched_pct="10",tun2socks_sched_pct="10")
                   for _ in range(36)]
        windows[0]["xray_sched_pct"]="16"
        ticks = [dict(trial, second=str(i+1), begin=str(i*100), end=str(i*100+100),
                      frequency="100", start_s=str(i), end_s=str(i+1), duration_ticks="100",
                      xray_ticks="10",tun2socks_ticks="10",xray_pct="10",tun2socks_pct="10",
                      cpu_pct="20",full="True",ge50="False",eligible="True") for i in range(180)]
        ticks[3].update(xray_ticks="40",xray_pct="40",cpu_pct="50",ge50="True")
        self.assertEqual(windows_second_peak(trial,windows,ticks),50)
        with self.assertRaises(ValueError):
            windows_second_peak(trial,windows,[])
        ticks[3]["eligible"]="False"
        with self.assertRaises(ValueError):
            windows_second_peak(trial,windows,ticks)

    def test_windows_summary_cannot_mask_failed_trace(self):
        r,w,tcp = self.windows_trial("49657760979")
        self.assert_rejected(lambda: windows_coverage(r,w,tcp), [
            (r,"etw_events_lost","1"),(r,"etw_valid","False"),(r,"etw_peak","45"),(r,"etw_mean","10"),
            (r,"mean_cpu_pct","1"),(r,"raw_ge50","1"),(r,"failures","scheduler_coverage"),
            (w[10],"schedule_cpu_pct","87"),(w[10],"process_coverage","False"),
            (w[10],"schedule_ms","3000"),(w[10],"tun2socks_cycles","0"),(w[10],"xray_zero_ticks","True"),
            (w[0],"sent","0"),(w[0],"verified","0"),(w[0],"process_cpu_pct","0"),(w[0],"seconds","2"),
            (tcp[1],"worker","portable"),(tcp[1],"connections","199"),(tcp[1],"upload_bytes","0"),
            (tcp[1],"wave","1"),(tcp[1],"error","TimeoutError")])
        w[500] = w[499].copy()
        with self.assertRaisesRegex(ValueError,"interval clock"):
            windows_coverage(r,w,tcp)

    def test_windows_existing_failure_and_absent_etw_stay_failed(self):
        r,w,tcp = self.windows_trial("49663906448")
        self.assertEqual(tcp[1]["error"],"TimeoutError")
        self.assertEqual(windows_coverage(r,w,tcp)[1],2)
        r.update(etw_valid="False",etw_reason="buffers_lost",etw_peak="",etw_mean="",
                 failures=r["failures"]+" scheduler_coverage scheduler_cpu coverage")
        for v in w:
            v.update(schedule_ms="",schedule_cpu_pct="",xray_sched_pct="",tun2socks_sched_pct="")
        self.assertEqual(windows_coverage(r,w,tcp),(None,2))
        with self.assertRaises(ValueError):
            windows_coverage(dict(r,passed="True"),w,tcp)


if __name__ == "__main__":
    unittest.main()
