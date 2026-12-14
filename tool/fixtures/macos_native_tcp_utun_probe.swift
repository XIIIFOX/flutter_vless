#if MACOS_HEV_NATIVE_TCP_UTUN
import Foundation
import Darwin
import HevSocks5Tunnel
import CXRay

private let source = "10.0.85.2"
private let target = "192.0.2.1"
#if MACOS_HEV_NATIVE_SHIPPED
private let mtu = 1500
private let shippedRuntime = true
#else
private let mtu = 4000
private let shippedRuntime = false
#endif

private struct FixtureFailure: Error, CustomStringConvertible {
    let description: String
    init(_ description: String) { self.description = description }
}

private func emitReceipt(_ prefix: String, _ row: [String: Any]) {
    guard let json = try? JSONSerialization.data(withJSONObject: row, options: [.sortedKeys]) else { return }
    print("\(prefix)=\(String(decoding: json, as: UTF8.self))")
    fflush(stdout)
}

private struct TransferFailure: Error, CustomStringConvertible {
    let kind: String
    let streamOffset: Int
    let systemError: Int32
    let bytesReadInBlock: Int

    var description: String {
        "\(kind) at byte \(streamOffset) (errno \(systemError), \(bytesReadInBlock) bytes read in block)"
    }
}

private struct BlockReceiveTiming {
    let readStartedAt: Double
    let firstReceiveAt: Double
    let lastReceiveAt: Double
    let verifiedAt: Double
}

private func readExactBlock(_ fd: Int32, expected: Data, streamOffset: Int) throws -> BlockReceiveTiming {
    let readStartedAt = ProcessInfo.processInfo.systemUptime
    var firstReceiveAt = readStartedAt
    var received = Data(count: expected.count)
    var offset = 0
    while offset < expected.count {
        let (count, error) = received.withUnsafeMutableBytes { bytes in
            let count = recv(fd, bytes.baseAddress!.advanced(by: offset), bytes.count - offset, 0)
            return (count, count < 0 ? errno : 0)
        }
        if count < 0 && error == EINTR { continue }
        guard count > 0 else {
            let kind = count == 0 ? "premature_eof" : "recv_error"
            throw TransferFailure(kind: kind, streamOffset: streamOffset + offset,
                                  systemError: error, bytesReadInBlock: offset)
        }
        if offset == 0 { firstReceiveAt = ProcessInfo.processInfo.systemUptime }
        offset += count
    }
    let lastReceiveAt = ProcessInfo.processInfo.systemUptime
    guard received == expected else {
        let difference = zip(received, expected).enumerated().first { $0.element.0 != $0.element.1 }
        let differingByte = difference?.offset ?? offset
        throw TransferFailure(kind: "byte_mismatch", streamOffset: streamOffset + differingByte,
                              systemError: 0, bytesReadInBlock: offset)
    }
    return BlockReceiveTiming(readStartedAt: readStartedAt, firstReceiveAt: firstReceiveAt,
                              lastReceiveAt: lastReceiveAt, verifiedAt: ProcessInfo.processInfo.systemUptime)
}

private final class OriginTiming: @unchecked Sendable {
    struct Block {
        let sequence: Int
        let scheduledAt: Double
        let generatedAt: Double
        var sendReturnedAt: Double?
    }

    private let lock = NSLock()
    private var startupTimes = [String: Double]()
    var startup: [String: Double] {
        get { lock.withLock { startupTimes } }
        set { lock.withLock { startupTimes = newValue } }
    }
    private var firstGeneratedAt: Double?
    // At 80 blocks/s this retains over 6 seconds of sender history in constant space.
    private var recent = [Block?](repeating: nil, count: 512)

    func recordGeneration(sequence: Int, scheduledAt: Double) {
        let generatedAt = ProcessInfo.processInfo.systemUptime
        lock.withLock {
            if sequence == 0 { firstGeneratedAt = generatedAt }
            recent[sequence % recent.count] = Block(sequence: sequence, scheduledAt: scheduledAt, generatedAt: generatedAt)
        }
    }

    func recordSendReturn(sequence: Int) {
        let sendReturnedAt = ProcessInfo.processInfo.systemUptime
        lock.withLock { recent[sequence % recent.count]?.sendReturnedAt = sendReturnedAt }
    }

    func firstGeneration() -> Double? {
        lock.withLock { firstGeneratedAt }
    }

    func block(_ sequence: Int) -> Block? {
        lock.withLock {
            guard let block = recent[sequence % recent.count], block.sequence == sequence else { return nil }
            return block
        }
    }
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
              localPort == 0 || (UInt16(packet[local]) << 8) | UInt16(packet[local + 1]) == localPort else { return nil }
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

private struct DownlinkProgress {
    private var lastDataWrite: (startedAt: Double, completedAt: Double)?
    private(set) var payloadBytes = 0
    private(set) var gapCount = 0
    private var longestGaps: [(duration: Double, receipt: [String: Any])] = []

    mutating func record(payload: Int, startedAt: Double, completedAt: Double) {
        let beforeBytes = payloadBytes
        payloadBytes += payload
        if let lastDataWrite {
            let gap = completedAt - lastDataWrite.completedAt
            if gap >= 0.25 {
                gapCount += 1
                let receipt: [String: Any] = ["gap_s": gap,
                                              "before_write_started_uptime_s": lastDataWrite.startedAt,
                                              "before_write_completed_uptime_s": lastDataWrite.completedAt,
                                              "after_write_started_uptime_s": startedAt,
                                              "after_write_completed_uptime_s": completedAt,
                                              "tcp_payload_bytes_before": beforeBytes,
                                              "tcp_payload_bytes_after": payloadBytes]
                longestGaps.append((gap, receipt))
                longestGaps.sort { $0.duration > $1.duration }
                if longestGaps.count > 8 { longestGaps.removeLast() }
            }
        }
        lastDataWrite = (startedAt, completedAt)
    }

    var receipts: [[String: Any]] { longestGaps.map(\.receipt) }
}

/// A fixture adapter for our control fd. Production continues to read Apple's packetFlow.
private final class OwnedUtunFlow: TunnelPacketFlow, @unchecked Sendable {
    private let fd: Int32
    private let queue = DispatchQueue(label: "owned-intel-utun-read")
    private let lock = NSLock()
    private var active = false
    private var localPort: UInt16 = 0
    private var firstFailure: [String: Any]?
    private var workerStopExpected = false
    private var sendRetries: [Int32: Int] = [:]
    private var foreignDownlinkPackets = 0
    private var upPackets = 0
    private var uplinkCallbacks = 0
    private var largestUplinkBatch = 0
    private var downPackets = 0
    private var downDataSegments = 0
    private var downlinkProgress = DownlinkProgress()
    private var ignoredPackets = 0
    private var acks = 0
    private var lastAck: (UInt32, UInt64)?
    private var ackAdvance = [0, 0, 0, 0, 0]
    private var ackGaps = [0, 0, 0, 0, 0, 0]
    private var traceThreshold: Int?
    private var tailTrace = [[String: Any]]()

    init(fd: Int32) { self.fd = fd }

    func begin(localPort: UInt16, traceThreshold: Int? = nil) {
        lock.withLock {
            self.localPort = localPort
            self.traceThreshold = traceThreshold
            tailTrace.removeAll(keepingCapacity: true)
            active = true
            firstFailure = nil
            workerStopExpected = false
            sendRetries.removeAll(keepingCapacity: true)
            foreignDownlinkPackets = 0
            upPackets = 0
            uplinkCallbacks = 0
            largestUplinkBatch = 0
            downPackets = 0
            downDataSegments = 0
            downlinkProgress = DownlinkProgress()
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

    func expectWorkerStop() {
        lock.withLock { workerStopExpected = true }
    }

    func recordWorkerExit(phase: String, result: Int32) {
        let expected = lock.withLock { workerStopExpected }
        emitReceipt("MACOS_NATIVE_TCP_HEV_EXIT", ["phase": phase, "result": result, "stop_requested": expected])
        if !expected || result != 0 { markFailure("hev_worker_exit", detail: Int(result)) }
    }

    func markFailure(_ kind: String, error: Int32 = 0, detail: Int = 0) {
        let value: [String: Any] = ["kind": kind, "errno": error, "detail": detail,
                                    "uptime_ns": DispatchTime.now().uptimeNanoseconds]
        let isFirst = lock.withLock {
            guard firstFailure == nil else { return false }
            firstFailure = value
            return true
        }
        if isFirst { emitReceipt("MACOS_NATIVE_TCP_FIRST_FAILURE", value) }
    }

    func statistics() -> [String: Any] {
        lock.withLock {
            var result: [String: Any] = ["uplink_callbacks": uplinkCallbacks, "largest_uplink_batch": largestUplinkBatch,
             "up_packets": upPackets, "down_packets": downPackets, "down_data_segments": downDataSegments,
             "ignored_packets": ignoredPackets, "pure_ack_packets": acks, "failed": firstFailure != nil,
             "first_failure": firstFailure as Any? ?? NSNull(),
             "send_retries_total": sendRetries.values.reduce(0, +),
             "send_retries_by_errno": Dictionary(uniqueKeysWithValues: sendRetries.map { (String($0.key), $0.value) }),
             "foreign_downlink_packets": foreignDownlinkPackets,
             "utun_downlink_tcp_payload_bytes_written": downlinkProgress.payloadBytes,
             "utun_downlink_gaps_at_least_250ms": downlinkProgress.gapCount,
             "utun_downlink_longest_gaps": downlinkProgress.receipts,
             "ack_advance_bytes_histogram": zip(["0", "1..1460", "1461..2920", "2921..8000", ">8000"],
                                               ackAdvance).reduce(into: [:]) { $0[$1.0] = $1.1 },
             "ack_arrival_gap_ms_histogram": zip(["<=0.2", "0.2..1", "1..2", "2..5", "5..20", ">20"],
                                                 ackGaps).reduce(into: [:]) { $0[$1.0] = $1.1 }]
            if traceThreshold != nil { result["endpoint_tail_events"] = tailTrace }
            return result
        }
    }

    private func record(_ segment: TCPSegment) {
        lock.withLock {
            upPackets += 1
            guard segment.payload == 0, segment.flags & 0x17 == 0x10 else { return }
            acks += 1
            let now = DispatchTime.now().uptimeNanoseconds
            if let traceThreshold, downlinkProgress.payloadBytes >= traceThreshold, tailTrace.count < 256 {
                tailTrace.append(["kind": "ack", "uptime_s": ProcessInfo.processInfo.systemUptime,
                                  "advance": lastAck.map { segment.acknowledgement &- $0.0 } ?? 0])
            }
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
            while self.lock.withLock({ self.active }) {
                if self.lock.withLock({ self.firstFailure != nil }) {
                    // Hold this pending read until pause, without a loop of
                    // immediate empty completions and bridge rearms.
                    Thread.sleep(forTimeInterval: 0.02)
                    continue
                }
                let ready = poll(&pending, 1, 100)
                let pollError = ready < 0 ? errno : 0
                if ready == 0 || pollError == EINTR { continue }
                if ready < 0 || pending.revents & Int16(POLLIN) == 0 {
                    self.markFailure("utun_poll", error: pollError, detail: Int(pending.revents))
                    continue
                }
                var packets: [Data] = []
                for _ in 0..<64 {
                    let count = recv(self.fd, &buffer, buffer.count, 0)
                    if count < 0 && (errno == EAGAIN || errno == EWOULDBLOCK) { break }
                    if count < 0 && errno == EINTR { continue }
                    guard count > 0 else { self.markFailure("utun_read", error: count < 0 ? errno : 0); break }
                    guard let (packet, family) = TunnelPacketBridge.decode(Data(buffer.prefix(count)), mtu: mtu) else {
                        self.markFailure("utun_decode", detail: count)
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
        guard packets.count == protocols.count else {
            markFailure("packet_family_count_mismatch", detail: packets.count - protocols.count)
            return false
        }
        let port = lock.withLock { localPort }
        // One deadline per batch, armed by the first transient write failure.
        var retryDeadline: DispatchTime?
        for (packet, family) in zip(packets, protocols) {
            guard family.int32Value == AF_INET,
                  let segment = TCPSegment(packet, uplink: false, localPort: port) else {
                lock.withLock { foreignDownlinkPackets += 1 }
                continue
            }
            guard let frame = TunnelPacketBridge.encode(packet, family: AF_INET, mtu: mtu) else {
                markFailure("utun_encode", detail: packet.count)
                return false
            }
            let writeStart = segment.payload > 0 ? ProcessInfo.processInfo.systemUptime : nil
            guard sendFrame(frame, retryDeadline: &retryDeadline) else { return false }
            let writeEnd = writeStart.map { _ in ProcessInfo.processInfo.systemUptime }
            lock.withLock {
                downPackets += 1
                if let writeStart, let writeEnd {
                    downDataSegments += 1
                    // This is TCP payload accepted by the kernel's utun socket, including any repeats.
                    downlinkProgress.record(payload: segment.payload, startedAt: writeStart, completedAt: writeEnd)
                    if let traceThreshold, downlinkProgress.payloadBytes >= traceThreshold, tailTrace.count < 256 {
                        tailTrace.append(["kind": "data", "uptime_s": writeEnd, "size": segment.payload,
                                          "total_data_bytes": downlinkProgress.payloadBytes])
                    }
                }
            }
        }
        return true
    }

    private func sendFrame(_ frame: Data, retryDeadline: inout DispatchTime?) -> Bool {
        while true {
            let (count, error) = frame.withUnsafeBytes { bytes in
                let count = send(fd, bytes.baseAddress, bytes.count, MSG_DONTWAIT)
                return (count, count < 0 ? errno : 0)
            }
            if count == frame.count { return true }
            let transient = error == EINTR || error == EAGAIN || error == EWOULDBLOCK || error == ENOBUFS
            guard count < 0, transient else {
                markFailure("utun_write", error: error, detail: count)
                return false
            }
            let now = DispatchTime.now()
            let deadline = retryDeadline ?? now + .milliseconds(50)
            retryDeadline = deadline
            guard now < deadline else {
                markFailure("utun_write_retry_exhausted", error: error, detail: count)
                return false
            }
            lock.withLock { sendRetries[error, default: 0] += 1 }
            let remaining = deadline.uptimeNanoseconds - now.uptimeNanoseconds
            Thread.sleep(forTimeInterval: Double(min(2_000_000, remaining)) / 1e9)
        }
    }

}

private struct OwnedVisionFixture {
    let configuration: URL
    let originPort: UInt16
    let socksPort: UInt16
    let pressure: Bool
    let longNormal: Bool
    let churn: Bool
    let idleChurnControl: Bool
    let videoChurn: Bool
    let endpointMode: String?

    init(_ arguments: [String]) throws {
        let longFlag = shippedRuntime ? "--long-shipped-normal" : "--long-prepared-normal"
        let extended = arguments.count == 6 && arguments[5] == longFlag &&
            arguments[4] == "normal"
        let endpoint = !shippedRuntime && arguments.count == 6 && arguments[4] == "normal" &&
            ["--endpoint-default", "--endpoint-nodelay", "--endpoint-steady"].contains(arguments[5])
        #if MACOS_CHURN_GO_DIAGNOSTICS
        videoChurn = arguments.count == 6 && arguments[5] == "--video-churn" && arguments[4] == "normal"
        idleChurnControl = arguments.count == 6 && arguments[5] == "--churn-idle-control" && arguments[4] == "normal"
        #else
        videoChurn = false
        idleChurnControl = false
        #endif
        #if MACOS_TCP_CHURN
        churn = videoChurn || idleChurnControl || (arguments.count == 6 && arguments[5] == "--churn" && arguments[4] == "normal")
        #else
        churn = false
        #endif
        guard arguments.count == 5 || extended || endpoint || churn, arguments[1].hasPrefix("/"),
              let origin = UInt16(arguments[2]), let socks = UInt16(arguments[3]),
              origin > 1023, socks > 1023, origin != socks,
              ["normal", "pressure"].contains(arguments[4]) else {
            throw FixtureFailure("Invalid owned Vision fixture arguments")
        }
        configuration = URL(fileURLWithPath: arguments[1])
        originPort = origin
        socksPort = socks
        pressure = arguments[4] == "pressure"
        longNormal = extended
        endpointMode = endpoint ? String(arguments[5].dropFirst("--endpoint-".count)) : nil
    }

    var shippedDuration: Int {
        pressure ? 90 : 600
    }

    func startCore(phase: String, phaseStarted: Double) throws -> [String: Any] {
        let assets = URL(fileURLWithPath: "example/macos/Runner/xray", isDirectory: true).standardizedFileURL
        let raw = try Data(contentsOf: configuration, options: .mappedIfSafe)
        guard (1...64 * 1024 * 1024).contains(raw.count) else { throw FixtureFailure("Invalid Vision fixture config length") }
        func startupSnapshot() throws -> [String: Any] {
            let elapsed = ProcessInfo.processInfo.systemUptime - phaseStarted
            var usage = rusage()
            let runtime = NativeFixture.runtimeMetrics(elapsed: elapsed, pressure: pressure)
            guard getrusage(RUSAGE_SELF, &usage) == 0, shippedRuntime || runtime != nil else {
                throw FixtureFailure("Could not capture the Vision startup memory policy")
            }
            return ["go_runtime": runtime as Any? ?? NSNull(), "process_rss_high_water_bytes": usage.ru_maxrss,
                    "phase_elapsed_s": elapsed]
        }
        var error: NSError?
        XRaySetDesktopVPNMemoryLimit()
        let beforeStart = try startupSnapshot()
        let beforePolicy = NativeFixture.effectiveMemoryPolicy()
        guard shippedRuntime || phase != "first_connection" || beforePolicy == "gogc=100 gomemlimit_bytes=201326592" else {
            throw FixtureFailure("A fresh Vision process must start at the 192 MiB desktop policy")
        }
        guard XRaySetAssetLocation(assets.path, &error), XRayStartPrivate(raw, nil, &error) else {
            throw error ?? POSIXError(.EIO) as NSError
        }
        let beforeRefresh: [String: Any]
        let afterRefresh: [String: Any]
        do {
            beforeRefresh = try startupSnapshot()
            XRayRefreshDesktopMemoryLimit()
            afterRefresh = try startupSnapshot()
        } catch {
            XRayStop()
            throw error
        }
        print("MACOS_HEV_XRAY_MEMORY_POLICY=\(NativeFixture.effectiveMemoryPolicy() ?? "unavailable")")
        print("MACOS_HEV_XRAY_VERSION=\(XRayGetVersion())")
        return ["before_core_start": beforeStart, "before_immediate_refresh": beforeRefresh,
                "after_immediate_refresh": afterRefresh]
    }
}

private enum NativeFixture {
    static func verifyRunner(arguments: [String]) throws {
        let env = ProcessInfo.processInfo.environment
        #if arch(arm64)
        let runnerArch = "ARM64"
        #elseif arch(x86_64)
        let runnerArch = "X64"
        #else
        #error("The hosted native TCP probe requires arm64 or x86_64")
        #endif
        #if MACOS_TCP_CHURN
        let isChurnPush = arguments.first == "--owned-vision"
            && ["--churn", "--churn-idle-control", "--video-churn"].contains(arguments.last ?? "")
            && env["GITHUB_JOB"] == "macos-tcp-churn"
            && env["GITHUB_WORKFLOW"] == "macOS short TCP regression" && env["GITHUB_EVENT_NAME"] == "push"
        #else
        let isChurnPush = false
        #endif
        let expected = ["CI": "true", "GITHUB_ACTIONS": "true", "RUNNER_ENVIRONMENT": "github-hosted",
                        "RUNNER_OS": "macOS", "RUNNER_ARCH": runnerArch, "GITHUB_EVENT_NAME": isChurnPush ? "push" : "workflow_dispatch",
                        "GITHUB_REF": "refs/heads/fr/macos-connected-progress-cpu"]
        guard expected.allSatisfy({ env[$0.key] == $0.value }), fixture_native_supported_arch(), geteuid() == 0 else {
            throw FixtureFailure("The native TCP fixture requires its dedicated GitHub-hosted macOS test job")
        }
    }

    private static func validMemoryLimit(_ limit: Int, pressure: Bool) -> Bool {
        let mib = 1024 * 1024
        return pressure ? limit >= 192 * mib && limit <= 384 * mib && limit % (32 * mib) == 0 : limit == 192 * mib
    }

    static func effectiveMemoryPolicy() -> String? {
        #if MACOS_HEV_NATIVE_SHIPPED
        return nil
        #else
        return XRayGetRuntimeMemoryPolicy()
        #endif
    }

    static func runtimeMetrics(elapsed: Double, pressure: Bool) -> [String: Any]? {
        #if MACOS_HEV_NATIVE_SHIPPED
        return nil
        #else
        let raw = Data(XRayGetDesktopVPNRuntimeMetrics().utf8)
        guard var metrics = (try? JSONSerialization.jsonObject(with: raw)) as? [String: Any],
              metrics["gogc"] as? Int == 100, let limit = metrics["memory_limit_bytes"] as? Int,
              validMemoryLimit(limit, pressure: pressure),
              metrics["gc_cycles"] as? Int != nil else { return nil }
        metrics["elapsed_s"] = elapsed
        return metrics
        #endif
    }

    static func run(arguments: [String]) throws {
        try verifyRunner(arguments: arguments)
        let vision = try arguments.first == "--owned-vision" ? OwnedVisionFixture(arguments) : nil
        let defaultSoak = arguments == ["--sustained-seconds", "2700"]
        guard shippedRuntime ? vision != nil : (vision != nil || arguments.isEmpty || defaultSoak) else {
            throw FixtureFailure("Use the short, sustained, or dedicated owned Vision fixture")
        }
        let longNormal = vision?.longNormal == true
        let endpoint = vision?.endpointMode != nil
        let soak = shippedRuntime || longNormal || endpoint || (vision?.pressure ?? defaultSoak)
        let endpointSeconds = vision?.endpointMode == "steady" ? 180 : 10
        let first = endpoint ? endpointSeconds : longNormal ? 3600 : (shippedRuntime ? (vision?.shippedDuration ?? 600) : (soak ? 2700 : 30))
        let reconnect = soak ? 10 : 5
        let sharedOrigin = try vision.map { try PacketBridgeProbe.openLoopbackListener(port: $0.originPort) }
        defer { if let sharedOrigin { close(sharedOrigin.fd) } }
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
            try download(seconds: first, phase: "first_connection", ifindex: ifindex,
                         flow: flow, gate: gate, soak: soak, vision: vision, sharedOrigin: sharedOrigin)
            if vision?.churn == true { return }
            try download(seconds: reconnect, phase: "reconnected", ifindex: ifindex,
                         flow: flow, gate: gate, soak: soak, vision: vision, sharedOrigin: sharedOrigin)
        }
        let closeStatus = Darwin.close(fd)
        let closeError = closeStatus == 0 ? 0 : errno
        var targetRestored = false
        var defaultRestored = false
        for _ in 0..<20 {
            targetRestored = (try? (route(target) == before)) == true
            defaultRestored = (try? (route("default") == defaultBefore)) == true
            if targetRestored && defaultRestored { break }
            Thread.sleep(forTimeInterval: 0.1)
        }
        emitReceipt("MACOS_NATIVE_TCP_ROUTE_CLEANUP", [
            "closed_owned_fd": closeStatus == 0, "close_errno": closeError,
            "test_route_restored": targetRestored, "default_ipv4_restored": defaultRestored,
        ])
        guard closeStatus == 0, targetRestored, defaultRestored else {
            throw FixtureFailure("Route ownership after closing the fixture differs from baseline")
        }
        try result.get()
        print("PASS native Darwin TCP, exact forwarding and reconnect, owned host route restored")
    }

    #if MACOS_TCP_CHURN
    private static func churnResourceSample(stage: String, round: Int, elapsed: Double,
                                            bridge: TunnelPacketBridge, allowPolicyGrowth: Bool = false) throws -> [String: Any] {
        var rss: UInt64 = 0, footprint: UInt64 = 0, mallocUsed: UInt64 = 0, mallocReserved: UInt64 = 0
        var created: UInt64 = 0, destroyed: UInt64 = 0, live: UInt64 = 0, peak: UInt64 = 0
        var rings: UInt64 = 0, ringPeak: UInt64 = 0
        fv_hev_tcp_session_stats(&created, &destroyed, &live, &peak, &rings, &ringPeak)
        guard fixture_churn_memory(&rss, &footprint, &mallocUsed, &mallocReserved) == 0,
              let runtime = runtimeMetrics(elapsed: elapsed, pressure: allowPolicyGrowth) else {
            throw FixtureFailure("Missing process or Go memory counters during TCP churn")
        }
        var cpu = rusage()
        guard getrusage(RUSAGE_SELF, &cpu) == 0 else { throw POSIXError(.EIO) }
        let cpuSeconds = Double(cpu.ru_utime.tv_sec + cpu.ru_stime.tv_sec) +
            Double(cpu.ru_utime.tv_usec + cpu.ru_stime.tv_usec) / 1e6
        let counters = bridge.statistics()
        var row: [String: Any] = [
            "stage": stage, "round": round, "elapsed_s": elapsed, "pid": getpid(),
            "rss_bytes": rss, "footprint_bytes": footprint, "process_cpu_s": cpuSeconds,
            "process_user_cpu_s": Double(cpu.ru_utime.tv_sec) + Double(cpu.ru_utime.tv_usec) / 1e6,
            "process_system_cpu_s": Double(cpu.ru_stime.tv_sec) + Double(cpu.ru_stime.tv_usec) / 1e6,
            "malloc_in_use_bytes": mallocUsed, "malloc_allocated_bytes": mallocReserved,
            "go": runtime, "hev_created": created, "hev_destroyed": destroyed, "hev_live": live,
            "hev_peak": peak, "hev_ring_bytes": rings, "hev_ring_peak_bytes": ringPeak,
            "bridge_queued_bytes": counters.queuedBytes, "bridge_peak_queued_bytes": counters.peakQueuedBytes,
            "bridge_up_packets": counters.upPackets, "bridge_down_packets": counters.downPackets,
            "bridge_backpressure_waits": counters.backpressureWaits,
        ]
        #if MACOS_CHURN_GO_DIAGNOSTICS
        let encoded = Data(XRayGetChurnRuntimeMetrics().utf8)
        guard let classes = try JSONSerialization.jsonObject(with: encoded) as? [String: NSNumber] else {
            throw FixtureFailure("Missing diagnostic Go memory classes")
        }
        row["go_classes"] = classes
        #endif
        return row
    }

    private static func churnSeries(originFD: Int32, ifindex: UInt32, profileDirectory: URL, idleControl: Bool,
                                    flow: OwnedUtunFlow, bridge: TunnelPacketBridge) throws {
        let start = ProcessInfo.processInfo.systemUptime
        func sample(_ stage: String, round: Int) throws {
            // The measuring process also contains the tunnel: drain temporary
            // Foundation JSON objects on every tick, including the idle controls.
            try autoreleasepool {
                let row = try churnResourceSample(stage: stage, round: round, elapsed: ProcessInfo.processInfo.systemUptime - start,
                                                  bridge: bridge)
                emitReceipt("MACOS_TCP_CHURN_SAMPLE", row)
                #if MACOS_CHURN_GO_DIAGNOSTICS
                if stage == "baseline_start" || (stage == "before_burst" && round == 1) ||
                    ["drain_60", "after_gc_5s", "after_return_pages_5s", "idle_control_after_gc"].contains(stage) {
                    guard fixture_emit_churn_vm(stage, Int32(round)) == 0 else {
                        throw FixtureFailure("Could not measure the fixture's Darwin VM regions")
                    }
                }
                #endif
            }
        }
        #if MACOS_CHURN_GO_DIAGNOSTICS
        func profile(_ label: String) throws {
            let path = profileDirectory.appendingPathComponent("churn-" + label + ".pprof")
            guard XRayWriteChurnHeapProfile(path.path) == "ok" else {
                throw FixtureFailure("Could not save the requested Go heap profile")
            }
            emitReceipt("MACOS_TCP_CHURN_PROFILE", ["label": label, "elapsed_s": ProcessInfo.processInfo.systemUptime - start])
        }
        #endif
        try sample("baseline_start", round: 0)
        // Sample at the identical cadence before first traffic to warm the observer.
        for _ in 1...5 { Thread.sleep(forTimeInterval: 1); try sample("baseline", round: 0) }
        #if MACOS_CHURN_GO_DIAGNOSTICS
        if idleControl {
            // A second fresh process on the same runner supplies the zero-traffic
            // post-GC reference. No collection perturbs the measured three waves.
            try profile("idle_natural")
            guard fixture_emit_churn_vm("idle_before_gc", 0) == 0 else {
                throw FixtureFailure("Could not measure the idle control's Darwin VM regions")
            }
            guard XRayRunChurnMemoryDiagnostic("gc") == "gc" else {
                throw FixtureFailure("Idle control GC failed")
            }
            Thread.sleep(forTimeInterval: 5)
            try sample("idle_control_after_gc", round: 0)
            try profile("idle_after_gc")
            return
        }
        try profile("baseline")
        #endif
        for round in 1...3 {
            let client = Process()
            client.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
            client.arguments = ["tool/fixtures/tcp_session_churn.py", "--ifindex", String(ifindex),
                                "--round", String(round), "--config", profileDirectory.appendingPathComponent("client.json").path]
            client.standardInput = FileHandle(fileDescriptor: originFD, closeOnDealloc: false)
            client.standardOutput = FileHandle.standardOutput
            client.standardError = FileHandle.standardError
            try sample("before_burst", round: round)
            try client.run()
            defer { if client.isRunning { client.terminate(); client.waitUntilExit() } }
            let launched = ProcessInfo.processInfo.systemUptime
            while client.isRunning {
                try sample("burst", round: round)
                guard ProcessInfo.processInfo.systemUptime - launched < 40 else {
                    throw FixtureFailure("The isolated traffic generator exceeded its deadline")
                }
                Thread.sleep(forTimeInterval: 0.5)
            }
            client.waitUntilExit()
            guard client.terminationStatus == 0, flow.statistics()["failed"] as? Bool == false else {
                throw FixtureFailure("The short TCP connections or bridge failed")
            }
            try sample("drain_0", round: round)
            let stopped = ProcessInfo.processInfo.systemUptime
            for second in 1...60 {
                let wait = stopped + Double(second) - ProcessInfo.processInfo.systemUptime
                if wait > 0 { Thread.sleep(forTimeInterval: wait) }
                let stage = [5, 30, 60].contains(second) ? "drain_\(second)" : "draining"
                try sample(stage, round: round)
            }
        }
        #if MACOS_CHURN_GO_DIAGNOSTICS
        // Explicit interventions are deliberately after all natural cooldowns and
        // never included in the observed normal memory or CPU measurements.
        try profile("natural_end")
        for action in ["gc", "return_pages"] {
            guard XRayRunChurnMemoryDiagnostic(action) == action else {
                throw FixtureFailure("Diagnostic runtime refused its labeled intervention")
            }
            try sample("after_" + action, round: 3)
            Thread.sleep(forTimeInterval: 5)
            try sample("after_" + action + "_5s", round: 3)
            try profile("after_" + action)
        }
        let released = malloc_zone_pressure_relief(nil, 0)
        emitReceipt("MACOS_TCP_CHURN_MALLOC_RELIEF", ["reported_bytes": released])
        try sample("after_malloc_relief", round: 3)
        #endif
    }
    #endif

    static func payload(_ index: Int) -> Data {
        var block = PacketBridgeProbe.sustainedBlock
        var sequence = UInt64(index).bigEndian
        withUnsafeBytes(of: &sequence) { block.replaceSubrange(0..<8, with: $0) }
        return block
    }

    static func download(seconds: Int, phase: String, ifindex: UInt32,
                         flow: OwnedUtunFlow, gate: TunnelPacketFlowReadGate, soak: Bool,
                         vision: OwnedVisionFixture?, sharedOrigin: (fd: Int32, port: UInt16)?) throws {
        let phaseStarted = ProcessInfo.processInfo.systemUptime
        let origin = try sharedOrigin ?? PacketBridgeProbe.openLoopbackListener()
        defer { if sharedOrigin == nil { close(origin.fd) } }
        let startupMemory = try vision?.startCore(phase: phase, phaseStarted: phaseStarted)
        let port = try vision?.socksPort ?? PacketBridgeProbe.startEmbeddedCore(originPort: origin.port, policy: .coreDesktop)
        var workerLaunched = false
        var workerStopped = false
        defer { if !workerLaunched || workerStopped { XRayStop() } }
        let pressure = vision?.pressure == true
        let memoryQueue = DispatchQueue(label: "owned-vision-desktop-memory")
        let memoryPoller: DispatchSourceTimer? = vision.map { _ in
            let timer = DispatchSource.makeTimerSource(queue: memoryQueue)
            timer.schedule(deadline: .now() + .seconds(2), repeating: .seconds(2), leeway: .milliseconds(200))
            timer.setEventHandler { XRayRefreshDesktopMemoryLimit() }
            timer.activate()
            return timer
        }
        defer { if let memoryPoller { memoryPoller.cancel(); memoryQueue.sync {} } }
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
        let chunksPerSecond = 80
        let blockSize = PacketBridgeProbe.sustainedBlock.count
        flow.begin(localPort: vision?.churn == true ? 0 : localPort, traceThreshold: vision?.endpointMode != nil ? seconds * chunksPerSecond * blockSize - 2 * blockSize : nil)
        defer { flow.pause() }
        let bridge = try makeProbeBridge(flow: gate, mtu: mtu) { flow.markFailure("swift_bridge_failure") }
        defer { if !workerLaunched || workerStopped { bridge.shutdown() } }
        #if MACOS_PROBE_JOIN_QUIT
        let workerStop = ProbeWorkerStop()
        #else
        let workerDone = DispatchSemaphore(value: 0)
        #endif
        let serverDone = DispatchGroup()
        let originReady = DispatchSemaphore(value: 0)
        let startBulk = DispatchSemaphore(value: 0)
        let originTiming = OriginTiming()
        let originCPU = PacketBridgeProbe.ThreadCPU()
        let hevCPU = PacketBridgeProbe.ThreadCPU()
        let originQueue = DispatchQueue(label: "owned-intel-loopback-origin")
        let chunks = seconds * chunksPerSecond
        let nonce = Data("owned-darwin-fixture-\(phase)".utf8)
        bridge.start()
        workerLaunched = true
        DispatchQueue.global().async {
            hevCPU.start()
            defer {
                hevCPU.stop()
                #if MACOS_PROBE_JOIN_QUIT
                workerStop.workerDidExit()
                #else
                workerDone.signal()
                #endif
            }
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
            flow.recordWorkerExit(phase: phase, result: runProbeWorker(bridge, config: config))
        }
        var stopRequested = false
        func stopWorker() -> Bool {
            if stopRequested { return workerStopped }
            stopRequested = true
            flow.expectWorkerStop()
            bridge.pause()
            flow.pause()
            #if MACOS_PROBE_JOIN_QUIT
            workerStop.requestQuit { hev_socks5_tunnel_quit() }
            let result = workerStop.wait(until: .now() + 5)
            workerStopped = result.drained
            let noRemainingPCBs = result.drained ? fixture_report_hev_stopped_state() : false
            emitReceipt("MACOS_NATIVE_TCP_JOIN_QUIT", [
                "phase": phase, "worker_exited": result.workerExited, "quit_finished": result.quitFinished,
                "quit_pending_on_worker_join": result.quitPendingWhenWorkerExited,
                "all_lwip_lists_empty": noRemainingPCBs,
            ])
            #else
            DispatchQueue.global().async { hev_socks5_tunnel_quit() }
            workerStopped = workerDone.wait(timeout: .now() + 5) == .success
            #endif
            if !workerStopped { flow.markFailure("hev_stop_timeout", error: ETIMEDOUT) }
            return workerStopped
        }
        defer { _ = stopWorker() }
        #if MACOS_TCP_CHURN
        if let vision, vision.churn {
            #if MACOS_CHURN_GO_DIAGNOSTICS
            if vision.videoChurn {
                try VideoChurn.run(originFD: origin.fd, ifindex: ifindex, config: vision.configuration,
                                   sample: { stage, round, elapsed in
                    let flowStats = flow.statistics()
                    guard flowStats["failed"] as? Bool == false else {
                        throw FixtureFailure("Bridge failed during video replay")
                    }
                    // Continue observing if the shipping Go limit scales in response to a real peak.
                    var row = try churnResourceSample(stage: stage, round: round, elapsed: elapsed,
                                                      bridge: bridge, allowPolicyGrowth: true)
                    // Thread time overlaps both process user and system time.
                    row["hev_thread_cpu_s"] = try hevCPU.seconds()
                    for key in ["pure_ack_packets", "down_data_segments", "uplink_callbacks",
                                "utun_downlink_tcp_payload_bytes_written", "send_retries_total"] {
                        row[key] = flowStats[key]
                    }
                    return row
                }, emit: emitReceipt)
            } else {
                try churnSeries(originFD: origin.fd, ifindex: ifindex,
                                profileDirectory: vision.configuration.deletingLastPathComponent(),
                                idleControl: vision.idleChurnControl, flow: flow, bridge: bridge)
            }
            #else
            try churnSeries(originFD: origin.fd, ifindex: ifindex,
                            profileDirectory: vision.configuration.deletingLastPathComponent(),
                            idleControl: false, flow: flow, bridge: bridge)
            #endif
            guard stopWorker(), flow.statistics()["failed"] as? Bool == false else {
                throw FixtureFailure("HEV or the bridge failed during TCP churn")
            }
            return
        }
        #endif
        let originFD = fcntl(origin.fd, F_DUPFD_CLOEXEC, 0)
        guard originFD >= 0 else { throw FixtureFailure("Could not retain the owned origin for its worker") }
        serverDone.enter()
        originQueue.async {
            originCPU.start()
            defer { close(originFD); originCPU.stop(); serverDone.leave() }
            let acceptStarted = ProcessInfo.processInfo.systemUptime
            guard let connection = try? acceptFixtureOrigin(originFD) else {
                flow.markFailure("origin_accept")
                return
            }
            let accepted = ProcessInfo.processInfo.systemUptime
            defer { close(connection) }
            if let mode = vision?.endpointMode {
                var flag: Int32 = 1
                let expected: Int32 = mode == "nodelay" ? 1 : 0
                var size = socklen_t(MemoryLayout<Int32>.size)
                guard (expected == 0 || setsockopt(connection, IPPROTO_TCP, TCP_NODELAY, &flag, size) == 0),
                      getsockopt(connection, IPPROTO_TCP, TCP_NODELAY, &flag, &size) == 0,
                      (flag != 0) == (expected != 0) else {
                    flow.markFailure("unexpected_origin_nodelay", detail: Int(flag))
                    return
                }
            }
            let nonceReadStarted = ProcessInfo.processInfo.systemUptime
            guard PacketBridgeProbe.read(connection, nonce.count) == nonce else {
                flow.markFailure("origin_nonce")
                return
            }
            let nonceRead = ProcessInfo.processInfo.systemUptime
            originReady.signal()
            let bulkWaitStarted = ProcessInfo.processInfo.systemUptime
            guard startBulk.wait(timeout: .now() + 5) == .success else {
                flow.markFailure("origin_bulk_start_timeout", error: ETIMEDOUT)
                return
            }
            let bulkWaitReturned = ProcessInfo.processInfo.systemUptime
            // Publish once, outside the measured handshake and before serverDone.leave().
            defer {
                originTiming.startup = [
                    "origin_accept_started": acceptStarted, "origin_accepted": accepted,
                    "origin_nonce_read_started": nonceReadStarted, "origin_nonce_read": nonceRead,
                    "origin_ready_signal": nonceRead, "origin_bulk_wait_started": bulkWaitStarted,
                    "origin_bulk_wait_returned": bulkWaitReturned
                ]
            }
            let started = ProcessInfo.processInfo.systemUptime
            for index in 0..<chunks {
                let scheduledAt = started + Double(index) / Double(chunksPerSecond)
                let wait = scheduledAt - ProcessInfo.processInfo.systemUptime
                if wait > 0 { Thread.sleep(forTimeInterval: wait) }
                let block = payload(index)
                originTiming.recordGeneration(sequence: index, scheduledAt: scheduledAt)
                if !PacketBridgeProbe.write(connection, block) {
                    flow.markFailure("origin_send", error: errno, detail: index)
                    return
                }
                originTiming.recordSendReturn(sequence: index)
            }
        }

        var address = sockaddr_in(sin_len: UInt8(MemoryLayout<sockaddr_in>.size), sin_family: sa_family_t(AF_INET),
                                  sin_port: UInt16(80).bigEndian, sin_addr: in_addr(s_addr: inet_addr(target)),
                                  sin_zero: (0, 0, 0, 0, 0, 0, 0, 0))
        let connectStarted = ProcessInfo.processInfo.systemUptime
        let connected = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                connect(client, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        if connected != 0 {
            flow.markFailure("client_connect", error: errno)
            diagnosticSnapshot(phase: phase, flow: flow, bridge: bridge, client: client)
            throw FixtureFailure("Darwin TCP failed to connect through the fixture")
        }
        let connectedAt = ProcessInfo.processInfo.systemUptime
        let nonceStarted = connectedAt
        guard PacketBridgeProbe.write(client, nonce) else {
            flow.markFailure("client_nonce_send", error: errno)
            diagnosticSnapshot(phase: phase, flow: flow, bridge: bridge, client: client)
            throw FixtureFailure("Origin handshake token was not sent")
        }
        let nonceSent = ProcessInfo.processInfo.systemUptime
        guard originReady.wait(timeout: .now() + 5) == .success else {
            flow.markFailure("origin_ready_timeout", error: ETIMEDOUT)
            diagnosticSnapshot(phase: phase, flow: flow, bridge: bridge, client: client)
            throw FixtureFailure("The loopback origin did not acknowledge the nonce")
        }
        let readyWaitReturned = ProcessInfo.processInfo.systemUptime
        let initialRuntimeMetrics = runtimeMetrics(elapsed: 0, pressure: pressure)
        var periodicRuntimeMetrics: [[String: Any]] = []
        let first = try PacketBridgeProbe.ProcessSample(origin: originCPU, hev: hevCPU)
        let bulkSignal = ProcessInfo.processInfo.systemUptime
        startBulk.signal()
        var previous = first
        var firstReadStarted: Double?
        var firstReceive: Double?
        var firstBlockVerifiedAt: Double?
        var finalBlockTiming: BlockReceiveTiming?
        // The progress gap still covers the nonce and the first block; only
        // the bulk-rate clock starts after the origin consumed the nonce.
        var latestProgress = nonceStarted
        var maxGap = 0.0
        var windowGap = 0.0
        var peakRSS = first.rssBytes
        var gapEvents = 0
        var longestGaps: [(seconds: Double, row: [String: Any])] = []
        var previousWindowReportSeconds: Double?
        for chunk in 0..<chunks {
            let timing: BlockReceiveTiming
            do {
                timing = try readExactBlock(client, expected: payload(chunk), streamOffset: chunk * blockSize)
            } catch let failure as TransferFailure {
                flow.markFailure(failure.kind, error: failure.systemError, detail: failure.streamOffset)
                if gapEvents > 0 {
                    emitReceipt("MACOS_NATIVE_TCP_PROGRESS_GAPS", ["phase": phase, "count": gapEvents,
                                                                  "events": longestGaps.map(\.row)])
                }
                diagnosticSnapshot(phase: phase, flow: flow, bridge: bridge, client: client,
                                   verifiedBytes: chunk * blockSize, failure: failure, first: first,
                                   maxGap: max(maxGap, ProcessInfo.processInfo.systemUptime - latestProgress))
                throw failure
            }
            if chunk == 0 {
                firstReadStarted = timing.readStartedAt
                firstReceive = timing.firstReceiveAt
                firstBlockVerifiedAt = timing.verifiedAt
            }
            if chunk + 1 == chunks { finalBlockTiming = timing }
            let now = timing.verifiedAt
            let gap = now - latestProgress
            maxGap = max(maxGap, gap)
            if soak { windowGap = max(windowGap, gap) }
            // Report the longest gaps after transfer so diagnostics do not block the reader on stdout.
            if gap >= 0.25 {
                gapEvents += 1
                var event: [String: Any] = [
                    "block_index": chunk, "stream_offset": chunk * blockSize,
                    "gap_s": gap, "verified_at_elapsed_s": now - first.uptime,
                    "client_previous_progress_uptime_s": latestProgress,
                    "client_read_started_uptime_s": timing.readStartedAt,
                    "client_first_recv_uptime_s": timing.firstReceiveAt,
                    "client_last_recv_uptime_s": timing.lastReceiveAt,
                    "client_verified_uptime_s": now,
                ]
                if let previousWindowReportSeconds { event["client_previous_window_report_s"] = previousWindowReportSeconds }
                if let origin = originTiming.block(chunk) {
                    event["origin_scheduled_uptime_s"] = origin.scheduledAt
                    event["origin_generated_uptime_s"] = origin.generatedAt
                    if let sent = origin.sendReturnedAt { event["origin_send_returned_uptime_s"] = sent }
                }
                longestGaps.append((gap, event))
                longestGaps.sort { $0.seconds > $1.seconds }
                if longestGaps.count > 8 { longestGaps.removeLast() }
            }
            previousWindowReportSeconds = nil
            latestProgress = now
            if (chunk + 1) % (5 * chunksPerSecond) == 0 {
                // This synchronous probe has no run loop to drain Foundation's
                // temporary JSON objects between reports.
                try autoreleasepool {
                    let sample = try PacketBridgeProbe.ProcessSample(origin: originCPU, hev: hevCPU)
                    peakRSS = max(peakRSS, sample.rssBytes)
                    try sample.report(after: previous, phase: phase, verifiedBytes: 5 * chunksPerSecond * blockSize,
                                      elapsed: sample.uptime - first.uptime, bridge: bridge,
                                      nativeProgressGap: soak ? windowGap : nil)
                    if (chunk + 1) % (60 * chunksPerSecond) == 0,
                       let metrics = runtimeMetrics(elapsed: sample.uptime - first.uptime, pressure: pressure) {
                        periodicRuntimeMetrics.append(metrics)
                    }
                    previousWindowReportSeconds = ProcessInfo.processInfo.systemUptime - now
                    previous = sample
                    windowGap = 0
                }
            }
        }
        var extra = UInt8(0)
        let tail = recv(client, &extra, 1, 0)
        let tailError = tail < 0 ? errno : 0
        guard tail == 0, serverDone.wait(timeout: .now() + 5) == .success else {
            let failure = TransferFailure(kind: tail < 0 ? "tail_recv_error" : tail > 0 ? "extra_payload" : "origin_stop_timeout",
                                          streamOffset: chunks * blockSize, systemError: tailError,
                                          bytesReadInBlock: max(tail, 0))
            flow.markFailure(failure.kind, error: failure.systemError, detail: failure.streamOffset)
            diagnosticSnapshot(phase: phase, flow: flow, bridge: bridge, client: client,
                               verifiedBytes: chunks * blockSize, failure: failure, first: first, maxGap: maxGap)
            throw failure
        }
        var tcp = tcp_connection_info()
        var size = socklen_t(MemoryLayout.size(ofValue: tcp))
        let tcpStatus = getsockopt(client, IPPROTO_TCP, TCP_CONNECTION_INFO, &tcp, &size)
        if tcpStatus != 0 || size != MemoryLayout.size(ofValue: tcp) {
            flow.markFailure("kernel_tcp_info", error: tcpStatus != 0 ? errno : 0, detail: Int(size))
            diagnosticSnapshot(phase: phase, flow: flow, bridge: bridge, client: client,
                               verifiedBytes: chunks * blockSize, first: first, maxGap: maxGap)
            throw FixtureFailure("Darwin TCP statistics were unavailable")
        }
        let elapsed = previous.uptime - first.uptime
        let offered = chunks * blockSize
        let rate = Double(offered) * 8 / elapsed / 1e6
        let finalRuntimeMetrics = runtimeMetrics(elapsed: elapsed, pressure: pressure)
        guard stopWorker() else {
            diagnosticSnapshot(phase: phase, flow: flow, bridge: bridge, client: client,
                               verifiedBytes: offered, first: first, maxGap: maxGap)
            throw FixtureFailure("The HEV worker did not finish")
        }
        var row = flow.statistics()
        let memoryPolicy = effectiveMemoryPolicy()
        let acks = row["pure_ack_packets"] as? Int ?? 0
        let up = row["up_packets"] as? Int ?? 0
        let down = row["down_packets"] as? Int ?? 0
        let dataSegments = row["down_data_segments"] as? Int ?? 0
        let callbacks = row["uplink_callbacks"] as? Int ?? 0
        row["phase"] = phase
        row["core_memory_policy"] = memoryPolicy as Any? ?? NSNull()
        row["runtime_variant"] = shippedRuntime ? "published" : "prepared"
        row["tunnel_mtu"] = mtu
        row["transport"] = vision == nil ? "freedom" : "vless-raw-reality-vision"
        if let mode = vision?.endpointMode { row["origin_nodelay"] = mode == "nodelay" }
        row["inner_tls"] = false
        row["verified_bytes"] = offered
        row["seconds"] = elapsed
        row["mbit_s"] = rate
        row["maximum_verified_progress_gap_s"] = maxGap
        row["progress_gaps_at_least_250ms"] = gapEvents
        row["longest_progress_gaps"] = longestGaps.map(\.row)
        if let timing = finalBlockTiming {
            var last: [String: Any] = ["client_read_started_uptime_s": timing.readStartedAt,
                                       "client_first_recv_uptime_s": timing.firstReceiveAt,
                                       "client_last_recv_uptime_s": timing.lastReceiveAt,
                                       "client_verified_uptime_s": timing.verifiedAt]
            if let origin = originTiming.block(chunks - 1) {
                last["origin_scheduled_uptime_s"] = origin.scheduledAt
                last["origin_generated_uptime_s"] = origin.generatedAt
                if let sent = origin.sendReturnedAt { last["origin_send_returned_uptime_s"] = sent }
            }
            row["last_verified_block_timing"] = last
        }
        row["go_runtime_start"] = initialRuntimeMetrics as Any? ?? NSNull()
        row["go_runtime_windows"] = periodicRuntimeMetrics
        row["go_runtime_end"] = finalRuntimeMetrics as Any? ?? NSNull()
        row["vision_startup_memory"] = startupMemory
        let processCPU = (previous.cpuSeconds - first.cpuSeconds) / elapsed * 100
        let clientCPU = (previous.clientCPU - first.clientCPU) / elapsed * 100
        let sourceCPU = (previous.originCPU - first.originCPU) / elapsed * 100
        row["cpu_one_core_percent"] = processCPU
        row["client_cpu_one_core_percent"] = clientCPU
        row["origin_cpu_one_core_percent"] = sourceCPU
        row["hev_cpu_one_core_percent"] = (previous.hevCPU - first.hevCPU) / elapsed * 100
        row["cpu_excluding_client_and_origin_percent"] = processCPU - clientCPU - sourceCPU
        if callbacks > 0 { row["uplink_frames_per_callback"] = Double(up) / Double(callbacks) }
        row["peak_rss_bytes"] = peakRSS
        row["up_packets_per_second"] = Double(up) / elapsed
        row["down_packets_per_second"] = Double(down) / elapsed
        row["tcp_client_snd_mss"] = tcp.tcpi_maxseg
        row["tcp_client_kernel_rx_packets"] = tcp.tcpi_rxpackets
        row["tcp_client_kernel_tx_retransmit_packets"] = tcp.tcpi_txretransmitpackets
        row["tcp_client_kernel_rx_out_of_order_bytes"] = tcp.tcpi_rxoutoforderbytes
        row["tcp_client_kernel_rx_bytes"] = tcp.tcpi_rxbytes
        row["tcp_client_kernel_tx_retransmit_bytes"] = tcp.tcpi_txretransmitbytes
        row["phase_start_to_connect_ms"] = (connectedAt - phaseStarted) * 1000
        row["tcp_connect_ms"] = (connectedAt - connectStarted) * 1000
        row["nonce_to_bulk_ready_ms"] = (first.uptime - nonceStarted) * 1000
        row["nonce_to_last_verified_block_ms"] = (latestProgress - nonceStarted) * 1000
        if let firstReceive {
            // The client records the first recv that contributes to an
            // subsequently verified block, not the kernel packet arrival.
            row["phase_start_to_first_recv_in_verified_block_ms"] = (firstReceive - phaseStarted) * 1000
            row["client_first_recv_uptime_s"] = firstReceive
        }
        if let firstBlockVerifiedAt {
            row["phase_start_to_first_verified_block_ms"] = (firstBlockVerifiedAt - phaseStarted) * 1000
        }
        let originFirstGenerated = originTiming.firstGeneration()
        if let originFirstGenerated {
            // The origin worker records this after creating block 0 and
            // immediately before its first socket write.
            row["phase_start_to_origin_first_block_generated_ms"] = (originFirstGenerated - phaseStarted) * 1000
            row["origin_first_block_generated_uptime_s"] = originFirstGenerated
        }
        var startup = originTiming.startup
        startup["phase_started"] = phaseStarted
        startup["client_connect_started"] = connectStarted
        startup["client_connected"] = connectedAt
        startup["client_nonce_started"] = nonceStarted
        startup["client_nonce_sent"] = nonceSent
        startup["client_ready_wait_started"] = nonceSent
        startup["client_ready_wait_returned"] = readyWaitReturned
        startup["client_bulk_signal"] = bulkSignal
        startup["origin_first_generated"] = originFirstGenerated
        startup["client_first_read_started"] = firstReadStarted
        startup["client_first_recv"] = firstReceive
        startup["client_first_verified"] = firstBlockVerifiedAt
        row["startup_uptime_s"] = startup
        let policyPrefix = "gogc=100 gomemlimit_bytes="
        let policyVerified = memoryPolicy.map { policy in
            policy.hasPrefix(policyPrefix) && validMemoryLimit(Int(policy.dropFirst(policyPrefix.count)) ?? 0, pressure: pressure)
        } == true && initialRuntimeMetrics != nil && periodicRuntimeMetrics.count == seconds / 60 && finalRuntimeMetrics != nil
        let qualified = (shippedRuntime || policyVerified) &&
            row["failed"] as? Bool == false && acks > 0 && down > 0 && dataSegments > 0 &&
            callbacks > 0 && tcp.tcpi_rxpackets > 0 &&
            (soak || (abs(rate - 41.94304) <= 0.4194304 && maxGap < 1)) &&
            firstReceive != nil && firstBlockVerifiedAt != nil && originFirstGenerated != nil
        row["qualified"] = qualified
        emitReceipt("MACOS_NATIVE_TCP_MEASUREMENT", row)
        guard qualified else {
            diagnosticSnapshot(phase: phase, flow: flow, bridge: bridge, client: client,
                               verifiedBytes: offered, first: first, maxGap: maxGap)
            throw FixtureFailure("Native TCP test failed its throughput, progress or packet guards")
        }
        emitReceipt("MACOS_NATIVE_TCP_RESULT", row)
    }

    private static func diagnosticSnapshot(phase: String, flow: OwnedUtunFlow, bridge: TunnelPacketBridge,
                                           client: Int32, verifiedBytes: Int = 0, failure: TransferFailure? = nil,
                                           first: PacketBridgeProbe.ProcessSample? = nil, maxGap: Double = 0) {
        let bridgeStats = bridge.statistics()
        var row = flow.statistics()
        row["phase"] = phase
        row["verified_prefix_bytes"] = verifiedBytes
        row["bridge_up_packets"] = bridgeStats.upPackets
        row["bridge_down_packets"] = bridgeStats.downPackets
        row["bridge_backpressure_waits"] = bridgeStats.backpressureWaits
        row["bridge_queued_bytes"] = bridgeStats.queuedBytes
        row["maximum_verified_progress_gap_s"] = maxGap
        if let failure {
            row["transfer_failure"] = ["kind": failure.kind, "errno": failure.systemError,
                                       "stream_offset": failure.streamOffset,
                                       "bytes_read_in_block": failure.bytesReadInBlock]
        }
        if let sample = try? PacketBridgeProbe.ProcessSample() {
            row["rss_bytes"] = sample.rssBytes
            if let first, sample.uptime > first.uptime {
                let elapsed = sample.uptime - first.uptime
                row["elapsed_s"] = elapsed
                row["cpu_one_core_percent"] = (sample.cpuSeconds - first.cpuSeconds) / elapsed * 100
            }
        }
        var tcp = tcp_connection_info()
        var size = socklen_t(MemoryLayout.size(ofValue: tcp))
        if getsockopt(client, IPPROTO_TCP, TCP_CONNECTION_INFO, &tcp, &size) == 0,
           size == MemoryLayout.size(ofValue: tcp) {
            row["tcp_client_snd_mss"] = tcp.tcpi_maxseg
            row["tcp_client_kernel_rx_packets"] = tcp.tcpi_rxpackets
            row["tcp_client_kernel_tx_retransmit_packets"] = tcp.tcpi_txretransmitpackets
            row["tcp_client_kernel_rx_out_of_order_bytes"] = tcp.tcpi_rxoutoforderbytes
            row["tcp_client_kernel_rx_bytes"] = tcp.tcpi_rxbytes
            row["tcp_client_kernel_tx_retransmit_bytes"] = tcp.tcpi_txretransmitbytes
            row["tcp_client_state"] = tcp.tcpi_state
        }
        emitReceipt("MACOS_NATIVE_TCP_FAILED_PHASE", row)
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
    static func main() {
        setlinebuf(stdout)
        do {
            try NativeFixture.run(arguments: Array(CommandLine.arguments.dropFirst()))
        } catch {
            fputs("FAIL native Darwin TCP: \(error)\n", stderr)
            exit(1)
        }
    }
}
#endif
