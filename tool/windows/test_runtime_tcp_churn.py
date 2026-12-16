import unittest
from unittest.mock import patch
import runtime_tcp_churn as churn
import xray_churn_stats


class ShortConnections(unittest.TestCase):
    def test_transport_control_records_stages_and_keeps_failed_attempt(self):
        report = {"payload_bytes": 0}
        failure = dict(error="TimeoutError", connections=199,
                       flows=[dict(error="TimeoutError", failed_step="eof")])
        with patch.object(churn, "sleep_until"), patch.object(churn, "go_stats", return_value={}), \
                patch.object(churn, "sample", return_value={}), \
                patch.object(churn, "burst", return_value=failure) as wave:
            with self.assertRaisesRegex(AssertionError, "TCP wave 1 failed"):
                churn.measure(report, {}, None, None, None, None, None)
        self.assertTrue(wave.call_args.kwargs["phases"])
        self.assertTrue(report["tcp_phases"])
        self.assertEqual(report["churn_series"], [failure])
        self.assertEqual(report["payload_bytes"], 0)

    def test_trace_failure_preserves_other_connections_and_final_gate(self):
        from collections import Counter
        from threading import Lock
        from types import SimpleNamespace
        origin = SimpleNamespace(port_index={},timings={},receipts_lock=Lock(),completed=Counter(),token='unused')
        def one(target,source,tls,token,key,scheduled,trace):
            if key.endswith('-7'):
                raise TimeoutError("do not record any private details")
            trace.port = 40000 + int(key.split('-')[-1]) % 180
            for stage in churn.PHASES[1:]:
                trace.advance(stage)
            origin.completed[key] += 1
            origin.timings[key] = (trace.began,trace.last)
            return dict(id=key,duration_ms=1,start_lag_ms=1)
        with patch.object(churn,'exchange',side_effect=one), patch.object(churn,'sleep_until'):
            wave = churn.burst(2, churn.time.monotonic(), None, None, origin, phases=True)
        self.assertEqual(wave['error'],'TimeoutError')
        self.assertEqual(wave['connections'],199)
        self.assertEqual(len(wave['flows']),200)
        self.assertNotIn('private details',str(wave))
        self.assertNotIn('40000',str(wave['flows'][0]['tuple_index']))
        self.assertEqual(wave['flows'][0]['tuple_index'],wave['flows'][180]['tuple_index'])
        failed = wave['flows'][7]
        self.assertEqual(failed['failed_step'],'connect')
        self.assertEqual(list(failed['steps_ms']),['connect'])
        self.assertNotIn('tuple_index',failed)
        self.assertEqual(failed['origin_receipts'],0)

    def test_real_exchange_boundaries_with_failed_eof(self):
        from unittest.mock import MagicMock
        key = 'series-1-0'
        target,source,token = ('unused',0),'test-adapter','owned'
        raw, tls, conn, response = [MagicMock() for _ in range(4)]
        raw.getsockname.return_value = (source,50123)
        tls.wrap_socket.return_value.__enter__.return_value = conn
        response.status,response.length = 200,churn.RESPONSE_BYTES
        response.getheader.return_value = token
        response.read.return_value = churn.payload('reply-'+key,churn.RESPONSE_BYTES)
        conn.recv.side_effect = [TimeoutError('sensitive'),b'']
        with patch.object(churn.socket,'create_connection') as connect, patch.object(churn.http.client,'HTTPResponse') as http:
            connect.return_value.__enter__.return_value = raw
            http.return_value.__enter__.return_value = response
            def observed():
                return churn.observed_exchange(target,source,tls,token,key,churn.time.monotonic())
            failed,trace = observed()
            self.assertEqual(failed['failed_step'],'eof')
            self.assertEqual(list(failed['steps_ms']),list(churn.PHASES[:-1]))
            self.assertEqual(trace.port,50123)
            self.assertNotIn('sensitive',str(failed))
            ok,_ = observed()
            self.assertNotIn('error',ok)
            self.assertEqual(list(ok['steps_ms']),list(churn.PHASES))
            self.assertAlmostEqual(sum(ok['steps_ms'].values()),ok['elapsed_ms'])
            connect.assert_called_with(target,timeout=6)

    def test_receipts_distinguish_direction_and_connection(self):
        for size in (churn.REQUEST_BYTES, churn.RESPONSE_BYTES):
            self.assertEqual(len(churn.payload("test",size)),size)
            self.assertNotEqual(churn.payload("test",size),churn.payload("reply-test",size))
            self.assertNotEqual(churn.payload("test",size),churn.payload("other",size))

    def test_stats_reject_missing_heap_and_handle_proto_zero_fields(self):
        with patch.object(xray_churn_stats.subprocess,"check_output",return_value='{"Alloc":"25","Sys":"100","NumGC":4}'):
            stats=churn.go_stats("xray.exe",19086)
            self.assertEqual((stats["alloc"],stats["numgc"],stats["pausetotalns"]),(25,4,0))
        with patch.object(xray_churn_stats.subprocess,"check_output",return_value='{}'):
            with self.assertRaises(AssertionError):
                churn.go_stats("xray.exe",19086)
