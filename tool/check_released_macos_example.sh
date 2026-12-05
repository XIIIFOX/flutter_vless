#!/usr/bin/env bash
set -euo pipefail
[[ "${GITHUB_ACTIONS:-}" == true && "${RUNNER_ENVIRONMENT:-}" == github-hosted ]]
[[ "${GITHUB_JOB:-}" == macos-released-default ]]
[[ -z "${FLUTTER_VLESS_MACOS_FRAMEWORK_URL+x}${FLUTTER_VLESS_MACOS_FRAMEWORK_SHA256+x}${FLUTTER_VLESS_MACOS_HARDENED_HEV+x}" ]]
consumer="$PWD/build/consumer"
output="$PWD/build/default-runtime"
[[ "$(git -C "$consumer" rev-parse HEAD)" == "$CONSUMER" ]]
mkdir -p "$output"
{ uname -m; sw_vers; xcodebuild -version; sysctl hw.model hw.ncpu hw.memsize; echo "$CONSUMER"; } > "$output/runner.txt"

plugin="$consumer/packages/flutter_vless_macos/macos"
xray="$plugin/XRay.xcframework/macos-arm64_x86_64"
bridge="$plugin/flutter_vless_macos/Sources/flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift"

(
  cd "$consumer/example"
  flutter pub get
  flutter build macos --release --config-only
  xcodebuild -workspace macos/Runner.xcworkspace -scheme Runner -configuration Release \
    -destination "platform=macOS,arch=$(uname -m)" -clonedSourcePackagesDirPath "$output/packages" \
    ARCHS="$(uname -m)" CODE_SIGNING_ALLOWED=NO COPY_PHASE_STRIP=NO STRIP_INSTALLED_PRODUCT=NO LD_GENERATE_MAP_FILE=YES \
    -derivedDataPath "$output/DerivedData" build > "$output/build.log" 2>&1 || {
      tail -100 "$output/build.log"
      exit 1
    }
)
# Trace the libraries that Xcode resolved and the code retained in the two binaries.
hev="$(find "$output/packages/artifacts" -path '*/HevSocks5Tunnel.xcframework/macos-arm64_x86_64' -type d)"
[[ -d "$hev" ]]
base=https://github.com/XIIIFOX/flutter_vless/releases/download
for tag in hev-macos-v2.15.0-r1 xray-macos-v26.11.9-r2; do
  curl --retry 3 -fsSL "$base/$tag/manifest.json" -o "$output/$tag.json"
done
python3 - "$output" "$hev" "$xray" "$bridge" <<'PY'
import hashlib, json, os, platform, plistlib, subprocess, sys
from pathlib import Path

output, hev, xray, bridge = map(Path, sys.argv[1:])
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

receipt = {'arch': platform.machine(), 'consumer': os.environ['CONSUMER'], 'bridge_sha256': sha(bridge)}
pins = (bridge.parents[2] / 'Package.swift').read_text()
for tag, directory in [('hev-macos-v2.15.0-r1', hev), ('xray-macos-v26.11.9-r2', xray)]:
    manifest = json.loads((output / (tag + '.json')).read_text())
    name = tag.split('-')[0]
    assert f'let {name}ReleaseTag = "{tag}"' in pins, tag
    assert f'let {name}Checksum = "{manifest["archive_sha256"]}"' in pins, tag
    framework = directory.parent
    files = {p.relative_to(framework).as_posix(): sha(p) for p in framework.rglob('*') if p.is_file()}
    assert files == manifest['framework_sha256'], tag
    receipt[tag] = manifest['archive_sha256']

def executable(bundle):
    info = plistlib.loads((bundle/'Contents/Info.plist').read_bytes())
    return bundle/'Contents/MacOS'/info['CFBundleExecutable']

app, = (output/'DerivedData/Build/Products/Release').glob('*.app')
provider, = app.glob('Contents/PlugIns/XrayTunnel.appex')
host = list(app.glob('Contents/Frameworks/flutter_vless_macos.framework/flutter_vless_macos'))
host.append(executable(app))
desktop = ['XRaySetDesktopVPNMemoryLimit', 'XRayRefreshDesktopMemoryLimit']
names = desktop + ['hev_socks5_tunnel_flutter_vless_max_mtu']
for linkmap in (output / 'DerivedData/Build').rglob('*LinkMap*.txt'):
    matches = [s for s in linkmap.read_text(errors='replace').splitlines() if any(n in s for n in names)]
    if matches:
        print(linkmap.name, *matches[:16], sep='\n')
for role, binaries, expected in [('provider', [executable(provider)], desktop + ['hev_socks5_tunnel_flutter_vless_max_mtu']),
                                ('host', host, desktop)]:
    for binary in binaries:
        print(binary.relative_to(app))
        print(subprocess.check_output(['otool', '-L', binary], text=True).split('/System/Library/')[0])
        lines = subprocess.check_output(['xcrun', 'nm', '-m', '-U', '-arch', platform.machine(), binary], text=True).splitlines()
        print(*[line for line in lines if any(n in line for n in names)][:16], sep='\n')
        strong = [line for line in lines if '(__TEXT,__text)' in line and 'weak' not in line.lower()]
        if all(any('_' + name in line.split() for line in strong) for name in expected):
            receipt[role] = dict(binary=str(binary.relative_to(app)), sha256=sha(binary), strong_symbols=expected)
            break
    else:
        raise SystemExit('Missing strong symbols in ' + role)
(output/'release.json').write_text(json.dumps(receipt, indent=2) + '\n')
print(receipt)
PY

bash tool/test_macos_packet_bridge.sh "$hev" --compile-embedded-udp "$xray" "$output/udp" "$bridge"
for mode in ipv4 ipv6 fakedns fakedns6; do
  size=3972
  if [[ "$mode" == ipv6 || "$mode" == fakedns6 ]]; then size=3952; fi
  python3 tool/run_apple_runtime_probe.py --timeout 30 -- "$output/udp/probe" "$mode" "$size" "$size" | tee "$output/udp-$mode.log"
  grep -F "PASS embedded UDP mode=$mode exact request=$size exact reply=$size" "$output/udp-$mode.log"
done
bash tool/test_macos_packet_bridge.sh "$hev" --compile-native-tcp-utun "$xray" "$output/tcp" "$bridge"
case "$RUNNER_ARCH" in
  X64) asset=Xray-macos-64.zip; digest=488963e676e06f5e48547f9dd38116aaca8de4234959b4272ae8f284e658dfd0 ;;
  ARM64) asset=Xray-macos-arm64-v8a.zip; digest=233f0c66681cd0726f81a6b2b6ed6a5710869e312047b522e46ed53035bebd26 ;;
  *) exit 2 ;;
esac
curl --retry 3 -fsSL "https://github.com/XTLS/Xray-core/releases/download/v26.11.9/$asset" -o "$output/peer.zip"
printf '%s  %s\n' "$digest" "$output/peer.zip" | shasum -a 256 --check --status
unzip -p "$output/peer.zip" xray > "$output/peer"
chmod 755 "$output/peer"
