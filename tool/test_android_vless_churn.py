import concurrent.futures
import socket
import unittest
from unittest import mock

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

    def test_gap_in_resource_sampling_is_not_nearest_zero(self):
        with self.assertRaisesRegex(ValueError,'Missing observation'):
            report.timeseries_pick([{'time':50,'rss':None}],'time',7000)


if __name__=='__main__':
    unittest.main()
