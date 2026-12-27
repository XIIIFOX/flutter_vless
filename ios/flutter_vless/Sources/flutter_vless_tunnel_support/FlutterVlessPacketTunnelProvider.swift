//
//  FlutterVlessPacketTunnelProvider.swift
//  flutter_vless_tunnel_support
//
//  Created by Vladimir Khudiakov on 17.08.2025. https://tfox.dev.
//

import NetworkExtension
import flutter_vless_privacy
import Network
import XRay
import HevSocks5Tunnel
import flutter_vless_core_compat
import Tun2SocksKit
import os
import Darwin

private let tunnelLog = NativePrivacyLogger(
    subsystem: Bundle.main.bundleIdentifier ?? "flutter_vless.XrayTunnel",
    category: "PacketTunnel"
)
private let tunnelMTU = 1500
private let dnsServers = [TunnelDNSPolicy.virtualServer]
private let hevStartupGraceSeconds: TimeInterval = 0.25
private let hevShutdownTimeoutSeconds: TimeInterval = 2
private let watchdogIntervalSeconds: TimeInterval = 60

private func rememberTunnelLog(_ message: NativeDiagnosticMessage) {
    TunnelDebugStore.shared.append(message)
}

/// The iOS Packet Tunnel implementation for an app-owned extension.
/// Subclass this in the extension and set that subclass as its principal class.
open class FlutterVlessPacketTunnelProvider: NEPacketTunnelProvider {

    private let logger = CustomXRayLogger()
    private let hevLifecycle = TunnelProcessLifecycle()
    private let watchdogQueue = DispatchQueue(label: "dev.tfox.flutter-vless.ios-watchdog", qos: .utility)
    private var lastTrafficLogDate: Date = .distantPast
    private var lastEndpointHealthCheck: Date = .distantPast
    private var hevLogURL: URL?
    private var watchdogTimer: DispatchSourceTimer?
    #if FLUTTER_VLESS_IOS_RESOURCE_DIAGNOSTICS
    // Both belong to watchdogQueue.
    private var resourceTimer: DispatchSourceTimer?
    private var resourceSamplingEpoch: TunnelSessionAdmission.Epoch?
    #endif
    private var pathObserver: TunnelPhysicalPathObserver?
    private let endpointAdmission = TunnelEndpointPlanAdmission()
    private let endpointCommitQueue = TunnelEndpointCommitQueue()
    // Read/written only inside endpointCommitQueue, including callback completion.
    private var installedSettingsKey: ProtectedSettingsKey?
    // watchdogQueue owns source, observations and candidate preparation.
    private var runtimeSource: RuntimeSource?
    private var physicalPath: TunnelEndpointPath?
    private var observedPhysicalPath = false
    private var endpointPreparation: (token: TunnelEndpointPlanAdmission.Token, task: Task<Void, Never>)?
    private var selectedAttempt: UInt64 = 0
    private var watchdogPolicy = TunnelWatchdogFailurePolicy(failureThreshold: 3)
    private var watchdogSuspended = false
    private var watchdogInboundPort: Int?
    private var recoveryCheck: DispatchWorkItem?
    private let sessionAdmission = TunnelSessionAdmission()
    private var watchdogInboundHealthy = false
    private let runtimeQueue = DispatchQueue(label: "dev.tfox.flutter-vless.ios-runtime")
    private let forwardingLock = NSLock()
    private var forwardingReady = false
    // Monotonic per explicit session; recovery never renews first-Connect authority.
    private var firstForwardingReadyEpoch: TunnelSessionAdmission.Epoch?
    private var startupPreparation: (epoch: TunnelSessionAdmission.Epoch, token: TunnelEndpointPlanAdmission.Token, task: Task<TunnelPreparedConfig, Error>)?
    private var startupDiscovery: (epoch: TunnelSessionAdmission.Epoch, token: TunnelEndpointPlanAdmission.Token, discovery: TunnelEndpointDiscovery, permit: InitialDiscoveryCorrectionPermit?)?
    // Forwarding-lock-owned arbitration between pre-sleep DNS drain and Wake.
    private var pendingSleep: PendingSleep?
    // Watchdog-owned, scoped to completing the original Connect transaction.
    private var initialDiscoveryCorrection: (epoch: TunnelSessionAdmission.Epoch, id: UUID, deadline: TimeInterval, permit: InitialDiscoveryCorrectionPermit, terminal: Bool, task: Task<Void, Never>)?
    private var forwardingEpoch: TunnelSessionAdmission.Epoch?
    private var runtimeSpec: RuntimeSpec?
    private var runtimeRecoveryInFlight = false
    private var nativeOptions = try! VlessNativeOptions()
    private var recoveryFailures = 0
    private var recoveryExhausted = false
    private var initialRuntimeAttempted = false
    // Accessed only on runtimeQueue.
    private var hasStartedHEV = false
    private var hevStopSignal: DispatchGroup?
    private var nativeRuntimeEpoch: TunnelSessionAdmission.Epoch?
    private var nativeRuntimeToken: TunnelEndpointPlanAdmission.Token?

    #if FLUTTER_VLESS_ACCEPTANCE_TESTING
    // Watchdog-queue owned; deliberately never reset during this provider's life.
    private var acceptanceCoreLossUsed = false
    #if FLUTTER_VLESS_ACCEPTANCE_SESSION_DEADLINE
    private let acceptanceDeadlineLock = NSRecursiveLock()
    private var acceptanceDeadline: (epoch: TunnelSessionAdmission.Epoch, id: UUID, work: DispatchWorkItem)?

    private func beginAcceptanceSessionDeadline(configuration: NETunnelProviderProtocol, options: VlessNativeOptions) throws -> TunnelSessionAdmission.Epoch {
        guard !options.reconnectEnabled, options.onDemand == "disabled", !options.enableOnDemand, !options.quickAccessEnabled,
              let identifier = configuration.providerBundleIdentifier, !identifier.isEmpty,
              let rawReference = configuration.providerConfiguration?["xrayConfigReference"] as? Data, !rawReference.isEmpty else {
            throw tunnelError("Acceptance deadline requires an immutable profile and automatic controls disabled")
        }
        let reference = Data(rawReference), id = UUID()
        acceptanceDeadlineLock.lock(); defer { acceptanceDeadlineLock.unlock() }
        acceptanceDeadline?.work.cancel()
        let epoch = sessionAdmission.begin()
        let finish: (NETunnelProviderManager?, Bool) -> Void = { [weak self] manager, loadFailed in
            guard let self else { return }
            self.acceptanceDeadlineLock.lock(); defer { self.acceptanceDeadlineLock.unlock() }
            guard self.acceptanceDeadline?.id == id, self.sessionAdmission.isCurrent(epoch),
                  let current = self.protocolConfiguration as? NETunnelProviderProtocol,
                  current.providerBundleIdentifier == identifier,
                  current.providerConfiguration?["xrayConfigReference"] as? Data == reference else { return }
            self.acceptanceDeadline = nil
            if let manager, let profile = manager.protocolConfiguration as? NETunnelProviderProtocol,
               profile.providerBundleIdentifier == identifier,
               profile.providerConfiguration?["xrayConfigReference"] as? Data == reference {
                rememberTunnelLog("FLVLESS_ACCEPTANCE_SESSION_DEADLINE_110S_V1 stop requested; OFF unverified")
                manager.connection.stopVPNTunnel()
                if self.sessionAdmission.isCurrent(epoch),
                   let active = self.protocolConfiguration as? NETunnelProviderProtocol,
                   active.providerBundleIdentifier == identifier,
                   active.providerConfiguration?["xrayConfigReference"] as? Data == reference {
                    rememberTunnelLog("FLVLESS_ACCEPTANCE_SESSION_DEADLINE_110S_V1 local provider cancellation requested; OFF unverified")
                    self.cancelTunnelWithError(nil)
                }
            } else if loadFailed {
                rememberTunnelLog("FLVLESS_ACCEPTANCE_SESSION_DEADLINE_110S_V1 load uncertain; provider cancellation requested")
                self.cancelTunnelWithError(nil)
            } else {
                rememberTunnelLog("FLVLESS_ACCEPTANCE_SESSION_DEADLINE_110S_V1 profile uncertain; no stop issued")
            }
        }
        let work = DispatchWorkItem { [weak self] in
            guard self?.sessionAdmission.isCurrent(epoch) == true else { return }
            let fallback = DispatchWorkItem { finish(nil, true) }
            DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 5, execute: fallback)
            NETunnelProviderManager.loadAllFromPreferences { managers, error in
                fallback.cancel()
                guard error == nil else { finish(nil, true); return }
                let owned = (managers ?? []).filter {
                    ($0.protocolConfiguration as? NETunnelProviderProtocol)?.providerBundleIdentifier == identifier
                }
                guard owned.count == 1,
                      (owned[0].protocolConfiguration as? NETunnelProviderProtocol)?.providerConfiguration?["xrayConfigReference"] as? Data == reference else {
                    finish(nil, false); return
                }
                finish(owned[0], false)
            }
        }
        acceptanceDeadline = (epoch, id, work)
        rememberTunnelLog("FLVLESS_ACCEPTANCE_SESSION_DEADLINE_110S_V1 armed")
        DispatchQueue.global(qos: .utility).asyncAfter(deadline: .now() + 110, execute: work)
        return epoch
    }

    private func revokeAcceptanceSessionDeadline() -> TunnelSessionAdmission.Epoch? {
        acceptanceDeadlineLock.lock(); defer { acceptanceDeadlineLock.unlock() }
        acceptanceDeadline?.work.cancel(); acceptanceDeadline = nil
        return sessionAdmission.revoke()
    }
    #endif
    #endif

    private enum EndpointTransitionFailure: Error { case drainPending }

    /// One original initial-DNS transaction, shared across healthy fast owners.
    /// DNS callbacks may only tighten its mode; neither path churn nor a new
    /// correction task renews its deadline or three-admission allowance.
    private final class InitialDiscoveryCorrectionPermit: @unchecked Sendable {
        let epoch: TunnelSessionAdmission.Epoch
        let deadline: TimeInterval
        private let lock = NSLock()
        private var admitted = 0
        private var fastAdmitted = 0
        private var legacyRequired: Bool
        init(epoch: TunnelSessionAdmission.Epoch, deadline: TimeInterval, allowFast: Bool) {
            self.epoch = epoch; self.deadline = deadline; legacyRequired = !allowFast
        }
        var exhausted: Bool { lock.lock(); defer { lock.unlock() }; return admitted >= 3 }
        var permitsFast: Bool {
            lock.lock(); defer { lock.unlock() }
            return !legacyRequired && admitted < 2 && fastAdmitted < 2
        }
        func requireLegacy() { lock.lock(); legacyRequired = true; lock.unlock() }
        func admit(fast: Bool) -> Bool {
            lock.lock(); defer { lock.unlock() }
            guard admitted < 3, !fast || (!legacyRequired && admitted < 2 && fastAdmitted < 2) else { return false }
            admitted += 1
            if fast { fastAdmitted += 1 }
            return true
        }
    }

    /// Every variable input to protectedNetworkSettings is represented here:
    /// the exact bootstrap address list. Its MTU, tunnel addresses, capture
    /// routes and virtual DNS are immutable factory constants in this process.
    /// Also retain the concrete underlay witness, excluding only generation.
    /// A new epoch never reuses settings that system teardown may have removed.
    private struct ProtectedSettingsKey: Equatable {
        let epoch: TunnelSessionAdmission.Epoch
        let path: TunnelEndpointPath
        let bootstrapAddresses: [String]
        init(_ spec: RuntimeSpec) {
            epoch = spec.epoch; path = spec.path.rebased(generation: 0)
            bootstrapAddresses = spec.bootstrapAddresses
        }
    }

    /// Immutable original source; generated redirects are never a recovery input.
    private struct RuntimeSource {
        let epoch: TunnelSessionAdmission.Epoch
        let config: Data
        let options: VlessNativeOptions
        let routingIntent: NativeRoutingIntent?
        let credentials: LocalProxyCredentials
        let geoAssetsDirectory: String?
        let environment: XrayEnvironmentSnapshot
    }

    private struct RuntimeSpec {
        let epoch: TunnelSessionAdmission.Epoch
        let options: VlessNativeOptions
        let config: Data
        let port: Int
        let geoAssetsDirectory: String?
        let credentials: LocalProxyCredentials
        let routingMetadata: Data?
        let managedInboundTag: String?
        let token: TunnelEndpointPlanAdmission.Token
        let path: TunnelEndpointPath
        let selections: [TunnelEndpointSelection]
        let bootstrapAddresses: [String]
        let discovery: TunnelEndpointDiscovery?
        let discoveryDeadline: TimeInterval?
        let correctionID: UUID?
        let initialDeadline: TimeInterval?
        let correctionPermit: InitialDiscoveryCorrectionPermit?

        init(source: RuntimeSource, prepared: TunnelPreparedConfig, token: TunnelEndpointPlanAdmission.Token, path: TunnelEndpointPath, port: Int, discovery: TunnelEndpointDiscovery? = nil, discoveryDeadline: TimeInterval? = nil, correctionID: UUID? = nil, correctionPermit: InitialDiscoveryCorrectionPermit? = nil, initialDeadline: TimeInterval? = nil) {
            epoch = source.epoch; options = source.options
            config = prepared.routingEnvelope?.configurationData ?? prepared.data
            self.port = port; geoAssetsDirectory = source.geoAssetsDirectory; credentials = source.credentials
            routingMetadata = prepared.routingEnvelope?.metadataData
            managedInboundTag = prepared.managedInboundTag
            self.token = token; self.path = path
            selections = prepared.endpointSelections; bootstrapAddresses = prepared.bootstrapAddresses
            self.discovery = discovery; self.discoveryDeadline = discoveryDeadline; self.correctionID = correctionID; self.correctionPermit = correctionPermit; self.initialDeadline = initialDeadline
        }

        /// A fresh zero-TTL answer is confined to this single prepared attempt.
        /// Positive TTLs must remain valid at every later admission boundary.
        func isFresh(at now: TimeInterval = ProcessInfo.processInfo.systemUptime) -> Bool {
            guard selections.allSatisfy({ $0.candidates.path == path }) else { return false }
            // A live lease retains TTL renewals received after early selection.
            // The legacy collector keeps its original immutable TTL fence.
            if let discovery { return discovery.isFresh(selections, at: now) }
            return selections.allSatisfy { $0.selected.isUsable(on: path, at: now, allowFreshZeroTTL: $0.selected.isSingleAttemptOnly) }
        }
    }

    private func setForwardingReady(_ ready: Bool, epoch: TunnelSessionAdmission.Epoch) {
        forwardingLock.lock()
        defer { forwardingLock.unlock() }
        guard sessionAdmission.isCurrent(epoch) else { return }
        forwardingEpoch = epoch
        forwardingReady = ready
        reasserting = !ready
    }

    private func hasPublishedInitialReady(epoch: TunnelSessionAdmission.Epoch) -> Bool {
        forwardingLock.lock(); defer { forwardingLock.unlock() }
        return firstForwardingReadyEpoch == epoch
    }

    private func isForwardingReady() -> Bool {
        forwardingLock.lock()
        defer { forwardingLock.unlock() }
        guard let epoch = forwardingEpoch, sessionAdmission.isCurrent(epoch) else { return false }
        return forwardingReady && hevLifecycle.isRunning
    }

    open override func startTunnel(options: [String : NSObject]? = nil) async throws {
        guard hev_socks5_tunnel_flutter_vless_udp_recovery() == 1 else {
            throw tunnelError("The SOCKS5 worker lacks UDP backpressure recovery")
        }
        let startupTiming = NativeDiagnosticTimer()
        guard let configuration = protocolConfiguration as? NETunnelProviderProtocol else {
            throw tunnelError("Missing tunnel provider configuration")
        }
        let providerConfiguration = configuration.providerConfiguration ?? [:]
        // An old system profile cannot provide the required OS routing policy.
        // Restart from the host app to save the current protected configuration.
        guard configuration.includeAllNetworks && !configuration.excludeLocalNetworks else {
            throw tunnelError("VPN profile requires traffic protection; reconnect from the app")
        }
        if #available(iOS 16.4, *), configuration.excludeAPNs || configuration.excludeCellularServices {
            throw tunnelError("VPN profile has unsupported service exclusions; reconnect from the app")
        }
        let bypassArgument = providerConfiguration["bypassSubnets"]
        guard bypassArgument == nil || bypassArgument is NSNull || (bypassArgument as? [String])?.isEmpty == true else {
            throw tunnelError("System route exclusions are unsupported; use Xray direct rules")
        }
        // Cold-start failures occur before route installation and cannot claim
        // an established protective tunnel. Legacy plaintext never becomes a
        // fallback; opening the app performs its transactional migration.
        let config = try TunnelSecretProfile.load(providerConfiguration,
            providerBundleIdentifier: configuration.providerBundleIdentifier ?? "")
        let routingIntent = try NativeRoutingIntent.parse(providerConfiguration["vpnRouting"])
        if routingIntent != nil { try NativeRoutingSpec.requireRuntime(FLVlessCoreRoutingCapability()) }
        try NativeRoutingSpec.validateSource(config, intent: routingIntent)
        let options = try VlessNativeOptions(providerConfiguration["options"] as? [String: Any])
        TunnelDebugStore.shared.configure(groupIdentifier: providerConfiguration["groupIdentifier"] as? String, options: options)
        rememberTunnelLog("Startup timing phase=keychain-setup elapsedMs=\(startupTiming.elapsedMilliseconds())")
        defer { rememberTunnelLog("Startup timing phase=provider-admission elapsedMs=\(startupTiming.elapsedMilliseconds())") }
        #if FLUTTER_VLESS_ACCEPTANCE_TESTING && FLUTTER_VLESS_ACCEPTANCE_SESSION_DEADLINE
        let epoch = try beginAcceptanceSessionDeadline(configuration: configuration, options: options)
        #else
        let epoch = sessionAdmission.begin()
        #endif
        setForwardingReady(false, epoch: epoch)
        rememberTunnelLog("Starting Xray packet tunnel")
        let armingReceipt = try TunnelOnDemandPolicy.StartArmingReceipt(configuration: configuration)
        var runtimeAdmitted = false
        do {
        let credentials = try LocalProxyCredentials.generate()
        let source = RuntimeSource(epoch: epoch, config: config, options: options, routingIntent: routingIntent,
            credentials: credentials, geoAssetsDirectory: providerConfiguration["geoAssetsDirectory"] as? String,
            environment: .capture())
        let physicalTiming = NativeDiagnosticTimer()
        let observer = makePhysicalPathObserver()
        try watchdogQueue.sync {
            guard sessionAdmission.isCurrent(epoch) else { throw CancellationError() }
            _ = try endpointAdmission.begin(epoch)
            runtimeSource = source; physicalPath = nil; observedPhysicalPath = false
            selectedAttempt = 0; pathObserver?.cancel(); pathObserver = observer
        }
        observer.start { [weak self] path in
            self?.watchdogQueue.async { [weak self] in self?.physicalPathChanged(path, epoch: epoch) }
        }
        // Borrow from the existing 5 + 25 second budget during handover.
        // A healthy path resumes immediately. Keep all scoped and ownership
        // checks in the same observer and never submit a second VPN request.
        let pathStart = ProcessInfo.processInfo.systemUptime
        let snapshot = try await observer.initialSnapshot(deadline: pathStart + 15, onTimeout: { evidence in
            let detail: NativeDiagnosticMessage = "Physical network path timed out before VPN routes: preference=\(evidence.preferenceObserved) scoped=\(evidence.scopedObservations) satisfied=\(evidence.satisfiedObservations) ownershipKnown=\(evidence.ownershipKnown) selectable=\(evidence.selectablePath)"
            rememberTunnelLog(detail)
            tunnelLog.error(detail)
        })
        if physicalTiming.elapsedMilliseconds() >= 5000 {
            tunnelLog.info("Physical network path recovered during startup elapsedMs=\(physicalTiming.elapsedMilliseconds())")
        }
        rememberTunnelLog("Startup timing phase=physical-path elapsedMs=\(physicalTiming.elapsedMilliseconds())")
        guard sessionAdmission.isCurrent(epoch) else { throw CancellationError() }
        try watchdogQueue.sync {
            guard sessionAdmission.isCurrent(epoch), runtimeSource?.epoch == epoch else { throw CancellationError() }
            if !observedPhysicalPath { physicalPath = snapshot }
        }
        let preparationDeadline = min(pathStart + 30, ProcessInfo.processInfo.systemUptime + 25)
        var spec: RuntimeSpec
        do {
            let preparationTiming = NativeDiagnosticTimer()
            defer { rememberTunnelLog("Startup timing phase=initial-preparation elapsedMs=\(preparationTiming.elapsedMilliseconds())") }
            spec = try await prepareInitialRuntimeSpec(source, deadline: preparationDeadline)
        }
        catch {
            if error is CancellationError || !sessionAdmission.isCurrent(epoch) { throw CancellationError() }
            switch error {
            case TunnelXrayConfigPreparer.StartupError.endpointUnavailable:
                rememberTunnelLog("Tunnel endpoint DNS unavailable before route installation")
                throw tunnelError("Unable to resolve VPN transport endpoint")
            case TunnelXrayConfigPreparer.StartupError.invalidConfiguration:
                rememberTunnelLog("Tunnel configuration rejected before route installation")
                throw tunnelError("Unable to prepare tunnel configuration")
            default: throw error
            }
        }
        let armingToken = spec.token
        let fastArming = spec.discovery != nil
        rememberTunnelLog("Protected tunnel routes and virtual DNS installed")

        // Arm only the fully prepared startup, never an unresolved cold profile.
        let armingTiming = NativeDiagnosticTimer()
        try await withCheckedThrowingContinuation { (continuation: CheckedContinuation<Void, Error>) in
            TunnelOnDemandPolicy.enableForStart(configuration: configuration, armingReceipt: armingReceipt,
                isCancelled: { !self.sessionAdmission.isCurrent(epoch) || (!fastArming && !self.endpointAdmission.isCurrent(armingToken)) }) { result in
                switch result {
                case .success:
                    rememberTunnelLog("On-demand recovery policy applied: enabled=\(options.enableOnDemand)")
                    continuation.resume()
                case .failure:
                    rememberTunnelLog("Unable to arm on-demand recovery for tunnel session")
                    continuation.resume(throwing: self.tunnelError("Unable to enable VPN recovery; reconnect from the app"))
                }
            }
        }
        rememberTunnelLog("Startup timing phase=recovery-policy elapsedMs=\(armingTiming.elapsedMilliseconds()) generation=\(armingToken.generation)")
        if sessionAdmission.isCurrent(epoch), fastArming,
           (!endpointAdmission.isCurrent(spec.token) || !self.endpointSpecIsFresh(spec)) {
            cancelStartupDiscovery(epoch: epoch, token: spec.token)
            rememberTunnelLog("Initial DNS changed during profile arming; preparing full snapshot")
            do {
                spec = try await prepareInitialRuntimeSpec(source, deadline: preparationDeadline, allowFastDiscovery: false)
            } catch {
                if error is CancellationError || !sessionAdmission.isCurrent(epoch) { throw CancellationError() }
                throw tunnelError("Unable to complete VPN endpoint DNS discovery")
            }
        }
        let token = spec.token
        guard sessionAdmission.isCurrent(epoch), endpointAdmission.isCurrent(token), self.endpointSpecIsFresh(spec),
              endpointAdmission.commit(token) else { throw CancellationError() }

        if !startTunnelWatchdog(spec) {
            // A DNS callback may revoke the committed fast token just before
            // watchdog activation. It cannot correct a session not yet active;
            // reuse the single full-window handoff without repeating arming.
            guard sessionAdmission.isCurrent(epoch), spec.discovery != nil else { throw CancellationError() }
            cancelStartupDiscovery(epoch: epoch, token: spec.token)
            spec = try await prepareInitialRuntimeSpec(source, deadline: preparationDeadline, allowFastDiscovery: false)
            let fallbackToken = spec.token
            guard sessionAdmission.isCurrent(epoch), endpointAdmission.isCurrent(fallbackToken), self.endpointSpecIsFresh(spec),
                  endpointAdmission.commit(fallbackToken) else { throw CancellationError() }
            guard startTunnelWatchdog(spec) else { throw CancellationError() }
        }
        runtimeAdmitted = true
        // NE connected only means the routes are installed. The plugin
        // queries forwarding readiness before publishing CONNECTED.
        watchdogQueue.async { self.scheduleNativeRecovery(after: 0, epoch: epoch) }
        } catch {
            guard !runtimeAdmitted else { throw error }
            endpointAdmission.revoke(epoch)
            cancelStartupDiscovery(epoch: epoch)
            watchdogQueue.sync {
                if runtimeSource?.epoch == epoch {
                    pathObserver?.cancel(); pathObserver = nil
                    endpointPreparation?.task.cancel(); endpointPreparation = nil
                    runtimeSource = nil; physicalPath = nil
                }
            }
            // An explicit Stop may already have revoked this epoch. Cleanup is
            // still safe with no owner, but must not touch a newer same-ref start.
            let replaced = { self.sessionAdmission.currentEpoch.map { $0 != epoch } ?? false }
            if replaced() { throw CancellationError() }
            let cleanup = await withCheckedContinuation { continuation in
                TunnelOnDemandPolicy.rollbackFailedStart(configuration: configuration,
                    armingReceipt: armingReceipt, isCancelled: replaced) { continuation.resume(returning: $0) }
            }
            if case .failure(let cleanupError) = cleanup {
                if replaced() || (cleanupError as? TunnelOnDemandPolicy.Failure) == .profileChanged {
                    throw CancellationError()
                }
                rememberTunnelLog("Failed-start recovery cleanup could not be verified")
                throw tunnelError("Unable to verify VPN recovery cleanup; disconnect from the app")
            }
            throw error
        }
    }

    open override func stopTunnel(with reason: NEProviderStopReason, completionHandler: @escaping () -> Void) {
        #if FLUTTER_VLESS_ACCEPTANCE_TESTING && FLUTTER_VLESS_ACCEPTANCE_SESSION_DEADLINE
        let stoppedEpoch = revokeAcceptanceSessionDeadline()
        #else
        let stoppedEpoch = sessionAdmission.revoke()
        #endif
        cancelPendingSleep(epoch: stoppedEpoch)
        endpointAdmission.revoke(stoppedEpoch)
        forwardingLock.lock()
        let preparation = startupPreparation?.epoch == stoppedEpoch ? startupPreparation?.task : nil
        if startupPreparation?.epoch == stoppedEpoch { startupPreparation = nil }
        if forwardingEpoch == stoppedEpoch || sessionAdmission.currentEpoch == nil {
            forwardingReady = false
            forwardingEpoch = nil
            reasserting = false
        }
        forwardingLock.unlock()
        preparation?.cancel()
        cancelStartupDiscovery(epoch: stoppedEpoch)
        TunnelDebugStore.shared.append("Stopping Xray packet tunnel, reason=\(reason.rawValue)", persistImmediately: true)
        stopTunnelWatchdog(epoch: stoppedEpoch)
        let teardown = DispatchGroup()
        teardown.enter()
        if let configuration = protocolConfiguration as? NETunnelProviderProtocol {
            TunnelOnDemandPolicy.disableForUserStop(reason: reason, configuration: configuration) { result in
                switch result {
                case .success(.preservedForRecovery):
                    rememberTunnelLog("System stop preserves on-demand recovery")
                case .success:
                    rememberTunnelLog("User stop: on-demand recovery disabled")
                case .failure:
                    rememberTunnelLog("User stop: unable to disable on-demand recovery; use Disconnect in the app")
                }
                teardown.leave()
            }
        } else {
            teardown.leave()
        }
        teardown.enter()
        runtimeQueue.async {
            guard stoppedEpoch != nil || self.sessionAdmission.currentEpoch == nil else {
                teardown.leave()
                return
            }
            _ = self.stopNativeRuntime(ownedBy: stoppedEpoch)
            teardown.leave()
        }
        teardown.notify(queue: .main, execute: completionHandler)
    }

    private func setStartupPreparation(_ task: Task<TunnelPreparedConfig, Error>?, epoch: TunnelSessionAdmission.Epoch, token: TunnelEndpointPlanAdmission.Token) {
        forwardingLock.lock()
        let current = sessionAdmission.isCurrent(epoch) && endpointAdmission.isCurrent(token)
        if let task {
            if current { startupPreparation = (epoch, token, task) }
        } else if startupPreparation?.token == token { startupPreparation = nil }
        forwardingLock.unlock()
        if !current { task?.cancel() }
    }


    /// The provider retains discovery beyond the first DNS continuation. All
    /// cancellation runs outside the forwarding lock and is token conditional.
    private func setStartupDiscovery(_ discovery: TunnelEndpointDiscovery?, epoch: TunnelSessionAdmission.Epoch,
                                     token: TunnelEndpointPlanAdmission.Token, permit: InitialDiscoveryCorrectionPermit? = nil) {
        forwardingLock.lock()
        let current = sessionAdmission.isCurrent(epoch) && endpointAdmission.isCurrent(token)
        var obsolete: TunnelEndpointDiscovery? = nil
        var obsoletePermit: InitialDiscoveryCorrectionPermit? = nil
        if let discovery {
            if current {
                obsolete = startupDiscovery?.discovery
                obsoletePermit = startupDiscovery?.permit
                startupDiscovery = (epoch, token, discovery, permit)
            }
        } else if startupDiscovery?.epoch == epoch && startupDiscovery?.token == token {
            obsolete = startupDiscovery?.discovery
            obsoletePermit = startupDiscovery?.permit
            startupDiscovery = nil
        }
        forwardingLock.unlock()
        if obsolete !== discovery {
            obsolete?.cancel()
            if obsolete?.isInvalidated == true { obsoletePermit?.requireLegacy() }
        }
        if !current { discovery?.cancel() }
    }

    @discardableResult
    private func cancelStartupDiscovery(epoch: TunnelSessionAdmission.Epoch?, token: TunnelEndpointPlanAdmission.Token? = nil) -> TunnelEndpointDiscovery? {
        forwardingLock.lock()
        let matchesEpoch = startupDiscovery?.epoch == epoch || (epoch == nil && sessionAdmission.currentEpoch == nil)
        let obsolete: TunnelEndpointDiscovery?
        let permit: InitialDiscoveryCorrectionPermit?
        if matchesEpoch && (token == nil || startupDiscovery?.token == token) {
            obsolete = startupDiscovery?.discovery
            permit = startupDiscovery?.permit
            startupDiscovery = nil
        } else { obsolete = nil; permit = nil }
        forwardingLock.unlock()
        obsolete?.cancel()
        // Cancellation closes the invalidation latch before classification.
        // A concurrent real Remove/TTL cause must survive a later path event.
        if obsolete?.isInvalidated == true { permit?.requireLegacy() }
        return obsolete
    }

    private func makeStartupDiscovery(epoch: TunnelSessionAdmission.Epoch, token: TunnelEndpointPlanAdmission.Token,
                                      path: TunnelEndpointPath, deadline: TimeInterval, permit: InitialDiscoveryCorrectionPermit? = nil) -> TunnelEndpointDiscovery {
        TunnelEndpointDiscovery(path: path, deadline: deadline,
            isCurrent: { [weak self] in
                guard let self else { return false }
                return self.sessionAdmission.isCurrent(epoch) && self.endpointAdmission.isCurrent(token)
            }, event: { [weak self] message in
                let current = self?.sessionAdmission.isCurrent(epoch) == true && self?.endpointAdmission.isCurrent(token) == true
                rememberTunnelLog("Endpoint DNS generation=\(token.generation) current=\(current) \(message)")
            }, onInvalidated: { [weak self] in
                self?.invalidateStartupDiscovery(epoch: epoch, token: token, deadline: deadline, permit: permit)
            })
    }

    /// A selected-record removal/expiry before Core starts may retry only its
    /// own pending plan. An old DNS callback must never refresh a newer token.
    private func invalidateStartupDiscovery(epoch: TunnelSessionAdmission.Epoch, token: TunnelEndpointPlanAdmission.Token, deadline: TimeInterval, permit: InitialDiscoveryCorrectionPermit? = nil) {
        guard sessionAdmission.isCurrent(epoch), let replacement = try? endpointAdmission.refresh(ifCurrent: token) else { return }
        // Only a revocation that won its exact current token can tighten this
        // transaction. Do this before later path/owner guards can supersede it.
        permit?.requireLegacy()
        guard setForwardingNotReadyForDNS(epoch: epoch, replacement: replacement) else { return }
        rememberTunnelLog("Initial DNS selection invalidated generation=\(token.generation)")
        cancelStartupDiscovery(epoch: epoch, token: token)
        watchdogQueue.async { [weak self] in
            guard let self, self.sessionAdmission.isCurrent(epoch), self.endpointAdmission.isCurrent(replacement),
                  self.runtimeSpec?.token == token, self.sessionAdmission.permitsRuntime(epoch), self.physicalPath != nil else { return }
            guard let source = self.runtimeSource, source.epoch == epoch else { return }
            self.beginInitialDiscoveryCorrection(source, deadline: deadline)
        }
    }

    private func endpointSpecIsFresh(_ spec: RuntimeSpec) -> Bool {
        if spec.isFresh() { return true }
        if let discovery = spec.discovery, let deadline = spec.discoveryDeadline {
            _ = discovery.claimInitialInvalidationIfNeeded()
            // The atomic claim distinguishes an incomplete initial snapshot
            // from normal TTL expiry after collection. A renewed record can
            // also heal between the first read and this claim.
            if !discovery.isInvalidated { return spec.isFresh() }
            invalidateStartupDiscovery(epoch: spec.epoch, token: spec.token, deadline: deadline, permit: spec.correctionPermit)
        }
        return false
    }

    /// A superseded DNS callback cannot clear a replacement runtime's ready
    /// sample. All ready writes share this lock; token admission is checked
    /// inside it so a later successful runtime always wins publication order.
    private func setForwardingNotReadyForDNS(epoch: TunnelSessionAdmission.Epoch,
                                            replacement: TunnelEndpointPlanAdmission.Token) -> Bool {
        forwardingLock.lock(); defer { forwardingLock.unlock() }
        guard sessionAdmission.isCurrent(epoch), endpointAdmission.isCurrent(replacement) else { return false }
        forwardingEpoch = epoch; forwardingReady = false; reasserting = true
        return true
    }

    /// Local authentication can outlive a selected DNS record. Its old success
    /// must not publish ready after the initial DNS transaction was invalidated.
    private func setForwardingReadyFromHealth(_ ready: Bool, epoch: TunnelSessionAdmission.Epoch,
                                             discovery: TunnelEndpointDiscovery?) -> Bool {
        forwardingLock.lock(); defer { forwardingLock.unlock() }
        guard sessionAdmission.isCurrent(epoch), !ready || (sessionAdmission.permitsRuntime(epoch) && (discovery?.permitsForwardingReady ?? true)) else { return false }
        if ready && firstForwardingReadyEpoch != epoch {
            guard let token = endpointAdmission.committedToken, endpointAdmission.mayStart(token) else { return false }
        }
        forwardingEpoch = epoch; forwardingReady = ready; reasserting = !ready
        if ready { firstForwardingReadyEpoch = epoch }
        return true
    }

    /// Runs only on watchdogQueue. This completes the original Connect's DNS
    /// transaction; its private permit never enables user automatic reconnect.
    private func beginInitialDiscoveryCorrection(_ source: RuntimeSource, deadline: TimeInterval, allowFastDiscovery: Bool = false) {
        let epoch = source.epoch
        guard sessionAdmission.permitsRuntime(epoch), runtimeSource?.epoch == epoch, !watchdogSuspended else { return }
        let existingPermit = initialDiscoveryCorrection?.epoch == epoch ? initialDiscoveryCorrection?.permit : runtimeSpec?.correctionPermit
        let permit = existingPermit.flatMap { $0.epoch == epoch && $0.deadline == deadline ? $0 : nil }
            ?? InitialDiscoveryCorrectionPermit(epoch: epoch, deadline: deadline, allowFast: allowFastDiscovery)
        if !allowFastDiscovery { permit.requireLegacy() }
        if initialDiscoveryCorrection?.epoch == epoch { return }
        let id = UUID()
        rememberTunnelLog("Initial DNS correction begin")
        setForwardingReady(false, epoch: epoch)
        runtimeRecoveryInFlight = true
        let task = Task {
            do {
                while !permit.exhausted {
                    try Task.checkCancellation()
                    guard self.sessionAdmission.permitsRuntime(epoch), ProcessInfo.processInfo.systemUptime < deadline else { throw CancellationError() }
                    let snapshot = try self.watchdogQueue.sync { () throws -> (TunnelEndpointPlanAdmission.Token, TunnelEndpointPath)? in
                        guard self.initialDiscoveryCorrection?.id == id, self.runtimeSource?.epoch == epoch else { throw CancellationError() }
                        guard let raw = self.physicalPath, let token = self.endpointAdmission.currentToken else { return nil }
                        return (token, raw.rebased(generation: token.generation))
                    }
                    guard let (token, path) = snapshot else {
                        try await Task.sleep(nanoseconds: 100_000_000)
                        continue
                    }
                    let fast = permit.permitsFast
                    let discovery = fast ? self.makeStartupDiscovery(epoch: epoch, token: token, path: path, deadline: deadline, permit: permit) : nil
                    self.setStartupDiscovery(discovery, epoch: epoch, token: token, permit: fast ? permit : nil)
                    var retainDiscovery = false
                    defer { if !retainDiscovery { self.setStartupDiscovery(nil, epoch: epoch, token: token) } }
                    do {
                        let child = Task { try await self.prepareEndpointConfig(source, token: token, path: path, attempt: 0, deadline: deadline, discovery: discovery) }
                        self.setStartupPreparation(child, epoch: epoch, token: token)
                        defer { self.setStartupPreparation(nil, epoch: epoch, token: token) }
                        let prepared = try await child.value
                        guard self.sessionAdmission.permitsRuntime(epoch), self.endpointAdmission.isCurrent(token), !child.isCancelled else { throw CancellationError() }
                        guard discovery?.admitSelections(prepared.endpointSelections) ?? true else {
                            self.invalidateStartupDiscovery(epoch: epoch, token: token, deadline: deadline, permit: permit)
                            throw CancellationError()
                        }
                        // A winning TTL cause can tighten the mode while this
                        // fast child awaits DNS. Retry full collection without
                        // consuming an admission or terminating a valid config.
                        if fast && !permit.permitsFast { continue }
                        guard permit.admit(fast: fast) else {
                            if fast && !permit.exhausted { continue }
                            throw CancellationError()
                        }
                        guard let parsed = self.parseConfig(jsonData: prepared.data), prepared.endpointPath == path else {
                            throw TunnelXrayConfigPreparer.StartupError.invalidConfiguration
                        }
                        let spec = RuntimeSpec(source: source, prepared: prepared, token: token, path: path, port: parsed.inboundPort,
                                               discovery: discovery, discoveryDeadline: discovery == nil ? nil : deadline,
                                               correctionID: id, correctionPermit: permit, initialDeadline: deadline)
                        try await self.onRuntimeQueue { try self.checkEndpointPreflight(spec, prepared: prepared, source: source) }
                        try await self.endpointCommitQueue.submit { try await self.commitEndpointPlan(spec) }.value
                        let completed = self.watchdogQueue.sync {
                            guard self.initialDiscoveryCorrection?.id == id, self.sessionAdmission.permitsRuntime(epoch),
                                  self.endpointAdmission.isCurrent(token), self.endpointAdmission.ownsRuntime(token) else { return false }
                            self.runtimeRecoveryInFlight = false
                            let healthy = self.performTunnelHealthCheck(trigger: "initial-dns-correction", epoch: epoch)
                            self.runtimeRecoveryInFlight = !healthy
                            if healthy {
                                self.initialDiscoveryCorrection = nil
                                rememberTunnelLog("Initial DNS correction completed generation=\(token.generation)")
                            }
                            return healthy
                        }
                        if completed { retainDiscovery = true; return }
                        if self.endpointAdmission.isCurrent(token) {
                            throw self.tunnelError("VPN endpoint discovery correction did not become ready")
                        }
                    } catch {
                        guard self.sessionAdmission.permitsRuntime(epoch), !Task.isCancelled else { throw CancellationError() }
                        if !self.endpointAdmission.isCurrent(token), ProcessInfo.processInfo.systemUptime < deadline { continue }
                        throw error
                    }
                }
            } catch { }
            self.watchdogQueue.async {
                guard self.initialDiscoveryCorrection?.id == id, self.initialDiscoveryCorrection?.terminal == false else { return }
                guard self.sessionAdmission.isCurrent(epoch) else {
                    self.initialDiscoveryCorrection = nil
                    return
                }
                // Sleep interrupted this still-provisional Connect. Keep its
                // exact owner so Wake cannot silently enter ordinary recovery
                // or renew the initial transaction's deadline/admission budget.
                guard self.sessionAdmission.permitsRuntime(epoch), !self.watchdogSuspended else { return }
                self.initialDiscoveryCorrection?.terminal = true
                self.setForwardingReady(false, epoch: epoch)
                // Hold ordinary recovery until NetworkExtension acknowledges its
                // terminal stop. Explicit On Demand/Always-on policy is untouched.
                self.runtimeRecoveryInFlight = true
                rememberTunnelLog("Initial endpoint DNS correction failed; ending tunnel")
                self.cancelTunnelWithError(self.tunnelError("Unable to complete VPN endpoint DNS discovery"))
            }
        }
        initialDiscoveryCorrection = (epoch, id, deadline, permit, false, task)
    }

    /// Watchdog-owned teardown; the registered child is separately cancelled by
    /// Stop/path admission, and stale parents cannot clear replacement owners.
    private func cancelInitialDiscoveryCorrection(epoch: TunnelSessionAdmission.Epoch?, keepOwner: Bool = false) {
        guard let current = initialDiscoveryCorrection,
              current.epoch == epoch || (epoch == nil && sessionAdmission.currentEpoch == nil) else { return }
        if !keepOwner { initialDiscoveryCorrection = nil }
        current.task.cancel()
        forwardingLock.lock()
        let child = startupPreparation?.epoch == current.epoch ? startupPreparation?.task : nil
        if startupPreparation?.epoch == current.epoch { startupPreparation = nil }
        forwardingLock.unlock()
        child?.cancel()
    }

    /// Wake must not strand protected routes behind a canceled provisional
    /// correction. End only that original transaction; established leases and
    /// the caller's normal reconnect/On Demand policy retain existing behavior.
    private func endInterruptedInitialDiscoveryOnWake(epoch: TunnelSessionAdmission.Epoch) -> Bool {
        guard sessionAdmission.permitsRuntime(epoch), runtimeSpec?.epoch == epoch,
              runtimeSource?.epoch == epoch else { return false }
        let owner = initialDiscoveryCorrection?.epoch == epoch
        let unfinishedInitialStart = !hasPublishedInitialReady(epoch: epoch) && runtimeSpec?.initialDeadline != nil
        guard owner || runtimeSpec?.discovery?.isInvalidated == true || unfinishedInitialStart else { return false }
        if owner && initialDiscoveryCorrection?.terminal == true { return true }
        if owner {
            cancelInitialDiscoveryCorrection(epoch: epoch, keepOwner: true)
            initialDiscoveryCorrection?.terminal = true
        } else {
            let deadline = runtimeSpec?.discoveryDeadline ?? 0
            initialDiscoveryCorrection = (epoch, UUID(), deadline, InitialDiscoveryCorrectionPermit(epoch: epoch, deadline: deadline, allowFast: false), true, Task {})
        }
        runtimeRecoveryInFlight = true
        setForwardingReady(false, epoch: epoch)
        rememberTunnelLog("Sleep interrupted initial endpoint DNS discovery; ending tunnel")
        cancelTunnelWithError(tunnelError("VPN endpoint DNS discovery was interrupted by sleep"))
        return true
    }

    /// The OS has announced sleep but is still waiting for its completion.
    /// Only the existing DNS collection is drained; its deadline is never reset.
    private final class PendingSleep {
        let epoch: TunnelSessionAdmission.Epoch
        let token: TunnelEndpointPlanAdmission.Token
        let discovery: TunnelEndpointDiscovery
        var completions: [() -> Void]
        var task: Task<Void, Never>?
        init(epoch: TunnelSessionAdmission.Epoch, token: TunnelEndpointPlanAdmission.Token,
             discovery: TunnelEndpointDiscovery, completion: @escaping () -> Void) {
            self.epoch = epoch; self.token = token; self.discovery = discovery; completions = [completion]
        }
    }

    private func beginSleepAdmission(_ completion: @escaping () -> Void) {
        forwardingLock.lock()
        guard let epoch = sessionAdmission.currentEpoch else {
            forwardingLock.unlock(); completion(); return
        }
        if let pending = pendingSleep, pending.epoch == epoch {
            pending.completions.append(completion); forwardingLock.unlock(); return
        }
        guard sessionAdmission.permitsRuntime(epoch), pendingSleep == nil,
              let retained = startupDiscovery, retained.epoch == epoch,
              !retained.discovery.isInvalidated, retained.discovery.hasUnsealedSystemSelections else {
            finishSleepAdmission(epoch: epoch, completion: completion, lockHeld: true); return
        }
        let pending = PendingSleep(epoch: epoch, token: retained.token, discovery: retained.discovery, completion: completion)
        pendingSleep = pending
        pending.task = Task { [weak self, weak pending, discovery = retained.discovery] in
            do { try await discovery.waitForInitialSelectionsToSeal() } catch { }
            guard let self, let pending else { return }
            self.finishSleepAdmission(epoch: epoch, pending: pending)
        }
        forwardingLock.unlock()
    }

    /// Detachment and suspension share Wake's lock. Cancel only the captured
    /// discovery after unlocking, never a newer same-epoch path's discovery.
    private func finishSleepAdmission(epoch: TunnelSessionAdmission.Epoch, pending: PendingSleep? = nil,
                                      completion: (() -> Void)? = nil, lockHeld: Bool = false) {
        if !lockHeld { forwardingLock.lock() }
        if let pending, pendingSleep !== pending { forwardingLock.unlock(); return }
        let callbacks = pending?.completions ?? completion.map { [$0] } ?? []
        if let pending { pendingSleep = nil; pending.completions = []; pending.task = nil }
        if let pending, !endpointAdmission.isCurrent(pending.token) ||
            (startupDiscovery != nil && startupDiscovery?.discovery !== pending.discovery) {
            forwardingLock.unlock(); callbacks.forEach { $0() }; return
        }
        let suspended = sessionAdmission.isCurrent(epoch) && sessionAdmission.suspend(epoch)
        let discovery = suspended && startupDiscovery?.epoch == epoch ? startupDiscovery?.discovery : nil
        if suspended {
            _ = try? endpointAdmission.refresh(epoch)
            if startupDiscovery?.epoch == epoch { startupDiscovery = nil }
        }
        forwardingLock.unlock()
        discovery?.cancel()
        if suspended {
            watchdogQueue.async {
                guard self.sessionAdmission.isCurrent(epoch), !self.sessionAdmission.permitsRuntime(epoch) else { return }
                self.watchdogSuspended = true
                self.cancelInitialDiscoveryCorrection(epoch: epoch, keepOwner: true)
                self.endpointPreparation?.task.cancel(); self.endpointPreparation = nil
                self.runtimeRecoveryInFlight = false; self.watchdogPolicy.reset()
            }
        }
        callbacks.forEach { $0() }
    }

    /// Stop removes the exact pending callback owner. Task cancellation only
    /// removes its seal waiter; it never cancels a discovery retained by Wake.
    private func cancelPendingSleep(epoch: TunnelSessionAdmission.Epoch?) {
        forwardingLock.lock()
        guard let pending = pendingSleep, pending.epoch == epoch else { forwardingLock.unlock(); return }
        pendingSleep = nil
        let task = pending.task, callbacks = pending.completions
        pending.task = nil; pending.completions = []
        forwardingLock.unlock()
        task?.cancel(); callbacks.forEach { $0() }
    }


    private func makePhysicalPathObserver() -> TunnelPhysicalPathObserver {
        TunnelPhysicalPathObserver(excludedInterfaceIndex: { [weak self] in
            if #available(iOS 18.0, *) {
                return self?.virtualInterface.flatMap {
                    UInt32(exactly: $0.index).flatMap { $0 == 0 ? nil : $0 }
                }
            }
            return nil
        })
    }

    /// All observer state is watchdog-owned. A nil underlay invalidates pending
    /// work without inventing a family or disturbing a working old worker.
    private func physicalPathChanged(_ path: TunnelEndpointPath?, epoch: TunnelSessionAdmission.Epoch) {
        guard sessionAdmission.isCurrent(epoch), runtimeSource?.epoch == epoch else { return }
        let canonical = path?.rebased(generation: 0)
        observedPhysicalPath = true
        physicalPath = canonical
        selectedAttempt = 0
        endpointPreparation?.task.cancel()
        endpointPreparation = nil
        let revokedToken = endpointAdmission.currentToken
        _ = try? endpointAdmission.refresh(epoch)
        forwardingLock.lock()
        let obsolete = startupPreparation?.epoch == epoch && startupPreparation?.token == revokedToken ? startupPreparation?.task : nil
        if startupPreparation?.epoch == epoch && startupPreparation?.token == revokedToken { startupPreparation = nil }
        forwardingLock.unlock()
        obsolete?.cancel()
        let revokedDiscovery = cancelStartupDiscovery(epoch: epoch, token: revokedToken)
        runtimeRecoveryInFlight = initialDiscoveryCorrection?.epoch == epoch
        let awaitingInitialReady = !hasPublishedInitialReady(epoch: epoch)
        if let spec = runtimeSpec,
           spec.discovery?.isInvalidated == true || spec.discovery?.hasUnsealedSystemSelections == true ||
            (awaitingInitialReady && spec.initialDeadline != nil),
           let deadline = spec.discoveryDeadline ?? spec.initialDeadline,
           let source = runtimeSource, sessionAdmission.permitsRuntime(epoch) {
            setForwardingReady(false, epoch: epoch)
            // Classify the actual revoked child after cancellation, not the
            // possibly older committed runtime's discovery before that latch.
            let lease = revokedDiscovery ?? spec.discovery
            if lease?.isInvalidated == true { initialDiscoveryCorrection?.permit.requireLegacy(); spec.correctionPermit?.requireLegacy() }
            if initialDiscoveryCorrection?.epoch == epoch { return }
            let fast = lease?.isInvalidated != true &&
                (lease?.hasUnsealedSystemSelections == true || awaitingInitialReady)
            beginInitialDiscoveryCorrection(source, deadline: deadline, allowFastDiscovery: fast)
            return
        }
        if initialDiscoveryCorrection?.epoch != epoch, runtimeSpec != nil, canonical != nil, sessionAdmission.permitsRuntime(epoch) {
            refreshEndpointPlan(after: 0, epoch: epoch, rotate: false)
        }
    }

    /// Before any preference arming attempt, a bounded transaction may discard
    /// a superseded lookup/check/settings result and prepare the original source
    /// again. Incomplete superseded DNS work is canceled without consuming one
    /// of three admitted preflight/settings attempts; the shared deadline still
    /// bounds path churn. Exact settings are reused through the FIFO cache.
    private func prepareInitialRuntimeSpec(_ source: RuntimeSource, deadline: TimeInterval = ProcessInfo.processInfo.systemUptime + 25,
                                           allowFastDiscovery: Bool = true) async throws -> RuntimeSpec {
        let epoch = source.epoch
        // Fast completed plans have their own two-slot allowance. If rapid
        // path updates supersede them, the original full-window algorithm
        // retains its complete three-slot budget inside the same deadline.
        var fastAdmissions = 0
        var legacyAdmissions = 0
        let correctionPermit = InitialDiscoveryCorrectionPermit(epoch: epoch, deadline: deadline, allowFast: allowFastDiscovery)
        while legacyAdmissions < 3 {
            try Task.checkCancellation()
            guard sessionAdmission.isCurrent(epoch), ProcessInfo.processInfo.systemUptime < deadline else { throw CancellationError() }
            let (token, path) = try watchdogQueue.sync { () throws -> (TunnelEndpointPlanAdmission.Token, TunnelEndpointPath) in
                guard sessionAdmission.isCurrent(epoch), runtimeSource?.epoch == epoch,
                      let raw = physicalPath, let current = endpointAdmission.currentToken else {
                    throw TunnelXrayConfigPreparer.StartupError.endpointUnavailable
                }
                return (current, raw.rebased(generation: current.generation))
            }
            let fast = allowFastDiscovery && fastAdmissions < 2
            let discovery = fast ? makeStartupDiscovery(epoch: epoch, token: token, path: path, deadline: deadline) : nil
            setStartupDiscovery(discovery, epoch: epoch, token: token)
            var retainDiscovery = false
            defer { if !retainDiscovery { setStartupDiscovery(nil, epoch: epoch, token: token) } }
            do {
                let preparation = Task { try await self.prepareEndpointConfig(source, token: token, path: path, attempt: 0,
                                                                               deadline: deadline, discovery: discovery) }
                setStartupPreparation(preparation, epoch: epoch, token: token)
                defer { setStartupPreparation(nil, epoch: epoch, token: token) }
                let prepared = try await preparation.value
                guard sessionAdmission.isCurrent(epoch), endpointAdmission.isCurrent(token), !preparation.isCancelled else { throw CancellationError() }
                guard discovery?.admitSelections(prepared.endpointSelections) ?? true else {
                    invalidateStartupDiscovery(epoch: epoch, token: token, deadline: deadline)
                    throw CancellationError()
                }
                if fast { fastAdmissions += 1 } else { legacyAdmissions += 1 }
                guard prepared.endpointPath == path, let parsed = parseConfig(jsonData: prepared.data) else {
                    throw TunnelXrayConfigPreparer.StartupError.invalidConfiguration
                }
                let spec = RuntimeSpec(source: source, prepared: prepared, token: token, path: path, port: parsed.inboundPort,
                                       discovery: discovery, discoveryDeadline: discovery == nil ? nil : deadline,
                                       correctionPermit: correctionPermit, initialDeadline: deadline)
                try await onRuntimeQueue { try self.checkEndpointPreflight(spec, prepared: prepared, source: source) }
                guard sessionAdmission.isCurrent(epoch), endpointAdmission.isCurrent(token), self.endpointSpecIsFresh(spec) else { throw CancellationError() }
                try await endpointCommitQueue.submit {
                    guard self.sessionAdmission.isCurrent(epoch), self.endpointAdmission.isCurrent(token), self.endpointSpecIsFresh(spec) else { throw CancellationError() }
                    try await self.installProtectedSettings(spec)
                    guard self.sessionAdmission.isCurrent(epoch), self.endpointAdmission.isCurrent(token), self.endpointSpecIsFresh(spec) else { throw CancellationError() }
                    discovery?.noteProtectedSettingsInstalled()
                }.value
                retainDiscovery = true
                return spec
            } catch {
                guard sessionAdmission.isCurrent(epoch), !Task.isCancelled else { throw CancellationError() }
                // Retry only a superseded plan, never a rejected current config.
                if !endpointAdmission.isCurrent(token), ProcessInfo.processInfo.systemUptime < deadline {
                    await Task.yield()
                    continue
                }
                throw error
            }
        }
        throw TunnelXrayConfigPreparer.StartupError.endpointUnavailable
    }
    private func prepareEndpointConfig(_ source: RuntimeSource, token: TunnelEndpointPlanAdmission.Token,
                                       path: TunnelEndpointPath, attempt: UInt64, deadline: TimeInterval = ProcessInfo.processInfo.systemUptime + 25,
                                       discovery: TunnelEndpointDiscovery? = nil) async throws -> TunnelPreparedConfig {
        let current = { self.sessionAdmission.isCurrent(source.epoch) && self.endpointAdmission.isCurrent(token) }
        let preparationTiming = NativeDiagnosticTimer()
        defer { rememberTunnelLog("Startup timing phase=endpoint-plan elapsedMs=\(preparationTiming.elapsedMilliseconds()) generation=\(token.generation) current=\(current())") }
        rememberTunnelLog("Startup timing phase=endpoint-plan-begin generation=\(token.generation) current=\(current())")
        guard current() else { throw CancellationError() }
        let prepared = try await TunnelXrayConfigPreparer.prepareForStartup(jsonData: source.config,
            credentials: source.credentials, routingIntent: source.routingIntent,
            tcpPortAvailable: LocalProxyAccessPolicy.isTCPPortAvailable, environmentSnapshot: source.environment,
            endpointPath: path, selectedAttempt: attempt, resolveCandidates: { host in
                guard current() else { throw CancellationError() }
                let values: TunnelEndpointCandidates
                if let discovery { values = try await discovery.resolveCandidates(host) }
                else {
                    values = try await TunnelEndpointResolver.resolveCandidates(host, on: path, deadline: deadline,
                        isCurrent: current, event: { message in
                            rememberTunnelLog("Endpoint DNS generation=\(token.generation) current=\(current()) \(message)")
                        })
                }
                guard current() else { throw CancellationError() }
                return values
            }, isCurrent: current, attempts: 1)
        guard current(), prepared.endpointPath == path else { throw CancellationError() }
        return prepared
    }

    private func checkEndpointPreflight(_ spec: RuntimeSpec, prepared: TunnelPreparedConfig, source: RuntimeSource) throws {
        let preflightTiming = NativeDiagnosticTimer()
        defer { rememberTunnelLog("Startup timing phase=core-preflight elapsedMs=\(preflightTiming.elapsedMilliseconds()) generation=\(spec.token.generation) current=\(endpointAdmission.isCurrent(spec.token))") }
        guard sessionAdmission.isCurrent(spec.epoch), endpointAdmission.isCurrent(spec.token), self.endpointSpecIsFresh(spec) else { throw CancellationError() }
        try ManagedServiceAssetPolicy.validate(prepared.data, directory: source.geoAssetsDirectory, geodataCapability: FLVlessCoreGeodataLifetimeCapability(), xdriveCapability: FLVlessCoreXdriveLifetimeCapability())
        if (spec.selections.contains(where: { !$0.selected.address.isLoopback }) ||
            TunnelDNSPolicy.requiresPhysicalInterfaceBinding(in: prepared.data)),
           FLVlessCoreDarwinInterfaceBindingCapability() != 1 {
            throw tunnelError("Xray runtime lacks physical interface binding; update the runtime")
        }
        guard (source.routingIntent == nil) == (prepared.routingEnvelope == nil),
              TunnelDNSPolicy.allowsRouteExclusions(spec.bootstrapAddresses.filter { isIPv4Literal($0) }.map { "\($0)/32" }) else {
            throw NativeRoutingSpecError.invalidIntent
        }
        if prepared.routingEnvelope != nil || FLVlessHasCorePreflight() {
            var assetError: NSError?
            guard XRaySetAssetLocation(source.geoAssetsDirectory ?? "", &assetError) else {
                throw tunnelError("Xray asset configuration failed before route installation")
            }
            if let envelope = prepared.routingEnvelope {
                try NativeRoutingSpec.check(envelope, capability: FLVlessCoreRoutingCapability, check: FLVlessCheckCoreRoutingPrivate)
            } else { try CorePreflightPolicy.validate(prepared.data, check: FLVlessCheckCorePrivate) }
        }
        guard sessionAdmission.isCurrent(spec.epoch), endpointAdmission.isCurrent(spec.token), self.endpointSpecIsFresh(spec) else { throw CancellationError() }
    }

    private func protectedNetworkSettings(_ spec: RuntimeSpec) -> NEPacketTunnelNetworkSettings {
        let settings = NEPacketTunnelNetworkSettings(tunnelRemoteAddress: "254.1.1.1")
        settings.mtu = NSNumber(value: tunnelMTU)
        let ipv4 = NEIPv4Settings(addresses: ["10.0.85.2"], subnetMasks: ["255.255.255.0"])
        ipv4.includedRoutes = [NEIPv4Route.default(), NEIPv4Route(destinationAddress: TunnelDNSPolicy.virtualServer, subnetMask: "255.255.255.255")]
        ipv4.excludedRoutes = buildIPv4ExcludedRoutes(serverAddresses: spec.bootstrapAddresses.filter { isIPv4Literal($0) })
        settings.ipv4Settings = ipv4
        settings.ipv6Settings = TunnelIPv6Policy.networkSettings(proxyAddresses: spec.bootstrapAddresses)
        let dns = NEDNSSettings(servers: dnsServers)
        dns.matchDomains = [""]
        settings.dnsSettings = dns
        return settings
    }

    /// Called only by the FIFO commit queue. An opaque native path event must
    /// still re-resolve and preflight; identical installed settings need no new
    /// NE write that could generate another opaque path callback. A successful
    /// stale callback still describes installed state; a failed one is unknown.
    private func installProtectedSettings(_ spec: RuntimeSpec) async throws {
        let key = ProtectedSettingsKey(spec)
        guard installedSettingsKey != key else { return }
        let settingsTiming = NativeDiagnosticTimer()
        defer { rememberTunnelLog("Startup timing phase=network-settings elapsedMs=\(settingsTiming.elapsedMilliseconds()) generation=\(spec.token.generation) current=\(endpointAdmission.isCurrent(spec.token))") }
        do {
            try await setTunnelNetworkSettings(protectedNetworkSettings(spec))
            installedSettingsKey = key
        } catch {
            installedSettingsKey = nil
            throw error
        }
    }

    private func onRuntimeQueue<Value>(_ operation: @escaping () throws -> Value) async throws -> Value {
        try await withCheckedThrowingContinuation { continuation in
            runtimeQueue.async {
                do { continuation.resume(returning: try operation()) }
                catch { continuation.resume(throwing: error) }
            }
        }
    }

    /// Lookup and final Core check run while the committed worker keeps serving.
    /// Only a validated candidate enters the FIFO drain/settings/start boundary.
    private func refreshEndpointPlan(after delay: TimeInterval, epoch: TunnelSessionAdmission.Epoch, rotate: Bool) {
        guard sessionAdmission.permitsRuntime(epoch), !watchdogSuspended, !runtimeRecoveryInFlight,
              let source = runtimeSource, source.epoch == epoch, let rawPath = physicalPath else { return }
        guard runtimeSpec?.discovery?.isInvalidated != true else { return }
        guard !recoveryExhausted, (!initialRuntimeAttempted && recoveryFailures == 0) || nativeOptions.mayRetry(failures: recoveryFailures) else {
            recoveryExhausted = true
            if !hevLifecycle.isRunning { setForwardingReady(false, epoch: epoch) }
            return
        }
        guard let token = try? endpointAdmission.refresh(epoch) else { return }
        cancelStartupDiscovery(epoch: epoch)
        if rotate {
            guard selectedAttempt < UInt64.max else { recoveryExhausted = true; return }
            selectedAttempt += 1
        }
        let attempt = selectedAttempt
        let failuresBeforePreparation = recoveryFailures
        let wait = max(delay, nativeOptions.retryDelay(failures: recoveryFailures))
        let path = rawPath.rebased(generation: token.generation)
        endpointPreparation?.task.cancel()
        runtimeRecoveryInFlight = true
        let task = Task {
            var succeeded = false
            var consumesPreparationBudget = false
            do {
                if wait > 0 { try await Task.sleep(nanoseconds: UInt64(min(wait, 300) * 1_000_000_000)) }
                guard self.sessionAdmission.permitsRuntime(epoch), self.endpointAdmission.isCurrent(token) else { throw CancellationError() }
                let prepared = try await self.prepareEndpointConfig(source, token: token, path: path, attempt: attempt)
                guard let parsed = self.parseConfig(jsonData: prepared.data), prepared.endpointPath == path else {
                    throw TunnelXrayConfigPreparer.StartupError.invalidConfiguration
                }
                let spec = RuntimeSpec(source: source, prepared: prepared, token: token, path: path, port: parsed.inboundPort)
                try await self.onRuntimeQueue { try self.checkEndpointPreflight(spec, prepared: prepared, source: source) }
                guard self.sessionAdmission.permitsRuntime(epoch), self.endpointAdmission.isCurrent(token), self.endpointSpecIsFresh(spec) else { throw CancellationError() }
                try await self.endpointCommitQueue.submit {
                    try await self.commitEndpointPlan(spec)
                }.value
                succeeded = true
            } catch {
                // A superseded error cannot clear readiness or retry a newer plan.
                consumesPreparationBudget = !(error is CancellationError) && !(error is EndpointTransitionFailure)
                if self.sessionAdmission.permitsRuntime(epoch), self.endpointAdmission.isCurrent(token) {
                    rememberTunnelLog("Endpoint refresh failed; retaining protected tunnel state")
                }
            }
            let success = succeeded
            let countPreparationFailure = consumesPreparationBudget
            self.watchdogQueue.async {
                guard self.sessionAdmission.isCurrent(epoch), self.endpointAdmission.isCurrent(token) else { return }
                self.endpointPreparation = nil
                self.runtimeRecoveryInFlight = false
                guard self.sessionAdmission.permitsRuntime(epoch), !self.watchdogSuspended else { return }
                if success { self.performTunnelHealthCheck(trigger: "endpoint-refresh", epoch: epoch) }
                else {
                    // Include failed lookup/preflight attempts in the same finite
                    // recovery budget, rather than spinning forever before Core.
                    if countPreparationFailure && self.recoveryFailures == failuresBeforePreparation { self.recoveryFailures += 1 }
                    self.refreshEndpointPlan(after: 3, epoch: epoch, rotate: true)
                }
            }
        }
        endpointPreparation = (token, task)
    }

    private func commitEndpointPlan(_ spec: RuntimeSpec) async throws {
        let current = { self.sessionAdmission.permitsRuntime(spec.epoch) &&
            self.endpointAdmission.isCurrent(spec.token) && self.endpointSpecIsFresh(spec) }
        guard current() else { throw CancellationError() }
        let oldToken = endpointAdmission.committedToken
        // Readiness changes only after successful candidate preparation/preflight.
        let drained = try await onRuntimeQueue {
            guard current() else { throw CancellationError() }
            self.setForwardingReady(false, epoch: spec.epoch)
            return self.stopNativeRuntime(ownedBy: spec.epoch, token: oldToken)
        }
        guard current() else { throw CancellationError() }
        guard drained else { throw EndpointTransitionFailure.drainPending }
        // No nil settings window. Await the exact callback before the next plan
        // can install routes, even when this plan was superseded while saving.
        try await installProtectedSettings(spec)
        guard current(), endpointAdmission.commit(spec.token) else { throw CancellationError() }
        spec.discovery?.noteProtectedSettingsInstalled()
        watchdogQueue.sync {
            runtimeSpec = spec; watchdogInboundPort = spec.port; watchdogInboundHealthy = false
        }
        do {
            try await onRuntimeQueue {
                guard current() else { throw CancellationError() }
                try self.startNativeRuntime(spec)
            }
        } catch {
            _ = try? await onRuntimeQueue { self.stopNativeRuntime(ownedBy: spec.epoch, token: spec.token) }
            throw error
        }
        guard current() else { throw CancellationError() }
    }

    private func isStartupStopped() -> Bool { sessionAdmission.currentEpoch == nil }

    private func startNativeRuntime(_ spec: RuntimeSpec) throws {
        let nativeTiming = NativeDiagnosticTimer()
        defer { rememberTunnelLog("Startup timing phase=native-runtime elapsedMs=\(nativeTiming.elapsedMilliseconds()) generation=\(spec.token.generation)") }
        // Commit the attempt at the last pre-Core admission boundary, after
        // the old runtime drained. Sleep-cancelled work consumes no budget.
        let admitted = watchdogQueue.sync {
            guard sessionAdmission.permitsRuntime(spec.epoch), runtimeSpec?.token == spec.token,
                  endpointAdmission.mayStart(spec.token), self.endpointSpecIsFresh(spec), !watchdogSuspended else { return false }
            let initial = !initialRuntimeAttempted
            let correction = spec.correctionID.map { id in
                initialDiscoveryCorrection?.id == id && initialDiscoveryCorrection?.epoch == spec.epoch &&
                    initialDiscoveryCorrection?.terminal == false &&
                    ProcessInfo.processInfo.systemUptime < (initialDiscoveryCorrection?.deadline ?? 0)
            } ?? false
            guard initial || correction || (!recoveryExhausted && nativeOptions.mayRetry(failures: recoveryFailures)) else { return false }
            if initial { initialRuntimeAttempted = true }
            else if !correction { recoveryFailures += 1 }
            return true
        }
        guard admitted else { throw CancellationError() }
        nativeRuntimeEpoch = spec.epoch
        nativeRuntimeToken = spec.token
        try startXRay(xrayConfig: spec.config, geoAssetsDirectory: spec.geoAssetsDirectory,
                      routingMetadata: spec.routingMetadata, options: spec.options, managedInboundTag: spec.managedInboundTag)
        guard sessionAdmission.permitsRuntime(spec.epoch), endpointAdmission.mayStart(spec.token), self.endpointSpecIsFresh(spec) else { throw CancellationError() }
        try startSocks5Tunnel(serverPort: spec.port, credentials: spec.credentials, epoch: spec.epoch, token: spec.token)
        if let discovery = spec.discovery, !discovery.finishAdmission() {
            invalidateStartupDiscovery(epoch: spec.epoch, token: spec.token, deadline: spec.discoveryDeadline ?? ProcessInfo.processInfo.systemUptime, permit: spec.correctionPermit)
            throw CancellationError()
        }
        guard sessionAdmission.permitsRuntime(spec.epoch), endpointAdmission.mayStart(spec.token), self.endpointSpecIsFresh(spec) else { throw CancellationError() }
    }

    /// Runs on runtimeQueue. A blocked native quit must not stall NE teardown.
    private func stopNativeRuntime(ownedBy epoch: TunnelSessionAdmission.Epoch? = nil, token: TunnelEndpointPlanAdmission.Token? = nil) -> Bool {
        // A delayed teardown from an old session cannot stop a newer runtime.
        if let epoch, let running = nativeRuntimeEpoch, running != epoch { return false }
        if let token, let running = nativeRuntimeToken, running != token { return false }
        var stopped = true
        if hasStartedHEV {
            requestHEVStop()
            stopped = hevLifecycle.waitForExit(timeout: hevShutdownTimeoutSeconds)
            if let signal = hevStopSignal,
               signal.wait(timeout: .now() + hevShutdownTimeoutSeconds) != .success {
                stopped = false
            }
        }
        stopXRay()
        if stopped { nativeRuntimeEpoch = nil; nativeRuntimeToken = nil }
        if !stopped { rememberTunnelLog("Native shutdown pending; protected traffic remains blocked") }
        return stopped
    }

    /// Runs on watchdogQueue. Keep the NE routes/DNS installed during recovery.
    private func scheduleNativeRecovery(after delay: TimeInterval, epoch: TunnelSessionAdmission.Epoch) {
        guard sessionAdmission.permitsRuntime(epoch), !watchdogSuspended, !runtimeRecoveryInFlight,
              let spec = runtimeSpec, spec.epoch == epoch else { return }
        guard !initialRuntimeAttempted else {
            refreshEndpointPlan(after: delay, epoch: epoch, rotate: true)
            return
        }
        runtimeRecoveryInFlight = true
        runtimeQueue.asyncAfter(deadline: .now() + delay) {
            var started = false
            defer {
                let success = started
                self.watchdogQueue.async {
                    guard self.sessionAdmission.isCurrent(epoch), self.runtimeSpec?.token == spec.token,
                          self.initialDiscoveryCorrection?.epoch != epoch, self.runtimeSpec?.discovery?.isInvalidated != true else { return }
                    self.runtimeRecoveryInFlight = false
                    guard self.sessionAdmission.permitsRuntime(epoch), !self.watchdogSuspended else { return }
                    if success { self.performTunnelHealthCheck(trigger: "native-start", epoch: epoch) }
                    else { self.refreshEndpointPlan(after: 3, epoch: epoch, rotate: true) }
                }
            }
            guard self.sessionAdmission.permitsRuntime(epoch), self.endpointAdmission.mayStart(spec.token), self.endpointSpecIsFresh(spec) else { return }
            // A previous explicit session may still be draining on this queue.
            guard self.stopNativeRuntime() else { return }
            guard self.sessionAdmission.permitsRuntime(epoch), self.endpointAdmission.mayStart(spec.token), self.endpointSpecIsFresh(spec) else { return }
            do { try self.startNativeRuntime(spec); started = true }
            catch is CancellationError { _ = self.stopNativeRuntime(ownedBy: epoch, token: spec.token) }
            catch {
                rememberTunnelLog("Native restart failed; protected traffic remains blocked")
                _ = self.stopNativeRuntime(ownedBy: epoch, token: spec.token)
            }
        }
    }

    #if FLUTTER_VLESS_ACCEPTANCE_TESTING
    // Acceptance-only fault boundary. Read watchdog state on its owner queue;
    // the HEV lifecycle and forwarding accessors provide their own locking.
    private func acceptanceCoreLossIsSafe() -> Bool {
        !watchdogSuspended && !runtimeRecoveryInFlight && !recoveryExhausted
            && recoveryCheck == nil && watchdogPolicy.consecutiveFailures == 0
            && initialRuntimeAttempted && runtimeSpec != nil && watchdogInboundPort != nil
            && watchdogInboundHealthy && nativeOptions.reconnectEnabled
            && nativeOptions.onDemand == "disabled" && !nativeOptions.enableOnDemand
            && !isStartupStopped() && !hevLifecycle.isStopRequested && isForwardingReady()
    }

    private func acceptanceStopCore(completionHandler: ((Data?) -> Void)?) {
        guard let reply = completionHandler else { return }
        watchdogQueue.async {
            guard !self.acceptanceCoreLossUsed && self.acceptanceCoreLossIsSafe() else {
                reply(Data("acceptance-rejected".utf8))
                return
            }
            self.acceptanceCoreLossUsed = true
            let epoch = self.runtimeSpec?.epoch
            self.runtimeQueue.async {
                // Recovery only schedules asynchronously onto runtimeQueue, so
                // this validation cannot form a watchdog/runtime queue cycle.
                let current = self.watchdogQueue.sync {
                    self.runtimeSpec?.epoch == epoch && self.acceptanceCoreLossIsSafe()
                }
                guard current && self.hasStartedHEV && !self.isStartupStopped() else {
                    reply(Data("acceptance-stale".utf8))
                    return
                }
                // Keep HEV, TUN, routes and readiness/retry state untouched. Only
                // the ordinary watchdog may detect and recover this worker loss.
                // No lock or synchronous watchdog operation encloses Core stop.
                self.stopXRay()
                rememberTunnelLog("Acceptance worker-loss injection: Core stopped")
                reply(Data("acceptance-core-stopped".utf8))
            }
        }
    }
    #endif

    open override func handleAppMessage(_ messageData: Data, completionHandler: ((Data?) -> Void)?) {
        #if FLUTTER_VLESS_ACCEPTANCE_TESTING
        if messageData == Data("acceptance-stop-core".utf8) {
            acceptanceStopCore(completionHandler: completionHandler)
            return
        }
        #endif
        if let message = String(data: messageData, encoding: .utf8) {
            if message == "xray_runtime_state" {
                completionHandler?(Data((isForwardingReady() ? "ready" : "recovering").utf8))
            } else if (message == "xray_traffic"){
                logTrafficStats(context: "poll")
                let stats = Socks5Tunnel.stats
                completionHandler?("\(stats.up.bytes),\(stats.down.bytes)".data(using: .utf8))
            } else if (message == "xray_debug" || message == NativeLogPrivacy.snapshotCommand) {
                // This bridge is intentionally part of the runtime API used by
                // smoke tests and manual Xcode runs. It is the fastest way to
                // compare TCP/Reality and XHTTP behavior without attaching LLDB
                // to the extension process separately.
                var snapshot = TunnelDebugStore.shared.snapshot()
                snapshot += "\nHEV diagnostic file bytes=\(hevLogSizeBytes()); raw contents omitted"
                completionHandler?(snapshot.data(using: .utf8))
            } else if message == PrivateBalancerDiagnostics.snapshotCommand {
                guard isForwardingReady(), nativeOptions.diagnosticsEnabled, nativeOptions.recordBalancerSelections else {
                    completionHandler?(nil)
                    return
                }
                let data = Data(FLVlessReadCoreBalancerDiagnostics().utf8)
                let snapshot = PrivateBalancerDiagnostics.snapshot(data,
                    maxBytes: nativeOptions.diagnosticsMaxBytes, maxLines: nativeOptions.diagnosticsMaxLines)
                completionHandler?(isForwardingReady() ? Data(snapshot.utf8) : nil)
            }else if (message.hasPrefix("xray_delay")){
                let rawURL = String(message.dropFirst(10))
                watchdogQueue.async {
                    guard self.isForwardingReady(), let spec = self.runtimeSpec,
                          let url = URL(string: rawURL) else {
                        completionHandler?(Data("-1".utf8))
                        return
                    }
                    LocalProxyDelayClient.measure(url: url, port: spec.port, credentials: spec.credentials) { delay in
                        completionHandler?(Data("\(delay)".utf8))
                    }
                }
            }
            else{
                tunnelLog.info("Echoing unknown provider message: \(message, privacy: .public)")
                completionHandler?(messageData)
            }

        }else{
            tunnelLog.warning("Received non-UTF8 provider message bytes=\(messageData.count, privacy: .public)")
            completionHandler?(messageData)
        }
    }

    open override func sleep(completionHandler: @escaping () -> Void) {
        rememberTunnelLog("Packet tunnel sleep; preparing watchdog suspension")
        tunnelLog.info("Packet tunnel sleep")
        beginSleepAdmission(completionHandler)
    }

    open override func wake() {
        rememberTunnelLog("Packet tunnel wake; scheduling health check")
        tunnelLog.info("Packet tunnel wake")
        // Admission follows callback entry order, independently of a blocked
        // watchdog queue. Queued work only mirrors the latest sleep/wake state.
        forwardingLock.lock()
        if let pending = pendingSleep, sessionAdmission.isCurrent(pending.epoch) {
            pendingSleep = nil
            let task = pending.task, callbacks = pending.completions
            pending.task = nil; pending.completions = []
            forwardingLock.unlock()
            task?.cancel(); callbacks.forEach { $0() }
            return
        }
        guard let epoch = sessionAdmission.currentEpoch, !sessionAdmission.permitsRuntime(epoch), sessionAdmission.resume(epoch) else {
            forwardingLock.unlock(); return
        }
        _ = try? endpointAdmission.refresh(epoch)
        forwardingLock.unlock()
        watchdogQueue.async {
            guard self.sessionAdmission.permitsRuntime(epoch), self.runtimeSpec?.epoch == epoch else { return }
            self.watchdogSuspended = false
            if self.endInterruptedInitialDiscoveryOnWake(epoch: epoch) { return }
            self.endpointPreparation?.task.cancel()
            self.endpointPreparation = nil
            self.runtimeRecoveryInFlight = false
            self.watchdogPolicy.reset()
            self.refreshEndpointPlan(after: 0, epoch: epoch, rotate: false)
        }
    }

    private func requestHEVStop() {
        let shouldSignal = hevLifecycle.requestStop()
        // HEV 2.15 quit waits for its event descriptor. After run has returned
        // that descriptor is gone, so signalling an exited worker would hang.
        if shouldSignal {
            // The native worker may also exit between the state check and the
            // signal. Never let HEV's blocking quit stall NE's teardown callback.
            let signal = DispatchGroup()
            signal.enter()
            hevStopSignal = signal
            DispatchQueue.global(qos: .utility).async {
                defer { signal.leave() }
                if !self.hevLifecycle.waitForExit(timeout: 0) { Socks5Tunnel.quit() }
            }
        }
    }

    private func startSocks5Tunnel(serverPort port: Int, credentials: LocalProxyCredentials, epoch: TunnelSessionAdmission.Epoch, token: TunnelEndpointPlanAdmission.Token) throws {
        guard sessionAdmission.permitsRuntime(epoch), endpointAdmission.mayStart(token) else { throw CancellationError() }
        // HEV is the tun2socks bridge: it reads IP packets from NetworkExtension
        // and forwards them into the local SOCKS inbound opened by Xray.
        // Xray alone can start successfully while user traffic still cannot
        // leave the device; HEV logs close that gap during real-device tests.
        let logDirectory = TunnelDebugStore.shared.logDirectoryURL()
            ?? FileManager.default.temporaryDirectory
        try TunnelHEVLogPolicy.removeLegacyLogs(
            appGroupDirectory: TunnelDebugStore.shared.logDirectoryURL(),
            temporaryDirectory: FileManager.default.temporaryDirectory,
            workerStopped: !hasStartedHEV || hevLifecycle.waitForExit(timeout: 0)
        )
        let logURL = logDirectory.appendingPathComponent(TunnelHEVLogPolicy.filename)
        hevLogURL = logURL
        try? TunnelFileLog.trimIfNeeded(logURL)
        try? TunnelFileLog.append(
            "--- HEV session started \(ISO8601DateFormatter().string(from: Date())) ---",
            to: logURL,
            maxFileBytes: 512 * 1024,
            retainedBytes: 256 * 1024
        )
        let config = TunnelHEVConfiguration.make(port: port, credentials: credentials, mtu: tunnelMTU, logURL: logURL)
        rememberTunnelLog("Starting HEV socks5 tunnel on 127.0.0.1:\(port), log=\(logURL.path)")
        tunnelLog.info("Starting HEV socks5 tunnel on 127.0.0.1:\(port, privacy: .public), mtu \(tunnelMTU, privacy: .public)")
        guard sessionAdmission.permitsRuntime(epoch), endpointAdmission.mayStart(token) else { throw CancellationError() }
        hasStartedHEV = true
        hevLifecycle.beginStart()
        DispatchQueue.global(qos: .userInitiated).async {
            tunnelLog.info("HEV socks5 tunnel thread entered")
            self.hevLifecycle.markThreadEntered()
            guard self.sessionAdmission.permitsRuntime(epoch), self.endpointAdmission.mayStart(token), !self.hevLifecycle.isStopRequested else {
                self.hevLifecycle.markExited(code: 0)
                return
            }
            let exitCode = Socks5Tunnel.run(withConfig: .string(content: config))
            let exitedUnexpectedly = self.hevLifecycle.markExited(code: exitCode)
            let outcome: NativeDiagnosticMessage = exitedUnexpectedly ? "unexpected" : "requested"
            let message: NativeDiagnosticMessage = "HEV socks5 tunnel exited with code \(exitCode) outcome=\(outcome) generation=\(token.generation)"
            TunnelDebugStore.shared.append(message, persistImmediately: true)
            if exitedUnexpectedly { tunnelLog.error(message) }
            else { tunnelLog.info(message) }
            NSLog("HEV_SOCKS5_TUNNEL_MAIN: \(exitCode)")
            if exitedUnexpectedly {
                self.reportTerminalFailure(
                    "HEV socks5 tunnel exited unexpectedly with code \(exitCode)",
                    code: Int(exitCode), epoch: epoch, token: token
                )
            }
        }

        let graceTiming = NativeDiagnosticTimer()
        defer { rememberTunnelLog("Startup timing phase=hev-grace elapsedMs=\(graceTiming.elapsedMilliseconds()) generation=\(token.generation)") }
        switch hevLifecycle.waitForStableStartup(gracePeriod: hevStartupGraceSeconds) {
        case .running:
            rememberTunnelLog("HEV remained running through startup grace period")
        case .exited(let code):
            throw tunnelError("HEV exited during startup with code \(code)")
        case .timedOut:
            requestHEVStop()
            throw tunnelError("Timed out waiting for HEV startup")
        }
    }

    private func startXRay(xrayConfig: Data, geoAssetsDirectory: String?, routingMetadata: Data?,
                           options: VlessNativeOptions, managedInboundTag: String?) throws {
        let coreTiming = NativeDiagnosticTimer()
        defer { rememberTunnelLog("Startup timing phase=core-start elapsedMs=\(coreTiming.elapsedMilliseconds())") }
        try ManagedServiceAssetPolicy.validate(xrayConfig, directory: geoAssetsDirectory, geodataCapability: FLVlessCoreGeodataLifetimeCapability(), xdriveCapability: FLVlessCoreXdriveLifetimeCapability())
        if routingMetadata != nil { try NativeRoutingSpec.requireRuntime(FLVlessCoreRoutingCapability()) }
        // This limits the Go runtime only. HEV session caps and bounded Swift/C
        // diagnostics below protect the rest of the extension memory budget.
        XRaySetMemoryLimit()
        #if FLVLESS_IOS_UDP
        XRayEnablePacketTunnelUDPV1()
        #endif

        // Create an error pointer
        var error: NSError?

        // This must cross the gomobile bridge: Swift setenv() is not visible to
        // Go's os.LookupEnv after the Go runtime has initialized on iOS.
        if geoAssetsDirectory?.isEmpty == true {
            throw tunnelError("Xray geo asset directory must not be empty")
        }
        guard XRaySetAssetLocation(geoAssetsDirectory ?? "", &error) else {
            rememberTunnelLog("Xray asset configuration failed")
            throw NativeLogPrivacy.operationError(error ?? tunnelError("Xray asset configuration failed"))
        }
        if let geoAssetsDirectory {
            rememberTunnelLog("Using Xray geo assets from \(geoAssetsDirectory)")
            tunnelLog.info("Using custom Xray geo asset directory: \(geoAssetsDirectory, privacy: .public)")
        } else {
            rememberTunnelLog("Using Xray default geo asset lookup")
        }

        // Start XRay with the config data
        tunnelLog.info("Starting XRay version=\(XRayGetVersion(), privacy: .public) configBytes=\(xrayConfig.count, privacy: .public)")
        let started: Bool
        if options.diagnosticsEnabled, options.recordBalancerSelections,
           let managedInboundTag, FLVlessHasCoreBalancerDiagnostics() {
            started = FLVlessStartCoreBalancerDiagnostics(xrayConfig, routingMetadata,
                managedInboundTag, Int64(options.diagnosticsMaxLines), logger, &error)
        } else if let routingMetadata {
            started = FLVlessStartCoreRoutingPrivate(xrayConfig, routingMetadata, logger, &error)
        } else {
            started = XRayStartPrivate(xrayConfig, logger, &error)
        }

        if started {
            rememberTunnelLog("XRay started successfully")
            tunnelLog.info("XRay started successfully")
        } else if let error = error {
            rememberTunnelLog("Failed to start XRay: \(error.localizedDescription)")
            tunnelLog.error("Failed to start XRay: \(error.localizedDescription, privacy: .public)")
            throw NativeLogPrivacy.operationError(error)
        } else {
            rememberTunnelLog("Failed to start XRay with unknown error")
            throw tunnelError("Failed to start XRay with unknown error")
        }
    }

    private func stopXRay() {
        XRayStop()
        tunnelLog.info("XRay stopped \(XRayGetVersion(), privacy: .public)")
    }

    private struct ParsedConfig {
        let inboundPort: Int
        let serverAddress: String?
    }

    private func parseConfig(jsonData: Data) -> ParsedConfig? {
        guard let parsed = TunnelXrayConfigPreparer.parseConfig(jsonData: jsonData) else {
            tunnelLog.error("Failed to parse tunnel Xray config")
            return nil
        }
        if let serverAddress = parsed.serverAddress {
            tunnelLog.info("Parsed outbound server address: \(serverAddress, privacy: .public)")
        } else {
            tunnelLog.warning("Could not parse outbound server address; VPN routing loop exclusion will be skipped")
        }
        return ParsedConfig(inboundPort: parsed.inboundPort, serverAddress: parsed.serverAddress)
    }

    private func buildIPv4ExcludedRoutes(serverAddresses: [String]) -> [NEIPv4Route] {
        let routes = serverAddresses.map {
            NEIPv4Route(destinationAddress: $0, subnetMask: "255.255.255.255")
        }
        return routes
    }

    private func startTunnelWatchdog(_ spec: RuntimeSpec) -> Bool {
        watchdogQueue.sync {
            guard endpointAdmission.mayStart(spec.token), self.endpointSpecIsFresh(spec),
                  sessionAdmission.activate(spec.epoch) else { return false }
            let epoch = spec.epoch
            runtimeSpec = spec
            nativeOptions = spec.options
            recoveryFailures = 0
            recoveryExhausted = false
            initialRuntimeAttempted = false
            runtimeRecoveryInFlight = false
            watchdogInboundPort = spec.port
            watchdogPolicy.reset()
            watchdogInboundHealthy = false
            watchdogSuspended = false

            watchdogTimer?.cancel()
            let timer = DispatchSource.makeTimerSource(queue: watchdogQueue)
            timer.schedule(
                deadline: .now() + 2,
                repeating: 2,
                leeway: .seconds(5)
            )
            timer.setEventHandler { [weak self] in
                guard let self, self.sessionAdmission.permitsRuntime(epoch), let current = self.runtimeSpec else { return }
                if !self.endpointSpecIsFresh(current) { self.refreshEndpointPlan(after: 0, epoch: epoch, rotate: false) }
                else if Date().timeIntervalSince(self.lastEndpointHealthCheck) >= watchdogIntervalSeconds {
                    self.lastEndpointHealthCheck = Date()
                    self.performTunnelHealthCheck(trigger: "periodic", epoch: epoch)
                }
            }
            watchdogTimer = timer
            timer.resume()
            #if FLUTTER_VLESS_IOS_RESOURCE_DIAGNOSTICS
            startResourceSampling(epoch: epoch)
            #endif

            return sessionAdmission.isCurrent(epoch)
        }
    }

    #if FLUTTER_VLESS_IOS_RESOURCE_DIAGNOSTICS
    private func startResourceSampling(epoch: TunnelSessionAdmission.Epoch) {
        guard resourceSamplingEpoch != epoch else { return }
        resourceTimer?.cancel()
        resourceTimer = nil
        resourceSamplingEpoch = nil
        guard let directory = TunnelDebugStore.shared.logDirectoryURL(),
              let recorder = try? IOSProviderResourceRecorder(directory: directory) else { return }

        let timer = DispatchSource.makeTimerSource(queue: watchdogQueue)
        timer.schedule(deadline: .now(), repeating: .seconds(5), leeway: .milliseconds(500))
        timer.setEventHandler { [weak self] in
            guard let self, self.sessionAdmission.isCurrent(epoch), let spec = self.runtimeSpec,
                  spec.epoch == epoch else { return }
            recorder.append(
                generation: spec.token.generation,
                ready: self.isForwardingReady(),
                hevRunning: self.hevLifecycle.isRunning,
                stats: Socks5Tunnel.stats
            )
        }
        resourceTimer = timer
        resourceSamplingEpoch = epoch
        timer.resume()
    }
    #endif

    private func stopTunnelWatchdog(epoch: TunnelSessionAdmission.Epoch?) {
        cancelStartupDiscovery(epoch: epoch)
        watchdogQueue.sync {
            cancelInitialDiscoveryCorrection(epoch: epoch)
            if let current = runtimeSource?.epoch ?? runtimeSpec?.epoch, current != epoch { return }
            runtimeSpec = nil
            runtimeRecoveryInFlight = false
            recoveryCheck?.cancel()
            recoveryCheck = nil
            watchdogSuspended = true
            watchdogPolicy.reset()
            watchdogTimer?.cancel()
            watchdogTimer = nil
            #if FLUTTER_VLESS_IOS_RESOURCE_DIAGNOSTICS
            resourceTimer?.cancel()
            resourceTimer = nil
            resourceSamplingEpoch = nil
            #endif
            pathObserver?.cancel()
            pathObserver = nil
            endpointPreparation?.task.cancel()
            endpointPreparation = nil
            runtimeSource = nil
            physicalPath = nil
            watchdogInboundPort = nil
        }
    }

    /// Must be called while already executing on `watchdogQueue`.
    private func scheduleTunnelHealthCheck(trigger: String, after delay: TimeInterval, epoch: TunnelSessionAdmission.Epoch) {
        watchdogQueue.asyncAfter(deadline: .now() + delay) { [weak self] in
            guard self?.sessionAdmission.permitsRuntime(epoch) == true else { return }
            self?.performTunnelHealthCheck(trigger: trigger, epoch: epoch)
        }
    }

    private func scheduleRecoveryCheck(epoch: TunnelSessionAdmission.Epoch) {
        guard sessionAdmission.permitsRuntime(epoch), recoveryCheck == nil else { return }
        let check = DispatchWorkItem { [weak self] in
            guard let self, self.sessionAdmission.isCurrent(epoch), self.runtimeSpec?.epoch == epoch else { return }
            // Sleep blocks runtime work but must release this session's slot
            // so a subsequent wake can schedule a fresh failed-health retry.
            self.recoveryCheck = nil
            guard self.sessionAdmission.permitsRuntime(epoch) else { return }
            self.performTunnelHealthCheck(trigger: "recovery", epoch: epoch)
        }
        recoveryCheck = check
        watchdogQueue.asyncAfter(deadline: .now() + 3, execute: check)
    }

    /// Readiness proves the current protected local runtime, not reachability
    /// of a destination the caller may intentionally block. End-to-end HTTP
    /// checks use getConnectedServerDelay with a caller-selected URL.
    /// Recovery keeps protected sessions scoped to the tunnel.
    @discardableResult
    private func performTunnelHealthCheck(trigger: String, epoch: TunnelSessionAdmission.Epoch) -> Bool {
        guard sessionAdmission.permitsRuntime(epoch), runtimeSpec?.epoch == epoch, !watchdogSuspended,
              !runtimeRecoveryInFlight,
              let port = watchdogInboundPort,
              let spec = runtimeSpec,
              let token = endpointAdmission.committedToken, spec.token == token else {
            return false
        }
        let credentials = spec.credentials
        guard !hevLifecycle.isStopRequested, hevLifecycle.isRunning else {
            setForwardingReady(false, epoch: epoch)
            scheduleNativeRecovery(after: 3, epoch: epoch)
            return false
        }

        // Share one deadline across loopback connect and every authentication fragment.
        // Stop/sleep revoke admission directly, without waiting for this queue.
        let readinessTiming = NativeDiagnosticTimer()
        let budget = LocalProxyIOBudget(timeout: 2, isCancelled: { [weak self] in
            self?.sessionAdmission.permitsRuntime(epoch) != true || self?.endpointAdmission.ownsRuntime(token) != true
        })
        let inboundResult = socksInboundHealthCheck(port: port, credentials: credentials, budget: budget)
        guard sessionAdmission.permitsRuntime(epoch), endpointAdmission.ownsRuntime(token) else { return false }
        watchdogInboundHealthy = inboundResult.hasPrefix("ok")
        if let hevLogURL {
            try? TunnelFileLog.trimIfNeeded(hevLogURL)
        }
        // A worker can exit while authentication is in flight. Recheck it
        // and the shared deadline before publishing this session's sample.
        let success = inboundResult.hasPrefix("ok") && budget.canContinue
            && !hevLifecycle.isStopRequested && hevLifecycle.isRunning

        rememberTunnelLog(
            "Watchdog \(trigger): localRuntimeReady=\(success) inbound=[\(inboundResult)]"
        )
        guard sessionAdmission.permitsRuntime(epoch), endpointAdmission.ownsRuntime(token) else { return false }
        guard setForwardingReadyFromHealth(success, epoch: epoch, discovery: spec.discovery) else { return false }
        rememberTunnelLog("Startup timing phase=local-readiness elapsedMs=\(readinessTiming.elapsedMilliseconds()) generation=\(token.generation) ready=\(success)")
        if success {
            recoveryFailures = 0
            tunnelLog.info("Tunnel watchdog \(trigger, privacy: .public) passed")
            recoveryCheck?.cancel()
            recoveryCheck = nil
            rememberTunnelLog("Protected tunnel forwarding restored")
        } else {
            tunnelLog.warning("Tunnel watchdog \(trigger, privacy: .public) failed")
            scheduleRecoveryCheck(epoch: epoch)
        }

        if watchdogPolicy.record(success: success) {
            reportTerminalFailure(
                "Tunnel watchdog failed \(watchdogPolicy.consecutiveFailures) consecutive checks",
                code: 2, epoch: epoch
            )
        }
        return success
    }

    private func reportTerminalFailure(_ message: NativeDiagnosticMessage, code: Int, epoch: TunnelSessionAdmission.Epoch, token: TunnelEndpointPlanAdmission.Token? = nil) {
        watchdogQueue.async {
            if let token, !self.endpointAdmission.ownsRuntime(token) { return }
            self.handleRuntimeFailure(message, code: code, epoch: epoch)
        }
    }

    /// Runs on the watchdog queue; native recovery retains the tunnel routes.
    private func handleRuntimeFailure(_ message: NativeDiagnosticMessage, code: Int, epoch: TunnelSessionAdmission.Epoch) {
        guard sessionAdmission.permitsRuntime(epoch), runtimeSpec?.epoch == epoch, !watchdogSuspended else { return }
        setForwardingReady(false, epoch: epoch)
        rememberTunnelLog("Restarting native workers inside the protected tunnel")
        scheduleNativeRecovery(after: 0, epoch: epoch)
    }

    private func socksInboundHealthCheck(port: Int, credentials: LocalProxyCredentials,
                                         budget: LocalProxyIOBudget) -> String {
        do {
            let fd = try LocalSOCKS5Client.openProxyConnection(proxyPort: port, credentials: credentials,
                                                              timeout: 2, budget: budget)
            close(fd)
            return "ok authenticated"
        } catch { return "authentication failed" }
    }

    private func hex(_ bytes: [UInt8]) -> String {
        bytes.map { String(format: "%02x", $0) }.joined(separator: " ")
    }

    private func hevLogSizeBytes() -> UInt64 {
        guard let hevLogURL,
              let attributes = try? FileManager.default.attributesOfItem(atPath: hevLogURL.path),
              let size = attributes[.size] as? NSNumber else {
            return 0
        }
        return size.uint64Value
    }

    private func resolveIPv4Addresses(for host: String) -> [String] {
        if isIPv4Literal(host) {
            return [host]
        }
        return resolveAddresses(for: host, family: AF_INET)
    }

    private func resolveIPv6Addresses(for host: String) -> [String] {
        if isIPv6Literal(host) {
            return [host]
        }
        return resolveAddresses(for: host, family: AF_INET6)
    }

    private func resolveAddresses(for host: String, family: Int32) -> [String] {
        var hints = addrinfo(
            ai_flags: 0,
            ai_family: family,
            ai_socktype: SOCK_STREAM,
            ai_protocol: IPPROTO_TCP,
            ai_addrlen: 0,
            ai_canonname: nil,
            ai_addr: nil,
            ai_next: nil
        )
        var result: UnsafeMutablePointer<addrinfo>?
        let status = getaddrinfo(host, nil, &hints, &result)
        guard status == 0, let first = result else {
            tunnelLog.warning("Failed to resolve \(host, privacy: .public): \(String(cString: gai_strerror(status)), privacy: .public)")
            return []
        }
        defer { freeaddrinfo(first) }

        var addresses: [String] = []
        var pointer: UnsafeMutablePointer<addrinfo>? = first
        while let current = pointer {
            if current.pointee.ai_family == AF_INET {
                var addr = current.pointee.ai_addr.withMemoryRebound(to: sockaddr_in.self, capacity: 1) { $0.pointee.sin_addr }
                var buffer = [CChar](repeating: 0, count: Int(INET_ADDRSTRLEN))
                if inet_ntop(AF_INET, &addr, &buffer, socklen_t(INET_ADDRSTRLEN)) != nil {
                    addresses.append(String(cString: buffer))
                }
            } else if current.pointee.ai_family == AF_INET6 {
                var addr = current.pointee.ai_addr.withMemoryRebound(to: sockaddr_in6.self, capacity: 1) { $0.pointee.sin6_addr }
                var buffer = [CChar](repeating: 0, count: Int(INET6_ADDRSTRLEN))
                if inet_ntop(AF_INET6, &addr, &buffer, socklen_t(INET6_ADDRSTRLEN)) != nil {
                    addresses.append(String(cString: buffer))
                }
            }
            pointer = current.pointee.ai_next
        }
        return Array(Set(addresses)).sorted()
    }

    private func isIPv4Literal(_ address: String) -> Bool {
        var addr = in_addr()
        return address.withCString { inet_pton(AF_INET, $0, &addr) } == 1
    }

    private func isIPv6Literal(_ address: String) -> Bool {
        var addr = in6_addr()
        return address.withCString { inet_pton(AF_INET6, $0, &addr) } == 1
    }

    private func tunnelError(_ message: NativeDiagnosticMessage) -> NSError {
        tunnelLog.error(message)
        return NSError(domain: "flutter_vless.packet_tunnel", code: 1, userInfo: [
            NSLocalizedDescriptionKey: message.text
        ])
    }

    private func logTrafficStats(context: String) {
        guard Date().timeIntervalSince(lastTrafficLogDate) >= 5 || context != "poll" else {
            return
        }
        lastTrafficLogDate = Date()
        let stats = Socks5Tunnel.stats
        rememberTunnelLog("Traffic \(context): upPackets=\(stats.up.packets) upBytes=\(stats.up.bytes) downPackets=\(stats.down.packets) downBytes=\(stats.down.bytes)")
        tunnelLog.info("Traffic stats context=\(context, privacy: .public) upPackets=\(stats.up.packets, privacy: .public) upBytes=\(stats.up.bytes, privacy: .public) downPackets=\(stats.down.packets, privacy: .public) downBytes=\(stats.down.bytes, privacy: .public)")
    }
}


class CustomXRayLogger: NSObject, XRayLoggerProtocol {
    func logInput(_ s: String?) {
        if let logMessage = s {
            let event = NativeLogPrivacy.runtimeEvent(logMessage)
            TunnelDebugStore.shared.append(event)
            tunnelLog.info(event)
        }
    }
}
