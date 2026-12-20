import tempfile
import unittest
import uuid
from pathlib import Path

from check_ios_packet_bridge_receipt import verify


class SimulatorReceiptTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.token = str(uuid.uuid4()).upper()
        self.done = self.root / ('hev-' + self.token + '.done')
        self.done.write_text(self.token)
        self.transfer = (
            'HEV_TCP_VERIFIED download=8388608 upload=8388608 readPauseMs=0 windowWaits=0\n'
            'PASS bulk integrity: 8 MiB download 0.6s, 8 MiB upload 1.0s\n'
            'PASS shipped HEV: IPv6 TCP exact target and nonce through IPv4 SOCKS and AF_INET6 packetFlow\n'
            'PASS shipped HEV: IPv6 UDP exact target and nonce through IPv4 SOCKS and AF_INET6 packetFlow\n'
            'PASS shipped HEV: packetFlow -> owned datagram bridge -> HEV TCP -> loopback SOCKS -> packetFlow; clean shutdown\n')
        self.sessions = ''.join(f'IOS_HEV_MEMORY phase=active sessions={n} rssBytes=1024\n'
                                for n in (1, 8, 16, 24))
        self.sessions += ('IOS_HEV_MEMORY phase=stopped sessions=0 rssBytes=1024\n'
                          'PASS 24 concurrent ordinary TCP sessions held through exact 1 KiB requests and 64 KiB responses\n')
        self.end = f'HEV_IOS_SIMULATOR_PACKET_BRIDGE_PASS\nHEV_OUTPUT_END={self.token}\n'
        self.exit = 'PROBE_PROCESS_EXIT=status-0\n'
        self.full = (self.transfer + self.transfer.replace('readPauseMs=0', 'readPauseMs=300')
                     + self.sessions + self.end + self.exit)

    def test_complete_modes(self):
        verify(self.full, self.root, self.token, True)
        verify((self.transfer + self.end + self.exit).replace('\n', '\r\n'), self.root, self.token, False)

    def test_zero_launcher_exit_with_abrupt_end_after_one_or_sixteen_sessions(self):
        for n in (1, 16):
            with self.subTest(n=n), self.assertRaises(ValueError):
                last = self.full.index('\n', self.full.index(f'active sessions={n} '))
                verify(self.full[:last + 1] + self.exit, self.root, self.token, True)

    def test_acknowledgement_does_not_replace_payload_or_lifecycle_checks(self):
        for original, changed in [('readPauseMs=300', 'readPauseMs=0'), ('8388608', '8388607'),
                                  ('IPv6 UDP', 'IPv6 TCP'), ('PASS 24', 'PASS 23'),
                                  ('active sessions=16', 'active sessions=17'),
                                  ('stopped sessions=0', 'stopped sessions=1'),
                                  (self.end, self.end * 2), (self.token, str(uuid.uuid4())),
                                  (self.exit, 'FAIL\n' + self.exit), ('status-0', 'status-1')]:
            with self.subTest(change=original), self.assertRaises(ValueError):
                verify(self.full.replace(original, changed, 1), self.root, self.token, True)

    def test_complete_log_with_missing_or_stale_app_confirmation(self):
        self.done.rename(self.done.with_suffix('.ready'))
        with self.assertRaisesRegex(ValueError, 'Missing app acknowledgement'):
            verify(self.full, self.root, self.token, True)
        self.done.write_text(str(uuid.uuid4()).upper())
        with self.assertRaisesRegex(ValueError, 'Missing app acknowledgement'):
            verify(self.full, self.root, self.token, True)


if __name__ == '__main__':
    unittest.main()
