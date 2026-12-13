"""Do not attribute an entire slow verify to one layer or assume clock synchrony."""
import json
import unittest
from pathlib import Path
from types import SimpleNamespace

from block_report import cycles, examine, watch
from report import overlap


def fixture():
    offset=65536*110603
    byte=offset+23736
    return dict(block_index=110603, stream_offset=offset, gap_s=1.5,
                client_previous_progress_uptime_s=8.9, client_verified_uptime_s=10.4,
                client_first_recv_uptime_s=9.9, client_slowest_recv_offset=byte,
                mid_wait_s=.3, client_slowest_recv_started_uptime_s=10,
                client_slowest_recv_returned_uptime_s=10.3, utun_trace_status='complete',
                hev_slowest_recv=dict(start=byte-8,end=byte+4000,previous_output=9.999,
                    read_start=10.27,read_end=10.271,errors=0),
                utun_slowest_recv=dict(start_offset=byte-8,end_offset_exclusive=byte+3952,
                    batch_uptime_s=10.28,write_started_uptime_s=10.29,write_completed_uptime_s=10.32),
                ack_path_ns=dict(tx_start_offset=byte-8,tx_end_offset=byte+3952,tx_return=10273000000,
                    full_since=9999000000,callback=10269000000,release_end=byte-8-65528+7920,
                    release_start=byte-8-65528,first_free=7920,ring_capacity=65528,used_before=65528,
                    utun_ack_read=10020000000,bridge_send=10268000000,netif_input=10268500000,
                    full_cwnd=65535,full_snd_wnd=65535,full_unsent=0,full_unacked=1,
                    unsent=0,unacked=1,persist=0,rto=3,rtime_plus_one=1))


class BlockReportTest(unittest.TestCase):
    def test_intel_stall_with_eight_bytes_left(self):
        # The paired transfer and timer in job 151071678750 use the same uptime.
        # The excerpt covers one read only, so it cannot estimate background rates.
        trace = json.loads(Path(__file__).with_name('stall-221835.json').read_text())
        item = examine(trace['block'])
        self.assertEqual(item['bytes_before'], 65536 - 8)
        self.assertEqual(item['recv_ms'], 1120.789968)
        self.assertEqual(item['during_recv_ms']['callback_to_read'], 935.949009)
        self.assertEqual(item['queue']['hev_points'], 0)
        self.assertIsNone(item['queue']['hev_queued_first_ms'])
        self.assertEqual(item['queue']['client_target_first_depth'], 15840)
        self.assertLess(item['queue']['client_target_first_ms'], item['recv_ms'] - 160)

        start, end = item['start'], item['end']
        direct, = (v for v in trace['control'] if v['kind'] == 'direct_gap')
        self.assertAlmostEqual(1000 * overlap([(direct['from'], direct['to'])], start, end)[0],
                               1119.619157, places=5)
        late = [(v['due'], v['to']) for v in trace['control'] if v['kind'] == 'late_tick']
        at = item['relative_ms']
        covered, _ = overlap(late, start + at['callback'] / 1000, start + at['read_start'] / 1000)
        self.assertAlmostEqual(1000 * covered, item['during_recv_ms']['callback_to_read'], places=5)

    def test_only_first_period_selects_the_anchor(self):
        clock=SimpleNamespace(start=200,late_ticks=[{'from':300,'to':300.2},
                               {'from':1500,'to':1500.5},{'from':1600,'to':1601}],gaps=[])
        items=cycles(clock,[dict(start=1501,block=1),dict(start=1601,block=2)])
        self.assertEqual(items[1]['center'],1500.2)
        self.assertEqual(items[1]['timer']['duration_ms'],500)
        self.assertEqual(items[1]['interior_blocks'],[1])
        self.assertIsNone(items[2]['timer'])

    def test_the_ack_path_can_span_the_recv_boundary(self):
        item=examine(fixture())
        self.assertEqual(item['recv_ms'],300)
        self.assertEqual(item['bytes_before'],23736)
        clipped=item['during_recv_ms']
        self.assertEqual(clipped['full_ring'],269)
        self.assertEqual(clipped['ack_to_bridge'],248)
        self.assertEqual(clipped['bridge_to_netif_input'],.5)
        self.assertEqual(clipped['write_to_recv'],10)
        self.assertEqual(item['relative_ms']['utun_return'],320)
        self.assertIsNone(item['queue']['hev_queued_first_ms'])

    def test_depth_must_cover_target_during_the_same_read_interval(self):
        event=fixture()
        # Counters include repeats. Only SO_NREAD can establish queued bytes
        # after the preceding read completed and before the next one began.
        event['socket_clock']=dict(samples=[dict(hev=[t,t+.001,2**36,0,n]) for t,n in
                                           [(9.8,1000),(10.1,8),(10.2,9),(10.28,12)]])
        q=examine(event)['queue']
        self.assertEqual(q['hev_points'],2)
        self.assertEqual(q['hev_missing_last_ms'],100)
        self.assertEqual(q['hev_queued_first_ms'],201)

    def test_no_substitute_when_the_ring_or_trace_is_missing(self):
        event=fixture()
        event['ack_path_ns']['release_end']+=1
        with self.assertRaisesRegex(ValueError,'release'):
            examine(event)
        del event['ack_path_ns']
        self.assertIn('netif',examine(event)['missing'])
        event=fixture()
        event['ack_path_ns']['tx_start_offset']-=2**32
        with self.assertRaisesRegex(ValueError,'segment mismatch'):
            examine(event)

    def test_receiver_queue_requires_an_exact_stable_unread_suffix(self):
        event=fixture()
        byte=event['client_slowest_recv_offset']
        end=byte+65528
        event['socket_clock']=dict(samples=[
            dict(client=[10.04,10.041,end,0,65528,0,0,0,0,end+1]),
            dict(client=[10.05,10.051,end,0,65527,0,0,0,0,end]),
            dict(client=[10.06,10.061,end,0,65528,0,0,0,0,end])])
        self.assertEqual(examine(event)['queue']['client_target_first_ms'],61)

    def test_overlapping_worker_intervals_are_not_summed_or_interpolated(self):
        event=fixture()
        event['worker_events']=[
            dict(stage='submitted_to_started', begin=9999000000, end=10200000000, packets=1),
            dict(stage='encode_and_flush', begin=10200000000, end=10325000000, packets=1, cpu_ns=1500000)]
        event['hev_slowest_recv'].update(enter=10.26,output_end=10.279,worker_cpu_ns=2000000)
        item=examine(event)
        self.assertEqual(item['hev_splice_cpu_ms'],2)
        self.assertEqual(item['hev_splice_wall_ms'],19)
        wait,work=item['worker_events']
        self.assertEqual(wait['inside_ms'],200)
        self.assertIsNone(wait['cpu_ms'])
        self.assertEqual(work['wall_ms'],125)
        self.assertEqual(work['inside_ms'],100)
        self.assertEqual(work['cpu_ms'],1.5)

    def test_fixed_byte_needs_coverage_at_all_stages(self):
        event=fixture()
        byte=event['client_slowest_recv_offset']
        event.update(watched_offset=byte, recv_offset=byte-8, recv_end_offset=byte+100,
                     hev_watched=event['hev_slowest_recv'], utun_watched=event['utun_slowest_recv'],
                     watched_recv_returned_uptime_s=10.3,watched_recv_started_uptime_s=10,
                     origin_send_returned_uptime_s=9.8)
        self.assertEqual(watch(event,byte)['from_first_ms'],400)
        event['recv_end_offset']=byte
        with self.assertRaisesRegex(ValueError,'trace historical'):
            watch(event,byte)


if __name__=='__main__':
    unittest.main()
