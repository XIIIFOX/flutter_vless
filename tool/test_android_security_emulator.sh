#!/usr/bin/env bash
# Runs the real, checksum-verified native runtime in a dedicated Android emulator.
# All fixture listeners use host loopback; this script never changes the host VPN.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CAPTURE_DNS=1
NATIVE_DNS_PREVIEW=""
NATIVE_DNS_PREVIEW_SHA=""
NATIVE_TUN_PREVIEW=""
NATIVE_TUN_PREVIEW_SHA=""
NATIVE_ROUTING_PREVIEW=""
NATIVE_ROUTING_PREVIEW_SHA=""
VLESS_TRANSPORT=""
UDP_SPIKE=0
UDP_MTU=0
VLESS_CORE=""
VLESS_INPUT_DIR=""
VLESS_SAMPLER_PID=""
VLESS_GC_LOG_PID=""
VLESS_SECONDS="${ANDROID_VLESS_SOAK_SECONDS:-600}"
VLESS_TUN_DIAGNOSTICS="${ANDROID_VLESS_TUN_DIAGNOSTICS:-false}"
VLESS_SMAPS="${ANDROID_VLESS_SMAPS:-on}"
MTU_TRIAL="${ANDROID_VLESS_MTU_TRIAL:-}"
XHTTP_SCOPE=0
VLESS_SCAN="${ANDROID_VLESS_SCAN:-none}"
VLESS_IDLE_SECONDS=0
VLESS_CHURN="${ANDROID_VLESS_TCP_CHURN:-false}"
CHURN_MOBILE_DATA_DISABLED=0
GUEST_SYN_PID=""
GUEST_SYN_DIR=""
usage() {
  cat <<'USAGE'
Usage: tool/test_android_security_emulator.sh [--no-capture] [--native-dns-preview BUILD_DIRECTORY] [--native-tun-preview BUILD_DIRECTORY] [--native-routing-preview BUILD_DIRECTORY]

Use --owned-udp-spike alone on a fresh hosted API 35 emulator for a 60-second UDP downlink.
Use --owned-udp-mtu via android_udp_mtu.py for isolated MTU 1500 and 4000 comparisons.
The hosted-only soak accepts --local-vless-transport NAME --vless-fixture-core PATH.
Use an already booted, dedicated emulator. ANDROID_SERIAL selects it explicitly;
otherwise exactly one online emulator must be present. Physical devices are refused.
Requires Flutter, Python 3, Android SDK, and JDK 17+; runs flutter pub get itself.
The default run verifies physical DNS capture. --no-capture is a narrower local
check and does not establish absence of duplicate plaintext DNS leaks.
Handover is reported as skipped if emulator Wi-Fi/cellular is unavailable.
Physical DNS needs a working emulator upstream resolver.
The computer's current VPN must remain enabled.
The optional preview is verified against this checkout and added only to the
instrumentation APK, never to the ordinary plugin/runtime or release artifacts.
The additional TUN preview requires both separately verified executables. It
runs five actual TUN/browser scenarios on this emulator after the ordinary
regression suites; the default and Core-only paths do not start this service.
The routing preview adds two factory-consumer tests after the ordinary suites;
the ordinary tests continue using the checksum-verified official runtime.
USAGE
}
while [ "$#" -gt 0 ]; do
  case "$1" in
    --no-capture) CAPTURE_DNS=0 ;;
    --owned-udp-spike) UDP_SPIKE=1 ;;
    --owned-udp-mtu) UDP_SPIKE=1; UDP_MTU=1 ;;
    --native-dns-preview)
      shift
      if [ "$#" -eq 0 ] || [ -z "$1" ]; then usage >&2; exit 2; fi
      NATIVE_DNS_PREVIEW="$1"
      ;;
    --native-tun-preview)
      shift
      if [ "$#" -eq 0 ] || [ -z "$1" ]; then usage >&2; exit 2; fi
      NATIVE_TUN_PREVIEW="$1"
      ;;
    --native-routing-preview)
      shift
      if [ "$#" -eq 0 ] || [ -z "$1" ]; then usage >&2; exit 2; fi
      NATIVE_ROUTING_PREVIEW="$1"
      ;;
    --local-vless-transport|--vless-fixture-core)
      option="$1"
      shift
      if [ "$#" -eq 0 ] || [ -z "$1" ]; then usage >&2; exit 2; fi
      if [ "$option" = --local-vless-transport ]; then VLESS_TRANSPORT="$1"; else VLESS_CORE="$1"; fi
      ;;
    --help|-h) usage; exit 0 ;;
    *) echo "Unknown argument: $1" >&2; usage >&2; exit 2 ;;
  esac
  shift
done
if [[ -n "$MTU_TRIAL" ]]; then
  case "$MTU_TRIAL" in
    01-1500|02-4000|03-4000|04-1500) ;;
    01-all-1500|02-all-1500|03-fixture-1500|04-all-1500|05-fixture-1500)
      [[ "$VLESS_TRANSPORT" == vless-xhttp-h2-tls && "$VLESS_SMAPS" == on ]] || exit 2
      XHTTP_SCOPE=1 ;;
    *) exit 2 ;;
  esac
  [[ -n "$VLESS_TRANSPORT" && "$VLESS_SECONDS" == 180 && "$VLESS_TUN_DIAGNOSTICS" == false &&
      "$VLESS_CHURN" == false && "$VLESS_SCAN" == none && "${ANDROID_VLESS_CELLULAR:-false}" == false &&
      "${ANDROID_CONSUMER_SHA:-}" =~ ^[0-9a-f]{40}$ ]] || exit 2
fi
if (( UDP_SPIKE )); then
  if [[ "${GITHUB_ACTIONS:-}" != true || "${RUNNER_ENVIRONMENT:-}" != github-hosted ||
        "${RUNNER_OS:-}" != Linux || "${GITHUB_REF:-}" != refs/heads/fr/macos-connected-progress-cpu ||
        "${ANDROID_SERIAL:-}" != emulator-5554 || ! "${ANDROID_CONSUMER_SHA:-}" =~ ^[0-9a-f]{40}$ ||
        -n "$VLESS_TRANSPORT$VLESS_CORE$NATIVE_DNS_PREVIEW$NATIVE_TUN_PREVIEW$NATIVE_ROUTING_PREVIEW" ||
        "$VLESS_TUN_DIAGNOSTICS" != false || "$VLESS_CHURN" != false || "$VLESS_SCAN" != none ]]; then
    echo "Owned UDP requires a pinned runtime, an isolated hosted emulator and no other fixture." >&2
    exit 2
  fi
  if (( UDP_MTU )); then
    case "${ANDROID_UDP_MTU_TRIAL:-}" in 01-1500|02-4000) ;; *) exit 2 ;; esac
    [[ "${FIXTURE_TRANSPORT:-}" == udp-mtu ]] || exit 2
  fi
  CAPTURE_DNS=0
fi
case "$VLESS_TUN_DIAGNOSTICS" in true|false) ;; *) echo 'Invalid Android TUN diagnostics flag.' >&2; exit 2 ;; esac
case "$VLESS_SMAPS" in on|off) ;; *) echo 'Invalid Android smaps mode.' >&2; exit 2 ;; esac
case "$VLESS_SCAN" in
  none) ;;
  direct|vpn)
    [[ "$VLESS_TRANSPORT" == vless-raw-reality-vision && "$VLESS_TUN_DIAGNOSTICS" == false ]] || exit 2
    VLESS_SECONDS=60 ;;
  *) echo 'Invalid Android Wi-Fi scan mode.' >&2; exit 2 ;;
esac
if [ "$VLESS_TUN_DIAGNOSTICS" = true ]; then
  # The same tun2socks process serves every supported owned transport below.
  if [[ -z "$VLESS_TRANSPORT" || ( "$VLESS_SECONDS" != 2700 && "$VLESS_SECONDS" != 600 ) ]]; then
    echo 'Android TUN diagnostics require an owned 10- or 45-minute VLESS replay.' >&2
    exit 2
  fi
  VLESS_IDLE_SECONDS=120
fi
# The host socket diagnostic traces the Vision peer. GC uses the guest worker on all transports.
trace_vision_sockets() {
  [[ "$VLESS_CHURN" != true && "$VLESS_TRANSPORT" == vless-raw-reality-vision && ( "$VLESS_TUN_DIAGNOSTICS" == true || "$VLESS_SCAN" != none ) ]]
}

if [ -n "$VLESS_TRANSPORT" ] || [ -n "$VLESS_CORE" ]; then
  if [[ "${GITHUB_ACTIONS:-}" != true || "${RUNNER_ENVIRONMENT:-}" != github-hosted ||
        "${RUNNER_OS:-}" != Linux || "${GITHUB_REF:-}" != refs/heads/fr/macos-connected-progress-cpu ||
        "${ANDROID_SERIAL:-}" != emulator-5554 || ! -x "$VLESS_CORE" ||
        -n "$NATIVE_DNS_PREVIEW$NATIVE_TUN_PREVIEW$NATIVE_ROUTING_PREVIEW" ]]; then
    echo "The local VLESS soak requires the approved test branch and an owned GitHub-hosted Linux emulator." >&2
    exit 2
  fi
  case "$VLESS_TRANSPORT" in
    vless-raw-reality-vision|vless-websocket-tls|vless-xhttp-h2-tls) ;;
    *) echo "Unsupported local VLESS transport." >&2; exit 2 ;;
  esac
  case "$VLESS_SECONDS" in
    10|600|2700) ;;
    180) [[ -n "$MTU_TRIAL" ]] || exit 2 ;;
    60) [[ "$VLESS_SCAN" != none ]] || exit 2 ;;
    *) echo "Select a 10-, 600-, or 2700-second local VLESS soak." >&2; exit 2 ;;
  esac
  CAPTURE_DNS=0
fi
if [ -n "$NATIVE_TUN_PREVIEW" ] && [ -z "$NATIVE_DNS_PREVIEW" ]; then
  echo "Native TUN preview requires --native-dns-preview." >&2
  exit 2
fi

if [ -n "${FLUTTER_VLESS_ANDROID_RUNTIME_REPO:-}" ] ||
   [ -n "${ORG_GRADLE_PROJECT_flutterVlessAndroidRuntimeRepo:-}" ] ||
   [ -n "${ORG_GRADLE_PROJECT_flutterVlessXrayRuntimeVersion:-}" ] ||
   { [ -n "${XRAY_RUNTIME_VERSION:-}" ] && [ "$XRAY_RUNTIME_VERSION" != "26.11.9-protect1" ]; }; then
  echo "Security acceptance requires the committed official runtime; remove runtime overrides." >&2
  exit 2
fi

SDK_DIR="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
if [ -z "$SDK_DIR" ] && [ "$(uname -s)" = Darwin ] && [ -d "$HOME/Library/Android/sdk" ]; then
  SDK_DIR="$HOME/Library/Android/sdk"
fi
if [ -z "$SDK_DIR" ] || [ ! -x "$SDK_DIR/platform-tools/adb" ]; then
  echo "Set ANDROID_HOME or ANDROID_SDK_ROOT to an installed Android SDK." >&2
  exit 2
fi
export ANDROID_HOME="$SDK_DIR" ANDROID_SDK_ROOT="$SDK_DIR"
ADB="$SDK_DIR/platform-tools/adb"
if [ -z "${JAVA_HOME:-}" ] && [ "$(uname -s)" = Darwin ] &&
   [ -d "/Applications/Android Studio.app/Contents/jbr/Contents/Home" ]; then
  export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
fi
if [ -n "${JAVA_HOME:-}" ]; then export PATH="$JAVA_HOME/bin:$PATH"; fi
for executable in python3 flutter java; do
  command -v "$executable" >/dev/null || { echo "Missing required executable: $executable" >&2; exit 2; }
done

mkdir -p "$ROOT_DIR/build"
if [[ -n "$MTU_TRIAL" ]]; then
  OUT_DIR="$ROOT_DIR/build/android-mtu-ab/$MTU_TRIAL"
  mkdir "$OUT_DIR"
elif (( UDP_MTU )); then
  OUT_DIR="$ROOT_DIR/build/android-udp-mtu/$ANDROID_UDP_MTU_TRIAL"
  mkdir "$OUT_DIR"
else
  OUT_DIR="$(mktemp -d "$ROOT_DIR/build/android-security-emulator.XXXXXXXX")"
fi
PACKAGE=com.github.tfox.flutter_vless.test
ADVERSARY_PACKAGE=com.github.tfox.flutter_vless.adversary
RUNNER="$PACKAGE/androidx.test.runner.AndroidJUnitRunner"
CLASS_PREFIX=com.github.tfox.flutter_vless.xray.service
PHASE=preflight
SERIAL=""
FIXTURE_PID=""
DNS_PID=""
TEST_INSTALLED=0
EMULATOR_VALIDATED=0
ADVERSARY_INSTALLED=0
CAPTURE_STARTED=0
CAPTURE_WIFI_DISABLED=0
TUN_BROWSER_OWNED=0
TUN_WIFI_RESTORE=0
CAPTURE_SOURCE_PATH="$OUT_DIR/physical-dns.pcap"
CHECKS="$OUT_DIR/checks.tsv"
: > "$CHECKS"

# Python supplies a portable timeout on macOS and Linux. Termination only targets
# the process group created for this command, never another build/ADB process.
bounded() {
  local seconds="$1" log="$2"
  shift 2
  python3 - "$seconds" "$log" "$@" <<'PY'
import os, signal, subprocess, sys
seconds, log, command = float(sys.argv[1]), sys.argv[2], sys.argv[3:]
with open(log, 'wb') as output:
    process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
    try:
        code = process.wait(timeout=seconds)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        os.killpg(process.pid, signal.SIGTERM)
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
        output.write(b'\nHARNESS_ERROR: command timed out or was interrupted\n')
        code = 124
if code:
    print(f'Command failed ({code}); log: {log}', file=sys.stderr)
    with open(log, errors='replace') as output:
        print(''.join(output.readlines()[-60:]), file=sys.stderr)
raise SystemExit(code if code >= 0 else 128 - code)
PY
}

start_capture() {
  # Older emulators accept an absolute path. Emulator 37 restricts this command
  # to a bare filename within the selected AVD's console_out directory. Fall back
  # only for that explicit rejection; other capture failures remain failures.
  bounded 20 "$OUT_DIR/capture-start.log" "$ADB" -s "$SERIAL" emu network capture start "$CAPTURE_SOURCE_PATH" || return "$?"
  local capture_status=0
  python3 - "$OUT_DIR/capture-start.log" <<'PY' || capture_status=$?
import pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text()
if text.strip() == ("KO: <file> must be a bare filename (written under the AVD content directory); "
                    "path separators and '..' are not allowed"):
    raise SystemExit(2)
if re.search(r'^KO\b', text, re.M) or not re.search(r'^OK\s*$', text, re.M):
    raise SystemExit('Emulator failed to start network capture: ' + text)
PY
  if [ "$capture_status" -eq 2 ]; then
    bounded 20 "$OUT_DIR/capture-avd-path.log" "$ADB" -s "$SERIAL" emu avd path || return "$?"
    local capture_name="flutter-vless-dns-${OUT_DIR##*.}.pcap"
    CAPTURE_SOURCE_PATH="$(python3 - "$OUT_DIR/capture-avd-path.log" "$capture_name" <<'PY'
import pathlib, re, sys
lines = pathlib.Path(sys.argv[1]).read_text().splitlines()
if len(lines) != 2 or lines[1] != 'OK' or not pathlib.Path(lines[0]).is_absolute():
    raise SystemExit('Emulator did not identify its selected AVD content directory.')
directory = pathlib.Path(lines[0]).resolve(strict=True)
if not directory.is_dir() or not re.fullmatch(r'flutter-vless-dns-[A-Za-z0-9]+\.pcap', sys.argv[2]):
    raise SystemExit('Invalid selected AVD directory or unique capture filename.')
capture_directory = directory / 'console_out'
if capture_directory.is_symlink() or (capture_directory.exists() and not capture_directory.is_dir()):
    raise SystemExit('Refusing a redirected or invalid AVD capture directory.')
source = capture_directory / sys.argv[2]
if source.exists() or source.is_symlink():
    raise SystemExit('Refusing to overwrite an existing AVD capture file.')
print(source)
PY
)" || return "$?"
    bounded 20 "$OUT_DIR/capture-start-avd.log" "$ADB" -s "$SERIAL" emu network capture start "$capture_name" || return "$?"
    python3 - "$OUT_DIR/capture-start-avd.log" <<'PY' || return "$?"
import pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text()
if re.search(r'^KO\b', text, re.M) or not re.search(r'^OK\s*$', text, re.M):
    raise SystemExit('Emulator failed to start AVD network capture: ' + text)
PY
    CAPTURE_STARTED=1
    python3 - "$OUT_DIR/capture-start-avd.log" "$CAPTURE_SOURCE_PATH" <<'PY' || return "$?"
import pathlib, sys
lines = pathlib.Path(sys.argv[1]).read_text().splitlines()
if lines != ['OK: capturing to ' + sys.argv[2], 'OK']:
    raise SystemExit('Emulator did not confirm the expected unique AVD capture path.')
PY
  elif [ "$capture_status" -ne 0 ]; then
    return "$capture_status"
  fi
  CAPTURE_STARTED=1
}

stop_capture() {
  bounded 20 "$OUT_DIR/capture-stop.log" "$ADB" -s "$SERIAL" emu network capture stop || return "$?"
  python3 - "$OUT_DIR/capture-stop.log" <<'PY'
import pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text()
if re.search(r'^KO\b', text, re.M) or not re.search(r'^OK\s*$', text, re.M):
    raise SystemExit('Emulator failed to stop network capture: ' + text)
PY
  local capture_result=$?
  [ "$capture_result" -eq 0 ] || return "$capture_result"
  CAPTURE_STARTED=0
  if [ "$CAPTURE_SOURCE_PATH" != "$OUT_DIR/physical-dns.pcap" ]; then
    # Copy only this run's unique file from the selected emulator's reported
    # directory. Exclusive creation and O_NOFOLLOW avoid replacing other files.
    python3 - "$CAPTURE_SOURCE_PATH" "$OUT_DIR/physical-dns.pcap" <<'PY' || return "$?"
import os, pathlib, shutil, stat, sys
source, destination = map(pathlib.Path, sys.argv[1:])
with os.fdopen(os.open(source, os.O_RDONLY | os.O_NOFOLLOW), 'rb') as capture:
    if not stat.S_ISREG(os.fstat(capture.fileno()).st_mode):
        raise SystemExit('Emulator capture is not a regular file.')
    with destination.open('xb') as output:
        shutil.copyfileobj(capture, output)
source.unlink()
PY
  fi
}

cleanup() {
  local result=$?
  local original_result=$result
  # For paired UDP only, measure cleanup independently. The original test
  # status is always restored before writing summary.json and exiting.
  if (( UDP_MTU )); then result=0; fi
  trap - EXIT INT TERM
  set +e
  if [ "$original_result" -ne 0 ] && [ "$TEST_INSTALLED" -eq 1 ] && [ "$EMULATOR_VALIDATED" -eq 1 ]; then
    if [[ "$PHASE" == local-vless-soak && -n "$FIXTURE_PID" ]] && trace_vision_sockets; then
      kill -USR1 "$FIXTURE_PID" 2>/dev/null
    fi
    # Preserve primary crash/ANR evidence before force-stop/uninstall can erase
    # live context. Each read is bounded and failures never skip cleanup or
    # change the original test failure. The collector never prints raw logs.
    bounded 40 "$OUT_DIR/failure-capture-command.log" python3 "$ROOT_DIR/tool/capture_android_emulator_failure.py" \
      --adb "$ADB" --serial "$SERIAL" --package "$PACKAGE" --output "$OUT_DIR" --phase "$PHASE"
  fi
  if [ "$CAPTURE_STARTED" -eq 1 ]; then stop_capture; [ "$?" -eq 0 ] || result=1; fi
  if [ "$TEST_INSTALLED" -eq 1 ]; then
    # Stop our instrumentation and VPN before inspecting OS policy, so a timed
    # out test cannot enqueue another policy change during cleanup.
    bounded 20 "$OUT_DIR/cleanup-force-stop.log" "$ADB" -s "$SERIAL" shell am force-stop "$PACKAGE"
    [ "$?" -eq 0 ] || result=1
    bounded 20 "$OUT_DIR/cleanup-always-on-owner.log" "$ADB" -s "$SERIAL" shell settings --user 0 get secure always_on_vpn_app
    if [ "$?" -eq 0 ]; then
      local always_on_owner
      always_on_owner="$(python3 - "$OUT_DIR/cleanup-always-on-owner.log" <<'PY'
import pathlib, sys
print(pathlib.Path(sys.argv[1]).read_text().strip())
PY
)"
      if [ "$always_on_owner" = "$PACKAGE" ]; then
        # Android's live VPN manager must clear lockdown too. Removing our test
        # package does that after a crashed/timed-out OS policy test; writing only
        # secure settings would leave runtime policy in an inconsistent state.
        echo "OS policy cleanup required removal of the harness test package." >&2
        result=1
        bounded 60 "$OUT_DIR/cleanup-owned-lockdown.log" "$ADB" -s "$SERIAL" uninstall "$PACKAGE"
        if [ "$?" -eq 0 ]; then TEST_INSTALLED=0; fi
      fi
    else
      result=1
    fi
  fi
  if [ "$TEST_INSTALLED" -eq 1 ]; then
    if [[ "$VLESS_CHURN" == true && ! -s "$OUT_DIR/tcp-churn.json" ]]; then
      # Keep completed measurements after an instrumentation failure. An
      # absent/invalid receipt still fails the original test.
      "$ADB" -s "$SERIAL" exec-out run-as "$PACKAGE" cat files/tcp-churn.json > "$OUT_DIR/tcp-churn.partial" 2>/dev/null
      if python3 -m json.tool "$OUT_DIR/tcp-churn.partial" >/dev/null 2>&1; then
        mv "$OUT_DIR/tcp-churn.partial" "$OUT_DIR/tcp-churn.json"
      else
        rm -f "$OUT_DIR/tcp-churn.partial"
      fi
    fi
    bounded 20 "$OUT_DIR/cleanup-vpn-permission.log" "$ADB" -s "$SERIAL" shell appops set "$PACKAGE" ACTIVATE_VPN default
    [ "$?" -eq 0 ] || result=1
    if [ -n "$VLESS_TRANSPORT" ] || (( UDP_SPIKE )); then
      bounded 30 "$OUT_DIR/cleanup-owned-vless-apk.log" "$ADB" -s "$SERIAL" uninstall "$PACKAGE"
      [ "$?" -eq 0 ] || result=1
      bounded 20 "$OUT_DIR/cleanup-owned-vless-readback.log" "$ADB" -s "$SERIAL" shell pm list packages "$PACKAGE"
      [ "$?" -eq 0 ] || result=1
      if grep -Fq "package:$PACKAGE" "$OUT_DIR/cleanup-owned-vless-readback.log"; then result=1; fi
    fi
  fi
  if [ "$TUN_BROWSER_OWNED" -eq 1 ]; then
    # The dedicated fixture proved Chrome had no process before its suite.
    # A crashed instrumentation process cannot run its own @After cleanup.
    bounded 20 "$OUT_DIR/cleanup-owned-browser.log" "$ADB" -s "$SERIAL" shell am force-stop com.android.chrome
    [ "$?" -eq 0 ] || result=1
  fi
  if [ "$CHURN_MOBILE_DATA_DISABLED" -eq 1 ]; then
    bounded 20 "$OUT_DIR/cleanup-churn-mobile-data.log" "$ADB" -s "$SERIAL" shell svc data enable
    [ "$?" -eq 0 ] || result=1
  fi
  if [ "$CAPTURE_WIFI_DISABLED" -eq 1 ] || [ "$TUN_WIFI_RESTORE" -eq 1 ]; then
    # Stop instrumentation first: a timed-out handover test must not disable
    # virtual Wi-Fi again after the harness has restored its owned baseline.
    bounded 20 "$OUT_DIR/cleanup-wifi-enable.log" "$ADB" -s "$SERIAL" shell svc wifi enable
    [ "$?" -eq 0 ] || result=1
    bounded 20 "$OUT_DIR/cleanup-wifi-connect.log" "$ADB" -s "$SERIAL" shell cmd wifi connect-network AndroidWifi open
    [ "$?" -eq 0 ] || result=1
  fi
  if [ "$ADVERSARY_INSTALLED" -eq 1 ]; then
    # The standalone installer refuses existing packages. This flag is set only
    # after it confirms that this run successfully installed its disposable APK.
    bounded 30 "$OUT_DIR/cleanup-adversary.log" "$ADB" -s "$SERIAL" uninstall "$ADVERSARY_PACKAGE"
    [ "$?" -eq 0 ] || result=1
  fi
  if [ -n "$GUEST_SYN_DIR" ]; then
    "$ADB" -s "$SERIAL" shell touch "$GUEST_SYN_DIR/stop"
    if [ -n "$GUEST_SYN_PID" ]; then
      wait "$GUEST_SYN_PID" || result=1
      python3 "$ROOT_DIR/tool/android_churn_guest_syn.py" "$VLESS_INPUT_DIR/guest-syn.txt" "$OUT_DIR" || result=1
    fi
    "$ADB" -s "$SERIAL" shell rm -f "$GUEST_SYN_DIR/observer" "$GUEST_SYN_DIR/stop"
    "$ADB" -s "$SERIAL" shell rmdir "$GUEST_SYN_DIR"
    rm -f "$VLESS_INPUT_DIR/guest-syn.txt" "$VLESS_INPUT_DIR/observer"
  fi
  for fixture in "$FIXTURE_PID" "$DNS_PID"; do
    if [ -n "$fixture" ] && kill -0 "$fixture" 2>/dev/null; then
      kill "$fixture" 2>/dev/null
    fi
    if [ -n "$fixture" ]; then
      wait "$fixture" 2>/dev/null
      if [ "$?" -ne 0 ] && [ -n "$VLESS_TRANSPORT" ]; then result=1; fi
    fi
  done
  if [ -n "$VLESS_SAMPLER_PID" ]; then
    if kill -0 "$VLESS_SAMPLER_PID" 2>/dev/null; then kill "$VLESS_SAMPLER_PID" 2>/dev/null; fi
    wait "$VLESS_SAMPLER_PID" 2>/dev/null
    local sampler_status=$?
    if [ ! -s "$OUT_DIR/vless-resource-coverage.json" ]; then
      printf '{"sampler_exit":%d,"samples":0}\n' "$sampler_status" > "$OUT_DIR/vless-resource-coverage.json"
    fi
  fi
  if [ -n "${VLESS_GC_LOG_PID:-}" ]; then
    kill "$VLESS_GC_LOG_PID" 2>/dev/null
    wait "$VLESS_GC_LOG_PID" 2>/dev/null
  fi
  if [ -n "$VLESS_INPUT_DIR" ]; then
    rm -f -- "$VLESS_INPUT_DIR/input"
    [ "$?" -eq 0 ] || result=1
    rmdir "$VLESS_INPUT_DIR"
    [ "$?" -eq 0 ] || result=1
  fi
  if (( UDP_MTU && result == 0 && TEST_INSTALLED == 1 )); then
    if grep -Fxq null "$OUT_DIR/cleanup-always-on-owner.log" &&
       grep -Fxq Success "$OUT_DIR/cleanup-owned-vless-apk.log" &&
       [ ! -s "$OUT_DIR/cleanup-owned-vless-readback.log" ]; then
      printf 'verified\n' > "$OUT_DIR/cleanup-verified.log" || result=1
    else
      result=1
    fi
  fi
  # An interrupted/incomplete script must never become a successful report,
  # even when a shell parser error leaves EXIT with a stale zero status.
  if [ "$result" -eq 0 ] && [ "$PHASE" != complete ]; then result=1; fi
  if [ "$original_result" -ne 0 ]; then result=$original_result; fi
  python3 - "$OUT_DIR" "$SERIAL" "$result" "$PHASE" "$CAPTURE_DNS" "$NATIVE_TUN_PREVIEW" "${NATIVE_ROUTING_PREVIEW:-}" <<'PY'
import json, pathlib, sys
output, serial, code, phase, capture, tun_requested, routing_requested = sys.argv[1:]
checks = []
for line in (pathlib.Path(output) / 'checks.tsv').read_text().splitlines():
    name, count, skipped = line.split('\t')
    checks.append({'name': name, 'passed_tests': int(count), 'skipped_tests': int(skipped)})
summary = {'passed': code == '0', 'exit_code': int(code), 'emulator': serial,
           'checks': checks, 'dns_physical_capture_requested': capture == '1',
           'dns_physical_capture_verified': any(check['name'] == 'physical-dns-capture' for check in checks),
           'native_routing_preview_requested': bool(routing_requested),
           'native_routing_preview_verified': any(check['name'] == 'native-routing-selection' and check['passed_tests'] == 2 and check['skipped_tests'] == 0 for check in checks),
           'native_tun_preview_requested': bool(tun_requested),
           'native_tun_preview_verified': any(check['name'] == 'native-preview-vpn' and check['passed_tests'] == 5 and check['skipped_tests'] == 0 for check in checks),
           'instrumentation_passed_tests': sum(check['passed_tests'] for check in checks if check['name'] != 'physical-dns-capture'),
           'instrumentation_skipped_tests': sum(check['skipped_tests'] for check in checks),
           'last_phase': phase, 'artifacts': output}
(pathlib.Path(output) / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
print(('PASS' if summary['passed'] else 'FAIL') + ': Android security emulator; artifacts: ' + output)
PY
  exit "$result"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

echo "Android security acceptance artifacts: $OUT_DIR"
bounded 20 "$OUT_DIR/devices.log" "$ADB" devices
SERIAL="$(python3 - "$OUT_DIR/devices.log" "${ANDROID_SERIAL:-}" <<'PY'
import pathlib, re, sys
rows = [line.split() for line in pathlib.Path(sys.argv[1]).read_text().splitlines()]
online = [row[0] for row in rows if len(row) >= 2 and row[1] == 'device']
selected = sys.argv[2]
if selected:
    if not re.fullmatch(r'emulator-[0-9]+', selected) or selected not in online:
        raise SystemExit('ANDROID_SERIAL must identify an online emulator; physical devices are refused.')
else:
    emulators = [serial for serial in online if re.fullmatch(r'emulator-[0-9]+', serial)]
    if len(emulators) != 1:
        raise SystemExit('Set ANDROID_SERIAL to one dedicated, already booted emulator.')
    selected = emulators[0]
print(selected)
PY
)"
bounded 20 "$OUT_DIR/emulator-properties.log" "$ADB" -s "$SERIAL" shell getprop
python3 - "$OUT_DIR/emulator-properties.log" <<'PY'
import pathlib, sys
text = pathlib.Path(sys.argv[1]).read_text()
if '[ro.kernel.qemu]: [1]' not in text and '[ro.boot.qemu]: [1]' not in text:
    raise SystemExit('Refusing a device that does not report emulator/QEMU identity.')
if '[sys.boot_completed]: [1]' not in text:
    raise SystemExit('Selected emulator has not completed boot.')
PY
EMULATOR_VALIDATED=1
if [ -n "$VLESS_TRANSPORT" ] || (( UDP_SPIKE )); then
  bounded 20 "$OUT_DIR/vless-package-baseline.log" "$ADB" -s "$SERIAL" shell pm list packages "$PACKAGE"
  bounded 20 "$OUT_DIR/vless-owner-baseline.log" "$ADB" -s "$SERIAL" shell settings --user 0 get secure always_on_vpn_app
  if grep -Fq "package:$PACKAGE" "$OUT_DIR/vless-package-baseline.log" ||
     ! grep -Fxq null "$OUT_DIR/vless-owner-baseline.log" ||
     ! grep -Fxq '[ro.build.version.sdk]: [35]' "$OUT_DIR/emulator-properties.log"; then
    echo "The VLESS soak requires a fresh API 35 emulator without the test package or an always-on VPN." >&2
    exit 2
  fi
fi

# Connect only the dedicated emulator to its standard virtual access point.
# Physical resolver and handover tests must not inherit a disconnected Wi-Fi
# state left by an earlier test session. This never operates on host Wi-Fi.
bounded 20 "$OUT_DIR/emulator-wifi-enable.log" "$ADB" -s "$SERIAL" shell svc wifi enable
bounded 20 "$OUT_DIR/emulator-wifi-connect.log" "$ADB" -s "$SERIAL" shell cmd wifi connect-network AndroidWifi open

PHASE=build
PREVIEW_GRADLE_ARGS=()
if [ -n "$NATIVE_DNS_PREVIEW" ]; then
  PHASE=verify-native-preview
  bounded 30 "$OUT_DIR/native-preview-verification.json" python3 "$ROOT_DIR/tool/verify_android_dns_preview.py" --directory "$NATIVE_DNS_PREVIEW"
  NATIVE_DNS_PREVIEW="$(python3 - "$NATIVE_DNS_PREVIEW" <<'PY'
from pathlib import Path
import sys
print(Path(sys.argv[1]).resolve())
PY
)"
  NATIVE_DNS_PREVIEW_SHA="$(python3 - "$OUT_DIR/native-preview-verification.json" <<'PY'
import json,sys
print(json.load(open(sys.argv[1]))['artifact_sha256'])
PY
)"
  PREVIEW_GRADLE_ARGS=("-PflutterVlessNativeDnsPreviewDir=$NATIVE_DNS_PREVIEW")
fi
if [ -n "$NATIVE_TUN_PREVIEW" ]; then
  PHASE=verify-native-tun-preview
  bounded 30 "$OUT_DIR/native-tun-preview-verification.json" python3 "$ROOT_DIR/tool/verify_android_tun_preview.py" --directory "$NATIVE_TUN_PREVIEW"
  NATIVE_TUN_PREVIEW="$(python3 - "$NATIVE_TUN_PREVIEW" <<'PY'
from pathlib import Path
import sys
print(Path(sys.argv[1]).resolve())
PY
)"
  NATIVE_TUN_PREVIEW_SHA="$(python3 - "$OUT_DIR/native-tun-preview-verification.json" "$OUT_DIR/native-preview-verification.json" <<'PY'
import json,sys
tun,core = [json.load(open(path)) for path in sys.argv[1:]]
if tun['arch'] != core['arch']:
    raise SystemExit('Native preview executables require the same ABI.')
print(tun['artifact_sha256'])
PY
)"
fi
if [ -n "$NATIVE_ROUTING_PREVIEW" ]; then
  PHASE=verify-native-routing-preview
  bounded 30 "$OUT_DIR/native-routing-preview-verification.json" python3 "$ROOT_DIR/tool/verify_android_routing_preview.py" --directory "$NATIVE_ROUTING_PREVIEW"
  NATIVE_ROUTING_PREVIEW="$(python3 - "$NATIVE_ROUTING_PREVIEW" <<'PY'
from pathlib import Path
import sys
print(Path(sys.argv[1]).absolute())
PY
)"
  NATIVE_ROUTING_PREVIEW_SHA="$(python3 - "$OUT_DIR/native-routing-preview-verification.json" "$OUT_DIR/native-preview-verification.json" <<'PY'
from pathlib import Path
import json,sys
routing = json.load(open(sys.argv[1]))
if Path(sys.argv[2]).exists() and json.load(open(sys.argv[2]))['arch'] != routing['arch']:
    raise SystemExit('Native preview executables require the same ABI.')
print(routing['artifact_sha256'])
PY
)"
  PREVIEW_GRADLE_ARGS+=("-PflutterVlessNativeRoutingPreviewDir=$NATIVE_ROUTING_PREVIEW")
fi
# Keep the ordinary APK's VPN service set intact. Android opts the entire app
# out of Always-on if any declared VPN service opts out, as this private host
# deliberately does. Only the final five-case suite receives the second APK.
PHASE=build
echo "Building the Android test APK with strict official-runtime verification..."
BUILD_ROOT="$ROOT_DIR"
if (( UDP_MTU )); then
  BUILD_ROOT="$ROOT_DIR/build/android-udp-mtu-host-$ANDROID_UDP_MTU_TRIAL"
  python3 "$ROOT_DIR/tool/fixtures/android_udp_mtu.py"
elif (( XHTTP_SCOPE )); then
  BUILD_ROOT="$ROOT_DIR/build/android-xhttp-scope-host"
fi
# Reinstall and verify exactly the first scope APK for all five phases.
if (( ! XHTTP_SCOPE )) || [[ "$MTU_TRIAL" == 01-all-1500 ]]; then
  (cd "$BUILD_ROOT/example" && bounded 300 "$OUT_DIR/flutter-pub-get.log" flutter pub get)
  (cd "$BUILD_ROOT/example/android" && bounded 1200 "$OUT_DIR/gradle-build.log" ./gradlew \
    :flutter_vless_android:assembleDebugAndroidTest \
    ${PREVIEW_GRADLE_ARGS[@]+"${PREVIEW_GRADLE_ARGS[@]}"} \
    -PflutterVlessOfficialRuntimeVerification=true --dependency-verification=strict --console=plain --stacktrace)
fi
APK="$BUILD_ROOT/example/build/flutter_vless_android/outputs/apk/androidTest/debug/flutter_vless_android-debug-androidTest.apk"
if [ ! -f "$APK" ]; then echo "Expected freshly built AndroidTest APK is missing: $APK" >&2; exit 1; fi
if [ -n "$NATIVE_DNS_PREVIEW" ]; then
  PHASE=verify-preview-apk
  PREVIEW_APK_ARGS=(--apk "$APK" --core-verification "$OUT_DIR/native-preview-verification.json")
  bounded 30 "$OUT_DIR/native-preview-apk-verification.json" python3 "$ROOT_DIR/tool/verify_android_preview_apk.py" "${PREVIEW_APK_ARGS[@]}"
fi
if [ -n "$NATIVE_ROUTING_PREVIEW" ]; then
  PHASE=verify-routing-preview-apk
  bounded 30 "$OUT_DIR/native-routing-preview-apk-verification.json" python3 "$ROOT_DIR/tool/verify_android_routing_preview.py" --directory "$NATIVE_ROUTING_PREVIEW" --apk "$APK"
fi
PHASE=install
bounded 90 "$OUT_DIR/install.log" "$ADB" -s "$SERIAL" install -r -t "$APK"
TEST_INSTALLED=1
if [[ -n "$VLESS_TRANSPORT" || "$UDP_SPIKE" == 1 ]] && [ -n "${ANDROID_CONSUMER_SHA:-}" ]; then
  PHASE=verify-published-android-runtime
  bounded 60 "$OUT_DIR/published-runtime.json" python3 "$ROOT_DIR/tool/verify_android_soak_runtime.py" \
    "$APK" "$ADB" "$SERIAL" "$PACKAGE"
fi
bounded 20 "$OUT_DIR/initial-force-stop.log" "$ADB" -s "$SERIAL" shell am force-stop "$PACKAGE"
bounded 20 "$OUT_DIR/authorize-vpn.log" "$ADB" -s "$SERIAL" shell appops set "$PACKAGE" ACTIVATE_VPN allow
bounded 20 "$OUT_DIR/vpn-permission.log" "$ADB" -s "$SERIAL" shell appops get "$PACKAGE" ACTIVATE_VPN
python3 - "$OUT_DIR/vpn-permission.log" <<'PY'
import pathlib, re, sys
if not re.search(r'ACTIVATE_VPN:\s*allow\b', pathlib.Path(sys.argv[1]).read_text()):
    raise SystemExit('ACTIVATE_VPN was not granted to the test APK.')
PY

if [[ -z "$VLESS_TRANSPORT" && "$UDP_SPIKE" == 0 ]]; then
PHASE=fixtures
# Refuse occupied fixture ports instead of reusing, replacing, or killing any
# existing listener. Bind checks include the UDP socket used by the native test.
python3 - "$NATIVE_DNS_PREVIEW" <<'PY'
import socket
import sys
sockets = []
try:
    fixture_ports = [(18080, socket.SOCK_STREAM), (18082, socket.SOCK_DGRAM), (18083, socket.SOCK_STREAM)]
    fixture_ports += [(p, socket.SOCK_STREAM) for p in range(18280, 18286 if sys.argv[1] else 18284)]
    for port, kind in fixture_ports:
        sock = socket.socket(socket.AF_INET, kind)
        sockets.append(sock)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(('127.0.0.1', port))
finally:
    for sock in sockets:
        sock.close()
PY
python3 "$ROOT_DIR/tool/android_protection_fixture.py" --relay-readiness > "$OUT_DIR/protection-fixture.log" 2>&1 &
FIXTURE_PID=$!
DNS_FIXTURE_ARGS=()
if [ -n "$NATIVE_DNS_PREVIEW" ]; then DNS_FIXTURE_ARGS=(--native-preview); fi
python3 "$ROOT_DIR/tool/android_dns_fixture.py" --events "$OUT_DIR/dns-events.jsonl" ${DNS_FIXTURE_ARGS[@]+"${DNS_FIXTURE_ARGS[@]}"} > "$OUT_DIR/dns-fixture.log" 2>&1 &
DNS_PID=$!
python3 - "$FIXTURE_PID" "$DNS_PID" "$OUT_DIR" "$NATIVE_DNS_PREVIEW" <<'PY'
import os, pathlib, socket, sys, time
pids = [int(value) for value in sys.argv[1:3]]
directory = pathlib.Path(sys.argv[3])
deadline = time.monotonic() + 15
while time.monotonic() < deadline:
    for pid in pids:
        os.kill(pid, 0)
    for name in ('protection-fixture.log', 'dns-fixture.log'):
        if 'Traceback' in (directory / name).read_text():
            raise SystemExit('Fixture startup failed; inspect ' + str(directory / name))
    try:
        ports = [18080, 18083, 18280, 18281, 18282, 18283] + ([18284, 18285] if sys.argv[4] else [])
        for port in ports:
            with socket.create_connection(('127.0.0.1', port), timeout=.5):
                pass
        break
    except OSError:
        time.sleep(.1)
else:
    raise SystemExit('Loopback fixture readiness timed out.')
PY

fi

instrument() {
  local label="$1" selection="$2" expected="$3" allow_skips="$4"
  shift 4
  PHASE="$label"
  echo "Running $label..."
  local timeout=600
  if [ "$label" = owned-udp-spike ]; then timeout=160; fi
  if [ "$label" = local-vless-soak ]; then timeout=$((VLESS_SECONDS + VLESS_IDLE_SECONDS + 120)); fi
  bounded "$timeout" "$OUT_DIR/$label.log" "$ADB" -s "$SERIAL" shell am instrument -w -r \
    -e class "$selection" "$@" "$RUNNER" || return "$?"
  # ADB often exits zero for failed tests or an instrumentation crash. Require
  # every expected test to finish successfully, plus the final JUnit summary.
  python3 - "$OUT_DIR/$label.log" "$expected" "$allow_skips" "$CHECKS" "$label" <<'PY' || return "$?"
import pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text(errors='replace')
expected = int(sys.argv[2])
allow_skips = sys.argv[3] == '1'
statuses = [int(value) for value in re.findall(r'^INSTRUMENTATION_STATUS_CODE:\s*(-?\d+)\s*$', text, re.M)]
summaries = re.findall(r'^OK \((\d+) tests?\)\s*$', text, re.M)
codes = re.findall(r'^INSTRUMENTATION_CODE:\s*(-?\d+)\s*$', text, re.M)
passed, skipped = statuses.count(0), statuses.count(-4)
good = (passed + skipped == expected and statuses.count(1) == expected and
        all(code in ((0, 1, -4) if allow_skips else (0, 1)) for code in statuses) and
        summaries == [str(expected)] and codes == ['-1'])
if re.search(r'INSTRUMENTATION_FAILED|INSTRUMENTATION_ABORTED|shortMsg=|FAILURES!!!|HARNESS_ERROR:', text):
    good = False
if not good:
    print(text, file=sys.stderr)
    raise SystemExit(f'Expected {expected} completed tests without failure; assumption skips allowed: {allow_skips}.')
with open(sys.argv[4], 'a') as checks:
    checks.write(f'{sys.argv[5]}\t{passed}\t{skipped}\n')
print(f'PASS: {passed} tests; SKIP: {skipped} unavailable transport prerequisites')
PY
  # Test @After issues STOP; force-stop also removes any leftover test service
  # before starting another suite without touching another application.
  bounded 20 "$OUT_DIR/$label-force-stop.log" "$ADB" -s "$SERIAL" shell am force-stop "$PACKAGE"
}

use_emulator_cellular() {
  # Reassert the modem's data registration after handover. Some emulator
  # images drop the cellular data call while Wi-Fi is preferred. The following
  # native transport assertion still fails if registration does not recover.
  bounded 20 "$OUT_DIR/capture-cellular-register.log" "$ADB" -s "$SERIAL" emu gsm data home
  bounded 20 "$OUT_DIR/capture-cellular-enable.log" "$ADB" -s "$SERIAL" shell svc data enable
  bounded 20 "$OUT_DIR/capture-cellular-retain.log" "$ADB" -s "$SERIAL" shell settings put global mobile_data_always_on 1
  CAPTURE_WIFI_DISABLED=1
  bounded 20 "$OUT_DIR/capture-wifi-disable.log" "$ADB" -s "$SERIAL" shell svc wifi disable
  python3 - "$ADB" "$SERIAL" <<'PY'
import subprocess, sys, time
deadline = time.monotonic() + 15
while time.monotonic() < deadline:
    result = subprocess.run([sys.argv[1], '-s', sys.argv[2], 'shell', 'cmd', 'wifi', 'status'],
                            capture_output=True, text=True, timeout=5, check=True)
    if 'Wifi is disabled' in result.stdout:
        break
    time.sleep(.2)
else:
    raise SystemExit('Emulator Wi-Fi remained active; physical capture would be incomplete.')
PY
  # The modem becomes available asynchronously after virtual Wi-Fi disconnects.
  # Require a real cellular transport before starting a WAN-only packet capture.
  instrument capture-transport "$CLASS_PREFIX.ProtectedHostTrafficTest#emulatorCellularCaptureTransportReady" 1 0
}

if (( UDP_SPIKE )); then
  python3 "$ROOT_DIR/tool/android_vless_resources.py" --adb "$ADB" --serial "$SERIAL" \
    --seconds 180 --transport owned-udp-downlink --out "$OUT_DIR" > "$OUT_DIR/vless-resource-sampler.log" 2>&1 &
  VLESS_SAMPLER_PID=$!
  status=0
  udp_args=(-e ownedUdpSpike true)
  if (( UDP_MTU )); then udp_args+=(-e ownedUdpMtu "${ANDROID_UDP_MTU_TRIAL##*-}"); fi
  instrument owned-udp-spike "$CLASS_PREFIX.OwnedUdpSpikeDeviceTest#pacedUdpDownlink" 1 0 \
    "${udp_args[@]}" || status=$?
  # Keep the byte and sequence accounting even if instrumentation rejected loss.
  bounded 20 "$OUT_DIR/udp-spike.json" "$ADB" -s "$SERIAL" exec-out run-as "$PACKAGE" cat files/udp-spike.json
  python3 -m json.tool "$OUT_DIR/udp-spike.json" >/dev/null
  cp "$OUT_DIR/udp-spike.json" "$OUT_DIR/vless-receipt.json"
  if (( status != 0 )); then exit "$status"; fi
  PHASE=complete
  exit 0
fi

if [ -n "$VLESS_TRANSPORT" ]; then
  if [[ "$VLESS_CHURN" == true ]]; then
    # Eliminate virtual modem rate shaping as an uncontrolled comparison variable.
    bounded 10 "$OUT_DIR/churn-network-before.log" "$ADB" -s "$SERIAL" emu network status
    bounded 10 "$OUT_DIR/churn-network-speed.log" "$ADB" -s "$SERIAL" emu network speed full
    bounded 10 "$OUT_DIR/churn-network-delay.log" "$ADB" -s "$SERIAL" emu network delay none
    bounded 10 "$OUT_DIR/churn-network-after.log" "$ADB" -s "$SERIAL" emu network status
  fi
  if [[ "${ANDROID_VLESS_CELLULAR:-false}" == true ]]; then
    [[ "$VLESS_SCAN" == none ]] || exit 2
    use_emulator_cellular
  fi
  if [[ "${ANDROID_VLESS_CHURN_PIN_WIFI:-false}" == true ]]; then
    [[ "${ANDROID_VLESS_GUEST_SYN:-false}" == true && "$VLESS_TRANSPORT" == vless-websocket-tls ]]
    [[ "$VLESS_CHURN" == true && "$RUNNER_ENVIRONMENT" == github-hosted && "$RUNNER_OS" == Linux ]]
    # Select the dedicated AVD's built-in Wi-Fi as its default underlay
    # and keep the system validation service enabled with its original endpoints.
    mobile_state="$("$ADB" -s "$SERIAL" shell settings get global mobile_data | tr -d '\r')"
    if [[ "$mobile_state" != 0 ]]; then
      bounded 20 "$OUT_DIR/churn-mobile-data-off.log" "$ADB" -s "$SERIAL" shell svc data disable
      CHURN_MOBILE_DATA_DISABLED=1
    fi
    for attempt in 1 2; do
      bounded 20 "$OUT_DIR/churn-wifi-on-$attempt.log" "$ADB" -s "$SERIAL" shell svc wifi enable
      bounded 20 "$OUT_DIR/churn-wifi-connect-$attempt.log" "$ADB" -s "$SERIAL" shell cmd wifi connect-network AndroidWifi open
      if instrument "churn-wifi-ready-$attempt" "$CLASS_PREFIX.SessionRecoveryDeviceTest#validatedWifiBeforeChurn" 1 0; then break; fi
      if [[ "$attempt" == 2 ]]; then exit 1; fi
      bounded 20 "$OUT_DIR/churn-wifi-reconnect.log" "$ADB" -s "$SERIAL" shell svc wifi disable
      sleep 3
    done
  fi
  PHASE=local-vless-fixture
  VLESS_INPUT_DIR="$(mktemp -d "${RUNNER_TEMP:?}/android-vless-input.XXXXXXXX")"
  peer_args=(--core "$VLESS_CORE")
  if [[ "$VLESS_CHURN" == true ]]; then peer_args+=(--churn-wire "$OUT_DIR/churn-peer-wire.json"); fi
  if trace_vision_sockets; then
    peer_args+=(--tcp-stall-diagnostics)
  fi
  python3 "$ROOT_DIR/tool/android_vless_soak_fixture.py" "${peer_args[@]}" \
    --transport "$VLESS_TRANSPORT" --manifest "$VLESS_INPUT_DIR/input" > "$OUT_DIR/vless-peer.log" 2>&1 &
  FIXTURE_PID=$!
  for ((attempt=0; attempt<40; attempt++)); do
    kill -0 "$FIXTURE_PID" 2>/dev/null || { echo "Owned VLESS fixture did not start." >&2; exit 1; }
    if [ -s "$VLESS_INPUT_DIR/input" ] && grep -q '^Android VLESS fixture ready:' "$OUT_DIR/vless-peer.log"; then break; fi
    sleep 0.5
  done
  grep -q '^Android VLESS fixture ready:' "$OUT_DIR/vless-peer.log"
  fixture_input="$(cat "$VLESS_INPUT_DIR/input")"
  [[ "$fixture_input" =~ ^[A-Za-z0-9_=-]+$ ]]
  instrumentation_args=(-e durationSeconds "$VLESS_SECONDS" -e ownedVlessFixture "$fixture_input")
  if [[ -n "$MTU_TRIAL" ]]; then instrumentation_args+=(-e mtuTrial "$MTU_TRIAL"); fi
  if [[ "$VLESS_SCAN" != none ]]; then instrumentation_args+=(-e wifiScanControl "$VLESS_SCAN"); fi
  resource_args=(--adb "$ADB" --serial "$SERIAL" --seconds "$((VLESS_SECONDS + VLESS_IDLE_SECONDS + 120))"
                 --transport "$VLESS_TRANSPORT" --out "$OUT_DIR")
  if [ "$VLESS_TUN_DIAGNOSTICS" = true ]; then
    "$ADB" -s "$SERIAL" logcat -v brief -s 'FlutterVlessTunGcTest:I' > "$OUT_DIR/vless-tun-gc.log" 2>&1 &
    VLESS_GC_LOG_PID=$!
    instrumentation_args+=(-e traceTunGc true -e idleAfterSeconds "$VLESS_IDLE_SECONDS")
    if [[ "$VLESS_SMAPS" == on ]]; then resource_args+=(--tun-smaps); fi
  fi
  if [[ "$VLESS_SCAN" != direct ]]; then
    python3 "$ROOT_DIR/tool/android_vless_resources.py" "${resource_args[@]}" \
      > "$OUT_DIR/vless-resource-sampler.log" 2>&1 &
    VLESS_SAMPLER_PID=$!
  fi
  if [[ "$VLESS_CHURN" == true ]]; then
    [[ "$VLESS_TUN_DIAGNOSTICS" == true && "$VLESS_SCAN" == none ]]
    if [[ "${ANDROID_VLESS_CHURN_ALIGN:-false}" == true ]]; then
      [[ "${ANDROID_VLESS_GUEST_SYN:-false}" == true && "${ANDROID_VLESS_CHURN_PIN_WIFI:-false}" == false ]]
      instrumentation_args+=(-e churnFirstAtMs 322000)
    fi
    if [[ "${ANDROID_VLESS_GUEST_SYN:-false}" == true ]]; then
      [[ "$RUNNER_OS" == Linux && "$RUNNER_ENVIRONMENT" == github-hosted ]]
      case "$VLESS_TRANSPORT" in
        vless-raw-reality-vision|vless-websocket-tls|vless-xhttp-h2-tls) ;;
        *) echo 'Unexpected short-connection fixture' >&2; exit 2 ;;
      esac
      # A separate passive observer on the disposable userdebug guest. It opens only
      # tun0, captures a fixed IPv4/TCP header prefix and exits on our own stop file.
      cc="$ANDROID_SDK_ROOT/ndk/28.2.13676358/toolchains/llvm/prebuilt/linux-x86_64/bin/x86_64-linux-android35-clang"
      "$cc" -std=c17 -D_DEFAULT_SOURCE -O2 -Wall -Wextra -Werror "$ROOT_DIR/tool/fixtures/android_churn_syn.c" -o "$VLESS_INPUT_DIR/observer"
      GUEST_SYN_DIR="/data/local/tmp/churn-syn-${OUT_DIR##*.}"
      "$ADB" -s "$SERIAL" shell mkdir "$GUEST_SYN_DIR"
      "$ADB" -s "$SERIAL" push "$VLESS_INPUT_DIR/observer" "$GUEST_SYN_DIR/observer" >/dev/null
      "$ADB" -s "$SERIAL" shell chmod 755 "$GUEST_SYN_DIR/observer"
      "$ADB" -s "$SERIAL" exec-out su 0 "$GUEST_SYN_DIR/observer" "$GUEST_SYN_DIR/stop" >"$VLESS_INPUT_DIR/guest-syn.txt" &
      GUEST_SYN_PID=$!
    fi
    instrument local-vless-churn "$CLASS_PREFIX.SessionRecoveryDeviceTest#shortOwnedTcpConnectionsAndIdle" 1 0 "${instrumentation_args[@]}"
    bounded 20 "$OUT_DIR/tcp-churn.json" "$ADB" -s "$SERIAL" exec-out run-as "$PACKAGE" cat files/tcp-churn.json
    kill -0 "$FIXTURE_PID"
    PHASE=complete
    exit 0
  fi
  instrument local-vless-soak "$CLASS_PREFIX.SessionRecoveryDeviceTest#positiveSustainedControlledVpnTraffic" 1 0 \
    "${instrumentation_args[@]}"
  bounded 20 "$OUT_DIR/vless-device.log" "$ADB" -s "$SERIAL" logcat -d -s 'FlutterVlessRecoveryTest:I'
  if [[ "$VLESS_SCAN" != none ]]; then
    "$ADB" -s "$SERIAL" logcat -d -v epoch -s 'WifiNative:D' 'FlutterVlessRecoveryTest:I' |
      grep -E 'Scan result ready event|WifiScanRequested|DirectWifiScanDone|OwnedVlessDone' > "$OUT_DIR/wifi-scans.log"
    python3 - "$OUT_DIR/wifi-scans.log" <<'PYSCAN'
import sys
from pathlib import Path
lines = Path(sys.argv[1]).read_text().splitlines()
requests = [float(line.split()[0]) for line in lines if 'WifiScanRequested' in line]
results = [float(line.split()[0]) for line in lines if 'Scan result ready event' in line]
if len(requests) != 2 or not all(any(-0.5 < result - at < 5 for result in results) for at in requests):
    raise SystemExit('Each Wi-Fi scan request needs a matching system completion.')
PYSCAN
    if [[ "$VLESS_SCAN" == direct ]]; then
      grep -q 'DirectWifiScanDone bytes=314572800 ' "$OUT_DIR/wifi-scans.log"
      PHASE=complete
      exit 0
    fi
  fi
  if [ "$VLESS_TUN_DIAGNOSTICS" = true ]; then
    grep -q 'TraceActive elapsedMs=' "$OUT_DIR/vless-tun-gc.log"
    grep -q 'TunGc elapsedMs=' "$OUT_DIR/vless-tun-gc.log"
  fi
  python3 - "$OUT_DIR" "$VLESS_TRANSPORT" "$VLESS_SECONDS" "$VLESS_IDLE_SECONDS" <<'PYRUN'
import json, os, re, sys
from pathlib import Path

output, expected_transport, expected_duration = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
expected_idle = int(sys.argv[4])
text = (output / "vless-device.log").read_text()
rows = re.findall(r"OwnedVlessDone transport=([a-z0-9-]+) seconds=(\d+) bytes=(\d+) elapsedMs=(\d+) startedAtMs=(\d+)", text)
trial = os.getenv("ANDROID_VLESS_MTU_TRIAL")
if trial:
    # The same AVD retains previous applications' logcat lines. Never clear it.
    stamps = re.findall(rf"MtuTrial id={re.escape(trial)} .*? startedAtMs=(\d+)", text)
    if len(stamps) != 1:
        raise SystemExit("Expected one guest MTU observation for the selected trial.")
    rows = [row for row in rows if row[-1] == stamps[0]]
expected_bytes = 5 * 1024 * 1024 * expected_duration
if len(rows) != 1 or rows[0][:3] != (expected_transport, str(expected_duration), str(expected_bytes)):
    raise SystemExit("Expected one exact successful VLESS fixture receipt.")
elapsed_ms, started_at_ms = map(int, rows[0][3:])
if started_at_ms <= 0:
    raise SystemExit("Expected a positive VLESS duration start time.")
if not expected_duration * 1000 - 1000 <= elapsed_ms <= expected_duration * 1000 + 5000:
    raise SystemExit("Owned VLESS fixture missed the sustained transfer duration.")
receipt = {
    "head": os.environ["GITHUB_SHA"], "transport": expected_transport, "seconds": expected_duration,
    "requested_underlay": "cellular" if os.environ.get("ANDROID_VLESS_CELLULAR") == "true" else "wifi",
    "verified_bytes": expected_bytes, "elapsed_ms": elapsed_ms, "started_ms": started_at_ms,
    "mbit_s": 8 * expected_bytes / elapsed_ms / 1000,
}
if expected_idle:
    idle = re.findall(r"SustainedIdleDone elapsedMs=(\d+)", text)
    if len(idle) != 1 or not expected_idle * 1000 <= int(idle[0]) <= expected_idle * 1000 + 5000:
        raise SystemExit("Expected one full connected-idle receipt after the load.")
    receipt["connected_idle_elapsed_ms"] = int(idle[0])
(output / "vless-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n")
PYRUN
  kill -0 "$FIXTURE_PID"
  PHASE=complete
  exit 0
fi

install_os_adversary() {
  PHASE=install-os-adversary
  bounded 20 "$OUT_DIR/os-always-on-baseline.log" "$ADB" -s "$SERIAL" shell settings --user 0 get secure always_on_vpn_app
  python3 - "$OUT_DIR/os-always-on-baseline.log" <<'PY'
import pathlib, sys
if pathlib.Path(sys.argv[1]).read_text().strip() not in ('', 'null'):
    raise SystemExit('OS policy acceptance requires a dedicated emulator with no existing always-on VPN.')
PY
  local java_dir="${JAVA_HOME:-}"
  if [ -z "$java_dir" ]; then
    java_dir="$(python3 - <<'PY'
import re, subprocess
result = subprocess.run(['java', '-XshowSettings:properties', '-version'],
                        capture_output=True, text=True, timeout=15, check=True)
match = re.search(r'^\s*java.home\s*=\s*(.+)$', result.stdout + result.stderr, re.M)
if match is None:
    raise SystemExit('Set JAVA_HOME to the JDK used to build the disposable adversary.')
print(match.group(1))
PY
)"
  fi
  bounded 300 "$OUT_DIR/install-os-adversary.log" python3 "$ROOT_DIR/tool/test_android_separate_uid.py" \
    --serial "$SERIAL" --sdk "$SDK_DIR" --java "$java_dir" --install-only
  python3 - "$OUT_DIR/install-os-adversary.log" "$ADVERSARY_PACKAGE" <<'PY'
import pathlib, sys
expected = 'Installed disposable probe: ' + sys.argv[2]
if expected not in pathlib.Path(sys.argv[1]).read_text().splitlines():
    raise SystemExit('Disposable adversary installation was not confirmed.')
PY
  ADVERSARY_INSTALLED=1
}

instrument bundled-geodata "$CLASS_PREFIX.BundledGeoAssetsDeviceTest" 2 0
instrument traffic-counters "$CLASS_PREFIX.TrafficCountersDeviceTest" 3 0
instrument native-options "$CLASS_PREFIX.NativeOptionsDeviceTest" 2 0
instrument native-quick-tile "$CLASS_PREFIX.NativeQuickTileDeviceTest" 3 0
instrument native-preview-broker "$CLASS_PREFIX.NativePreviewBrokerDeviceTest" 7 0
if [ -n "$NATIVE_DNS_PREVIEW" ]; then
  instrument native-preview-runtime "$CLASS_PREFIX.NativePreviewRuntimeDeviceTest" 2 0 -e previewSha256 "$NATIVE_DNS_PREVIEW_SHA"
fi
instrument native-authorization "$CLASS_PREFIX.NativeLocalAuthorizationTest" 4 0
RECOVERY_CLASS="$CLASS_PREFIX.SessionRecoveryDeviceTest"
RECOVERY_TESTS="$RECOVERY_CLASS#bothNativeWorkerCrashesRetainTunAndNeverExposeTheDirectControl"
RECOVERY_TESTS+=",${RECOVERY_CLASS}#pausedTunWorkerRecoversWithoutAnExitOrLossOfCapture"
RECOVERY_TESTS+=",${RECOVERY_CLASS}#pausedCoreRecoversWithoutAnExitOrLossOfCapture"
RECOVERY_TESTS+=",${RECOVERY_CLASS}#invalidReplacementPreservesActiveSessionAndStopDisarmsSystemRestore"
RECOVERY_TESTS+=",${RECOVERY_CLASS}#wholeServiceCrashRestoresAuthorizedEncryptedProfile"
instrument session-recovery "$RECOVERY_TESTS" 5 0
instrument session-replacement "$CLASS_PREFIX.SessionReplacementDeviceTest" 1 0
instrument port-compatibility "$CLASS_PREFIX.PortCompatibilityDeviceTest" 1 0
instrument session-delay "$CLASS_PREFIX.SessionDelayDeviceTest" 1 0
instrument caller-root-dns "$CLASS_PREFIX.CallerRootDnsDeviceTest" 8 0
HOST_CLASS="$CLASS_PREFIX.ProtectedHostTrafficTest"
instrument protected-host "$HOST_CLASS#hostUIDTCPAndUDPTraverseProxy,$HOST_CLASS#explicitHostExclusionAndProxyOnlyRemainExplicit,$HOST_CLASS#refusedProtectionStopsRuntimeBeforeVPN" 3 0
instrument controlled-domain-routing "$CLASS_PREFIX.ControlledDomainRoutingTest#sniffedDomainRulesSelectDirectAndProxyAndSurviveRecovery" 1 0
instrument owned-input-traffic "$CLASS_PREFIX.ControlledDomainRoutingTest#publicOwnedInputTrafficSurvivesCustomDefaultTagAndDisabledCallerPolicy" 1 0
instrument network-handover "$HOST_CLASS#hostTrafficSurvivesWifiToCellularAndBack" 1 1

PHASE=capture-start
if [ "$CAPTURE_DNS" -eq 1 ]; then
  # The emulator console capture covers its cellular Ethernet backend. Modern
  # virtual Wi-Fi can bypass that capture, so exercise DNS on cellular and demand
  # positive proxy observations. Handover above independently covers Wi-Fi.
  use_emulator_cellular
  start_capture
fi
instrument system-dns "$CLASS_PREFIX.ProtectedSystemDnsTest" 4 0
if [ "$CAPTURE_DNS" -eq 1 ]; then
  PHASE=capture-verification
  stop_capture
  bounded 60 "$OUT_DIR/dns-capture-verification.json" python3 "$ROOT_DIR/tool/verify_android_dns_capture.py" "$OUT_DIR/physical-dns.pcap"
  printf 'physical-dns-capture\t1\t0\n' >> "$CHECKS"
  bounded 20 "$OUT_DIR/capture-wifi-restore.log" "$ADB" -s "$SERIAL" shell svc wifi enable
  bounded 20 "$OUT_DIR/capture-wifi-reconnect.log" "$ADB" -s "$SERIAL" shell cmd wifi connect-network AndroidWifi open
  python3 - "$ADB" "$SERIAL" <<'PY'
import subprocess, sys, time
deadline = time.monotonic() + 30
while time.monotonic() < deadline:
    result = subprocess.run([sys.argv[1], '-s', sys.argv[2], 'shell', 'cmd', 'wifi', 'status'],
                            capture_output=True, text=True, timeout=5, check=True)
    if 'Wifi is connected to' in result.stdout:
        break
    time.sleep(.5)
else:
    raise SystemExit('Emulator Wi-Fi failed to reconnect after physical capture.')
PY
  CAPTURE_WIFI_DISABLED=0
fi
instrument physical-dns "$HOST_CLASS#physicalNetworkResolverControl" 1 0 -e checkPhysicalDns true
install_os_adversary
instrument system-vpn-policy "$CLASS_PREFIX.SessionSystemPolicyDeviceTest" 4 0
if [ -n "$NATIVE_ROUTING_PREVIEW" ]; then
  # OS Forget above may revoke this disposable package's consent.
  PHASE=native-routing-selection
  bounded 20 "$OUT_DIR/native-routing-preview-vpn-owner.log" "$ADB" -s "$SERIAL" shell settings --user 0 get secure always_on_vpn_app
  python3 - "$OUT_DIR/native-routing-preview-vpn-owner.log" <<'PY'
from pathlib import Path
import sys
if Path(sys.argv[1]).read_text().strip() != 'null':
    raise SystemExit('Ordinary OS-policy suite did not release its VPN owner.')
PY
  bounded 20 "$OUT_DIR/native-routing-preview-stop-ordinary.log" "$ADB" -s "$SERIAL" shell am force-stop "$PACKAGE"
  bounded 20 "$OUT_DIR/native-routing-preview-authorize.log" "$ADB" -s "$SERIAL" shell appops set "$PACKAGE" ACTIVATE_VPN allow
  bounded 20 "$OUT_DIR/native-routing-preview-permission.log" "$ADB" -s "$SERIAL" shell appops get "$PACKAGE" ACTIVATE_VPN
  python3 - "$OUT_DIR/native-routing-preview-permission.log" <<'PY'
from pathlib import Path
import re,sys
if not re.search(r'ACTIVATE_VPN:\s*allow\b',Path(sys.argv[1]).read_text()):
    raise SystemExit('Routing fixture did not receive VPN consent.')
PY
  instrument native-routing-selection "$CLASS_PREFIX.NativeRoutingSelectionDeviceTest" 2 0 \
    -e routingPreviewSha256 "$NATIVE_ROUTING_PREVIEW_SHA"
fi
if [ -n "$NATIVE_TUN_PREVIEW" ]; then
  # The preceding OS Forget test may revoke consent. Restore only this
  # disposable package's explicitly authorized permission, never OS lockdown.
  PHASE=native-preview-vpn-preconditions
  bounded 20 "$OUT_DIR/native-preview-vpn-owner.log" "$ADB" -s "$SERIAL" shell settings --user 0 get secure always_on_vpn_app
  python3 - "$OUT_DIR/native-preview-vpn-owner.log" <<'PY'
import pathlib,sys
if pathlib.Path(sys.argv[1]).read_text().strip() != 'null':
    raise SystemExit('The ordinary OS-policy suite did not release its VPN owner.')
PY
  bounded 20 "$OUT_DIR/native-preview-vpn-stop-ordinary.log" "$ADB" -s "$SERIAL" shell am force-stop "$PACKAGE"
  PHASE=native-preview-vpn-build
  (cd "$ROOT_DIR/example/android" && bounded 1200 "$OUT_DIR/native-preview-vpn-gradle-build.log" ./gradlew \
    :flutter_vless_android:assembleDebugAndroidTest \
    "${PREVIEW_GRADLE_ARGS[@]}" "-PflutterVlessNativeTunPreviewDir=$NATIVE_TUN_PREVIEW" \
    -PflutterVlessOfficialRuntimeVerification=true --dependency-verification=strict --console=plain --stacktrace)
  PHASE=native-preview-vpn-verify-apk
  bounded 30 "$OUT_DIR/native-preview-vpn-apk-verification.json" python3 "$ROOT_DIR/tool/verify_android_preview_apk.py" \
    --apk "$APK" --core-verification "$OUT_DIR/native-preview-verification.json" \
    --tun-verification "$OUT_DIR/native-tun-preview-verification.json"
  if [ -n "$NATIVE_ROUTING_PREVIEW" ]; then
    bounded 30 "$OUT_DIR/native-routing-preview-tun-apk-verification.json" python3 "$ROOT_DIR/tool/verify_android_routing_preview.py" --directory "$NATIVE_ROUTING_PREVIEW" --apk "$APK"
  fi
  PHASE=native-preview-vpn-install
  bounded 90 "$OUT_DIR/native-preview-vpn-install.log" "$ADB" -s "$SERIAL" install -r -t "$APK"
  bounded 20 "$OUT_DIR/native-preview-vpn-stop-updated.log" "$ADB" -s "$SERIAL" shell am force-stop "$PACKAGE"
  bounded 20 "$OUT_DIR/native-preview-vpn-authorize.log" "$ADB" -s "$SERIAL" shell appops set "$PACKAGE" ACTIVATE_VPN allow
  bounded 20 "$OUT_DIR/native-preview-vpn-permission.log" "$ADB" -s "$SERIAL" shell appops get "$PACKAGE" ACTIVATE_VPN
  python3 - "$OUT_DIR/native-preview-vpn-permission.log" <<'PY'
import pathlib,re,sys
if not re.search(r'ACTIVATE_VPN:\s*allow\b', pathlib.Path(sys.argv[1]).read_text()):
    raise SystemExit('The disposable TUN suite did not receive VPN consent.')
PY
  python3 - "$ADB" "$SERIAL" > "$OUT_DIR/native-preview-browser-ownership.json" <<'PY'
import json,subprocess,sys
result = subprocess.run([sys.argv[1], '-s', sys.argv[2], 'shell', 'ps', '-A', '-o', 'NAME'],
                        text=True,capture_output=True,timeout=10)
lines = result.stdout.splitlines()
if result.returncode != 0 or result.stderr.strip() or not lines or lines[0].strip() != 'NAME':
    raise SystemExit('The dedicated browser fixture could not inventory running process names.')
if any(name.strip() == 'com.android.chrome' or name.strip().startswith('com.android.chrome:') for name in lines[1:]):
    raise SystemExit('The dedicated browser fixture requires Chrome to have no existing process.')
print(json.dumps({'package':'com.android.chrome','preexisting_process':False,'fixture_may_own_browser':True}))
PY
  bounded 20 "$OUT_DIR/native-preview-vpn-wifi-baseline.log" "$ADB" -s "$SERIAL" shell cmd wifi status
  python3 - "$OUT_DIR/native-preview-vpn-wifi-baseline.log" <<'PY'
import pathlib,sys
text = pathlib.Path(sys.argv[1]).read_text()
if 'Wifi is enabled' not in text or 'Wifi is connected to' not in text or 'AndroidWifi' not in text:
    raise SystemExit('The dedicated TUN handover fixture requires its connected AndroidWifi baseline.')
PY
  TUN_BROWSER_OWNED=1
  TUN_WIFI_RESTORE=1
  instrument native-preview-vpn "$CLASS_PREFIX.NativePreviewVpnDeviceTest" 5 0 \
    -e previewSha256 "$NATIVE_DNS_PREVIEW_SHA" -e forwarderSha256 "$NATIVE_TUN_PREVIEW_SHA"
  bounded 20 "$OUT_DIR/native-preview-vpn-browser-stop.log" "$ADB" -s "$SERIAL" shell am force-stop com.android.chrome
  TUN_BROWSER_OWNED=0
fi
PHASE=complete
