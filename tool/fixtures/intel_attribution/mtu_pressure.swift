// Separate short run. Keep 16 sessions open, but bound the shared SOCKS socket
// and origin backlog to a cohort of four 12-packet trains at a time.
private func runPressure(flow: ProbeFlow, fd: Int32, source: UDPEndpoint, target: UDPEndpoint,
                         firstPort: Int, worker: PacketBridgeProbe.ThreadCPU, mtu: Int, batch: Int,
                         mode: String, stop: () -> Void) throws {
    let streams = 16, rounds = 32, width = 12, cohort = 4
    let planned = streams * rounds * width
    let clients = (0..<streams).map { UDPEndpoint(address: source.address, port: source.port + $0) }
    var owners = [firstPort: 0]
    var peers = [sockaddr_storage](repeating: sockaddr_storage(), count: streams)
    var lengths = [socklen_t](repeating: 0, count: streams)
    var buffer = [UInt8](repeating: 0, count: 1281)
    var capacity: Int32 = 0
    var length = socklen_t(MemoryLayout<Int32>.size)
    // Only the owned receive socket. Record what Darwin actually granted.
    for desired in [524288, 262144, 131072] {
        var bytes = Int32(desired)
        if setsockopt(fd, SOL_SOCKET, SO_RCVBUF, &bytes, length) == 0 { break }
    }
    guard getsockopt(fd, SOL_SOCKET, SO_RCVBUF, &capacity, &length) == 0,
          capacity >= cohort * width * 2048 else { throw ProbeError("origin UDP socket buffer too small") }

    let crcTable: [UInt32] = (0..<256).map { index in
        var crc = UInt32(index)
        for _ in 0..<8 { crc = (crc >> 1) ^ (crc & 1 == 0 ? 0 : 0xedb88320) }
        return crc
    }
    // Compare every byte, including an independently generated CRC32 trailer.
    func body(_ id: Int, reply: Bool) -> [UInt8] {
        let size = id.isMultiple(of: 2) ? 1200 : 1280
        var bytes = bytes16(id)
        bytes.reserveCapacity(size)
        let salt = id + (reply ? 137 : 23)
        for i in 2..<(size - 4) { bytes.append(UInt8(truncatingIfNeeded: salt + 31 * i)) }
        var crc = UInt32.max
        for byte in bytes { crc = (crc >> 8) ^ crcTable[Int((crc ^ UInt32(byte)) & 255)] }
        bytes += bytes16(Int(~crc >> 16)) + bytes16(Int(~crc))
        return bytes
    }

    var sent = 0, accepted = 0, replied = 0, received = 0, completed = 0
    var upBytes = 0, downBytes = 0, upReordered = 0, downReordered = 0
    var stage = "start", failure: Error?
    let initial = try PacketBridgeProbe.ProcessSample(hev: worker)
    var peak = initial.rssBytes
    do {
        for round in 0..<rounds {
            for group in stride(from: 0, to: streams, by: cohort) {
                let base = (round * streams + group) * width
                let indices = 0..<(cohort * width)
                let requests = indices.map { body(base + $0, reply: false) }
                let replies = indices.map { body(base + $0, reply: true) }
                var up = Set(indices), down = Set(indices)
                var nextUp = [Int](repeating: 0, count: cohort), nextDown = nextUp
                stage = "send"
                let packets = indices.map {
                    udpPacket(from: clients[group + $0 / width], to: target, payload: requests[$0])
                }
                try flow.send(packets, family: source.family)
                sent += packets.count
                stage = "origin"
                while !up.isEmpty {
                    var peer = sockaddr_storage()
                    var n = socklen_t(MemoryLayout<sockaddr_storage>.size)
                    let count = buffer.withUnsafeMutableBytes { raw in
                        withUnsafeMutablePointer(to: &peer) { ptr in
                            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                                recvfrom(fd, raw.baseAddress, raw.count, 0, $0, &n)
                            }
                        }
                    }
                    if count < 0 && errno == EINTR { continue }
                    guard count == 1200 || count == 1280 else { throw ProbeError("missing or short UDP request") }
                    let i = (Int(buffer[0]) << 8 | Int(buffer[1])) - base
                    guard up.remove(i) != nil, buffer.prefix(count).elementsEqual(requests[i]) else {
                        throw ProbeError("repeated, unexpected or changed request")
                    }
                    let slot = i / width, stream = group + slot
                    let address = UDPAddress(peer)
                    guard address.loopback, address.family == source.family,
                          owners[address.port] == stream ||
                          (lengths[stream] == 0 && stream != 0 && owners[address.port] == nil) else {
                        throw ProbeError("origin peer mismatch")
                    }
                    if i % width != nextUp[slot] { upReordered += 1 }
                    nextUp[slot] += 1
                    owners[address.port] = stream
                    peers[stream] = peer
                    lengths[stream] = n
                    accepted += 1
                    upBytes += count
                }
                stage = "reply"
                for i in indices {
                    let stream = group + i / width
                    let count = replies[i].withUnsafeBytes { raw in
                        withUnsafePointer(to: &peers[stream]) { ptr in
                            ptr.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                                sendto(fd, raw.baseAddress, raw.count, 0, $0, lengths[stream])
                            }
                        }
                    }
                    guard count == replies[i].count else { throw ProbeError("origin send failed") }
                    replied += 1
                }
                stage = "verify"
                let deadline = Date().addingTimeInterval(5)
                while !down.isEmpty {
                    guard let packet = flow.receive(until: deadline, where: { packet in
                        packet.count >= 20 && (packet[0] >> 4 == 6 ? packet[6] : packet[9]) == 17
                    }), packet.count >= 50 else { throw ProbeError("missing or short UDP reply") }
                    let start = source.v6 ? 48 : 28
                    let i = (Int(packet[start]) << 8 | Int(packet[start + 1])) - base
                    guard down.remove(i) != nil,
                          parseUDP(packet, from: target, to: clients[group + i / width]) == replies[i] else {
                        throw ProbeError("repeated, changed or misrouted reply")
                    }
                    if i % width != nextDown[i / width] { downReordered += 1 }
                    nextDown[i / width] += 1
                    received += 1
                    downBytes += replies[i].count
                }
            }
            peak = max(peak, try PacketBridgeProbe.ProcessSample(hev: worker).rssBytes)
            completed += 1
        }
        stage = "drain"
        guard owners.count == streams, received == planned, upBytes == planned * 1240, downBytes == upBytes,
              recv(fd, &buffer, buffer.count, MSG_DONTWAIT) < 0, errno == EAGAIN,
              !flow.pendingPackets().contains(where: { $0.count >= 20 && ($0[0] >> 4 == 6 ? $0[6] : $0[9]) == 17 })
        else { throw ProbeError("UDP totals or excess datagrams") }
        stage = "complete"
    } catch { failure = error }

    let end = try PacketBridgeProbe.ProcessSample(hev: worker)
    let elapsed = end.uptime - initial.uptime
    let process = end.cpuSeconds - initial.cpuSeconds
    let client = end.clientCPU - initial.clientCPU
    let snapshot = queueSnapshot()
    let crossed = (snapshot["peak_per_session"] ?? 0) > 5
    stop()
    let row: [String: Any] = [
        "mode": mode, "mtu": mtu, "batch": batch, "streams": streams, "unique_peers": owners.count,
        "rounds": completed, "packets_per_port": width, "ports_per_burst": cohort, "rcvbuf": capacity,
        "planned_packets": planned, "sent": sent, "origin_received": accepted, "origin_sent": replied,
        "received": received, "origin_reordered": upReordered, "reply_reordered": downReordered,
        "bytes_each_direction": downBytes, "origin_bytes": upBytes, "seconds": elapsed,
        "mbit_s": Double(downBytes) * 8 / elapsed / 1e6,
        "cpu_pct": process * 100 / elapsed, "client_cpu_pct": client * 100 / elapsed,
        "remaining_cpu_pct": (process - client) * 100 / elapsed,
        "hev_cpu_pct": (end.hevCPU - initial.hevCPU) * 100 / elapsed,
        "rss_bytes": end.rssBytes, "peak_rss_bytes": max(peak, end.rssBytes),
        "queue": snapshot, "queue_after_stop": queueSnapshot(), "crossed_threshold": crossed,
        "stage": stage, "passed": failure == nil
    ]
    let json = try JSONSerialization.data(withJSONObject: row, options: [.sortedKeys])
    print("FV_UDP_PRESSURE=" + String(decoding: json, as: UTF8.self))
    if let failure { throw failure }
}
