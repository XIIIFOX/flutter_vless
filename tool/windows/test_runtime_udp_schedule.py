import unittest

import runtime_udp_schedule as observer


def sample():
    return dict(valid=True, lost_events=0, windows=[
        dict(ms=5000.0, xray_ms=2000.0, tun2socks_ms=500.0, cpu_pct=50.0)
        for _ in range(12)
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


if __name__ == "__main__":
    unittest.main()
