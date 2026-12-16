"""Cross-read alignment, counter validation and retention of partial observations."""
import unittest

from provider_windows import crosscheck


class ProviderWindows(unittest.TestCase):
    def setUp(self):
        self.edges = [dict(uptime_ns=t * 10**9) for t in (1, 6)]
        self.provider = [dict(uptime_ns=t*10**9 + 500000, cpu_us=510000*t,
                              pid=23, generation=4, ready=1, hev_running=1, footprint_bytes=10*1024**2,
                              up_packets=0, up_bytes=0, down_packets=t*100, down_bytes=t*131200)
                         for t in (1, 6)]
        self.rows = [dict(start_s=1., end_s=6., cpu=51., go=40., hev=10., missed_at_edges=1)]

    def match(self):
        return crosscheck("s01", self.edges, self.provider, 0., 8., self.rows)

    def test_real_elapsed_and_no_identifier(self):
        self.provider[1].update(ready=0, uptime_ns=6001500000)
        row, = self.match()
        self.assertAlmostEqual(row["provider_cpu_pct"], 255 / 5.001)
        self.assertFalse(row["ready"])
        self.assertEqual((row["down_packets"], row["missed"]), (500, 1))
        self.assertFalse({"pid", "generation", "uptime_ns"}.intersection(row))

    def test_invalid_boundary(self):
        for edit in (dict(pid=24), dict(generation=5), dict(cpu_us=0), dict(down_bytes=0),
                     dict(uptime_ns=6010000001), dict(uptime_ns=0)):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                crosscheck("s01", self.edges, [self.provider[0], dict(self.provider[1], **edit)], 0., 8., self.rows)

    def test_no_interpolation(self):
        self.provider.pop()
        with self.assertRaises(ValueError):
            self.match()


if __name__ == "__main__":
    unittest.main()
