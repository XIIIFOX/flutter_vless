import concurrent.futures
import json
from pathlib import Path
import socket
import sys
import unittest
from unittest import mock

from android_churn_wire import PeerWire
from android_churn_guest_syn import summarize as summarize_guest_syn
import android_churn_report as report
import android_vless_soak_fixture as fixture


def check_alignment(device):
    """Only for the opt-in guest uptime control. Normal integrity gates still run."""
    meta = device['first_wave_alignment']
    wave = device['waves'][1]
    target, earliest, actual = meta['target_ms'], meta['earliest_ms'], wave['start_ms']
    if (target != 322000 or earliest < device['baseline_ms'] + 15000 or
            meta['extra_wait_ms'] != max(0, target - earliest) or
            meta['actual_start_ms'] != actual or actual < max(target, earliest)):
        raise ValueError('Mismatch in guest first-wave alignment or shortened warm-up')
    attempts = wave['connections']
    inside = sum(320000 <= row['start_ms'] < 350000 for row in attempts)
    if (wave['series'] != 1 or [r['id'] for r in attempts] != list(range(200, 400)) or
            meta['starts_in_window'] != inside or inside != 200 or
            any(row['start_ms'] < actual for row in attempts)):
        raise ValueError(f'Only {inside}/200 first-wave starts verified in the target guest interval')


class TestIndexedTransfer(unittest.TestCase):
    def test_hour_header_and_block_numbers(self):
        # Exercise 64-bit length and 18,000 sequence numbers without retaining 18 GiB.
        origin = object.__new__(fixture.BulkOrigin)
        origin.server = mock.Mock(payload=bytes(1 << 20), token="test")
        received = 0

        def check(data):
            nonlocal received
            if received == 0:
                self.assertIn(b"Content-Length: 18874368000\r\n", data)
                self.assertTrue(data.endswith(b"X-Fixture-Token: test\r\n\r\n"))
            else:
                self.assertEqual(len(data), 1 << 20)
                self.assertEqual(int.from_bytes(data[:4], "big"), received)
            received += 1

        class Sink:
            sendall = staticmethod(check)

        with mock.patch.object(fixture, "print", lambda *a, **k: None, create=True), \
                mock.patch.object(fixture.time, "sleep", lambda delay: None):
            origin.send_indexed(Sink(), 3600)
        self.assertEqual(received, 18001)


class TestShortConnections(unittest.TestCase):
    def test_alignment_checks_real_starts_and_preserves_warmup_and_failures(self):
        def receipt(earliest):
            start = max(322000, earliest)
            rows = [dict(id=200+i, start_ms=start+100*i) for i in range(200)]
            rows[5].update(error_stage='connect', lifetime_ms=8000)
            return dict(baseline_ms=earliest-15000, waves=[{}, dict(series=1, start_ms=start, connections=rows)],
                        first_wave_alignment=dict(target_ms=322000, earliest_ms=earliest,
                                                  extra_wait_ms=start-earliest, actual_start_ms=start,
                                                  starts_in_window=200))
        for earliest in (273650, 276523, 287660, 322000, 330000):
            data = receipt(earliest)
            check_alignment(data)
            self.assertEqual(data['waves'][1]['connections'][5]['error_stage'], 'connect')
        late = receipt(330000)
        late['waves'][1]['connections'][-1]['start_ms'] = 350000
        with self.assertRaisesRegex(ValueError, '199/200'):
            check_alignment(late)
        for field in ('extra_wait_ms', 'target_ms', 'starts_in_window', 'actual_start_ms'):
            bad = receipt(273650)
            bad['first_wave_alignment'][field] += 1
            with self.assertRaises(ValueError):
                check_alignment(bad)
        bad = receipt(273650)
        bad['baseline_ms'] += 1
        with self.assertRaisesRegex(ValueError, 'warm-up'):
            check_alignment(bad)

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

    def test_assigned_port_overrides_a_nearby_syn_and_preserves_retransmissions(self):
        waves = [{}, dict(series=1, start_ms=100, end_ms=9500, connections=[
            dict(id=200, start_ms=100, lifetime_ms=8000, error_stage='connect', local_port=58132,
                 pending_sample_ms=605, source_is_tun=True),
            dict(id=201, start_ms=105, lifetime_ms=1400, eof_ms=1399, local_port=58134, source_is_tun=True),
            dict(id=202, start_ms=200, lifetime_ms=8001, error_stage='connect', local_port=58140,
                 pending_sample_ms=500, source_is_tun=False),
        ])]
        # A neighbouring socket got an immediate SYN-ACK. The failed socket's
        # first header was read late. Its kernel-selected port is unambiguous.
        events = ['ready 95 18', '106 1 58134 2 100', '107 0 58134 18 101',
                  '156 1 58132 2 5', '1156 1 58132 2 5', '3156 1 58132 2 5', 'capture 5 0 9700']
        result = summarize_guest_syn(events, waves, {18}, require_ports=True)
        self.assertEqual(result['coverage_errors'], [])
        wave = result['series'][0]
        self.assertEqual(wave['uniquely_matched_failures_within_30ms'], [])
        measured = wave['local_port_observations']
        self.assertEqual(measured['connects_with_matching_guest_handshake'], 1)
        unanswered, missing = measured['connect_failures']
        self.assertEqual((unanswered['status'], unanswered['first_syn_offset_ms'], unanswered['last_syn_offset_ms'],
                          unanswered['syn_packets'], unanswered['syn_ack_packets']), ('no_syn_ack', 56, 3056, 3, 0))
        self.assertEqual((missing['status'], missing['source_is_tun']), ('no_matching_syn', False))
        waves[1]['connections'][1]['local_port'] = 58145
        self.assertTrue(summarize_guest_syn(events, waves, {18})['coverage_errors'])
        waves[1]['connections'][1].update(local_port=58134, source_is_tun=False)
        self.assertTrue(summarize_guest_syn(events, waves, {18})['coverage_errors'])

    def test_reused_port_and_missing_sample_never_guess_by_start_time(self):
        waves = [{}, dict(series=1, start_ms=100, end_ms=19500, connections=[
            dict(id=200, start_ms=100, lifetime_ms=1500, eof_ms=1499, local_port=41200, source_is_tun=True),
            dict(id=201, start_ms=2000, lifetime_ms=8000, error_stage='connect', local_port=41200,
                 source_is_tun=True),
            dict(id=202, start_ms=2300, lifetime_ms=8000, error_stage='connect', pending_sample_error='unassigned'),
            dict(id=203, start_ms=10300, lifetime_ms=8000, error_stage='connect', local_port=41300,
                 source_is_tun=True),
        ])]
        events = ['ready 95 18', '100 1 41200 2 4294967295', '102 0 41200 18 0',
                  '2001 1 41200 2 650', '2003 0 41200 20 651', '2301 1 41600 2 2',
                  '10301 1 41300 2 100', '10304 0 41300 18 101', 'capture 7 0 20000']
        report = summarize_guest_syn(events, waves, {18}, require_ports=True)
        self.assertEqual(report['coverage_errors'], [])
        series = report['series'][0]
        self.assertEqual(series['uniquely_matched_failures_within_30ms'], [])
        rows = series['local_port_observations']['connect_failures']
        self.assertEqual([r['status'] for r in rows], ['rst_seen', 'missing_local_port', 'syn_ack_seen'])
        self.assertEqual(rows[1]['sample_error'], 'unassigned')
        duplicate = events[:-1]+['11000 1 41300 2 101', 'capture 8 0 20000']
        row = summarize_guest_syn(duplicate, waves, {18})['series'][0]['local_port_observations']['connect_failures'][-1]
        self.assertEqual(row['status'], 'ambiguous_port_reuse')
        self.assertNotIn('syn_packets', row)


if __name__=='__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--alignment':
        check_alignment(json.loads(Path(sys.argv[2]).read_text()))
        print('Verified 200/200 first-wave attempts started at guest uptime 320–350 s.')
    else:
        unittest.main()
