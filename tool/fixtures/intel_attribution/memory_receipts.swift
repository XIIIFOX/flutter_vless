// Offline control for the published hour. Run each mode as a fresh process.
// swiftc -O memory_receipts.swift -o receipts
// ./receipts vision-normal/native-tcp-utun.log both pooled
import Foundation
import Darwin

struct Receipt {
    let name: String
    let values: [String: Any]
}

struct Sample: Encodable {
    let window: Int
    let drained: Bool
    let rss: UInt64
    let in_use: UInt64
    let reserved: UInt64
    let blocks: UInt32

    init(_ window: Int, drained: Bool = false) {
        self.window = window
        self.drained = drained
        var info = mach_task_basic_info()
        var count = mach_msg_type_number_t(MemoryLayout.size(ofValue: info) / MemoryLayout<integer_t>.size)
        let result = withUnsafeMutablePointer(to: &info) {
            $0.withMemoryRebound(to: integer_t.self, capacity: Int(count)) {
                task_info(mach_task_self_, task_flavor_t(MACH_TASK_BASIC_INFO), $0, &count)
            }
        }
        precondition(result == KERN_SUCCESS)
        var zones = malloc_statistics_t()
        malloc_zone_statistics(nil, &zones)
        rss = info.resident_size
        in_use = UInt64(zones.size_in_use)
        reserved = UInt64(zones.size_allocated)
        blocks = zones.blocks_in_use
    }
}

// Decode before measuring. Recreate native Swift values instead of reusing
// Foundation's boxed NSNumbers when the producer converts each row to JSON.
func load(_ file: String) throws -> [Receipt] {
    var receipts: [Receipt] = []
    let lines = try String(contentsOfFile: file, encoding: .utf8).split(separator: "\n")
    for line in lines where line.hasPrefix("FV_ADAPTER_CPU=") || line.hasPrefix("MACOS_HEV_PERF=") {
        try autoreleasepool {
            let pair = line.split(separator: "=", maxSplits: 1)
            let json = try JSONSerialization.jsonObject(with: Data(pair[1].utf8)) as! [String: Any]
            guard json["phase"] as? String == "first_connection" else { return }
            let name = String(pair[0])
            let index = 1 + receipts.count / 2
            if receipts.count.isMultiple(of: 2) {
                precondition(name == "FV_ADAPTER_CPU" && json["window"] as? Int == index)
            } else {
                precondition(name == "MACOS_HEV_PERF" && json["verified_bytes"] as? Int == 26214400)
            }
            var values: [String: Any] = ["phase": "first_connection"]
            for (key, value) in json where key != "phase" {
                let number = value as! NSNumber
                if key.hasSuffix("_s") || key.hasSuffix("_ms") || key.hasSuffix("_percent") {
                    values[key] = number.doubleValue
                } else {
                    values[key] = number.intValue
                }
            }
            receipts.append(Receipt(name: name, values: values))
        }
    }
    precondition(receipts.count == 1440)
    return receipts
}

@inline(never) func emit(_ receipt: Receipt) throws {
    let json = try JSONSerialization.data(withJSONObject: receipt.values, options: [.sortedKeys])
    print("\(receipt.name)=\(String(decoding: json, as: UTF8.self))")
}

let args = CommandLine.arguments
precondition(args.count == 4 && ["both", "perf", "adapter", "runtime"].contains(args[2]) &&
             ["pooled", "unpooled"].contains(args[3]), "Expected LOG both|perf|adapter|runtime pooled|unpooled")
let receipts = try autoreleasepool { try load(args[1]) }
// Optional separate control. Read the original Go receipts once before sampling,
// then retain exactly one decoded dictionary per minute as the fixture does.
let minuteData: [Data] = try autoreleasepool {
    guard args[2] == "runtime" else { return [] }
    let url = URL(fileURLWithPath: args[1]).deletingPathExtension().appendingPathExtension("json")
    let document = try JSONSerialization.jsonObject(with: Data(contentsOf: url)) as! [String: Any]
    let first = (document["phases"] as! [[String: Any]])[0]
    let minutes = first["go_runtime_windows"] as! [[String: Any]]
    precondition(minutes.count == 60)
    return try minutes.map { item in
        var row = item
        row.removeValue(forKey: "elapsed_s")
        return try JSONSerialization.data(withJSONObject: row)
    }
}
var periodicRuntimeMetrics: [[String: Any]] = []
let output = dup(STDOUT_FILENO)
let sink = open("/dev/null", O_WRONLY)
precondition(output >= 0 && sink >= 0 && dup2(sink, STDOUT_FILENO) >= 0)
close(sink)

func report(_ i: Int) throws {
    if args[2] != "perf" { try emit(receipts[2*i]) }
    if args[2] != "adapter" { try emit(receipts[2*i+1]) }
    if !minuteData.isEmpty && i % 12 == 11 {
        var metrics = try JSONSerialization.jsonObject(with: minuteData[i / 12]) as! [String: Any]
        metrics["elapsed_s"] = Double(i + 1) * 5
        periodicRuntimeMetrics.append(metrics)
    }
}
try autoreleasepool { try report(0) } // Prime Foundation and stdout.
var samples: [Sample] = []
samples.reserveCapacity(6)
try autoreleasepool {
    samples.append(Sample(0))
    for i in 0..<720 {
        if args[3] == "pooled" {
            try autoreleasepool { try report(i) }
        } else {
            try report(i)
        }
        if (i + 1).isMultiple(of: 180) { samples.append(Sample(i + 1)) }
    }
}
samples.append(Sample(720, drained: true))
fflush(stdout)
precondition(dup2(output, STDOUT_FILENO) >= 0)
close(output)
precondition(periodicRuntimeMetrics.count == minuteData.count)
print(String(decoding: try JSONEncoder().encode(samples), as: UTF8.self))
