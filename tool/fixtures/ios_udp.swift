// Simulator fixture only. The HEV worker receives a private datagram fd,
// bypassing both NEPacketTunnelProvider and the macOS packet-flow adapter.
import UIKit
import HevSocks5Tunnel

private final class ProbeFlow {
    var controlWireBytes = 0
    private let client: Int32
    let worker: Int32
    private var frame = [UInt8](repeating: 0, count: 1505)

    init() throws {
        var fds: [Int32] = [-1, -1]
        guard socketpair(AF_UNIX, SOCK_DGRAM, 0, &fds) == 0 else { throw ProbeError("socketpair") }
        do {
            for fd in fds {
                for option in [SO_SNDBUF, SO_RCVBUF] {
                    var bytes: Int32 = 512 * 1024
                    var size = socklen_t(MemoryLayout<Int32>.size)
                    guard setsockopt(fd, SOL_SOCKET, option, &bytes, size) == 0,
                          getsockopt(fd, SOL_SOCKET, option, &bytes, &size) == 0 else {
                        throw ProbeError("socketpair buffer errno=\(errno)")
                    }
                    print("IOS_UDP_FD side=\(fd == fds[0] ? "client" : "worker") option=\(option) bytes=\(bytes)")
                }
            }
        } catch { fds.forEach { close($0) }; throw error }
        client = fds[0]
        worker = fds[1]
    }

    deinit { close(client); close(worker) }

    func sendRequest(_ packet: Data) throws {
        let data = Data([0, 0, 0, UInt8(AF_INET)]) + packet
        guard data.withUnsafeBytes({ send(client, $0.baseAddress, $0.count, MSG_DONTWAIT) }) == data.count else {
            throw ProbeError("request send errno=\(errno)")
        }
    }

    func isEmpty() throws -> Bool {
        var event = pollfd(fd: client, events: Int16(POLLIN), revents: 0)
        let code = poll(&event, 1, 0)
        if code < 0 && errno == EINTR { return false }
        guard code >= 0 else { throw ProbeError("poll failed errno=\(errno)") }
        return code == 0
    }

    func receive() throws -> Data? {
        var size = frame.withUnsafeMutableBytes { recv(client, $0.baseAddress, $0.count, MSG_DONTWAIT) }
        if size < 0 && errno == EAGAIN {
            var event = pollfd(fd: client, events: Int16(POLLIN), revents: 0)
            let result = poll(&event, 1, 10)
            if result == 0 || (result < 0 && errno == EINTR) { return nil }
            guard result > 0 else { throw ProbeError("wait failed errno=\(errno)") }
            size = frame.withUnsafeMutableBytes { recv(client, $0.baseAddress, $0.count, MSG_DONTWAIT) }
        }
        if size < 0 && (errno == EAGAIN || errno == EINTR) { return nil }
        guard size >= 0 else { throw ProbeError("receive failed errno=\(errno)") }
        guard (5...1504).contains(size), frame[0] | frame[1] | frame[2] == 0,
              (frame[3] == AF_INET && frame[4] >> 4 == 4) ||
              (frame[3] == AF_INET6 && frame[4] >> 4 == 6) else { return Data() }
        return Data(frame[4..<size])
    }
}

private func xrayCounters(_ phase: String) {
    for line in XRayQueryStats("").split(separator: "\n") {
        print("FV_UDP_XRAY_\(phase)=\(line)")
    }
}

private func runIOSVideo() throws {
    guard XRayGetVersion() == "26.11.9" else { throw ProbeError("wrong Xray version") }
    let origin = try makeLoopbackSocket(family: AF_INET, type: SOCK_DGRAM)
    defer { close(origin.fd) }
    let socks = try makeLoopbackSocket(family: AF_INET, type: SOCK_STREAM)
    close(socks.fd)
    let auth = try LocalProxyCredentials.generate()
    let xray: [String:Any] = [
        "log": ["loglevel": "none"],
        "stats": [String:Any](),
        "policy": ["system": ["statsInboundDownlink": true, "statsOutboundDownlink": true]],
        "inbounds": [["listen": "127.0.0.1", "port": socks.port, "protocol": "socks", "tag": "hev",
                      "settings": ["auth": "password", "udp": true, "ip": "127.0.0.1",
                                   "accounts": [["user": auth.username, "pass": auth.password]]]]],
        "outbounds": [["tag": "block", "protocol": "blackhole"],
                      ["tag": "loopback", "protocol": "freedom", "sendThrough": "127.0.0.1",
                       "settings": ["redirect": "127.0.0.1:\(origin.port)"]]],
        "routing": ["rules": [["type": "field", "network": "udp", "ip": ["192.0.2.42/32"],
                               "port": "45678", "outboundTag": "loopback"]]],
    ]
    var nativeError: NSError?
    XRaySetMemoryLimit()
    guard XRayStartPrivate(try JSONSerialization.data(withJSONObject: xray), nil, &nativeError) else {
        throw ProbeError("Xray failed to start")
    }
    defer { XRayStop() }
    let flow = try ProbeFlow()
    let config = TunnelHEVConfiguration.make(port: socks.port, credentials: auth, mtu: 1500,
        logURL: FileManager.default.temporaryDirectory.appendingPathComponent("hev-udp.log"))
    let worker = PacketBridgeProbe.ThreadCPU()
    let stopped = DispatchSemaphore(value: 0)
    DispatchQueue(label: "owned-ios-udp-hev", qos: .userInitiated).async {
        worker.start()
        let result = config.withCString { pointer in
            pointer.withMemoryRebound(to: UInt8.self, capacity: config.utf8.count) {
                hev_socks5_tunnel_main_from_str($0, UInt32(config.utf8.count), flow.worker)
            }
        }
        worker.stop()
        guard result == 0 else { fputs("FAIL HEV exit code=\(result)\n", stderr); exit(1) }
        stopped.signal()
    }
    defer {
        DispatchQueue.global().async { hev_socks5_tunnel_quit() }
        guard stopped.wait(timeout: .now()+5) == .success else { fputs("FAIL HEV stop\n", stderr); exit(1) }
    }
    let source = UDPEndpoint(address: [10,0,85,2], port: 49154)
    let target = UDPEndpoint(address: [192,0,2,42], port: 45678)
    let request = Array(UUID().uuidString.utf8), reply = Array(UUID().uuidString.utf8)
    try flow.sendRequest(udpPacket(from: source, to: target, payload: request))
    let (_, sendAgain) = try originExchange(fd: origin.fd, expected: request, reply: reply)
    let deadline = ProcessInfo.processInfo.systemUptime + 4
    var controls = 0
    while true {
        guard ProcessInfo.processInfo.systemUptime < deadline else { throw ProbeError("setup response timeout") }
        guard let packet = try flow.receive() else { continue }
        if isSolicitation(packet) { flow.controlWireBytes += packet.count + 4; controls += 1; continue }
        guard parseUDP(packet, from: target, to: source) == reply else { throw ProbeError("invalid setup response") }
        break
    }
    print("IOS_UDP_READY mtu=1500 setup_ns=\(controls)")
    xrayCounters("BEFORE")
    defer {
        xrayCounters("AFTER")
        print("IOS_UDP_NS_WIRE_BYTES=\(flow.controlWireBytes)")
    }
    try runVideo(flow: flow, source: source, target: target, worker: worker, sendReply: sendAgain)
    // An incomplete transfer already had its two-second drain inside runVideo.
    // After complete delivery exclude the duplicate check from throughput and CPU.
    let finished = ProcessInfo.processInfo.systemUptime
    var lateNS = 0, unexpected = 0
    while ProcessInfo.processInfo.systemUptime < finished + 2 {
        guard let packet = try flow.receive() else { continue }
        if isSolicitation(packet) { flow.controlWireBytes += packet.count + 4; lateNS += 1 } else { unexpected += 1 }
    }
    let tail: [String:Any] = ["seconds": ProcessInfo.processInfo.systemUptime - finished,
                              "control_packets": lateNS, "unexpected": unexpected]
    print("IOS_UDP_TAIL=" + String(decoding: try JSONSerialization.data(withJSONObject: tail), as: UTF8.self))
    guard unexpected == 0 else { throw ProbeError("unexpected late datagrams") }
}

final class IOSUDPDelegate: UIResponder, UIApplicationDelegate {
    func application(_ application: UIApplication,
                     didFinishLaunchingWithOptions options: [UIApplication.LaunchOptionsKey:Any]?) -> Bool {
        setbuf(stdout, nil)
        DispatchQueue.global(qos: .userInitiated).async {
            do {
                try runIOSVideo()
                print("IOS_UDP_FINISHED")
                exit(0)
            } catch {
                fputs("IOS_UDP_FAILED \(error)\n", stderr)
                exit(1)
            }
        }
        return true
    }
}
UIApplicationMain(CommandLine.argc, CommandLine.unsafeArgv, nil, NSStringFromClass(IOSUDPDelegate.self))
