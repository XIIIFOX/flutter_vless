#!/usr/bin/env bash
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
go_binary="${FLUTTER_VLESS_GO:-go}"
export GOWORK=off
export GOTOOLCHAIN="${GOTOOLCHAIN:-$(awk '/^toolchain / { print $2 }' "$root/third_party/xray-mobile/go.mod")}"
module_dir="$(python3 - "$root" "$go_binary" <<'PY'
import json
from pathlib import Path
import subprocess
import sys

root, go = Path(sys.argv[1]), sys.argv[2]
pin = json.loads((root / 'third_party/xray-vpn-routing/pin-manifest.json').read_text())
module, version, checksum = (pin[key] for key in ('module', 'module_version', 'module_sum'))
mobile = root / 'third_party/xray-mobile'
if f'{module} {version} {checksum}' not in (mobile / 'go.sum').read_text().splitlines():
    raise SystemExit('The readiness fixture Core pin differs from the checked-in Go dependency')
download = json.loads(subprocess.check_output([go, 'mod', 'download', '-json', f'{module}@{version}'],
                                              cwd=mobile, text=True, timeout=180))
if download.get('Error') or tuple(download.get(key) for key in ('Path', 'Version', 'Sum')) != (module, version, checksum):
    raise SystemExit('The downloaded Core identity differs from the readiness fixture pin')
print(download['Dir'])
PY
)"

scratch="$(mktemp -d "${TMPDIR:-/tmp}/flutter-vless-android-classic.XXXXXXXX")"
trap 'rm -rf "$scratch"' EXIT
cp -R "$module_dir" "$scratch/Core"
chmod -R u+w "$scratch/Core"
python3 "$root/packages/flutter_vless_android/android/xray-protect/apply.py" "$scratch/Core"
mkdir -p "$scratch/Core/testing/androidreadiness"
cp "$root/tool/fixtures/android_classic_socks_readiness_test.go" "$scratch/Core/testing/androidreadiness/"

cd "$scratch/Core"
"$go_binary" test -mod=readonly -p=2 -count=3 -timeout=30s ./testing/androidreadiness \
  -run '^TestClassicSOCKSConnectReplyPrecedesOutboundConnect$' -v
