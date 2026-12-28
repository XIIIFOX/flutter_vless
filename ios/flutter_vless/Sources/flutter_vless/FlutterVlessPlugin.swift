// Copyright (c) 2024-2026 13FOX Studio / tfox.dev.
// SPDX-License-Identifier: MIT

import Flutter
import UIKit
import NetworkExtension
import Combine
import XRay
#if canImport(flutter_vless_core_compat)
import flutter_vless_core_compat
#endif
import os
import CFNetwork
import Darwin
#if canImport(flutter_vless_privacy)
import flutter_vless_privacy
#endif

private let pluginLog = NativePrivacyLogger(
    subsystem: Bundle.main.bundleIdentifier ?? "flutter_vless.Runner",
    category: "FlutterVlessPlugin"
)

private final class PluginXRayLogger: NSObject, XRayLoggerProtocol {
    private let store = BoundedNativeLogStore()

    func logInput(_ s: String?) {
        if let message = s {
            let event = NativeLogPrivacy.runtimeEvent(message)
            store.append(source: "xray", message: event.text)
            pluginLog.info(event)
        }
    }

    func reset() {
        store.reset()
    }

    func snapshot() -> String {
        store.snapshot()
    }

    func record(source: String, message: NativeDiagnosticMessage) {
        store.append(source: source, message: message.text)
    }
}

private actor ServerDelayRunner {
    private let logger = PluginXRayLogger()

    func measure(config: String, url: String, geoAssetsDirectory: String?) async -> Int64 {
        do {
            guard URL(string: url) != nil else {
                throw NSError(domain: "FlutterVless", code: 1, userInfo: [NSLocalizedDescriptionKey: "Invalid probe URL"])
            }

            let proxyPort = Self.findFreePort()
            let credentials = try LocalProxyCredentials.generate()
            let delayConfig = try Self.buildDelayConfigData(config: config, proxyPort: proxyPort, credentials: credentials)

            try ManagedServiceAssetPolicy.validate(delayConfig, directory: geoAssetsDirectory, geodataCapability: FLVlessCoreGeodataLifetimeCapability(), xdriveCapability: FLVlessCoreXdriveLifetimeCapability())
            XRaySetMemoryLimit()
            try configureXrayAssetLocation(geoAssetsDirectory)
            var startError: NSError?
            let started = XRayStartPrivate(delayConfig, logger, &startError)
            guard started else {
                throw startError ?? NSError(domain: "FlutterVless", code: 2, userInfo: [NSLocalizedDescriptionKey: "Failed to start XRay delay probe"])
            }
            defer {
                XRayStop()
                pluginLog.info("Stopped XRay delay probe")
            }

            pluginLog.info("Started XRay delay probe on HTTP proxy port \(proxyPort, privacy: .public)")
            try await Task.sleep(nanoseconds: 1_000_000_000)
            return try await Self.measureURL(url, proxyPort: proxyPort, credentials: credentials)
        } catch {
            pluginLog.error("Server delay probe failed: \(NativeLogPrivacy.operationError(error).localizedDescription, privacy: .public)")
            return -1
        }
    }

    private static func buildDelayConfigData(config: String, proxyPort: Int, credentials: LocalProxyCredentials) throws -> Data {
        guard let data = config.data(using: .utf8) else {
            throw NSError(domain: "FlutterVless", code: 3, userInfo: [NSLocalizedDescriptionKey: "Invalid XRay config JSON"])
        }

        var json = try LocalProxyAccessPolicy.normalizedConfig(configData: data)

        guard XrayPrivacyConfig.apply(to: &json) else {
            throw NSError(domain: "FlutterVless", code: 13, userInfo: [NSLocalizedDescriptionKey: "Invalid private Xray configuration"])
        }

        try LocalProxyAccessPolicy.applyDelayProbe(to: &json, port: proxyPort, credentials: credentials)
        return try JSONSerialization.data(withJSONObject: json, options: [])
    }

    private static func measureURL(_ url: String, proxyPort: Int,
                                   credentials: LocalProxyCredentials) async throws -> Int64 {
        guard let probeURL = URL(string: url) else { throw URLError(.badURL) }
        return try await LocalHTTPProxyClient(port: proxyPort, credentials: credentials).measure(url: probeURL)
    }

    private static func findFreePort() -> Int {
        let fallbackPort = 10806
        let socketDescriptor = socket(AF_INET, SOCK_STREAM, 0)
        guard socketDescriptor >= 0 else {
            return fallbackPort
        }
        defer { close(socketDescriptor) }

        var reuse: Int32 = 1
        setsockopt(socketDescriptor, SOL_SOCKET, SO_REUSEADDR, &reuse, socklen_t(MemoryLayout<Int32>.size))

        var address = sockaddr_in()
        address.sin_len = UInt8(MemoryLayout<sockaddr_in>.size)
        address.sin_family = sa_family_t(AF_INET)
        address.sin_port = in_port_t(0).bigEndian
        inet_pton(AF_INET, "127.0.0.1", &address.sin_addr)

        let bindResult = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                bind(socketDescriptor, $0, socklen_t(MemoryLayout<sockaddr_in>.size))
            }
        }
        guard bindResult == 0 else {
            return fallbackPort
        }

        var length = socklen_t(MemoryLayout<sockaddr_in>.size)
        let nameResult = withUnsafeMutablePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) {
                getsockname(socketDescriptor, $0, &length)
            }
        }
        guard nameResult == 0 else {
            return fallbackPort
        }

        return Int(UInt16(bigEndian: address.sin_port))
    }
}

// Exact integer B/s from monotonic nanoseconds; saturate instead of overflowing.
private func trafficBytesPerSecond(_ delta: Int64, elapsed: UInt64) -> Int64 {
    guard delta > 0, elapsed > 0 else { return 0 }
    let scaled = UInt64(delta).multipliedFullWidth(by: 1_000_000_000)
    guard scaled.high < elapsed else { return Int64.max }
    let rate = elapsed.dividingFullWidth(scaled).quotient
    return rate > UInt64(Int64.max) ? Int64.max : Int64(rate)
}

private final class ProxyOnlyRunner {
    private let logger = PluginXRayLogger()
    private(set) var isRunning = false
    private(set) var connectedDate: Date?
    private var delayEndpoint: (protocolName: String, host: String, port: Int, credentials: LocalProxyCredentials?)?

    var localProxy: [String: Any]? {
        guard isRunning, let endpoint = delayEndpoint, (1...65535).contains(endpoint.port),
              ["127.0.0.1", "::1", "localhost"].contains(endpoint.host) else { return nil }
        return ["host": endpoint.host, "port": endpoint.port, "protocol": endpoint.protocolName]
    }

    struct Prepared {
        let data: Data
        let changes: [NativePreparationReport.Change]
        fileprivate let endpoint: (protocolName: String, host: String, port: Int, credentials: LocalProxyCredentials?)?
        fileprivate let counterTag: String?
    }

    fileprivate static func prepare(configData: Data) throws -> Prepared {
        var changes: [NativePreparationReport.Change] = []
        let data = try buildProxyOnlyConfigData(configData: configData, onChange: { changes.append($0) })
        let endpoint = try findDelayEndpoint(data)
        var counterTag: String?
        if let endpoint, let json = try? LocalProxyAccessPolicy.normalizedConfig(configData: data),
           let inputs = json["inbounds"] as? [[String: Any]] {
            let selected = inputs.filter { ($0["protocol"] as? String) == endpoint.protocolName && ($0["port"] as? Int) == endpoint.port }
            if selected.count == 1, let tag = selected[0]["tag"] as? String, !tag.isEmpty,
               !tag.utf8.contains(10), !tag.utf8.contains(13),
               inputs.filter({ ($0["tag"] as? String)?.utf8.elementsEqual(tag.utf8) == true }).count == 1 {
                counterTag = tag
            }
        }
        return Prepared(data: data, changes: changes, endpoint: endpoint, counterTag: counterTag)
    }

    // Direct callers share the host admission order: finalize and check before
    // releasing any current app-process runtime. Legacy runtimes retain their
    // existing behavior when the optional preflight ABI is unavailable.
    func start(configData: Data, geoAssetsDirectory: String?) throws {
        guard !isRunning else { throw CorePreflightError.activeProxySession }
        let prepared = try Self.prepare(configData: configData)
        if FLVlessHasCorePreflight() {
            try configureXrayAssetLocation(geoAssetsDirectory)
            try CorePreflightPolicy.validate(prepared.data, check: FLVlessCheckCorePrivate)
        }
        try start(prepared: prepared, geoAssetsDirectory: geoAssetsDirectory)
    }

    func start(prepared: Prepared, geoAssetsDirectory: String?) throws {
        let preparedConfig = prepared.data
        try ManagedServiceAssetPolicy.validate(prepared.data, directory: geoAssetsDirectory, geodataCapability: FLVlessCoreGeodataLifetimeCapability(), xdriveCapability: FLVlessCoreXdriveLifetimeCapability())
        let endpoint = prepared.endpoint
        if isRunning {
            stop()
        }

        clearProxyCounterSession()
        logger.reset()
        do {
            XRaySetMemoryLimit()
            try configureXrayAssetLocation(geoAssetsDirectory)
            var startError: NSError?
            let started = XRayStartPrivate(preparedConfig, logger, &startError)
            guard started else {
                throw startError ?? NSError(domain: "FlutterVless", code: 10, userInfo: [NSLocalizedDescriptionKey: "Failed to start XRay proxy-only mode"])
            }

            adoptProxyCounterTag(prepared.counterTag)
            isRunning = true
            delayEndpoint = endpoint
            connectedDate = Date()
            pluginLog.info("Started XRay proxy-only mode configBytes=\(preparedConfig.count, privacy: .public)")
        } catch {
            logger.record(source: "runtime", message: "Proxy-only start failed: \(NativeLogPrivacy.operationError(error).localizedDescription)")
            throw NativeLogPrivacy.operationError(error)
        }
    }

    func stop() {
        clearProxyCounterSession()
        guard isRunning else {
            return
        }
        XRayStop()
        isRunning = false
        delayEndpoint = nil
        connectedDate = nil
        pluginLog.info("Stopped XRay proxy-only mode")
    }

    func measureConnectedDelay(url: String) async -> Int64 {
        guard isRunning, let endpoint = delayEndpoint, let url = URL(string: url) else { return -1 }
        if endpoint.protocolName == "http" {
            return (try? await LocalHTTPProxyClient(port: endpoint.port, credentials: endpoint.credentials).measure(url: url)) ?? -1
        }
        return await withCheckedContinuation { continuation in
            LocalProxyDelayClient.measure(url: url, port: endpoint.port, credentials: endpoint.credentials) {
                continuation.resume(returning: $0)
            }
        }
    }

    private static func findDelayEndpoint(_ data: Data) throws -> (protocolName: String, host: String, port: Int, credentials: LocalProxyCredentials?)? {
        let json = try LocalProxyAccessPolicy.normalizedConfig(configData: data)
        for inbound in json["inbounds"] as? [[String: Any]] ?? [] {
            guard let proto = inbound["protocol"] as? String, ["socks", "http"].contains(proto),
                  let port = inbound["port"] as? Int else { continue }
            let settings = inbound["settings"] as? [String: Any] ?? [:]
            let accounts = settings["accounts"] as? [[String: Any]] ?? settings["users"] as? [[String: Any]] ?? []
            let auth = settings["auth"] as? String ?? "noauth"
            guard proto == "http" || ["noauth", "password"].contains(auth) else {
                throw LocalProxyAccessError.invalidCredentials
            }
            var credentials: LocalProxyCredentials?
            if proto == "http" && !accounts.isEmpty || proto == "socks" && auth == "password" {
                guard let account = accounts.first, let user = account["user"] as? String,
                      let pass = account["pass"] as? String else { throw LocalProxyAccessError.invalidCredentials }
                credentials = try LocalProxyCredentials(username: user, password: pass)
            }
            let listen = inbound["listen"] as? String ?? "127.0.0.1"
            let host = listen == "0.0.0.0" ? "127.0.0.1" : (listen == "::" ? "::1" : listen)
            return (proto, host, port, credentials)
        }
        return nil
    }

    private(set) var totalUpload: Int64 = 0
    private(set) var totalDownload: Int64 = 0
    private(set) var uploadSpeed: Int64 = 0
    private(set) var downloadSpeed: Int64 = 0
    private var activeCounterTag: String?
    private var previousUpload: Int64?
    private var previousDownload: Int64?
    private var previousCounterTime: UInt64?
    private var counterClock: () -> UInt64 = { DispatchTime.now().uptimeNanoseconds }
    private let proxyCounterLock = NSLock()

    private func clearProxyCounterSession() {
        proxyCounterLock.lock(); defer { proxyCounterLock.unlock() }
        activeCounterTag = nil
        resetProxyCounters()
    }

    private func adoptProxyCounterTag(_ tag: String?) {
        proxyCounterLock.lock(); defer { proxyCounterLock.unlock() }
        activeCounterTag = tag
        resetProxyCounters()
    }

    private func resetProxyCounters() {
        totalUpload = 0; totalDownload = 0
        uploadSpeed = 0; downloadSpeed = 0
        previousUpload = nil; previousDownload = nil
        previousCounterTime = nil
    }

    private static func counterValue(_ raw: String, name: String) -> Int64? {
        let prefix = Array((name + ">>>").utf8)
        var seen = false, invalid = false
        var value: Int64?
        for line in raw.utf8.split(separator: 10, omittingEmptySubsequences: false) where line.starts(with: prefix) {
            if seen { invalid = true }
            seen = true
            let digits = line.dropFirst(prefix.count)
            if !digits.isEmpty, digits.allSatisfy({ (48...57).contains($0) }),
               let parsed = Int64(String(decoding: digits, as: UTF8.self)) {
                value = parsed
            } else { invalid = true }
        }
        return seen && !invalid ? value : nil
    }

    func queryTrafficStats() -> (upload: Int64, download: Int64, uploadSpeed: Int64, downloadSpeed: Int64) {
        proxyCounterLock.lock(); defer { proxyCounterLock.unlock() }
        guard let tag = activeCounterTag else {
            resetProxyCounters()
            return (0, 0, 0, 0)
        }
        let raw = XRayQueryStats("")
        let up = Self.counterValue(raw, name: "inbound>>>\(tag)>>>traffic>>>uplink")
        let down = Self.counterValue(raw, name: "inbound>>>\(tag)>>>traffic>>>downlink")
        let now = counterClock()
        let elapsed = previousCounterTime.map { now > $0 ? now - $0 : 0 } ?? 0
        if let up {
            uploadSpeed = previousUpload.map { up >= $0 ? trafficBytesPerSecond(up - $0, elapsed: elapsed) : 0 } ?? 0
            totalUpload = up
        } else { totalUpload = 0; uploadSpeed = 0 }
        if let down {
            downloadSpeed = previousDownload.map { down >= $0 ? trafficBytesPerSecond(down - $0, elapsed: elapsed) : 0 } ?? 0
            totalDownload = down
        } else { totalDownload = 0; downloadSpeed = 0 }
        previousUpload = up; previousDownload = down
        previousCounterTime = now
        return (totalUpload, totalDownload, uploadSpeed, downloadSpeed)
    }
    func debugSnapshot() -> String {
        logger.snapshot()
    }

    func clearDiagnostics() {
        logger.reset()
    }

    fileprivate static func buildProxyOnlyConfigData(configData: Data, onChange: ((NativePreparationReport.Change) -> Void)? = nil) throws -> Data {
        var json = try LocalProxyAccessPolicy.normalizedConfig(configData: configData)

        guard XrayPrivacyConfig.apply(to: &json, onLoggingChange: { onChange?(.privateLoggingApplied) }) else {
            throw NSError(domain: "FlutterVless", code: 13, userInfo: [NSLocalizedDescriptionKey: "Invalid private Xray configuration"])
        }

        if json["inbounds"] as? [[String: Any]] == nil {
            onChange?(.privateListenerAdded)
            json["inbounds"] = [
                [
                    "tag": "socks",
                    "listen": "127.0.0.1",
                    "port": 10807,
                    "protocol": "socks",
                    "settings": ["auth": "noauth", "udp": true]
                ]
            ]
        }

        let prepared = try JSONSerialization.data(withJSONObject: json, options: [])
        _ = try findDelayEndpoint(prepared)
        return prepared
    }
}

public class FlutterVlessPlugin: NSObject, FlutterPlugin, FlutterStreamHandler {
    private var nativeOptions = try! VlessNativeOptions()
    private var controlGroup: String?
    private var controlProvider: String?
    private var controlCenterAvailable: Bool {
        if #available(iOS 18, *) { return true }; return false
    }
    private var controlsConfigured: Bool { Bundle.main.object(forInfoDictionaryKey: "FlutterVlessControlsConfigured") as? Bool == true }
    private func capabilities() -> [String: Any] {
        var surfaces: [String] = []
        if controlCenterAvailable { surfaces.append("controlCenter") }
        return ["optionsVersion": 1, "supportedModes": ["vpn", "localProxy"],
            "quickAccessSurfaces": surfaces, "requestAddQuickTile": false,
            "controlCenterExtensionConfigured": controlsConfigured, "customReconnectBackoff": true,
            "onDemand": true, "alwaysOn": false, "alwaysOnEnabled": false, "lockdownEnabled": false, "killSwitch": true, "certificateAssetsDirectory": true,
            "balancerSelections": FLVlessHasCoreBalancerDiagnostics()]
    }


    private var packetTunnelManager: PacketTunnelManager? = nil
    private let serverDelayRunner = ServerDelayRunner()
    private let proxyOnlyRunner = ProxyOnlyRunner()
    private let commands = NativeOperationQueue()

    private var timer: Timer?
    private var readinessTimer: Timer?
    private var readinessPollingOwner: (manager: PacketTunnelManager, connectedDate: Date?, generation: UInt64)?
    private var eventSink: FlutterEventSink?
    private var totalUpload: Int = 0
    private var totalDownload: Int = 0
    private var uploadSpeed: Int = 0
    private var downloadSpeed: Int = 0
    // A provider reply belongs to one timer and one VPN connection only.
    private var trafficPollingGeneration: UInt64 = 0
    private var trafficPollInFlight = false
    private var previousTrafficSampleTime: UInt64?
    private var previousTrafficUpload: Int?
    private var previousTrafficDownload: Int?
    private var trafficClock: () -> UInt64 = { DispatchTime.now().uptimeNanoseconds }
    private var lastTrafficLogDate: Date = .distantPast

    public static func register(with registrar: FlutterPluginRegistrar) {
        let channel = FlutterMethodChannel(name: "flutter_vless", binaryMessenger: registrar.messenger())
        let instance = FlutterVlessPlugin()
        registrar.addMethodCallDelegate(instance, channel: channel)
        let eventChannel = FlutterEventChannel(name: "flutter_vless/status", binaryMessenger: registrar.messenger())
        eventChannel.setStreamHandler(instance)
    }


    public func onListen(withArguments arguments: Any?, eventSink events: @escaping FlutterEventSink) -> FlutterError? {
        pluginLog.info("Status stream attached")
        self.eventSink = events
        emitStatus(duration: currentDurationSeconds(), state: currentRuntimeState(), reason: "stream-attached")
        return nil
    }

    public func onCancel(withArguments arguments: Any?) -> FlutterError? {
        pluginLog.info("Status stream detached")
        self.eventSink = nil
        return nil
    }

    /// Polls traffic counters. Diagnostics are read only on explicit request.
    private func startTimer(reason: String = "unspecified") {
        guard Thread.isMainThread else {
            DispatchQueue.main.async { [weak self] in
                self?.startTimer(reason: reason)
            }
            return
        }

        if self.timer != nil {
            startReadinessPolling()
            emitStatus(duration: currentDurationSeconds(), state: currentRuntimeState(), reason: "timer-already-running:\(reason)")
            return
        }

        pluginLog.info("Starting traffic polling timer reason=\(reason, privacy: .public)")
        self.timer?.invalidate()
        self.trafficPollingGeneration &+= 1
        self.trafficPollInFlight = false
        emitStatus(duration: currentDurationSeconds(), state: currentRuntimeState(), reason: "timer-start:\(reason)")
        let timer = Timer(timeInterval: 1, repeats: true, block: { [weak self] _ in
            guard let self else { return }
            if self.proxyOnlyRunner.isRunning {
                let elapsed = Date().timeIntervalSince(self.proxyOnlyRunner.connectedDate ?? Date())
                let seconds = Int(elapsed)
                let stats = self.proxyOnlyRunner.queryTrafficStats()
                self.totalUpload = Int(stats.upload)
                self.totalDownload = Int(stats.download)
                self.uploadSpeed = Int(stats.uploadSpeed)
                self.downloadSpeed = Int(stats.downloadSpeed)
                self.emitStatus(duration: seconds, state: "CONNECTED", reason: "timer-proxy")
                return
            }

            let state = self.currentRuntimeState()
            if state == "DISCONNECTED" || state == "UNKNOWN" {
                self.stopTimer(reason: "vpn-state-\(state)")
                return
            }

            let elapsed = Date().timeIntervalSince(self.packetTunnelManager?.connectedDate ?? Date())
            let seconds = Int(elapsed)
            self.emitStatus(duration: seconds, state: state, reason: "timer-vpn")
            guard let manager = self.packetTunnelManager,
                  manager.status == .connected || manager.status == .reasserting,
                  !self.trafficPollInFlight else {
                return
            }
            let generation = self.trafficPollingGeneration
            let connectedDate = manager.connectedDate
            self.trafficPollInFlight = true

            Task { @MainActor in
                defer {
                    if self.trafficPollingGeneration == generation {
                        self.trafficPollInFlight = false
                    }
                }
                guard self.isCurrentTrafficPoll(manager, connectedDate: connectedDate, generation: generation) else { return }
                do{
                    await manager.refreshForwardingState {
                        self.isCurrentTrafficPoll(manager, connectedDate: connectedDate, generation: generation)
                    }
                    guard self.isCurrentTrafficPoll(manager, connectedDate: connectedDate, generation: generation) else { return }
                    self.emitStatus(duration: seconds, state: self.currentRuntimeState(), reason: "provider-readiness")
                    guard self.currentRuntimeState() == "CONNECTED" else { return }
                    let response = try await manager.sendProviderMessage(data: "xray_traffic".data(using: .utf8)!)
                    guard self.isCurrentTrafficPoll(manager, connectedDate: connectedDate, generation: generation) else { return }
                    self.uploadSpeed = 0
                    self.downloadSpeed = 0
                    let previousTime = self.previousTrafficSampleTime
                    let previousUp = self.previousTrafficUpload
                    let previousDown = self.previousTrafficDownload
                    self.previousTrafficSampleTime = nil
                    self.previousTrafficUpload = nil
                    self.previousTrafficDownload = nil
                    if response != nil{
                        let traffic = String(decoding: response!, as: UTF8.self)
                        let parts = traffic.split(separator: ",")
                        if parts.count >= 2, let up = Int(parts[0]), let down = Int(parts[1]), up >= 0, down >= 0 {
                            let now = self.trafficClock()
                            let elapsed = previousTime.map { now > $0 ? now - $0 : 0 } ?? 0
                            self.uploadSpeed = previousUp.map { up >= $0 ? Int(trafficBytesPerSecond(Int64(up - $0), elapsed: elapsed)) : 0 } ?? 0
                            self.downloadSpeed = previousDown.map { down >= $0 ? Int(trafficBytesPerSecond(Int64(down - $0), elapsed: elapsed)) : 0 } ?? 0
                            self.previousTrafficUpload = up
                            self.previousTrafficDownload = down
                            self.previousTrafficSampleTime = now
                            self.totalUpload = up
                            self.totalDownload = down
                            if Date().timeIntervalSince(self.lastTrafficLogDate) >= 5 {
                                self.lastTrafficLogDate = Date()
                                pluginLog.info("Traffic stats up=\(up, privacy: .public) down=\(down, privacy: .public) upSpeed=\(self.uploadSpeed, privacy: .public) downSpeed=\(self.downloadSpeed, privacy: .public)")
                            }
                        }
                    }
                }catch{
                    guard self.isCurrentTrafficPoll(manager, connectedDate: connectedDate, generation: generation) else { return }
                    self.uploadSpeed = 0
                    self.downloadSpeed = 0
                    self.previousTrafficSampleTime = nil
                    self.previousTrafficUpload = nil
                    self.previousTrafficDownload = nil
                    pluginLog.error("Error polling traffic: \(NativeLogPrivacy.operationError(error).localizedDescription, privacy: .public)")
                }
            }
        })
        self.timer = timer
        RunLoop.main.add(timer, forMode: .common)
        startReadinessPolling()
    }

    private func stopTimer(reason: String = "unspecified") {
        guard Thread.isMainThread else {
            DispatchQueue.main.async { [weak self] in
                self?.stopTimer(reason: reason)
            }
            return
        }

        pluginLog.info("Stopping traffic polling timer reason=\(reason, privacy: .public)")
        self.readinessTimer?.invalidate()
        self.readinessTimer = nil
        self.readinessPollingOwner = nil
        self.trafficPollingGeneration &+= 1
        self.trafficPollInFlight = false
        self.timer?.invalidate()
        self.timer = nil
        emitStatus(duration: 0, state: "DISCONNECTED", reason: "timer-stop:\(reason)")
        self.uploadSpeed = 0
        self.downloadSpeed = 0
        self.totalUpload = 0
        self.totalDownload = 0
        self.previousTrafficSampleTime = nil
        self.previousTrafficUpload = nil
        self.previousTrafficDownload = nil
    }

    /// A short readiness-only window; traffic continues at its normal cadence.
    /// The same in-flight lease serializes these replies with regular polling.
    private func startReadinessPolling() {
        guard timer != nil, !proxyOnlyRunner.isRunning,
              let manager = packetTunnelManager, manager.status == .connected,
              currentRuntimeState() != "CONNECTED", readinessTimer == nil else { return }
        let generation = trafficPollingGeneration
        let connectedDate = manager.connectedDate
        if let owner = readinessPollingOwner, owner.manager === manager,
           owner.connectedDate == connectedDate, owner.generation == generation { return }
        readinessPollingOwner = (manager, connectedDate, generation)
        let started = trafficClock()
        let rapid = Timer(timeInterval: 0.1, repeats: true) { [weak self] rapid in
            guard let self else { rapid.invalidate(); return }
            guard self.readinessTimer === rapid else { rapid.invalidate(); return }
            guard manager.status == .connected,
                  self.isCurrentTrafficPoll(manager, connectedDate: connectedDate, generation: generation) else {
                rapid.invalidate()
                self.readinessTimer = nil
                // A replacement owner gets its own bounded window. An old
                // request keeps its lease until its matching defer returns.
                self.startReadinessPolling()
                return
            }
            let now = self.trafficClock()
            guard now >= started, now - started < 5_000_000_000,
                  self.currentRuntimeState() != "CONNECTED" else {
                rapid.invalidate()
                self.readinessTimer = nil
                return
            }
            guard !self.trafficPollInFlight else { return }
            self.trafficPollInFlight = true
            Task { @MainActor in
                defer {
                    if self.trafficPollingGeneration == generation {
                        self.trafficPollInFlight = false
                    }
                }
                guard self.readinessTimer === rapid, manager.status == .connected,
                      self.isCurrentTrafficPoll(manager, connectedDate: connectedDate, generation: generation) else { return }
                await manager.refreshForwardingState {
                    self.readinessTimer === rapid && manager.status == .connected
                        && self.isCurrentTrafficPoll(manager, connectedDate: connectedDate, generation: generation)
                }
                guard self.readinessTimer === rapid, manager.status == .connected,
                      self.isCurrentTrafficPoll(manager, connectedDate: connectedDate, generation: generation) else { return }
                if self.currentRuntimeState() == "CONNECTED" {
                    self.emitStatus(duration: self.currentDurationSeconds(), state: "CONNECTED", reason: "provider-readiness-fast")
                    rapid.invalidate()
                    self.readinessTimer = nil
                }
            }
        }
        readinessTimer = rapid
        RunLoop.main.add(rapid, forMode: .common)
        rapid.fire()
    }

    private func isCurrentTrafficPoll(_ manager: PacketTunnelManager, connectedDate: Date?, generation: UInt64) -> Bool {
        timer != nil && trafficPollingGeneration == generation
            && packetTunnelManager === manager && manager.connectedDate == connectedDate
            && !proxyOnlyRunner.isRunning
            && (manager.status == .connected || manager.status == .reasserting)
    }

    private func currentDurationSeconds() -> Int {
        if proxyOnlyRunner.isRunning {
            return Int(Date().timeIntervalSince(proxyOnlyRunner.connectedDate ?? Date()))
        }
        return Int(Date().timeIntervalSince(packetTunnelManager?.connectedDate ?? Date()))
    }

    private func refreshRuntimePolling(reason: String) {
        if currentRuntimeState() == "DISCONNECTED" {
            stopTimer(reason: reason)
        } else {
            startTimer(reason: reason)
        }
    }

    private func currentRuntimeState() -> String {
        if proxyOnlyRunner.isRunning {
            return "CONNECTED"
        }
        guard let status = packetTunnelManager?.status else {
            return "DISCONNECTED"
        }
        switch status {
        case .invalid, .disconnected:
            return packetTunnelManager?.isRecoveryEnabled == true ? "CONNECTING" : "DISCONNECTED"
        case .connecting, .reasserting:
            return "CONNECTING"
        case .connected:
            return packetTunnelManager?.forwardingReady == true ? "CONNECTED" : "CONNECTING"
        case .disconnecting:
            return packetTunnelManager?.isRecoveryEnabled == true ? "CONNECTING" : "DISCONNECTING"
        @unknown default:
            return "UNKNOWN"
        }
    }

    private func emitStatus(duration: Int, state: String, reason: String) {
        guard Thread.isMainThread else {
            DispatchQueue.main.async { [weak self] in
                self?.emitStatus(duration: duration, state: state, reason: reason)
            }
            return
        }
        let payload = ["\(duration)", "\(uploadSpeed)", "\(downloadSpeed)", "\(totalUpload)", "\(totalDownload)", state]
        if state != "CONNECTED" || Date().timeIntervalSince(lastTrafficLogDate) >= 5 {
            pluginLog.info("Status event reason=\(reason, privacy: .public) payload=\(payload.joined(separator: ","), privacy: .public) vpnStatus=\(self.packetTunnelManager?.status?.rawValue ?? -1, privacy: .public)")
        }
        eventSink?(payload)
    }

    public func handle(_ call: FlutterMethodCall, result: @escaping FlutterResult) {
        pluginLog.info("Method call: \(call.method, privacy: .public)")
        switch call.method {
        case "getCapabilities":
            result(capabilities())
        case "getLocalProxy":
            let snapshot = commands.submit { self.proxyOnlyRunner.localProxy }
            Task { result(try? await snapshot.value) }
        case "clearQuickAccessProfile":
            guard let group = controlGroup, !group.isEmpty else {
                result(FlutterError(code: "NOT_INITIALIZED",
                                    message: "Initialize the plugin before clearing quick access.", details: nil))
                return
            }
            // Revoke immediately, then fence a start already saving its profile.
            // Capture the original group so a later initialization cannot redirect the clear.
            VlessSystemControl.clear(group: group)
            let clearing = commands.submit { VlessSystemControl.clear(group: group) }
            Task {
                do {
                    try await clearing.value
                    result(nil)
                } catch {
                    result(FlutterError(code: "QUICK_ACCESS_CLEAR_FAILED",
                                        message: "Could not clear quick access.", details: nil))
                }
            }
        case "requestAddQuickTile":
            result("unsupported")
        case "getSecurityCapabilities":
            result(["iosKeychainReference": true, "androidProxyDns": false, "certificateAssetsDirectory": true, "vpnRouting": true])
        case "requestPermission":
            requestPermission(result: result)
        case "initializeVless":
            initializeVless(call: call, result: result)
        case "startVless":
            startVless(call: call, result: result)
        case "stopVless":
            stopVless(result: result)
        case "getCoreVersion":
            getCoreVersion(result: result)
        case "getCoreCapabilities":
            result(NativeCoreInspection.capabilities(coreVersion: XRayGetVersion(),
                profileValidation: FLVlessHasCorePreflight(), vpnRouting: FLVlessCoreRoutingCapability(),
                geoDataUpdates: FLVlessCoreGeodataLifetimeCapability(), xdrive: FLVlessCoreXdriveLifetimeCapability(),
                balancerSelections: FLVlessHasCoreBalancerDiagnostics()))
        case "validateProfile":
            validateProfile(call: call, result: result)
        case "getConnectedServerDelay":
            getConnectedServerDelay(call: call, result: result)
        case "getServerDelay":
            getServerDelay(call: call, result: result)
        case "getProviderDebugSnapshot":
            getProviderDebugSnapshot(result: result)
        case "getBalancerSelections":
            getBalancerSelections(result: result)
        default:
            result(FlutterMethodNotImplemented)
        }
    }

    private func stopVless(result: @escaping FlutterResult) {
        pluginLog.info("stopVless requested")
        let operation = commands.submit {
            self.proxyOnlyRunner.stop()
            try await self.packetTunnelManager?.stop(waitForDisconnect: true)
        }
        Task {
            do {
                try await operation.value
                refreshRuntimePolling(reason: "stopVless")
                result(nil)
            } catch {
                result(FlutterError(code: "VPN_STOP_ERROR", message: "Unable to disable VPN recovery. Retry stopping the VPN.", details: nil))
            }
        }
    }

    private func getConnectedServerDelay(call: FlutterMethodCall, result: @escaping FlutterResult){
        guard let arguments = call.arguments as? [String: Any],
              let url = arguments["url"] as? String else{
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Invalid arguments for getConnectedServerDelay.", details: nil))
            return
        }
        Task {
            do {
                if self.proxyOnlyRunner.isRunning {
                    let delay = await self.proxyOnlyRunner.measureConnectedDelay(url: url)
                    result(Int(delay))
                    return
                }
                // Let the worker use its full I/O budget and deliver its reply.
                let delay = try await packetTunnelManager?.sendProviderMessage(
                    data: Data("xray_delay\(url)".utf8),
                    replyTimeout: LocalProxyDelayClient.timeoutSeconds + 1
                ) ?? Data("-1".utf8)
                pluginLog.info("Connected delay response: \(String(decoding: delay, as: UTF8.self), privacy: .public)")
                result(Int(String(decoding: delay, as: UTF8.self)))
            }catch{
                pluginLog.error("Connected delay failed: \(NativeLogPrivacy.operationError(error).localizedDescription, privacy: .public)")
                result(-1)
            }
        }
    }

    /// Test/manual diagnostic hook used by the example app and integration test.
    ///
    /// This is not traffic data for UI counters; it is a structured escape hatch
    /// from the extension sandbox so XHTTP and TCP/Reality can be compared from
    /// the same Xcode session.
    private func configuredDiagnosticsSnapshot(_ snapshot: String) -> String {
        boundedNativeDiagnosticsSnapshot(snapshot,
            maxBytes: min(64 * 1024, nativeOptions.diagnosticsMaxBytes),
            maxLines: nativeOptions.diagnosticsMaxLines)
    }

    private func getProviderDebugSnapshot(result: @escaping FlutterResult) {
        guard nativeOptions.diagnosticsEnabled else { result(""); return }
        Task {
            let proxySnapshot = proxyOnlyRunner.debugSnapshot()
            if !proxySnapshot.isEmpty {
                result(configuredDiagnosticsSnapshot(
                    "--- iOS app-process Xray diagnostics ---\n\(proxySnapshot)"
                ))
                return
            }
            do {
                guard let response = try await packetTunnelManager?.sendProviderMessage(data: NativeLogPrivacy.snapshotCommand.data(using: .utf8)!) else {
                    result(configuredDiagnosticsSnapshot(
                        packetTunnelManager?.sharedProviderDebugSnapshot() ?? ""
                    ))
                    return
                }
                result(configuredDiagnosticsSnapshot(
                    String(decoding: response, as: UTF8.self)
                ))
            } catch {
                pluginLog.error("Provider debug snapshot request failed: \(NativeLogPrivacy.operationError(error).localizedDescription, privacy: .public)")
                let persisted = packetTunnelManager?.sharedProviderDebugSnapshot() ?? ""
                result(configuredDiagnosticsSnapshot(persisted))
            }
        }
    }

    private func getBalancerSelections(result: @escaping FlutterResult) {
        let options = nativeOptions
        guard options.diagnosticsEnabled, options.recordBalancerSelections,
              FLVlessHasCoreBalancerDiagnostics(), let manager = packetTunnelManager else { result(""); return }
        Task {
            let command = Data(PrivateBalancerDiagnostics.snapshotCommand.utf8)
            let response = try? await manager.sendProviderMessage(data: command)
            guard self.packetTunnelManager === manager, self.nativeOptions.diagnosticsEnabled,
                  self.nativeOptions.recordBalancerSelections, let response else { result(""); return }
            result(PrivateBalancerDiagnostics.snapshot(response,
                maxBytes: options.diagnosticsMaxBytes, maxLines: options.diagnosticsMaxLines))
        }
    }

    private func getServerDelay(call: FlutterMethodCall, result: @escaping FlutterResult) {
        guard let arguments = call.arguments as? [String: Any],
              let url = arguments["url"] as? String,
              let config = arguments["config"] as? String else{
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Invalid arguments for getServerDelay.", details: nil))
            return
        }
        let certificateArgument = arguments["certificate_assets_directory"]
        guard certificateArgument == nil || certificateArgument is NSNull || certificateArgument is String else {
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Invalid certificate assets directory.", details: nil)); return
        }
        let effectiveConfig: String
        do {
            effectiveConfig = String(decoding: try XrayCertificatePaths.bind(configData: Data(config.utf8),
                directory: certificateArgument as? String), as: UTF8.self)
        } catch {
            result(FlutterError(code: "CERTIFICATE_ASSETS_ERROR", message: "Unable to prepare certificate file paths.", details: nil)); return
        }
        let operation = commands.submit {
            // The app-process Xray is a singleton; a temporary probe must not
            // replace an intentionally running proxy-only runtime.
            guard !self.proxyOnlyRunner.isRunning else { return Int64(-1) }
            return await self.serverDelayRunner.measure(
                config: effectiveConfig,
                url: url,
                geoAssetsDirectory: arguments["geo_assets_directory"] as? String
            )
        }
        Task { result((try? await operation.value) ?? -1) }
    }

    private func startVless(call: FlutterMethodCall, result: @escaping FlutterResult,
                            tcpPortAvailable: @escaping (Int) -> Bool = LocalProxyAccessPolicy.isTCPPortAvailable,
                            captureEnvironment: () -> XrayEnvironmentSnapshot = XrayEnvironmentSnapshot.capture) {
        guard let arguments = call.arguments as? [String: Any],
              let remark = arguments["remark"] as? String,
              let config = arguments["config"] as? String,
              let configData = config.data(using: .utf8) else {
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Invalid arguments for startVless.", details: ["stage": "prepare"]))
            return
        }
        let proxyOnly = arguments["proxy_only"] as? Bool ?? false
        let mode = arguments["mode"] as? String
        if arguments["mode"] != nil {
            guard let mode, ["vpn", "localProxy"].contains(mode), proxyOnly == (mode != "vpn") else {
                result(FlutterError(code: "UNSUPPORTED_MODE", message: "Unsupported or inconsistent connection mode.", details: nil))
                return
            }
        }
        let vpnRouting: NativeRoutingIntent?
        do {
            vpnRouting = try NativeRoutingIntent.parse(arguments["vpn_routing"])
            if vpnRouting != nil {
                guard !proxyOnly else { throw NativeRoutingSpecError.invalidIntent }
                try NativeRoutingSpec.requireRuntime(FLVlessCoreRoutingCapability())
            }
        } catch NativeRoutingSpecError.unsupportedRuntime {
            result(FlutterError(code: "VPN_ROUTING_UNAVAILABLE", message: NativeRoutingSpecError.unsupportedRuntime.localizedDescription, details: ["stage": "capability"])); return
        } catch {
            result(FlutterError(code: "INVALID_VPN_ROUTING", message: "Invalid VPN routing selection.", details: ["stage": "routing"])); return
        }
        let bypassArgument = arguments["bypass_subnets"]
        let bypassSubnets = bypassArgument as? [String]
        let hasBypassArgument = bypassArgument != nil && !(bypassArgument is NSNull)
        let geoAssetsDirectory = arguments["geo_assets_directory"] as? String
        let certificateArgument = arguments["certificate_assets_directory"]
        guard certificateArgument == nil || certificateArgument is NSNull || certificateArgument is String else {
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Invalid certificate assets directory.", details: ["stage": "certificate-assets"])); return
        }
        let certificateAssetsDirectory = certificateArgument as? String
        guard proxyOnly || !hasBypassArgument || bypassSubnets?.isEmpty == true else {
            result(FlutterError(code: "INCOMPATIBLE_ROUTING",
                message: "iOS VPN requires traffic protection and cannot exclude system routes. Use Xray direct routing rules.", details: nil))
            return
        }
        var changes = Set<NativePreparationReport.Change>()
        var preparationStage = "certificate-assets"
        let effectiveConfigData: Data
        let preparedProxyConfig: ProxyOnlyRunner.Prepared?
        do {
            let environment = captureEnvironment()
            let certificateBound = try XrayCertificatePaths.bind(configData: configData, directory: certificateAssetsDirectory, onBinding: { changes.insert(.certificateRefsBound) })
            preparationStage = "port-environment"
            let listenerBound = try LocalProxyAccessPolicy.bindingPortEnvironment(configData: certificateBound, environmentSnapshot: environment, onBinding: { changes.insert(.portEnvironmentBound) })
            preparationStage = "prepare"
            effectiveConfigData = try XrayAddressEnvironment.bind(configData: listenerBound, environmentSnapshot: environment, onBinding: { changes.insert(.addressEnvironmentBound) })
            preparationStage = "routing"
            try NativeRoutingSpec.validateSource(effectiveConfigData, intent: vpnRouting)
            preparationStage = "prepare"
            if proxyOnly {
                preparedProxyConfig = try ProxyOnlyRunner.prepare(configData: effectiveConfigData)
            } else {
                try LocalProxyAccessPolicy.validateVPN(configData: effectiveConfigData, tcpPortAvailable: tcpPortAvailable, environmentSnapshot: environment)
                preparedProxyConfig = nil
            }
        } catch is NativeRoutingSpecError {
            result(FlutterError(code: "INVALID_VPN_ROUTING", message: "Invalid VPN routing selection.", details: ["stage": "routing"])); return
        } catch is XrayCertificatePaths.Failure {
            result(FlutterError(code: "CERTIFICATE_ASSETS_ERROR", message: "Unable to prepare certificate file paths.", details: ["stage": "certificate-assets"])); return
        } catch LocalProxyAccessError.portEnvironment(let index) {
            result(FlutterError(code: "PORT_ENVIRONMENT_ERROR",
                message: LocalProxyAccessError.portEnvironment(index).localizedDescription,
                details: ["stage": "port-environment", "inboundIndex": index]))
            return
        } catch {
            result(FlutterError(code: "INCOMPATIBLE_LOCAL_PROXY",
                message: "Unable to prepare the local adapter for this configuration.", details: ["stage": preparationStage]))
            return
        }
        let preparationChanges = Array(changes)
        // Initialization may replace the manager while this request waits for
        // preferences. Never apply an older config to that replacement owner.
        let startManager = packetTunnelManager
        let startGroup = controlGroup
        let ownerIsCurrent = { [weak self] in
            guard let self else { return false }
            return self.packetTunnelManager === startManager && self.controlGroup == startGroup
        }
        let operation = commands.submit {
            // Do not replace the app-process singleton or change its asset
            // environment while a proxy-only session is still serving traffic.
            guard ownerIsCurrent() else { throw CancellationError() }
            guard !self.proxyOnlyRunner.isRunning else {
                throw CorePreflightError.activeProxySession
            }
            try ManagedServiceAssetPolicy.validate(preparedProxyConfig?.data ?? effectiveConfigData, directory: geoAssetsDirectory, geodataCapability: FLVlessCoreGeodataLifetimeCapability(), xdriveCapability: FLVlessCoreXdriveLifetimeCapability())
            var coreCheckPassed = false
            if FLVlessHasCorePreflight() {
                do { try configureXrayAssetLocation(geoAssetsDirectory) }
                catch { throw CorePreflightError.assetPreparation }
                coreCheckPassed = try CorePreflightPolicy.validate(preparedProxyConfig?.data ?? effectiveConfigData, check: FLVlessCheckCorePrivate)
            } else {
                pluginLog.warning("Core preflight unavailable in legacy runtime")
            }
            guard ownerIsCurrent() else { throw CancellationError() }
            if let preparedProxyConfig {
                // Switching modes is an explicit request to release the system VPN.
                try await startManager?.stop(waitForDisconnect: true)
                guard ownerIsCurrent() else { throw CancellationError() }
                if let group = startGroup { VlessSystemControl.clear(group: group) }
                try self.proxyOnlyRunner.start(prepared: preparedProxyConfig, geoAssetsDirectory: geoAssetsDirectory)
            } else {
                guard let manager = startManager else {
                    throw NSError(domain: "VPN", code: 1, userInfo: nil)
                }
                self.proxyOnlyRunner.stop()
                self.proxyOnlyRunner.clearDiagnostics()
                manager.remark = remark
                manager.xrayConfig = effectiveConfigData
                manager.vpnRouting = vpnRouting
                manager.bypassSubnets = bypassSubnets ?? []
                manager.proxyOnly = false
                manager.geoAssetsDirectory = geoAssetsDirectory
                manager.certificateAssetsDirectory = certificateAssetsDirectory
                try await manager.start()
            }
            return NativePreparationReport(proxyOnly: preparedProxyConfig != nil, coreCheckPassed: coreCheckPassed,
                changes: preparationChanges + (preparedProxyConfig?.changes ?? []))
        }
        Task {
            do {
                let report = try await operation.value
                self.refreshRuntimePolling(reason: "startVless-success")
                result(report.flutterResult)
            } catch let error where error is CancellationError || !ownerIsCurrent() {
                result(FlutterError(code: "VPN_START_CANCELLED", message: "VPN start was superseded.", details: ["stage": "prepare"]))
                self.refreshRuntimePolling(reason: "startVless-cancelled")
            } catch let error as CorePreflightError {
                result(FlutterError(code: "CORE_CONFIG_ERROR", message: error.localizedDescription, details: error.details))
                self.refreshRuntimePolling(reason: "startVless-preflight-error")
            } catch {
                pluginLog.error("Failed to start runtime: \(NativeLogPrivacy.operationError(error).localizedDescription, privacy: .public)")
                result(FlutterError(code: error is TunnelSecretError ? "VPN_KEYCHAIN_ERROR" : (proxyOnly ? "PROXY_ONLY_ERROR" : "VPN_ERROR"),
                    message: error is TunnelSecretError ? error.localizedDescription : NativeLogPrivacy.operationError(error).localizedDescription,
                    details: ["stage": "start"]))
                self.refreshRuntimePolling(reason: "startVless-error")
            }
        }
    }

    private func requestPermission(result: @escaping FlutterResult) {
        guard let permissionManager = packetTunnelManager else { result(false); return }
        let operation = commands.submit {
            guard self.packetTunnelManager === permissionManager else { return false }
            return await permissionManager.testSaveAndLoadProfile()
        }
        Task { @MainActor in
            // Consent belongs to the owner that requested it. Initialization
            // can replace that owner while the system prompt is open.
            let saved = (try? await operation.value) ?? false
            let isGranted = saved && self.packetTunnelManager === permissionManager
            pluginLog.info("requestPermission result=\(isGranted, privacy: .public)")
            result(isGranted)
        }
    }

    private func validateProfile(call: FlutterMethodCall, result: @escaping FlutterResult) {
        let arguments = call.arguments as? [String: Any]
        // Order the file-only check with starts that may update the Core's
        // process asset location. The check does not own a session or a manager.
        let operation = commands.submit {
            NativeCoreInspection.validate(arguments, supported: FLVlessHasCorePreflight(),
                geodataCapability: FLVlessCoreGeodataLifetimeCapability(),
                xdriveCapability: FLVlessCoreXdriveLifetimeCapability(), check: FLVlessCheckCorePrivate)
        }
        Task { result((try? await operation.value) ?? ["status": "unavailable"]) }
    }

    private func getCoreVersion(result: @escaping FlutterResult) {
        Task {
            let version = XRayGetVersion()
            pluginLog.info("XRay core version: \(version, privacy: .public)")
            result(version)
        }
    }

    private func initializeVless(call: FlutterMethodCall, result: @escaping FlutterResult) {
        guard let arguments = call.arguments as? [String: Any],
              let providerBundleIdentifier = arguments["providerBundleIdentifier"] as? String,
              let groupIdentifier = arguments["groupIdentifier"] as? String else {
            result(FlutterError(code: "INVALID_ARGUMENTS", message: "Invalid arguments for initializeVless.", details: nil))
            return
        }
        let parsed: VlessNativeOptions
        do {
            if let raw = arguments["options"], !(raw is [String: Any]) { throw VlessNativeOptions.Failure.invalid("options") }
            parsed = try VlessNativeOptions(arguments["options"] as? [String: Any])
            try parsed.validateApple(isMac: false, controlCenterAvailable: controlCenterAvailable, extensionConfigured: controlsConfigured)
        } catch let error as VlessNativeOptions.Failure {
            let code: String
            switch error { case .invalid: code = "INVALID_OPTIONS"; case .unsupported: code = "UNSUPPORTED_OPTION"; case .setupRequired: code = "CONTROL_EXTENSION_REQUIRED" }
            result(FlutterError(code: code, message: "Unsupported or invalid native options: \(error)", details: nil)); return
        } catch { result(FlutterError(code: "INVALID_OPTIONS", message: "Invalid native options", details: nil)); return }
        nativeOptions = parsed
        BoundedNativeLogStore.configure(enabled: parsed.diagnosticsEnabled, maxBytes: parsed.diagnosticsMaxBytes, maxLines: parsed.diagnosticsMaxLines)
        controlGroup = groupIdentifier; controlProvider = "\(providerBundleIdentifier).XrayTunnel"
        VlessSystemControl.configure(group: groupIdentifier, provider: controlProvider!, options: parsed)
        pluginLog.info("initializeVless providerBundleIdentifier=\(providerBundleIdentifier, privacy: .public) groupIdentifier=\(groupIdentifier, privacy: .public)")
        #if targetEnvironment(simulator)
        // The simulator has no Packet Tunnel service. A proxy-only launch
        // must not depend on NE preferences IPC. VPN consent still fails closed.
        self.packetTunnelManager = nil
        #else
        let keychainAccessGroup = arguments["keychainAccessGroup"] as? String
            ?? Bundle.main.object(forInfoDictionaryKey: "FlutterVlessKeychainAccessGroup") as? String
        self.packetTunnelManager = PacketTunnelManager(providerBundleIdentifier: "\(providerBundleIdentifier).XrayTunnel",
            groupIdentifier: groupIdentifier, keychainAccessGroup: keychainAccessGroup)
        #endif
        self.packetTunnelManager?.didSaveQuickProfile = { reference in
            VlessSystemControl.authorizeProfile(group: groupIdentifier, provider: "\(providerBundleIdentifier).XrayTunnel", reference: reference)
        }
        self.packetTunnelManager?.nativeOptions = parsed
        self.packetTunnelManager?.statusDidChange = { [weak self] status in
            guard let self else { return }
            VlessSystemControl.reloadControls()
            switch status {
            case .connecting, .connected, .reasserting, .disconnecting:
                self.startTimer(reason: "vpn-status-\(status?.rawValue ?? -1)")
            case .disconnected, .invalid:
                if self.packetTunnelManager?.isRecoveryEnabled == true {
                    self.startTimer(reason: "vpn-recovery")
                } else if !self.proxyOnlyRunner.isRunning {
                    self.stopTimer(reason: "vpn-status-\(status?.rawValue ?? -1)")
                }
            default:
                break
            }
        }
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.1) {
            if self.packetTunnelManager?.connectedDate != nil{
                self.startTimer(reason: "initialize-existing-connected-date")
            }
        }
        result(nil)
    }


}

private func configureXrayAssetLocation(_ directory: String?) throws {
    if directory?.isEmpty == true {
        throw NSError(
            domain: "FlutterVless",
            code: 12,
            userInfo: [NSLocalizedDescriptionKey: "Xray geo asset directory must not be empty"]
        )
    }
    var error: NSError?
    let configured = XRaySetAssetLocation(directory ?? "", &error)
    guard configured else {
        throw NativeLogPrivacy.operationError(error ?? NSError(
            domain: "FlutterVless",
            code: 13,
            userInfo: [NSLocalizedDescriptionKey: "Failed to configure Xray geo asset directory"]
        ))
    }
    if let directory {
        pluginLog.info("Configured Xray geo asset directory: \(directory, privacy: .public)")
    } else {
        pluginLog.info("Using Xray default geo asset lookup")
    }
}

final class PacketTunnelManager: ObservableObject {
    var didSaveQuickProfile: ((Data) -> Void)?
    var nativeOptions = try! VlessNativeOptions()
    var vpnRouting: NativeRoutingIntent?
    var providerBundleIdentifier: String?
    var groupIdentifier: String?
    let keychainAccessGroup: String?
    private let keychainClient: TunnelKeychainClient
    private let preferenceOperations = NativeOperationQueue()
    var remark: String = "Xray"
    var xrayConfig: Data = "".data(using: .utf8)!
    var bypassSubnets: [String] = []
    var proxyOnly: Bool = false
    var geoAssetsDirectory: String?
    var certificateAssetsDirectory: String?
    var statusDidChange: ((NEVPNStatus?) -> Void)?
    private(set) var forwardingReady = false

    private var cancellables: Set<AnyCancellable> = []

    @Published private var manager: NETunnelProviderManager?

    @Published private(set) var isProcessing: Bool = false

    var status: NEVPNStatus? {
        manager.flatMap { $0.connection.status }
    }

    var connectedDate: Date? {
        manager.flatMap { $0.connection.connectedDate }
    }

    var isRecoveryEnabled: Bool {
        manager?.isEnabled == true && manager?.isOnDemandEnabled == true
            && (manager?.protocolConfiguration?.includeAllNetworks == true)
    }

    init(providerBundleIdentifier: String, groupIdentifier: String, keychainAccessGroup: String? = nil,
         keychainClient: TunnelKeychainClient = SystemTunnelKeychainClient()) {
        self.providerBundleIdentifier = providerBundleIdentifier
        self.groupIdentifier = groupIdentifier
        self.keychainAccessGroup = keychainAccessGroup
        self.keychainClient = keychainClient
        isProcessing = true
        Task(priority: .userInitiated) {
            await self.reload()
            await MainActor.run {
                self.isProcessing = false
            }
        }
    }


    func reload() async {
        self.cancellables.removeAll()
        do { try await self.preferenceOperations.submit { try await self.loadAndMigrate() }.value } catch { /* Retain the last known policy. */ }
        pluginLog.info("Reloaded tunnel manager: \(self.manager != nil, privacy: .public)")
        statusDidChange?(self.status)
        NotificationCenter.default
            .publisher(for: .NEVPNConfigurationChange, object: nil)
            .receive(on: DispatchQueue.main)
            .sink { [unowned self] _ in
                pluginLog.info("NEVPNConfigurationChange received")
                Task(priority: .high) {
                    do { try await self.preferenceOperations.submit { try await self.loadAndMigrate() }.value } catch { /* Retain the last known policy. */ }
                    await MainActor.run {
                        self.statusDidChange?(self.status)
                    }
                }
            }
            .store(in: &cancellables)
        NotificationCenter.default
            .publisher(for: .NEVPNStatusDidChange)
            .receive(on: DispatchQueue.main)
            .sink { [unowned self] notification in
                // Preference reads create temporary connections which also
                // publish status. Reacting to those recursively reloads them
                // during secret cleanup, flooding the app with status events.
                guard let connection = notification.object as? NEVPNConnection,
                      connection === self.manager?.connection else { return }
                if self.status != .connected { self.forwardingReady = false }
                pluginLog.info("NEVPNStatusDidChange status=\(self.status?.rawValue ?? -1, privacy: .public)")
                self.statusDidChange?(self.status)
                objectWillChange.send()
                if self.status == .disconnected || self.status == .invalid {
                    _ = self.preferenceOperations.submit { try await self.cleanupUnusedSecrets() }
                }
            }
            .store(in: &cancellables)
    }

    /// Permission is a disabled placeholder: no config, secret, or on-demand.
    func saveToPreferences() async throws {
        try await preferenceOperations.submit { try await self.savePermissionProfile() }.value
    }

    private func validateRouting() throws {
        guard bypassSubnets.isEmpty else {
            throw NSError(domain: "VPN", code: 2, userInfo: [NSLocalizedDescriptionKey:
                "System route exclusions are incompatible with iOS traffic protection"])
        }
    }

    private func secretStore(accessGroup: String? = nil) throws -> TunnelSecretStore {
        try TunnelSecretStore(accessGroup: accessGroup ?? keychainAccessGroup,
            providerBundleIdentifier: providerBundleIdentifier ?? "", client: keychainClient)
    }

    private func protectedProtocol() throws -> NETunnelProviderProtocol {
        guard let providerBundleIdentifier else { throw TunnelSecretError.invalidProfile }
        let configuration = NETunnelProviderProtocol()
        configuration.providerBundleIdentifier = providerBundleIdentifier
        configuration.serverAddress = "Xray"
        configuration.includeAllNetworks = true
        configuration.excludeLocalNetworks = false
        configuration.disconnectOnSleep = false
        if #available(iOS 16.4, *) {
            configuration.excludeAPNs = false
            configuration.excludeCellularServices = false
        }
        return configuration
    }

    private func savePermissionProfile() async throws {
        // Existing permission checks must not migrate, replace, or disarm a
        // live profile merely to display the operating system's consent sheet.
        if let existing = try await loadTunnelProviderManager() {
            manager = existing
            return
        }
        let manager = NETunnelProviderManager()
        let configuration = try protectedProtocol()
        configuration.providerConfiguration = ["configSchemaVersion": TunnelSecretProfile.schemaVersion,
                                               "groupIdentifier": groupIdentifier ?? ""]
        manager.protocolConfiguration = configuration
        manager.localizedDescription = remark
        manager.isEnabled = false
        manager.isOnDemandEnabled = false
        manager.onDemandRules = nil
        try await manager.saveToPreferences()
        try await manager.loadFromPreferences()
        // A successful read can also mean the configuration no longer exists.
        guard let saved = manager.protocolConfiguration as? NETunnelProviderProtocol,
              saved.providerBundleIdentifier == providerBundleIdentifier,
              !manager.isEnabled, !manager.isOnDemandEnabled, (manager.onDemandRules ?? []).isEmpty else {
            throw TunnelSecretError.profileVerificationFailed
        }
        self.manager = manager
    }

    /// Runs only on preferenceOperations, including notification-driven loads.
    private func loadAndMigrate() async throws {
        guard let loaded = try await loadTunnelProviderManager() else {
            manager = nil
            try? secretStore().reconcile(keeping: [])
            return
        }
        manager = loaded
        if let old = (loaded.protocolConfiguration as? NETunnelProviderProtocol)?.providerConfiguration,
           let legacy = old["xrayConfig"] as? Data {
            let store = try secretStore()
            var safe = try launchMetadata(from: old)
            safe["keychainAccessGroup"] = store.accessGroup
            try await persist(legacy, metadata: safe, manager: loaded, activate: loaded.isEnabled,
                              preserveRecoveryPolicy: true, store: store)
        } else {
            cleanupUnusedSecrets(for: loaded)
        }
    }

    private func launchMetadata(from old: [String: Any]? = nil) throws -> [String: Any] {
        // Allowlist metadata; never carry arbitrary legacy dictionary entries
        // (including passwords/private keys) into the new preference schema.
        var result: [String: Any] = ["configSchemaVersion": TunnelSecretProfile.schemaVersion,
            "groupIdentifier": old?["groupIdentifier"] as? String ?? groupIdentifier ?? "",
            "bypassSubnets": old?["bypassSubnets"] as? [String] ?? bypassSubnets,
            "proxyOnly": old?["proxyOnly"] as? Bool ?? proxyOnly]
        result["options"] = old == nil ? nativeOptions.dictionary : ((try? VlessNativeOptions(old?["options"] as? [String: Any]))?.dictionary ?? nativeOptions.dictionary)
        let intent = old == nil ? vpnRouting : try NativeRoutingIntent.parse(old?["vpnRouting"])
        if let intent {
            try NativeRoutingSpec.requireRuntime(FLVlessCoreRoutingCapability())
            result["vpnRouting"] = intent.dictionary
        }
        if let directory = old?["geoAssetsDirectory"] as? String ?? geoAssetsDirectory {
            result["geoAssetsDirectory"] = directory
        }
        if let directory = old?["certificateAssetsDirectory"] as? String ?? certificateAssetsDirectory {
            result["certificateAssetsDirectory"] = directory
        }
        return result
    }

    private func persist(_ config: Data, metadata: [String: Any], manager: NETunnelProviderManager,
                         activate: Bool, preserveRecoveryPolicy: Bool = false,
                         store: TunnelSecretStore) async throws {
        // Fail before any preference/session mutation, including oversized data
        // rejected by Security. There is no truncation or plaintext fallback.
        let reference = try store.insert(config)
        do { guard try store.read(reference) == config else { throw TunnelSecretError.profileVerificationFailed } }
        catch { try? store.remove(reference); throw error }
        let previousProtocol = manager.protocolConfiguration
        let previousDescription = manager.localizedDescription
        let previousEnabled = manager.isEnabled
        let previousOnDemand = manager.isOnDemandEnabled
        let previousRules = manager.onDemandRules
        let configuration = try protectedProtocol()
        var safe = metadata
        safe["xrayConfigReference"] = reference
        safe["keychainAccessGroup"] = store.accessGroup
        configuration.providerConfiguration = safe
        manager.protocolConfiguration = configuration
        manager.localizedDescription = remark
        if !preserveRecoveryPolicy {
            manager.isEnabled = activate
            // The provider arms the requested recovery policy only after its
            // preparation, Core and network settings have been admitted.
            manager.isOnDemandEnabled = false
            manager.onDemandRules = nil
        }
        var saved = false
        do {
            try await manager.saveToPreferences()
            saved = true
            self.manager = manager
            try await manager.loadFromPreferences()
            guard let readback = manager.protocolConfiguration as? NETunnelProviderProtocol,
                  readback.providerBundleIdentifier == providerBundleIdentifier,
                  try TunnelSecretProfile.reference(in: readback.providerConfiguration ?? [:]) == reference,
                  try store.read(reference) == config else { throw TunnelSecretError.profileVerificationFailed }
            if !preserveRecoveryPolicy {
                guard manager.isEnabled == activate, !manager.isOnDemandEnabled,
                      (manager.onDemandRules ?? []).isEmpty else {
                    throw TunnelSecretError.profileVerificationFailed
                }
            }
        } catch {
            // A different revision seen on readback belongs to another writer.
            // Never compensate by overwriting or deleting its configuration.
            if saved {
                let current = manager.protocolConfiguration as? NETunnelProviderProtocol
                guard current?.providerBundleIdentifier == providerBundleIdentifier,
                      current?.providerConfiguration?["xrayConfigReference"] as? Data == reference else {
                    self.manager = nil
                    throw error
                }
            }
            // Roll back the prior reference and its policy together. A fresh
            // failed start stays disarmed; an established prior profile keeps
            // its exact recovery policy when this rollback is saved.
            manager.protocolConfiguration = previousProtocol
            manager.localizedDescription = previousDescription
            manager.isEnabled = previousEnabled
            manager.isOnDemandEnabled = previousOnDemand
            manager.onDemandRules = previousRules
            // A rejected write (including cancelled first consent) must never
            // trigger a second save. Only undo a committed transaction.
            guard saved else {
                try? await cleanupUnusedSecrets()
                throw error
            }
            do {
                if previousProtocol == nil {
                    try await manager.removeFromPreferences()
                } else {
                    try await manager.saveToPreferences()
                }
            } catch {
                // The rollback may have an uncertain outcome.
                // Keep both immutable revisions until a successful readback.
                self.manager = manager
                throw TunnelSecretError.profileVerificationFailed
            }
            self.manager = previousProtocol == nil ? nil : manager
            // A provider may have launched while the new preferences existed.
            // Reconciliation after disconnect safely retires either revision.
            try? await cleanupUnusedSecrets()
            throw error
        }
        self.manager = manager
        if activate && !preserveRecoveryPolicy { didSaveQuickProfile?(reference) }
        // Use the verified revision. Another list operation could report an
        // older profile and delete this reference before the provider reads it.
        cleanupUnusedSecrets(for: manager)
        pluginLog.info("VPN preferences saved with Keychain reference active=\(activate, privacy: .public)")
    }

    private func saveConfiguration(activate: Bool, manager: NETunnelProviderManager) async throws {
        try validateRouting()
        let store = try secretStore()
        let existingGroup = (manager.protocolConfiguration as? NETunnelProviderProtocol)?.providerConfiguration?["keychainAccessGroup"] as? String
        guard existingGroup == nil || existingGroup == store.accessGroup else {
            // Moving a live profile between groups loses the durable inventory
            // of its prior revisions. Require explicit profile removal first.
            throw TunnelSecretError.accessGroupChanged
        }
        try await persist(xrayConfig, metadata: try launchMetadata(), manager: manager, activate: activate, store: store)
    }

    /// Reconcile only while the provider cannot still hold an earlier revision.
    /// Delete failures leave inventory entries for retry, never break forwarding.
    private func cleanupUnusedSecrets() async throws {
        guard let current = try await loadTunnelProviderManager() else {
            try? secretStore().reconcile(keeping: [])
            return
        }
        cleanupUnusedSecrets(for: current)
    }

    private func cleanupUnusedSecrets(for current: NETunnelProviderManager) {
        guard current.connection.status == .disconnected || current.connection.status == .invalid else { return }
        // Armed on-demand can race an observed disconnected state. Keep every
        // revision until explicit stop has also persisted disarming.
        guard !current.isOnDemandEnabled else { return }
        let metadata = (current.protocolConfiguration as? NETunnelProviderProtocol)?.providerConfiguration ?? [:]
        let references = (try? TunnelSecretProfile.reference(in: metadata)).map { Set([$0]) } ?? []
        try? secretStore(accessGroup: metadata["keychainAccessGroup"] as? String).reconcile(keeping: references)
    }

    func removeFromPreferences() async throws {
        try await preferenceOperations.submit {
            guard let manager = try await self.loadTunnelProviderManager() else {
                try? self.secretStore().reconcile(keeping: [])
                return
            }
            let oldGroup = (manager.protocolConfiguration as? NETunnelProviderProtocol)?.providerConfiguration?["keychainAccessGroup"] as? String
            try await self.stopLoaded(manager, waitForDisconnect: true)
            try await manager.removeFromPreferences()
            self.manager = nil
            // No profile and no active provider can own an item now. Failures
            // remain in the scoped Keychain inventory and retry on next load.
            try? self.secretStore(accessGroup: oldGroup).reconcile(keeping: [])
        }.value
    }

    func start() async throws {
        try await preferenceOperations.submit {
            if self.vpnRouting != nil { try NativeRoutingSpec.requireRuntime(FLVlessCoreRoutingCapability()) }
            try self.validateRouting()
            let loaded = try await self.loadTunnelProviderManager()
            if let active = loaded {
                self.manager = active
                if [.connecting, .connected, .reasserting].contains(active.connection.status) {
                    guard self.storedConfigurationMatches() else {
                        throw NSError(domain: "VPN", code: 5, userInfo: [NSLocalizedDescriptionKey:
                            "Stop the current VPN before changing its configuration or options"])
                    }
                    return
                }
                if active.connection.status == .disconnecting {
                    try await self.waitForDisconnection(active)
                }
            }
            // Storage validation precedes changing the current readiness flag.
            try await self.saveConfiguration(activate: true, manager: loaded ?? NETunnelProviderManager())
            self.forwardingReady = false
            guard let manager = self.manager else { throw TunnelSecretError.invalidProfile }
            switch manager.connection.status {
            case .connecting, .connected, .reasserting: return
            default: try manager.connection.startVPNTunnel()
            }
        }.value
    }

    func stop(waitForDisconnect: Bool = true) async throws {
        try await preferenceOperations.submit {
            guard let manager = try await self.loadTunnelProviderManager() else {
                self.manager = nil
                return
            }
            try await self.stopLoaded(manager, waitForDisconnect: waitForDisconnect)
            try await self.cleanupUnusedSecrets()
        }.value
    }

    private func stopLoaded(_ manager: NETunnelProviderManager, waitForDisconnect: Bool) async throws {
        let enabled = manager.isEnabled
        let onDemand = manager.isOnDemandEnabled
        let rules = manager.onDemandRules
        manager.isOnDemandEnabled = false
        manager.onDemandRules = nil
        manager.isEnabled = false
        do { try await manager.saveToPreferences() }
        catch {
            manager.isEnabled = enabled
            manager.isOnDemandEnabled = onDemand
            manager.onDemandRules = rules
            throw error
        }
        self.manager = manager
        try await manager.loadFromPreferences()
        guard !manager.isEnabled && !manager.isOnDemandEnabled else {
            throw NSError(domain: "VPN", code: 6, userInfo: [NSLocalizedDescriptionKey:
                "VPN recovery remained enabled after the stop request"])
        }
        manager.connection.stopVPNTunnel()
        if waitForDisconnect {
            try await waitForDisconnection(manager)
        }
        pluginLog.info("VPN recovery disabled; manual stop requested")
    }

    private func waitForDisconnection(_ manager: NETunnelProviderManager) async throws {
        let deadline = Date().addingTimeInterval(20)
        while manager.connection.status != .disconnected && manager.connection.status != .invalid {
            guard Date() < deadline else {
                throw NSError(domain: "VPN", code: 4,
                    userInfo: [NSLocalizedDescriptionKey: "Timed out waiting for the VPN to stop"])
            }
            try await Task.sleep(nanoseconds: 100_000_000)
        }
    }

    private func storedConfigurationMatches() -> Bool {
        guard manager?.isEnabled == true,
              let configuration = manager?.protocolConfiguration as? NETunnelProviderProtocol,
              configuration.includeAllNetworks,
              let metadata = configuration.providerConfiguration,
              let stored = try? TunnelSecretProfile.load(metadata, providerBundleIdentifier: providerBundleIdentifier ?? "", client: keychainClient),
              let options = try? VlessNativeOptions(metadata["options"] as? [String: Any]) else { return false }
        let storedRouting: NativeRoutingIntent?
        do { storedRouting = try NativeRoutingIntent.parse(metadata["vpnRouting"]) }
        catch { return false }
        return stored == xrayConfig && (metadata["bypassSubnets"] as? [String] ?? []) == bypassSubnets
            && (metadata["geoAssetsDirectory"] as? String) == geoAssetsDirectory
            && (metadata["certificateAssetsDirectory"] as? String) == certificateAssetsDirectory && !proxyOnly
            && storedRouting == vpnRouting
            && NSDictionary(dictionary: options.dictionary).isEqual(to: nativeOptions.dictionary)
    }

    @MainActor
    func refreshForwardingState(isCurrent: () -> Bool = { true }) async {
        guard isCurrent() else { return }
        guard status == .connected || status == .reasserting else {
            forwardingReady = false
            return
        }
        let session = manager
        let connectionDate = connectedDate
        let response = try? await sendProviderMessage(data: Data("xray_runtime_state".utf8))
        // Ignore replies from an earlier connection, even if its manager is reused.
        guard session === manager, connectedDate == connectionDate, isCurrent() else { return }
        forwardingReady = response == Data("ready".utf8) && status == .connected
    }

    @discardableResult
    func sendProviderMessage(data: Data, replyTimeout: TimeInterval = 3) async throws -> Data? {
        guard let manager = manager else {
            pluginLog.warning("sendProviderMessage skipped: manager is nil")
            return nil
        }

        guard let session = manager.connection as? NETunnelProviderSession else {
            pluginLog.error("sendProviderMessage failed: invalid connection type")
            throw NSError(domain: "VPN", code: 1, userInfo: [NSLocalizedDescriptionKey: "Invalid connection type"])
        }

        guard session.status == .connected || session.status == .reasserting else {
            return nil
        }

        return try await withCheckedThrowingContinuation { continuation in
            let reply = NativeReplyGate<Data?> { continuation.resume(with: $0) }
            let deadline = DispatchTime.now() + replyTimeout
            let timeoutError = NSError(domain: "VPN", code: 3,
                userInfo: [NSLocalizedDescriptionKey: "Provider reply timed out"])
            DispatchQueue.global(qos: .utility).asyncAfter(deadline: deadline) {
                reply.resolve(.failure(timeoutError))
            }
            do {
                try session.sendProviderMessage(data) { response in
                    if DispatchTime.now() < deadline {
                        reply.resolve(.success(response))
                    } else {
                        reply.resolve(.failure(timeoutError))
                    }
                }
            } catch {
                reply.resolve(.failure(error))
            }
        }
    }

    func testSaveAndLoadProfile() async -> Bool {
        do {
            try await saveToPreferences()
            return true
        } catch {
            pluginLog.error("Error during permission profile save: \(NativeLogPrivacy.operationError(error).localizedDescription, privacy: .public)")
            return false
        }
    }

    func sharedProviderDebugSnapshot() -> String {
        guard let groupIdentifier,
              !groupIdentifier.isEmpty,
              let containerURL = FileManager.default.containerURL(
                forSecurityApplicationGroupIdentifier: groupIdentifier
              ) else {
            return ""
        }
        NativeLogPrivacy.removeLegacyProviderLog(in: containerURL)
        let providerURL = containerURL.appendingPathComponent(NativeLogPrivacy.providerLogFilename)
        let hevURL = containerURL.appendingPathComponent("hev-socks5-tunnel-error-v2.log")
        var sections: [String] = []

        if let provider = boundedFileTail(at: providerURL, maxLines: 200) {
            sections.append(provider.content)
        }
        if let attributes = try? FileManager.default.attributesOfItem(atPath: hevURL.path),
           let size = attributes[.size] as? NSNumber {
            sections.append("HEV diagnostic file bytes=\(size.uint64Value); raw contents omitted")
        }
        return sections.joined(separator: "\n")
    }

    private func boundedFileTail(
        at url: URL,
        maxBytes: UInt64 = 64 * 1024,
        maxLines: Int
    ) -> (content: String, size: UInt64)? {
        guard let handle = try? FileHandle(forReadingFrom: url) else {
            return nil
        }
        defer { try? handle.close() }
        do {
            let size = try handle.seekToEnd()
            let start = size > maxBytes ? size - maxBytes : 0
            try handle.seek(toOffset: start)
            var data = try handle.readToEnd() ?? Data()
            if start > 0, let newline = data.firstIndex(of: 0x0a) {
                data = Data(data[data.index(after: newline)...])
            }
            guard let content = String(data: data, encoding: .utf8) else {
                return nil
            }
            let tail = content
                .split(separator: "\n", omittingEmptySubsequences: true)
                .suffix(maxLines)
                .joined(separator: "\n")
            return tail.isEmpty ? nil : (tail, size)
        } catch {
            return nil
        }
    }


    private func loadTunnelProviderManager() async throws -> NETunnelProviderManager? {
        do {
            let managers = try await NETunnelProviderManager.loadAllFromPreferences()
            pluginLog.info("Loaded \(managers.count, privacy: .public) tunnel manager(s) from preferences")


            guard let reval = managers.first(where: {
                guard let configuration = $0.protocolConfiguration as? NETunnelProviderProtocol else {
                    return false
                }
                return configuration.providerBundleIdentifier == providerBundleIdentifier
            }) else {
                pluginLog.warning("No tunnel manager found for provider=\(self.providerBundleIdentifier ?? "nil", privacy: .public)")
                return nil
            }

            try await reval.loadFromPreferences()
            guard (reval.protocolConfiguration as? NETunnelProviderProtocol)?.providerBundleIdentifier == providerBundleIdentifier else {
                throw TunnelSecretError.profileVerificationFailed
            }
            pluginLog.info("Loaded matching tunnel manager enabled=\(reval.isEnabled, privacy: .public) status=\(reval.connection.status.rawValue, privacy: .public)")
            return reval
        } catch {
            pluginLog.error("Error loading tunnel provider manager: \(NativeLogPrivacy.operationError(error).localizedDescription, privacy: .public)")
            throw error
        }
    }
}
