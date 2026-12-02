import Foundation
import NetworkExtension
import Darwin

protocol TunnelPacketFlow: AnyObject {
    func readPackets(completionHandler: @escaping @Sendable ([Data], [NSNumber]) -> Void)
    func writePackets(_ packets: [Data], withProtocols protocols: [NSNumber]) -> Bool
}

extension NEPacketTunnelFlow: TunnelPacketFlow {}

/// Adapt Apple's public packet API to HEV's Darwin datagram framing. Both
/// socketpair descriptors belong to this bridge; no private KVC or fd scanning.
/// Keep one bridge across worker recovery so only one packetFlow read is pending.
final class TunnelPacketBridge: @unchecked Sendable {
    let workerDescriptor: Int32
    private let bridgeDescriptor: Int32
    private let flow: TunnelPacketFlow
    private let mtu: Int
    private let failure: () -> Void
    private var receiveBuffer: [UInt8]
    private let queue = DispatchQueue(label: "dev.tfox.flutter-vless.packet-bridge", qos: .userInitiated)
    private var source: DispatchSourceRead?
    private var active = false
    private var closed = false
    private var readPending = false
    private var generation = 0
    private struct PendingPacket {
        let data: Data
        let family: Int32
        var framedSize: Int { data.count + MemoryLayout<UInt32>.size }
    }

    private var pendingFrames: [PendingPacket] = []
    private var pendingIndex = 0
    private var pendingBytes = 0
    private var retry: DispatchWorkItem?
    private var forwardedToWorker: UInt64 = 0
    private var forwardedToFlow: UInt64 = 0
    private var backpressureWaits: UInt64 = 0
    private var peakPendingBytes = 0
    private static let maxPendingBytes = 4 * 1024 * 1024
    private static let maxPendingPackets = 4096
    private static let ipv4Protocol = NSNumber(value: AF_INET)
    private static let ipv6Protocol = NSNumber(value: AF_INET6)

    init(flow: TunnelPacketFlow, mtu: Int, failure: @escaping () -> Void) throws {
        self.flow = flow
        self.mtu = mtu
        self.failure = failure
        self.receiveBuffer = [UInt8](repeating: 0, count: mtu + 5)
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
        let source = DispatchSource.makeReadSource(fileDescriptor: bridgeDescriptor, queue: queue)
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
    }

    /// Call only after the previous HEV worker has exited.
    func start() {
        queue.sync {
            guard !closed else { return }
            clearPendingFrames()
            drain(bridgeDescriptor)
            drain(workerDescriptor)
            generation += 1
            active = true
            readFromFlow()
        }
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
                        let family = proto.int32Value
                        guard Self.valid(packet, family: family, mtu: self.mtu) else { continue }
                        let frame = PendingPacket(data: packet, family: family)
                        guard self.pendingBytes + frame.framedSize <= Self.maxPendingBytes else { self.fail(); return }
                        self.pendingFrames.append(frame)
                        self.pendingBytes += frame.framedSize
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
            let written = sendToWorker(frame)
            if written < 0 {
                if errno == EINTR { continue }
                guard errno == EAGAIN || errno == ENOBUFS else { fail(); return }
                backpressureWaits += 1
                // AF_UNIX datagram write readiness may stay signalled while the
                // peer receive buffer is full. A bounded retry avoids spinning.
                scheduleFlush(after: .milliseconds(1))
                return
            }
            guard written == frame.framedSize else { fail(); return }
            pendingIndex += 1
            pendingBytes -= frame.framedSize
            forwardedToWorker += 1
        }
        scheduleFlush(after: .nanoseconds(0))
    }

    private func sendToWorker(_ packet: PendingPacket) -> Int {
        var family = UInt32(packet.family).bigEndian
        return withUnsafeBytes(of: &family) { header in
            packet.data.withUnsafeBytes { payload in
                withUnsafeTemporaryAllocation(of: iovec.self, capacity: 2) { vectors in
                    vectors[0] = iovec(iov_base: UnsafeMutableRawPointer(mutating: header.baseAddress), iov_len: header.count)
                    vectors[1] = iovec(iov_base: UnsafeMutableRawPointer(mutating: payload.baseAddress), iov_len: payload.count)
                    // A connected datagram socket sends both vectors as one packet.
                    return writev(bridgeDescriptor, vectors.baseAddress, 2)
                }
            }
        }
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
    }

    func statistics() -> Statistics {
        queue.sync {
            var receiveBytes: Int32 = 0
            var length = socklen_t(MemoryLayout.size(ofValue: receiveBytes))
            if !closed { _ = getsockopt(workerDescriptor, SOL_SOCKET, SO_RCVBUF, &receiveBytes, &length) }
            return Statistics(upPackets: forwardedToWorker, downPackets: forwardedToFlow,
                              backpressureWaits: backpressureWaits, queuedBytes: pendingBytes,
                              peakQueuedBytes: peakPendingBytes, receiveBufferBytes: receiveBytes)
        }
    }

    private func receiveFromWorker() {
        guard !closed else { return }
        var packets: [Data] = []
        var protocols: [NSNumber] = []
        for _ in 0..<256 {
            let (count, packet) = receiveBuffer.withUnsafeMutableBytes { buffer in
                let count = recv(bridgeDescriptor, buffer.baseAddress, buffer.count, 0)
                let packet = active && count >= 0
                    ? Self.decode(UnsafeRawBufferPointer(start: buffer.baseAddress, count: count), mtu: mtu)
                    : nil
                return (count, packet)
            }
            if count < 0 {
                if errno != EAGAIN && errno != EINTR { fail() }
                break
            }
            guard let packet else { continue }
            packets.append(packet.data)
            protocols.append(packet.family == AF_INET ? Self.ipv4Protocol : Self.ipv6Protocol)
        }
        if active && !packets.isEmpty {
            if flow.writePackets(packets, withProtocols: protocols) {
                forwardedToFlow += UInt64(packets.count)
            } else { fail() }
        }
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
        let family = UInt32(bigEndian: frame.loadUnaligned(as: UInt32.self))
        let packetSize = frame.count - 4
        guard (family == UInt32(AF_INET) && packetSize >= 20 && frame[4] >> 4 == 4) ||
            (family == UInt32(AF_INET6) && packetSize >= 40 && frame[4] >> 4 == 6) else { return nil }
        // NetworkExtension may retain its batch beyond this read. Copy the
        // payload once and keep the reusable datagram buffer private.
        return (Data(bytes: frame.baseAddress!.advanced(by: 4), count: packetSize), Int32(family))
    }

    private static func valid(_ packet: Data, family: Int32, mtu: Int) -> Bool {
        guard packet.count <= mtu, let first = packet.first else { return false }
        switch family {
        case AF_INET: return packet.count >= 20 && first >> 4 == 4
        case AF_INET6: return packet.count >= 40 && first >> 4 == 6
        default: return false
        }
    }
}
