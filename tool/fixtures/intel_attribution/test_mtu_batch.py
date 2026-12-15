"""Offline tests only. Use in-process lwIP, fake sends and local AF_UNIX socketpairs."""
from pathlib import Path
import subprocess
import sys
import unittest

from mtu_batch import FIXTURE, validate
from mtu_hev import replace_once


def smoke_c():
    # Exercise pressure on both the final flush and admission of packet five.
    code = (FIXTURE/'batch-smoke.c').read_text()
    for old, new in [('batch.count == 6', 'batch.count == 2'), ('snd_nxt == 8100', 'snd_nxt == 4100'),
                     ('segments == 9', 'segments == 5'), ('accepted == 8', 'accepted == 4'),
                     ('? 10u : 8u', '? 6u : 4u'), ('remaining six', 'remaining two'),
                     ('test_lwip_pressure (8)', 'test_lwip_pressure (4)'),
                     ('test_lwip_pressure (9)', 'test_lwip_pressure (5)'),
                     ('i <= 8;', 'i <= 4;'), ('append (9, 20, 4)', 'append (5, 20, 4)'),
                     ('check_single (1, 20, 9', 'check_single (1, 20, 5'),
                     ('batch.packets == 9', 'batch.packets == 5'),
                     ('(FV_MTU + 4) * 8', '(FV_MTU + 4) * 4'), ('{4001,4}', '{8001,4}')]:
        if old not in code:
            raise ValueError(f'Unexpected C smoke fixture at {old}')
        code = code.replace(old, new)
    return replace_once(code, '    test_lwip ();', '''    assert (FV_COUNT == 4 && FV_MTU == 8000);
    test_lwip ();''')


def smoke_swift():
    code = (FIXTURE/'swift-smoke.swift').read_text()
    for old, new in [('32020','32012'), ('1...8','1...4'), ('4000','8000'), ('3999','7999'),
                     ('4006','8006'), ('4007','8007'), ('4008','8008'), ('0..<9','0..<5'),
                     ('== 10','== 6'), ('8 x 8000','4 x 8000')]:
        if old not in code:
            raise ValueError(f'Unexpected Swift smoke fixture at {old}')
        code = code.replace(old, new)
    # Preload the socket while start() is on the bridge queue. A single
    # dispatch turn must not exceed 256 packets or strand the next groups.
    code = replace_once(code, '    var received = 0', '''    var received = 0
    var preload: (() -> Void)?''')
    code = replace_once(code, '-> Void) {}', '-> Void) { preload?() }')
    return replace_once(code, '        let member = Data([0, 40]) + udp6', '''
        let member = Data([0, 40]) + udp6
        let compact = Data("FVB1".utf8) + member + member + member + member
        reject(compact, mtu: 4000)
        let backlog = LocalFlow()
        let burst = try TunnelPacketBridge(flow: backlog, mtu: 8000) { backlog.failed.signal() }
        var frames: [Data] = []
        for i in 0..<66 {
            var group = Data("FVB1".utf8)
            for j in 0..<4 {
                var packet = udp6
                packet[38] = UInt8(i)
                packet[39] = UInt8(j)
                group += Data([0, 40]) + packet
                backlog.expected.append((packet, AF_INET6))
            }
            frames.append(group)
        }
        backlog.preload = { [fd = burst.workerDescriptor] in
            for frame in frames { put(frame, on: fd) }
        }
        burst.start()
        precondition(backlog.done.wait(timeout: .now() + 3) == .success)
        precondition(burst.statistics().downPackets == 264)
        precondition(backlog.failed.wait(timeout: .now()) == .timedOut)
        burst.shutdown()''')


def smoke(src, archive, bridge, out):
    out.mkdir(parents=True, exist_ok=True)
    (out/'batch-smoke.c').write_text(smoke_c())
    (out/'swift-smoke.swift').write_text(smoke_swift())
    (out/'offline-smoke.sh').write_bytes((FIXTURE/'offline-smoke.sh').read_bytes())
    subprocess.run(['bash', FIXTURE/'test-scheduler.sh', src, archive, out], check=True, timeout=90)
    subprocess.run(['bash', out/'offline-smoke.sh', src, archive, bridge, out], check=True, timeout=90)


class BatchTest(unittest.TestCase):
    def test_receipts(self):
        trial = dict(phase='first_connection', down_packets=16, tunnel_mtu=8000,
                     tcp_client_snd_mss=7960, verified_bytes=40000,
                     tcp_client_kernel_rx_bytes=40000, failed=False)
        stats = dict(packets=12, bytes=48000, datagrams=4, groups=3, fallbacks=1,
                     aborts=0, waits=7, recoveries=1, cancelled=0)
        result = validate(stats, trial)
        self.assertEqual(result['grouped_packets'], 11)
        self.assertEqual(result['datagrams_saved'], 8)
        for key, value in [('packets',14), ('packets',6), ('aborts',1), ('cancelled',1),
                           ('recoveries',0), ('groups',0), ('bytes',0), ('fallbacks',-1)]:
            with self.assertRaises(ValueError):
                validate({**stats, key:value}, trial)
        with self.assertRaises(ValueError):
            validate(stats, dict(trial, tcp_client_kernel_rx_bytes=39999))

    def test_adapted_bounds(self):
        self.assertIn('test_lwip_pressure (5)', smoke_c())
        self.assertIn('group.count == 32012', smoke_swift())


if __name__ == '__main__':
    if len(sys.argv) == 5:
        smoke(*(Path(p).resolve() for p in sys.argv[1:]))
        del sys.argv[1:]
    unittest.main()
