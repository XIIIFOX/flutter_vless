        // Each burst contains more datagrams than either HEV copy budget (5 or 10).
        // Drain the entire uplink before replying so neither leg is a ping-pong test.
        func verifyUDPTrain() throws {
            let bursts = 64, width = 12
            var sent = 0, accepted = 0, returned = 0, verified = 0
            var upBytes = 0, downBytes = 0, completed = 0
            var longest = 0.0
            var stage = "start"
            defer {
                if stage != "passed" {
                    print("FV_UDP_TRAIN_FAILED stage=\(stage) completed=\(completed) sent=\(sent) " +
                          "accepted=\(accepted) returned=\(returned) verified=\(verified)")
                }
            }

            func body(_ id: Int, reverse: Bool) -> [UInt8] {
                let length = id.isMultiple(of: 2) ? 1200 : 1350
                let salt = reverse ? 137 : 23
                var data = bytes16(id)
                data.reserveCapacity(length)
                for i in 2..<length { data.append(UInt8(truncatingIfNeeded: id + 31 * i + salt)) }
                return data
            }
            func check(_ bytes: [UInt8], remaining: inout Set<Int>, reverse: Bool) throws {
                guard bytes.count >= 2 else { throw ProbeError("short UDP train datagram") }
                let id = (Int(bytes[0]) << 8) | Int(bytes[1])
                guard remaining.remove(id) != nil, bytes == body(id, reverse: reverse) else {
                    throw ProbeError("unexpected, repeated or changed UDP train datagram")
                }
            }

            let initial = try PacketBridgeProbe.ProcessSample()
            var peak = initial.rssBytes
            var buffer = [UInt8](repeating: 0, count: 1351) // Distinguish truncation from 1350 bytes.
            let started = ProcessInfo.processInfo.systemUptime
            for burst in 0..<bursts {
                let ids = (burst * width)..<((burst + 1) * width)
                let packets = ids.map { udpPacket(from: source, to: target, payload: body($0, reverse: false)) }
                let replies = ids.map { body($0, reverse: true) }
                var requestsLeft = Set(ids), repliesLeft = Set(ids)
                var peer = sockaddr_storage()
                var peerSize = socklen_t(MemoryLayout<sockaddr_storage>.size)
                let begin = ProcessInfo.processInfo.systemUptime
                stage = "send"
                try flow.send(packets, family: family)
                sent += width
                stage = "origin"
                while !requestsLeft.isEmpty {
                    peerSize = socklen_t(MemoryLayout<sockaddr_storage>.size)
                    let count = buffer.withUnsafeMutableBytes { raw in
                        withUnsafeMutablePointer(to: &peer) { address in
                            address.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                                recvfrom(origin.fd, raw.baseAddress, raw.count, 0, $0, &peerSize)
                            }
                        }
                    }
                    if count < 0 && errno == EINTR { continue }
                    guard count >= 0 else { throw ProbeError("UDP train receive errno=\(errno)") }
                    let address = UDPAddress(peer)
                    guard address.loopback, address.family == family, address.port == peerPort else {
                        throw ProbeError("UDP train peer changed")
                    }
                    try check(Array(buffer.prefix(count)), remaining: &requestsLeft, reverse: false)
                    accepted += 1
                    upBytes += count
                }
                stage = "reply"
                for payload in replies {
                    let count = payload.withUnsafeBytes { raw in
                        withUnsafePointer(to: &peer) { address in
                            address.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                                sendto(origin.fd, raw.baseAddress, raw.count, 0, $0, peerSize)
                            }
                        }
                    }
                    guard count == payload.count else { throw ProbeError("UDP train reply errno=\(errno)") }
                    returned += 1
                }
                stage = "verify"
                let deadline = Date().addingTimeInterval(5)
                while !repliesLeft.isEmpty {
                    // Ignore control traffic. parseUDP validates IP/UDP lengths, tuple and checksums.
                    guard let replyPacket = flow.receive(until: deadline, where: { packet in
                        packet.count >= 20 && (packet[0] >> 4 == 6 ? packet[6] : packet[9]) == 17
                    }), let payload = parseUDP(replyPacket, from: target, to: source) else {
                        throw ProbeError("missing or malformed UDP train reply")
                    }
                    try check(payload, remaining: &repliesLeft, reverse: true)
                    verified += 1
                    downBytes += payload.count
                }
                longest = max(longest, ProcessInfo.processInfo.systemUptime - begin)
                completed += 1
                peak = max(peak, try PacketBridgeProbe.ProcessSample().rssBytes)
            }
            let elapsed = ProcessInfo.processInfo.systemUptime - started
            stage = "summary"
            let expected = bursts * width
            guard [sent, accepted, returned, verified].allSatisfy({ $0 == expected }),
                  upBytes == expected / 2 * (1200 + 1350), downBytes == upBytes,
                  !flow.pendingPackets().contains(where: { parseUDP($0, from: target, to: source) != nil })
            else { throw ProbeError("UDP train totals or extra reply") }
            let final = try PacketBridgeProbe.ProcessSample()
            let row: [String: Any] = [
                "bursts": completed, "packets_per_burst": width, "sent": sent, "received": verified,
                "origin_received": accepted, "origin_sent": returned, "bytes_each_direction": upBytes,
                "seconds": elapsed, "max_round_ms": longest * 1000,
                "initial_rss_bytes": initial.rssBytes, "peak_rss_bytes": max(peak, final.rssBytes),
                "final_rss_bytes": final.rssBytes
            ]
            let json = try JSONSerialization.data(withJSONObject: row, options: [.sortedKeys])
            print("FV_UDP_TRAIN=" + String(decoding: json, as: UTF8.self))
            stage = "passed"
        }
        try verifyUDPTrain()
