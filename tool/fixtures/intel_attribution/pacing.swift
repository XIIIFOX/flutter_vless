// Diagnostic sender only. Keep the same start, block count and 80 Hz schedule.
// Unlike a relative sleep, preemption before the system call cannot re-arm
// a stale interval. No spinning, deadline adjustment or missed-block drops.
private struct OriginDeadlines {
    let scale: Double
    var waits = 0
    var late250ms = 0
    var maxOvershoot = 0.0
    var slowestBlock = -1

    init() {
        var info = mach_timebase_info_data_t()
        precondition(mach_timebase_info(&info) == KERN_SUCCESS && info.numer > 0 && info.denom > 0)
        scale = 1e9 * Double(info.denom) / Double(info.numer)
    }

    func wait(until uptime: Double) {
        let deadline = UInt64((uptime * scale).rounded(.up))
        while mach_absolute_time() < deadline {
            let result = mach_wait_until(deadline)
            precondition(result == KERN_SUCCESS || result == KERN_ABORTED)
        }
    }

    mutating func record(index: Int, deadline: Double, resumed: Double) {
        waits += 1
        let overshoot = resumed - deadline
        if overshoot >= 0.250 { late250ms += 1 }
        if overshoot > maxOvershoot {
            maxOvershoot = overshoot
            slowestBlock = index
        }
    }

    var receipt: [String: Any] {
        ["mode": "mach_wait_until", "waits": waits, "late_250ms": late250ms,
         "max_overshoot_ms": maxOvershoot * 1000, "block": slowestBlock]
    }
}
