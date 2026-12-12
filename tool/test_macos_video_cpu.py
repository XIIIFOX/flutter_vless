import unittest

from report_macos_video_cpu import SPLIT, checkpoint, check_split, observer_spans, stage


def ticks(count):
    return [dict(scheduled_tick_s=i, video_elapsed_s=i, process_cpu_s=i/8,
                 bridge_up_packets=10*i, bridge_down_packets=40*i,
                 go={'gc_cycles': 0}, hev_live=1, bridge_backpressure_waits=0)
            for i in range(count)]


class VideoCPU(unittest.TestCase):
    def test_late_capture_does_not_discard_queue_wait_or_hide_raw_peak(self):
        spans = observer_spans([dict(profile_start_video_s=0, heap_end_video_s=.2,
                                     vm_start_video_s=20, vm_end_video_s=27,
                                     vm_thread_cpu_s=2, profile_end_video_s=27)])
        data = ticks(40)
        for row in data[22:]:
            row['process_cpu_s'] += 3
        result = stage(data, spans)
        self.assertEqual(result['1s']['all']['at_least_300'], 1)
        self.assertEqual(result['5s']['all']['above_50'], 5)
        outside = result['5s']['outside_profiles_plus_5s']
        self.assertEqual(outside['count'], 13)  # starts 6..15 and 32..34
        self.assertEqual(outside['above_50'], 0)
        self.assertEqual(outside['peak']['cpu_pct'], 12.5)
        self.assertGreater(result['whole']['cpu_pct'], 12.5)

    def test_an_observer_stall_and_catch_up_are_not_one_second_peaks(self):
        data = ticks(20)
        for i in range(3, 10):
            data[i]['video_elapsed_s'] = 9 + (i - 3) * .001
        warm = checkpoint(data, 2, [(2, 9)])
        self.assertFalse(warm['nominal_5s'])
        self.assertFalse(warm['outside_profiles_plus_5s'])
        result = stage(data, [(2, 9)])
        self.assertEqual(result['1s']['off_cadence'], 7)
        self.assertEqual(result['1s']['all']['count'], 12)
        self.assertEqual(result['1s']['all']['above_50'], 0)
        self.assertEqual(result['whole']['cpu_pct'], 12.5)

    def test_thread_cpu_is_not_added_to_process_time(self):
        data = ticks(6)
        for i, row in enumerate(data):
            row.update(process_user_cpu_s=.1*i, process_system_cpu_s=.025*i,
                       hev_thread_cpu_s=.05*i, pure_ack_packets=7*i,
                       uplink_callbacks=6*i, down_data_segments=12*i,
                       utun_downlink_tcp_payload_bytes_written=125000*i, send_retries_total=0)
        peak = stage(data, [])['5s']['all']['peak']
        self.assertEqual(peak['cpu_pct'], 12.5)
        self.assertEqual(peak['hev_thread_pct'], 5)
        self.assertEqual(peak['system_pct'], 2.5)
        self.assertEqual(peak['tcp_payload_mbps'], 1)
        self.assertEqual(peak['packets_s'], 50)

    def test_partial_and_reversed_counters_are_rejected(self):
        data = ticks(2)
        check_split(data)
        for i, row in enumerate(data):
            row.update(dict.fromkeys(SPLIT, i))
            row.update(process_user_cpu_s=i/8, process_system_cpu_s=0)
        check_split(data)
        for mutation in ({'pure_ack_packets': None}, {'hev_thread_cpu_s': float('nan')},
                         {'uplink_callbacks': 3}, {'process_user_cpu_s': 1}):
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                check_split([{**data[0], **mutation}, data[1]])

    def test_reversed_capture_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'observer'):
            observer_spans([dict(profile_start_video_s=0, heap_end_video_s=.2,
                                 vm_start_video_s=27, vm_end_video_s=20,
                                 vm_thread_cpu_s=2, profile_end_video_s=20)])


if __name__ == '__main__':
    unittest.main()
