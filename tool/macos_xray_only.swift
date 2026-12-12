// Hosted control for macos_native_tcp_utun_probe. Only embedded Xray runs here.
import CXRay
import Darwin
import Foundation

private typealias Object = [String: Any]
private let policy = "gogc=100 gomemlimit_bytes=201326592"

private func require(_ condition: Bool) throws {
    guard condition else { throw POSIXError(.EINVAL) }
}

private func client() throws -> Data {
    let env = ProcessInfo.processInfo.environment
    #if arch(x86_64)
    let arch = "X64"
    #else
    let arch = "ARM64"
    #endif
    try require(geteuid() != 0 && env["CI"] == "true" && env["GITHUB_ACTIONS"] == "true"
        && env["GITHUB_EVENT_NAME"] == "workflow_dispatch" && env["GITHUB_JOB"] == "macos-released-default"
        && env["GITHUB_REF"] == "refs/heads/fr/macos-connected-progress-cpu"
        && env["RUNNER_ENVIRONMENT"] == "github-hosted" && env["RUNNER_OS"] == "macOS"
        && env["RUNNER_ARCH"] == arch && CommandLine.arguments.count == 1)
    let raw = try Data(contentsOf: URL(fileURLWithPath: "client.json"))
    guard let doc = try JSONSerialization.jsonObject(with: raw) as? Object,
          Set(doc.keys) == ["log", "routing", "inbounds", "outbounds"],
          let inbound = doc["inbounds"] as? [Object], inbound.count == 1,
          inbound[0]["listen"] as? String == "127.0.0.1", inbound[0]["protocol"] as? String == "socks",
          let auth = inbound[0]["settings"] as? Object, auth["auth"] as? String == "password",
          let outbound = doc["outbounds"] as? [Object], outbound.count == 2,
          outbound[0]["protocol"] as? String == "blackhole", outbound[1]["protocol"] as? String == "vless",
          Set(outbound[1].keys) == ["tag", "protocol", "settings", "streamSettings"],
          let settings = outbound[1]["settings"] as? Object,
          Set(settings.keys) == ["address", "port", "id", "encryption", "flow"],
          settings["address"] as? String == "127.0.0.1", settings["flow"] as? String == "xtls-rprx-vision",
          let stream = outbound[1]["streamSettings"] as? Object,
          Set(stream.keys) == ["network", "security", "realitySettings"],
          stream["network"] as? String == "raw", stream["security"] as? String == "reality"
    else { throw POSIXError(.EINVAL) }
    return raw
}

private func sample() throws -> Object {
    let now = ProcessInfo.processInfo.systemUptime
    var usage = rusage()
    try require(getrusage(RUSAGE_SELF, &usage) == 0)
    var info = mach_task_basic_info()
    let capacity = MemoryLayout.size(ofValue: info) / MemoryLayout<integer_t>.size
    var count = mach_msg_type_number_t(capacity)
    let status = withUnsafeMutablePointer(to: &info) {
        $0.withMemoryRebound(to: integer_t.self, capacity: capacity) {
            task_info(mach_task_self_, task_flavor_t(MACH_TASK_BASIC_INFO), $0, &count)
        }
    }
    try require(status == KERN_SUCCESS && XRayGetRuntimeMemoryPolicy() == policy)
    let metrics = try JSONSerialization.jsonObject(with: Data(XRayGetDesktopVPNRuntimeMetrics().utf8))
    func seconds(_ t: timeval) -> Double { Double(t.tv_sec) + Double(t.tv_usec) / 1e6 }
    return ["uptime_s": now, "user_s": seconds(usage.ru_utime), "system_s": seconds(usage.ru_stime),
            "rss_bytes": info.resident_size, "rss_high_water_bytes": usage.ru_maxrss, "go_runtime": metrics]
}

private func emit(_ stage: String, _ row: Object = [:]) throws {
    var message = row
    message["stage"] = stage
    let data = try JSONSerialization.data(withJSONObject: message)
    print("XRAY_ONLY=" + String(decoding: data, as: UTF8.self))
    fflush(stdout)
}

@main
struct XrayOnly {
    static func run(_ raw: Data) throws {
        var error: NSError?
        XRaySetDesktopVPNMemoryLimit()
        try require(XRayGetRuntimeMemoryPolicy() == policy)
        try require(XRaySetAssetLocation(FileManager.default.currentDirectoryPath, &error))
        try require(XRayStartPrivate(raw, nil, &error))
        defer { XRayStop() }
        XRayRefreshDesktopMemoryLimit()
        let queue = DispatchQueue(label: "owned-vision-desktop-memory")
        let timer = DispatchSource.makeTimerSource(queue: queue)
        timer.schedule(deadline: .now() + .seconds(2), repeating: .seconds(2), leeway: .milliseconds(200))
        timer.setEventHandler { XRayRefreshDesktopMemoryLimit() }
        timer.activate()
        defer { timer.cancel(); queue.sync {} }
        try emit("ready", ["version": XRayGetVersion(), "policy": XRayGetRuntimeMemoryPolicy()])
        for _ in 0..<3 {
            try require(readLine() == "sample")
            try emit("sample", try sample())
        }
        try require(readLine() == "stop")
    }

    static func main() throws {
        let config = try client()
        for _ in 0..<2 {
            try require(readLine() == "start")
            try run(config)
            try emit("stopped")
        }
    }
}
