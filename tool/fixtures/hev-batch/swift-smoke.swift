import Foundation
import Darwin

// Only a local datagram socketpair is opened. No tunnel, HEV or network.
private final class LocalFlow: TunnelPacketFlow, @unchecked Sendable {
    var expected: [(Data, Int32)] = []
    var received = 0
    let done = DispatchSemaphore(value: 0)
    let failed = DispatchSemaphore(value: 0)

    func readPackets(completionHandler: @escaping @Sendable ([Data], [NSNumber]) -> Void) {}
    func writePackets(_ packets: [Data], withProtocols protocols: [NSNumber]) -> Bool {
        precondition(packets.count == protocols.count && packets.count <= 256)
        for (packet, family) in zip(packets, protocols) {
            precondition(received < expected.count)
            precondition(expected[received].0 == packet && expected[received].1 == family.int32Value)
            received += 1
        }
        if received == expected.count { done.signal() }
        return true
    }
}

@main
private struct SmokeTest {
    static func put(_ frame: Data, on fd: Int32) {
        let n = frame.withUnsafeBytes { Darwin.send(fd, $0.baseAddress, $0.count, 0) }
        precondition(n == frame.count, "AF_UNIX send failed, errno=\(errno)")
    }

    static func main() throws {
        let group = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
        precondition(group.count == 32020)
        let flow = LocalFlow()
        for i in 1...8 {
            var payload = Data(repeating: UInt8(i), count: 4000)
            payload[0] = i % 2 == 1 ? 0x45 : 0x60
            flow.expected.append((payload, i % 2 == 1 ? AF_INET : AF_INET6))
        }
        var udp4 = Data(repeating: 0x33, count: 4000)
        udp4[0] = 0x45
        udp4[9] = 17
        var udp6 = Data(repeating: 0x99, count: 40)
        udp6[0] = 0x60
        udp6[6] = 17
        flow.expected += [(udp4, AF_INET), (udp6, AF_INET6)]
        let v4 = TunnelPacketBridge.encode(udp4, family: AF_INET, mtu: 4000)!
        let v6 = TunnelPacketBridge.encode(udp6, family: AF_INET6, mtu: 4000)!
        precondition(TunnelPacketBridge.decode(v4, mtu: 4000)!.data == udp4)
        precondition(TunnelPacketBridge.decode(v6, mtu: 4000)!.data == udp6)
        precondition(TunnelPacketBridge.decode(v4, mtu: 3999) == nil)
        precondition(TunnelPacketBridge.decode(group, mtu: 4000) == nil)
        let bridge = try TunnelPacketBridge(flow: flow, mtu: 4000) { flow.failed.signal() }
        defer { bridge.shutdown() }
        bridge.start()
        put(group, on: bridge.workerDescriptor)
        put(v4, on: bridge.workerDescriptor)
        put(v6, on: bridge.workerDescriptor)
        precondition(flow.done.wait(timeout: .now() + 3) == .success)
        precondition(bridge.statistics().downPackets == 10)
        precondition(flow.failed.wait(timeout: .now()) == .timedOut)
        bridge.pause()
        bridge.start()

        func reject(_ frame: Data, mtu: Int = 4000) {
            var packets = [udp6]
            var protos: [NSNumber] = [NSNumber(value: AF_INET6)]
            let ok = frame.withUnsafeBytes {
                TunnelPacketBridge.decodeGroup($0, mtu: mtu, packets: &packets, protocols: &protos)
            }
            precondition(!ok && packets == [udp6] && protos == [NSNumber(value: AF_INET6)])
        }
        reject(group, mtu: 3999)
        reject(group + Data([0]))
        reject(group.dropLast())
        reject(group.prefix(3))
        reject(group.prefix(4))
        reject(group.prefix(4006)) // A single member must use ordinary framing.
        var bad = group
        bad[0] = 0
        reject(bad)
        bad = group
        bad[4008] = 0x50 // Bad version on second member.
        reject(bad)
        bad = group
        bad[4006] = 0
        bad[4007] = 0
        reject(bad)
        bad[4006] = 0xff
        bad[4007] = 0xff
        reject(bad)
        let member = Data([0, 40]) + udp6
        var tooMany = Data("FVB1".utf8)
        for _ in 0..<9 { tooMany += member }
        reject(tooMany)
        put(tooMany, on: bridge.workerDescriptor)
        precondition(flow.failed.wait(timeout: .now() + 3) == .success)
        precondition(bridge.statistics().downPackets == 10 && flow.received == 10)
        bridge.shutdown()
        print("PASS Swift bridge: C 8 x 4000 frame, order, IPv4/IPv6 UDP singles, MTU, malformed/truncated groups, rollback, restart")
    }
}
