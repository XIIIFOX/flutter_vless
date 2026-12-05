#if FLUTTER_VLESS_IOS_RESOURCE_DIAGNOSTICS
import Darwin
import Foundation
import Tun2SocksKit

/// Stores two hours of numeric samples from this extension for USB retrieval.
/// The watchdog queue owns the file and is the only writer.
final class IOSProviderResourceRecorder {
    static let filename = "fv-ios-provider-resources-v1.csv"
    private static let header = "uptime_ns,pid,cpu_us,footprint_bytes,generation,ready,hev_running,up_packets,up_bytes,down_packets,down_bytes\n"
    private static let maxRows = 1_441
    private let file: FileHandle
    private var rows = 0

    init(directory: URL) throws {
        let path = directory.appendingPathComponent(Self.filename)
        try Data(Self.header.utf8).write(to: path, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
        file = try FileHandle(forWritingTo: path)
        try file.seekToEnd()
    }

    deinit { try? file.close() }

    func append(generation: UInt64, ready: Bool, hevRunning: Bool, stats: Socks5Tunnel.Stats) {
        guard rows < Self.maxRows else { return }
        let uptime = DispatchTime.now().uptimeNanoseconds
        var usage = rusage()
        guard getrusage(RUSAGE_SELF, &usage) == 0 else { return }
        let user = Int64(usage.ru_utime.tv_sec) * 1_000_000 + Int64(usage.ru_utime.tv_usec)
        let system = Int64(usage.ru_stime.tv_sec) * 1_000_000 + Int64(usage.ru_stime.tv_usec)

        var memory = task_vm_info_data_t()
        let capacity = MemoryLayout<task_vm_info_data_t>.size / MemoryLayout<integer_t>.size
        var count = mach_msg_type_number_t(capacity)
        let result = withUnsafeMutablePointer(to: &memory) { pointer in
            pointer.withMemoryRebound(to: integer_t.self, capacity: capacity) {
                task_info(mach_task_self_, task_flavor_t(TASK_VM_INFO), $0, &count)
            }
        }
        guard result == KERN_SUCCESS else { return }

        let line = "\(uptime),\(getpid()),\(user + system),\(memory.phys_footprint),\(generation),\(ready ? 1 : 0),\(hevRunning ? 1 : 0),\(stats.up.packets),\(stats.up.bytes),\(stats.down.packets),\(stats.down.bytes)\n"
        do {
            try file.write(contentsOf: Data(line.utf8))
            rows += 1
        } catch { }
    }
}
#endif
