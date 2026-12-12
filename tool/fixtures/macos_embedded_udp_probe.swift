#if os(macOS) && MACOS_HEV_EMBEDDED_UDP_PROBE
import Foundation
import Darwin
import HevSocks5Tunnel
import CXRay

// Exercise the real Xray SOCKS relay and packet bridge on owned loopback
// sockets, with exact payload and reverse tuple checks in both directions.
private struct ProbeError: Error, CustomStringConvertible {
    let description: String
    init(_ message: String) { description = message }
}

private func bytes16(_ number: Int) -> [UInt8] {
    [UInt8(truncatingIfNeeded: number >> 8), UInt8(truncatingIfNeeded: number)]
}

private func checksum(_ bytes: [UInt8]) -> UInt16 {
    var sum: UInt32 = 0
    for index in stride(from: 0, to: bytes.count, by: 2) {
        sum += UInt32(bytes[index]) << 8
        if index + 1 < bytes.count { sum += UInt32(bytes[index + 1]) }
    }
    while sum > 0xffff { sum = (sum & 0xffff) + (sum >> 16) }
    return ~UInt16(sum)
}

private struct UDPEndpoint {
    let address: [UInt8]
    let port: Int
    var v6: Bool { address.count == 16 }
    var family: Int32 { v6 ? AF_INET6 : AF_INET }
}

private func pseudoHeader(from source: UDPEndpoint, to destination: UDPEndpoint, udpBytes: Int) -> [UInt8] {
    source.address + destination.address + (source.v6 ? [0, 0] + bytes16(udpBytes) + [0, 0, 0, 17] : [0, 17] + bytes16(udpBytes))
}

private func udpPacket(from source: UDPEndpoint, to destination: UDPEndpoint, payload: [UInt8]) -> Data {
    let size = payload.count + 8
    var udp = bytes16(source.port) + bytes16(destination.port) + bytes16(size) + [0, 0] + payload
    let sum = checksum(pseudoHeader(from: source, to: destination, udpBytes: size) + udp)
    udp.replaceSubrange(6..<8, with: bytes16(sum == 0 ? 65535 : Int(sum)))
    if source.v6 {
        return Data([0x60, 0, 0, 0] + bytes16(size) + [17, 64] + source.address + destination.address + udp)
    }
    var header = [UInt8(0x45), 0] + bytes16(20 + size) + [0, 1, 0x40, 0, 64, 17, 0, 0] + source.address + destination.address
    header.replaceSubrange(10..<12, with: bytes16(Int(checksum(header))))
    return Data(header + udp)
}

private func parseUDP(_ data: Data, from source: UDPEndpoint, to destination: UDPEndpoint) -> [UInt8]? {
    let ipSize = source.v6 ? 40 : 20
    guard data.count >= ipSize + 8 else { return nil }
    let packet = [UInt8](data)
    if source.v6 {
        guard packet[0] >> 4 == 6, packet[6] == 17, packet[4..<6].elementsEqual(bytes16(packet.count - 40)),
              packet[8..<24].elementsEqual(source.address), packet[24..<40].elementsEqual(destination.address) else { return nil }
    } else {
        guard packet[0] == 0x45, packet[9] == 17, packet[2..<4].elementsEqual(bytes16(packet.count)),
              packet[6] & 0x3f == 0, packet[7] == 0, checksum(Array(packet.prefix(20))) == 0,
              packet[12..<16].elementsEqual(source.address), packet[16..<20].elementsEqual(destination.address) else { return nil }
    }
    let udp = Array(packet.dropFirst(ipSize))
    guard udp[0..<2].elementsEqual(bytes16(source.port)), udp[2..<4].elementsEqual(bytes16(destination.port)),
          udp[4..<6].elementsEqual(bytes16(udp.count)), (udp[6] != 0 || udp[7] != 0),
          checksum(pseudoHeader(from: source, to: destination, udpBytes: udp.count) + udp) == 0 else { return nil }
    return Array(udp.dropFirst(8))
}

// Report only synthetic header facts, never log any payload.
private func describeUnmatched(_ data: Data, from sender: UDPEndpoint, to receiver: UDPEndpoint) {
    let p = [UInt8](data)
    guard let first = p.first, [4, 6].contains(first >> 4) else {
        print("UDP_REJECT invalid IP version")
        return
    }
    // The packet may be an IPv6 control message even in an IPv4 test.
    let v6 = first >> 4 == 6
    let ipSize = v6 ? 40 : Int(first & 15) * 4
    guard ipSize >= 20, p.count >= ipSize + 8 else { print("UDP_REJECT short=\(p.count)"); return }
    func word(_ i: Int) -> Int { Int(p[i]) << 8 | Int(p[i+1]) }
    let proto = p[v6 ? 6 : 9]
    let addresses = (v6 ? p[8..<40] : p[12..<20]).elementsEqual(sender.address + receiver.address)
    let fragment = v6 ? 0 : word(6) & 0x3fff
    let ipBytes = v6 ? word(4) + 40 : word(2)
    let validIP = v6 || checksum(Array(p.prefix(ipSize))) == 0
    print("UDP_REJECT bytes=\(p.count) version=\(first >> 4) protocol=\(proto) declared=\(ipBytes) " +
          "fragment=\(fragment) addresses=\(addresses) header_checksum=\(validIP)")
    if v6 && proto == 58 { print("UDP_REJECT icmpv6_type=\(p[ipSize])") }
    guard proto == 17, fragment == 0, v6 == sender.v6 else { return }
    let udp = Array(p.dropFirst(ipSize))
    let validUDP = checksum(pseudoHeader(from: sender, to: receiver, udpBytes: udp.count) + udp) == 0
    let ports = word(ipSize) == sender.port && word(ipSize+2) == receiver.port
    print("UDP_REJECT udp_bytes=\(udp.count) declared=\(word(ipSize+4)) ports=\(ports) udp_checksum=\(validUDP)")
}

private func checkedSocketAddress<T>(_ address: inout T, _ use: (UnsafePointer<sockaddr>, socklen_t) -> Int32) -> Int32 {
    let size = socklen_t(MemoryLayout<T>.size)
    return withUnsafePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { use($0, size) } }
}

private func makeLoopbackSocket(family: Int32, type: Int32) throws -> (fd: Int32, port: Int) {
    let fd = socket(family, type, 0)
    guard fd >= 0 else { throw ProbeError("socket errno=\(errno)") }
    do {
        var bound: Int32
        if family == AF_INET6 {
            var address = sockaddr_in6()
            address.sin6_len = UInt8(MemoryLayout<sockaddr_in6>.size)
            address.sin6_family = sa_family_t(AF_INET6)
            _ = inet_pton(AF_INET6, "::1", &address.sin6_addr)
            bound = checkedSocketAddress(&address) { bind(fd, $0, $1) }
        } else {
            var address = sockaddr_in()
            address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
            address.sin_family = sa_family_t(AF_INET)
            address.sin_addr.s_addr = inet_addr("127.0.0.1")
            bound = checkedSocketAddress(&address) { bind(fd, $0, $1) }
        }
        guard bound == 0 else { throw ProbeError("bind errno=\(errno)") }
        var address = sockaddr_storage()
        var length = socklen_t(MemoryLayout<sockaddr_storage>.size)
        let named = withUnsafeMutablePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { getsockname(fd, $0, &length) } }
        guard named == 0 else { throw ProbeError("getsockname errno=\(errno)") }
        let port = withUnsafePointer(to: &address) {
            if family == AF_INET6 { return $0.withMemoryRebound(to: sockaddr_in6.self, capacity: 1) { $0.pointee.sin6_port } }
            return $0.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { $0.pointee.sin_port }
        }
        var timeout = timeval(tv_sec: 4, tv_usec: 0)
        guard setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &timeout, socklen_t(MemoryLayout<timeval>.size)) == 0 else {
            throw ProbeError("setsockopt errno=\(errno)")
        }
        return (fd, Int(UInt16(bigEndian: port)))
    } catch { close(fd); throw error }
}

// Only report address classes and port relationships of the owned test process.
private struct UDPAddress {
    let family: Int32
    let port: Int
    let wildcard: Bool
    let mapped: Bool
    let loopback: Bool

    init(_ raw: sockaddr_storage) {
        let bytes = withUnsafeBytes(of: raw) { Array($0) }
        let v6 = raw.ss_family == AF_INET6
        family = Int32(raw.ss_family)
        port = Int(bytes[2]) << 8 | Int(bytes[3])
        let ip = v6 ? bytes[8..<24] : bytes[4..<8]
        wildcard = ip.allSatisfy { $0 == 0 }
        let v4Mapped = v6 && ip.prefix(10).allSatisfy { $0 == 0 } && ip.dropFirst(10).prefix(2).elementsEqual([255, 255])
        mapped = v4Mapped
        loopback = v6 && !v4Mapped ? ip.dropLast().allSatisfy { $0 == 0 } && ip.last == 1
                                  : ip.suffix(4).elementsEqual([127, 0, 0, 1])
    }
}

private struct UDPSocket {
    let local: UDPAddress
    let connected: Bool
    let v6Only: Int32
    let pending: Int32
}

private func ownedUDP(_ origin: Int32) -> [UDPSocket] {
    var result: [UDPSocket] = []
    for fd in Int32(0)..<min(getdtablesize(), 1024) {
        var kind: Int32 = 0, pending: Int32 = 0, v6Only: Int32 = -1
        var length = socklen_t(MemoryLayout<Int32>.size)
        guard fd != origin, getsockopt(fd, SOL_SOCKET, SO_TYPE, &kind, &length) == 0, kind == SOCK_DGRAM else { continue }
        var local = sockaddr_storage(), remote = sockaddr_storage()
        var size = socklen_t(MemoryLayout<sockaddr_storage>.size)
        let named = withUnsafeMutablePointer(to: &local) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            getsockname(fd, $0, &size)
        } }
        guard named == 0, local.ss_family == AF_INET || local.ss_family == AF_INET6 else { continue }
        size = socklen_t(MemoryLayout<sockaddr_storage>.size)
        let connected = withUnsafeMutablePointer(to: &remote) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            getpeername(fd, $0, &size) == 0
        } }
        if local.ss_family == AF_INET6 {
            guard getsockopt(fd, IPPROTO_IPV6, IPV6_V6ONLY, &v6Only, &length) == 0 else { continue }
        }
        guard getsockopt(fd, SOL_SOCKET, SO_NREAD, &pending, &length) == 0 else { continue }
        result.append(UDPSocket(local: UDPAddress(local), connected: connected, v6Only: v6Only, pending: pending))
    }
    return result
}

private func diagnoseReply(_ stage: String, origin: Int32, outboundPort: Int) {
    for line in XRayQueryStats("").split(separator: "\n") {
        print("XRAY_COUNT stage=\(stage) \(line)")
    }
    let sockets = ownedUDP(origin)
    for socket in sockets {
        let value = socket.local
        let matches = value.port == outboundPort
        let role = matches ? "origin_peer" : "relay"
        print("UDP_SOCKET stage=\(stage) role=\(role) pending=\(socket.pending) family=\(value.family) " +
              "wildcard=\(value.wildcard) loopback=\(value.loopback) mapped=\(value.mapped) " +
              "connected=\(socket.connected) v6only=\(socket.v6Only) matches_out_port=\(matches)")
    }
    print("UDP_PORT_MATCH stage=\(stage) count=\(sockets.filter { $0.local.port == outboundPort }.count)")
}

// Model a concrete listener on the same port as the wildcard outbound. The
// outbound already exists, so only this synthetic second socket uses REUSEADDR.
// Never change a socket belonging to the runtime or bind a non-loopback address.
private func collisionReceipt(origin: Int32, sender: sockaddr_storage, reply: [UInt8],
                              sendReply: () throws -> Void) throws {
    let source = UDPAddress(sender)
    let owners = ownedUDP(origin).filter { $0.local.port == source.port }
    guard source.loopback, source.port > 0, owners.count == 1, let owner = owners.first,
          !owner.connected, owner.local.loopback || owner.local.wildcard,
          owner.local.family == source.family || (owner.local.family == AF_INET6 && owner.v6Only == 0)
    else { throw ProbeError("UDP_COLLISION ambiguous or unowned source") }
    let fd = socket(source.family, SOCK_DGRAM, 0)
    guard fd >= 0 else { throw ProbeError("collision socket errno=\(errno)") }
    defer { close(fd) }
    var enabled: Int32 = 1
    guard setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &enabled, socklen_t(MemoryLayout<Int32>.size)) == 0 else {
        throw ProbeError("collision socket option errno=\(errno)")
    }
    var address = sender
    let length = socklen_t(address.ss_len)
    let result = withUnsafePointer(to: &address) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
        bind(fd, $0, length)
    } }
    if result != 0 {
        let code = errno
        guard code == EADDRINUSE else { throw ProbeError("collision bind errno=\(code)") }
        print("UDP_COLLISION bind=blocked errno=\(code)")
        return try sendReply()
    }
    print("UDP_COLLISION bind=accepted")
    try sendReply()
    var event = pollfd(fd: fd, events: Int16(POLLIN), revents: 0)
    guard poll(&event, 1, 1000) == 1 else { throw ProbeError("UDP_COLLISION capture timeout") }
    var data = [UInt8](repeating: 0, count: reply.count + 1)
    let count = data.withUnsafeMutableBytes { recv(fd, $0.baseAddress, $0.count, MSG_DONTWAIT) }
    guard count == reply.count, data.prefix(count).elementsEqual(reply) else { throw ProbeError("UDP_COLLISION wrong reply") }
    print("UDP_COLLISION captured=exact bytes=\(count)")
    // Drop this listener before the original timeout's diagnostic marker.
}

private func originExchange(fd: Int32, collision: Bool, expected: [UInt8], reply: [UInt8]) throws -> (Int, ([UInt8]) throws -> Void) {
    var sender = sockaddr_storage()
    var senderLength = socklen_t(MemoryLayout<sockaddr_storage>.size)
    var buffer = [UInt8](repeating: 0, count: 8192)
    let count = buffer.withUnsafeMutableBytes { bytes in
        withUnsafeMutablePointer(to: &sender) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
            recvfrom(fd, bytes.baseAddress, bytes.count, 0, $0, &senderLength)
        } }
    }
    guard count >= 0 else { throw ProbeError("origin receive errno=\(errno)") }
    print("ORIGIN family=\(sender.ss_family) expected=\(expected.count) received=\(count)")
    guard count == expected.count, buffer.prefix(count).elementsEqual(expected) else { throw ProbeError("origin datagram changed") }
    func send(_ reply: [UInt8]) throws {
        let sent = reply.withUnsafeBytes { bytes in
            withUnsafePointer(to: &sender) { $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                sendto(fd, bytes.baseAddress, bytes.count, 0, $0, senderLength)
            } }
        }
        guard sent == reply.count else { throw ProbeError("origin send errno=\(errno)") }
        print("ORIGIN reply=\(sent)")
    }
    if collision {
        try collisionReceipt(origin: fd, sender: sender, reply: reply) { try send(reply) }
    } else {
        try send(reply)
    }
    let sourcePort = withUnsafeBytes(of: sender) { Int($0[2]) << 8 | Int($0[3]) }
    return (sourcePort, send)
}

@main
private struct EmbeddedUDPProbe {
    static let source4 = [UInt8(10), 0, 85, 2]
    static let source6 = [UInt8(0xfd), 0, 1, 0x98, 0, 0x18, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2]
    static let target4 = [UInt8(192), 0, 2, 42]
    static let target6 = [UInt8(0x20), 1, 0x0d, 0xb8, 0, 0x41, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0x42]
    static let dnsServer = UDPEndpoint(address: [10, 0, 85, 53], port: 53)
    static let fakeDNSName = "embedded-udp-proof.invalid"
    static let servicePort = 45678

    static func main() {
        setbuf(stdout, nil)
        do { try run() }
        catch { fputs("FAIL \(error)\n", stderr); exit(1) }
    }

    static func run() throws {
        let args = Array(CommandLine.arguments.dropFirst())
        guard args.count == 3, ["ipv4", "ipv6", "fakedns", "fakedns6"].contains(args[0]),
              let requestBytes = Int(args[1]), let replyBytes = Int(args[2]) else { throw ProbeError("usage: ipv4|ipv6|fakedns|fakedns6 REQUEST REPLY") }
        let mode = args[0]
        let family = mode == "ipv6" || mode == "fakedns6" ? AF_INET6 : AF_INET
        let limit = family == AF_INET6 ? 3952 : 3972
        let dnsType = family == AF_INET6 ? 28 : 1
        let dnsAddressLength = family == AF_INET6 ? 16 : 4
        let fakePrefix: [UInt8] = family == AF_INET6 ? [0xfc, 0] : [198, 19]
        guard (1...limit).contains(requestBytes), (1...limit).contains(replyBytes) else { throw ProbeError("payload exceeds MTU 4000") }
        let origin = try makeLoopbackSocket(family: family, type: SOCK_DGRAM)
        defer { close(origin.fd) }
        let reservation = try makeLoopbackSocket(family: AF_INET, type: SOCK_STREAM)
        close(reservation.fd)
        let version = XRayGetVersion()
        guard version == "26.11.9" else { throw ProbeError("unexpected Xray version \(version)") }
        print("CORE=\(version) MODE=\(mode) MTU=4000 REQUEST=\(requestBytes) REPLY=\(replyBytes)")
        let outbound = family == AF_INET6 ? "[::1]:\(origin.port)" : "127.0.0.1:\(origin.port)"
        let match: [String: Any]
        switch mode {
        case "ipv6": match = ["ip": ["2001:db8:41::42/128"]]
        case "ipv4": match = ["ip": ["192.0.2.42/32"]]
        default: match = ["domain": ["full:" + fakeDNSName]]
        }
        let allowed = ["type": "field", "network": "udp", "port": String(servicePort), "outboundTag": "loopback"].merging(match) { _, rhs in rhs }
        let env = ProcessInfo.processInfo.environment
        let collision = env["FV_UDP_COLLISION"] == "1"
        let diagnose = collision || env["FV_UDP_DIAGNOSE"] == "1"
        let wildcard = env["FV_UDP_WILDCARD"] == "1"
        var loopback: [String: Any] = ["tag": "loopback", "protocol": "freedom", "settings": ["redirect": outbound]]
        if !wildcard { loopback["sendThrough"] = family == AF_INET6 ? "::1" : "127.0.0.1" }
        print("UDP_BIND_MODE=" + (wildcard ? "wildcard" : "loopback"))
        // Optional allocator control. Bind only port zero, before Xray has
        // opened a socket. No SO_REUSE* and no knowledge of the future port.
        let pressure = env["FV_UDP_ALLOCATOR"] == "1"
        var listeners = [Int: Int32]()
        defer { for fd in listeners.values { close(fd) } }
        if pressure {
            guard !collision, family == AF_INET else { throw ProbeError("allocator control requires IPv4") }
            for _ in 0..<160 {
                let other = try makeLoopbackSocket(family: AF_INET, type: SOCK_DGRAM)
                listeners[other.port] = other.fd
            }
            print("UDP_ALLOCATOR listeners=\(listeners.count)")
        }
        var document: [String: Any] = [
            "log": ["loglevel": "none"],
            "dns": ["queryStrategy": family == AF_INET6 ? "UseIPv6" : "UseIPv4", "servers": ["fakedns"]],
            "fakeDns": ["ipPool": family == AF_INET6 ? "fc00::/18" : "198.19.0.0/16", "poolSize": 1024],
            "inbounds": [["tag": "hev", "protocol": "socks", "listen": "127.0.0.1", "port": reservation.port,
                          "settings": ["auth": "password", "accounts": [["user": "owned-udp", "pass": "owned-udp-password"]], "ip": "127.0.0.1", "udp": true],
                          "sniffing": ["enabled": true, "routeOnly": true, "destOverride": ["fakedns"]]]],
            "outbounds": [["tag": "block", "protocol": "blackhole"],
                          loopback,
                          ["tag": "dns", "protocol": "dns", "settings": ["rules": [["action": "hijack", "qType": String(dnsType)], ["action": "return", "rCode": 5]]]]],
            "routing": ["rules": [["type": "field", "inboundTag": ["hev"], "ip": ["10.0.85.53/32"], "port": "53", "network": "udp", "outboundTag": "dns"], allowed]],
        ]
        if diagnose {
            document["stats"] = [String: Any]()
            document["policy"] = ["system": ["statsInboundUplink": true, "statsInboundDownlink": true,
                                               "statsOutboundUplink": true, "statsOutboundDownlink": true]]
        }
        var nativeError: NSError?
        #if MACOS_HEV_DESKTOP_MEMORY
        let desktop = ProcessInfo.processInfo.environment["FV_UDP_DESKTOP"] == "1"
        if desktop { XRaySetDesktopVPNMemoryLimit() } else { XRaySetMemoryLimit() }
        print("UDP_POLICY=" + XRayGetRuntimeMemoryPolicy())
        #else
        XRaySetMemoryLimit()
        #endif
        guard XRayStartPrivate(try JSONSerialization.data(withJSONObject: document), nil, &nativeError) else {
            throw ProbeError("Xray start \(String(describing: nativeError))")
        }
        defer { XRayStop() }
        let flow = ProbeFlow()
        let bridge = try makeProbeBridge(flow: flow, mtu: 4000) { fputs("bridge failure\n", stderr); exit(1) }
        let configuration = """
        tunnel:
          mtu: 4000
          ipv4: 10.0.85.2
          ipv6: 'fd00:198:18::2'
        socks5:
          address: 127.0.0.1
          port: \(reservation.port)
          udp: udp
          pipeline: false
          username: owned-udp
          password: owned-udp-password
        misc:
          task-stack-size: 86016
          log-level: error
        """
        let stopped = DispatchSemaphore(value: 0)
        bridge.start()
        DispatchQueue.global().async {
            let code = runProbeWorker(bridge, config: configuration)
            if code != 0 { fputs("FAIL HEV exit code=\(code)\n", stderr); exit(1) }
            stopped.signal()
        }
        defer {
            bridge.pause()
            DispatchQueue.global().async { hev_socks5_tunnel_quit() }
            guard stopped.wait(timeout: .now() + 5) == .success else { fputs("FAIL HEV stop\n", stderr); exit(1) }
            bridge.shutdown()
        }
        func receiveUDP(_ stage: String, from sender: UDPEndpoint, to receiver: UDPEndpoint) throws -> Data {
            do {
                return try flow.receive { parseUDP($0, from: sender, to: receiver) != nil }
            } catch {
                var up = 0, tx = 0, down = 0, rx = 0
                hev_socks5_tunnel_stats(&up, &tx, &down, &rx)
                print("HEV_TIMEOUT tx_packets=\(up) tx_bytes=\(tx) rx_packets=\(down) rx_bytes=\(rx)")
                let counters = bridge.statistics()
                let unmatched = flow.pendingPackets()
                print("UDP_TIMEOUT stage=\(stage) up=\(counters.upPackets) down=\(counters.downPackets) " +
                      "waits=\(counters.backpressureWaits) queued=\(counters.queuedBytes) unmatched=\(unmatched.map { $0.count })")
                for packet in unmatched.prefix(4) { describeUnmatched(packet, from: sender, to: receiver) }
                throw error
            }
        }
        let source = UDPEndpoint(address: family == AF_INET6 ? source6 : source4, port: 49154)
        var target = UDPEndpoint(address: family == AF_INET6 ? target6 : target4, port: servicePort)
        if mode.hasPrefix("fakedns") {
            let dnsSource = UDPEndpoint(address: source4, port: 49153)
            let dnsId = bytes16(0xb715)
            let labels = fakeDNSName.split(separator: ".").flatMap { label in [UInt8(label.utf8.count)] + label.utf8 }
            let query = dnsId + [1, 0, 0, 1, 0, 0, 0, 0, 0, 0] + labels + [0] + bytes16(dnsType) + [0, 1]
            try flow.send(udpPacket(from: dnsSource, to: dnsServer, payload: query), family: AF_INET)
            let response = try receiveUDP("dns", from: dnsServer, to: dnsSource)
            guard let answer = parseUDP(response, from: dnsServer, to: dnsSource), answer.count >= query.count + 12 + dnsAddressLength,
                  answer.prefix(2).elementsEqual(dnsId), (answer[2] & 0x80) != 0, (answer[3] & 15) == 0,
                  answer[6..<8].elementsEqual([0, 1]), answer.suffix(dnsAddressLength).prefix(2).elementsEqual(fakePrefix) else {
                throw ProbeError("invalid FakeDNS response")
            }
            let addressStart = answer.count - dnsAddressLength
            guard answer[(addressStart - 10)..<(addressStart - 6)].elementsEqual(bytes16(dnsType) + [0, 1]),
                  answer[(addressStart - 2)..<addressStart].elementsEqual(bytes16(dnsAddressLength)) else {
                throw ProbeError("invalid FakeDNS RR type or size")
            }
            let fake = Array(answer.suffix(dnsAddressLength))
            target = UDPEndpoint(address: fake, port: servicePort)
            let identity = family == AF_INET6 ? stride(from: 0, to: fake.count, by: 2).map {
                String(UInt16(fake[$0]) << 8 | UInt16(fake[$0 + 1]), radix: 16)
            }.joined(separator: ":") : fake.map(String.init).joined(separator: ".")
            print("FAKEDNS \(fakeDNSName)->\(identity)")
        }
        let request = (0..<requestBytes).map { UInt8(($0 + 29) % 251) }
        let reply = (0..<replyBytes).map { UInt8(($0 + 79) % 251) }
        try flow.send(udpPacket(from: source, to: target, payload: request), family: family)
        let (peerPort, sendAgain) = try originExchange(fd: origin.fd, collision: collision, expected: request, reply: reply)
        let response: Data
        do {
            response = try receiveUDP("reply", from: target, to: source)
        } catch {
            guard diagnose else { throw error }
            diagnoseReply("timeout", origin: origin.fd, outboundPort: peerPort)
            // This exchange already failed. An unsolicited marker from the same
            // endpoint distinguishes a stranded first reply from a dead flow.
            let marker = [UInt8](repeating: 37, count: 32)
            try? sendAgain(marker)
            let deadline = Date().addingTimeInterval(0.5)
            let old = flow.receive(until: deadline) { parseUDP($0, from: target, to: source) == reply }
            let followup = flow.receive(until: deadline) { parseUDP($0, from: target, to: source) == marker }
            print("UDP_LATE original=\(old != nil) marker=\(followup != nil)")
            if let other = listeners[peerPort] {
                func exact(_ expected: [UInt8]) -> Bool {
                    var bytes = [UInt8](repeating: 0, count: expected.count + 1)
                    let count = recv(other, &bytes, bytes.count, MSG_DONTWAIT)
                    return count == expected.count && bytes.prefix(count).elementsEqual(expected)
                }
                let original = exact(reply)
                let followUp = exact(marker)
                print("UDP_ALLOCATOR captured_original=\(original) captured_marker=\(followUp)")
            }
            diagnoseReply("followup", origin: origin.fd, outboundPort: peerPort)
            throw error
        }
        if diagnose && !pressure { diagnoseReply("success", origin: origin.fd, outboundPort: peerPort) }
        guard let received = parseUDP(response, from: target, to: source) else { throw ProbeError("invalid reverse datagram") }
        print("RETURN expected=\(reply.count) received=\(received.count)")
        guard received == reply else { throw ProbeError("return datagram changed") }
        print("PASS embedded UDP mode=\(mode) exact request=\(requestBytes) exact reply=\(replyBytes) transport checksums and reverse tuple")
    }
}
#endif
