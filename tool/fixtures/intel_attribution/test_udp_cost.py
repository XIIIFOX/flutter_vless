"""Arithmetic checks for the released-archive UDP comparison."""
import unittest
from udp_cost import LEGS, PROCS, runtime_trial, verify


def fixture(leg):
    sessions, pps, split = leg
    def receipt(seconds):
        n = seconds * pps
        return dict(streams=sessions, target_pps=pps, unique_peers=sessions, mode='ipv4', xray_split=split,
                    mtu=4000, batch=10, round_width=16, seconds=seconds, mbit_s=pps*1280*8/1e6,
                    planned_packets=n, wall_limited=False, sent=n, received=n, origin_sent=n, origin_received=n,
                    bytes_each_direction=1280*n, cpu_pct=57, client_cpu_pct=12, remaining_cpu_pct=45,
                    local_cpu_pct=37 if split else 57, xray_cpu_pct=20 if split else 0,
                    xray_peak_rss_bytes=18000000*split, xray_rss_bytes=17000000*split,
                    rss_bytes=32000000, peak_rss_bytes=34000000, hev_cpu_pct=16, max_gap_ms=80)
    return ([dict(receipt(5),window=i) for i in (1,2)],
            dict(receipt(10), passed=True, stage='complete', flow_read_s=.1, flow_write_s=.2,
                 flow_reads=2560, flow_writes=2600))


class CostTest(unittest.TestCase):
    def test_scheduling_limits_must_take_effect(self):
        self.assertEqual(PROCS,PROCS[::-1])
        self.assertEqual(sorted(PROCS),sorted([(n,k) for k in (0,1,2) for n in (1,16)]*2))
        before = dict(gc_cycles=5,gc_cpu_seconds=.1,gomaxprocs=2,gogc=100,memory_limit_bytes=192*1024**2)
        end = dict(before,gc_cycles=7,gc_cpu_seconds=.11,heap_live_bytes=2048)
        self.assertAlmostEqual(runtime_trial(before,end,2)['gc_cpu_ms'],10)
        self.assertEqual(runtime_trial(before,end,0)['gc_cycles'],2)
        with self.assertRaises(ValueError):
            runtime_trial(before,end,1)
        with self.assertRaises(ValueError):
            runtime_trial(before,dict(end,gomaxprocs=1),0)

    def test_components(self):
        for leg in LEGS:
            result = verify(leg,*fixture(leg))
            self.assertTrue(result['passed'])
            self.assertAlmostEqual(result['flow_cpu_pct'],3)
            self.assertAlmostEqual(result['other_cpu_pct'],6 if leg[2] else 26)

    def test_reject_incomplete_evidence(self):
        leg = LEGS[1]
        for field in ('received','flow_reads','local_cpu_pct','xray_cpu_pct','xray_rss_bytes','round_width'):
            rows, summary = fixture(leg)
            summary[field] = 0
            with self.assertRaises(ValueError):
                verify(leg,rows,summary)

    def test_cpu_overshoot_kept(self):
        rows, summary = fixture(LEGS[1])
        for r in (rows[0],summary):
            for key in ('local_cpu_pct','cpu_pct','remaining_cpu_pct'):
                r[key] += 5 if r is rows[0] else 2.5
        result = verify(LEGS[1],rows,summary)
        self.assertFalse(result['passed'])
        self.assertEqual(result['peak_cpu_pct'],50)


if __name__ == '__main__':
    unittest.main()
