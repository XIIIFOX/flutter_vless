// Unidirectional owned UDP origin. Sender and receiver run on different
// threads. Only the sender invokes the original nonblocking reply callback.
private let videoSize = 1280, videoRate = 4096, videoBurst = 8

private func videoBody(_ id: Int) -> [UInt8] {
    var bytes = bytes16(id >> 16) + bytes16(id)
    bytes.reserveCapacity(videoSize)
    for i in 4..<videoSize { bytes.append(UInt8(truncatingIfNeeded: id + i * 31)) }
    return bytes
}

private struct VideoSend {
    var sent = 0
    var lag = 0.0, wake = 0.0, gap = 0.0, burst = 0.0
    mutating func record(_ count: Int, _ start: Double, _ end: Double,
                         _ ideal: Double, _ deadline: Double, _ last: Double) {
        sent += count
        lag = max(lag, start - ideal)
        wake = max(wake, start - deadline)
        gap = max(gap, start - last)
        burst = max(burst, end - start)
    }
}

private final class VideoOrigin: @unchecked Sendable {
    let cpu = PacketBridgeProbe.ThreadCPU()
    private let sendReply: ([UInt8]) throws -> Void
    private let lock = NSLock()
    private let group = DispatchGroup()
    private var cancelled = false, failed = false
    private var ended: Double?
    private var all = VideoSend(), interval = VideoSend()
    private var bins = [Int]()

    init(_ send: @escaping ([UInt8]) throws -> Void) { sendReply = send }

    func launch(start: Double, count: Int) {
        DispatchQueue(label: "owned-udp-video-origin", qos: .userInitiated).async(group: group) {
            self.cpu.start()
            defer {
                self.cpu.stop()
                self.lock.withLock { self.ended = ProcessInfo.processInfo.systemUptime }
            }
            var info = mach_timebase_info_data_t()
            guard mach_timebase_info(&info) == KERN_SUCCESS, info.numer > 0, info.denom > 0 else {
                self.lock.withLock { self.failed = true }
                return
            }
            let scale = 1e9 * Double(info.denom) / Double(info.numer)
            let period = Double(videoBurst) / Double(videoRate)
            var last = start
            for base in stride(from: 0, to: count, by: videoBurst) {
                if self.lock.withLock({ self.cancelled }) { return }
                let ideal = start + Double(base) / Double(videoRate)
                // Bound recovery to 4/3 speed. Never drop scheduled IDs.
                let due = base == 0 ? start : max(ideal, last + period * 0.75)
                let ticks = UInt64((due * scale).rounded(.up))
                while mach_absolute_time() < ticks {
                    let result = mach_wait_until(ticks)
                    if result != KERN_SUCCESS && result != KERN_ABORTED {
                        self.lock.withLock { self.failed = true }
                        return
                    }
                }
                let began = ProcessInfo.processInfo.systemUptime
                var sent = 0
                do {
                    for id in base..<(base + videoBurst) {
                        try self.sendReply(videoBody(id))
                        sent += 1
                    }
                } catch {
                    self.lock.withLock { self.failed = true }
                }
                let end = ProcessInfo.processInfo.systemUptime
                self.lock.withLock {
                    self.all.record(sent, began, end, ideal, due, last)
                    self.interval.record(sent, began, end, ideal, due, last)
                    // Attribute each group once, at completion, including a partial send.
                    let bin = Int((end - start) * 10)
                    while self.bins.count <= bin { self.bins.append(0) }
                    self.bins[bin] += sent
                }
                if sent != videoBurst { return }
                last = began
            }
        }
    }

    func finish() {
        lock.withLock { cancelled = true }
        group.wait()
    }

    func status() -> (end: Double?, sent: Int, failed: Bool) {
        lock.withLock { (ended, all.sent, failed) }
    }
    func profile() -> [Int] { lock.withLock { bins } }
    func sample(total: Bool) -> VideoSend {
        lock.withLock {
            if total { return all }
            let result = interval
            interval = VideoSend()
            return result
        }
    }
}

private struct VideoReceive {
    var received = 0, reordered = 0, duplicates = 0, bad = 0, control = 0
}

private func runVideo(flow: ProbeFlow, source: UDPEndpoint, target: UDPEndpoint,
                      worker: PacketBridgeProbe.ThreadCPU,
                      sendReply: @escaping ([UInt8]) throws -> Void) throws {
    let env = ProcessInfo.processInfo.environment
    guard let duration = Int(env["FV_VIDEO_SECONDS"] ?? "60"), (1...7200).contains(duration) else {
        throw ProbeError("invalid UDP video duration")
    }
    typealias Sample = PacketBridgeProbe.ProcessSample
    typealias FlowSample = (readSeconds: Double, writeSeconds: Double, readBatches: Int, writeBatches: Int)
    let planned = duration * videoRate
    var seen = [UInt64](repeating: 0, count: (planned + 63) / 64)
    let sender = VideoOrigin(sendReply)
    let firstFlow = flow.fanoutCPU()
    let first = try Sample(origin: sender.cpu, hev: worker)
    var current = VideoReceive(), previous = VideoReceive()
    var prior = first, priorFlow = firstFlow, peak = first.rssBytes
    var last = first.uptime, gap = 0.0, maxGap = 0.0
    var highest = -1, windows = 0
    let plannedWindows = (duration + 4) / 5

    func report(_ end: Sample, _ flowEnd: FlowSample, total: Bool) throws {
        let start = total ? first : prior
        let counts = total ? VideoReceive() : previous
        let flowStart = total ? firstFlow : priorFlow
        let elapsed = end.uptime - start.uptime
        let scale = 100 / elapsed
        let process = end.cpuSeconds - start.cpuSeconds
        let client = end.clientCPU - start.clientCPU
        let origin = end.originCPU - start.originCPU
        let sent = sender.sample(total: total)
        let received = current.received - counts.received
        peak = max(peak, end.rssBytes)
        var row: [String: Any] = [
            "seconds": elapsed, "elapsed_s": end.uptime - first.uptime,
            "sent": sent.sent, "received": received, "bytes": received * videoSize,
            "mbit_s": Double(received * videoSize * 8) / elapsed / 1e6,
            "offered_mbit_s": Double(sent.sent * videoSize * 8) / elapsed / 1e6,
            "reordered": current.reordered - counts.reordered, "duplicates": current.duplicates - counts.duplicates,
            "control_packets": current.control - counts.control,
            "bad_packets": current.bad - counts.bad, "max_gap_ms": (total ? maxGap : gap) * 1000,
            "max_lag_ms": sent.lag * 1000, "max_wake_lag_ms": sent.wake * 1000,
            "max_send_gap_ms": sent.gap * 1000, "max_burst_ms": sent.burst * 1000,
            "cpu_pct": process * scale, "client_cpu_pct": client * scale, "origin_cpu_pct": origin * scale,
            "remaining_cpu_pct": (process - client - origin) * scale,
            "hev_cpu_pct": (end.hevCPU - start.hevCPU) * scale,
            "flow_read_cpu_pct": (flowEnd.readSeconds - flowStart.readSeconds) * scale,
            "flow_write_cpu_pct": (flowEnd.writeSeconds - flowStart.writeSeconds) * scale,
            "read_batches": flowEnd.readBatches - flowStart.readBatches,
            "write_batches": flowEnd.writeBatches - flowStart.writeBatches,
            "rss_bytes": end.rssBytes, "peak_rss_bytes": peak
        ]
        if total {
            let status = sender.status()
            row["planned_seconds"] = duration
            row["planned_packets"] = planned
            row["lost"] = sent.sent - received
            row["unsent"] = planned - sent.sent
            row["sender_failed"] = status.failed
            row["sender_seconds"] = (status.end ?? end.uptime) - first.uptime
            row["tail_ms"] = (end.uptime - last) * 1000
            row["sent_by_100ms"] = sender.profile()
            row["passed"] = !status.failed && sent.sent == planned && received == planned &&
                current.duplicates == 0 && current.bad == 0
        } else {
            windows += 1
            row["window"] = windows
            previous = current
            prior = end
            priorFlow = flowEnd
            gap = 0
        }
        let json = try JSONSerialization.data(withJSONObject: row, options: [.sortedKeys])
        print((total ? "FV_UDP_VIDEO=" : "FV_UDP_VIDEO_WINDOW=") + String(decoding: json, as: UTF8.self))
    }

    sender.launch(start: first.uptime, count: planned)
    defer { sender.finish() }
    var nextCheck = first.uptime, nextRSS = first.uptime + 1
    while true {
        let now = ProcessInfo.processInfo.systemUptime
        if now >= nextCheck || current.received == planned {
            let status = sender.status()
            if let ended = status.end, (current.received == status.sent || now >= ended + 2),
               flow.pendingPackets().isEmpty { break }
            if now - first.uptime > Double(duration) * 1.5 + 10 { break }
            if now >= nextRSS {
                let snapshot = try Sample(origin: sender.cpu, hev: worker)
                peak = max(peak, snapshot.rssBytes)
                nextRSS += 1
                if windows + 1 < plannedWindows && now - first.uptime >= Double(windows + 1) * 5 {
                    try report(snapshot, flow.fanoutCPU(), total: false)
                }
            }
            nextCheck = now + 0.01
        }
        guard let packet = flow.receive(until: Date().addingTimeInterval(0.01), where: { _ in true }) else { continue }
        guard let payload = parseUDP(packet, from: target, to: source), payload.count == videoSize else {
            // Diagnostic subset of rejected packets. The existing strict gate
            // still counts IPv6 neighbour solicitations as unexpected input.
            if packet.count >= 64, packet[0] >> 4 == 6, packet[6] == 58,
               packet[40] == 135, packet[41] == 0 { current.control += 1 }
            current.bad += 1
            continue
        }
        let id = (Int(payload[0]) << 24) | (Int(payload[1]) << 16) | (Int(payload[2]) << 8) | Int(payload[3])
        guard id < planned, payload == videoBody(id) else { current.bad += 1; continue }
        let mask = UInt64(1) << (id & 63)
        if seen[id / 64] & mask != 0 { current.duplicates += 1; continue }
        seen[id / 64] |= mask
        if id < highest { current.reordered += 1 }
        highest = max(highest, id)
        current.received += 1
        let verified = ProcessInfo.processInfo.systemUptime
        gap = max(gap, verified - last)
        maxGap = max(maxGap, gap)
        last = verified
    }
    sender.finish()
    let end = try Sample(origin: sender.cpu, hev: worker)
    let finalFlow = flow.fanoutCPU()
    try report(end, finalFlow, total: false)
    try report(end, finalFlow, total: true)
    guard !sender.status().failed, sender.status().sent == planned, current.received == planned,
          current.duplicates == 0, current.bad == 0 else { throw ProbeError("incomplete UDP video") }
}
