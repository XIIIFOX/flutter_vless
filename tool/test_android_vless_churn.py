import concurrent.futures
import socket
import unittest
from unittest import mock

from android_churn_wire import PeerWire
from android_churn_guest_syn import summarize as summarize_guest_syn
import android_churn_report as report
import android_vless_soak_fixture as fixture


class TestShortConnections(unittest.TestCase):
    def exchange(self, upload):
        left, right = socket.socketpair()
        with left, right, concurrent.futures.ThreadPoolExecutor(1) as pool:
            left.settimeout(2)
            right.settimeout(2)
            def server():
                try:
                    fixture.serve_churn(right, upload[:19], 392, 'test')
                finally:
                    right.shutdown(socket.SHUT_WR)
            job=pool.submit(server)
            left.sendall(upload[19:])
            chunks=[]
            while part:=left.recv(2048):
                chunks.append(part)
            job.result(timeout=2)
            return b''.join(chunks)

    @mock.patch.object(fixture.time, 'sleep')
    def test_fragmented_verified_stream_and_orderly_eof(self, sleep):
        upload=fixture.churn_body(392,5120)
        self.assertEqual(upload[:4],(392).to_bytes(4,'big'))
        header,body=self.exchange(upload).split(b'\r\n\r\n',1)
        self.assertIn(b'X-Churn-Id: 392',header)
        self.assertEqual(body,fixture.churn_body(392,8192))
        sleep.assert_called_once_with(0.320)

    def test_bad_upload_does_not_get_a_receipt(self):
        self.assertEqual(self.exchange(bytes(5120)),b'')

    def test_missing_and_duplicate_origin_receipts_are_rejected(self):
        duplicated='\n'.join(f'CHURN verified id={min(i,798)} up=5120 down=8192' for i in range(800))
        with self.assertRaisesRegex(ValueError,'distinct IDs'):
            report.verify_waves([],duplicated)

    def test_outer_peer_retransmission_and_port_reuse(self):
        capture = PeerWire(1234, None)
        def record(at, a, b, flags):
            capture.record(f'{at}.000 IP 127.0.0.1.{a} > 127.0.0.1.{b}: Flags [{flags}]'.encode())
        record(1,9300,1234,'S')
        record(2,9300,1234,'S')
        record(3,1234,9300,'S.')
        record(4,1234,9300,'F.')
        record(5,9300,1234,'S')
        self.assertEqual(len(capture.flows),2)
        self.assertEqual(capture.flows[0]['fin_ms']-capture.flows[0]['syn_ack_ms'],1000)
        self.assertNotIn('syn_ack_ms',capture.flows[1])

    def test_guest_syn_retransmits_and_reused_port_are_distinct(self):
        waves=[{}, {'series':1,'start_ms':100,'end_ms':15000,'connections':[
            {'id':200,'start_ms':100}, {'id':201,'start_ms':200,'error_stage':'connect'}]}]
        events=['ready 30 18','101 1 60100 2 42','105 0 60100 18 43','201 1 60100 2 65',
                '1300 1 60100 2 65','capture 4 0 15100']
        report=summarize_guest_syn(events,waves,{18})
        self.assertEqual(report['coverage_errors'], [])
        wave=report['series'][0]
        self.assertEqual((wave['distinct_guest_syn'],wave['guest_syn_ack_received'],wave['unanswered_syn_retransmits']),(2,1,1))
        self.assertEqual(wave['uniquely_matched_failures_within_30ms'], [
            {'id':201,'first_syn_offset_ms':1,'syn_packets':2,'syn_ack_packets':0}])
        failed=summarize_guest_syn(events[:-1]+['capture 4 1 15100'],waves,{18})
        self.assertTrue(failed['coverage_errors'])
        self.assertEqual(failed['socket_drops'],1)
        self.assertEqual(failed['series'],[wave])
        no_syn=summarize_guest_syn(['ready 30 19','105 0 60100 18 43','capture 1 0 15100'],waves,{18})
        self.assertIn('no outbound fixture SYN',no_syn['coverage_errors'])
        self.assertIn('observer and measured TUN ifindex do not match',no_syn['coverage_errors'])

    def test_gap_in_resource_sampling_is_not_nearest_zero(self):
        with self.assertRaisesRegex(ValueError,'Missing observation'):
            report.timeseries_pick([{'time':50,'rss':None}],'time',7000)


if __name__=='__main__':
    unittest.main()
