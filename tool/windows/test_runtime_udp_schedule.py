import io
import json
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
        for changes in (dict(lost_events=1), dict(valid=False), dict(windows=sample()["windows"][:-1])):
            self.assertFalse(observer.validate(dict(sample(), **changes)))

    def test_bad_windows(self):
        for field, value in (("xray_ms", 0), ("tun2socks_ms", -2), ("ms", 999),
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

    def simulate(self, count, record):
        # Exercise the observer protocol without starting Windows or an ETW session.
        class Input(io.StringIO):
            def close(self):
                self.command = self.getvalue()
                super().close()

        class Child:
            def __init__(self, args, **kwargs):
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
        stamps = [i * 50_000_000 + 9007199254740993 for i in range(count + 1)]
        report = {"samples": {"udp": []}, "udp": {"checks": {}}}
        workers = {"xray": SimpleNamespace(pid=1), "tun2socks": SimpleNamespace(pid=2)}
        with patch.object(observer, "os", fake_os), patch.object(Path, "resolve", return_value="probe"), \
                patch.object(observer.subprocess, "Popen", Child), patch.object(observer, "_qpc", side_effect=stamps):
            with observer.observe(report, workers, seconds=count * 5):
                for _ in stamps:
                    report["samples"]["udp"].append(dict(scheduler_counter=observer.counter()))
        return report["udp"]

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


if __name__ == "__main__":
    unittest.main()
