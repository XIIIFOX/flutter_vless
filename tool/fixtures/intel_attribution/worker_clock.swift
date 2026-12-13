// The only users are the temporary single-flow Swift adapter and its bridge.
// Keep slow intervals in memory, with no allocation or lock on the fast path.
struct WorkerInterval: Sendable {
    let began: UInt64
    let cpu: UInt64
    init() {
        began = clock_gettime_nsec_np(CLOCK_UPTIME_RAW)
        cpu = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)
    }
    func finish(_ label: String, count: Int = 0) {
        let used = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) - cpu
        WorkerHistory.shared.add(label, began, clock_gettime_nsec_np(CLOCK_UPTIME_RAW), used, count)
    }
}

final class WorkerHistory: @unchecked Sendable {
    static let shared = WorkerHistory()
    private struct Span {
        let kind: String
        let begin, end, cpu: UInt64
        let count: Int
    }
    private let lock = NSLock()
    private var ring = [Span?](repeating:nil, count:512)
    private var next = 0

    func add(_ kind:String, _ begin:UInt64, _ end:UInt64, _ cpu:UInt64, _ count:Int) {
        guard end >= begin && end-begin >= 5_000_000 else { return }
        lock.withLock {
            ring[next % ring.count] = Span(kind:kind, begin:begin, end:end, cpu:cpu, count:count)
            next += 1
        }
    }

    func events(from:Double, until:Double) -> [[String:Any]] {
        let lo = UInt64(from*1e9)
        let hi = UInt64(until*1e9)
        let selected: [Span] = lock.withLock {
            var spans:[Span] = []
            for i in max(0,next-ring.count)..<next {
                if let entry = ring[i % ring.count], entry.begin < hi && entry.end > lo {
                    spans.append(entry)
                }
            }
            return spans
        }
        return selected.map {
            var row:[String:Any] = ["stage":$0.kind, "begin":$0.begin, "end":$0.end, "packets":$0.count]
            if $0.kind != "submitted_to_started" { row["cpu_ns"] = $0.cpu }
            return row
        }
    }
}
