// Sample the owned relay and outbound sockets after the boundary exchange.
// The candidate changes only HEV's documented configuration before startup.
private func videoCapacity(_ origin: Int32, _ peerPort: Int, _ relayPort: Int, _ requested: Int32) {
    let sockets = ownedUDP(origin)
    let outbound = sockets.filter { $0.local.port == peerPort && $0.local.loopback }
    // Exactly one connected dual-stack UDP client exists in this isolated
    // process. Both Xray sockets use unconnected UDP. Record the advertised
    // peer relationship separately from the local socket classification.
    let hev = sockets.filter {
        $0.connected && $0.local.family == AF_INET6 && $0.local.loopback &&
        $0.local.mapped && $0.v6Only == 0
    }
    // UDP ASSOCIATE can advertise a different port from the TCP listener.
    // Verify the actual peer against the process's own bound UDP listener.
    let remote = hev.first?.peer
    let listeners = sockets.filter {
        !$0.connected && $0.local.loopback && $0.local.port == remote?.port && $0.local.port != peerPort
    }
    print("FV_UDP_ROLES=\(outbound.count),\(hev.count),\(listeners.count),\(remote?.port == relayPort),\(remote?.loopback == true)")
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
