"""Offline checks for physical iOS UDP captures. No phone or SDK required."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import plistlib
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent / 'fixtures'))
import ios_udp
import ios_udp_device as device


def receipts(cpu=30):
    def metrics(packets, seconds):
        return dict(sent=packets, received=packets, seconds=seconds, bytes=packets*1280,
                    cpu_pct=cpu+20, origin_cpu_pct=10, client_cpu_pct=10, remaining_cpu_pct=cpu,
                    hev_cpu_pct=8, peak_rss_bytes=100, rss_bytes=90, footprint_bytes=70,
                    peak_footprint_bytes=80, mbit_s=41.94304, offered_mbit_s=41.94304,
                    max_gap_ms=7, duplicates=0, reordered=0, bad_packets=0, control_packets=0)
    total = dict(metrics(245760,60), passed=True, lost=0, unsent=0, clock_groups=32,
                 timed_out=False, drain_ms=1, missing_ranges=0, first_missing=-1, last_missing=-1,
                 longest_missing=0, planned_packets=245760, planned_seconds=60, sender_seconds=60,
                 sender_failed=False, sent_by_100ms=[409, 410, 409, 410, 410]*120)
    phases = ['entry','active','begin','xray_start','xray_ready','first_request','first_response']
    lines = [f'DEVICE_EVENT={name},{i},0' for i,name in enumerate(phases)]
    lines.append('IOS_UDP_READY mtu=1500 setup_ns=0')
    lines.extend('FV_UDP_VIDEO_WINDOW='+json.dumps(dict(metrics(20480,5), window=i+1)) for i in range(12))
    lines.extend(['FV_UDP_VIDEO='+json.dumps(total),
                  'FV_UDP_XRAY_BEFORE=outbound>>>loopback>>>traffic>>>downlink>>>36',
                  'FV_UDP_XRAY_BEFORE=inbound>>>hev>>>traffic>>>downlink>>>60',
                  'FV_UDP_XRAY_AFTER=outbound>>>loopback>>>traffic>>>downlink>>>314572836',
                  'FV_UDP_XRAY_AFTER=inbound>>>hev>>>traffic>>>downlink>>>317030460',
                  'IOS_UDP_TAIL={"seconds":2.1,"unexpected":0}',
                  'IOS_UDP_FINISHED','DEVICE_EVENT=done,62010,0'])
    return lines


def snapshots(procs):
    return ['DEVICE_ARM=p1'] + ['DEVICE_STATE=0,false']*13 + [
        'DEVICE_GO='+json.dumps(dict(gomaxprocs=procs, gogc=10, gc_cycles=i, memory_limit_bytes=30*1024**2))
        for i in range(13)]


class DeviceTest(unittest.TestCase):
    def check(self, lines):
        with tempfile.TemporaryDirectory() as d, redirect_stdout(io.StringIO()):
            path = Path(d)/'trial.log'
            path.write_text('\n'.join(lines))
            passed = device.analyze(path)
            return passed, json.loads(path.with_suffix('.json').read_text())

    def test_isolated_app_and_simulator(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            device.prepare(folder)
            code = (folder/'main.swift').read_text()
            info = plistlib.loads((folder/'Probe.app/Info.plist').read_bytes())
            self.assertEqual(info['CFBundleIdentifier'], 'dev.tfox.fvOwnedUdpDec15')
            self.assertIn('UIApplicationSceneManifest', info)
            self.assertIn('|| targetEnvironment(simulator) || !arch(arm64)', code)
            self.assertIn('!targetEnvironment(simulator)', ios_udp.generate())
            self.assertEqual(code.count('UIApplicationMain('), 1)
            self.assertNotIn('XRaySetProbePolicy', code)
            self.assertNotIn('NETunnelProviderManager', code)
            self.assertIn('socketpair(AF_UNIX', code)
            self.assertIn('XRaySetProbePolicy', device.generate(True))

    def test_exact_delivery_and_cpu(self):
        self.assertTrue(self.check(receipts())[0])
        ok, result = self.check(receipts(50))
        self.assertFalse(ok)
        self.assertEqual(result['cpu']['raw_peak'], 50)
        self.assertEqual(result['path']['packet_counts']['client_verified'],245760)

    def test_background_or_incomplete(self):
        for lines in (receipts()[:-1], receipts()+['DEVICE_EVENT=inactive,62011,0'],
                      receipts()+['IOS_UDP_FAILED bad state']):
            with self.assertRaises(ValueError):
                self.check(lines)

    def test_cpu_and_counter_mismatch(self):
        with self.assertRaises(ValueError):
            self.check([l.replace('"cpu_pct": 50', '"cpu_pct": 55') for l in receipts()])
        self.assertFalse(self.check([l.replace('314572836', '314571556') for l in receipts()])[0])

    def test_diagnostic_snapshot(self):
        self.assertTrue(self.check(receipts()+snapshots(1))[0])
        with self.assertRaises(ValueError):
            self.check(receipts()+snapshots(2))
        with self.assertRaises(ValueError):
            self.check(receipts()+snapshots(1)[:-1])


if __name__ == '__main__':
    unittest.main()
