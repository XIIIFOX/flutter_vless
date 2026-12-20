// Compiled into the disposable simulator proof alongside PacketBridgeProbe.
extension PacketBridgeProbe {
    private static func memorySample(_ phase: String, sessions: Int) throws {
        var info = task_vm_info_data_t()
        var count = mach_msg_type_number_t(MemoryLayout.size(ofValue: info) / MemoryLayout<integer_t>.size)
        let result = withUnsafeMutablePointer(to: &info) { pointer in
            pointer.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count)
            }
        }
        var usage = rusage()
        guard result == KERN_SUCCESS, getrusage(RUSAGE_SELF, &usage) == 0 else { throw POSIXError(.EIO) }
        print("IOS_HEV_MEMORY phase=\(phase) sessions=\(sessions) rssBytes=\(info.resident_size) footprintBytes=\(info.phys_footprint) peakRssBytes=\(usage.ru_maxrss)")
    }

    static func measuredTransfer(connection: Int) throws {
        func cpuSeconds() throws -> Double {
            var usage = rusage()
            guard getrusage(RUSAGE_SELF, &usage) == 0 else { throw POSIXError(.EIO) }
            return Double(usage.ru_utime.tv_sec + usage.ru_stime.tv_sec)
                + Double(usage.ru_utime.tv_usec + usage.ru_stime.tv_usec) / 1_000_000
        }
        let start = DispatchTime.now().uptimeNanoseconds
        let initialCPU = try cpuSeconds()
        try transfer(pauseRead: connection == 2)
        let seconds = Double(DispatchTime.now().uptimeNanoseconds - start) / 1_000_000_000
        let cpu = try cpuSeconds() - initialCPU
        print(String(format: "IOS_HEV_TRANSFER connection=%d elapsedSeconds=%.3f cpuSeconds=%.3f averageCpuPercent=%.2f", connection, seconds, cpu, cpu / seconds * 100))
        try memorySample("connection-\(connection)-stopped", sessions: 0)
    }

    static func checkConcurrentSessions() throws {
        guard hev_socks5_tunnel_flutter_vless_udp_recovery() == 1 else { throw POSIXError(.ENOTSUP) }
        let total = 24
        let flow = ProbeFlow()
        let listener = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP)
        guard listener >= 0 else { throw POSIXError(.EIO) }
        defer { close(listener) }
        var local = sockaddr_in()
        local.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        local.sin_family = sa_family_t(AF_INET)
        local.sin_addr.s_addr = inet_addr("127.0.0.1")
        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        let ready = withUnsafeMutablePointer(to: &local) { pointer in
            pointer.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(listener, $0, length) == 0 && listen(listener, Int32(total)) == 0 && getsockname(listener, $0, &length) == 0
            }
        }
        guard ready else { throw POSIXError(.EIO) }
        let bridge = try TunnelPacketBridge(flow: flow, mtu: 1500) {
            fputs("FAIL concurrent packet bridge\n", stderr); exit(1)
        }
        let config = """
        tunnel:
          mtu: 1500
          ipv4: 10.0.85.2
        socks5:
          address: 127.0.0.1
          port: \(UInt16(bigEndian: local.sin_port))
        misc:
          log-level: error
        """
        let releasePeers = DispatchSemaphore(value: 0)
        let serverDone = DispatchSemaphore(value: 0)
        let completion = DispatchSemaphore(value: 0)
        let payload = Data((0..<1024).map { UInt8($0 % 251) })
        let replyPayload = Data((0..<65536).map { UInt8($0 % 251) })
        DispatchQueue.global().async {
            var peers = [Int32]()
            defer { peers.forEach { close($0) }; serverDone.signal() }
            for _ in 0..<total {
                let peer = accept(listener, nil, nil)
                guard peer >= 0 else { return }
                peers.append(peer)
                guard configure(peer), let greeting = read(peer, 2), greeting[0] == 5,
                      let methods = read(peer, Int(greeting[1])), methods.contains(0),
                      write(peer, Data([5, 0])), read(peer, 10) == Data([5, 1, 0, 1, 192, 0, 2, 1, 0, 80]),
                      write(peer, Data([5, 0, 0, 1, 127, 0, 0, 1, 0, 0])),
                      read(peer, payload.count) == payload, write(peer, replyPayload) else { return }
            }
            releasePeers.wait()
        }
        bridge.start()
        DispatchQueue.global().async {
            let code = config.withCString { pointer in
                pointer.withMemoryRebound(to: UInt8.self, capacity: config.utf8.count) {
                    hev_socks5_tunnel_main_from_str($0, UInt32(config.utf8.count), bridge.workerDescriptor)
                }
            }
            guard code == 0 else { fputs("FAIL concurrent HEV exit\n", stderr); exit(1) }
            completion.signal()
        }
        try memorySample("before", sessions: 0)
        for i in 1...total {
            let port = UInt16(51000 + i)
            let portBytes = Data([UInt8(port >> 8), UInt8(truncatingIfNeeded: port)])
            try flow.send(tcp(sequence: 1000, ack: 0, flags: 2, sourcePort: port))
            let syn = try flow.receive { packet in
                packet.count >= 40 && packet[9] == 6 && packet[22..<24] == portBytes && packet[33] & 0x12 == 0x12
            }
            let ack = syn[24..<28].reduce(UInt32(0)) { ($0 << 8) | UInt32($1) } &+ 1
            try flow.send(tcp(sequence: 1001, ack: ack, flags: 16, sourcePort: port))
            try flow.send(tcp(sequence: 1001, ack: ack, flags: 24, payload: payload, sourcePort: port))
            var received = 0
            let deadline = Date().addingTimeInterval(10)
            while received < replyPayload.count {
                guard Date() < deadline else { throw POSIXError(.ETIMEDOUT) }
                let packet = try flow.receive { packet in
                    packet.count >= 40 && packet[22..<24] == portBytes && tcpPayload(packet) != nil
                }
                let (sequence, data) = tcpPayload(packet)!
                if sequence == ack &+ UInt32(received) {
                    let end = received + data.count
                    guard end <= replyPayload.count, data == replyPayload[received..<end] else { throw POSIXError(.EBADMSG) }
                    received = end
                }
                try flow.send(tcp(sequence: UInt32(1001 + payload.count), ack: ack &+ UInt32(received),
                                  flags: 16, sourcePort: port))
            }
            if [1, 8, 16, total].contains(i) { try memorySample("active", sessions: i) }
        }
        bridge.pause()
        DispatchQueue.global().async { hev_socks5_tunnel_quit() }
        guard completion.wait(timeout: .now() + 5) == .success else { throw POSIXError(.ETIMEDOUT) }
        bridge.shutdown()
        releasePeers.signal()
        guard serverDone.wait(timeout: .now() + 5) == .success else { throw POSIXError(.ETIMEDOUT) }
        try memorySample("stopped", sessions: 0)
        print("PASS 24 concurrent ordinary TCP sessions held through exact 1 KiB requests and 64 KiB responses")
    }
}
