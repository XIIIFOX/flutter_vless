from copy import deepcopy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import runtime_soak as soak
import runtime_tcp_churn as churn
import runtime_transport_fixture as fixture
import xray_churn_stats


class ShortConnections(unittest.TestCase):
    def test_comparison_changes_only_freedom_policy_for_each_transport(self):
        protocol = fixture.protocol
        for transport in fixture.TRANSPORTS:
            case = next(c for c in protocol.CASES if c.name == transport)
            with patch.object(protocol, "keys", return_value=("private", "public")):
                peer, client = protocol.peers(None, case, 12344, 0, 12345, {}, "test",
                                               12346 if transport == fixture.VISION else None)
            original = deepcopy((peer, client))
            for seconds in (1, 2):
                expected = deepcopy(peer)
                expected["outbounds"][0]["settings"]["userLevel"] = 1
                expected["policy"] = {"levels": {"1": {"uplinkOnly": seconds}}}
                self.assertEqual(fixture.churn_peer(peer, transport, seconds), expected)
                self.assertEqual((peer, client), original)
                with self.assertRaises(ValueError):
                    fixture.churn_peer(expected, transport, seconds)
            for value in (True, 0, 3, 1., "2"):
                with self.assertRaises(ValueError):
                    fixture.churn_peer(peer, transport, value)
            with self.assertRaises(ValueError):
                fixture.churn_peer(peer, "udp-ipv6", 1)
            peer["outbounds"][0]["settings"]["userLevel"] = 0
            with self.assertRaises(ValueError):
                fixture.churn_peer(peer, transport, 2)

    def test_peer_admission_is_a_dedicated_published_push(self):
        env = dict(GITHUB_ACTIONS="true", GITHUB_EVENT_NAME="push",
                   GITHUB_REF="refs/heads/fr/macos-connected-progress-cpu",
                   RUNNER_ENVIRONMENT="github-hosted", RUNNER_ARCH="X64", RUNNER_OS="Windows",
                   VLESS_FIXTURE_RUNTIME_SOURCE="published", VLESS_FIXTURE_TRANSPORT=fixture.VISION,
                   TCP_CHURN="true", TCP_PEER_EOF_AB="true", TCP_PEER_UPLINK_ONLY_S="1")
        with tempfile.TemporaryDirectory() as name, patch.object(soak, "os", SimpleNamespace(name="nt", environ=env)):
            directory = Path(name)
            args = dict(directory=directory, transport=fixture.VISION, peer_seconds=1, tcp_churn=True,
                        inject_stalls=False, load_minutes=3, transfers_per_second=5,
                        udp_downlink=None, udp_trial=None, sustained=False)
            with self.assertRaises(RuntimeError):
                soak.admit_churn_peer(**args)
            (directory / "fixture-admitted").touch()
            soak.admit_churn_peer(**args)
            for extra in (dict(udp_downlink="udp-ipv6"), dict(udp_trial=True), dict(sustained=True),
                          dict(peer_seconds=2), dict(tcp_churn=False), dict(inject_stalls=True),
                          dict(load_minutes=10), dict(transfers_per_second=4)):
                with self.assertRaises(RuntimeError):
                    soak.admit_churn_peer(**dict(args, **extra))
            for extra in (dict(GITHUB_REF="refs/heads/main"), dict(GITHUB_EVENT_NAME="workflow_dispatch"),
                          dict(VLESS_FIXTURE_RUNTIME_SOURCE="build"), dict(TCP_PEER_EOF_AB="false"),
                          dict(UDP_DOWNLINK="true"), dict(RUNNER_ENVIRONMENT="self-hosted")):
                with patch.dict(env, extra), self.assertRaises(RuntimeError):
                    soak.admit_churn_peer(**args)

    def test_both_arms_have_room_for_34_in_flight_without_changing_cadence(self):
        for seconds, clients in ((None, 24), (1, 40), (2, 40)):
            origin = SimpleNamespace(token="unused", churn_peer_seconds=seconds)
            with patch.object(churn, "sleep_until"), patch.object(churn, "phase_result"), \
                    patch.object(churn, "ThreadPoolExecutor") as executor:
                churn.burst(1, 100., None, None, origin, phases=True, peer_seconds=seconds)
                executor.assert_called_once_with(max_workers=clients)
                attempts = executor.return_value.__enter__.return_value.submit.call_args_list
                self.assertEqual([a.args[-1] for a in attempts], [100. + i/10 for i in range(200)])
                self.assertTrue(all(a.args[0] is churn.observed_exchange for a in attempts))
        with self.assertRaises(ValueError):
            churn.burst(1, 100., None, None, origin, phases=True, peer_seconds=1)
        with self.assertRaises(ValueError):
            churn.burst(1, 100., None, None, origin, peer_seconds=2)

    def test_both_arms_retain_all_waves_and_stats(self):
        for seconds in (1, 2):
            report = dict(payload_bytes=0)
            origin = SimpleNamespace(churn_peer_seconds=seconds)
            counters = [dict(numgc=i, totalalloc=1024*(i+1)) for i in range(22)]
            with patch.object(churn, "sleep_until"), patch.object(churn, "go_stats", side_effect=counters), \
                    patch.object(churn, "sample", side_effect=[{} for _ in counters]), \
                    patch.object(churn, "burst", return_value=dict(connections=200, download_bytes=200*8192)) as wave:
                churn.measure(report, {}, None, None, None, None, origin, peer_seconds=seconds)
            self.assertEqual([call.kwargs for call in wave.call_args_list],
                             [dict(phases=True, peer_seconds=seconds)] * 3)
            self.assertEqual(len(report["churn_samples"]), 22)
            self.assertEqual(report["payload_bytes"], 600*8192)
            self.assertEqual(report["peer_uplink_only_s"], seconds)
            self.assertEqual(report["tcp_peer_control"], dict(
                freedom_user_level=1, clients=40, socket_timeout_s=6, series=3, rate=10, seconds=20,
                origin_hold_ms=320, request_bytes=5120, response_bytes=8192))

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


if __name__ == "__main__":
    unittest.main()
