"""Fixture isolation checks run without Windows APIs or network access."""
import unittest
import ast
import base64
import hashlib
import json
import io
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
from unittest.mock import patch
from unittest.mock import Mock

import runtime_smoke as runtime


def question(name):
    header = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00"
    labels = b"".join(bytes([len(part)]) + part.encode() for part in name.split("."))
    return header + labels + b"\0\0\x01\0\x01"


class RuntimeFixtureTest(unittest.TestCase):
    def test_running_worker_identity_in_a_managed_consumer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            images = {"xray.exe": b"core", "tun2socks.exe": b"helper"}
            hashes = {k: hashlib.sha256(v).hexdigest() for k, v in images.items()}
            children = []
            api = SimpleNamespace(NoSuchProcess=ProcessLookupError,
                                  Process=lambda pid: SimpleNamespace(children=lambda: children))
            for name, body in images.items():
                image = root / ("protected.exe" if name == "xray.exe" else name)
                image.write_bytes(body)
                child = Mock()
                child.name.return_value = name
                child.cmdline.return_value = [name, "run"]
                child.exe.return_value = str(image)
                child.ppid.return_value = 90
                child.is_running.return_value = True
                children.append(child)
            verify = lambda expected: runtime.verify_live_images(api, 90, root, expected)
            self.assertEqual(list(verify(hashes)), list(images))
            proxy = {"xray.exe": hashes["xray.exe"]}
            with self.assertRaisesRegex(AssertionError, "Unexpected"):
                verify(proxy)
            copy = root / "foreign.exe"
            copy.write_bytes(images["tun2socks.exe"])
            children[1].exe.return_value = str(copy)
            with self.assertRaisesRegex(AssertionError, "path"):
                verify(hashes)
            children.pop()
            with self.assertRaisesRegex(AssertionError, "Missing"):
                verify(hashes)
            self.assertEqual(list(verify(proxy)), ["xray.exe"])
            (root / "protected.exe").write_bytes(b"changed")
            with self.assertRaisesRegex(AssertionError, "Foreign"):
                verify(proxy)

    def test_imported_tcp_ports_stay_distinct_until_handoff_even_on_exception(self):
        names = ("inbound", "extra", "secondary", "caller_api")
        with self.assertRaisesRegex(RuntimeError, "profile write"):
            with runtime.fixture_tcp_ports(*names) as roles:
                self.assertEqual(set(roles), set(names))
                self.assertEqual(len(set(roles.values())), len(names))
                self.assertTrue(all(10839 < port < 49152 for port in roles.values()))
                for port in roles.values():
                    with self.assertRaises(OSError), runtime.exclusive_loopback_tcp(port):
                        self.fail("Another socket acquired a reserved profile listener")
                with runtime.fixture_tcp_ports(*names) as other:
                    self.assertTrue(set(roles.values()).isdisjoint(other.values()))
                raise RuntimeError("profile write")
        # A failed profile write and a normal handoff must release all owners.
        with runtime.ExitStack() as stack:
            for port in (*roles.values(), *other.values()):
                stack.enter_context(runtime.exclusive_loopback_tcp(port))

    def test_fixture_port_retries_only_bind_conflicts_and_releases_partial_set(self):
        failures = [OSError(runtime.errno.EACCES, "reserved"), OSError(runtime.errno.EADDRINUSE, "busy")]
        failures[0].winerror = 10013
        fatal = OSError(runtime.errno.EMFILE, "socket capacity")
        handles = []
        for error in (*failures, None, fatal):
            owner = Mock()
            owner.__enter__ = Mock(return_value=owner)
            owner.__exit__ = Mock(return_value=False)
            owner.bind.side_effect = error
            handles.append(owner)
        with patch.object(runtime.socket, "socket", side_effect=handles), \
             patch.object(runtime.socket, "SO_EXCLUSIVEADDRUSE", 123, create=True):
            with self.assertRaises(OSError) as raised, runtime.fixture_tcp_ports("inbound", "caller_api"):
                self.fail("Unexpected socket errors must stop setup")
        self.assertIs(fatal, raised.exception)
        for handle in handles:
            handle.setsockopt.assert_called_once_with(runtime.socket.SOL_SOCKET, 123, 1)
            handle.__exit__.assert_called_once()

    def test_proxy_hands_off_held_ports_only_after_writing_the_profile(self):
        bound = []
        write = Path.write_text

        def watch_write(path, data, *args, **kwargs):
            if path.name == "proxy.json":
                profile = json.loads(data)
                self.assertEqual("127.0.0.1:+10085", profile["Metric\u017f"]["Li\u017ften"])
                bound.extend(entry["port"] for entry in profile["inbounds"])
                self.assertEqual(2, len(set(bound)))
                for port in bound:
                    with self.assertRaises(OSError), runtime.exclusive_loopback_tcp(port):
                        self.fail("Profile was written after releasing the port")
            return write(path, data, *args, **kwargs)

        def launch(command, **kwargs):
            self.assertEqual("run-proxy", command[1])
            self.assertEqual(bound, [i["port"] for i in json.loads(Path(command[2]).read_text())["inbounds"]])
            with runtime.ExitStack() as owners:
                for port in bound:
                    owners.enter_context(runtime.exclusive_loopback_tcp(port))
            raise RuntimeError("inert launch")

        def server(*args):
            return SimpleNamespace(server_address=("127.0.0.1", 19001), serve_forever=Mock(),
                                   shutdown=Mock(), server_close=Mock())
        with tempfile.TemporaryDirectory() as temp, patch.dict(runtime.PORTS), \
             patch.object(runtime, "PROBE", None), patch.object(runtime, "REAL_DNS", False), \
             patch.object(runtime.sys, "argv", ["runtime_smoke.py", "--directory", temp]), \
             patch.object(runtime, "DirectOrigin", server), patch.object(runtime, "Server", server), \
             patch.object(runtime.threading, "Thread"), patch.object(Path, "write_text", watch_write), \
             patch.object(runtime.subprocess, "Popen", side_effect=launch) as child:
            with self.assertRaisesRegex(RuntimeError, "inert launch"):
                runtime.main()
            child.assert_called_once()
            self.assertEqual(2, len(bound))

    def test_startup_diagnostics_require_confirmed_xray_exit_and_hide_log_text(self):
        event = "[vpn] Authenticated Xray listener unavailable, process code="
        probe, log = Mock(), Mock()
        for status, marker in ((None, "4294967295"), (0, "4294967295"), (3, "259"),
                               (3, "0"), (3, "4294967296"), (3, "unknown")):
            with self.subTest(status=status, marker=marker), patch.object(runtime, "exclusive_loopback_tcp") as bind:
                probe.poll.return_value = status
                log.read_text.return_value = "START_RETURN=0\n" + event + marker
                results = []
                runtime.record_start_failure(probe, log, "vpn", {"metrics": 10807}, results)
                self.assertEqual([], results)
                bind.assert_not_called()
        results = []
        probe.poll.return_value = 3
        log.read_text.return_value = "sensitive fixture detail\nSTART_RETURN=0\n" + event + "4294967295\n"
        busy = OSError(runtime.errno.EACCES, "sensitive socket detail")
        busy.winerror = 10048
        ports = {"inbound": 24204, "caller_api": 24205, "metrics": 10086}
        with patch.object(runtime, "exclusive_loopback_tcp") as bind:
            bind.side_effect = [runtime.ExitStack(), busy, runtime.ExitStack()]
            runtime.record_start_failure(probe, log, "vpn-reverse", ports, results)
        self.assertEqual([call.args[0] for call in bind.call_args_list], list(ports.values()))
        self.assertEqual([dict(mode="vpn-reverse", check="Xray startup failed", passed=False,
                               probe_exit=3, xray_exit=4294967295,
                               tcp_rebind_after_exit=dict(inbound=0, caller_api=10048, metrics=0))], results)

    def test_socks_datagram_pair_keeps_both_protocols_at_one_endpoint(self):
        tcp, udp = runtime.socks_datagram_pair("127.0.0.1", runtime.IPv6PayloadDatagram)
        with tcp, udp:
            self.assertGreater(tcp.server_address[1], 0)
            self.assertEqual(tcp.socket.getsockname(), udp.socket.getsockname())
            self.assertFalse(tcp.allow_reuse_address)

    def test_socks_datagram_pair_retries_reserved_udp_port_and_closes_both_sockets(self):
        failure = PermissionError(runtime.errno.EACCES, "reserved fixture port")
        failure.winerror = 10013
        tcp_attempts, rejected_udp = [], []
        tcp_bind = runtime.Server.server_bind
        udp_bind = runtime.DatagramServer.server_bind

        def bind_tcp(server):
            tcp_attempts.append((server.server_address[1], server.socket))
            tcp_bind(server)

        def bind_udp(server):
            if tcp_attempts[-1][0] == 0:
                rejected_udp.append(server.socket)
                raise failure
            udp_bind(server)

        with patch.object(runtime.Server, "server_bind", bind_tcp), patch.object(runtime.DatagramServer, "server_bind", bind_udp):
            tcp, udp = runtime.socks_datagram_pair("127.0.0.1", runtime.FakeDnsPayloadDatagram)
            with tcp, udp:
                self.assertEqual(len(rejected_udp), 8)
                self.assertTrue(all(sock.fileno() == -1 for sock in rejected_udp))
                self.assertTrue(all(sock.fileno() == -1 for _, sock in tcp_attempts[:-1]))
                self.assertEqual(tcp.server_address[1], tcp_attempts[-1][0])
                self.assertGreater(tcp.server_address[1], 0)
                self.assertEqual(tcp.server_address, udp.server_address)

    def test_socks_outbounds_are_flat_even_when_an_imported_fixture_has_servers(self):
        address = "192.0.2.10"
        peers = [24007, 24008]
        for reverse in (False, True):
            ordinary = runtime.config(reverse, direct_address=address)
            self.assertEqual({"address": address, "port": runtime.PORTS["proxy"]},
                             ordinary["outbounds"][0]["settings"])
        for rr in (False, True):
            profile = runtime.profile_balancer_config(address, 15353, peers, round_robin=rr)
            self.assertEqual([{"address": address, "port": port} for port in peers],
                             [node["settings"] for node in profile["outbounds"][:2]])

    def test_typed_profile_fixture_preserves_a_catch_all_after_scoped_controls(self):
        profile = runtime.profile_balancer_config("192.0.2.10", 15353, [24007, 24008])
        rules = profile["routing"]["rules"]
        group = profile["routing"]["balancers"][0]
        self.assertEqual({"type": "field", "network": "tcp,udp", "balancerTag": group["tag"]}, rules[-1])
        self.assertEqual(["full:" + runtime.PROFILE_DIRECT_HOST], rules[0]["domain"])
        self.assertEqual({"type": "field", "inboundTag": ["group-dns"], "network": "tcp", "port": "53",
                          "ip": [runtime.PROFILE_DNS_ENDPOINT + "/32"], "balancerTag": group["tag"]}, rules[1])
        self.assertEqual(["runner-dns"], rules[2]["inboundTag"])
        for cidr in rules[3]["ip"]:
            self.assertNotIn(runtime.ipaddress.ip_address(runtime.PROFILE_TUN_TARGET), runtime.ipaddress.ip_network(cidr))
        self.assertEqual(group["selector"], profile["observatory"]["subjectSelector"])
        self.assertEqual(group["selector"], [node["tag"] for node in profile["outbounds"][:2]])
        self.assertEqual(["blackhole"], [node["protocol"] for node in profile["outbounds"] if node["tag"] == group["fallbackTag"]])
        self.assertTrue(profile["dns"]["disableCache"])
        self.assertTrue(profile["dns"]["disableFallbackIfMatch"])
        self.assertTrue(profile["dns"]["servers"][0]["skipFallback"])

    def test_typed_profile_dns_preserves_question_and_distinguishes_node_and_type(self):
        for qtype, family, base in ((1, runtime.socket.AF_INET, "198.51.100."),
                                    (28, runtime.socket.AF_INET6, "2001:db8:85::")):
            query = question("fresh." + runtime.PROFILE_DNS_DOMAIN)[:-4] + runtime.struct.pack("!HH", qtype, 1)
            for node in (7, 8):
                with self.subTest(qtype=qtype, node=node):
                    answer, observed = runtime.profile_dns_answer(query, node)
                    self.assertEqual(query[12:], observed)
                    self.assertEqual(query[:2], answer[:2])
                    self.assertEqual(query[12:], answer[12:len(query)])
                    self.assertTrue(answer.endswith(runtime.socket.inet_pton(family, base + str(node))))
        for bad in (question("unselected.invalid"), query[:-4] + b"\0\x0f\0\x01",
                    query[:-1] + b"\x02"):
            with self.assertRaises(ValueError):
                runtime.profile_dns_answer(bad, 7)

    def test_round_robin_fixture_preserves_routes_and_direct_domains_without_observatory(self):
        arguments = ("192.0.2.10", 15353, [24007, 24008])
        reference = runtime.profile_balancer_config(*arguments)
        diagnostics = runtime.profile_balancer_config(*arguments, round_robin=True)
        self.assertNotIn("observatory", diagnostics)
        group = diagnostics["routing"]["balancers"][0]
        self.assertNotIn("fallbackTag", group)
        self.assertEqual(group["strategy"], {"type": "roundRobin"})
        self.assertEqual(diagnostics["routing"]["rules"], reference["routing"]["rules"])
        self.assertEqual(diagnostics["outbounds"], reference["outbounds"])

    def test_native_timing_requires_one_bounded_measurement(self):
        self.assertEqual(runtime.profile_timing("STOP_ELAPSED_MS=120\n", "STOP", 200), 120)
        for log in ("", "STOP_ELAPSED_MS=200\n", "STOP_ELAPSED_MS=100\nSTOP_ELAPSED_MS=110\n"):
            with self.subTest(log=log), self.assertRaises(AssertionError):
                runtime.profile_timing(log, "STOP", 200)

    def test_vpn_https_timing_requires_one_ordered_native_clock(self):
        start = "VPN_HTTPS_START_QPC=10000,14003,2000\n"
        stop = "VPN_HTTPS_STOP_QPC=25804,27015\n"
        self.assertEqual(runtime.vpn_https_timing(start + stop, 16007), dict(
            start_to_ready_ms=2001, start_to_first_verified_https_ms=3003,
            ready_to_first_verified_https_ms=1002, start_to_stop_called_ms=7902,
            stop_ms=605, start_to_stopped_ms=8507))
        for bad_log, https_tick in (("START_ELAPSED_MS=2001\nSTOP_ELAPSED_MS=605\n", 16007),
                                    (start, 16007), (start + stop + start, 16007),
                                    (start + stop + stop, 16007), (start + stop, 14002),
                                    (start + stop, 25805), (start.replace(",2000", ",0") + stop, 16007),
                                    (start + stop.replace("27015", "25000"), 16007)):
            with self.subTest(log=bad_log, https_tick=https_tick), self.assertRaises(AssertionError):
                runtime.vpn_https_timing(bad_log, https_tick)

    def test_balancer_snapshot_admits_only_two_numeric_rows(self):
        state = Mock()
        for rows in ("", "3,1,2\n4,1,1"):
            state.read_text.return_value = json.dumps(dict(running=True, protecting=True, balancer_selections=rows))
            runtime.await_profile_selections(state, rows)
        for rows in ("1,1,proxy.example", "1,1,1\n2,1,2\n3,1,1", "1,2,1", 101):
            state.read_text.return_value = json.dumps(dict(running=True, protecting=True, balancer_selections=rows))
            with self.subTest(rows=rows), self.assertRaisesRegex(AssertionError, "Invalid private balancer snapshot"):
                runtime.await_profile_selections(state, "")

    def test_typed_profile_runner_scope_skips_external_https_control(self):
        args = ["runtime_smoke.py", "--directory", "unused", "--vpn", "--typed-profile-only"]
        def run_profile(*_):
            self.assertFalse(runtime.REAL_DNS)
        with patch.object(runtime, "os", SimpleNamespace(name="nt", environ={"GITHUB_ACTIONS": "true"})), \
                patch.object(runtime.sys, "argv", args), patch.object(runtime, "PROBE", None), \
                patch.object(runtime, "REAL_DNS", True), \
                patch.object(runtime, "profile_balancer_only", side_effect=run_profile) as profile, \
                patch.object(runtime, "external_http") as external:
            runtime.main()
            profile.assert_called_once()
            external.assert_not_called()
        with patch.object(runtime, "os", SimpleNamespace(name="nt", environ={})), \
                patch.object(runtime.sys, "argv", args), patch.object(runtime, "profile_balancer_only") as profile:
            with self.assertRaisesRegex(SystemExit, "disposable GitHub Windows runner"):
                runtime.main()
            profile.assert_not_called()

    @staticmethod
    def core_process(pid=77, parent=70, mode='"run" "-config"', image=None):
        executable = image or (r"C:\Windows\Temp\flutter-vless-protected-" + "a" * 64 + r"\xray.exe")
        config = executable.rsplit("\\", 1)[0] + r"\private config.json"
        return dict(ProcessId=pid, ParentProcessId=parent, ExecutablePath=executable,
                    CommandLine=f'"{executable}" {mode} "{config}"')

    def test_numeric_ipv6_profile_uses_flat_socks_authentication(self):
        specs = [("wrong_address", "fd00:85:2::3", 18443, 6), ("wrong_port", "fd00:85:2::2", 18444, 6),
                 ("udp", "fd00:85:2::2", 18443, 17)]
        profile = runtime.numeric_ipv6_profile(specs)
        proxy = profile["outbounds"][0]
        self.assertEqual("socks", proxy["protocol"])
        self.assertEqual({"address": "fd00:85:2::2", "port": 18443,
                          "user": "scope-user", "pass": "scope-password"}, proxy["settings"])
        self.assertEqual("fixture-block", profile["routing"]["rules"][-1]["outboundTag"])

    def test_numeric_ipv6_core_identity_selects_run_worker_beside_same_image_api(self):
        main = self.core_process()
        api = self.core_process(pid=78, mode='"api" "statsquery"')
        api["CommandLine"] = f'"{api["ExecutablePath"]}" "api" "statsquery" "-server=127.0.0.1:10086"'
        selected = runtime.numeric_ipv6_core_identity([api, main], 70)
        self.assertEqual(dict(ProcessId=77, ExecutablePath=main["ExecutablePath"]), selected)
        self.assertNotIn("CommandLine", selected)
        self.assertNotIn("private config", json.dumps(selected))

    def test_numeric_ipv6_core_identity_refuses_missing_duplicate_or_foreign_worker(self):
        main = self.core_process()
        for rows in ([], [self.core_process(mode='"api" "statsquery"')],
                     [main, self.core_process(pid=79)], [self.core_process(parent=71)],
                     [self.core_process(pid=True)], [self.core_process(mode='"run" "-test"')],
                     [self.core_process(mode='"native-routing" "run"')]):
            with self.subTest(rows=rows), self.assertRaisesRegex(AssertionError, "Core run worker identity"):
                runtime.numeric_ipv6_core_identity(rows, 70)
        with self.assertRaises(AssertionError): runtime.numeric_ipv6_core_identity([main], True)

    def test_numeric_ipv6_core_identity_requires_exact_quoted_native_launch_grammar(self):
        main = self.core_process(image=r"C:\Windows\Temp\Vless Space Ω\xray.exe")
        # Executable path casing/separators may differ in CIM metadata.
        command = main["CommandLine"]
        accepted = dict(main, ExecutablePath=main["ExecutablePath"].upper().replace("\\", "/"))
        self.assertEqual(77, runtime.numeric_ipv6_core_identity([accepted], 70)["ProcessId"])
        for bad in (command.replace('"run"', 'run'), command.replace('"-config"', '"-test"'),
                    command + ' "extra"', command.replace('private config.json"', 'private config.json'),
                    command.replace('"run"', '"run" "-test"'),
                    command.replace('xray.exe"', 'other.exe"', 1),
                    command.replace('private config.json', 'private\nconfig.json')):
            with self.subTest(command=bad), self.assertRaisesRegex(AssertionError, "Core run worker identity"):
                runtime.numeric_ipv6_core_identity([dict(main, CommandLine=bad)], 70)

    @staticmethod
    def security_xml(record="101", fields=None, kind="5157"):
        values = dict(ProcessID="0x4d", SourcePort="050001", FilterRTID="0x384",
                      DestAddress="fd00:85:2::3", DestPort="18443", Protocol="6")
        if fields is not None: values.update(fields)
        data = "".join(f'<Data Name="{key}">{value}</Data>' for key, value in values.items())
        return (f'<Events><Event xmlns="http://schemas.microsoft.com/win/2004/08/events/event">'
                f'<System><EventID>{kind}</EventID><EventRecordID>{record}</EventRecordID></System>'
                f'<EventData>{data}</EventData></Event></Events>')

    def test_numeric_ipv6_security_xml_preserves_exact_kernel_identity(self):
        xml = self.security_xml()
        for data in (xml.encode(), xml.encode("utf-16le"), b"\xff\xfe" + xml.encode("utf-16le")):
            with self.subTest(encoding=data[:2]):
                self.assertEqual([dict(RecordId=101)], runtime.numeric_ipv6_security_records(data))
                rows = runtime.numeric_ipv6_security_records(data, True)
                self.assertTrue(runtime.numeric_ipv6_refusal(rows[0], ("wrong_address", "fd00:85:2::3", 18443, 6), 77, {900}, 100))
                self.assertFalse(runtime.numeric_ipv6_refusal(rows[0], ("wrong_address", "fd00:85:2::3", 18443, 6), 77, {900}, 101))
                self.assertEqual(50001, rows[0]["SourcePort"])
        self.assertEqual([], runtime.numeric_ipv6_security_records(b"<Events/>", True))

    def test_numeric_ipv6_security_xml_rejects_ambiguous_or_invalid_evidence(self):
        xml = self.security_xml()
        malformed = [xml.replace("Events", "Other"), xml.replace("<EventRecordID>101</EventRecordID>", ""),
            xml.replace("</System>", "<EventRecordID>102</EventRecordID></System>"),
            xml.replace("</EventData>", '<Data Name="ProcessID">77</Data></EventData>'),
            xml.replace("</Events>", xml[8:]), xml.replace("http://schemas", "https://schemas"),
            '<!DOCTYPE Events [<!ENTITY value "101">]>' + xml,
            self.security_xml(kind="5156"), self.security_xml(record="0"), self.security_xml(record=str(2 ** 64)),
            self.security_xml(fields={"ProcessID": "-77"}), self.security_xml(fields={"SourcePort": "x"}),
            self.security_xml(fields={"DestAddress": ""})]
        for value in malformed:
            for data in (value.encode(), b"\xff\xfe" + value.encode("utf-16le")):
                with self.subTest(value=value[:60], encoding=data[:2]), self.assertRaises((AssertionError, runtime.ElementTree.ParseError)):
                    runtime.numeric_ipv6_security_records(data, True)
        with self.assertRaises(AssertionError): runtime.numeric_ipv6_security_records(b"<Events/>")
        with self.assertRaises(AssertionError): runtime.numeric_ipv6_security_records(b"x" * (2 * 1024 * 1024 + 1), True)

    def test_numeric_ipv6_native_security_query_keeps_fixed_channel_and_freshness(self):
        calls = []
        def native_query(command, **kwargs):
            calls.append((command, kwargs))
            kwargs["stdout"].write(self.security_xml().encode())
        with patch.dict(runtime.os.environ, {"SystemRoot": "C:/Windows"}), patch.object(runtime.subprocess, "run", side_effect=native_query):
            self.assertEqual(101, runtime.numeric_ipv6_security_events(2)[0]["RecordId"])
            self.assertEqual(77, runtime.numeric_ipv6_security_events(1, 100)[0]["ProcessID"])
            with self.assertRaises(AssertionError): runtime.numeric_ipv6_security_events(1, True)
        self.assertEqual(2, len(calls))
        self.assertEqual(["qe", "Security", "/rd:true", "/f:xml", "/e:Events", "/uni:true", "/c:1"], calls[0][0][1:])
        self.assertEqual(["/c:256", "/q:*[System[EventID=5157 and EventRecordID>100]]"], calls[1][0][-2:])
        self.assertEqual(1, calls[1][1]["timeout"])
        self.assertTrue(calls[1][1]["check"])
        self.assertNotIn("shell", calls[1][1])
        with patch.dict(runtime.os.environ, {"SystemRoot": "C:/Windows"}), patch.object(runtime.subprocess, "run"):
            self.assertEqual([], runtime.numeric_ipv6_security_events(1, 100))
            with self.assertRaises(AssertionError): runtime.numeric_ipv6_security_events(1)

    def test_numeric_ipv6_raw_observer_distinguishes_tuple_source_port_and_epoch(self):
        # The positive Core connection must never satisfy wrong-image absence,
        # and pre-policy observer controls must not count as protected packets.
        text = "IPV6_SCOPE_PACKET=6,2,18443,50001,2\nIPV6_SCOPE_PACKET=6,2,18443,50002,2\nIPV6_SCOPE_PACKET=17,2,18443,50003,0\n"
        rows = runtime.numeric_ipv6_packets(text)
        spec = ("wrong_image", "fd00:85:2::2", 18443, 6)
        positive = runtime.numeric_ipv6_observation(rows, spec, 50001, 100, 0)
        self.assertEqual(1, positive["syn_packets"])
        protected = runtime.numeric_ipv6_observation(rows, spec, 50004, 100, 1)
        self.assertEqual(0, protected["syn_packets"])
        self.assertEqual(0, protected["udp_packets"])
        self.assertEqual(0, runtime.numeric_ipv6_observation(rows, spec, 50001, 100, 1)["syn_packets"])
        self.assertEqual(0, runtime.numeric_ipv6_observation(rows, ("wrong_address", "fd00:85:2::3", 18443, 6), 50002, 100, 0)["syn_packets"])
        udp = runtime.numeric_ipv6_observation(rows, ("udp", "fd00:85:2::2", 18443, 17), 50003, 200, 0)
        self.assertEqual(1, udp["udp_packets"])
        self.assertEqual(0, udp["syn_packets"])

    def test_numeric_ipv6_observer_rejects_malformed_control_metadata(self):
        for record in ("6,2,18443,1", "6,2,18443,0,2", "6,2,18443,65536,2",
                       "6,2,18443,2,256", "1,2,18443,2,2", "6,4,18443,2,2",
                       "6,2,18445,2,2", "6,2,18443,not-a-port,2"):
            with self.subTest(record=record), self.assertRaises((AssertionError, ValueError)):
                runtime.numeric_ipv6_packets("IPV6_SCOPE_PACKET=" + record + "\n")

    def test_numeric_ipv6_refusal_requires_new_owned_exact_event(self):
        spec = ("wrong_address", "fd00:85:2::3", 18443, 6)
        event = dict(ProcessID=77, remote=spec[1], port=spec[2], protocol=spec[3],
                     RecordId=101, SourcePort=50001, FilterRTID=900)
        self.assertTrue(runtime.numeric_ipv6_refusal(event, spec, 77, {900}, 100))
        for key, value in (("RecordId", 100), ("RecordId", 99), ("ProcessID", 78),
                           ("remote", "fd00:85:2::2"), ("port", 18444), ("protocol", 17),
                           ("SourcePort", 0), ("FilterRTID", 901)):
            with self.subTest(key=key, value=value):
                changed = dict(event); changed[key] = value
                self.assertFalse(runtime.numeric_ipv6_refusal(changed, spec, 77, {900}, 100))


    def test_fakedns_socks_delivers_opaque_bytes_only_after_exact_domain_observation(self):
        name = b"fakedns-payload.invalid"
        payload = b"fakedns-payload-tcp-" + b"a" * 32
        incoming = io.BytesIO(b"\x05\x01\x00\x05\x01\x00\x03" + bytes([len(name)]) + name +
                              (45679).to_bytes(2, "big") + payload)
        client = Mock()
        client.recv.side_effect = incoming.read
        state = Mock()
        state.accept.return_value = b"accepted-" + payload
        runtime.Socks(client, ("192.0.2.11", 50000), SimpleNamespace(fake_dns_payload=state))
        state.accept.assert_called_once_with("tcp", 3, name, 45679, payload)
        self.assertEqual(b"accepted-" + payload, client.sendall.call_args_list[-1].args[0])

    def test_actual_main_appends_separate_fakedns_gate_without_replacing_old_gates(self):
        tree = ast.parse(Path(runtime.__file__).read_text())
        main = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "main")
        calls = [node.func.id for node in ast.walk(main) if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)]
        self.assertEqual(1, calls.count("fakedns_gate"))
        self.assertEqual(1, calls.count("native_routing_gate"))
        self.assertEqual(1, calls.count("direct_only_gate"))

    def test_fakedns_state_requires_exact_domain_live_udp_association_and_one_shot_bytes(self):
        for defect in (None, "kind", "domain", "port", "payload", "unassociated"):
            with self.subTest(defect=defect):
                state = runtime.FakeDnsPayloadState()
                control = Mock()
                for cycle in range(2):
                    for transport in ("tcp", "udp"):
                        payload = state.arm(transport)
                        if transport == "udp" and defect != "unassociated": state.control_open(control, "192.0.2.11")
                        kind, domain, port, body = 3, runtime.FAKEDNS_NAME.encode(), runtime.FAKEDNS_PORT, payload
                        if defect == "kind": kind = 1
                        if defect == "domain": domain = b"other.invalid"
                        if defect == "port": port += 1
                        if defect == "payload": body += b"extra"
                        reply = state.accept(transport, kind, domain, port, body, "192.0.2.11")
                        if defect is None or defect == "unassociated" and transport == "tcp":
                            self.assertEqual(b"accepted-" + payload, reply)
                        else: self.assertIsNone(reply)
                        state.control_close(control)
                    if defect is not None: break
                state.require_drained()
                if defect is None:
                    state.require_clean()
                    self.assertIsNone(state.accept("tcp", 3, domain, port, payload))
                with self.assertRaises(AssertionError): state.require_clean()

    def test_fakedns_datagram_requires_domain_header_and_live_owned_control(self):
        for defect in (None, "frag", "kind", "truncated", "source", "domain"):
            with self.subTest(defect=defect):
                state = runtime.FakeDnsPayloadState(); control = Mock(); relay = Mock()
                state.control_open(control, "192.0.2.11")
                payload = state.arm("udp"); name = runtime.FAKEDNS_NAME.encode()
                header = b"\0\0\0\x03" + bytes([len(name)]) + name + runtime.FAKEDNS_PORT.to_bytes(2, "big")
                packet = header + payload
                if defect == "frag": packet = packet[:2] + b"\1" + packet[3:]
                if defect == "kind": packet = packet[:3] + b"\1" + packet[4:]
                if defect == "truncated": packet = packet[:6]
                if defect == "domain": packet = packet[:5] + b"x" + packet[6:]
                peer = ("192.0.2.12" if defect == "source" else "192.0.2.11", 50000)
                runtime.FakeDnsPayloadDatagram((packet, relay), peer, SimpleNamespace(fake_dns_payload=state))
                if defect is None:
                    relay.sendto.assert_called_once_with(header + b"accepted-" + payload, peer)
                    state.require_observed("udp", payload)
                else:
                    relay.sendto.assert_not_called()
                    with self.assertRaises(AssertionError): state.require_observed("udp", payload)
                state.control_close(control)

    def test_fakedns_dns_requires_exact_a_reply_default_pool_and_tun_source(self):
        for tcp in (False, True):
            for defect in (None, "source", "id", "empty", "outside", "question", "oversize"):
                with self.subTest(tcp=tcp, defect=defect):
                    client = Mock(); client.__enter__ = Mock(return_value=client); client.__exit__ = Mock(return_value=False)
                    client.getsockname.return_value = ("192.0.2.11" if defect == "source" else "10.0.85.2", 50000)
                    stream = None
                    def send(data):
                        nonlocal stream
                        query = data[2:] if tcp else data
                        response = query[:2] + b"\x81\x80\0\1\0\1\0\0\0\0" + query[12:] + \
                            b"\xc0\x0c\0\1\0\1\0\0\0\1\0\4\xc6\x12\0\7"
                        if defect == "id": response = b"xx" + response[2:]
                        if defect == "empty": response = response[:6] + b"\0\0" + response[8:]
                        if defect == "outside": response = response[:-4] + b"\xc0\0\2\7"
                        if defect == "question": response = response[:13] + b"x" + response[14:]
                        stream = io.BytesIO(((5000 if defect == "oversize" else len(response)).to_bytes(2, "big") if tcp else b"") + response)
                    client.sendall.side_effect = send; client.recv.side_effect = lambda count: stream.read(count)
                    with patch.object(runtime.socket, "socket", return_value=client):
                        if defect is None or defect == "oversize" and not tcp:
                            self.assertEqual("198.18.0.7", runtime.fakedns_query(tcp))
                        else:
                            with self.assertRaises(AssertionError): runtime.fakedns_query(tcp)
                    client.connect.assert_called_once_with(("10.0.85.53", 53))

    def test_fakedns_payload_targets_returned_ip_and_requires_independent_domain_observation(self):
        for udp in (False, True):
            for defect in (None, "source", "reply", "unobserved"):
                with self.subTest(udp=udp, defect=defect):
                    state = runtime.FakeDnsPayloadState(); client = Mock()
                    client.__enter__ = Mock(return_value=client); client.__exit__ = Mock(return_value=False)
                    client.getsockname.return_value = ("192.0.2.11" if defect == "source" else "10.0.85.2", 50000)
                    control = Mock(); state.control_open(control, "192.0.2.11")
                    response = None
                    def send(payload):
                        nonlocal response
                        transport = "udp" if udp else "tcp"
                        if defect != "unobserved": state.accept(transport, 3, runtime.FAKEDNS_NAME.encode(), runtime.FAKEDNS_PORT, payload, "192.0.2.11")
                        response = io.BytesIO((b"wrong" if defect == "reply" else b"accepted-" + payload))
                    client.sendall.side_effect = send; client.recv.side_effect = lambda count: response.read(count)
                    with patch.object(runtime.socket, "socket", return_value=client):
                        if defect is None: runtime.fakedns_payload_request(state, "198.19.0.8", udp)
                        else:
                            with self.assertRaises((AssertionError, EOFError)): runtime.fakedns_payload_request(state, "198.19.0.8", udp)
                    client.connect.assert_called_once_with(("198.19.0.8", runtime.FAKEDNS_PORT))
                    state.control_close(control)

    def test_fakedns_profile_uses_implicit_pool_domain_route_and_separate_numeric_proxy(self):
        profile = runtime.fakedns_config("192.0.2.10", 19422, 15353)
        self.assertNotIn("fakeDns", profile)
        self.assertEqual("UseIPv4", profile["dns"]["queryStrategy"])
        self.assertEqual({"address": "fakedns", "domains": ["full:" + runtime.FAKEDNS_NAME], "skipFallback": True}, profile["dns"]["servers"][0])
        self.assertEqual("tcp://192.0.2.10:15353", profile["dns"]["servers"][1])
        self.assertEqual({"address": "192.0.2.10", "port": 19422}, profile["outbounds"][1]["settings"])
        self.assertEqual(["full:" + runtime.FAKEDNS_NAME], profile["routing"]["rules"][0]["domain"])
        self.assertEqual({"enabled": True, "routeOnly": False, "destOverride": ["tls"]}, profile["inbounds"][0]["sniffing"])

    def test_fakedns_close_revokes_only_owned_controls_before_final_join(self):
        state = runtime.FakeDnsPayloadState(); control = Mock(); foreign = Mock()
        state.control_open(control, "192.0.2.11")
        control.shutdown.side_effect = lambda how: state.control_close(control)
        state.close(); state.require_drained()
        control.shutdown.assert_called_once_with(runtime.socket.SHUT_RDWR); control.close.assert_called_once()
        foreign.close.assert_not_called()
        self.assertFalse(state.control_open(foreign, "192.0.2.12"))

    def test_fakedns_gate_proves_two_fresh_sessions_both_payloads_and_strict_stop(self):
        for defect in (None, "mapping", "probe", "exit", "cleanup"):
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary); children = []
                def launch(command, **kwargs):
                    child = Mock(pid=600 + len(children)); child.poll.return_value = None
                    def wait(timeout):
                        child.poll.return_value = 0
                        return 9 if defect == "exit" and command[1] == "run-vpn" else 0
                    child.wait.side_effect = wait; children.append(child)
                    if command[1] == "run-vpn": kwargs["stdout"].write("START_RETURN=1\n"); kwargs["stdout"].flush()
                    return child
                state = Mock()
                with patch.object(runtime.subprocess, "Popen", side_effect=launch), \
                     patch.object(runtime.subprocess, "check_output", return_value=json.dumps({"Routes": 1 if defect == "cleanup" else 0, "IPv6Addresses": 0})), \
                     patch.object(runtime, "native", return_value="0") as native, \
                     patch.object(runtime, "fakedns_query", side_effect=["198.18.0.7", "198.18.0.8"] if defect == "mapping" else None,
                                  return_value="198.18.0.7") as dns, \
                     patch.object(runtime, "fakedns_payload_request", return_value="opaque bytes") as payload, \
                     patch.object(runtime, "await_state", return_value={"protecting": defect != "probe"}), \
                     patch.object(runtime.time, "sleep"), patch("builtins.print") as printed:
                    rows = []
                    args = (directory / "runtime_probe.exe", directory, "192.0.2.10", 19422, 15353, state, rows)
                    if defect is None:
                        self.assertEqual(2, runtime.fakedns_gate(*args))
                        self.assertEqual(8, len(rows)); self.assertTrue(all(row["passed"] for row in rows))
                        self.assertEqual([False, True] * 2, [call.args[0] for call in dns.call_args_list])
                        self.assertEqual([False, True] * 2, [call.args[2] for call in payload.call_args_list])
                        self.assertTrue(all(call.args[:2] == (state, "198.18.0.7") for call in payload.call_args_list))
                        self.assertEqual(2, state.require_drained.call_count)
                        for cycle in range(2):
                            self.assertEqual(runtime.fakedns_config("192.0.2.10", 19422, 15353), json.loads((directory / f"vpn-fakedns-{cycle}.json").read_text()))
                    else:
                        with self.assertRaises(AssertionError): runtime.fakedns_gate(*args)
                    printed.assert_not_called()  # Only main may qualify after every joined drain.
                    self.assertEqual(4 if defect is None else 2, len(children))
                    for child in children: child.wait.assert_called(); child.kill.assert_not_called()
                    self.assertTrue(any(call.args[1] == "release-protection" for call in native.call_args_list))

    def test_fakedns_gate_preserves_primary_error_and_reaps_forced_owned_children(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary); children = []; primary = RuntimeError("synthetic opaque failure")
            def launch(command, **kwargs):
                child = Mock(pid=700 + len(children)); child.poll.return_value = None
                child.wait.side_effect = [subprocess.TimeoutExpired(command, 1), 0]
                children.append(child)
                if command[1] == "run-vpn": kwargs["stdout"].write("START_RETURN=1\n"); kwargs["stdout"].flush()
                return child
            with patch.object(runtime.subprocess, "Popen", side_effect=launch), \
                 patch.object(runtime, "fakedns_query", return_value="198.18.0.7"), \
                 patch.object(runtime, "fakedns_payload_request", side_effect=primary), \
                 patch.object(runtime, "native", side_effect=OSError("synthetic cleanup failure")), \
                 patch.object(runtime.time, "sleep"), patch("builtins.print") as printed:
                with self.assertRaises(RuntimeError) as caught:
                    runtime.fakedns_gate(directory / "runtime_probe.exe", directory, "192.0.2.10", 19422, 15353, Mock(), [])
                self.assertIs(primary, caught.exception); printed.assert_not_called()
            self.assertEqual(2, len(children))
            for child in children:
                child.kill.assert_called_once()
                self.assertEqual(2, child.wait.call_count)

    @staticmethod
    def traffic_state(**changes):
        state = dict(running=True, protecting=True, tick=1, upload=37, download=61,
                     upload_available=True, download_available=True)
        state.update(changes)
        return state

    def test_traffic_state_reader_is_bounded_typed_and_discards_unknown_fields(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            expected = self.traffic_state()
            path.write_text(json.dumps(dict(expected, secret="STATE_CANARY")))
            self.assertEqual(expected, runtime.read_traffic_state(path))
            for invalid in ("{" + " " * 4096, "[]", "not JSON"):
                path.write_text(invalid)
                self.assertIsNone(runtime.read_traffic_state(path))
            for field, value in (("running", 1), ("protecting", "true"), ("tick", True),
                                 ("tick", 0), ("upload", True), ("upload", -1),
                                 ("download", 9223372036854775808), ("upload_available", 1)):
                path.write_text(json.dumps(self.traffic_state(**{field: value})))
                self.assertIsNone(runtime.read_traffic_state(path), field)
            path.unlink()
            self.assertIsNone(runtime.read_traffic_state(path))

    def test_traffic_counter_gate_waits_for_fresh_increase_in_both_directions(self):
        before = self.traffic_state()
        samples = iter([before, self.traffic_state(tick=2),
                        self.traffic_state(tick=3, upload=38, download_available=False),
                        self.traffic_state(tick=4, upload=38, download=62)])
        clock = [0.0]
        def sleep(delay): clock[0] += delay
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(runtime, "read_traffic_state", side_effect=lambda path: next(samples)), \
             patch.object(runtime.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(runtime.time, "sleep", side_effect=sleep):
            result = runtime.await_traffic_counters(Path(temporary) / "state.json", before, True, True)
        self.assertEqual(4, result["tick"])
        self.assertGreater(result["upload"], before["upload"])
        self.assertGreater(result["download"], before["download"])

    def test_traffic_counter_gate_failure_is_fresh_bounded_and_redacted(self):
        before = self.traffic_state()
        for defect in (dict(tick=1, upload=38, download=62), dict(tick=2, upload=38),
                       dict(tick=2, upload=38, download=62, running=False),
                       dict(tick=2, upload=38, download=62, protecting=False),
                       dict(tick=2, upload=38, download=62, download_available=False)):
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "state.json"
                path.write_text(json.dumps(dict(self.traffic_state(**defect), secret="STATE_CANARY")))
                clock = [0.0]
                def sleep(delay): clock[0] += delay
                with patch.object(runtime.time, "monotonic", side_effect=lambda: clock[0]), \
                     patch.object(runtime.time, "sleep", side_effect=sleep):
                    with self.assertRaisesRegex(AssertionError, "Owned traffic counter"):
                        runtime.await_traffic_counters(path, before, True, True)
                self.assertLessEqual(clock[0], 5.001)
                evidence = Path(str(path) + ".traffic.evidence.log").read_bytes()
                self.assertLessEqual(len(evidence), 4096)
                self.assertNotIn(b"STATE_CANARY", evidence)
                self.assertEqual("owned_traffic_counters", json.loads(evidence)["stage"])

    def test_traffic_counter_disabled_requires_fresh_unavailable_zero(self):
        before = self.traffic_state(upload_available=False, download_available=False, upload=0, download=0)
        for defect in (None, dict(tick=1), dict(upload_available=True), dict(download=1)):
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "state.json"
                current = dict(before, tick=2, protecting=False)
                if defect: current.update(defect)
                path.write_text(json.dumps(current))
                clock = [0.0]
                def sleep(delay): clock[0] += delay
                with patch.object(runtime.time, "monotonic", side_effect=lambda: clock[0]), \
                     patch.object(runtime.time, "sleep", side_effect=sleep):
                    if defect:
                        with self.assertRaises(AssertionError): runtime.await_traffic_counters(path, before, False, False)
                    else:
                        self.assertEqual(current, runtime.await_traffic_counters(path, before, False, False))

    def test_traffic_counter_missing_or_partial_baseline_cannot_qualify_startup_totals(self):
        for before in (None, self.traffic_state(upload_available=False), self.traffic_state(download_available=False)):
            with self.subTest(before=before), tempfile.TemporaryDirectory() as temporary:
                path = Path(temporary) / "state.json"
                path.write_text(json.dumps(self.traffic_state(tick=2, upload=38, download=62)))
                with self.assertRaisesRegex(AssertionError, "Owned traffic counter baseline"):
                    runtime.await_traffic_counters(path, before, True, True)

    def test_traffic_baseline_waits_for_owned_available_sample_and_accepts_zero(self):
        available_zero = self.traffic_state(upload=0, download=0)
        samples = iter([None, self.traffic_state(upload_available=False),
                        self.traffic_state(running=False), self.traffic_state(protecting=False), available_zero])
        clock = [0.0]
        def sleep(delay): clock[0] += delay
        with tempfile.TemporaryDirectory() as temporary, \
             patch.object(runtime, "read_traffic_state", side_effect=lambda path: next(samples)), \
             patch.object(runtime.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(runtime.time, "sleep", side_effect=sleep):
            self.assertEqual(available_zero, runtime.await_traffic_baseline(Path(temporary) / "state.json", True))

    def test_traffic_baseline_unavailable_refuses_within_budget(self):
        clock = [0.0]
        def sleep(delay): clock[0] += delay
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "state.json"
            path.write_text(json.dumps(dict(self.traffic_state(upload_available=False), secret="BASELINE_CANARY")))
            with patch.object(runtime.time, "monotonic", side_effect=lambda: clock[0]), \
                 patch.object(runtime.time, "sleep", side_effect=sleep):
                with self.assertRaisesRegex(AssertionError, "Owned traffic counter baseline"):
                    runtime.await_traffic_baseline(path, True)
            self.assertLessEqual(clock[0], 5.001)
            evidence = Path(str(path) + ".traffic.evidence.log").read_bytes()
            self.assertLessEqual(len(evidence), 4096)
            self.assertNotIn(b"BASELINE_CANARY", evidence)
            self.assertEqual("owned_traffic_baseline", json.loads(evidence)["stage"])

    def test_actual_main_closes_partial_server_setup_without_shutdown_on_unstarted_owner(self):
        for failure_stage in ("datagram_constructor", "second_constructor", "second_thread_start", "shutdown_failure"):
            with self.subTest(stage=failure_stage), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary); owners = []; thread_starts = []
                primary = RuntimeError("synthetic server setup failure")
                illegal_shutdown = RuntimeError("shutdown called before serve_forever started")
                class Owner:
                    def __init__(self, address):
                        self.server_address = (address[0], address[1] or 19000 + len(owners))
                        self.socket = Mock(); self.started = False; self.shutdowns = 0; self.closes = 0
                        owners.append(self)
                    def __enter__(self): return self
                    def __exit__(self, *_): self.server_close()
                    def server_bind(self): pass
                    def server_activate(self): pass
                    def serve_forever(self): raise AssertionError("Real server loop is forbidden")
                    def shutdown(self):
                        self.shutdowns += 1
                        if not self.started: raise illegal_shutdown
                        if failure_stage == "shutdown_failure": raise OSError("synthetic shutdown failure")
                    def server_close(self): self.closes += 1
                def stream_server(address, handler, *, bind_and_activate=True):
                    if failure_stage == "second_constructor" and not bind_and_activate: raise primary
                    return Owner(address)
                def datagram_server(address, handler):
                    if failure_stage == "datagram_constructor": raise primary
                    return Owner(address)
                def thread(*, target, daemon):
                    owner = target.__self__
                    def start():
                        thread_starts.append(owner)
                        if len(thread_starts) == 2: raise primary
                        owner.started = True  # Inert successful start: never invoke target.
                    return SimpleNamespace(start=start)
                socket_owner = Mock(); socket_owner.__enter__ = Mock(return_value=socket_owner)
                socket_owner.__exit__ = Mock(return_value=False)
                socket_owner.getsockname.return_value = ("192.0.2.10", 45600)
                adapter = Mock(); adapter.wait.return_value = 0
                with runtime.ExitStack() as patches:
                    for owner, name, value in [
                        (runtime, "os", SimpleNamespace(name="nt", environ={"GITHUB_ACTIONS": "true"})),
                        (runtime.sys, "argv", ["runtime_smoke.py", "--directory", str(directory), "--vpn"]),
                        (runtime, "PROBE", None), (runtime, "REAL_DNS", False)]:
                        patches.enter_context(patch.object(owner, name, value))
                    patches.enter_context(patch.dict(runtime.PORTS))
                    patches.enter_context(patch.object(runtime.socket, "socket", return_value=socket_owner))
                    patches.enter_context(patch.object(runtime.socket, "gethostbyname", return_value="203.0.113.1"))
                    patches.enter_context(patch.object(runtime, "external_http", return_value="HTTP 200"))
                    patches.enter_context(patch.object(runtime.subprocess, "run", return_value=SimpleNamespace(stdout="inert", stderr="", returncode=0)))
                    child = patches.enter_context(patch.object(runtime.subprocess, "Popen", side_effect=AssertionError("Real child forbidden")))
                    patches.enter_context(patch.object(runtime, "start_adapter", return_value=(adapter, directory / "adapter.stop")))
                    patches.enter_context(patch.object(runtime, "adapter_datagram", return_value="inert observed"))
                    patches.enter_context(patch.object(runtime, "DirectOrigin", side_effect=stream_server))
                    patches.enter_context(patch.object(runtime, "Server", side_effect=stream_server))
                    patches.enter_context(patch.object(runtime, "ThreadingHTTPServer", side_effect=stream_server))
                    patches.enter_context(patch.object(runtime, "DatagramServer", side_effect=datagram_server))
                    patches.enter_context(patch.object(runtime.threading, "Thread", side_effect=thread))
                    with self.assertRaises(RuntimeError) as raised: runtime.main()
                    self.assertIs(primary, raised.exception, "Partial setup cleanup hid the original failure")
                    child.assert_not_called()
                self.assertTrue(owners)
                for owner in owners:
                    self.assertEqual(1, owner.closes, "Constructed server ownership was lost")
                    self.assertEqual(int(owner.started), owner.shutdowns, "Only actually started workers may be shut down")
                adapter.wait.assert_called_once_with(timeout=10)
                self.assertTrue((directory / "vpn-results.json").is_file())

    def test_actual_rejection_publisher_is_invisible_until_closed_and_complete(self):
        # Execute the actual main() publication expression, with a synchronous
        # reader interleaved after open and each partial write (no child/thread).
        main = next(node for node in ast.parse(Path(runtime.__file__).read_text()).body
                    if isinstance(node, ast.FunctionDef) and node.name == "main")
        calls = [node for node in ast.walk(main) if isinstance(node, ast.Expr)
                 and isinstance(node.value, ast.Call) and (
                     isinstance(node.value.func, ast.Attribute)
                     and isinstance(node.value.func.value, ast.Name)
                     and node.value.func.value.id == "rejection" and node.value.func.attr == "write_text"
                     or isinstance(node.value.func, ast.Name) and node.value.func.id == "publish_rejection")]
        self.assertEqual(1, len(calls), "Actual command publication boundary changed")
        command = compile(ast.fix_missing_locations(ast.Module(body=calls, type_ignores=[])), "<actual-publisher>", "exec")
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "state.json.reject"
            document = {"outbounds": [{"protocol": "synthetic-invalid"}], "canary": "private-test-value"}
            expected = json.dumps(document).encode()
            observations = []; writers = []
            original_open, original_fdopen, original_replace = Path.open, runtime.os.fdopen, runtime.os.replace
            def observe(): observations.append(target.read_bytes() if target.exists() else None)
            class InterleavedWriter:
                def __init__(self, stream): self.stream = stream; writers.append(stream); observe()
                def __enter__(self): self.stream.__enter__(); return self
                def __exit__(self, *args): return self.stream.__exit__(*args)
                def __getattr__(self, name): return getattr(self.stream, name)
                def write(self, text):
                    split = max(1, len(text) // 2)
                    self.stream.write(text[:split]); self.stream.flush(); observe()
                    self.stream.write(text[split:]); self.stream.flush(); observe()
                    return len(text)
            def opened(path, *args, **kwargs):
                stream = original_open(path, *args, **kwargs)
                mode = kwargs.get("mode", args[0] if args else "r")
                return InterleavedWriter(stream) if "w" in mode else stream
            def fdopened(*args, **kwargs): return InterleavedWriter(original_fdopen(*args, **kwargs))
            def replaced(source, destination):
                self.assertTrue(writers and all(writer.closed for writer in writers))
                self.assertEqual(target.parent, Path(source).parent)
                self.assertEqual(target, Path(destination)); observe()
                return original_replace(source, destination)
            with patch.object(Path, "open", opened), patch.object(runtime.os, "fdopen", fdopened), \
                 patch.object(runtime.os, "replace", replaced):
                exec(command, {"rejection": target, "invalid": document, "json": json,
                               "publish_rejection": getattr(runtime, "publish_rejection", None)})
            self.assertGreaterEqual(len(observations), 3)
            self.assertTrue(all(value is None for value in observations),
                            "Reader observed a published empty/partial/open command")
            self.assertEqual(expected, target.read_bytes())
            self.assertEqual([target], list(target.parent.iterdir()))

    def test_rejection_publication_failures_close_writer_remove_temp_and_keep_original(self):
        for stage in ("write", "replace"):
            with self.subTest(stage=stage), tempfile.TemporaryDirectory() as temporary:
                target = Path(temporary) / "state.json.reject"; target.write_text("previous-complete-command")
                primary = OSError("synthetic publication failure"); writers = []
                original = runtime.os.fdopen
                def opened(*args, **kwargs):
                    stream = original(*args, **kwargs); writers.append(stream)
                    if stage == "write":
                        class FailedWriter:
                            def __enter__(self): return self
                            def __exit__(self, *args): return stream.__exit__(*args)
                            def write(self, text): stream.write(text[:1]); raise primary
                        return FailedWriter()
                    return stream
                with patch.object(runtime.os, "fdopen", opened), \
                     patch.object(runtime.os, "replace", side_effect=primary) as replace:
                    with self.assertRaises(OSError) as raised: runtime.publish_rejection(target, {"synthetic": "value"})
                self.assertIs(primary, raised.exception)
                self.assertTrue(writers and all(stream.closed for stream in writers))
                self.assertEqual("previous-complete-command", target.read_text())
                self.assertEqual([target], list(target.parent.iterdir()))
                self.assertEqual(0 if stage == "write" else 1, replace.call_count)

    def test_rejection_waiter_retains_numeric_child_exit_before_cleanup_without_raw_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            state = Path(temporary) / "state.json"; log = Path(temporary) / "runtime.log"
            state.write_text(json.dumps({"running": True, "protecting": True, "secret": "private-state-canary"}))
            log.write_text("START_RETURN=1\nprivate-log-canary\n")
            process = Mock(); process.poll.return_value = 3221226505
            with self.assertRaises(RuntimeError) as raised:
                runtime.await_rejected_replacement(process, log, state, False)
            self.assertEqual("Invalid replacement did not preserve the live session", str(raised.exception))
            saved = Path(str(state) + ".rejection.evidence.log").read_text()
            record = json.loads(saved)
            self.assertEqual("CHILD_EXIT", record["stage"]); self.assertTrue(record["before_stop"])
            self.assertEqual(3221226505, record["process_exit"])
            self.assertEqual({"running": True, "protecting": True}, record["state"])
            self.assertFalse(record["replacement_marker"] or record["asset_marker"])
            self.assertLess(len(saved), 512)
            self.assertNotIn("canary", saved + str(getattr(raised.exception, "__notes__", [])))
            process.poll.assert_called_once(); process.kill.assert_not_called(); process.wait.assert_not_called()

    def test_rejection_waiter_keeps_exact_markers_deadline_and_fixed_failure_on_bad_state(self):
        for asset in (False, True):
            with self.subTest(asset=asset), tempfile.TemporaryDirectory() as temporary:
                state = Path(temporary) / "state.json"; log = Path(temporary) / "runtime.log"
                log.write_text("REJECTED_REPLACEMENT_PRESERVED=1\n")
                process = Mock(); process.poll.return_value = None
                if not asset:
                    runtime.await_rejected_replacement(process, log, state, False)
                    process.poll.assert_not_called()
                else:
                    # Required asset marker remains absent: do not accept the
                    # replacement marker alone or widen the existing25s budget.
                    state.write_text("private-state-canary" * 4097)
                    with patch.object(runtime.time, "monotonic", side_effect=[10, 35]), \
                         patch.object(runtime.time, "sleep") as sleep:
                        with self.assertRaises(RuntimeError): runtime.await_rejected_replacement(process, log, state, True)
                    record = json.loads(Path(str(state) + ".rejection.evidence.log").read_text())
                    self.assertEqual("TIMEOUT", record["stage"]); self.assertIsNone(record["process_exit"])
                    self.assertTrue(record["replacement_marker"]); self.assertFalse(record["asset_marker"])
                    self.assertEqual({"status": "invalid"}, record["state"]); sleep.assert_not_called()
                    log.write_text("REJECTED_REPLACEMENT_PRESERVED=1\nREJECTED_ASSET_ROOT_PRESERVED=1\n")
                    runtime.await_rejected_replacement(process, log, state, True)

    def test_occupied_private_ports_close_exact_owners_on_success_and_failure(self):
        for failure_stage in (None, "second_bind", "body"):
            with self.subTest(failure_stage=failure_stage):
                owners = [Mock(), Mock()]
                for owner in owners:
                    owner.__enter__ = Mock(return_value=owner)
                    owner.__exit__ = Mock(return_value=False)
                failure = RuntimeError("synthetic controlled failure")
                if failure_stage == "second_bind": owners[1].bind.side_effect = failure
                with patch.object(runtime.socket, "socket", side_effect=owners), \
                     patch.object(runtime.socket, "SO_EXCLUSIVEADDRUSE", 123, create=True):
                    if failure_stage:
                        with self.assertRaises(RuntimeError) as raised:
                            with runtime.occupied_private_ports():
                                if failure_stage == "body": raise failure
                        self.assertIs(failure, raised.exception)
                    else:
                        with runtime.occupied_private_ports(): pass
                for owner, port in zip(owners, (10807, 10086)):
                    owner.bind.assert_called_once_with(("127.0.0.1", port))
                    owner.setsockopt.assert_called_once_with(runtime.socket.SOL_SOCKET, 123, 1)
                    owner.__exit__.assert_called_once()
                if failure_stage != "second_bind":
                    for owner in owners: owner.listen.assert_called_once_with(1)

    def test_native_routing_proxy_does_not_feed_previous_ipv6_nonce_observer(self):
        state = runtime.IPv6PayloadState()
        # This is a valid ordinary HTTP payload to an IPv6 target, not the
        # prior scenario's one-shot IPv6 marker protocol.
        stream = bytearray(b"\x05\x01\x00\x05\x01\x00\x04" +
            runtime.socket.inet_pton(runtime.socket.AF_INET6, "2001:db8::123") +
            (80).to_bytes(2, "big") + b"GET /ordinary-http HTTP/1.1\r\nHost: fallback.invalid\r\n\r\n")
        client = Mock()
        def recv(count):
            value = bytes(stream[:count]); del stream[:count]; return value
        client.recv.side_effect = recv
        previous = SimpleNamespace(ipv6_payload=state, server_address=("192.0.2.10", runtime.PORTS["proxy"]))
        separate_port = runtime.PORTS.get("routing_proxy", runtime.PORTS["proxy"] + 1)
        separate = SimpleNamespace(server_address=("192.0.2.10", separate_port))
        selected = runtime.native_routing_config("192.0.2.10", 15353)["outbounds"][2]["settings"]["port"]
        server = {previous.server_address[1]: previous, separate_port: separate}[selected]
        runtime.Socks(client, ("192.0.2.10", 50000), server)
        state.close(); state.require_clean()
        self.assertTrue(client.sendall.call_args.args[0].endswith(b"PROXY-FIXTURE"))
        self.assertEqual(separate_port, selected)

    def test_native_routing_dedicated_origin_is_joined_and_uses_its_bound_port(self):
        owner = SimpleNamespace(server_address=("192.0.2.10", 19422), daemon_threads=True)
        with patch.object(runtime, "Server", return_value=owner) as constructor, patch.dict(runtime.PORTS):
            self.assertIs(owner, runtime.native_routing_proxy("192.0.2.10"))
            constructor.assert_called_once_with(("192.0.2.10", 0), runtime.Socks)
            self.assertFalse(owner.daemon_threads)
            self.assertFalse(hasattr(owner, "ipv6_payload"))
            actual = runtime.native_routing_config("192.0.2.10", 15353)
            self.assertEqual(19422, actual["outbounds"][2]["settings"]["port"])
            self.assertNotEqual(runtime.PORTS["proxy"], runtime.PORTS["routing_proxy"])

    def test_native_routing_profile_requires_source_alias_and_non_first_default(self):
        profile = runtime.native_routing_config("192.0.2.10", 15353)
        self.assertEqual("blackhole", profile["outbounds"][0]["protocol"])
        self.assertEqual("selected-default", profile["outbounds"][2]["tag"])
        self.assertEqual("caller-source", profile["inbounds"][0]["tag"])
        self.assertEqual(f"192.0.2.10:{runtime.PORTS['direct']}", profile["outbounds"][1]["settings"]["redirect"])
        self.assertEqual(["tcp://192.0.2.10:15353"], profile["dns"]["servers"])
        rules = profile["routing"]["rules"]
        self.assertEqual(["caller-dns"], rules[0]["inboundTag"])
        self.assertEqual(["caller-source"], rules[1]["inboundTag"])
        self.assertEqual(["full:alias.invalid"], rules[1]["domain"])
        self.assertFalse(any(rule.get("outboundTag") == "selected-default" for rule in rules))

    def test_native_routing_gate_proves_payload_rejection_recovery_and_drains(self):
        after_kill = {
            "wrong_route": ("PROXY-FIXTURE", "proxy", False),
            "headers_only": ("", "empty", False),
            "short_body": ("DIRE", "other", True),
            "unknown": ("synthetic-private-body", "other", False),
        }
        for defect in (None, "alias", "fallback", "exit", "cleanup", *after_kill):
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary); children = []; payloads = []
                origin = SimpleNamespace(direct_only_lock=runtime.threading.Lock(), direct_only_active="prior", direct_only_evidence={})
                def launch(command, **kwargs):
                    child = Mock(pid=400 + len(children)); child.poll.return_value = None
                    def wait(timeout):
                        child.poll.return_value = 0
                        return 9 if defect == "exit" and command[1] == "run-vpn-routing" else 0
                    child.wait.side_effect = wait; children.append(child)
                    if command[1] == "run-vpn-routing":
                        kwargs["stdout"].write("START_RETURN=1\nREJECTED_ROUTING_PRESERVED=1\n")
                        kwargs["stdout"].flush()
                        Path(command[5]).write_text('{"running":true,"protecting":true,"ignored":"private-state"}')
                    return child
                def request(host, vpn, diagnostic):
                    self.assertTrue(vpn); payloads.append(host)
                    if defect in after_kill and len(payloads) == 5:
                        body = after_kill[defect][0]
                        diagnostic.update(response_bytes=50 + len(body), header_present=True, read_end="eof")
                        if defect in ("headers_only", "short_body"):
                            origin.direct_only_evidence[origin.direct_only_active].update(get_other=1, body_bytes=14)
                        return body
                    if defect == "alias" and host == "alias.invalid": return "PROXY-FIXTURE"
                    if defect == "fallback" and host == "fallback.invalid": return "DIRECT-FIXTURE"
                    return "DIRECT-FIXTURE" if host == "alias.invalid" else "PROXY-FIXTURE"
                with patch.object(runtime.subprocess, "Popen", side_effect=launch), \
                     patch.object(runtime.subprocess, "check_output", return_value=json.dumps({"Routes": 1 if defect == "cleanup" else 0, "IPv6Addresses": 0})), \
                     patch.object(runtime, "native", return_value="0") as native, \
                     patch.object(runtime, "request", side_effect=request), \
                     patch.object(runtime, "direct_only_dns") as dns, \
                     patch.object(runtime, "kill_worker") as kill, \
                     patch.object(runtime, "await_state") as state, \
                     patch.object(runtime, "await_traffic_baseline", return_value=self.traffic_state()) as traffic_before, \
                     patch.object(runtime, "await_traffic_counters", return_value=self.traffic_state(tick=2, upload=38, download=62)) as traffic_after, \
                     patch.object(runtime.time, "sleep"), patch("builtins.print") as printed:
                    rows = []
                    args = (directory / "runtime_probe.exe", directory, "192.0.2.10",
                            SimpleNamespace(server_address=("192.0.2.10", 15353)), origin, rows)
                    if defect is None:
                        runtime.native_routing_gate(*args)
                        self.assertEqual(10, len(rows)); self.assertTrue(all(row["passed"] for row in rows))
                        self.assertEqual(2, traffic_before.call_count)
                        self.assertEqual(2, traffic_after.call_count)
                        self.assertTrue(all(call.args[1:] == (self.traffic_state(), True, True)
                                            for call in traffic_after.call_args_list))
                        self.assertEqual(["alias.invalid", "fallback.invalid"] * 4, payloads)
                        self.assertEqual(5, dns.call_count)
                        kill.assert_called_once_with(400, "xray.exe")
                        self.assertEqual([False, True], [call.args[1] for call in state.call_args_list])
                        self.assertTrue((directory / "vpn-native-routing-0.state.json.reject-routing").exists())
                        printed.assert_called_once_with("WINDOWS_NATIVE_ROUTING_TRAFFIC_PASS=2", flush=True)
                    else:
                        with self.assertRaises(AssertionError) as raised: runtime.native_routing_gate(*args)
                        printed.assert_not_called()
                        if defect in after_kill:
                            self.assertEqual(5, len(payloads))
                            log = directory / "vpn-native-routing-0-recovered-alias.evidence.log"
                            record = json.loads(log.read_text())
                            body, kind, prefix = after_kill[defect]
                            detail, = record["requests"]
                            self.assertEqual((kind, len(body), prefix), (detail["body_kind"], detail["body_bytes"], detail["expected_prefix"]))
                            self.assertTrue(detail["header_present"])
                            self.assertEqual(14 if defect in ("headers_only", "short_body") else 0, record["origin"]["body_bytes"])
                            self.assertEqual("recovered", record["stage"])
                            self.assertTrue(record["before_stop"])
                            self.assertIsNone(record["process_exit"])
                            self.assertEqual({"running": True, "protecting": True}, record["state"])
                            self.assertNotIn("private", json.dumps(record))
                            if hasattr(raised.exception, "add_note"):
                                self.assertIn("NATIVE_ROUTING_EVIDENCE", raised.exception.__notes__[0])
                    self.assertIsNone(origin.direct_only_active)
                    self.assertEqual(4 if defect is None else 2, len(children))
                    for child in children: child.wait.assert_called(); child.kill.assert_not_called()
                    self.assertTrue(any(call.args[1] == "release-protection" for call in native.call_args_list))

    def test_native_routing_gate_failure_preserves_error_and_reaps_forced_children(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary); children = []
            origin = SimpleNamespace(direct_only_lock=runtime.threading.Lock(), direct_only_active=None, direct_only_evidence={})
            failure = RuntimeError("synthetic payload failure")
            def launch(command, **kwargs):
                child = Mock(pid=500 + len(children)); child.poll.return_value = None
                child.wait.side_effect = [subprocess.TimeoutExpired(command, 1), 0]
                children.append(child)
                if command[1] == "run-vpn-routing":
                    kwargs["stdout"].write("START_RETURN=1\n"); kwargs["stdout"].flush()
                return child
            with patch.object(runtime.subprocess, "Popen", side_effect=launch), \
                 patch.object(runtime, "native", side_effect=OSError("synthetic cleanup failure")), \
                 patch.object(runtime, "await_traffic_baseline", return_value=self.traffic_state()), \
                 patch.object(runtime, "request", side_effect=failure), patch("builtins.print") as printed:
                with self.assertRaises(RuntimeError) as raised:
                    runtime.native_routing_gate(directory / "runtime_probe.exe", directory, "192.0.2.10",
                        SimpleNamespace(server_address=("192.0.2.10", 15353)), origin, [])
            self.assertIs(failure, raised.exception)
            self.assertEqual(2, len(children))
            for child in children:
                child.kill.assert_called_once(); self.assertEqual(2, child.wait.call_count)
            printed.assert_not_called()

    def test_direct_only_profiles_preserve_default_order_and_dns_tag_route(self):
        corpus_path = Path(runtime.__file__).resolve().parents[2] / "tool/fixtures/compatibility/direct-only.json"
        original = corpus_path.read_bytes()
        for index in (0, 1):
            source = json.loads(original)[index]["config"]
            actual = runtime.direct_only_config(index, "192.0.2.10", 15353)
            self.assertEqual(source["routing"], actual["routing"])
            self.assertEqual([o["protocol"] for o in source["outbounds"]], [o["protocol"] for o in actual["outbounds"]])
            self.assertEqual([o["tag"] for o in source["outbounds"]], [o["tag"] for o in actual["outbounds"]])
            self.assertEqual(["tcp://192.0.2.10:15353"], actual["dns"]["servers"])
            self.assertEqual(source["dns"]["queryStrategy"], actual["dns"]["queryStrategy"])
            direct = next(o for o in actual["outbounds"] if o["tag"] == "direct")
            self.assertEqual("192.0.2.10:0", direct["settings"]["redirect"])
        self.assertEqual(original, corpus_path.read_bytes())

    def test_selector_profile_preserves_round_robin_prefix_and_finds_direct_by_role(self):
        path = Path(runtime.__file__).resolve().parents[2] / "tool/fixtures/compatibility/selector-traffic.json"
        encoded = path.read_bytes(); source = json.loads(encoded)
        actual = runtime.direct_only_config(2, "192.0.2.10", 15353)
        self.assertEqual(source["routing"], actual["routing"])
        self.assertEqual("flutter-vless-caller-direct", actual["outbounds"][0]["tag"])
        self.assertEqual("192.0.2.10:0", actual["outbounds"][0]["settings"]["redirect"])
        self.assertEqual(source["outbounds"][1], actual["outbounds"][1])
        self.assertEqual(["flutter-vless"], actual["routing"]["balancers"][0]["selector"])
        self.assertEqual(["tcp://192.0.2.10:15353"], actual["dns"]["servers"])
        self.assertEqual(encoded, path.read_bytes())

    def test_direct_tcp_dns_fixture_observes_and_frames_exact_question(self):
        query = question("remote.invalid")
        stream = bytearray(len(query).to_bytes(2, "big") + query)
        client = Mock()
        def recv(count):
            result = bytes(stream[:count]); del stream[:count]; return result
        client.recv.side_effect = recv
        server = SimpleNamespace(questions=[], questions_lock=runtime.threading.Lock())
        runtime.DirectDns(client, ("192.0.2.10", 50000), server)
        answer = client.sendall.call_args.args[0]
        self.assertEqual(len(answer) - 2, int.from_bytes(answer[:2], "big"))
        self.assertEqual(query[:2], answer[2:4])
        self.assertEqual([query[12:].hex()], server.questions)
        self.assertTrue(answer.endswith(b"\xc6\x33\x64\x07"))

    def test_direct_only_virtual_dns_requires_tun_source_reply_and_resolver_observation(self):
        for tcp in (False, True):
            for defect in (None, "source", "reply", "unobserved"):
                with self.subTest(tcp=tcp, defect=defect):
                    client = Mock(); client.__enter__ = Mock(return_value=client); client.__exit__ = Mock(return_value=False)
                    client.getsockname.return_value = ("192.0.2.10" if defect == "source" else "10.0.85.2", 50000)
                    server = SimpleNamespace(questions=[], questions_lock=runtime.threading.Lock())
                    response = bytearray()
                    def send(data):
                        query = data[2:] if tcp else data
                        if defect != "unobserved": server.questions.append(query[12:].hex())
                        answer = runtime.dns_response(query)
                        if defect == "reply": answer = answer[:-4] + bytes(4)
                        response.extend((len(answer).to_bytes(2, "big") if tcp else b"") + answer)
                    def recv(count):
                        result = bytes(response[:count]); del response[:count]; return result
                    client.sendall.side_effect = send; client.recv.side_effect = recv
                    with patch.object(runtime.socket, "socket", return_value=client):
                        if defect is None: runtime.direct_only_dns(server, tcp)
                        else:
                            with self.assertRaises(AssertionError): runtime.direct_only_dns(server, tcp)
                    client.connect.assert_called_once_with(("10.0.85.53", 53))

    def test_direct_only_origin_observes_denied_host_before_sending_bytes(self):
        handler = runtime.Direct.__new__(runtime.Direct)
        handler.server = SimpleNamespace(direct_only_observed=[], direct_only_lock=runtime.threading.Lock())
        handler.headers = {"Host": "blocked.invalid"}
        handler.send_response = Mock(); handler.send_header = Mock(); handler.end_headers = Mock(); handler.wfile = Mock()
        handler.do_GET()
        self.assertEqual(["blocked.invalid"], handler.server.direct_only_observed)
        handler.wfile.write.assert_called_once_with(b"DIRECT-FIXTURE")

    def test_direct_only_gate_timeout_does_not_hide_origin_delivery_and_drains_owned_children(self):
        for delivered in (False, True):
            with self.subTest(delivered=delivered), tempfile.TemporaryDirectory() as temporary:
                directory = Path(temporary); origin = SimpleNamespace(); children = []
                def launch(command, **kwargs):
                    child = Mock(pid=200 + len(children)); child.poll.return_value = None
                    def wait(timeout): child.poll.return_value = 0; return 0
                    child.wait.side_effect = wait; children.append(child)
                    if command[1] == "run-vpn":
                        kwargs["stdout"].write("START_RETURN=1\n"); kwargs["stdout"].flush()
                    return child
                def http(host, vpn, **diagnostic):
                    self.assertTrue(vpn)
                    if host == "blocked.invalid":
                        if delivered: origin.direct_only_observed.append(host)
                        raise runtime.socket.timeout("controlled missing response")
                    origin.direct_only_observed.append(host)
                    return "DIRECT-FIXTURE"
                with patch.object(runtime.subprocess, "Popen", side_effect=launch), \
                     patch.object(runtime.subprocess, "check_output", return_value='{"Routes":0,"IPv6Addresses":0}'), \
                     patch.object(runtime, "native", return_value="0") as native, \
                     patch.object(runtime, "request", side_effect=http), \
                     patch.object(runtime, "direct_only_dns"), patch.object(runtime.time, "sleep"):
                    if delivered:
                        with self.assertRaisesRegex(AssertionError, "controlled origin"):
                            runtime.direct_only_gate(directory / "runtime_probe.exe", directory, "192.0.2.10",
                                                     SimpleNamespace(server_address=("192.0.2.10", 15353)), origin, [])
                    else:
                        rows = []
                        runtime.direct_only_gate(directory / "runtime_probe.exe", directory, "192.0.2.10",
                                                 SimpleNamespace(server_address=("192.0.2.10", 15353)), origin, rows)
                        self.assertEqual(6, len(rows)); self.assertTrue(all(row["passed"] for row in rows))
                        self.assertEqual({"vpn-direct-only-freedom-default", "vpn-direct-only-block-default", "vpn-direct-only-selector-round-robin"}, {row["mode"] for row in rows})
                        self.assertEqual(6, origin.direct_only_observed.count("direct-only.invalid"))
                    self.assertEqual(2 if delivered else 6, len(children))
                    for child in children: child.wait.assert_called(); child.kill.assert_not_called()
                    self.assertTrue(any(call.args[1] == "release-protection" for call in native.call_args_list))

    def test_http_diagnostics_preserve_eof_reset_and_response_bytes(self):
        for outcome in ("complete", "eof", "reset"):
            with self.subTest(outcome=outcome):
                client = Mock(); client.__enter__ = Mock(return_value=client); client.__exit__ = Mock(return_value=False)
                client.getsockname.return_value = ("10.0.85.2", 50000)
                response = b"HTTP/1.0 200 OK\r\nContent-Length: 14\r\n\r\nDIRECT-FIXTURE"
                failure = ConnectionResetError("synthetic-private-message")
                client.recv.side_effect = [response, b""] if outcome == "complete" else [b""] if outcome == "eof" else failure
                detail = {}
                with patch.object(runtime.socket, "create_connection", return_value=client):
                    if outcome == "complete": self.assertEqual("DIRECT-FIXTURE", runtime.request("direct-only.invalid", True, diagnostic=detail))
                    elif outcome == "eof":
                        with self.assertRaisesRegex(RuntimeError, "without an HTTP response"):
                            runtime.request("direct-only.invalid", True, diagnostic=detail)
                    else:
                        with self.assertRaises(ConnectionResetError) as raised:
                            runtime.request("direct-only.invalid", True, diagnostic=detail)
                        self.assertIs(failure, raised.exception)
                self.assertEqual(len(response) if outcome == "complete" else 0, detail["response_bytes"])
                self.assertEqual(outcome == "complete", detail["header_present"])
                self.assertEqual("error" if outcome == "reset" else "eof", detail["read_end"])
                self.assertNotIn("synthetic-private-message", json.dumps(detail))
                client.settimeout.assert_called_once_with(4)

    def test_origin_diagnostics_keep_accept_case_across_late_handler_and_record_write_error(self):
        server = runtime.DirectOrigin.__new__(runtime.DirectOrigin)
        server.direct_only_lock = runtime.threading.Lock()
        server.direct_only_pending = {}; server.direct_only_observed = []
        def counters():
            return dict(accepts=0, get_allowed=0, get_blocked=0, get_other=0, headers_completed=0,
                        body_bytes=0, errors=0, last_error_class=None)
        server.direct_only_evidence = {"first": counters(), "second": counters()}
        server.direct_only_active = "first"; connection = object()
        with patch.object(runtime.ThreadingHTTPServer, "get_request", return_value=(connection, ("192.0.2.10", 50000))):
            self.assertEqual(connection, server.get_request()[0])
        server.direct_only_active = "second"
        handler = runtime.Direct.__new__(runtime.Direct)
        with patch.object(runtime.BaseHTTPRequestHandler, "__init__", return_value=None):
            handler.__init__(connection, ("192.0.2.10", 50000), server)
        handler.server = server; handler.headers = {"Host": "direct-only.invalid"}
        handler.send_response = Mock(); handler.send_header = Mock(); handler.end_headers = Mock(); handler.wfile = io.BytesIO()
        handler.do_GET()
        self.assertEqual(1, server.direct_only_evidence["first"]["accepts"])
        self.assertEqual(1, server.direct_only_evidence["first"]["get_allowed"])
        self.assertEqual(14, server.direct_only_evidence["first"]["body_bytes"])
        self.assertEqual(0, server.direct_only_evidence["second"]["get_allowed"])
        failure = BrokenPipeError("synthetic-private-write")
        handler.end_headers.side_effect = failure
        with self.assertRaises(BrokenPipeError) as raised: handler.do_GET()
        self.assertIs(failure, raised.exception)
        self.assertEqual(1, server.direct_only_evidence["first"]["errors"])
        self.assertEqual("BrokenPipeError", server.direct_only_evidence["first"]["last_error_class"])
        self.assertNotIn("synthetic-private-write", json.dumps(server.direct_only_evidence))

    def test_direct_only_failure_evidence_precedes_stop_and_keeps_original_exception(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary); origin = SimpleNamespace(); children = []; calls = []
            class FixtureFailure(RuntimeError):
                def add_note(self, note):
                    self.__notes__ = getattr(self, "__notes__", []) + [note]
            failure = FixtureFailure("synthetic-private-original")
            def launch(command, **kwargs):
                child = Mock(pid=300 + len(children)); child.poll.return_value = None
                def wait(timeout): child.poll.return_value = 0; return 0
                child.wait.side_effect = wait; children.append(child)
                if command[1] == "run-vpn":
                    kwargs["stdout"].write("START_RETURN=1\n"); kwargs["stdout"].flush()
                    Path(command[5]).write_text('{"running":true,"protecting":true,"ignored":"private-state"}')
                return child
            def request(host, vpn, diagnostic=None):
                calls.append(host)
                diagnostic.update(response_bytes=0, header_present=False, read_end="eof")
                if len(calls) == 3: raise failure
                if host == "blocked.invalid": raise EOFError("synthetic blocked")
                origin.direct_only_observed.append(host)
                return "DIRECT-FIXTURE"
            with patch.object(runtime.subprocess, "Popen", side_effect=launch), \
                 patch.object(runtime, "request", side_effect=request), patch.object(runtime, "native", return_value="0"), \
                 patch.object(runtime.time, "sleep"):
                with self.assertRaises(RuntimeError) as raised:
                    runtime.direct_only_gate(directory / "runtime_probe.exe", directory, "192.0.2.10",
                        SimpleNamespace(server_address=("192.0.2.10", 15353)), origin, [])
            self.assertIs(failure, raised.exception)
            self.assertEqual(["direct-only.invalid", "blocked.invalid", "direct-only.invalid"], calls)
            evidence = json.loads((directory / "vpn-direct-only-freedom-default.evidence.log").read_text())
            self.assertEqual("positive_after", evidence["stage"])
            self.assertTrue(evidence["before_stop"]); self.assertIsNone(evidence["process_exit"])
            self.assertEqual({"running": True, "protecting": True}, evidence["state"])
            self.assertEqual(3, len(evidence["requests"]))
            self.assertNotIn("private", json.dumps(evidence))
            self.assertTrue(any("DIRECT_ONLY_EVIDENCE" in note for note in failure.__notes__))
            for child in children: child.wait.assert_called(); child.kill.assert_not_called()
            with patch.object(Path, "write_text", side_effect=OSError("private-write-error")):
                runtime.save_direct_evidence(directory / "unused.log", {}, failure)
            self.assertNotIn("private-write-error", failure.__notes__[-1])

    def test_ipv6_profile_keeps_numeric_ipv4_proxy_and_exact_payload_route(self):
        ordinary = runtime.config(False, "203.0.113.1", "192.0.2.10")
        profile = runtime.config(False, "203.0.113.1", "192.0.2.10", ipv6_payload=True)
        self.assertEqual(ordinary["outbounds"], profile["outbounds"])
        self.assertEqual("192.0.2.10", profile["outbounds"][0]["settings"]["address"])
        self.assertEqual(ordinary["routing"]["rules"][0], profile["routing"]["rules"][0])
        self.assertEqual({"type": "field", "ip": [runtime.IPV6_PAYLOAD_TARGET + "/128"],
                          "network": "tcp,udp", "outboundTag": "proxy"}, profile["routing"]["rules"][1])
        self.assertEqual(runtime.IPV6_PAYLOAD_TARGET, profile["dns"]["hosts"]["ipv6-payload.invalid"])
        self.assertEqual(ordinary["routing"]["rules"][1:], profile["routing"]["rules"][2:])

    def test_ipv6_marker_state_requires_exact_destination_and_one_shot_nonce(self):
        address = runtime.socket.inet_pton(runtime.socket.AF_INET6, runtime.IPV6_PAYLOAD_TARGET)
        for transport in ("tcp", "udp"):
            for changed in ("kind", "address", "port", "nonce", "no-association"):
                if transport == "tcp" and changed == "no-association":
                    continue
                with self.subTest(transport=transport, changed=changed):
                    state = runtime.IPv6PayloadState()
                    payload = state.arm(transport)
                    control = object()
                    if transport == "udp" and changed != "no-association":
                        self.assertTrue(state.control_open(control, "192.0.2.10"))
                    reply = state.accept(transport, 1 if changed == "kind" else 4,
                                         bytes(16) if changed == "address" else address,
                                         1 if changed == "port" else runtime.IPV6_PAYLOAD_PORT,
                                         b"foreign-marker" if changed == "nonce" else payload,
                                         "192.0.2.10" if transport == "udp" else None)
                    self.assertIsNone(reply)
                    with self.assertRaises(AssertionError):
                        state.require_observed(transport, payload)
                    state.control_close(control)
                    state.close()
        state = runtime.IPv6PayloadState()
        payload = state.arm("tcp")
        self.assertEqual(b"accepted-" + payload, state.accept("tcp", 4, address, runtime.IPV6_PAYLOAD_PORT, payload))
        state.require_observed("tcp", payload)
        self.assertIsNone(state.accept("tcp", 4, address, runtime.IPV6_PAYLOAD_PORT, payload))

    def test_ipv6_socks_tcp_verifies_captured_atyp_target_and_bytes(self):
        state = runtime.IPv6PayloadState()
        payload = state.arm("tcp")
        address = runtime.socket.inet_pton(runtime.socket.AF_INET6, runtime.IPV6_PAYLOAD_TARGET)
        stream = bytearray(b"\x05\x01\x00\x05\x01\x00\x04" + address
                           + runtime.IPV6_PAYLOAD_PORT.to_bytes(2, "big") + payload)
        client = Mock()
        def recv(count):
            result = bytes(stream[:count]); del stream[:count]; return result
        client.recv.side_effect = recv
        server = SimpleNamespace(ipv6_payload=state, server_address=("192.0.2.10", 18582))
        runtime.Socks(client, ("192.0.2.10", 50000), server)
        self.assertEqual(b"accepted-" + payload, client.sendall.call_args.args[0])
        self.assertEqual(bytearray(), stream)
        state.require_observed("tcp", payload)
        state.close(); state.require_clean()

    def test_ipv6_socks_udp_association_replies_with_same_numeric_ipv4_endpoint(self):
        state = runtime.IPv6PayloadState()
        stream = bytearray(b"\x05\x01\x00\x05\x03\x00\x01" + bytes(6))
        client = Mock()
        def recv(count):
            result = bytes(stream[:count]); del stream[:count]; return result
        client.recv.side_effect = recv
        server = SimpleNamespace(ipv6_payload=state, server_address=("192.0.2.10", 18582))
        runtime.Socks(client, ("192.0.2.10", 50000), server)
        self.assertEqual(b"\x05\x00\x00\x01\xc0\x00\x02\x0a" + (18582).to_bytes(2, "big"), client.sendall.call_args.args[0])
        self.assertFalse(state.controls)
        state.close(); state.require_clean()

    def test_ipv6_datagram_requires_live_association_and_exact_unfragmented_header(self):
        for changed in (None, "fragment", "ipv4", "target", "port", "nonce", "no-association"):
            with self.subTest(changed=changed):
                state = runtime.IPv6PayloadState()
                payload = state.arm("udp")
                control = object()
                if changed != "no-association":
                    state.control_open(control, "192.0.2.10")
                address = runtime.socket.inet_pton(runtime.socket.AF_INET6, runtime.IPV6_PAYLOAD_TARGET)
                prefix = b"\0\0" + (b"\1" if changed == "fragment" else b"\0") + (b"\1" if changed == "ipv4" else b"\4")
                packet = prefix + (bytes(16) if changed == "target" else address) \
                    + (1 if changed == "port" else runtime.IPV6_PAYLOAD_PORT).to_bytes(2, "big") \
                    + (b"foreign" if changed == "nonce" else payload)
                relay = Mock()
                runtime.IPv6PayloadDatagram((packet, relay), ("192.0.2.10", 50001), SimpleNamespace(ipv6_payload=state))
                if changed is None:
                    relay.sendto.assert_called_once_with(packet[:22] + b"accepted-" + payload, ("192.0.2.10", 50001))
                    state.require_observed("udp", payload)
                else:
                    relay.sendto.assert_not_called()
                    self.assertTrue(state.errors)
                state.control_close(control)
                state.close()

    def test_ipv6_state_close_interrupts_only_owned_controls_and_revokes_admission(self):
        state = runtime.IPv6PayloadState()
        owned = Mock()
        owned.close.side_effect = lambda: state.control_close(owned)
        self.assertTrue(state.control_open(owned, "192.0.2.10"))
        state.close()
        owned.shutdown.assert_called_once_with(runtime.socket.SHUT_RDWR)
        owned.close.assert_called_once()
        self.assertFalse(state.control_open(object(), "192.0.2.10"))
        with self.assertRaises(AssertionError):
            state.arm("tcp")
        state.require_clean()

    def test_ipv6_client_requires_owned_tun_source_and_independent_proxy_observation(self):
        for udp in (False, True):
            for changed in (None, "source", "reply", "no-observation"):
                with self.subTest(udp=udp, changed=changed):
                    state = runtime.IPv6PayloadState()
                    client = Mock()
                    client.__enter__ = Mock(return_value=client)
                    client.__exit__ = Mock(return_value=False)
                    client.getsockname.return_value = ("::1" if changed == "source" else runtime.IPV6_TUN_SOURCE, 50000, 0, 0)
                    response = bytearray()
                    def send(payload):
                        if changed != "no-observation":
                            address = runtime.socket.inet_pton(runtime.socket.AF_INET6, runtime.IPV6_PAYLOAD_TARGET)
                            state.accept("udp" if udp else "tcp", 4, address, runtime.IPV6_PAYLOAD_PORT, payload)
                        response.extend(bytes(len(b"accepted-" + payload)) if changed == "reply" else b"accepted-" + payload)
                    def recv(count):
                        reply = bytes(response[:count]); del response[:count]; return reply
                    client.sendall.side_effect = send
                    client.recv.side_effect = recv
                    # UDP state normally has the independently authenticated
                    # TCP association; this fake client only tests publication.
                    with patch.object(runtime.socket, "socket", return_value=client) as factory:
                        if changed is None:
                            self.assertIn("IPv6", runtime.ipv6_payload_request(state, udp))
                        else:
                            with self.assertRaises(AssertionError):
                                runtime.ipv6_payload_request(state, udp)
                    factory.assert_called_once_with(runtime.socket.AF_INET6,
                                                    runtime.socket.SOCK_DGRAM if udp else runtime.socket.SOCK_STREAM)
                    client.connect.assert_called_once_with((runtime.IPV6_PAYLOAD_TARGET, runtime.IPV6_PAYLOAD_PORT))

    def test_ipv6_aaaa_probe_requires_protected_source_and_exact_caller_answer(self):
        for tcp in (False, True):
            for changed in (None, "source", "empty", "question", "address"):
                with self.subTest(tcp=tcp, changed=changed):
                    client = Mock()
                    client.__enter__ = Mock(return_value=client)
                    client.__exit__ = Mock(return_value=False)
                    client.getsockname.return_value = ("192.0.2.10" if changed == "source" else "10.0.85.2", 50000)
                    response = bytearray()
                    def send(data):
                        query = data[2:] if tcp else data
                        self.assertEqual(("ipv6-payload.invalid", len(query)), runtime.dns_question(query))
                        self.assertEqual(b"\x00\x1c\x00\x01", query[-4:])
                        question_bytes = bytes(len(query) - 12) if changed == "question" else query[12:]
                        answer = query[:2] + b"\x81\x80\x00\x01" + (bytes(2) if changed == "empty" else b"\x00\x01") \
                            + bytes(4) + question_bytes + b"\xc0\x0c\x00\x1c\x00\x01\x00\x00\x00\x00\x00\x10" \
                            + (bytes(16) if changed == "address" else runtime.socket.inet_pton(runtime.socket.AF_INET6, runtime.IPV6_PAYLOAD_TARGET))
                        response.extend((len(answer).to_bytes(2, "big") if tcp else b"") + answer)
                    def recv(count):
                        reply = bytes(response[:count]); del response[:count]; return reply
                    client.sendall.side_effect = send
                    client.recv.side_effect = recv
                    with patch.object(runtime.socket, "socket", return_value=client) as factory:
                        if changed is None:
                            self.assertIn("AAAA", runtime.ipv6_payload_dns(tcp))
                        else:
                            with self.assertRaises(AssertionError):
                                runtime.ipv6_payload_dns(tcp)
                    factory.assert_called_once_with(runtime.socket.AF_INET,
                                                    runtime.socket.SOCK_STREAM if tcp else runtime.socket.SOCK_DGRAM)
                    client.connect.assert_called_once_with(("10.0.85.53", 53))

    def test_explicit_asset_root_contains_only_verified_custom_fixture(self):
        with tempfile.TemporaryDirectory() as directory:
            owner, fixture = runtime.create_asset_root(Path(directory))
            root = Path(owner.name)
            try:
                self.assertTrue(root.is_absolute())
                self.assertEqual([fixture["file"]], [path.name for path in root.iterdir()])
                data = (root / fixture["file"]).read_bytes()
                self.assertEqual(base64.b64decode(fixture["base64"], validate=True), data)
                self.assertEqual(fixture["sha256"], hashlib.sha256(data).hexdigest())
                self.assertIn(b"files-fixture.invalid", data)
                self.assertFalse((root / "geoip.dat").exists())
                self.assertFalse((root / "geosite.dat").exists())
            finally:
                owner.cleanup()
            self.assertFalse(root.exists())

    def test_ext_asset_route_precedes_explicit_block_without_changing_api(self):
        fixture = {"file": "caller-geosite.dat", "code": "CALLER", "domain": "files-fixture.invalid"}
        for external in (None, "203.0.113.1"):
            profile = runtime.config(True, external, "192.0.2.10", 19086, fixture)
            self.assertEqual({"type": "field", "domain": ["ext:caller-geosite.dat:CALLER"], "outboundTag": "direct"}, profile["routing"]["rules"][0])
            self.assertEqual({"type": "field", "domain": ["full:files-fixture.invalid"], "outboundTag": "fixture-blocked"}, profile["routing"]["rules"][1])
            self.assertEqual("192.0.2.10", profile["dns"]["hosts"]["files-fixture.invalid"])
            self.assertEqual(runtime.config(True, external, "192.0.2.10", 19086)["api"], profile["api"])
            self.assertTrue(all(value is False for value in profile["policy"]["system"].values()))
            if external:
                self.assertEqual("external-direct", profile["routing"]["rules"][-1]["outboundTag"])

    def test_invalid_asset_manifest_is_refused_before_creating_a_root(self):
        source = {"file": "caller-geosite.dat", "code": "CALLER", "domain": "files-fixture.invalid", "base64": "YQ==", "sha256": "0" * 64}
        for change in ({}, {"file": "../foreign.dat"}, {"base64": "invalid%%"}):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory, \
                    patch.object(runtime.Path, "read_text", return_value=json.dumps(dict(source, **change))):
                with self.assertRaises((AssertionError, ValueError)):
                    runtime.create_asset_root(Path(directory))
                self.assertEqual([], list(Path(directory).iterdir()))

    def test_caller_api_case_is_optional_and_retains_disabled_counters(self):
        ordinary = runtime.config(False)
        for key in ("api", "stats", "policy"):
            self.assertNotIn(key, ordinary)
        profile = runtime.config(True, caller_api_port=19086)
        self.assertEqual({"tag": "caller-api", "listen": "127.0.0.1:19086",
                          "services": ["StatsService", "HandlerService"]}, profile["api"])
        self.assertEqual({}, profile["stats"])
        self.assertEqual({"system": {key: False for key in (
            "statsInboundUplink", "statsInboundDownlink", "statsOutboundUplink", "statsOutboundDownlink")}}, profile["policy"])
        self.assertEqual(runtime.config(True)["routing"], profile["routing"])

    def test_caller_api_query_uses_known_runtime_and_fixture_port_only(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp)
            for nested in (False, True):
                executable = directory / "xray" / "xray.exe" if nested else directory / "xray.exe"
                executable.parent.mkdir(exist_ok=True)
                executable.touch()
                for reply in ("{}", '{"stat": []}'):
                    with self.subTest(nested=nested, reply=reply), patch.object(runtime.subprocess, "run") as run:
                        run.return_value = subprocess.CompletedProcess([], 0, reply, "")
                        runtime.check_caller_api(directory, 19086)
                        self.assertEqual([str(executable), "api", "statsquery", "-server=127.0.0.1:19086", "-timeout=2"], run.call_args.args[0])
                        self.assertEqual(3, run.call_args.kwargs["timeout"])
                        self.assertEqual(directory, run.call_args.kwargs["cwd"])
                        self.assertEqual("utf-8", run.call_args.kwargs["encoding"])
                with patch.object(runtime.subprocess, "run") as run:
                    run.return_value = subprocess.CompletedProcess([], 0, "{}", "")
                    runtime.check_caller_api(directory, 19086, "owned-fixture-bottle")
                    self.assertEqual(["/Applications/CrossOver.app/Contents/SharedSupport/CrossOver/bin/wine", "--bottle", "owned-fixture-bottle"], run.call_args.args[0][:3])
                executable.unlink()

    def test_caller_api_query_rejects_failure_or_nonempty_invalid_json(self):
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp); (directory / "xray.exe").touch()
            for code, stdout in ((1, "{}"), (0, ""), (0, "[]"), (0, '{"stat": null}'),
                                 (0, '{"stat": [{"name": "inbound>>>caller>>>traffic>>>uplink", "value": "12"}]}'),
                                 (0, '{"foreign": []}'), (0, '{"stat":[1],"stat":[]}'), (0, " " * 65537)):
                with self.subTest(code=code, stdout=stdout[:80]), patch.object(runtime.subprocess, "run") as run:
                    run.return_value = subprocess.CompletedProcess([], code, stdout, "")
                    with self.assertRaises((AssertionError, ValueError)):
                        runtime.check_caller_api(directory, 19086)
                    self.assertEqual(1, run.call_count)
            with patch.object(runtime.subprocess, "run", side_effect=subprocess.TimeoutExpired("known", 3)) as run:
                with self.assertRaises(AssertionError):
                    runtime.check_caller_api(directory, 19086)
                self.assertEqual(1, run.call_count)

    def test_caller_api_query_refuses_unqualified_port_or_missing_binary(self):
        with tempfile.TemporaryDirectory() as temp, patch.object(runtime.subprocess, "run") as run:
            for port in (0, 65536, True, "127.0.0.1:19086", "19086"):
                with self.subTest(port=port), self.assertRaises((AssertionError, ValueError)):
                    runtime.check_caller_api(Path(temp), port)
            with self.assertRaises((AssertionError, ValueError)):
                runtime.check_caller_api(Path(temp), 19086)
            run.assert_not_called()

    def test_full_vpn_guard_still_precedes_any_socket_or_child(self):
        for name, environment in (("posix", {"GITHUB_ACTIONS": "true"}), ("nt", {})):
            with self.subTest(name=name), patch.object(runtime, "os", SimpleNamespace(name=name, environ=environment)), \
                    patch.object(runtime.sys, "argv", ["runtime_smoke.py", "--directory", "unused", "--vpn"]), \
                    patch.object(runtime.socket, "socket") as socket, patch.object(runtime.subprocess, "Popen") as child:
                with self.assertRaisesRegex(SystemExit, "disposable GitHub Windows runner"):
                    runtime.main()
                socket.assert_not_called()
                child.assert_not_called()

    def test_synthetic_dns_is_scoped_and_other_names_use_encrypted_relay(self):
        with patch.object(runtime, "REAL_DNS", True), \
                patch.object(runtime, "real_dns_response", return_value=b"relay") as relay:
            self.assertTrue(runtime.dns_response(question("controlled.invalid")).endswith(bytes([198, 51, 100, 7])))
            relay.assert_not_called()
            self.assertEqual(b"relay", runtime.dns_response(question("api.github.com")))
            relay.assert_called_once()

    def test_domain_controls_remain_explicit_before_external_traffic(self):
        for reverse in (False, True):
            rules = runtime.config(reverse, "203.0.113.1")["routing"]["rules"]
            self.assertEqual("external-direct", rules[-1]["outboundTag"])
            self.assertEqual("tcp,udp", rules[-1]["network"])
            self.assertEqual({"type": "field", "inboundTag": ["flutter-vless-tun"],
                              "outboundTag": "fixture-blocked"}, rules[0])
            self.assertEqual("direct", rules[2]["outboundTag"])
            self.assertEqual("proxy", rules[3]["outboundTag"])
            self.assertEqual(["full:2ip.ru", "full:2ip.io"] if reverse else ["full:myip.com"], rules[3]["domain"])

    def test_proxy_only_fixture_keeps_original_default_outbound(self):
        profile = runtime.config(False)
        self.assertEqual("proxy", profile["outbounds"][0]["tag"])
        self.assertFalse(any(outbound["tag"] == "external-direct" for outbound in profile["outbounds"]))
        with patch.object(runtime, "REAL_DNS", False), patch.object(runtime, "real_dns_response") as relay:
            self.assertTrue(runtime.dns_response(question("example.com")).endswith(bytes([198, 51, 100, 7])))
            relay.assert_not_called()

    def test_encrypted_relay_checks_certificate_endpoint_status_and_dns_reply(self):
        query = question("example.com")
        reply = b"\x12\x34\x81\x80" + bytes(8)
        with patch.object(runtime.http.client, "HTTPSConnection") as factory:
            response = factory.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "application/dns-message"
            response.read.return_value = reply
            self.assertEqual(reply, runtime.real_dns_response(query))
            self.assertEqual("1.1.1.1", factory.call_args.args[0])
            self.assertTrue(factory.call_args.kwargs["context"].check_hostname)
            self.assertEqual(query, factory.return_value.request.call_args.kwargs["body"])
            response.status = 403
            with self.assertRaises(ValueError):
                runtime.real_dns_response(query)
            response.status = 200
            response.read.return_value = b"\0\0" + reply[2:]
            with self.assertRaises(ValueError):
                runtime.real_dns_response(query)


if __name__ == "__main__":
    unittest.main()
