"""Generate one disposable fanout fixture from the existing embedded UDP test."""
from pathlib import Path
import sys


def generate(text, batch):
    if batch not in (5, 10):
        raise ValueError('Expected HEV batch 5 or 10')

    def replace(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError(f'Unexpected embedded UDP anchor: {old!r}')
        text = text.replace(old, new)

    replace('let limit = family == AF_INET6 ? 3952 : 3972', r'''let maximum = hev_socks5_tunnel_flutter_vless_max_mtu()
        print("HEV_MAX_MTU=\(maximum)")
        guard let mtu = Int(ProcessInfo.processInfo.environment["FV_UDP_MTU"] ?? ""),
              (mtu == 4000 || mtu == 8000), maximum == UInt32(mtu) else {
            throw ProbeError("HEV capability differs from test MTU")
        }
        let limit = mtu - (family == AF_INET6 ? 48 : 28)''')
    replace('guard (1...limit).contains(requestBytes), (1...limit).contains(replyBytes) else { throw ProbeError("payload exceeds MTU 4000") }',
            'guard requestBytes == limit, replyBytes == limit else { throw ProbeError("expected maximum UDP payload") }')
    replace('MTU=4000 REQUEST=', r'MTU=\(mtu) REQUEST=')
    replace('flow: flow, mtu: 4000', 'flow: flow, mtu: mtu')
    replace('          mtu: 4000', r'          mtu: \(mtu)')
    replace('          task-stack-size: 86016',
            f'          task-stack-size: 86016\n          udp-copy-buffer-nums: {batch}')
    replace('        bridge.start()', '''        let workerCPU = PacketBridgeProbe.ThreadCPU()
        bridge.start()''')
    replace('            let code = runProbeWorker(bridge, config: configuration)',
            '''            workerCPU.start()
            let code = runProbeWorker(bridge, config: configuration)
            workerCPU.stop()''')
    replace('        defer {\n            bridge.pause()', '''        var shutdownStarted = false
        func shutdownWorker() {
            if shutdownStarted { return }
            shutdownStarted = true
            bridge.pause()''')
    anchor = '        func receiveUDP(_ stage: String,'
    replace(anchor, '        defer { shutdownWorker() }\n' + anchor)
    replace('guard received == reply else', 'guard response.count == mtu, received == reply else')
    anchor = '        print("PASS embedded UDP mode='
    replace(anchor, f'''        let exercise = env["FV_UDP_PRESSURE"] == "1" ? runPressure : runFanout
        try exercise(flow, origin.fd, source, target, peerPort, workerCPU, mtu, {batch}, mode, shutdownWorker)
''' + anchor)
    anchor = '@main\nprivate struct EmbeddedUDPProbe'
    replace(anchor, Path(__file__).with_suffix('.swift').read_text() + '\n' +
            Path(__file__).with_name('mtu_pressure.swift').read_text() + '\n' + anchor)
    return text


if __name__ == '__main__':
    source, output = map(Path, sys.argv[1:3])
    if source.resolve() == output.resolve():
        raise ValueError('Use a disposable output file')
    output.write_text(generate(source.read_text(), int(sys.argv[3])))
