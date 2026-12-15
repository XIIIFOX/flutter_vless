// Inserted into the owned loopback UDP fixture. The first MTU boundary exchange
// opens the first of these source ports. Its bytes stay outside all timed windows.
private func queueSnapshot() -> [String: UInt64] {
    #if FV_UDP_COST
    // Both unmodified release archives lack the experimental counters.
    return [:]
    #else
    let q = fv_udp_queue_snapshot()
    return [
        "sessions": q.sessions, "peak_sessions": q.peak_sessions,
        "queued": q.queued, "peak_queued": q.peak_queued, "peak_per_session": q.peak_per_session,
        "queue_drops": q.queue_drops, "bridge_drops": q.bridge_drops,
        "enqueued": q.enqueued, "forwarded": q.forwarded, "discarded_on_close": q.discarded_on_close,
        "queued_bytes": q.queued_bytes, "peak_queued_bytes": q.peak_queued_bytes,
        "batch_bytes": q.batch_bytes, "peak_batch_bytes": q.peak_batch_bytes,
        "alloc_drops": q.alloc_drops, "byte_errors": q.byte_errors,
        "compact_attempts": q.compact_attempts, "compacted": q.compacted
    ]
    #endif
}

private struct FanoutCounts {
    var sent = 0, accepted = 0, replied = 0, received = 0
    var round = 0.0, gap = 0.0, lag = 0.0
}

private func runFanout(flow: ProbeFlow, fd: Int32, source: UDPEndpoint, target: UDPEndpoint,
                       firstPort: Int, worker: PacketBridgeProbe.ThreadCPU, mtu: Int, batch: Int,
                       mode: String, stop: () -> Void) throws {
    let env = ProcessInfo.processInfo.environment
    guard let duration = Int(env["FV_UDP_SECONDS"] ?? "60"), (1...86400).contains(duration),
          let streams = Int(env["FV_UDP_STREAMS"] ?? "16"), [16, 32, 64].contains(streams) else {
        throw ProbeError("invalid fanout duration or stream count")
    }
    // Keep round width fixed when comparing one busy association to many.
    let size = 1280
    let sessions = env["FV_UDP_SESSIONS"] == "1" ? 1 : streams
    let rate = env["FV_UDP_PPS"] == "2048" ? 2048 : 4096
    let planned = duration * rate
    // On slow guests an absolute schedule can accumulate minutes of debt.
    // Stop only between complete windows. The report still fails the original
    // byte and goodput targets and preserves every completed exchange.
    let bounded = env["FV_UDP_WALL_LIMIT"] == "1"
    let clients = (0..<streams).map { UDPEndpoint(address: source.address, port: source.port + $0 % sessions) }
    var ports = [firstPort: 0]
    var peers = [sockaddr_storage](repeating: sockaddr_storage(), count: streams)
    var lengths = [socklen_t](repeating: 0, count: streams)
    var buffer = [UInt8](repeating: 0, count: size + 1)
    // Non-repeating sequence within the configured maximum run. Different bytes
    // on each leg rule out accepting a reflection of the request as a reply.
    func body(_ id: Int, reply: Bool) -> [UInt8] {
        var bytes = bytes16(id >> 16) + bytes16(id)
        bytes.reserveCapacity(size)
        let salt = id + (reply ? 137 : 23)
        for i in 4..<size { bytes.append(UInt8(truncatingIfNeeded: salt + 31 * i)) }
        return bytes
    }

    typealias Sample = PacketBridgeProbe.ProcessSample
    #if FV_UDP_COST
    let runtimeStudy = env["FV_UDP_RUNTIME_STUDY"] == "1"
    if runtimeStudy { print("FV_GO_BEFORE=" + XRayGetDesktopVPNRuntimeMetrics()) }
    let adapterStart = flow.fanoutCPU()
    #endif
    let first = try Sample(hev: worker)
    var previous = first, lastDelivery = first.uptime
    var total = FanoutCounts(), prior = FanoutCounts()
    var peakRSS = first.rssBytes
    var window = 0, stage = "start"

    func receipt(_ end: Sample, after begin: Sample, since counts: FanoutCounts,
                 peaks: FanoutCounts) -> [String: Any] {
        let seconds = end.uptime - begin.uptime
        let process = end.cpuSeconds - begin.cpuSeconds
        let client = end.clientCPU - begin.clientCPU
        let bytes = (total.received - counts.received) * size
        return [
            "streams": sessions, "mtu": mtu, "batch": batch, "mode": mode,
            "round_width": streams, "target_pps": rate,
            "seconds": seconds, "elapsed_s": end.uptime - first.uptime,
            "sent": total.sent - counts.sent, "origin_received": total.accepted - counts.accepted,
            "origin_sent": total.replied - counts.replied, "received": total.received - counts.received,
            "bytes_each_direction": bytes, "mbit_s": Double(bytes) * 8 / seconds / 1e6,
            "cpu_pct": process * 100 / seconds, "client_cpu_pct": client * 100 / seconds,
            "hev_cpu_pct": (end.hevCPU - begin.hevCPU) * 100 / seconds,
            "remaining_cpu_pct": (process - client) * 100 / seconds,
            "rss_bytes": end.rssBytes, "peak_rss_bytes": max(peakRSS, end.rssBytes),
            "max_round_ms": peaks.round * 1000, "max_gap_ms": peaks.gap * 1000,
            "max_lag_ms": peaks.lag * 1000, "queue": queueSnapshot()
        ]
    }
    func emit(_ tag: String, _ row: [String: Any]) throws {
        let data = try JSONSerialization.data(withJSONObject: row, options: [.sortedKeys])
        print(tag + "=" + String(decoding: data, as: UTF8.self))
    }

    var failure: Error?
    var peaks = FanoutCounts()
    do {
        for base in stride(from: 0, to: planned, by: streams) {
            let ids = base..<(base + streams)
            let requests = ids.map { body($0, reply: false) }
            let replies = ids.map { body($0, reply: true) }
            let packets = clients.indices.map { udpPacket(from: clients[$0], to: target, payload: requests[$0]) }
            var up = Set(clients.indices), down = Set(clients.indices)
            let due = first.uptime + Double(base) / Double(rate)
            let wait = due - ProcessInfo.processInfo.systemUptime
            if wait > 0 { Thread.sleep(forTimeInterval: wait) }
            let start = ProcessInfo.processInfo.systemUptime
            peaks.lag = max(peaks.lag, start - due)
            stage = "send"
            try flow.send(packets, family: source.family)
            total.sent += streams
            stage = "origin"
            while !up.isEmpty {
                var peer = sockaddr_storage()
                var length = socklen_t(MemoryLayout<sockaddr_storage>.size)
                let n = buffer.withUnsafeMutableBytes { raw in
                    withUnsafeMutablePointer(to: &peer) { address in
                        address.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                            recvfrom(fd, raw.baseAddress, raw.count, 0, $0, &length)
                        }
                    }
                }
                if n < 0 && errno == EINTR { continue }
                guard n == size else { throw ProbeError("missing or malformed UDP request") }
                let index = Int(buffer[3]) % streams
                let owner = index % sessions
                let route = UDPAddress(peer)
                guard up.remove(index) != nil, buffer.prefix(n).elementsEqual(requests[index]),
                      route.loopback, route.family == source.family,
                      (ports[route.port] == owner || (base == 0 && owner != 0 && ports[route.port] == nil)) else {
                    throw ProbeError("duplicate, changed or misrouted UDP request")
                }
                ports[route.port] = owner
                peers[index] = peer
                lengths[index] = length
                total.accepted += 1
            }
            stage = "reply"
            for index in clients.indices {
                let sent = replies[index].withUnsafeBytes { raw in
                    withUnsafePointer(to: &peers[index]) { address in
                        address.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                            sendto(fd, raw.baseAddress, raw.count, 0, $0, lengths[index])
                        }
                    }
                }
                guard sent == size else { throw ProbeError("origin send failed") }
                total.replied += 1
            }
            stage = "verify"
            let deadline = Date().addingTimeInterval(5)
            while !down.isEmpty {
                guard let packet = flow.receive(until: deadline, where: { packet in
                    packet.count >= 20 && (packet[0] >> 4 == 6 ? packet[6] : packet[9]) == 17
                }), packet.count == size + (source.v6 ? 48 : 28) else {
                    throw ProbeError("missing or malformed UDP reply")
                }
                // Identify the exact member independently of port sharing.
                // parseUDP below still verifies the full reverse tuple.
                let index = Int(packet[(source.v6 ? 48 : 28) + 3]) % streams
                guard down.remove(index) != nil,
                      parseUDP(packet, from: target, to: clients[index]) == replies[index] else {
                    throw ProbeError("duplicate, changed or misrouted UDP reply")
                }
                let now = ProcessInfo.processInfo.systemUptime
                peaks.gap = max(peaks.gap, now - lastDelivery)
                lastDelivery = now
                total.received += 1
            }
            peaks.round = max(peaks.round, lastDelivery - start)
            if total.received % rate == 0 {
                let end = try Sample(hev: worker)
                peakRSS = max(peakRSS, end.rssBytes)
                if total.received % (rate * 5) == 0 || total.received == planned {
                    window += 1
                    var row = receipt(end, after: previous, since: prior, peaks: peaks)
                    row["window"] = window
                    try emit("FV_UDP_WINDOW", row)
                    total.round = max(total.round, peaks.round)
                    total.gap = max(total.gap, peaks.gap)
                    total.lag = max(total.lag, peaks.lag)
                    previous = end
                    prior = total
                    peaks = FanoutCounts()
                    if bounded && end.uptime - first.uptime >= Double(duration) { break }
                }
            }
        }
        stage = "drain"
        guard ports.count == sessions, total.received == total.sent, total.received == planned || bounded,
              recv(fd, &buffer, buffer.count, MSG_DONTWAIT) < 0, errno == EAGAIN,
              !flow.pendingPackets().contains(where: { $0.count >= 20 && ($0[0] >> 4 == 6 ? $0[6] : $0[9]) == 17 }) else {
            throw ProbeError("unexpected additional datagrams or missing sessions")
        }
        stage = "complete"
    } catch {
        failure = error
        total.round = max(total.round, peaks.round)
        total.gap = max(total.gap, peaks.gap, ProcessInfo.processInfo.systemUptime - lastDelivery)
        total.lag = max(total.lag, peaks.lag)
    }
    let end = try failure == nil ? previous : Sample(hev: worker)
    var row = receipt(end, after: first, since: FanoutCounts(), peaks: total)
    row["planned_seconds"] = duration
    row["planned_packets"] = planned
    row["wall_limited"] = bounded && total.received < planned
    row["unique_peers"] = ports.count
    #if FV_UDP_COST
    let adapterEnd = flow.fanoutCPU()
    if runtimeStudy { print("FV_GO_AFTER=" + XRayGetDesktopVPNRuntimeMetrics()) }
    row["flow_read_s"] = adapterEnd.readSeconds - adapterStart.readSeconds
    row["flow_write_s"] = adapterEnd.writeSeconds - adapterStart.writeSeconds
    row["flow_reads"] = adapterEnd.readBatches - adapterStart.readBatches
    row["flow_writes"] = adapterEnd.writeBatches - adapterStart.writeBatches
    #endif
    row["stage"] = stage
    row["passed"] = failure == nil
    stop()
    row["queue_after_stop"] = queueSnapshot()
    try emit("FV_UDP_FANOUT", row)
    if let failure { throw failure }
}
