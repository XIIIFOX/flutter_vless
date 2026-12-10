import concurrent.futures
import socket
import unittest
from unittest import mock

from android_churn_wire import PeerWire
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

    def test_gap_in_resource_sampling_is_not_nearest_zero(self):
        with self.assertRaisesRegex(ValueError,'Missing observation'):
            report.timeseries_pick([{'time':50,'rss':None}],'time',7000)


if __name__=='__main__':
    unittest.main()
