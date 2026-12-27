#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROBE_DIR="$ROOT_DIR/build/ios_manager_policy_probe"
mkdir -p "$PROBE_DIR"
cat "$ROOT_DIR/tool/fixtures/ios_manager_policy/SDK.swift" > "$PROBE_DIR/Manager.swift"
sed -n '/^final class PacketTunnelManager/,$p' \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless/FlutterVlessPlugin.swift" >> "$PROBE_DIR/Manager.swift"
# Storage rollback tests invoke the private transaction in this same-file test
# extension. Public start separately rejects replacement of a live provider.
cat >> "$PROBE_DIR/Manager.swift" <<'SWIFT'
extension PacketTunnelManager {
    func fixturePersist() async throws {
        try await preferenceOperations.submit {
            let loaded = try await self.loadTunnelProviderManager()
            try await self.saveConfiguration(activate: true, manager: loaded ?? NETunnelProviderManager())
        }.value
    }
}
SWIFT
# Execute the actual provider's entry guards without NetworkExtension side effects.
python3 - "$ROOT_DIR" "$PROBE_DIR" <<'PYTHON'
from pathlib import Path
import sys
root,out=map(Path,sys.argv[1:])
diagnostics=(root/'ios/flutter_vless/Sources/flutter_vless_privacy/NativeDiagnostics.swift').read_text()
timer_start=diagnostics.index('public struct NativeDiagnosticTimer:')
timer=diagnostics[timer_start:diagnostics.index('\n}\n',timer_start)+3]
s=(root/'ios/flutter_vless/Sources/flutter_vless_tunnel_support/FlutterVlessPacketTunnelProvider.swift').read_text()
a=s.index('    open override func startTunnel(options:')
b=s.index('        TunnelDebugStore.shared.configure',a)
entry=s[a:b].replace('open override func','func').replace('configuration.providerBundleIdentifier ?? ""', 'configuration.providerBundleIdentifier ?? "", client: keychain')
(out/'Provider.swift').write_text('import Foundation\n'+timer+'\nfinal class ProviderEntryProbe {\n var protocolConfiguration: NEVPNProtocol?\n var keychain = FixtureKeychain()\n var reachedBootstrap = false\n var nativeOptions = try! VlessNativeOptions()\n var recoveryFailures = 0\n var recoveryExhausted = false\n var initialRuntimeAttempted = false\n func tunnelError(_ message: String) -> NSError { NSError(domain: "fixture.provider", code: 1) }\n'+entry+'        reachedBootstrap = true\n    }\n}\n')
s=(root/'ios/flutter_vless/Sources/flutter_vless/FlutterVlessPlugin.swift').read_text()
helper_start=s.index('    fileprivate static func buildProxyOnlyConfigData')
helper_end=s.index('\n    }\n',helper_start)+6
delay_start=s.index('    private static func findDelayEndpoint')
delay_end=s.index('\n    }\n',delay_start)+6
prepared_start=s.index('    struct Prepared {',s.index('private final class ProxyOnlyRunner {'))
prepared_end=s.index('    // Direct callers share the host admission order:',prepared_start)
helper='enum ProxyOnlyRunner {\n'+s[prepared_start:prepared_end]+'\n'+s[delay_start:delay_end]+'\n'+s[helper_start:helper_end]+'\n}\n'
a=s.index('        let proxyOnly = arguments["proxy_only"]')
# Host admission ends before plugin-owner capture and the asynchronous queue.
# The extracted probe deliberately has no live plugin manager or control group.
b=s.index('        let startManager = packetTunnelManager',a,s.index('        let operation = commands.submit',a))
(out/'NativeStart.swift').write_text('import Foundation\n'+helper+'struct FlutterError { let code: String; let message: String; let details: Any? }\nfinal class NativeStartEntryProbe {\n var reachedQueue = false\n var lastErrorCode: String?\n func result(_ error: FlutterError) { lastErrorCode = error.code }\n func start(arguments: [String: Any]) {\n let tcpPortAvailable: (Int) -> Bool = { _ in true }\n let captureEnvironment = { XrayEnvironmentSnapshot(rawEntries: []) }\n let configData = try! JSONSerialization.data(withJSONObject: ["inbounds": [["protocol": "socks", "listen": "127.0.0.1", "port": 10808]]])\n'+s[a:b]+'        reachedQueue = true\n    }\n}\n')
PYTHON
xcrun swiftc -O -parse-as-library \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless_privacy/VlessNativeOptions.swift" \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless_privacy/CorePreflightPolicy.swift" \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless_privacy/NativeRoutingSpec.swift" \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless_privacy/TunnelSecretStore.swift" \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless_privacy/LocalProxyAccessPolicy.swift" \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless_privacy/XrayAddressEnvironment.swift" \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless_privacy/XrayCertificatePaths.swift" \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless_privacy/XrayConfigKeys.swift" \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless_privacy/XrayServiceTags.swift" \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless_privacy/XrayPrivacyConfig.swift" \
  "$ROOT_DIR/tool/fixtures/ios_manager_policy/Keychain.swift" \
  "$ROOT_DIR/tool/fixtures/ios_manager_policy/HostStartStaging.swift" \
  "$PROBE_DIR/Manager.swift" \
  "$PROBE_DIR/Provider.swift" \
  "$PROBE_DIR/NativeStart.swift" \
  "$ROOT_DIR/ios/flutter_vless/Sources/flutter_vless/NativeOperationQueue.swift" \
  "$ROOT_DIR/tool/fixtures/ios_manager_policy/main.swift" \
  -o "$PROBE_DIR/probe"
"$PROBE_DIR/probe"
