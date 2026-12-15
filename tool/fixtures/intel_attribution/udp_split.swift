// Only the Xray owner changes. Both variants use the exact same loopback
// document and the existing UDP fixture's SOCKS and origin sockets.
private final class UDPXrayOwner {
    static let childArgument = "--fv-udp-xray-owner"
    private let child = Process()
    private let exited = DispatchSemaphore(value: 0)
    private var channel: Int32 = -1
    private var peak: UInt64 = 0
    private var lastCPU: UInt64 = 0
    private var running = false
    let split = ProcessInfo.processInfo.environment["FV_UDP_SPLIT"] == "1"

    static func startCore(_ configuration: Data) throws {
        var error: NSError?
        #if MACOS_HEV_DESKTOP_MEMORY
        if ProcessInfo.processInfo.environment["FV_UDP_DESKTOP"] == "1" {
            XRaySetDesktopVPNMemoryLimit()
        } else { XRaySetMemoryLimit() }
        print("UDP_POLICY=" + XRayGetRuntimeMemoryPolicy())
        #else
        XRaySetMemoryLimit()
        #endif
        guard XRayStartPrivate(configuration, nil, &error) else {
            throw ProbeError("Xray start \(String(describing: error))")
        }
    }

    static func serve(_ args: [String]) throws {
        guard args.count == 2, let parent = Int32(args[1]), parent > 1, parent == getppid(),
              ProcessInfo.processInfo.environment["FV_UDP_SPLIT"] == "1" else {
            throw ProbeError("invalid Xray parent")
        }
        // EOF normally stops the child. Also exit if the test parent is killed
        // while Xray is still starting or shutting down.
        DispatchQueue.global(qos: .utility).async {
            while getppid() == parent { sleep(1) }
            _exit(1)
        }
        guard let line = readLine(), !line.isEmpty else { throw ProbeError("missing Xray settings") }
        try startCore(Data(line.utf8))
        defer { XRayStop() }
        var ready: UInt8 = 1
        guard send(STDIN_FILENO, &ready, 1, 0) == 1 else { throw ProbeError("Xray parent disappeared") }
        _ = readLine() // Only EOF, no control messages during the timed transfer.
    }

    func start(_ configuration: Data) throws {
        if !split {
            try Self.startCore(configuration)
            running = true
            return
        }
        var fds: [Int32] = [-1, -1]
        guard socketpair(AF_UNIX, SOCK_STREAM, 0, &fds) == 0 else { throw POSIXError(.EIO) }
        let input = FileHandle(fileDescriptor: fds[1], closeOnDealloc: true)
        channel = fds[0]
        do {
            var one: Int32 = 1
            var timeout = timeval(tv_sec: 5, tv_usec: 0)
            guard fcntl(channel, F_SETFD, FD_CLOEXEC) == 0,
                  setsockopt(channel, SOL_SOCKET, SO_NOSIGPIPE, &one, socklen_t(MemoryLayout.size(ofValue: one))) == 0,
                  setsockopt(channel, SOL_SOCKET, SO_SNDTIMEO, &timeout, socklen_t(MemoryLayout.size(ofValue: timeout))) == 0
            else { throw ProbeError("Xray control channel") }
            child.executableURL = URL(fileURLWithPath: CommandLine.arguments[0])
            child.arguments = [Self.childArgument, String(getpid())]
            child.standardInput = input
            child.terminationHandler = { [exited] _ in exited.signal() }
            do {
                defer { input.closeFile() }
                try child.run()
            }
            running = true
            var settings = configuration
            settings.append(10)
            try inputToChild(settings)
            var pfd = pollfd(fd: channel, events: Int16(POLLIN), revents: 0)
            var ready: UInt8 = 0
            guard poll(&pfd, 1, 15000) > 0, recv(channel, &ready, 1, MSG_DONTWAIT) == 1,
                  ready == 1 else { throw ProbeError("Xray child failed to start") }
        } catch {
            try? stop()
            throw error
        }
    }

    private func inputToChild(_ data: Data) throws {
        try data.withUnsafeBytes { bytes in
            var sent = 0
            while sent < bytes.count {
                let n = send(channel, bytes.baseAddress!.advanced(by: sent), bytes.count - sent, 0)
                if n < 0 && errno == EINTR { continue }
                guard n > 0 else { throw ProbeError("sending Xray settings") }
                sent += n
            }
        }
    }

    func stop() throws {
        if channel >= 0 {
            _ = shutdown(channel, SHUT_WR)
            close(channel)
            channel = -1
        }
        guard running else { return }
        running = false
        if !split { XRayStop(); return }
        guard exited.wait(timeout: .now()+5) == .success else {
            if child.isRunning { kill(child.processIdentifier, SIGKILL) }
            _ = exited.wait(timeout: .now()+2)
            throw ProbeError("Xray child stop timed out")
        }
        guard child.terminationReason == .exit, child.terminationStatus == 0 else {
            throw ProbeError("Xray child stopped abnormally")
        }
    }

    struct Sample {
        let local: PacketBridgeProbe.ProcessSample
        let xrayCPU: Double
        let xrayRSS, xrayPeak: UInt64
        var uptime: Double { local.uptime }
        var cpuSeconds: Double { local.cpuSeconds + xrayCPU }
        var clientCPU: Double { local.clientCPU }
        var hevCPU: Double { local.hevCPU }
        var rssBytes: UInt64 { local.rssBytes }
    }

    func sample(hev: PacketBridgeProbe.ThreadCPU) throws -> Sample {
        let local = try PacketBridgeProbe.ProcessSample(hev: hev)
        guard split else { return Sample(local: local, xrayCPU: 0, xrayRSS: 0, xrayPeak: 0) }
        var info = rusage_info_v4()
        let status = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: rusage_info_t?.self, capacity: 1) {
                proc_pid_rusage(child.processIdentifier, RUSAGE_INFO_V4, $0)
            }
        }
        // Darwin reports Mach ticks here, including on arm64 where one tick
        // differs from one ns. RUSAGE_SELF in the parent already uses seconds.
        var scale = mach_timebase_info_data_t()
        let ticks = info.ri_user_time + info.ri_system_time
        guard status == 0, child.isRunning, ticks >= lastCPU, info.ri_resident_size > 0,
              mach_timebase_info(&scale) == KERN_SUCCESS, scale.numer > 0, scale.denom > 0 else {
            throw ProbeError("missing Xray child resource sample")
        }
        lastCPU = ticks
        peak = max(peak, info.ri_resident_size)
        let cpu = Double(ticks) * Double(scale.numer) / Double(scale.denom) / 1e9
        return Sample(local: local, xrayCPU: cpu, xrayRSS: info.ri_resident_size, xrayPeak: peak)
    }
}
