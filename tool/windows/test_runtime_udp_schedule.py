import io
import json
import math
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import runtime_udp_schedule as observer


def sample(count=12):
    return dict(valid=True, lost_events=0, windows=[
        dict(ms=5000.0, xray_ms=2000.0, tun2socks_ms=500.0, cpu_pct=50.0)
        for _ in range(count)
    ])


class ScheduleCoverage(unittest.TestCase):
    def test_exact_threshold_is_a_valid_measurement_but_fails_target(self):
        r = sample()
        self.assertTrue(observer.validate(r))
        self.assertFalse(all(w["cpu_pct"] < 50 for w in r["windows"]))

    def test_incomplete(self):
        for changes in (dict(lost_events=1), dict(valid=False), dict(windows=sample()["windows"][:-1]),
                        dict(real_time_buffers_lost=1), dict(buffers_lost=1), dict(reason="buffers_lost")):
            self.assertFalse(observer.validate(dict(sample(), **changes)))

    def test_bad_windows(self):
        for field, value in (("xray_ms", 0), ("tun2socks_ms", -2), ("ms", 999), ("events_lost", 1),
                             ("cpu_pct", 49.98), ("cpu_pct", float("nan"))):
            r = sample()
            r["windows"][4][field] = value
            self.assertFalse(observer.validate(r))

    def test_summed_workers_may_exceed_one_core(self):
        r = sample()
        r["windows"][5].update(xray_ms=5200.0, cpu_pct=114.0)
        self.assertTrue(observer.validate(r))


    def test_allowed_durations(self):
        for count in (1, 2, 12, 49, 719, 720):
            with self.subTest(count=count):
                self.assertTrue(observer.validate(sample(count), seconds=count * 5))
                self.assertFalse(observer.validate(sample(count - 1), seconds=count * 5))
        for seconds in (0, -5, True, 6, 3605, 5.0, "60"):
            with self.assertRaises(ValueError):
                observer.validate(sample(), seconds=seconds)

    def test_malformed_records(self):
        for record in (None, [], {}, dict(sample(), windows={}), dict(sample(), valid=1),
                       dict(sample(), lost_events=False), dict(sample(), reason="switch_gap"),
                       dict(sample(), lost_events=0.0), dict(sample(), windows=[{}] * 12)):
            self.assertFalse(observer.validate(record))
        for value in (True, "2000", None, float("inf"), -float("inf"), 10 ** 400):
            r = sample()
            r["windows"][0]["xray_ms"] = value
            self.assertFalse(observer.validate(r))

    def test_marker_order_and_context_cleanup(self):
        pipe = io.StringIO()
        with patch.object(observer, "_qpc", side_effect=[1000, 1000, 1010]):
            with self.assertRaises(ValueError):
                with observer._stream(pipe, 1):
                    observer.counter()
                    observer.counter()
            self.assertEqual(observer.counter(), 1010)
        self.assertEqual(pipe.getvalue(), "1000\n")
        report = {"samples": {"udp": [dict(scheduler_counter=1000), dict(scheduler_counter=6000)]}}
        with self.assertRaises(ValueError):
            observer._bounds(report, [1000, 5999], 1)
        with self.assertRaises(ValueError):
            observer._bounds(report, [1000, 6000], 2)

    def simulate(self, count, record, *, frequency=10_000_000, edit=None):
        # Exercise the observer protocol without starting Windows or an ETW session.
        class Input(io.StringIO):
            def close(self):
                self.command = self.getvalue()
                super().close()

        class Child:
            def __init__(self, args, **kwargs):
                if args[2] != ("observe-seconds" if count == 36 else "observe"):
                    raise AssertionError("incorrect scheduler mode")
                self.path = Path(args[-1])
                self.stdin, self.stdout = Input(), io.StringIO("READY\n")
                self.returncode = None

            def __enter__(self):
                return self

            def __exit__(self, *_):
                self.stdout.close()

            def poll(self):
                return self.returncode

            def wait(self, timeout):
                bounds = Path(str(self.path) + ".bounds").read_text(encoding="ascii")
                if self.stdin.command != bounds + "STOP\n":
                    raise AssertionError("stream and saved markers differ")
                self.path.write_text(json.dumps(record), encoding="utf-8")
                self.returncode = 0

        env = dict(UDP_ORIGIN_AB="true", VLESS_FIXTURE_RUNNER_ENVIRONMENT="github-hosted")
        fake_os = SimpleNamespace(name="nt", getenv=env.get)
        stamps = [i * 5 * frequency + 9007199254740993 for i in range(count + 1)]
        report = {"samples": {"udp": []}, "udp": {"checks": {}, "measured_s": count * 5}}
        workers = {"xray": SimpleNamespace(pid=1), "tun2socks": SimpleNamespace(pid=2)}
        with patch.object(observer, "os", fake_os), patch.object(Path, "resolve", return_value="probe"), \
                patch.object(observer, "_frequency", return_value=frequency), \
                patch.object(observer.subprocess, "Popen", Child), patch.object(observer, "_qpc", side_effect=stamps):
            with observer.observe(report, workers, seconds=count * 5):
                for i, _ in enumerate(stamps):
                    processes = {k: {"pid": v.pid} for k, v in workers.items()}
                    row = dict(scheduler_counter=observer.counter(), processes=processes,
                               sample_ms=1., qpc_s=123. + i*5)
                    if edit:
                        edit(i, row)
                    report["samples"]["udp"].append(row)
        return report["udp"]

    def test_pilot_second_gate_is_additive(self):
        bins = [dict(begin=i * 100, end=i * 100 + 100, xray_ticks=30, tun2socks_ticks=10)
                for i in range(180)]
        record = sample(36)
        for w in record["windows"]:
            w.update(xray_ms=1500., cpu_pct=40.)
        missing = self.simulate(36, record, frequency=100)
        self.assertTrue(missing["checks"]["scheduler_cpu"])
        self.assertFalse(missing["checks"]["scheduler_second_coverage"])
        self.assertFalse(missing["checks"]["scheduler_second_cpu"])
        detail = dict(frequency=100, first=9007199254740993, bins=bins, intersections=bins)
        valid = self.simulate(36, dict(record, seconds=detail), frequency=100)
        self.assertEqual(valid["schedule"], record)
        self.assertEqual(valid["schedule_seconds"], detail)
        self.assertTrue(all(valid["checks"].values()))
        # A peak at exactly 50% is invisible in the 40% average.
        bins[0]["xray_ticks"] += 10
        bins[1]["xray_ticks"] -= 10
        peak = self.simulate(36, dict(record, seconds=detail), frequency=100)
        self.assertTrue(peak["checks"]["scheduler_cpu"])
        self.assertTrue(peak["checks"]["scheduler_second_coverage"])
        self.assertFalse(peak["checks"]["scheduler_second_cpu"])

    def test_stream_hour_and_strict_threshold(self):
        record = sample(720)
        for row in record["windows"]:
            row.update(xray_ms=1950.0, cpu_pct=49.0)
        result = self.simulate(720, record)
        self.assertEqual(result["checks"], dict(scheduler_coverage=True, scheduler_cpu=True))
        self.assertEqual(len(result["schedule"]["windows"]), 720)
        self.assertEqual(self.simulate(1, sample(1))["checks"],
                         dict(scheduler_coverage=True, scheduler_cpu=False))

    def test_invalid_is_never_an_empty_pass(self):
        record = dict(valid=False, lost_events=0, windows=[], reason="late_boundary")
        result = self.simulate(12, record)
        self.assertEqual(result["checks"], dict(scheduler_coverage=False, scheduler_cpu=False))
        self.assertEqual(result["schedule"]["reason"], "late_boundary")

    def test_exact_tick_grid_and_threshold_do_not_assume_ten_mhz(self):
        for freq in (10_000_000, 8_000_000, 3_579_545):
            step = 1000.0 / freq
            elapsed = freq * 5
            for ticks in ((elapsed-1)//2, (elapsed+1)//2):
                row = dict(ms=elapsed * step, xray_ms=(ticks-freq) * step, tun2socks_ms=freq * step,
                           cpu_pct=100. * ticks / elapsed)
                record = dict(sample(1), windows=[row])
                with self.subTest(frequency=freq, ticks=ticks):
                    gates = self.simulate(1, record, frequency=freq)["checks"]
                    self.assertTrue(gates["scheduler_coverage"])
                    self.assertEqual(gates["scheduler_cpu"], 2*ticks < elapsed)

    def test_valid_summary_cannot_substitute_other_window_or_round_away_a_peak(self):
        for changes, cause in (
                (dict(ms=4900., xray_ms=1900., cpu_pct=100.*2400/4900), "window_ticks"),
                (dict(xray_ms=1800.00005, cpu_pct=100.*2300.00005/5000), "worker_ticks"),
                (dict(xray_ms=math.nextafter(2000., 0.), cpu_pct=math.nextafter(50., 0.)), "worker_ticks")):
            record = sample(12)
            for row in record["windows"]:
                row.update(xray_ms=1950., cpu_pct=49.)
            record["windows"][7].update(changes)
            with self.subTest(cause=cause):
                self.assertTrue(observer.validate(record))
                result = self.simulate(12, record)
                self.assertEqual(result["checks"], dict(scheduler_coverage=False, scheduler_cpu=False))
                self.assertEqual(result["schedule"]["reason"], cause)

    def test_each_sample_belongs_to_the_observed_workers(self):
        def swap(i, row):
            if i == 2:
                row["processes"]["xray"]["pid"] = 2
                row["processes"]["tun2socks"]["pid"] = 1
        result = self.simulate(12, sample(), edit=swap)
        self.assertEqual(result["schedule"]["reason"], "worker_identity")
        self.assertFalse(result["checks"]["scheduler_coverage"])
        self.assertFalse(result["checks"]["scheduler_cpu"])

    def test_clock_alignment_is_common_to_the_entire_trace(self):
        def jitter(i, row):
            row["qpc_s"] += (i % 3) * .0004

        def drift(i, row):
            # Each adjacent pair differs by only 0.4 ms within the one-ms
            # sample span. Across the whole trace the epochs cannot agree.
            row["qpc_s"] += i * .0004

        self.assertTrue(self.simulate(12, sample(), edit=jitter)["checks"]["scheduler_coverage"])
        invalid = self.simulate(12, sample(), edit=drift)
        self.assertEqual(invalid["schedule"]["reason"], "sample_clock")
        self.assertFalse(invalid["checks"]["scheduler_coverage"])

    def test_buffer_loss_rejects_even_when_event_loss_is_zero(self):
        record = dict(valid=False, lost_events=0, windows=[], reason="buffers_lost")
        invalid = self.simulate(12, record)
        self.assertEqual(invalid["schedule"], record)
        self.assertEqual(invalid["checks"], dict(scheduler_coverage=False, scheduler_cpu=False))


if __name__ == "__main__":
    unittest.main()
