import Foundation
import NetworkExtension
import Darwin
#if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
import HevSocks5Tunnel
#endif

protocol TunnelPacketFlow: AnyObject {
    func readPackets(completionHandler: @escaping @Sendable ([Data], [NSNumber]) -> Void)
    func writePackets(_ packets: [Data], withProtocols protocols: [NSNumber]) -> Bool
}

extension NEPacketTunnelFlow: TunnelPacketFlow {}

/// Keep one outstanding NetworkExtension read across replacement bridges.
/// The prior bridge owns its in-flight batch; the latest waiting bridge
/// receives the next batch without reviving an intermediate generation.
final class TunnelPacketFlowReadGate: TunnelPacketFlow, @unchecked Sendable {
    private typealias Reader = @Sendable ([Data], [NSNumber]) -> Void
    private let flow: TunnelPacketFlow
    private let lock = NSLock()
    private var reading = false
    private var waiting: Reader?

    init(flow: TunnelPacketFlow) {
        self.flow = flow
    }

    func readPackets(completionHandler: @escaping @Sendable ([Data], [NSNumber]) -> Void) {
        lock.lock()
        if reading {
            waiting = completionHandler
            lock.unlock()
            return
        }
        reading = true
        lock.unlock()
        startRead(completionHandler)
    }

    private func startRead(_ completion: @escaping Reader) {
        flow.readPackets { [weak self] packets, protocols in
            guard let self else { return }
            self.lock.lock()
            let next = self.waiting
            self.waiting = nil
            self.reading = next != nil
            self.lock.unlock()
            completion(packets, protocols)
            if let next { self.startRead(next) }
        }
    }

    func writePackets(_ packets: [Data], withProtocols protocols: [NSNumber]) -> Bool {
        flow.writePackets(packets, withProtocols: protocols)
    }
}

/// Adapt Apple's public packet API to HEV's Darwin datagram framing. Both
/// socketpair descriptors belong to this bridge; no private KVC or fd scanning.
/// Replacement bridges share the provider’s packet-flow read gate.
final class TunnelPacketBridge: @unchecked Sendable {
    let workerDescriptor: Int32
    private let bridgeDescriptor: Int32
    private let flow: TunnelPacketFlow
    private let mtu: Int
    private let failure: () -> Void
    #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
    private let ingress: OpaquePointer?
    private let egress: OpaquePointer?
    private let egressSignal: EgressSignal?
    private var egressHandlerCalls: UInt64 = 0
    private var egressDrainRearms: UInt64 = 0

    private final class EgressSignal {
        let source: any DispatchSourceUserDataAdd

        init(queue: DispatchQueue) {
            source = DispatchSource.makeUserDataAddSource(queue: queue)
        }
    }
    #endif
    private let queue = DispatchQueue(label: "dev.tfox.flutter-vless.packet-bridge", qos: .userInitiated)
    private var source: (any DispatchSourceProtocol)?
    private var active = false
    private var closed = false
    private var readPending = false
    private var generation = 0
    private var pendingFrames: [Data] = []
    private var pendingIndex = 0
    private var pendingBytes = 0
    private var retry: DispatchWorkItem?
    private var forwardedToWorker: UInt64 = 0
    private var forwardedToFlow: UInt64 = 0
    private var backpressureWaits: UInt64 = 0
    private var peakPendingBytes = 0
    private static let maxPendingBytes = 4 * 1024 * 1024
    private static let maxPendingPackets = 4096
    #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX_TESTING
    private var receiveBatchLimit = 256
    #else
    private let receiveBatchLimit = 256
    #endif

    init(flow: TunnelPacketFlow, mtu: Int, sharedPacketQueues: Bool = false,
         egressUserDataNotifications: Bool = false,
         failure: @escaping () -> Void) throws {
        self.flow = flow
        self.mtu = mtu
        self.failure = failure
        var descriptors: [Int32] = [-1, -1]
        guard socketpair(AF_UNIX, SOCK_DGRAM, 0, &descriptors) == 0 else {
            throw POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
        }
        for fd in descriptors {
            guard fcntl(fd, F_SETFL, fcntl(fd, F_GETFL) | O_NONBLOCK) == 0,
                  fcntl(fd, F_SETFD, FD_CLOEXEC) == 0 else {
                let error = POSIXError(POSIXErrorCode(rawValue: errno) ?? .EIO)
                descriptors.forEach { Darwin.close($0) }
                throw error
            }
            var enabled: Int32 = 1
            _ = setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &enabled, socklen_t(MemoryLayout.size(ofValue: enabled)))
            // Darwin's default local datagram receive buffer holds only about
            // two MTU-sized packets. Reserve space for bursts in both directions
            // without changing host-wide socket settings.
            for option in [SO_SNDBUF, SO_RCVBUF] {
                var configured = false
                for capacity in [512, 256, 128, 64] {
                    var bytes = Int32(capacity * 1024)
                    if setsockopt(fd, SOL_SOCKET, option, &bytes, socklen_t(MemoryLayout.size(ofValue: bytes))) == 0 {
                        configured = true
                        break
                    }
                }
                guard configured else {
                    let error = POSIXError(POSIXErrorCode(rawValue: errno) ?? .ENOBUFS)
                    descriptors.forEach { Darwin.close($0) }
                    throw error
                }
            }
        }
        bridgeDescriptor = descriptors[0]
        workerDescriptor = descriptors[1]
        #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
        if sharedPacketQueues {
            let forward = fv_packet_mailbox_create(descriptors[0], descriptors[1], mtu + 4)
            let back = fv_packet_mailbox_create(descriptors[1], descriptors[0], mtu + 4)
            guard let forward, let back else {
                if let forward { fv_packet_mailbox_destroy(forward) }
                if let back { fv_packet_mailbox_destroy(back) }
                descriptors.forEach { Darwin.close($0) }
                throw POSIXError(.ENOMEM)
            }
            ingress = forward
            egress = back
            if egressUserDataNotifications {
                let signal = EgressSignal(queue: queue)
                // HEV retains this bridge through worker exit. The callback
                // only merges an event and never enters the bridge queue.
                fv_packet_mailbox_set_notify(back, { context in
                    guard let context else { return }
                    Unmanaged<EgressSignal>.fromOpaque(context).takeUnretainedValue().source.add(data: 1)
                }, Unmanaged.passUnretained(signal).toOpaque())
                egressSignal = signal
            } else {
                egressSignal = nil
            }
        } else {
            ingress = nil
            egress = nil
            egressSignal = nil
        }
        #endif
        let source: any DispatchSourceProtocol
        #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
        if let egressSignal { source = egressSignal.source }
        else { source = DispatchSource.makeReadSource(fileDescriptor: bridgeDescriptor, queue: queue) }
        #else
        source = DispatchSource.makeReadSource(fileDescriptor: bridgeDescriptor, queue: queue)
        #endif
        source.setEventHandler { [weak self] in self?.receiveFromWorker() }
        // Dispatch must finish using this descriptor before it can be reused.
        let ownedDescriptor = bridgeDescriptor
        source.setCancelHandler { Darwin.close(ownedDescriptor) }
        self.source = source
        source.activate()
    }

    deinit {
        // The native worker retains the bridge until HEV exits. Shutdown must
        // never close a descriptor still being used by that worker.
        source?.cancel()
        if !closed { Darwin.close(workerDescriptor) }
        #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
        if let ingress { fv_packet_mailbox_destroy(ingress) }
        if let egress { fv_packet_mailbox_destroy(egress) }
        #endif
    }

    #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
    /// Only call while this bridge owns the single native tunnel worker.
    func runSharedPacketWorker(_ config: String) -> Int32? {
        guard let ingress, let egress else { return nil }
        return config.withCString { pointer in
            pointer.withMemoryRebound(to: UInt8.self, capacity: config.utf8.count) {
                fv_tunnel_main_from_str_with_mailboxes($0, UInt32(config.utf8.count), workerDescriptor, ingress, egress)
            }
        }
    }
    #endif

    /// Call only after the previous HEV worker has exited.
    func start() {
        queue.sync {
            guard !closed else { return }
            clearPendingFrames()
            generation += 1
            active = true
            if !resetPacketStorage() { fail(); return }
            readFromFlow()
        }
    }

    private func resetPacketStorage() -> Bool {
        #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
        if let ingress, let egress {
            return fv_packet_mailbox_clear(ingress) == 0 && fv_packet_mailbox_clear(egress) == 0
        }
        #endif
        drain(bridgeDescriptor)
        drain(workerDescriptor)
        return true
    }

    func pause() {
        queue.sync {
            active = false
            generation += 1
            clearPendingFrames()
        }
    }

    /// Call only after HEV has exited. Repeated shutdown is harmless.
    func shutdown() {
        queue.sync {
            guard !closed else { return }
            active = false
            closed = true
            generation += 1
            clearPendingFrames()
            source?.cancel()
            source = nil
            Darwin.close(workerDescriptor)
        }
    }

    private func readFromFlow() {
        guard active, !closed, !readPending, pendingFrames.isEmpty else { return }
        readPending = true
        let readGeneration = generation
        flow.readPackets { [weak self] packets, protocols in
            guard let self else { return }
            self.queue.async {
                self.readPending = false
                guard self.active, !self.closed else { return }
                if self.generation == readGeneration {
                    guard packets.count == protocols.count,
                          packets.count <= Self.maxPendingPackets else { self.fail(); return }
                    for (packet, proto) in zip(packets, protocols) {
                        guard let frame = Self.encode(packet, family: proto.int32Value, mtu: self.mtu) else { continue }
                        guard self.pendingBytes + frame.count <= Self.maxPendingBytes else { self.fail(); return }
                        self.pendingFrames.append(frame)
                        self.pendingBytes += frame.count
                    }
                    self.peakPendingBytes = max(self.peakPendingBytes, self.pendingBytes)
                }
                self.flushPendingFrames()
            }
        }
    }

    private func flushPendingFrames() {
        guard active, !closed else { return }
        // Yield between large batches so stop and downlink cannot be starved.
        for _ in 0..<256 {
            guard pendingIndex < pendingFrames.count else {
                clearPendingFrames()
                readFromFlow()
                return
            }
            let frame = pendingFrames[pendingIndex]
            let written = frame.withUnsafeBytes { bytes in
                #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
                if let ingress { return fv_packet_mailbox_send(ingress, bytes.baseAddress, bytes.count) }
                #endif
                return send(bridgeDescriptor, bytes.baseAddress, bytes.count, 0)
            }
            if written < 0 {
                if errno == EINTR { continue }
                guard errno == EAGAIN || errno == ENOBUFS else { fail(); return }
                backpressureWaits += 1
                // AF_UNIX datagram write readiness may stay signalled while the
                // peer receive buffer is full. A bounded retry avoids spinning.
                scheduleFlush(after: .milliseconds(1))
                return
            }
            guard written == frame.count else { fail(); return }
            pendingIndex += 1
            pendingBytes -= frame.count
            forwardedToWorker += 1
        }
        scheduleFlush(after: .nanoseconds(0))
    }

    private func scheduleFlush(after delay: DispatchTimeInterval) {
        guard retry == nil else { return }
        let expectedGeneration = generation
        let work = DispatchWorkItem { [weak self] in
            guard let self, self.generation == expectedGeneration else { return }
            self.retry = nil
            self.flushPendingFrames()
        }
        retry = work
        queue.asyncAfter(deadline: .now() + delay, execute: work)
    }

    private func clearPendingFrames() {
        retry?.cancel()
        retry = nil
        pendingFrames.removeAll(keepingCapacity: false)
        pendingIndex = 0
        pendingBytes = 0
    }

    struct Statistics {
        let upPackets: UInt64
        let downPackets: UInt64
        let backpressureWaits: UInt64
        let queuedBytes: Int
        let peakQueuedBytes: Int
        let receiveBufferBytes: Int32
        let ingressNotifications: UInt64?
        let egressNotifications: UInt64?
        let egressUsesDispatch: Bool
        let egressTokenReads: UInt64?
        let egressHandlerCalls: UInt64?
        let egressDrainRearms: UInt64?
    }

    func statistics() -> Statistics {
        queue.sync {
            var receiveBytes: Int32 = 0
            var length = socklen_t(MemoryLayout.size(ofValue: receiveBytes))
            if !closed { _ = getsockopt(workerDescriptor, SOL_SOCKET, SO_RCVBUF, &receiveBytes, &length) }
            #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
            return Statistics(upPackets: forwardedToWorker, downPackets: forwardedToFlow,
                              backpressureWaits: backpressureWaits, queuedBytes: pendingBytes,
                              peakQueuedBytes: peakPendingBytes, receiveBufferBytes: receiveBytes,
                              ingressNotifications: ingress.map(fv_packet_mailbox_notifies),
                              egressNotifications: egress.map(fv_packet_mailbox_notifies),
                              egressUsesDispatch: egressSignal != nil,
                              egressTokenReads: egress.map(fv_packet_mailbox_token_reads),
                              egressHandlerCalls: egress.map { _ in egressHandlerCalls },
                              egressDrainRearms: egress.map { _ in egressDrainRearms })
            #else
            return Statistics(upPackets: forwardedToWorker, downPackets: forwardedToFlow,
                              backpressureWaits: backpressureWaits, queuedBytes: pendingBytes,
                              peakQueuedBytes: peakPendingBytes, receiveBufferBytes: receiveBytes,
                              ingressNotifications: nil, egressNotifications: nil, egressUsesDispatch: false,
                              egressTokenReads: nil, egressHandlerCalls: nil, egressDrainRearms: nil)
            #endif
        }
    }

    private func receiveFromWorker() {
        guard !closed else { return }
        #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
        if egress != nil { egressHandlerCalls += 1 }
        var exhaustedBudget = true
        #endif
        var packets: [Data] = []
        var protocols: [NSNumber] = []
        withUnsafeTemporaryAllocation(byteCount: mtu + 5, alignment: MemoryLayout<UInt32>.alignment) { buffer in
            for _ in 0..<receiveBatchLimit {
                let count = receiveFrame(in: buffer)
                if count < 0 {
                    #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
                    exhaustedBudget = false
                    #endif
                    if errno != EAGAIN && errno != EINTR { fail() }
                    break
                }
                let frame = UnsafeRawBufferPointer(start: buffer.baseAddress, count: count)
                guard active, let packet = Self.decode(frame, mtu: mtu) else { continue }
                packets.append(packet.data)
                protocols.append(NSNumber(value: packet.family))
            }
        }
        if active && !packets.isEmpty {
            if flow.writePackets(packets, withProtocols: protocols) {
                forwardedToFlow += UInt64(packets.count)
            } else { fail() }
        }
        #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
        // A user-data source is no longer signalled just because frames
        // remain queued. Schedule a new turn when this one used its budget.
        if exhaustedBudget, let egressSignal {
            egressDrainRearms += 1
            egressSignal.source.add(data: 1)
        }
        #endif
    }

    #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX_TESTING
    func stageEgressFramesForTest(_ frames: [Data], drainBudget: Int) -> Bool {
        queue.sync {
            guard !closed, let egress, (1...256).contains(drainBudget) else { return false }
            receiveBatchLimit = drainBudget
            return frames.allSatisfy { frame in
                frame.withUnsafeBytes { fv_packet_mailbox_send(egress, $0.baseAddress, $0.count) == $0.count }
            }
        }
    }
    #endif

    private func receiveFrame(in buffer: UnsafeMutableRawBufferPointer) -> Int {
        #if FLUTTER_VLESS_MACOS_PACKET_MAILBOX
        if let egress { return fv_packet_mailbox_receive(egress, buffer.baseAddress, buffer.count) }
        #endif
        return recv(bridgeDescriptor, buffer.baseAddress, buffer.count, 0)
    }

    private func fail() {
        guard active else { return }
        active = false
        generation += 1
        clearPendingFrames()
        failure()
    }

    private func drain(_ fd: Int32) {
        var buffer = [UInt8](repeating: 0, count: mtu + 5)
        while recv(fd, &buffer, buffer.count, 0) >= 0 {}
    }

    static func encode(_ packet: Data, family: Int32, mtu: Int) -> Data? {
        guard valid(packet, family: family, mtu: mtu) else { return nil }
        var header = UInt32(family).bigEndian
        var frame = withUnsafeBytes(of: &header) { Data($0) }
        frame.append(packet)
        return frame
    }

    static func decode(_ frame: Data, mtu: Int) -> (data: Data, family: Int32)? {
        frame.withUnsafeBytes { decode($0, mtu: mtu) }
    }

    private static func decode(_ frame: UnsafeRawBufferPointer, mtu: Int) -> (data: Data, family: Int32)? {
        guard frame.count >= 5, frame.count <= mtu + 4 else { return nil }
        let family = Int32(bitPattern: UInt32(bigEndian: frame.loadUnaligned(as: UInt32.self)))
        let length = frame.count - 4
        guard valid(header: frame[4], length: length, family: family, mtu: mtu) else { return nil }
        // NetworkExtension may retain a packet after the next recv reuses this buffer.
        let payload = Data(bytes: frame.baseAddress!.advanced(by: 4), count: length)
        return (payload, family)
    }

    private static func valid(_ packet: Data, family: Int32, mtu: Int) -> Bool {
        guard let header = packet.first else { return false }
        return valid(header: header, length: packet.count, family: family, mtu: mtu)
    }

    private static func valid(header: UInt8, length: Int, family: Int32, mtu: Int) -> Bool {
        guard length <= mtu else { return false }
        switch family {
        case AF_INET: return length >= 20 && header >> 4 == 4
        case AF_INET6: return length >= 40 && header >> 4 == 6
        default: return false
        }
    }
}
