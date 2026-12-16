"""Loopback-only checks for the Wintun ABBA and SWEEP fixtures. No adapter or VPN."""
from contextlib import contextmanager, ExitStack
from copy import deepcopy
import multiprocessing as mp
import os
import socket
import time
import unittest
from unittest.mock import patch

import report_udp_sender as report
import runtime_udp_downlink as udp
import runtime_udp_phase as phase
import runtime_udp_spawn as spawn
import runtime_udp_sustained as load
import runtime_smoke as smoke
from test_report_udp_sender import measured
from test_report_udp_sustained import traced

NONCE = bytes(range(16))


@contextmanager
def pair(mode=phase.ABBA):
    with ExitStack() as stack:
        stack.enter_context(load.duration(phase.LENGTH[mode]))
        # A TCP ephemeral port can already be occupied on UDP. Reuse
        # the same paired reservation and retry rules as the live origin.
        proxy, origin = smoke.socks_datagram_pair("127.0.0.1", None)
        server = stack.enter_context(proxy).socket
        relay = stack.enter_context(origin).socket
        local = server.getsockname()
        relay.setblocking(False)
        stack.enter_context(socket.create_connection(local, timeout=2))
        accepted = stack.enter_context(server.accept()[0])
        control = spawn.Association()
        stack.callback(control.close)
        if not control.control_open(accepted, local[0]):
            raise AssertionError("Expected initial control")
        stack.callback(control.control_close, accepted)
        endpoint = udp.Endpoint(smoke.IPV6_PAYLOAD_TARGET, local[0], relay, control)
        client = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        client.bind((local[0], 0))
        client.settimeout(2)
        control.qualify(relay, client.getsockname())
        yield endpoint, client


def exercise(test, full=False, mode=phase.ABBA):
    """The full local control can be invoked explicitly outside CI."""
    with pair(mode) as (endpoint, client):
        peer = client.getsockname()
        header = endpoint.header()
        sender = udp.Sender(trace=True, phase_arm=mode)
        with spawn.session(endpoint, peer, NONCE, mode) as live:
            test.assertEqual(live.sent, 0)
            test.assertIsNone(live.end)
            test.assertEqual(len(live.began), 0)
            with test.assertRaises(IndexError):
                live.began[0]
            start = time.perf_counter()
            live.start(start)
            end = udp.COUNT if full else 64
            for number in range(end):
                packet, address = client.recvfrom(2048)
                stamp = time.perf_counter()
                test.assertTrue(address == endpoint.relay.getsockname())
                test.assertTrue(packet == header + udp.payload(NONCE, number))
                # As in the production fixture, reads must never see a
                # capacity in place of the published group count.
                test.assertLess(number // udp.BURST, len(live.began))
                test.assertLessEqual(live.began[number // udp.BURST], stamp)
                test.assertGreaterEqual(live.sent + 1, number + 1)
            live.finish(sender)
            test.assertIsNone(sender.error)
            test.assertGreaterEqual(sender.sent, end)
            test.assertEqual(sender.sent, len(sender.completed))
            test.assertEqual(sender.sent, len(sender.began)*udp.BURST)
            test.assertTrue(all(b-a >= .03125-1e-8 for a,b in zip(sender.began, sender.began[32:])))
            test.assertTrue(all(t >= start+phase.deadline(i*udp.BURST, mode)
                                for i,t in enumerate(sender.began)))
            test.assertTrue(all(b >= a for a,b in zip(sender.completed, sender.completed[1:])))
            count = len(sender.began)
            test.assertTrue(sender.completed.readonly and sender.began.readonly)
            test.assertEqual(live.receipt["shared_bytes"], spawn.Layout(mode).size)
            if full:
                observed = phase.summarize(start, sender.completed, mode)
        with test.assertRaises(ValueError):
            len(sender.completed)
        with test.assertRaises(ValueError):
            len(sender.began)
        test.assertTrue(all(live.receipt[k] for k in ("joined","channels_closed","resources_closed","socket_closed")))
        test.assertEqual(live.receipt["completion_count"], sender.sent)
        test.assertEqual(live.receipt["group_count"], count)
        test.assertEqual(live.receipt["end_ms"], (sender.end-start)*1000)
        # Releasing the duplicate must not close the parent's socket.
        endpoint.verify_peer(peer)
        endpoint.relay.sendto(b"parent", peer)
        if full:
            test.assertEqual(client.recv(100), b"parent")
            return live.receipt, [phase.seconds_in_band(w) for w in observed["windows"]]


def receipt(*, hour=False):
    with patch("test_report_udp_sustained.traced", return_value=traced()):
        d = measured(hour=hour)
    d["sender_process"] = "spawn"
    d["udp"]["sender_probe"]["spawn"] = dict(
        joined=True, channels_closed=True, socket_closed=True, resources_closed=True,
        group_count=92160, completion_count=737280, cpu_s=4., end_ms=179999.,
        parent_handles_before=60, parent_handles_after=60, handles_before=32, handles_after=30)
    if hour:
        d["udp"]["sender_probe"]["spawn"].update(
            group_count=1843200, completion_count=14745600, end_ms=3599999., shared_bytes=132710424)
    d["passed"] = load.assess(d, 3600 if hour else 180)
    return d


class Spawn(unittest.TestCase):
    def test_exact_profiles_and_explicit_flag(self):
        for flag, enabled in (("0", False), ("1", True)):
            with patch.dict(os.environ, {spawn.FLAG:flag}):
                for profile in (*phase.ABBA_PROFILES, *phase.SWEEP_PROFILES):
                    self.assertIs(spawn.requested(profile), enabled)
                if enabled:
                    for profile in ("checkpoint60-ipv6", "portable60-ipv6", "portable60sweep-ipv4",
                                    "checkpoint60sweep-ipv4", "pilot-ipv4", "hour-ipv6", None):
                        with self.assertRaises(ValueError):
                            spawn.requested(profile)
        with patch.dict(os.environ, {spawn.FLAG:"true"}), self.assertRaises(ValueError):
            spawn.requested("checkpointabba-ipv6")

    def test_real_spawn_clocks_payload_ownership_and_cancellation(self):
        for mode in (phase.ABBA, phase.SWEEP):
            exercise(self, mode=mode)

    def test_sweep_rejects_mismatched_clocks_and_truncated_mapping(self):
        with pair() as (endpoint, client):
            with self.assertRaises(ValueError), spawn.session(endpoint, client.getsockname(), NONCE, phase.SWEEP):
                self.fail("mismatched parent duration")
        with self.assertRaises(ValueError):
            spawn.Layout("B")
        with self.assertRaises(ValueError):
            spawn.Clock(memoryview(bytearray(16)), None, spawn.Layout(phase.SWEEP))

    def test_sweep_clock_is_one_allocation_with_readonly_prefixes(self):
        layout = spawn.Layout(phase.SWEEP)
        self.assertEqual((layout.seconds, layout.packets, layout.groups, layout.size),
                         (3600, 14745600, 1843200, 132710424))
        with memoryview(bytearray(8*16)).cast("d") as words:
            stamps = spawn.Prefix(words, mp.get_context("spawn").Lock(), 0, 3, 10)
            stamps.append(1.)
            stamps.append(2.)
            with stamps.view() as written:
                self.assertIs(written.obj, words.obj)
                self.assertEqual(list(written), [1., 2.])
                with self.assertRaises(TypeError):
                    written[0] = 3.
                with self.assertRaises(IndexError):
                    written[2]

    def test_full_hour_replay_needs_every_group_and_interval(self):
        d = receipt(hour=True)
        self.assertTrue(d["passed"])
        original = d["udp"]["sender_probe"]["spawn"]
        summary, *_ = report.rows(d, "7", "windows-2025")
        self.assertEqual(summary[0]["phase_windows"], 720)
        self.assertTrue(summary[0]["passed"])
        for key in ("group_count", "completion_count", "shared_bytes", "end_ms"):
            value = original.pop(key)
            self.assertFalse(spawn.valid(d))
            original[key] = value - 1
            self.assertFalse(spawn.valid(d))
            original[key] = value
        d["phase_arm"] = phase.ABBA
        self.assertFalse(spawn.valid(d))
        d["phase_arm"] = phase.SWEEP
        d["udp"]["phase"]["windows"][-1]["delta_ms"][:2] = [0., 0.]
        d["udp"]["phase"]["observed"] = d["udp"]["checks"]["phase_observed"] = False
        d["passed"] = load.assess(d, 3600)
        self.assertFalse(d["passed"])
        summary, *_ = report.rows(d, "7", "windows-2025")
        self.assertEqual(summary[0]["failed_windows"], 1)

    def test_control_error_and_close_stop_live_sender(self):
        for revoke in ("close", "bad-control"):
            with pair() as (endpoint, client):
                state = endpoint.control
                sender = udp.Sender(trace=True, phase_arm=phase.ABBA)
                with spawn.session(endpoint, client.getsockname(), NONCE) as live:
                    live.start(time.perf_counter())
                    client.recv(2048)
                    if revoke == "close":
                        state.control_close(next(iter(state.controls)))
                    else:
                        state.accept("udp", 0, b"", 0, b"", endpoint.address)
                    deadline = time.perf_counter()+2
                    while live.end is None and time.perf_counter()<deadline:
                        time.sleep(.005)
                    self.assertIsNotNone(live.end)
                    live.finish(sender)
                self.assertEqual(sender.error, "AssertionError")
                self.assertLess(sender.sent, udp.COUNT)
                self.assertGreater(sender.sent, 0)

    def test_no_second_controller_and_no_foreign_peer_or_port(self):
        with pair() as (endpoint, client):
            peer = client.getsockname()
            with self.assertRaises(AssertionError), spawn.session(endpoint, ("127.0.0.2", peer[1]), NONCE):
                self.fail("foreign peer")
            with self.assertRaises(AssertionError), spawn.session(endpoint, (peer[0], peer[1] ^ 1), NONCE):
                self.fail("unqualified peer port")
            with self.assertRaises(AssertionError):
                endpoint.control.validate(client, peer)
            with self.assertRaises(AssertionError):
                endpoint.control.qualify(endpoint.relay, peer)
            self.assertFalse(endpoint.control.control_open(None, endpoint.address))
            with self.assertRaises(AssertionError), spawn.session(endpoint, peer, NONCE):
                self.fail("changed controls")

    def test_real_partial_prefix_and_completion_visibility(self):
        # Capacity is never visible to Receiver.accept. A group can be
        # published before its first send and end after a partial prefix.
        words = [0.] * 12
        lock = mp.get_context("spawn").Lock()
        starts = spawn.Prefix(words, lock, 0, 3, 1)
        ends = spawn.Prefix(words, lock, 1, 4, 8)
        receiver = udp.Receiver(0)
        receiver.accept(udp.payload(NONCE, 0), NONCE, .09, starts)
        self.assertEqual(receiver.bad, 1)
        starts.append(.1)
        receiver.accept(udp.payload(NONCE, 0), NONCE, .11, starts)
        self.assertEqual(receiver.received, 1)
        self.assertEqual(len(ends), 0)
        for t in (.11, .12, .13):
            ends.append(t)
        self.assertEqual(len(ends), 3)
        self.assertEqual(ends[2], .13)
        with self.assertRaises(IndexError):
            ends[3]
        with self.assertRaises(OverflowError):
            starts.append(.2)

    def test_lost_child_is_detected_before_the_load_deadline(self):
        with pair() as (endpoint, client):
            with self.assertRaisesRegex(RuntimeError, "before publishing"):
                with spawn.session(endpoint, client.getsockname(), NONCE) as live:
                    live.worker.terminate()
                    live.worker.join(5)
                    live.check_running()
            self.assertTrue(live.pipe.closed)

    def test_complete_receipt_and_negative_controls(self):
        d = receipt()
        self.assertTrue(d["passed"])
        self.assertTrue(d["udp"]["checks"]["isolated_sender"])
        summary, *_ = report.rows(d, "7", "windows-2025")
        self.assertEqual(summary[0]["sender"], "spawn")
        self.assertTrue(summary[0]["passed"])
        for key in list(d["udp"]["sender_probe"]["spawn"]):
            trial = deepcopy(d)
            del trial["udp"]["sender_probe"]["spawn"][key]
            with self.assertRaises(ValueError, msg=key):
                report.rows(trial, "7", "windows-2025")
            self.assertFalse(load.assess(trial, 180))
        for key, value in (("group_count", 92159), ("completion_count", 737279), ("cpu_s", float("nan")),
                           ("end_ms", 179991.), ("joined", 1), ("handles_before", 0)):
            trial = deepcopy(d)
            trial["udp"]["sender_probe"]["spawn"][key] = value
            self.assertFalse(load.assess(trial, 180))
        trial = deepcopy(d)
        del trial["sender_process"]
        self.assertFalse(load.assess(trial, 180))
        trial = deepcopy(d)
        del trial["udp"]["sender_probe"]["spawn"]
        self.assertFalse(load.assess(trial, 180))
        del d["udp"]["checks"]["isolated_sender"]
        with self.assertRaises(ValueError):
            report.rows(d, "7", "windows-2025")

    def test_existing_phase_gate_cannot_be_substituted(self):
        d = receipt()
        u = d["udp"]
        u["phase"]["windows"][1]["delta_ms"][:2] = [0., 0.]
        u["phase"]["observed"] = u["checks"]["phase_observed"] = False
        d["passed"] = load.assess(d, 180)
        self.assertFalse(d["passed"])
        self.assertTrue(u["checks"]["isolated_sender"])
        summary, *_ = report.rows(d, "7", "windows-2025")
        self.assertFalse(summary[0]["passed"])
        self.assertEqual(summary[0]["failed_windows"], 1)

    def test_setup_error_and_interruption_release_process(self):
        existing = {p.pid for p in mp.active_children()}
        with pair() as (endpoint, client):
            for started in (False, True):
                with self.assertRaisesRegex(RuntimeError, "test interruption"):
                    with spawn.session(endpoint, client.getsockname(), NONCE) as live:
                        if started:
                            live.start(time.perf_counter())
                            client.recv(2048)
                        raise RuntimeError("test interruption")
                self.assertTrue(live.pipe.closed)
                with self.assertRaises(ValueError):
                    live.worker.is_alive()
                self.assertEqual({p.pid for p in mp.active_children()}, existing)


if __name__ == "__main__":
    unittest.main()
