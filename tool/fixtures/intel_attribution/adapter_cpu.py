"""Measure the disposable utun adapter, leaving the consumer bridge untouched."""


def instrument_adapter(swift: str) -> str:
    def insert(anchor, replacement):
        nonlocal swift
        if swift.count(anchor) != 1:
            raise ValueError(f"Missing or ambiguous adapter anchor: {anchor!r}")
        swift = swift.replace(anchor, replacement)

    anchor = "private final class OwnedUtunFlow: TunnelPacketFlow, @unchecked Sendable {"
    insert(anchor, anchor + """
    // Attribute each batch once, at completion. A batch can straddle a sample.
    private var readNS: UInt64 = 0, writeNS: UInt64 = 0
    private var readBatches = 0, writeBatches = 0

    func endAdapterWindow(phase: String, window: Int) {
        let totals = lock.withLock {
            let snapshot = (readNS, writeNS, readBatches, writeBatches)
            readNS = 0
            writeNS = 0
            readBatches = 0
            writeBatches = 0
            return snapshot
        }
        guard window > 0 else { return } // Discard connection setup.
        emitReceipt("FV_ADAPTER_CPU", [
            "phase": phase, "window": window,
            "read_cpu_ms": Double(totals.0) / 1e6, "write_cpu_ms": Double(totals.1) / 1e6,
            "read_batches": totals.2, "write_batches": totals.3
        ])
    }
""")
    anchor = "            let port = self.lock.withLock { self.localPort }"
    insert(anchor, "            let readStart = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)\n" + anchor)
    anchor = "                if !packets.isEmpty {"
    insert(anchor, anchor + """
                    let families = Array(repeating: NSNumber(value: AF_INET), count: packets.count)""")
    insert("""                    }
                    completionHandler(packets, Array(repeating: NSNumber(value: AF_INET), count: packets.count))""",
           """                        self.readBatches += 1
                        self.readNS += clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) - readStart
                    }
                    completionHandler(packets, families)""")
    anchor = "    func writePackets(_ packets: [Data], withProtocols protocols: [NSNumber]) -> Bool {"
    insert(anchor, anchor + """
        let writeStartCPU = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)
        defer {
            lock.withLock {
                writeBatches += 1
                writeNS += clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID) - writeStartCPU
            }
        }""")
    anchor = "        let first = try PacketBridgeProbe.ProcessSample(origin: originCPU, hev: hevCPU)"
    insert(anchor, anchor + "\n        flow.endAdapterWindow(phase: phase, window: 0)")
    anchor = "                    let sample = try PacketBridgeProbe.ProcessSample(origin: originCPU, hev: hevCPU)"
    insert(anchor, anchor + """
                    flow.endAdapterWindow(phase: phase, window: (chunk + 1) / (5 * chunksPerSecond))""")
    return swift
