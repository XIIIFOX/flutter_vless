// Appended to the existing packet fixture, so the checks use its TCP packet
// builder/validator and the same production Swift bridge + real HEV binary.
private final class ChurnLedger {
    private let lock = NSLock()
    private var finished = Set<Int>()
    private var lastError: String?
    func complete(_ id: Int) {
        lock.lock(); defer { lock.unlock() }
        if !finished.insert(id).inserted { lastError = "duplicate verified ID \(id)" }
    }
    func fail(_ message: String) {
        lock.lock(); defer { lock.unlock() }
        if lastError == nil { lastError = message }
    }
    func count() throws -> Int {
        lock.lock(); defer { lock.unlock() }
        if let message = lastError { throw ChurnFailure(message: message) }
        return finished.count
    }
}

private struct ChurnLifetime {
    let syn, established, eof: Double
}

private final class ChurnArrivals {
    private let lock = NSLock()
    private var entries: [(scheduled: Double, observed: ChurnLifetime)] = []
    func add(scheduled: Double, observed: ChurnLifetime) {
        lock.lock(); defer { lock.unlock() }
        entries.append((scheduled, observed))
    }

    // Called after this series' DispatchGroup has drained.
    func check(_ series: Int, expected: Int) throws {
        lock.lock(); defer { lock.unlock() }
        guard entries.count == expected else { throw ChurnFailure(message:"missing TCP timing") }
        let opens = entries.map(\.observed.syn).sorted()
        let lifetimes = entries.map{ $0.observed.eof - $0.observed.established }.sorted()
        let maxLag = entries.map{ $0.observed.syn - $0.scheduled }.max()!
        let span = opens.last! - opens.first!
        guard maxLag < 0.5 && span > 19.4 && span < 20.5 else {
            throw ChurnFailure(message:"TCP timing outside burst schedule: span=\(span), max_lag=\(maxLag)")
        }
        let row: [String:Any] = ["series":series,"verified":expected,"first_to_last_syn_s":span,
            "max_syn_schedule_lag_s":maxLag,"established_to_eof_median_s":lifetimes[expected / 2],
            "established_to_eof_p95_s":lifetimes[(expected * 95 + 99) / 100 - 1]]
        print("IOS_CHURN_SERIES="+String(decoding:try JSONSerialization.data(withJSONObject:row,options:.sortedKeys),as:UTF8.self))
        fflush(stdout)
    }
}

private struct ChurnFailure: Error, CustomStringConvertible {
    let message: String
    var description: String { message }
}

extension PacketBridgeProbe {
    private static let churnReplyBytes = 8192
    private static let churnRequestBytes = 5120

    private static func churnRequest(_ id: Int) -> Data {
        var payload = Data(repeating: UInt8(truncatingIfNeeded: id), count: churnRequestBytes)
        payload[0] = UInt8(id >> 8)
        payload[1] = UInt8(truncatingIfNeeded: id)
        return payload
    }

    private static func churnReply(_ id: Int) -> Data {
        var payload = Data(repeating: UInt8(truncatingIfNeeded: id >> 8), count: churnReplyBytes)
        payload[0] = UInt8(id >> 8)
        payload[1] = UInt8(truncatingIfNeeded: id)
        return payload
    }

    private static func churnListener() throws -> (fd: Int32, port: Int) {
        let fd = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP)
        guard fd >= 0 else { throw POSIXError(.ENFILE) }
        var sock = sockaddr_in()
        sock.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        sock.sin_family = sa_family_t(AF_INET)
        sock.sin_addr.s_addr = inet_addr("127.0.0.1")
        var len = socklen_t(MemoryLayout<sockaddr_in>.size)
        let ready = withUnsafeMutablePointer(to: &sock) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(fd, $0, len) == 0 && listen(fd, 32) == 0 && getsockname(fd, $0, &len) == 0
            }
        }
        guard ready else { close(fd); throw POSIXError(.EADDRINUSE) }
        return (fd, Int(UInt16(bigEndian: sock.sin_port)))
    }

    private static func churnOrigin(_ peer: Int32, _ ids: Range<Int>, _ ledger: ChurnLedger) {
        defer { close(peer) }
        guard configure(peer), let request = read(peer, churnRequestBytes) else {
            ledger.fail("short origin request"); return
        }
        let id = (Int(request[0]) << 8) | Int(request[1])
        guard ids.contains(id), request == churnRequest(id) else { ledger.fail("origin body mismatch"); return }
        // Hold a real origin socket for ~320 ms, allowing multiple overlapping HEV sessions.
        Thread.sleep(forTimeInterval: 0.32)
        guard write(peer, churnReply(id)), shutdown(peer, SHUT_WR) == 0 else {
            ledger.fail("origin write or FIN failed"); return
        }
        var byte: UInt8 = 0
        guard recv(peer, &byte, 1, 0) == 0 else { ledger.fail("origin did not see clean EOF"); return }
        ledger.complete(id)
    }

    private static func churnClient(_ flow: ProbeFlow, _ id: Int) throws -> ChurnLifetime {
        let port = UInt16(51000 + id)
        let remotePort = Data([UInt8(port >> 8), UInt8(truncatingIfNeeded: port)])
        let clientSeq: UInt32 = 1001
        let request = churnRequest(id), expected = churnReply(id)
        func next() throws -> Data {
            try flow.receive { p in p.count >= 40 && p[9] == 6 && p[22..<24] == remotePort }
        }
        let started = ProcessInfo.processInfo.systemUptime
        try flow.send(tcp(sequence: clientSeq - 1, ack: 0, flags: 2, sourcePort: port))
        let syn = try next()
        guard syn[33] & 0x16 == 0x12 else { throw ChurnFailure(message: "missing SYN-ACK for \(id)") }
        let established = ProcessInfo.processInfo.systemUptime
        let remoteSeq = syn[24..<28].reduce(UInt32(0)) { ($0 << 8) | UInt32($1) } &+ 1
        try flow.send(tcp(sequence: clientSeq, ack: remoteSeq, flags: 16, sourcePort: port))
        // The adapter provides IP packets, not a byte-stream socket. Keep each
        // request segment below MTU and advance its TCP sequence explicitly.
        let segments = stride(from: 0, to: request.count, by: 1024).map { offset in
            tcp(sequence: clientSeq + UInt32(offset), ack: remoteSeq, flags: 24,
                payload: request.subdata(in: offset..<min(request.count,offset+1024)), sourcePort: port)
        }
        try flow.send(segments)
        let finSeq = clientSeq + UInt32(request.count)
        // Send the client FIN after the entire origin reply: HEV and Xray must
        // propagate both half-closes without losing the last payload bytes.
        var received = 0
        var finSent = false
        let until = Date().addingTimeInterval(10)
        while Date() < until {
            let packet = try next()
            let flags = packet[33]
            guard flags & 4 == 0 else { throw ChurnFailure(message:"unexpected reset for \(id) at \(received)") }
            let seq = packet[24..<28].reduce(UInt32(0)) { ($0 << 8) | UInt32($1) }
            if let (_, payload) = tcpPayload(packet), seq == remoteSeq + UInt32(received) {
                let end = received + payload.count
                guard end <= expected.count && payload == expected[received..<end] else {
                    throw ChurnFailure(message:"reply mismatch for \(id)")
                }
                received = end
            }
            let endSeq = remoteSeq + UInt32(received)
            let remoteFin = flags & 1 != 0
            if remoteFin && received != expected.count { throw ChurnFailure(message:"early EOF for \(id)") }
            let ack = endSeq + (remoteFin ? 1 : 0)
            if received == expected.count && !finSent {
                try flow.send(tcp(sequence: finSeq, ack: ack, flags: 17, sourcePort: port))
                finSent = true
            } else if remoteFin || tcpPayload(packet) != nil {
                let seq = finSent ? finSeq + 1 : finSeq
                try flow.send(tcp(sequence: seq, ack: ack, flags: 16, sourcePort: port))
            }
            if remoteFin {
                return ChurnLifetime(syn:started, established:established, eof:ProcessInfo.processInfo.systemUptime)
            }
        }
        throw POSIXError(.ETIMEDOUT)
    }

    private static func churnSample(_ phase: String, _ series: Int, _ started: Double) throws -> [String:Any] {
        var created:UInt64=0, destroyed:UInt64=0, live:UInt64=0, peak:UInt64=0, rings:UInt64=0, peakRings:UInt64=0
        fv_hev_tcp_session_stats(&created,&destroyed,&live,&peak,&rings,&peakRings)
        var vm=task_vm_info_data_t(), count=mach_msg_type_number_t(MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<integer_t>.size)
        let capacity = Int(count)
        let status = withUnsafeMutablePointer(to: &vm) {
            $0.withMemoryRebound(to: integer_t.self,capacity:capacity) {
                task_info(mach_task_self_,task_flavor_t(TASK_VM_INFO),$0,&count)
            }
        }
        var usage=rusage()
        guard status == KERN_SUCCESS && getrusage(RUSAGE_SELF,&usage)==0 && created-destroyed==live else {
            throw ChurnFailure(message:"invalid accounting")
        }
        let cpu = Double(usage.ru_utime.tv_sec+usage.ru_stime.tv_sec)+Double(usage.ru_utime.tv_usec+usage.ru_stime.tv_usec)/1e6
        let row: [String:Any] = ["phase":phase,"series":series,"uptime_s":ProcessInfo.processInfo.systemUptime-started,
            "wall_epoch_s":Date().timeIntervalSince1970,"rss":vm.resident_size,"footprint":vm.phys_footprint,
            "cpu_seconds":cpu,"hev_created":created,"hev_destroyed":destroyed,"hev_live":live,"hev_peak":peak,
            "hev_ring_bytes":rings,"hev_ring_peak_bytes":peakRings]
        print("IOS_CHURN_SAMPLE="+String(decoding:try JSONSerialization.data(withJSONObject:row,options:.sortedKeys),as:UTF8.self))
        fflush(stdout)
        return row
    }

    // simctl get_app_container returns this simulator app's data directory on
    // the runner. The host writes the unique receipt only after reading Xray.
    private static func waitForGoObserver() throws {
        let token = UUID().uuidString
        let receipt = FileManager.default.temporaryDirectory.appendingPathComponent("churn-go-\(token).ready")
        let expected = Data(token.utf8)
        let started = ProcessInfo.processInfo.systemUptime
        print("IOS_CHURN_OBSERVER_TOKEN=\(token)")
        fflush(stdout)
        repeat {
            if let data = try? Data(contentsOf: receipt), data == expected {
                try FileManager.default.removeItem(at: receipt)
                print("IOS_CHURN_OBSERVER_READY waited_s=\(ProcessInfo.processInfo.systemUptime-started)")
                fflush(stdout)
                return
            }
            Thread.sleep(forTimeInterval: 0.1)
        } while ProcessInfo.processInfo.systemUptime-started < 120
        throw ChurnFailure(message:"host did not acknowledge a successful Go StatsService read within 120s")
    }

    static func iosChurn() throws {
        let started = ProcessInfo.processInfo.systemUptime
        let origin = try churnListener()
        defer { close(origin.fd) }
        let socks = try churnListener(), api = try churnListener()
        close(socks.fd); close(api.fd)
        let xray: [String:Any] = [
            "log":["loglevel":"none"], "api":["tag":"api","listen":"127.0.0.1:\(api.port)","services":["StatsService"]],
            "inbounds":[["tag":"local","listen":"127.0.0.1","port":socks.port,"protocol":"socks","settings":["auth":"noauth","udp":false]]],
            "outbounds":[["tag":"origin","protocol":"freedom","settings":["redirect":"127.0.0.1:\(origin.port)"]]], "stats":[:]
        ]
        let configBytes = try JSONSerialization.data(withJSONObject:xray)
        var xrayError:NSError?
        XRaySetMemoryLimit()
        guard XRayStartPrivate(configBytes,nil,&xrayError) else { throw ChurnFailure(message:"owned Xray failed to start") }
        defer { XRayStop() }
        print("IOS_CHURN_API_PORT=\(api.port)")
        fflush(stdout)
        let flow=ProbeFlow()
        let bridge=try TunnelPacketBridge(flow:flow,mtu:1500) { fputs("churn packet bridge failed\n",stderr); exit(1) }
        let config="""
        tunnel:
          mtu: 1500
          ipv4: 10.0.85.2
        socks5:
          address: 127.0.0.1
          port: \(socks.port)
        misc:
          log-level: error
          tcp-buffer-size: 65536
        """
        let stopped=DispatchSemaphore(value:0)
        bridge.start()
        DispatchQueue.global().async {
            let code = config.withCString { p in
                p.withMemoryRebound(to:UInt8.self,capacity:config.utf8.count) {
                    hev_socks5_tunnel_main_from_str($0,UInt32(config.utf8.count),bridge.workerDescriptor)
                }
            }
            if code != 0 { fputs("HEV start or stop failed\n",stderr);exit(1) }
            stopped.signal()
        }

        let perSeries = 200
        let origins=ChurnLedger(), clients=ChurnLedger()
        let allIDs=0..<(3*perSeries)
        let serverDone=DispatchGroup()
        serverDone.enter()
        DispatchQueue.global().async {
            defer { serverDone.leave() }
            for _ in allIDs {
                let peer=accept(origin.fd,nil,nil)
                guard peer >= 0 else { origins.fail("accept failed"); return }
                serverDone.enter()
                DispatchQueue.global().async { churnOrigin(peer,allIDs,origins);serverDone.leave() }
            }
        }
        try waitForGoObserver()
        _ = try churnSample("baseline",0,started)
        Thread.sleep(forTimeInterval:3)
        for series in 1...3 {
            let epoch = ProcessInfo.processInfo.systemUptime
            let active=DispatchGroup(), arrivals=ChurnArrivals()
            for ordinal in 0..<perSeries {
                let scheduled = epoch + Double(ordinal)/10
                let delay = scheduled - ProcessInfo.processInfo.systemUptime
                if delay > 0 { Thread.sleep(forTimeInterval:delay) }
                guard delay > -0.5 else { throw ChurnFailure(message:"missed launch schedule") }
                let id=(series-1)*perSeries+ordinal
                active.enter()
                DispatchQueue.global().async {
                    defer { active.leave() }
                    do {
                        let observed = try churnClient(flow,id)
                        arrivals.add(scheduled:scheduled, observed:observed)
                        clients.complete(id)
                    }
                    catch { clients.fail("client \(id): \(error)") }
                }
                if ordinal % 10 == 0 {
                    _ = try clients.count(); _ = try origins.count()
                    _ = try churnSample("burst",series,started)
                }
            }
            let end=epoch+20
            if end > ProcessInfo.processInfo.systemUptime { Thread.sleep(forTimeInterval:end-ProcessInfo.processInfo.systemUptime) }
            guard active.wait(timeout:.now()+10) == .success, try clients.count() == series*perSeries else {
                throw ChurnFailure(message:"incomplete series")
            }
            try arrivals.check(series,expected:perSeries)
            let idle=ProcessInfo.processInfo.systemUptime
            for seconds in [0,5,30,60] {
                let delay=idle+Double(seconds)-ProcessInfo.processInfo.systemUptime
                if delay > 0 { Thread.sleep(forTimeInterval:delay) }
                let row=try churnSample("idle_\(seconds)s",series,started)
                if seconds > 0 {
                    guard try origins.count()==series*perSeries,
                          row["hev_live"] as? UInt64 == 0, row["hev_ring_bytes"] as? UInt64 == 0,
                          (row["hev_peak"] as? UInt64 ?? 0) >= 2,
                          (row["hev_ring_peak_bytes"] as? UInt64 ?? 0) >= 65536,
                          row["hev_created"] as? UInt64 == UInt64(series*perSeries),
                          row["hev_destroyed"] as? UInt64 == UInt64(series*perSeries) else {
                        throw ChurnFailure(message:"native sessions or origins did not drain")
                    }
                }
            }
        }
        guard serverDone.wait(timeout:.now()+5) == .success else { throw ChurnFailure(message:"origin still active") }
        bridge.pause(); hev_socks5_tunnel_quit()
        guard stopped.wait(timeout:.now()+5) == .success else { throw ChurnFailure(message:"HEV stop failed") }
        bridge.shutdown()
        _ = try churnSample("hev_stopped",3,started)
        // Leave the API bound for the host's final runtime.MemStats read.
        Thread.sleep(forTimeInterval:4)
        print("IOS_CHURN_PASS connections=\(try clients.count()) request_bytes=\(allIDs.count*churnRequestBytes) reply_bytes=\(allIDs.count*churnReplyBytes)")
        fflush(stdout)
    }
}
