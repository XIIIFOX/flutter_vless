// Unidirectional owned UDP origin. Sender and receiver run on different
// threads. Only the sender invokes the original nonblocking reply callback.
private let videoSize = 1280, videoRate = 4096, videoBurst = 8
#if FV_VIDEO_RECOVERY
private let videoGroups = 32
#elseif FV_VIDEO_DRAIN
private let videoGroups = 8
#else
private let videoGroups = 4
#endif

// Keep absolute deadlines when a VM coalesces timer wakeups. No more than
// videoGroups may start in any half-length recovery period.
private struct VideoClock {
    private var recent = [Double](repeating: -.infinity, count: videoGroups)
    private var slot = 0
    func deadline(_ ideal: Double) -> Double {
        max(ideal, recent[slot] + Double(videoGroups * videoBurst) / Double(2 * videoRate))
    }
    mutating func record(_ began: Double) {
        recent[slot] = began
        slot = (slot + 1) % recent.count
    }
}

#if FV_SENDER_TRACE
// The interval is measured in Mach ticks. Keep the final absolute deadline
// untouched, including the sliding recovery cap. No polling between waits.
private func nextWake(now: UInt64, due: UInt64, limit: UInt64) -> UInt64 {
    precondition(now < due && limit > 0)
    return now + min(due - now, limit)
}
#endif

private func isSolicitation(_ packet: Data) -> Bool {
    guard packet.count >= 64, packet.count <= 65575, packet[0] >> 4 == 6,
          packet[6] == 58, packet[7] == 255, packet[40] == 135, packet[41] == 0,
          packet[48] != 255, packet[4..<6].elementsEqual(bytes16(packet.count - 40)) else { return false }
    var offset = 64
    while offset < packet.count {
        guard offset + 2 <= packet.count, packet[offset + 1] > 0 else { return false }
        offset += Int(packet[offset + 1]) * 8
    }
    let pseudo = Array(packet[8..<40]) + [0, 0] + bytes16(packet.count - 40) + [0, 0, 0, 58]
    return offset == packet.count && checksum(pseudo + packet.dropFirst(40)) == 0
}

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
#if FV_SENDER_TRACE
    // One writer, joined before export. Allocate and initialize all rows
    // before taking the first sample. Never format or perform I/O in a burst.
    private struct TraceRow {
        var ideal = -1.0, due = 0.0
        var before: UInt64 = 0, after: UInt64 = 0
        var began = 0.0, end = 0.0
        var waits = 0, aborted = 0, sent = 0
    }
    private var trace = [TraceRow]()
    private var traceScale = 1.0
    private var traceLimit = UInt64.max
    private var traceShortened = 0
    private let sliced = ProcessInfo.processInfo.environment["FV_SENDER_SLICED"] == "1"

    func prepareTrace(_ planned: Int) {
        trace = [TraceRow](repeating: TraceRow(), count: planned / videoBurst)
    }

    func writeTrace() throws {
        guard let path = ProcessInfo.processInfo.environment["FV_SENDER_TRACE_FILE"],
              path.hasPrefix("/") else { throw ProbeError("absolute sender trace path required") }
        let fd = path.withCString {
            Darwin.open($0, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, mode_t(0o600))
        }
        guard fd >= 0 else { throw ProbeError("create sender trace errno=\(errno)") }
        let file = FileHandle(fileDescriptor: fd, closeOnDealloc: true)
        var csv = "ideal,due,before,after,began,end,waits,aborted,sent\n"
        for row in trace {
            if row.ideal < 0 { break }
            let before = Double(row.before) / traceScale, after = Double(row.after) / traceScale
            csv += "\(row.ideal),\(row.due),\(before),\(after),\(row.began),\(row.end),"
            csv += "\(row.waits),\(row.aborted),\(row.sent)\n"
            if csv.utf8.count >= 65536 {
                try file.write(contentsOf: Data(csv.utf8))
                csv.removeAll(keepingCapacity: true)
            }
        }
        if !csv.isEmpty { try file.write(contentsOf: Data(csv.utf8)) }
        try file.close()
        print("FV_SENDER_POLICY=\(sliced ? 1 : 0),\(traceShortened),\(traceLimit),\(traceScale)")
    }
#endif
#if FV_VIDEO_DRAIN
    private var sendTimes = [Double]()
    func began(_ group: Int) -> Double { lock.withLock { sendTimes[group] } }
    // Called after join. Count group starts in sliding windows to make the
    // actual concentration of traffic explicit when a timer fires late.
    func maxGroups(in seconds: Double) -> Int {
        var first = 0, peak = 0
        for (i, began) in sendTimes.enumerated() {
            while began - sendTimes[first] >= seconds { first += 1 }
            peak = max(peak, i - first + 1)
        }
        return peak
    }
#endif

    init(_ send: @escaping ([UInt8]) throws -> Void) { sendReply = send }

    func launch(start: Double, count: Int) {
#if FV_VIDEO_DRAIN
        sendTimes.reserveCapacity(count / videoBurst)
#endif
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
#if FV_SENDER_TRACE
            self.traceScale = scale
            if self.sliced { self.traceLimit = UInt64((scale / 512).rounded(.up)) }
#endif
            var clock = VideoClock()
            var last = start
            for base in stride(from: 0, to: count, by: videoBurst) {
                if self.lock.withLock({ self.cancelled }) { return }
                let ideal = start + Double(base) / Double(videoRate)
                let due = clock.deadline(ideal)
                let ticks = UInt64((due * scale).rounded(.up))
#if FV_SENDER_TRACE
                // Reuse the original deadline checks. No wait means equal
                // timestamps. An interrupted wait still uses the same deadline.
                var waits = 0, aborted = 0
                let before = mach_absolute_time()
                var after = before
                while after < ticks {
                    let wake = nextWake(now: after, due: ticks, limit: self.traceLimit)
                    if wake < ticks { self.traceShortened += 1 }
                    let result = mach_wait_until(wake)
                    after = mach_absolute_time()
                    waits += 1
                    if result == KERN_ABORTED { aborted += 1 }
                    if result != KERN_SUCCESS && result != KERN_ABORTED {
                        self.lock.withLock { self.failed = true }
                        return
                    }
                }
#else
                while mach_absolute_time() < ticks {
                    let result = mach_wait_until(ticks)
                    if result != KERN_SUCCESS && result != KERN_ABORTED {
                        self.lock.withLock { self.failed = true }
                        return
                    }
                }
#endif
                let began = ProcessInfo.processInfo.systemUptime
                clock.record(began)
#if FV_VIDEO_DRAIN
                self.lock.withLock { self.sendTimes.append(began) }
#endif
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
#if FV_SENDER_TRACE
                self.trace[base / videoBurst] = TraceRow(
                    ideal: ideal, due: due, before: before, after: after, began: began, end: end,
                    waits: waits, aborted: aborted, sent: sent)
#endif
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

    func complete(_ planned: Int) -> Bool {
        received == planned && reordered == 0 && duplicates == 0 && bad == 0
    }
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
#if FV_SENDER_TRACE
    sender.prepareTrace(planned)
#endif
    let firstFlow = flow.fanoutCPU()
    let first = try Sample(origin: sender.cpu, hev: worker)
    var current = VideoReceive(), previous = VideoReceive()
    var prior = first, priorFlow = firstFlow, peak = first.rssBytes
    var last = first.uptime, gap = 0.0, maxGap = 0.0
    var highest = -1, windows = 0
    var timedOut = false
#if FV_VIDEO_DRAIN
    var latencies = [Double]()
    latencies.reserveCapacity(planned / videoBurst)
#endif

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
            row["clock_groups"] = videoGroups
#if FV_VIDEO_DRAIN
            latencies.sort()
            row["sample_count"] = latencies.count
            row["max_groups_10ms"] = sender.maxGroups(in: 0.01)
            row["max_groups_100ms"] = sender.maxGroups(in: 0.1)
            if !latencies.isEmpty {
                for p in [50, 95, 99, 100] {
                    row["latency_p\(p)_ms"] = latencies[(latencies.count * p - 1) / 100]
                }
            }
#endif
            row["timed_out"] = timedOut
            row["drain_ms"] = (end.uptime - (status.end ?? end.uptime)) * 1000
            var holes = 0, longest = 0, missing = 0, firstMissing = -1, lastMissing = -1
            for id in 0..<sent.sent {
                if seen[id / 64] & (UInt64(1) << (id & 63)) != 0 { missing = 0; continue }
                if missing == 0 { holes += 1 }
                if firstMissing == -1 { firstMissing = id }
                lastMissing = id
                missing += 1
                longest = max(longest, missing)
            }
            row["missing_ranges"] = holes
            row["longest_missing"] = longest
            row["first_missing"] = firstMissing
            row["last_missing"] = lastMissing
            row["unsent"] = planned - sent.sent
            row["sender_failed"] = status.failed
            row["sender_seconds"] = (status.end ?? end.uptime) - first.uptime
            row["tail_ms"] = (end.uptime - last) * 1000
            row["sent_by_100ms"] = sender.profile()
            row["passed"] = !timedOut && !status.failed && sent.sent == planned && current.complete(planned)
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

#if FV_SPIKE
    try spikeSample(first, state: "start", sent: 0, verified: 0, flow: flow)
#endif
    sender.launch(start: first.uptime, count: planned)
    defer { sender.finish() }
    var nextCheck = first.uptime, nextRSS = first.uptime + 1
    while true {
        let now = ProcessInfo.processInfo.systemUptime
        if now >= nextCheck || current.received == planned {
            let status = sender.status()
            if let ended = status.end, (current.received == status.sent || now >= ended + 2),
               flow.pendingPackets().isEmpty { break }
            if status.end == nil && now - first.uptime > Double(duration) * 1.5 + 10 {
                timedOut = true
                sender.finish()
                continue  // allow the same drain after a cancelled send
            }
            if now >= nextRSS {
                let snapshot = try Sample(origin: sender.cpu, hev: worker)
#if FV_SPIKE
                try spikeSample(snapshot, state: "transfer", sent: status.sent, verified: current.received, flow: flow)
#endif
                peak = max(peak, snapshot.rssBytes)
                nextRSS += 1
                if status.end == nil && now - first.uptime >= Double(windows + 1) * 5 {
                    try report(snapshot, flow.fanoutCPU(), total: false)
                }
            }
            nextCheck = now + 0.01
        }
        guard let packet = flow.receive(until: Date().addingTimeInterval(0.01), where: { _ in true }) else { continue }
        guard let payload = parseUDP(packet, from: target, to: source), payload.count == videoSize else {
            if isSolicitation(packet) { current.control += 1 } else { current.bad += 1 }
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
#if FV_VIDEO_DRAIN
        if id % videoBurst == 0 { latencies.append((verified - sender.began(id / videoBurst)) * 1000) }
#endif
        gap = max(gap, verified - last)
        maxGap = max(maxGap, gap)
        last = verified
    }
    sender.finish()
    let end = try Sample(origin: sender.cpu, hev: worker)
    let finalFlow = flow.fanoutCPU()
#if FV_SPIKE
    try spikeSample(end, state: "end", sent: sender.status().sent, verified: current.received, flow: flow)
#endif
    try report(end, finalFlow, total: false)
    try report(end, finalFlow, total: true)
#if FV_SPIKE
    // Exclude the cooldown from all existing CPU, rate and loss gates.
    for delay in [1.0, 5.0, 15.0] {
        Thread.sleep(forTimeInterval: max(0, end.uptime + delay - ProcessInfo.processInfo.systemUptime))
        let idle = try Sample(origin: sender.cpu, hev: worker)
        try spikeSample(idle, state: "idle", sent: sender.status().sent, verified: current.received, flow: flow)
    }
    guard flow.pendingPackets().isEmpty else { throw ProbeError("unexpected late delivery during cooldown") }
#endif
#if FV_SENDER_TRACE
    try sender.writeTrace()
#endif
    guard !timedOut, !sender.status().failed, sender.status().sent == planned,
          current.complete(planned) else { throw ProbeError("incomplete UDP video") }
}
