// Sample the owned relay and outbound sockets after the boundary exchange.
// Raw descriptor counts include the channel sender's owned dup of the relay.
private func videoCapacity(_ origin: Int32, _ peerPort: Int, _ relayPort: Int, _ requested: Int32) {
    let sockets = ownedUDP(origin)
    let outbound = sockets.filter { $0.local.port == peerPort && $0.local.loopback }
    // Exactly one connected dual-stack UDP client exists in this isolated
    // process. A channel can pin the IPv4 SOCKS socket to this client.
    // In that arm verify both ends of the association.
    let hev = sockets.filter {
        $0.connected && $0.local.family == AF_INET6 && $0.local.loopback &&
        $0.local.mapped && $0.v6Only == 0
    }
    // UDP ASSOCIATE can advertise a different port from the TCP listener.
    // Verify the actual peer against the process's own bound UDP listener.
    let remote = hev.first?.peer
    let listeners = sockets.filter {
        guard $0.local.loopback && $0.local.port == remote?.port && $0.local.port != peerPort else { return false }
        let mode = ProcessInfo.processInfo.environment["FV_MAC_CHANNELS"]
        if mode == "1" || mode == "2" || mode == "3" || mode == "4" {
            return $0.connected && $0.local.family == AF_INET &&
                $0.peer?.loopback == true && $0.peer?.port == hev.first?.local.port
        }
        return !$0.connected
    }
    print("FV_UDP_ROLES=\(outbound.count),\(hev.count),\(listeners.count),\(remote?.port == relayPort),\(remote?.loopback == true)")
    let consistent = Set(listeners.map { $0.capacity }).count == 1
    let xr = outbound.count == 1 && consistent ? outbound[0].capacity : -1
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
