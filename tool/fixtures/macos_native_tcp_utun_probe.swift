#if MACOS_HEV_NATIVE_TCP_UTUN
import Foundation
import Darwin
import HevSocks5Tunnel
import CXRay

private let source = "10.0.85.2"
private let target = "192.0.2.1"
private let mtu = 4000

private struct FixtureFailure: Error, CustomStringConvertible {
    let description: String
    init(_ description: String) { self.description = description }
}

private func command(_ executable: String, _ arguments: [String]) throws -> (Int32, String) {
    let process = Process()
    process.executableURL = URL(fileURLWithPath: executable)
    process.arguments = arguments
    process.environment = ["LC_ALL": "C", "PATH": "/usr/bin:/bin:/sbin"]
    let output = Pipe()
    process.standardOutput = output
    process.standardError = output
    try process.run()
    let data = output.fileHandleForReading.readDataToEndOfFile()
    process.waitUntilExit()
    return (process.terminationStatus, String(decoding: data, as: UTF8.self))
}

private func route(_ host: String) throws -> [String: String]? {
    let (status, output) = try command("/sbin/route", ["-n", "get", "-inet", host])
    if status != 0 {
        guard output.contains("not in table") || output.contains("No route to host") else {
            throw FixtureFailure("Could not inspect route ownership")
        }
        return nil
    }
    let relevant = Set(["destination", "mask", "gateway", "interface"])
    var fields: [String: String] = [:]
    for line in output.split(separator: "\n") {
        let pair = line.split(separator: ":", maxSplits: 1).map { $0.trimmingCharacters(in: .whitespaces) }
        if pair.count == 2, relevant.contains(pair[0]) { fields[pair[0]] = pair[1] }
    }
    guard fields["interface"] != nil, fields["destination"] != nil else {
        throw FixtureFailure("Route output did not identify an interface and destination")
    }
    return fields
}

private struct TCPSegment {
    let flags: UInt8
    let payload: Int
    let acknowledgement: UInt32

    init?(_ packet: Data, uplink: Bool, localPort: UInt16) {
        let from = uplink ? UInt32(0x0a005502) : UInt32(0xc0000201)
        let to = uplink ? UInt32(0xc0000201) : UInt32(0x0a005502)
        guard packet.count >= 40, packet[0] >> 4 == 4, packet[9] == IPPROTO_TCP,
              Self.word(packet, 12) == from, Self.word(packet, 16) == to else { return nil }
        let offset = Int(packet[0] & 15) * 4
        guard offset >= 20, packet.count >= offset + 20 else { return nil }
        let local = offset + (uplink ? 0 : 2)
        let remote = offset + (uplink ? 2 : 0)
        guard packet[remote] == 0, packet[remote + 1] == 80,
              (UInt16(packet[local]) << 8) | UInt16(packet[local + 1]) == localPort else { return nil }
        let headerSize = Int(packet[offset + 12] >> 4) * 4
        guard headerSize >= 20, packet.count >= offset + headerSize else { return nil }
        flags = packet[offset + 13]
        payload = packet.count - offset - headerSize
        acknowledgement = Self.word(packet, offset + 8)
    }

    private static func word(_ packet: Data, _ i: Int) -> UInt32 {
        (UInt32(packet[i]) << 24) | (UInt32(packet[i + 1]) << 16) |
        (UInt32(packet[i + 2]) << 8) | UInt32(packet[i + 3])
    }
}

/// A fixture adapter for our control fd. Production continues to read Apple's packetFlow.
private final class OwnedUtunFlow: TunnelPacketFlow, @unchecked Sendable {
    private let fd: Int32
    private let queue = DispatchQueue(label: "owned-intel-utun-read")
    private let lock = NSLock()
    private var active = false
    private var localPort: UInt16 = 0
    private var failed = false
    private var upPackets = 0
    private var uplinkCallbacks = 0
    private var largestUplinkBatch = 0
    private var downPackets = 0
    private var downDataSegments = 0
    private var ignoredPackets = 0
    private var acks = 0
    private var lastAck: (UInt32, UInt64)?
    private var ackAdvance = [0, 0, 0, 0, 0]
    private var ackGaps = [0, 0, 0, 0, 0, 0]

    init(fd: Int32) { self.fd = fd }

    func begin(localPort: UInt16) {
        lock.withLock {
            self.localPort = localPort
            active = true
            failed = false
            upPackets = 0
            uplinkCallbacks = 0
            largestUplinkBatch = 0
            downPackets = 0
            downDataSegments = 0
            ignoredPackets = 0
            acks = 0
            lastAck = nil
            ackAdvance = [0, 0, 0, 0, 0]
            ackGaps = [0, 0, 0, 0, 0, 0]
        }
    }

    func pause() {
        lock.withLock { active = false }
        queue.sync {}
    }

    func markFailure() {
        lock.withLock { failed = true }
    }

    func statistics() -> [String: Any] {
        lock.withLock {
            ["uplink_callbacks": uplinkCallbacks, "largest_uplink_batch": largestUplinkBatch,
             "up_packets": upPackets, "down_packets": downPackets, "down_data_segments": downDataSegments,
             "ignored_packets": ignoredPackets, "pure_ack_packets": acks, "failed": failed,
             "ack_advance_bytes_histogram": zip(["0", "1..1460", "1461..2920", "2921..8000", ">8000"],
                                               ackAdvance).reduce(into: [:]) { $0[$1.0] = $1.1 },
             "ack_arrival_gap_ms_histogram": zip(["<=0.2", "0.2..1", "1..2", "2..5", "5..20", ">20"],
                                                 ackGaps).reduce(into: [:]) { $0[$1.0] = $1.1 }]
        }
    }

    private func record(_ segment: TCPSegment) {
        lock.withLock {
            upPackets += 1
            guard segment.payload == 0, segment.flags & 0x17 == 0x10 else { return }
            acks += 1
            let now = DispatchTime.now().uptimeNanoseconds
            if let (prior, tick) = lastAck {
                let advanced = segment.acknowledgement &- prior
                let bucket = advanced == 0 ? 0 : advanced <= 1460 ? 1 : advanced <= 2920 ? 2 : advanced <= 8000 ? 3 : 4
                ackAdvance[bucket] += 1
                let gap = now - tick
                let gapBucket = gap <= 200_000 ? 0 : gap <= 1_000_000 ? 1 : gap <= 2_000_000 ? 2 : gap <= 5_000_000 ? 3 : gap <= 20_000_000 ? 4 : 5
                ackGaps[gapBucket] += 1
            }
            lastAck = (segment.acknowledgement, now)
        }
    }

    func readPackets(completionHandler: @escaping @Sendable ([Data], [NSNumber]) -> Void) {
        queue.async {
            let port = self.lock.withLock { self.localPort }
            var pending = pollfd(fd: self.fd, events: Int16(POLLIN), revents: 0)
            var buffer = [UInt8](repeating: 0, count: mtu + 5)
            while self.lock.withLock({ self.active && !self.failed }) {
                let ready = poll(&pending, 1, 100)
                if ready == 0 || (ready < 0 && errno == EINTR) { continue }
                if ready < 0 || pending.revents & Int16(POLLIN) == 0 { self.markFailure(); break }
                var packets: [Data] = []
                for _ in 0..<64 {
                    let count = recv(self.fd, &buffer, buffer.count, 0)
                    if count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK) { break }
                    if count < 0 && errno == EINTR { continue }
                    guard count > 0 else { self.markFailure(); break }
                    guard let (packet, family) = TunnelPacketBridge.decode(Data(buffer.prefix(count)), mtu: mtu) else {
                        self.markFailure()
                        break
                    }
                    guard family == AF_INET, let segment = TCPSegment(packet, uplink: true, localPort: port) else {
                        self.lock.withLock { self.ignoredPackets += 1 }
                        continue
                    }
                    self.record(segment)
                    packets.append(packet)
                }
                if !packets.isEmpty {
                    self.lock.withLock {
                        self.uplinkCallbacks += 1
                        self.largestUplinkBatch = max(self.largestUplinkBatch, packets.count)
                    }
                    completionHandler(packets, Array(repeating: NSNumber(value: AF_INET), count: packets.count))
                    return
                }
            }
            completionHandler([], [])
        }
    }

    func writePackets(_ packets: [Data], withProtocols protocols: [NSNumber]) -> Bool {
        guard packets.count == protocols.count else { return false }
        let port = lock.withLock { localPort }
        for (packet, family) in zip(packets, protocols) {
            guard family.int32Value == AF_INET, let segment = TCPSegment(packet, uplink: false, localPort: port),
                  let frame = TunnelPacketBridge.encode(packet, family: AF_INET, mtu: mtu),
                  frame.withUnsafeBytes({ send(fd, $0.baseAddress, $0.count, 0) }) == frame.count else {
                markFailure()
                return false
            }
            lock.withLock {
                downPackets += 1
                if segment.payload > 0 { downDataSegments += 1 }
            }
        }
        return true
    }
}

private enum NativeFixture {
    static func verifyRunner() throws {
        let env = ProcessInfo.processInfo.environment
        let expected = ["CI": "true", "GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted",
                        "RUNNER_OS": "macOS", "RUNNER_ARCH": "X64", "GITHUB_EVENT_NAME": "workflow_dispatch",
                        "GITHUB_REF": "refs/heads/fr/macos-connected-progress-cpu"]
        guard expected.allSatisfy({ env[$0.key] == $0.value }), fixture_native_intel(), geteuid() == 0 else {
            throw FixtureFailure("The native TCP fixture requires the dedicated GitHub-hosted Intel test job")
        }
    }

    static func run() throws {
        try verifyRunner()
        let before = try route(target)
        guard before == nil || ["default", "0.0.0.0"].contains(before?["destination"] ?? ""),
              fixture_addresses_unowned(inet_addr(source), inet_addr(target)),
              let defaultBefore = try route("default") else {
            throw FixtureFailure("A route or address already claims the fixture subnet")
        }
        var nameBuffer = [CChar](repeating: 0, count: Int(IFNAMSIZ))
        let fd = fixture_open_utun(&nameBuffer)
        guard fd >= 0 else { throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO) }
        let result = Result {
            let name = String(cString: nameBuffer)
            guard name.hasPrefix("utun"), !name.dropFirst(4).isEmpty,
                  name.dropFirst(4).allSatisfy({ $0.isASCII && $0.isNumber }),
                  try route(target) == before,
                  try route("default") == defaultBefore,
                  fixture_addresses_unowned(inet_addr(source), inet_addr(target)) else {
                throw FixtureFailure("The owned utun or existing default route could not be verified")
            }
            let (status, _) = try command("/sbin/ifconfig",
                [name, "inet", source, target, "netmask", "255.255.255.255", "mtu", String(mtu), "up"])
            let routeAfter = try route(target)
            guard status == 0, routeAfter?["interface"] == name, routeAfter?["destination"] == target,
                  try route("default") == defaultBefore else {
                throw FixtureFailure("One matching host route through the owned interface is required")
            }
            let ifindex = if_nametoindex(name)
            guard ifindex != 0 else { throw FixtureFailure("The owned interface index is unavailable") }
            let flow = OwnedUtunFlow(fd: fd)
            let gate = TunnelPacketFlowReadGate(flow: flow)
            try download(seconds: 30, phase: "first_connection", ifindex: ifindex, flow: flow, gate: gate)
            try download(seconds: 5, phase: "reconnected", ifindex: ifindex, flow: flow, gate: gate)
        }
        guard Darwin.close(fd) == 0 else { throw FixtureFailure("Could not close the owned utun") }
        var restored = false
        for _ in 0..<20 {
            if try route(target) == before, try route("default") == defaultBefore {
                restored = true
                break
            }
            Thread.sleep(forTimeInterval: 0.1)
        }
        guard restored else { throw FixtureFailure("Route ownership after closing the fixture differs from baseline") }
        try result.get()
        print("PASS native Darwin TCP, exact forwarding and reconnect, owned host route restored")
    }

    static func payload(_ index: Int) -> Data {
        var block = PacketBridgeProbe.sustainedBlock
        var sequence = UInt64(index).bigEndian
        withUnsafeBytes(of: &sequence) { block.replaceSubrange(0..<8, with: $0) }
        return block
    }

    static func download(seconds: Int, phase: String, ifindex: UInt32,
                         flow: OwnedUtunFlow, gate: TunnelPacketFlowReadGate) throws {
        let origin = try PacketBridgeProbe.openLoopbackListener()
        defer { close(origin.fd) }
        let port = try PacketBridgeProbe.startEmbeddedCore(originPort: origin.port, policy: .coreLimited)
        defer { XRayStop() }
        let client = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP)
        guard client >= 0 else { throw FixtureFailure("The ordinary client socket could not open") }
        defer { close(client) }
        var index = ifindex
        guard PacketBridgeProbe.configure(client),
              setsockopt(client, IPPROTO_IP, IP_BOUND_IF, &index, socklen_t(MemoryLayout.size(ofValue: index))) == 0 else {
            throw FixtureFailure("Could not bind the ordinary client to the owned interface")
        }
        var local = sockaddr_in(sin_len: UInt8(MemoryLayout<sockaddr_in>.size), sin_family: sa_family_t(AF_INET),
                                sin_port: 0, sin_addr: in_addr(s_addr: inet_addr(source)),
                                sin_zero: (0, 0, 0, 0, 0, 0, 0, 0))
        var localSize = socklen_t(MemoryLayout.size(ofValue: local))
        let bound = withUnsafeMutablePointer(to: &local) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(client, $0, localSize) == 0 && getsockname(client, $0, &localSize) == 0
            }
        }
        let localPort = UInt16(bigEndian: local.sin_port)
        guard bound, localPort != 0, local.sin_addr.s_addr == inet_addr(source) else {
            throw FixtureFailure("Could not verify the designated IPv4 source address and port")
        }
        flow.begin(localPort: localPort)
        defer { flow.pause() }
        let bridge = try makeProbeBridge(flow: gate, mtu: mtu, failure: flow.markFailure)
        defer { bridge.shutdown() }
        let workerDone = DispatchSemaphore(value: 0)
        let serverDone = DispatchGroup()
        let originCPU = PacketBridgeProbe.ThreadCPU()
        let hevCPU = PacketBridgeProbe.ThreadCPU()
        let originQueue = DispatchQueue(label: "owned-intel-loopback-origin")
        let chunksPerSecond = 80
        let chunks = seconds * chunksPerSecond
        let nonce = Data("owned-darwin-fixture-\(phase)".utf8)
        bridge.start()
        DispatchQueue.global().async {
            hevCPU.start()
            defer { hevCPU.stop(); workerDone.signal() }
            let config = """
            tunnel:
              mtu: \(mtu)
              ipv4: \(source)
            socks5:
              address: 127.0.0.1
              port: \(port)
              udp: udp
              pipeline: false
              username: soak-user
              password: soak-password
            misc:
              task-stack-size: 86016
              tcp-buffer-size: 65536
              max-session-count: 512
              log-level: error
            """
            if runProbeWorker(bridge, config: config) != 0 { flow.markFailure() }
        }
        var workerStopped = false
        func stopWorker() {
            if workerStopped { return }
            bridge.pause()
            flow.pause()
            DispatchQueue.global().async { hev_socks5_tunnel_quit() }
            guard workerDone.wait(timeout: .now() + 5) == .success else {
                // Exiting also closes the only control fd. Never destroy sockets
                // beneath the native worker if it has failed to return.
                fputs("FAIL owned HEV worker did not stop\n", stderr)
                exit(1)
            }
            workerStopped = true
        }
        serverDone.enter()
        defer {
            stopWorker()
            if serverDone.wait(timeout: .now() + 6) != .success {
                fputs("FAIL owned origin did not stop\n", stderr)
                exit(1)
            }
        }
        originQueue.async {
            originCPU.start()
            defer { originCPU.stop(); serverDone.leave() }
            guard let connection = try? acceptFixtureOrigin(origin.fd) else { flow.markFailure(); return }
            defer { close(connection) }
            guard PacketBridgeProbe.read(connection, nonce.count) == nonce else { flow.markFailure(); return }
            let started = ProcessInfo.processInfo.systemUptime
            for index in 0..<chunks {
                let wait = started + Double(index) / Double(chunksPerSecond) - ProcessInfo.processInfo.systemUptime
                if wait > 0 { Thread.sleep(forTimeInterval: wait) }
                if !PacketBridgeProbe.write(connection, payload(index)) { flow.markFailure(); return }
            }
        }

        var address = sockaddr_in(sin_len: UInt8(MemoryLayout<sockaddr_in>.size), sin_family: sa_family_t(AF_INET),
                                  sin_port: UInt16(80).bigEndian, sin_addr: in_addr(s_addr: inet_addr(target)),
                                  sin_zero: (0, 0, 0, 0, 0, 0, 0, 0))
        let connected = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                connect(client, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard connected == 0 else { throw FixtureFailure("Darwin TCP failed to connect through the fixture") }
        let first = try PacketBridgeProbe.ProcessSample(origin: originCPU, hev: hevCPU)
        guard PacketBridgeProbe.write(client, nonce) else { throw FixtureFailure("Origin handshake token was not sent") }
        var previous = first
        var latestProgress = first.uptime
        var maxGap = 0.0
        var peakRSS = first.rssBytes
        let blockSize = PacketBridgeProbe.sustainedBlock.count
        for chunk in 0..<chunks {
            guard PacketBridgeProbe.read(client, blockSize) == payload(chunk) else {
                throw FixtureFailure("Exact TCP payload failed or stalled at block \(chunk)")
            }
            let now = ProcessInfo.processInfo.systemUptime
            maxGap = max(maxGap, now - latestProgress)
            latestProgress = now
            if (chunk + 1) % (5 * chunksPerSecond) == 0 {
                let sample = try PacketBridgeProbe.ProcessSample(origin: originCPU, hev: hevCPU)
                peakRSS = max(peakRSS, sample.rssBytes)
                try sample.report(after: previous, phase: phase, verifiedBytes: 5 * chunksPerSecond * blockSize,
                                  elapsed: sample.uptime - first.uptime, bridge: bridge)
                previous = sample
            }
        }
        var extra = UInt8(0)
        guard recv(client, &extra, 1, 0) == 0, serverDone.wait(timeout: .now() + 5) == .success else {
            throw FixtureFailure("The fixed origin did not close at exactly the planned byte count")
        }
        var tcp = tcp_connection_info()
        var size = socklen_t(MemoryLayout.size(ofValue: tcp))
        guard getsockopt(client, IPPROTO_TCP, TCP_CONNECTION_INFO, &tcp, &size) == 0,
              size == MemoryLayout.size(ofValue: tcp) else {
            throw FixtureFailure("Darwin TCP statistics were unavailable")
        }
        let elapsed = previous.uptime - first.uptime
        let offered = chunks * blockSize
        let rate = Double(offered) * 8 / elapsed / 1e6
        stopWorker()
        var row = flow.statistics()
        let memoryPolicy = XRayGetRuntimeMemoryPolicy()
        guard memoryPolicy == "gogc=10 gomemlimit_bytes=31457280",
              row["failed"] as? Bool == false,
              let acks = row["pure_ack_packets"] as? Int, acks > 0,
              let up = row["up_packets"] as? Int, let down = row["down_packets"] as? Int, down > 0,
              let dataSegments = row["down_data_segments"] as? Int, dataSegments > 0,
              let callbacks = row["uplink_callbacks"] as? Int, callbacks > 0, tcp.tcpi_rxpackets > 0,
              abs(rate - 41.94304) <= 0.4194304, maxGap < 1 else {
            throw FixtureFailure("Native TCP test failed its throughput, progress or packet guards")
        }
        row["phase"] = phase
        row["core_memory_policy"] = memoryPolicy
        row["verified_bytes"] = offered
        row["seconds"] = elapsed
        row["mbit_s"] = rate
        row["maximum_verified_progress_gap_s"] = maxGap
        let processCPU = (previous.cpuSeconds - first.cpuSeconds) / elapsed * 100
        let clientCPU = (previous.clientCPU - first.clientCPU) / elapsed * 100
        let sourceCPU = (previous.originCPU - first.originCPU) / elapsed * 100
        row["cpu_one_core_percent"] = processCPU
        row["client_cpu_one_core_percent"] = clientCPU
        row["origin_cpu_one_core_percent"] = sourceCPU
        row["hev_cpu_one_core_percent"] = (previous.hevCPU - first.hevCPU) / elapsed * 100
        row["cpu_excluding_client_and_origin_percent"] = processCPU - clientCPU - sourceCPU
        row["uplink_frames_per_callback"] = Double(up) / Double(callbacks)
        row["peak_rss_bytes"] = peakRSS
        row["up_packets_per_second"] = Double(up) / elapsed
        row["down_packets_per_second"] = Double(down) / elapsed
        row["tcp_client_snd_mss"] = tcp.tcpi_maxseg
        row["tcp_client_kernel_rx_packets"] = tcp.tcpi_rxpackets
        row["tcp_client_kernel_tx_retransmit_packets"] = tcp.tcpi_txretransmitpackets
        let json = try JSONSerialization.data(withJSONObject: row, options: [.sortedKeys])
        print("MACOS_NATIVE_TCP_RESULT=\(String(decoding: json, as: UTF8.self))")
    }

    private static func acceptFixtureOrigin(_ fd: Int32) throws -> Int32 {
        var ready = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
        guard poll(&ready, 1, 5000) == 1, ready.revents & Int16(POLLIN) != 0 else {
            throw FixtureFailure("The fixed loopback origin timed out")
        }
        let accepted = accept(fd, nil, nil)
        guard accepted >= 0 else { throw FixtureFailure("The loopback origin did not accept") }
        guard PacketBridgeProbe.configure(accepted) else {
            close(accepted)
            throw FixtureFailure("The loopback origin accepted an unconfigurable socket")
        }
        return accepted
    }
}

@main
struct NativeTCPUtunProbe {
    static func main() throws { try NativeFixture.run() }
}
#endif
