// Sample the owned relay and outbound sockets after the boundary exchange.
// The candidate changes only HEV's documented configuration before startup.
private func videoCapacity(_ origin: Int32, _ peerPort: Int, _ relayPort: Int, _ requested: Int32) {
    let sockets = ownedUDP(origin)
    let outbound = sockets.filter { $0.local.port == peerPort && $0.local.loopback }
    let hev = sockets.filter { $0.peer?.port == relayPort && $0.peer?.loopback == true }
    let xr = outbound.count == 1 ? outbound[0].capacity : -1
    let rx = hev.count == 1 ? hev[0].capacity : -1
    print("FV_UDP_PEER=\(xr),\(requested),\(rx)")
}

private func videoCounters(_ phase: String, bridge: TunnelPacketBridge) {
    var up = 0, tx = 0, down = 0, rx = 0
    hev_socks5_tunnel_stats(&up, &tx, &down, &rx)
    let counters = bridge.statistics()
    print("FV_UDP_PATH_\(phase)=\(down),\(rx),\(counters.downPackets)")
    for line in XRayQueryStats("").split(separator: "\n") {
        print("FV_UDP_XRAY_\(phase)=\(line)")
    }
}
