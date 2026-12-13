// Metadata for three explicitly supplied fixture endpoints. Never duplicate a
// descriptor, read payload, enumerate descriptors, or change socket options.
private final class FixtureSocketClock: @unchecked Sendable {
    private struct Point {
        let start, end: Double
        let rx, tx, outOfOrder, retransmits, rxAfter: UInt64
        let nread, nwrite: Int32
        let sendBuffer: UInt32

        var columns: [Any] {
            [start, end, rx, tx, nread, nwrite, sendBuffer, outOfOrder, retransmits, rxAfter]
        }
    }

    private struct Frame {
        let start, end: Double
        let origin, hev, client: Point?

        var values: [String: Any] {
            func entry(_ point: Point?) -> Any {
                guard let point else { return NSNull() }
                return point.columns
            }
            return ["origin": entry(origin), "hev": entry(hev), "client": entry(client)]
        }
    }

    private let queue = DispatchQueue(label: "owned-intel-socket-clock")
    private let sourceLock = NSLock()
    private let historyLock = NSLock()
    private var sourceFD: Int32 = -1
    private var timer: DispatchSourceTimer?
    private var baseline: Frame?
    private var history = [Frame?](repeating: nil, count: 400)
    private var total = 0

    func setOrigin(_ descriptor: Int32) {
        sourceLock.withLock { sourceFD = descriptor }
    }

    private static func info(_ fd: Int32) -> tcp_connection_info? {
        var tcp = tcp_connection_info()
        var size = socklen_t(MemoryLayout.size(ofValue: tcp))
        guard getsockopt(fd, IPPROTO_TCP, TCP_CONNECTION_INFO, &tcp, &size) == 0,
              size == MemoryLayout.size(ofValue: tcp) else { return nil }
        return tcp
    }

    private static func pending(_ fd: Int32, _ option: Int32) -> Int32 {
        var bytes: Int32 = 0
        var size = socklen_t(MemoryLayout.size(ofValue: bytes))
        guard getsockopt(fd, SOL_SOCKET, option, &bytes, &size) == 0,
              size == MemoryLayout.size(ofValue: bytes) else { return -1 }
        return bytes
    }

    private static func point(_ fd: Int32) -> Point? {
        let start = ProcessInfo.processInfo.systemUptime
        guard fd >= 0, let first = info(fd) else { return nil }
        let nread = pending(fd, SO_NREAD)
        let nwrite = pending(fd, SO_NWRITE)
        // Queue reads and TCP counters are separate syscalls. Only subtract a
        // queue depth from rx when rx is stable across both observations.
        guard let last = info(fd), first.tcpi_rxbytes <= last.tcpi_rxbytes else { return nil }
        return Point(start: start, end: ProcessInfo.processInfo.systemUptime,
                     rx: first.tcpi_rxbytes, tx: first.tcpi_txbytes,
                     outOfOrder: first.tcpi_rxoutoforderbytes,
                     retransmits: first.tcpi_txretransmitbytes, rxAfter: last.tcpi_rxbytes,
                     nread: nread, nwrite: nwrite, sendBuffer: first.tcpi_snd_sbbytes)
    }

    private func frame(client: Int32) -> Frame {
        let start = ProcessInfo.processInfo.systemUptime
        let origin = sourceLock.withLock { Self.point(sourceFD) }
        let fd = fv_socks_descriptor()
        let reading = Self.point(fd)
        let hev = fv_socks_descriptor() == fd ? reading : nil
        let endpoint = Self.point(client)
        return Frame(start: start, end: ProcessInfo.processInfo.systemUptime,
                     origin: origin, hev: hev, client: endpoint)
    }

    // Called by the receiver after the nonce and before releasing the sender.
    func start(client: Int32) {
        baseline = frame(client: client)
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now() + .milliseconds(20), repeating: .milliseconds(20),
                       leeway: .milliseconds(1))
        timer.setEventHandler { [weak self] in
            guard let self else { return }
            let next = self.frame(client: client)
            self.historyLock.withLock {
                self.history[self.total % self.history.count] = next
                self.total += 1
            }
        }
        self.timer = timer
        timer.activate()
    }

    // Receiver only. Join the timer before the client descriptor can close.
    func stop() {
        guard let timer else { return }
        timer.cancel()
        queue.sync {}
        self.timer = nil
    }

    private func snapshot(from begin: Double, to end: Double) -> [Frame]? {
        // Don't wait for a fresh sample or block the client on a sampling syscall.
        guard historyLock.try() else { return nil }
        defer { historyLock.unlock() }
        var picked: [Frame] = []
        for i in stride(from: total - 1, through: max(0, total-history.count), by: -1) {
            guard let frame = history[i % history.count] else { break }
            if frame.end < begin - 0.08 { break }
            if frame.start <= end + 0.08 { picked.append(frame) }
        }
        return picked.reversed()
    }

    private static func blind(_ points: [Point], from begin: Double, to end: Double) -> [[Double]] {
        // Mark intervals >3 target periods without an observation entirely
        // inside the gap. A long syscall cannot establish a precise timestamp.
        var cursor = begin
        var spans: [[Double]] = []
        for point in points where point.start >= begin && point.end <= end {
            if point.start - cursor > 0.060 { spans.append([cursor, point.start]) }
            if point.end - point.start > 0.060 { spans.append([point.start, point.end]) }
            cursor = point.end
        }
        if cursor == begin || end - cursor > 0.060 { spans.append([cursor, end]) }
        return spans
    }

    func receipt(from begin: Double, to end: Double) -> [String: Any] {
        let snapshot = snapshot(from: begin, to: end)
        let frames = snapshot ?? []
        let all = [baseline].compactMap { $0 } + frames
        return ["status": snapshot == nil ? "busy" : (frames.isEmpty ? "empty" : "sampled"),
                "from": begin, "to": end, "period_ms": 20,
                "columns": ["start_s", "end_s", "rxbytes", "txbytes", "nread", "nwrite",
                            "snd_sbbytes", "rx_out_of_order", "retransmit_bytes", "rxbytes_after"],
                "baseline": baseline?.values ?? [:], "samples": frames.map(\.values),
                "blind_s": ["origin": Self.blind(all.compactMap(\.origin), from: begin, to: end),
                            "hev": Self.blind(all.compactMap(\.hev), from: begin, to: end),
                            "client": Self.blind(all.compactMap(\.client), from: begin, to: end)]]
    }
}
