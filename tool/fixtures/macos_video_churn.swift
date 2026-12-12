import Foundation

// Timing uses the monotonic clock after a single shared wall-clock start.
enum VideoChurnSchedule {
    static let videoSeconds = 3600
    static let observationEnd = 3660
    static let burstStarts = [3300, 3420, 3551]
    static let fieldGrowth = Int64((17.06 * 1048576).rounded())
    static let limits: [(label: String, bytes: Int64)] = [
        ("4", 4 * 1048576), ("8", 8 * 1048576), ("13", 13 * 1048576), ("17", fieldGrowth)
    ]

    static func phase(at second: Int) -> (String, Int) {
        if second < 0 { return ("pre_video", 0) }
        let completedStarts = burstStarts.filter { $0 <= second }.count
        if second >= videoSeconds { return ("post_video_observation", completedStarts) }
        if completedStarts == 0 { return (second < 1200 ? "video_warmup" : "video_steady", 0) }
        if second < burstStarts[completedStarts - 1] + 20 { return ("video_burst", completedStarts) }
        return (completedStarts == 3 ? "video_after_bursts" : "video_between_bursts", completedStarts)
    }

    static func fixedProfile(at second: Int) -> String? {
        switch second {
        case -1: return "cold"
        case 1200: return "warm"
        case 1500, 1800, 2100, 2400, 2700, 3000: return "periodic" + String(second)
        case videoSeconds: return "stream_end"
        case observationEnd: return "natural_end"
        default:
            for (index, start) in burstStarts.enumerated() {
                if second == start - 1 { return "pre" + String(index + 1) }
                if second == start + 10 { return "mid" + String(index + 1) }
            }
            return nil
        }
    }
}

struct VideoFootprintPoint {
    let time: Double
    let bytes: Int64
}

struct VideoFootprintWatch {
    struct Event {
        let label: String
        let scope: String
        let limit: Int64
        let source: VideoFootprintPoint
        let delta: Int64
    }

    private var recent: [VideoFootprintPoint] = []
    private var exported: Set<String> = []
    private(set) var preburst: VideoFootprintPoint?
    private(set) var rolling: VideoFootprintPoint?

    mutating func record(_ point: VideoFootprintPoint, at tick: Int) -> [Event] {
        recent.removeAll { $0.time < point.time - 53 }
        let target = point.time - 50
        rolling = recent.filter { $0.time >= 1200 && abs($0.time - target) <= 1.5 }
            .min { abs($0.time - target) < abs($1.time - target) }
        if tick == VideoChurnSchedule.burstStarts[0] - 1 { preburst = point }
        var events: [Event] = []
        func check(scope: String, prefix: String, source: VideoFootprintPoint?) {
            guard let source else { return }
            let delta = point.bytes - source.bytes
            for (level, limit) in VideoChurnSchedule.limits where delta >= limit {
                let key = scope + level
                if exported.insert(key).inserted {
                    events.append(Event(label: prefix + level, scope: scope, limit: limit, source: source, delta: delta))
                }
            }
        }
        // Capture independently before/during the late waves and for both reference
        // definitions. An earlier or cumulative crossing cannot suppress a field-sized
        // rolling event during the matching late-video interval.
        if preburst == nil {
            check(scope: "early_rolling50", prefix: "early_rise", source: rolling)
        } else {
            check(scope: "late_rolling50", prefix: "rise", source: rolling)
            check(scope: "from_pre1", prefix: "pre_rise", source: preburst)
        }
        recent.append(point)
        return events
    }
}

// Intel runners can spend several seconds inside a full Mach region walk.
// Only the sampler writes receipts. A slow observer never holds the result
// lock while collecting pages, and a failed capture still fails the run.
final class VideoProfileQueue<Output> {
    private let worker = DispatchQueue(label: "video.vm.census", qos: .utility)
    private let lock = NSLock()
    private var ready: [Result<Output, Error>] = []

    func submit(_ operation: @escaping () throws -> Output) {
        worker.async {
            let result = Result { try autoreleasepool(invoking: operation) }
            self.lock.withLock { self.ready.append(result) }
        }
    }

    func takeCompleted(waitForAll: Bool = false) throws -> [Output] {
        if waitForAll { worker.sync {} }
        let results = lock.withLock {
            let results = ready
            ready.removeAll(keepingCapacity: true)
            return results
        }
        return try results.map { try $0.get() }
    }
}

#if MACOS_CHURN_GO_DIAGNOSTICS
private struct VideoProbeError: Error, CustomStringConvertible {
    let description: String
    init(_ detail: String) { description = detail }
}

private final class VideoMemoryCapture {
    let label: String
    let round: Int
    var vm = churn_vm_snapshot()
    var receipt: [String: Any] = [:]

    init(label: String, round: Int) {
        self.label = label
        self.round = round
    }

    func finish(zero: Double) throws -> VideoMemoryCapture {
        let start = ProcessInfo.processInfo.systemUptime
        let cpuStart = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)
        guard churn_walk_vm(&vm) == 0 else {
            throw VideoProbeError("Could not read Darwin VM regions for " + label)
        }
        let cpuEnd = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)
        let end = ProcessInfo.processInfo.systemUptime
        var rss: UInt64 = 0, after: UInt64 = 0, used: UInt64 = 0, reserved: UInt64 = 0
        guard fixture_churn_memory(&rss, &after, &used, &reserved) == 0 else {
            throw VideoProbeError("Could not measure the observer cost")
        }
        receipt["vm_start_video_s"] = start-zero
        receipt["vm_end_video_s"] = end-zero
        receipt["vm_thread_cpu_s"] = Double(cpuEnd-cpuStart)/1e9
        receipt["vm_read_s"] = end-start
        receipt["profile_end_video_s"] = end-zero
        receipt["post_profile_footprint_bytes"] = after
        return self
    }
}

enum VideoChurn {
    typealias Emit = (String, [String: Any]) -> Void
    typealias Sample = (String, Int, Double) throws -> [String: Any]

    static func run(originFD: Int32, ifindex: UInt32, config: URL, sample: Sample, emit: Emit) throws {
        let directory = config.deletingLastPathComponent()
        let started = ProcessInfo.processInfo.systemUptime
        let startUnix = Date().timeIntervalSince1970 + 8
        let zero = started + 8
        var seq = 0
        var watch = VideoFootprintWatch()
        var cold: VideoFootprintPoint?
        var lastProfile: (label: String, elapsed: Double)?
        var profileCount = 0
        let profiles = VideoProfileQueue<VideoMemoryCapture>()
        func publishCompleted(waitForAll: Bool = false) throws {
            for capture in try profiles.takeCompleted(waitForAll: waitForAll) {
                churn_print_vm(&capture.vm, capture.label, Int32(capture.round))
                emit("MACOS_VIDEO_CHURN_PROFILE", capture.receipt)
            }
        }
        defer { try? publishCompleted(waitForAll: true) }
        let driver = Process()
        let log = directory.appendingPathComponent("video-driver.log")
        guard !FileManager.default.fileExists(atPath: log.path),
              FileManager.default.createFile(atPath: log.path, contents: nil, attributes: [.posixPermissions: 0o644]) else {
            throw VideoProbeError("Could not create an isolated traffic-driver log")
        }
        let output = try FileHandle(forWritingTo: log)
        defer { try? output.close() }
        driver.executableURL = URL(fileURLWithPath: "/usr/bin/python3")
        driver.arguments = ["tool/fixtures/tcp_video_churn.py", "--ifindex", String(ifindex),
                            "--config", config.path, "--start-unix", String(startUnix), "--output-dir", directory.path]
        driver.standardInput = FileHandle(fileDescriptor: originFD, closeOnDealloc: false)
        driver.standardOutput = output
        driver.standardError = output
        defer {
            if driver.isRunning {
                driver.terminate()
                let deadline = ProcessInfo.processInfo.systemUptime + 3
                while driver.isRunning && ProcessInfo.processInfo.systemUptime < deadline {
                    Thread.sleep(forTimeInterval: 0.05)
                }
                if driver.isRunning { kill(driver.processIdentifier, SIGKILL) }
                driver.waitUntilExit()
            }
        }

        func writeProfile(_ label: String, point: VideoFootprintPoint, phase: String, round: Int,
                          events: [VideoFootprintWatch.Event]) throws {
            // 18 fixed captures plus at most 12 distinct thresholds across three
            // reference types. Events on the same tick share one measurement.
            guard profileCount < 30 else { throw VideoProbeError("Video profile bound exceeded") }
            let begin = ProcessInfo.processInfo.systemUptime
            let file = directory.appendingPathComponent("video-" + label + ".pprof")
            let capture = VideoMemoryCapture(label: label, round: round)
            guard churn_begin_vm(&capture.vm) == 0 else {
                throw VideoProbeError("Could not read Darwin VM ledger for " + label)
            }
            let beforeHeapWrite = ProcessInfo.processInfo.systemUptime
            guard XRayWriteChurnHeapProfile(file.path) == "ok" else {
                throw VideoProbeError("Could not save Go heap profile " + label)
            }
            let heapEnd = ProcessInfo.processInfo.systemUptime
            let reference = watch.preburst ?? cold ?? point
            var receipt: [String: Any] = [
                "label": label, "pid": getpid(), "seq": seq, "phase": phase, "round": round,
                "video_elapsed_s": point.time, "footprint_bytes": point.bytes,
                "baseline_footprint_bytes": reference.bytes, "baseline_elapsed_s": reference.time,
                "observed_delta_bytes": point.bytes - reference.bytes,
                "crossed_labels": events.map { $0.label },
                "threshold_events": events.map { ["label": $0.label, "scope": $0.scope, "threshold_bytes": $0.limit,
                                                    "source_elapsed_s": $0.source.time, "source_bytes": $0.source.bytes,
                                                    "delta_bytes": $0.delta] as [String: Any] },
                "profile_start_video_s": begin-zero, "task_read_s": beforeHeapWrite-begin,
                "heap_start_video_s": beforeHeapWrite-zero, "heap_end_video_s": heapEnd-zero,
                "heap_write_s": heapEnd-beforeHeapWrite, "after_intervention": phase == "intervention"
            ]
            if let rolling = watch.rolling, phase != "intervention" {
                receipt["rolling_source_elapsed_s"] = rolling.time
                receipt["rolling_delta_bytes"] = point.bytes - rolling.bytes
            }
            if let pre = watch.preburst { receipt["preburst_delta_bytes"] = point.bytes-pre.bytes }
            if let last = lastProfile {
                receipt["prior_profile_label"] = last.label
                receipt["prior_profile_age_s"] = point.time-last.elapsed
            }
            capture.receipt = receipt
            profiles.submit { try capture.finish(zero: zero) }
            profileCount += 1
            lastProfile = (label, point.time)
        }

        func tick(_ second: Int, intervention: String? = nil) throws {
            try autoreleasepool {
                let (naturalPhase, round) = VideoChurnSchedule.phase(at: second)
                let phase = intervention == nil ? naturalPhase : "intervention"
                let now = ProcessInfo.processInfo.systemUptime
                var row = try sample(phase, round, now-started)
                guard let footprint = row["footprint_bytes"] as? UInt64,
                      let bytes = Int64(exactly: footprint) else { throw VideoProbeError("Missing video footprint sample") }
                let point = VideoFootprintPoint(time: now-zero, bytes: bytes)
                if cold == nil { cold = point }
                row["video_elapsed_s"] = point.time
                row["phase"] = phase
                row["seq"] = seq
                row["scheduled_tick_s"] = second
                if let intervention { row["intervention"] = intervention }
                emit("MACOS_VIDEO_CHURN_SAMPLE", row)
                let events = intervention == nil ? watch.record(point, at: second) : []
                let highest = events.max { $0.limit < $1.limit }
                if let label = intervention ?? VideoChurnSchedule.fixedProfile(at: second) ?? highest?.label {
                    try writeProfile(label, point: point, phase: phase, round: round, events: events)
                }
                if second >= 0 && second % 300 == 0 && intervention == nil {
                    emit("MACOS_VIDEO_CHURN_HEARTBEAT", ["pid": getpid(), "seq": seq, "video_elapsed_s": point.time,
                                                       "phase": phase, "footprint_bytes": bytes, "profile_count": profileCount])
                }
                seq += 1
            }
        }

        emit("MACOS_VIDEO_CHURN_CLOCK", ["pid": getpid(), "start_unix_s": startUnix, "start_uptime_s": zero,
                                       "scheduled_burst_s": VideoChurnSchedule.burstStarts,
                                       "duration_s": VideoChurnSchedule.videoSeconds, "observation_end_s": VideoChurnSchedule.observationEnd])
        try tick(-1)
        try driver.run()
        for second in 0...VideoChurnSchedule.observationEnd {
            let wait = zero + Double(second) - ProcessInfo.processInfo.systemUptime
            if wait > 0 { Thread.sleep(forTimeInterval: wait) }
            try tick(second)
            try publishCompleted()
            if !driver.isRunning && (second < VideoChurnSchedule.videoSeconds - 1 || driver.terminationStatus != 0) {
                throw VideoProbeError("Video traffic driver exited early or reported a failed exchange")
            }
        }
        guard !driver.isRunning, driver.terminationStatus == 0 else {
            throw VideoProbeError("Video traffic driver did not exit after natural observations")
        }
        // Do not let the forced collection change pages still being measured.
        try publishCompleted(waitForAll: true)
        for (index, action) in ["gc", "return_pages"].enumerated() {
            guard XRayRunChurnMemoryDiagnostic(action) == action else { throw VideoProbeError("Diagnostic intervention failed") }
            Thread.sleep(forTimeInterval: 5)
            try tick(VideoChurnSchedule.observationEnd + (index+1)*5, intervention: "after_" + action)
            try publishCompleted(waitForAll: true)
        }
    }
}
#endif
