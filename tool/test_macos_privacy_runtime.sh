#!/usr/bin/env bash
# Real macOS Xray + production preparation/runners, localhost fixtures only.
# SystemConfiguration is replaced at the test boundary: no host VPN, proxy,
# DNS, routes, NetworkExtension or Keychain preferences are changed.
set -euo pipefail
case "$#:${1-}" in
    0:) APPLE_RUNTIME_PROBE_MODE=full ;;
    1:--fakedns-only) APPLE_RUNTIME_PROBE_MODE=fakedns-only ;;
    1:--balancer-diagnostics-only) APPLE_RUNTIME_PROBE_MODE=balancer-diagnostics-only; export REQUIRE_BALANCER_DIAGNOSTICS=1 ;;
    *) echo 'Usage: test_macos_privacy_runtime.sh [--fakedns-only|--balancer-diagnostics-only]' >&2; exit 2 ;;
esac
export APPLE_RUNTIME_PROBE_MODE
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
FRAMEWORK="${XRAY_RUNTIME_FRAMEWORK:-$ROOT/packages/flutter_vless_macos/macos/XRay.xcframework}"
EXPECTED_XRAY_CORE_VERSION="${EXPECTED_XRAY_CORE_VERSION:-$(sed -nE 's/^let xrayReleaseTag = "xray-macos-v([0-9.]+)-r[0-9]+"$/\1/p' "$ROOT/packages/flutter_vless_macos/macos/flutter_vless_macos/Package.swift")}"
: "${EXPECTED_XRAY_CORE_VERSION:?Expected a pinned macos Core version}"
OUT="$ROOT/build/macos_privacy_runtime_probe"
if [ "$APPLE_RUNTIME_PROBE_MODE" = balancer-diagnostics-only ]; then OUT="${OUT}_balancer"; fi
SOURCE="$ROOT/packages/flutter_vless_macos/macos/flutter_vless_macos/Sources"
mkdir -p "$OUT/modules"
python3 - "$ROOT" "$OUT" <<'PY'
from pathlib import Path
import base64, os, sys
root,out=map(Path,sys.argv[1:])
source=(root/'packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/flutter_vless_macos/FlutterVlessPlugin.swift').read_text()
head=source[:source.index('public class FlutterVlessPlugin:')].replace('import FlutterMacOS\n','')
begin=head.index('private struct SystemProxyHelper {')
end=head.index('private func normalizeXrayRuntimeConfig',begin)
head=head[:begin]+'''private struct SystemProxyHelper {
    static func setSystemProxy(config: String) throws {}
    static func clearSystemProxy() {}
}
'''+head[end:]
asset=source[source.index('private func configureXrayAssetLocation'):]
harness='\n'.join((root/'tool/fixtures'/name).read_text() for name in ['ios_local_auth_probe.swift','ios_dns_runtime_probe.swift','apple_fakedns_runtime.swift','apple_native_routing_runtime.swift','ios_privacy_probe.swift'])
harness=(root/'tool/fixtures/macos_runtime_regressions.swift').read_text()+'\n'+harness
harness=harness.replace('    let markers = [', '    do { try await runAppleProxyCounterChecks() } catch { print("MACOS_COUNTERS_FAILED"); exit(1) }\n    do { try runAppleFakeDNSRuntimeChecks() } catch { print("APPLE_FAKEDNS_SDK_FAILED"); exit(1) }\n    do { try runAppleBalancerDiagnosticsChecks() } catch { print("APPLE_BALANCER_DIAGNOSTICS_SDK_FAILED"); exit(1) }\n    let markers = [')
mode = os.environ.get('APPLE_RUNTIME_PROBE_MODE')
if mode == 'balancer-diagnostics-only':
    begin, end = harness.index('func runModes() async {'), harness.index('class ModeDelegate:')
    harness = harness[:begin] + r'''func runModes() async {
    setbuf(stdout, nil)
    print("RUNTIME=\(XRayGetVersion())")
    do { try runAppleBalancerDiagnosticsChecks() } catch { print("APPLE_BALANCER_DIAGNOSTICS_SDK_FAILED"); exit(1) }
    exit(0)
}
''' + harness[end:]
elif mode == 'fakedns-only':
    begin, end = harness.index('func runModes() async {'), harness.index('class ModeDelegate:')
    harness = harness[:begin] + r'''func runModes() async {
    requireManagedServiceLifetimeCapabilities()
    setbuf(stdout, nil)
    print("RUNTIME=\(XRayGetVersion())")
    do { try runAppleFakeDNSRuntimeChecks() } catch { print("APPLE_FAKEDNS_SDK_FAILED"); exit(1) }
    exit(0)
}
''' + harness[end:]
harness=harness[:harness.index('class ModeDelegate:')]+ '\nTask { await runModes() }; dispatchMain()\n'
harness=harness.replace('__ASSET_FIXTURE_JSON_BASE64__', base64.b64encode((root/'tool/fixtures/compatibility/asset-files.json').read_bytes()).decode('ascii'))
harness=harness.replace('__DIRECT_ONLY_FIXTURE_JSON_BASE64__', base64.b64encode((root/'tool/fixtures/compatibility/direct-only.json').read_bytes()).decode('ascii'))
harness=harness.replace('__SELECTOR_TRAFFIC_FIXTURE_JSON_BASE64__', base64.b64encode((root/'tool/fixtures/compatibility/selector-traffic.json').read_bytes()).decode('ascii'))
(out/'main.swift').write_text(head+asset+'\nimport flutter_vless_macos_tunnel_support\n'+harness)
PY
SDK="$(xcrun --sdk macosx --show-sdk-path)"
COMMON=(-O -target "$(uname -m)-apple-macos13.0" -sdk "$SDK")
echo 'PROBE_PHASE=macos-compile-begin'
xcrun swiftc "${COMMON[@]}" -parse-as-library -module-name flutter_vless_macos_privacy -emit-module -emit-object -whole-module-optimization -emit-module-path "$OUT/modules/flutter_vless_macos_privacy.swiftmodule" "$SOURCE"/flutter_vless_macos_privacy/*.swift -o "$OUT/modules/privacy.o"
SUPPORT=()
for file in "$SOURCE"/flutter_vless_macos_tunnel_support/*.swift; do
    [[ "$(basename "$file")" == FlutterVlessPacketTunnelProvider.swift ]] || SUPPORT+=("$file")
done
xcrun swiftc "${COMMON[@]}" -parse-as-library -I "$OUT/modules" -module-name flutter_vless_macos_tunnel_support -emit-module -emit-object -whole-module-optimization -emit-module-path "$OUT/modules/flutter_vless_macos_tunnel_support.swiftmodule" "${SUPPORT[@]}" -o "$OUT/modules/support.o"
COMPAT="$SOURCE/flutter_vless_macos_core_compat"
xcrun clang -fobjc-arc -target "$(uname -m)-apple-macos13.0" -isysroot "$SDK" \
    -c "$COMPAT/FlutterVlessCoreCompat.m" -o "$OUT/modules/compat.o"
xcrun clang -O2 -mmacosx-version-min=13.0 -c "$COMPAT/DesktopMemoryPolicy.m" -o "$OUT/modules/memory.o"
xcrun swiftc "${COMMON[@]}" -I "$OUT/modules" -I "$SOURCE/CXRay/include" -framework AppKit -framework SystemConfiguration -framework NetworkExtension -lresolv -import-objc-header "$COMPAT/include/FlutterVlessCoreCompat.h" "$OUT/main.swift" "$SOURCE/flutter_vless_macos/BoundedNativeLogStore.swift" "$OUT/modules/privacy.o" "$OUT/modules/support.o" "$OUT/modules/compat.o" "$OUT/modules/memory.o" "$FRAMEWORK/macos-arm64_x86_64/libXRay.a" -o "$OUT/probe"
echo 'PROBE_PHASE=macos-compile-complete'
echo 'PROBE_PHASE=macos-runtime-begin'
python3 "$ROOT/tool/run_apple_runtime_probe.py" --timeout 600 -- "$OUT/probe" 2>&1 | tee "$OUT/runtime.log"
echo 'PROBE_PHASE=macos-runtime-complete'
python3 - "$OUT/runtime.log" "$EXPECTED_XRAY_CORE_VERSION" <<'PY'
from pathlib import Path
import os, re, sys
text=Path(sys.argv[1]).read_text()
assert text.splitlines().count('RUNTIME='+sys.argv[2]) == 1, 'Unexpected embedded Xray version'
if os.environ.get('REQUIRE_BALANCER_DIAGNOSTICS') == '1' and os.environ.get('APPLE_RUNTIME_PROBE_MODE') != 'fakedns-only':
    assert text.splitlines().count('APPLE_BALANCER_DIAGNOSTICS_SDK_PASS=3') == 1, 'Missing or duplicate Apple SDK balancer diagnostics gate'
    timing = re.findall(r'^APPLE_CORE_LIFECYCLE firstReadyMs=([0-9]+) stoppedMs=([0-9]+)$', text, re.M)
    assert len(timing) == 1, 'Missing or duplicate macOS Core lifecycle timing'
    first, stopped = map(int, timing[0])
    assert first < 5000 and stopped < 3000, 'Local Core lifecycle exceeded its deadline'
    for marker in ('balanced.invalid', 'diag-node-a!', 'diag-node-b!', 'diag-group'):
        assert marker not in text, 'A private balancer marker reached the runtime log'
    if summary := os.environ.get('GITHUB_STEP_SUMMARY'):
        with Path(summary).open('a', encoding='utf-8') as stream:
            stream.write(f'\n- macOS local Xray Core reached verified HTTP in {first} ms and stopped in {stopped} ms.\n')
if os.environ.get('APPLE_RUNTIME_PROBE_MODE') == 'balancer-diagnostics-only':
    raise SystemExit(0)
if os.environ.get('REQUIRE_MANAGED_SERVICE_LIFETIMES') == '1':
    for marker in ['APPLE_GEODATA_LIFETIME_CAPABILITY_PASS=1', 'APPLE_XDRIVE_LIFETIME_CAPABILITY_PASS=2']:
        assert text.splitlines().count(marker) == 1, 'Missing or duplicate managed lifetime capability value'

if os.environ.get('REQUIRE_DARWIN_INTERFACE_BINDING') == '1':
    assert text.splitlines().count('APPLE_DARWIN_INTERFACE_BIND_CAPABILITY_PASS=1') == 1
assert text.splitlines().count('APPLE_FAKEDNS_SDK_PASS=2') == 1
assert text.splitlines().count('APPLE_DNS_DATA_MAPS_SDK_PASS=2') == 1, 'Missing or duplicate Apple DNS data maps SDK gate'
if os.environ.get('APPLE_RUNTIME_PROBE_MODE') == 'fakedns-only':
    for marker in ['privacy-canary.invalid','synthetic-password-canary','d2719f44-f51f-4c35-aeae-246230d21f38','local-user-canary','local-password-canary']:
        assert marker not in text, 'Private marker escaped'
    print('PASS: stock Apple SDK FakeDNS only, 2 generations')
    raise SystemExit(0)
assert text.splitlines().count('MACOS_COUNTERS_MISSING_POLICY_DEFAULTS_PASS=2') == 1
assert 'MACOS_COUNTERS_AND_API_PASSTHROUGH_PASS' in text
for marker in ['MACOS_COUNTERS_UNTAGGED_UNAVAILABLE_PASS', 'MACOS_COUNTERS_DISABLED_UNAVAILABLE_PASS']:
    assert text.splitlines().count(marker) == 1, marker
assert 'ASSET_CUSTOM_ROOT_RUNTIME_PASS' in text
assert 'DIRECT_ONLY_RUNTIME_PASS=0' in text and 'DIRECT_ONLY_RUNTIME_PASS=1' in text and 'DIRECT_ONLY_RUNTIME_PASS=2' in text
assert 'SERVICE_TAG_RUNTIME_PASS=0' in text and 'SERVICE_TAG_RUNTIME_PASS=1' in text
assert 'API_PORT_RESERVATION_PASS=0' in text and 'API_PORT_RESERVATION_PASS=1' in text
assert 'METRICS_PORT_RESERVATION_PASS=0' in text and 'METRICS_PORT_RESERVATION_PASS=1' in text
assert 'DELAY_API_ISOLATION_PASS' in text
assert 'METRICS_PASSTHROUGH_PASS=0' in text and 'METRICS_PASSTHROUGH_PASS=1' in text
if os.environ.get('REQUIRE_VPN_ROUTING') == '1':
    for marker in ['NATIVE_ROUTING_RUNTIME_PASS=0','NATIVE_ROUTING_RUNTIME_PASS=1','NATIVE_ROUTING_RUNTIME_DRAIN_PASS','APPLE_PRIVATE_PORT_OCCUPIED_RUNTIME_PASS=2']:
        assert marker in text, marker
    assert text.splitlines().count('APPLE_PROFILE_BALANCER_DNS_FAILOVER_PASS=2') == 1
if os.environ.get('REQUIRE_CORE_PREFLIGHT') == '1':
    for generation in [0,1]:
        assert f'PREFLIGHT_RUNNING_SESSION_PASS={generation}' in text
for marker in ['privacy-canary.invalid','synthetic-password-canary','d2719f44-f51f-4c35-aeae-246230d21f38','local-user-canary','local-password-canary']:
    assert marker not in text, 'Private marker escaped'
for mode in ['tunnel','proxy-only','delay']:
    for level in ['debug','warning','error','none']:
        assert f'MODE_PASS={mode};LEVEL={level}' in text
for marker in ['LOCAL_ACCESS_PROBE_DONE','BUILD_RESULT=false; ERROR=Xray startup failed: build configuration','RUNNER_SNAPSHOT_AND_DELAY_PASS','AUTH_RUNTIME_PASS=0','AUTH_RUNTIME_PASS=1','AUTH_ORIGIN_HEADERS_PRIVATE_PASS','AUTH_ROTATION_PASS','RUNNER_DEFAULTS_AND_EXPLICIT_AUTH_PASS','DOMAIN_ROUTING_PASS=0','DOMAIN_ROUTING_PASS=1']:
    assert marker in text, marker
for proxy in ['http','socks']:
    for generation in [0,1,2]:
        assert f'DNS_RUNTIME_PASS={proxy};GENERATION={generation}' in text
        assert f'DNS_IPV4_ONLY_PASS={proxy};GENERATION={generation}' in text
        assert f'DNS_IMPORTED_CONTEXT_PASS={proxy};GENERATION={generation}' in text
    assert f'DNS_REFUSAL_NO_FALLBACK_PASS={proxy}' in text
    result = 'dropped' if sys.argv[2] == '26.11.9' else 'servfail'
    for udp in ['false','true']:
        assert text.splitlines().count(f'DNS_PROXY_REFUSAL_PASS={proxy};UDP={udp};result={result}') == 1
    assert f'DNS_ROOT_CLIENT_REFUSED_NON_IP_PASS={proxy}' in text
print('PASS macOS Xray runtime: privacy, 12 modes, local authentication, rotation, domain routing, DNS relay/refusal and delay')
PY
