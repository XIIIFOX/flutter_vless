// This file is compiled only into the disposable Intel test probe.
private struct InteriorReceive {
    let offset: Int
    let bytes: Int
    let start: Double
    let end: Double
    var elapsed: Double { end - start }
}

private struct AckTimes {
    private struct Ack {
        let number: UInt32
        let uptime: UInt64
    }
    private var samples = [Ack?](repeating: nil, count: 4096)
    private var index = 0

    mutating func add(number: UInt32, uptime: UInt64) {
        samples[index % samples.count] = Ack(number: number, uptime: uptime)
        index += 1
    }

    func last(number: UInt32, before: UInt64) -> UInt64? {
        // Match a raw sequence only within the short monotonic history.
        for i in (max(0,index-samples.count)..<index).reversed() {
            if let a = samples[i % samples.count], a.number == number, a.uptime <= before {
                return a.uptime
            }
        }
        return nil
    }
}

private struct InteriorEvents {
    private struct Pending {
        let index: Int
        let timing: BlockReceiveTiming
        let elapsed: Double
        var row: [String: Any]
    }
    private var top: [Pending] = []
    private var pending = 0
    private var split = 0
    private var counts = [0,0,0,0]
    private static let cutoffs = [0.04,0.1,0.25,1.0]

    mutating func record(chunk: Int, timing: BlockReceiveTiming, previous: Double) {
        guard let interior = timing.interior else { return }
        split += 1
        let dt = interior.elapsed
        for i in Self.cutoffs.indices where dt >= Self.cutoffs[i] { counts[i] += 1 }
        guard top.count < 12 || dt > top.last!.elapsed else { return }
        if top.count == 12 {
            if top.removeLast().row["block_index"] == nil { pending -= 1 }
        }
        // Select independently of the longest recv in the whole block. A long
        // wait for byte zero must never hide a second wait in the same block.
        var selected = timing
        selected.slowestOffset = interior.offset
        selected.slowestBytes = interior.bytes
        selected.slowestStart = interior.start
        selected.slowestEnd = interior.end
        let row: [String:Any] = [
            "gap_s": timing.verifiedAt - previous, "mid_wait_s": dt,
            "client_previous_progress_uptime_s": previous, "client_verified_uptime_s": timing.verifiedAt,
            "client_first_recv_uptime_s": timing.firstReceiveAt, "client_last_recv_uptime_s": timing.lastReceiveAt
        ]
        let pos = top.firstIndex { $0.elapsed < dt } ?? top.count
        top.insert(Pending(index: chunk, timing: selected, elapsed: dt, row: row), at: pos)
        pending += 1
    }

    mutating func drain(through chunk: Int, attach: (inout [String:Any], Int, BlockReceiveTiming) -> Void) {
        guard pending > 0 else { return }
        for i in top.indices where top[i].index <= chunk && top[i].row["block_index"] == nil {
            let value = top[i]
            attach(&top[i].row, value.index, value.timing)
            pending -= 1
        }
    }

    var receipt: [String: Any] {
        ["split_blocks": split, "ge_40ms": counts[0], "ge_100ms": counts[1],
         "ge_250ms": counts[2], "ge_1s": counts[3], "pending": pending,
         "longest": top.map(\.row)]
    }
}
