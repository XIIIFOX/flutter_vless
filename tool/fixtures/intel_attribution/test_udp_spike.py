"""Exercise time alignment and attribution without a VPN or live network."""
import unittest

from udp_spike import aligned_windows, cpu_context, intervals


def sample(t, state):
    active = min(t, 2)
    return dict(state=state, time=10+t, process=1.1*active, sys=.3*active, client=.1*active,
                origin=.2*active, hev=.15*active, sent=active*4096, verified=active*4096, rss=1000,
                malloc_live=20, malloc_allocated=40, queue_peak=8, pending=0, hev_down=4096*active+1,
                xray={'loopback':1280*4096*active, 'hev':1290*4096*active},collection_ms=.2,
                go=dict(gogc=100, memory_limit_bytes=192*1024**2, runtime_memory_bytes=500, heap_live_bytes=300,
                        heap_allocated_total_bytes=6000*active, goroutines=40, gc_cycles=active, gc_cpu_seconds=.05*active,
                        gc_mark_assist_cpu_seconds=.01*active, gc_limiter_last_enabled_cycle=0))


class SpikeTests(unittest.TestCase):
    def setUp(self):
        self.samples = [sample(t, name) for t,name in zip([0,1,2,3,7,17],
                                                      ['start','transfer','end','idle','idle','idle'])]
        self.total = dict(sent=8192,received=8192,seconds=2)
        def work(t,duration,us):
            return {'kind':'work','from':t,'to':t+duration,'socket_us':us,'hash_us':us+1}
        self.controls = [dict(kind='start',t=9,swift=9),work(10.2,.01,18),work(10.8,.01,12),
                         work(10.99,.1,1000),work(11.9,.05,30),dict(kind='stop',t=28)]

    def rows(self):
        return list(intervals(self.samples,self.controls,self.total))

    def test_control_containment_and_clock_units(self):
        first,second,rest,*_ = self.rows()
        self.assertAlmostEqual(first['cpu_pct'],80)
        self.assertAlmostEqual(first['hev_pct'],15)
        self.assertAlmostEqual(first['gc_ms'],50)
        self.assertAlmostEqual(first['assist_ms'],10)
        self.assertEqual(first['go_allocated'],6000)
        self.assertEqual(first['socket_us'],15)
        self.assertEqual(second['socket_us'],30)
        self.assertEqual(first['work_samples'],2)
        self.assertIsNone(rest['socket_us'])
        self.assertEqual(rest['state'],'idle')
        self.assertEqual(rest['received'],0)

    def test_missing_cooldown(self):
        self.samples.pop()
        with self.assertRaises(ValueError):
            self.rows()

    def test_subsecond_tail_keeps_both_the_raw_and_contextual_peak(self):
        windows = [dict(window=number, seconds=duration, remaining_cpu_pct=cpu)
                   for number,duration,cpu in [(11,5,47.73),(12,4.99954,47.61865),(13,.003131,139.5813)]]
        result = cpu_context(windows)
        self.assertAlmostEqual(result['raw_peak'],139.5813)
        self.assertAlmostEqual(result['combined_cpu'],47.6762,places=3)
        self.assertEqual(result['contextual_peak'],47.73)
        windows[1]['remaining_cpu_pct'] = 49.99
        self.assertGreater(cpu_context(windows)['contextual_peak'],50)
        windows[2]['seconds'] = 5
        self.assertEqual(cpu_context(windows)['contextual_peak'],139.5813)

    def test_alignment_uses_original_boundaries_and_absolute_tick_deadline(self):
        windows = [dict(window=1, elapsed_s=2, seconds=2, received=8192,
                        remaining_cpu_pct=80, hev_cpu_pct=15, mbit_s=41.94, max_gap_ms=21)]
        ticks = [dict(kind='late_tick', due=9.95, to=10.05),
                 dict(kind='late_tick', due=11.99, to=12.4)]
        result, = aligned_windows(self.rows(), windows, self.controls + ticks)
        self.assertAlmostEqual(result['max_late_tick_overlap_ms'],50)
        self.assertEqual(result['work_samples'],4)
        self.assertAlmostEqual(result['gc_ms'],100)
        self.assertEqual(result['allocated'],12000)
        for edit in (dict(seconds=1.5), dict(remaining_cpu_pct=95), dict(received=8189)):
            with self.assertRaises(ValueError):
                list(aligned_windows(self.rows(), [dict(windows[0], **edit)], self.controls))

    def test_missing_input(self):
        for samples, control in (([], self.controls), (self.samples, [])):
            with self.assertRaises(ValueError):
                list(intervals(samples, control, self.total))

    def test_different_time_bases(self):
        self.controls[0]['swift'] += 1
        with self.assertRaises(ValueError):
            self.rows()

    def test_counter_reset(self):
        self.samples[2]['go']['gc_cycles']=0
        with self.assertRaises(ValueError):
            self.rows()

    def test_wrong_volume(self):
        self.total['received'] -= 1
        with self.assertRaises(ValueError):
            self.rows()


if __name__ == '__main__':
    unittest.main()
