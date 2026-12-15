// Sample the same process, on the receiver thread. No forced collections,
// region walks, or library callbacks on the time-critical HEV worker.
private func spikeSample(_ sample: PacketBridgeProbe.ProcessSample,
                         state: String, sent: Int, verified: Int, flow: ProbeFlow) throws {
    try autoreleasepool {
        let began = ProcessInfo.processInfo.systemUptime
        let stats = XRayGetDesktopVPNRuntimeMetrics()
        let depths = flow.takeQueuePeak()
        var bytes = malloc_statistics_t()
        malloc_zone_statistics(nil, &bytes)
        var up = 0, tx = 0, down = 0, rx = 0
        hev_socks5_tunnel_stats(&up, &tx, &down, &rx)
        var counters = [String:Int]()
        for line in XRayQueryStats("").split(separator: "\n") {
            let pair = String(line).components(separatedBy: ">>>")
            if pair.count == 5 && pair[3] == "downlink" {
                counters[pair[1]] = Int(pair[4])
            }
        }
        let row: [String:Any] = [
            "state": state, "time": sample.uptime,
            "sent": sent, "verified": verified,
            "rss": sample.rssBytes, "malloc_live": bytes.size_in_use, "malloc_allocated": bytes.size_allocated,
            "process": sample.cpuSeconds, "sys": sample.systemCPUSeconds,
            "client": sample.clientCPU, "origin": sample.originCPU, "hev": sample.hevCPU,
            "queue_peak": depths.peak, "pending": depths.current, "hev_down": down,
            "xray": counters, "go": try JSONSerialization.jsonObject(with: Data(stats.utf8)),
            "collection_ms": (ProcessInfo.processInfo.systemUptime - began) * 1000
        ]
        let data = try JSONSerialization.data(withJSONObject: row, options: [.sortedKeys])
        print("FV_SPIKE=" + String(decoding: data, as: UTF8.self))
    }
}
