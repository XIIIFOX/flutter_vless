import copy
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import android_vless_resources as resources


def counter_reply(index="07", name="tun0", row_name=None, byte_count=6000, inode="21:38823"):
    payload = f"  {row_name or name}:{byte_count} 8 0 0 0 0 0 0 9000 9 1 2 0 0 0 0"
    return "\n".join(("2.550", name, inode, index, payload))


def resource_row(uptime, packet_count, cpu_ticks, tcp_errors=0, offset_ms=75):
    workers = {name: {"pid": index + 10, "start_ticks": 82, "cpu_ticks": cpu_ticks,
                      "cpu_one_vcpu_pct": 5.0}
               for index, name in enumerate(resources.WORKERS)}
    return {"guest_uptime_ms": uptime, "ticks_per_second": 100, "workers": workers,
            "tun": {"ifname": "tun0", "ifindex": 7, "sysfs_identity": "21:38823",
                    "guest_uptime_ms": uptime + offset_ms,
                    "worker_pid": workers["libtun2socks.so"]["pid"], "worker_start_ticks": 82,
                    "rx": {"bytes": 600 * packet_count, "packets": packet_count, "errors": tcp_errors, "dropped": 0},
                    "tx": {"bytes": 800 * packet_count, "packets": packet_count, "errors": 0, "dropped": 0}}}


class TunCountersTest(unittest.TestCase):
    def test_counters_bound_to_the_same_named_interface_and_index(self):
        worker = {"pid": 53, "start_ticks": 88}
        actual = resources.parse_tun_snapshot(counter_reply(), worker)
        self.assertEqual((actual["ifname"], actual["ifindex"]), ("tun0", 7))
        self.assertEqual(actual["sysfs_identity"], "21:38823")
        self.assertEqual((actual["worker_pid"], actual["worker_start_ticks"]), (53, 88))
        self.assertEqual(actual["guest_uptime_ms"], 2550)
        self.assertEqual(actual["rx"], {"bytes": 6000, "packets": 8, "errors": 0, "dropped": 0})
        self.assertEqual(actual["tx"], {"bytes": 9000, "packets": 9, "errors": 1, "dropped": 2})
        self.assertIsNone(resources.parse_tun_snapshot(counter_reply(index="0"), worker))
        self.assertIsNone(resources.parse_tun_snapshot(counter_reply(row_name="tun8"), worker))
        self.assertIsNone(resources.parse_tun_snapshot(counter_reply(name="eth0"), worker))
        self.assertIsNone(resources.parse_tun_snapshot(counter_reply(inode="21:0"), worker))
        self.assertIsNone(resources.parse_tun_snapshot(counter_reply(byte_count=-1), worker))
        self.assertIsNone(resources.parse_tun_snapshot(counter_reply(byte_count=True), worker))
        self.assertIsNone(resources.parse_tun_snapshot(counter_reply() + " 0", worker))
        ipv4 = resources.parse_tun_snapshot(counter_reply(index=""), worker)
        self.assertIsNone(ipv4["ifindex"])
        self.assertEqual(ipv4["sysfs_identity"], "21:38823")

    def test_counter_access_failure_leaves_worker_sample_available(self):
        row = resource_row(1000, 0, 20)
        base = ["adb", "-s", "emulator-5554", "shell"]
        with patch.object(resources.subprocess, "check_output",
                          side_effect=subprocess.TimeoutExpired("adb", timeout=1.5)) as adb:
            self.assertIsNone(resources.read_owned_tun(base, row))
        self.assertIn("run-as", adb.call_args.args[0][-1])
        self.assertIn("fdinfo", adb.call_args.args[0][-1])
        self.assertIn("/proc/net/dev", adb.call_args.args[0][-1])
        self.assertIn("libtun2socks.so", row["workers"])
        with patch.object(resources.subprocess, "check_output") as adb:
            self.assertIsNone(resources.read_owned_tun(base, {"workers": {}}))
        adb.assert_not_called()

    def test_guest_probe_requires_a_unique_owned_fd_and_process_birth(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            proc = root / "proc"
            pid = proc / "53"
            (pid / "fdinfo").mkdir(parents=True)
            (pid / "ns").mkdir()
            (proc / "self" / "ns").mkdir(parents=True)
            (pid / "ns" / "net").symlink_to("net:[4026531993]")
            (proc / "self" / "ns" / "net").symlink_to("net:[4026531993]")
            state = " ".join(["S"] + ["0"] * 18 + ["88"])
            (pid / "stat").write_text(f"53 (a worker with ) spaces) {state}\n")
            (pid / "fdinfo" / "6").write_text("pos:\t0\niff:\ttun0\n")
            (proc / "uptime").write_text("2.550 0.000\n")
            (proc / "net").mkdir()
            (proc / "net" / "dev").write_text("\n".join(
                (counter_reply().splitlines()[-1], counter_reply(row_name="tun01").splitlines()[-1])) + "\n")
            ipv6 = (proc / "net" / "if_inet6")
            ipv6.write_text("fe800000000000000000000000000001 07 40 20 80 tun0\n"
                            "fd260000000000000000000000000001 07 80 00 80 tun0\n"
                            "fe800000000000000000000000000002 12 40 20 80 tun01\n")
            stat = root / "stat"
            stat.write_text("#!/bin/sh\nprintf '%s\\n' '21:38823'\n")
            stat.chmod(0o700)
            env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}")
            probe = resources.TUN_COUNTER_SHELL.replace("/proc/", f"{proc}/")
            owner = resources.TUN_OWNER_SHELL.replace("/proc/", f"{proc}/")

            def execute(birth):
                return subprocess.run(["/bin/sh", "-c", probe, "sh", "53", resources.PACKAGE, owner, birth],
                                      text=True, capture_output=True, env=env)

            result = execute("88")
            self.assertEqual(result.returncode, 0, result.stderr)
            tun = resources.parse_tun_snapshot(result.stdout, {"pid": 53, "start_ticks": 88})
            self.assertEqual(tun["ifindex"], 7)
            self.assertEqual(tun["guest_uptime_ms"], 2550)
            self.assertNotEqual(execute("89").returncode, 0)
            ipv6.write_text("fd260000000000000000000000000001 08 80 00 80 tun0\n"
                            "fe800000000000000000000000000002 12 40 20 80 tun0\n")
            self.assertNotEqual(execute("88").returncode, 0)
            ipv6.unlink()
            result = execute("88")
            self.assertEqual(result.returncode, 0, result.stderr)
            ipv4 = resources.parse_tun_snapshot(result.stdout, {"pid": 53, "start_ticks": 88})
            self.assertIsNone(ipv4["ifindex"])
            self.assertEqual(ipv4["sysfs_identity"], "21:38823")
            stat.write_text(f"""#!/bin/sh
if [ -e '{root}/first-stat' ]; then
    printf '%s\\n' '21:38824'
else
    touch '{root}/first-stat'
    printf '%s\\n' '21:38823'
fi
""")
            self.assertNotEqual(execute("88").returncode, 0)
            stat.write_text("#!/bin/sh\nprintf '%s\\n' '21:38823'\n")
            (pid / "fdinfo" / "7").write_text("pos:\t0\niff:\ttun9\n")
            self.assertNotEqual(execute("88").returncode, 0)

    def test_normalizes_matching_process_cpu_to_rx_and_tx_packet_deltas(self):
        before = resource_row(1000, 10, 100)
        after = resource_row(6020, 20, 130, tcp_errors=1, offset_ms=85)
        resources.tun_interval(before, after)
        interval = after["tun"]["interval"]
        self.assertEqual(interval["elapsed_ms"], 5030)
        self.assertEqual(interval["rx"], {"bytes": 6000, "packets": 10, "errors": 1, "dropped": 0})
        self.assertEqual(interval["tx"], {"bytes": 8000, "packets": 10, "errors": 0, "dropped": 0})
        self.assertEqual(interval["cpu_ns_per_packet"]["libtun2socks.so"], 15_000_000)
        self.assertEqual(interval["cpu_ns_per_packet"]["combined"], 45_000_000)
        report = resources.load_tun_metrics([before, after], {"started_ms": 1000, "elapsed_ms": 5105})
        self.assertEqual(report["samples_with_owned_tun"], 2)
        self.assertEqual(report["load_intervals"], 1)
        self.assertEqual(report["load_normalized_cpu_intervals"], 1)
        self.assertEqual(report["load_interval_ms"], 5030)
        self.assertEqual(report["load_sampled_counters"]["rx"]["bytes"], 6000)
        self.assertEqual(resources.load_tun_metrics([before, after], {})["load_intervals"], 0)

    def test_never_normalizes_an_interface_replacement_reset_or_unaligned_sample(self):
        before = resource_row(1000, 10, 100)
        usual = resource_row(6000, 20, 130)
        for field in ("ifindex", "worker_pid", "worker_start_ticks"):
            after = copy.deepcopy(usual)
            after["tun"][field] += 1
            resources.tun_interval(before, after)
            self.assertNotIn("interval", after["tun"], field)
        after = copy.deepcopy(usual)
        after["tun"]["sysfs_identity"] = "21:81"
        resources.tun_interval(before, after)
        self.assertNotIn("interval", after["tun"])
        after = copy.deepcopy(usual)
        after["tun"]["rx"]["packets"] = 0
        resources.tun_interval(before, after)
        self.assertNotIn("interval", after["tun"])
        after = resource_row(6000, 20, 130, offset_ms=600)
        resources.tun_interval(before, after)
        self.assertNotIn("cpu_ns_per_packet", after["tun"]["interval"])
        after = resource_row(6000, 10, 130)
        resources.tun_interval(before, after)
        self.assertNotIn("cpu_ns_per_packet", after["tun"]["interval"])


class TunSmapsTest(unittest.TestCase):
    identity = (10207, 53, 10, 88)
    counters = "Rss: 21016\nPss: 18363\nAnonymous: 9272\nPrivate_Dirty: 9272\nPss_Anon: 9272"

    def test_parser_keeps_five_values_only_for_the_same_owned_process(self):
        reply = f"10207 53 10 88\n{self.counters}\n10207 53 10 88\n"
        self.assertEqual(resources.parse_tun_smaps(reply, self.identity), {
            "state": "ok", "rss_kib": 21016, "pss_kib": 18363, "anonymous_kib": 9272,
            "private_dirty_kib": 9272, "pss_anon_kib": 9272,
        })
        self.assertEqual(resources.parse_tun_smaps(reply.replace("10 88\n", "10 89\n", 1), self.identity),
                         {"state": "identity_unavailable"})
        self.assertEqual(resources.parse_tun_smaps(reply.replace("\nPss_Anon: 9272", ""), self.identity),
                         {"state": "incomplete"})
        self.assertEqual(resources.parse_tun_smaps(reply.replace("\nRss: 21016", "\nRss: 21016\nRss: 21016"),
                                                   self.identity), {"state": "incomplete"})

    def test_guest_probe_rejects_uid_parent_birth_and_executable_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            proc = root / "proc"
            pid = proc / "53"
            pid.mkdir(parents=True)
            uid_fields = "Uid:\t10207\t10207\t10207\t10207\n"
            (pid / "status").write_text(uid_fields)
            binary = root / "libtun2socks.so"
            binary.touch()
            (pid / "exe").symlink_to(binary)
            (pid / "smaps_rollup").write_text("synthetic mapping header\n" +
                                             "\n".join(f"{field} kB" for field in self.counters.splitlines()) +
                                             "\nShared_Dirty: 244 kB\n")
            ident = root / "id"
            ident.write_text("#!/bin/sh\necho 10207\n")
            ident.chmod(0o700)
            env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}")
            probe = resources.TUN_SMAPS_SHELL.replace("/proc/", f"{proc}/")

            def execute(parent=10, start=88):
                state = " ".join(["S", str(parent)] + ["0"] * 17 + [str(start)])
                (pid / "stat").write_text(f"53 (comm with ) spaces) {state}\n")
                reply = subprocess.run(["/bin/sh", "-c", probe, "sh", "53", "10207", "10", "88"],
                                       text=True, capture_output=True, check=True, env=env).stdout
                self.assertNotIn("synthetic mapping header", reply)
                self.assertNotIn("Shared_Dirty", reply)
                return resources.parse_tun_smaps(reply, self.identity)["state"]

            self.assertEqual(execute(), "ok")
            self.assertEqual(execute(parent=11), "identity_unavailable")
            self.assertEqual(execute(start=89), "identity_unavailable")
            (pid / "status").write_text(uid_fields.replace("10207", "10208"))
            self.assertEqual(execute(), "identity_unavailable")
            (pid / "status").write_text(uid_fields)
            (pid / "exe").unlink()
            (pid / "exe").symlink_to(root / "another-executable")
            self.assertEqual(execute(), "identity_unavailable")

    def test_threshold_checkpoint_failure_backoff_and_new_worker(self):
        sampler = resources.TunSmapsSampler()

        def capture(now, rss, birth=88):
            row = resource_row(now, 0, 0)
            row["workers"]["libtun2socks.so"].update(rss_kib=rss, start_ticks=birth)
            return sampler.sample(["adb"], row, 10207)

        with patch.object(resources, "read_tun_smaps", side_effect=[
                {"state": "ok"}, {"state": "denied"}, {"state": "ok"}, {"state": "ok"}]) as read:
            self.assertEqual(capture(1000, 20000)["trigger"], "start")
            self.assertIsNone(capture(6000, 28191))
            event = capture(11000, 28192)
            self.assertEqual((event["trigger"], event["state"]), ("rss_change", "denied"))
            self.assertIsNone(capture(16000, 30000))
            self.assertEqual(capture(71000, 31000)["trigger"], "checkpoint")
            self.assertEqual(capture(76000, 30000, birth=89)["trigger"], "start")
            self.assertEqual(read.call_count, 4)

    def test_adb_failure_is_an_optional_sample(self):
        with patch.object(resources.subprocess, "check_output",
                          side_effect=subprocess.TimeoutExpired("adb", timeout=1.5)) as adb:
            result = resources.read_tun_smaps(["adb", "shell"], self.identity)
        self.assertEqual(result, {"state": "timeout"})
        self.assertTrue(adb.call_args.args[0][-1].startswith("run-as " + resources.PACKAGE))


if __name__ == "__main__":
    unittest.main()
