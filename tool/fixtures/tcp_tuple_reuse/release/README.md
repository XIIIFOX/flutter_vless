# TCP port reuse through the Android Release Example

This is a traffic generator for a dedicated emulator. The unmodified Release
Example owns the VPN. The separate shell process contains no VPN, TUN worker,
Xray binary, proxy or credentials. Build the client with JDK 21, API 35 and
Build Tools 35.0.0. The host fixture needs Python with TLS 1.3 and a local
Xray 26.11.9 executable. Use only a newly created test AVD without other
profiles. Select its serial on every adb command.

The default checkout uses the protect1 baseline from Maven Central.
To exercise the replacement worker, use the [separate signed candidate](https://github.com/XIIIFOX/flutter_vless/tree/92b34b62e241e23d0af16f879a56d2dd698d2acd)
in a clean worktree for both building and verifying the APK. Record the
checkout and the AAR digest for each trial.

## Setup

From the repository root, use a fresh private directory and start the
[host fixture](../../../android_vless_soak_fixture.py). It binds only to
host loopback. Keep the fixture running until this set of probes finishes.

```sh
umask 077
trial=$(mktemp -d)
python3 tool/fixtures/tcp_tuple_reuse/release/build.py --out "$trial/client.jar"
python3 tool/android_vless_soak_fixture.py --core "$core" \
  --transport vless-websocket-tls --manifest "$trial/fixture.b64" \
  > "$trial/origin.log" 2>&1 &
fixture_pid=$!
```

Wait for the ready message in the log. On macOS choose a Python build
with `ssl.HAS_TLSv1_3` and use the pinned arm64 executable at
`example/macos/Runner/xray/xray` if available. Stock system Python on
some Mac hosts lacks TLS 1.3.

Keep the generated profile private. The only application route on this
profile is TCP to the fixture. The server redirects to the private TLS
origin on host loopback. The emulator alias 10.0.2.2 on port 18083 serves
a different plaintext HTTP response when reached directly. A successful
probe requires the pinned origin certificate, the per-run token and the
correct content. Neither a CONNECTED label nor a successful TCP handshake
alone qualifies.

```sh
python3 - "$trial" <<'PY'
import base64, json, pathlib, sys
root = pathlib.Path(sys.argv[1])
fixture = json.loads(base64.urlsafe_b64decode((root / "fixture.b64").read_bytes()))
peer = dict(fixture["outbound"], tag="owned-vless")
rule = dict(type="field", ip=["10.0.2.2/32"], port="18083",
            network="tcp", outboundTag=peer["tag"])
profile = dict(inbounds=[], outbounds=[{"protocol": "blackhole"}, peer],
               routing=dict(domainStrategy="AsIs", rules=[rule]))
with (root / "profile.json").open("x") as stream:
    json.dump(profile, stream, separators=(",", ":"))
PY
```

Install the signed Release APK and check its digest against the installed
base APK. From the consumer checkout, verify the Maven pins, workers and
geodata for the emulator ABI. Set `ANDROID_HOME` to an SDK with NDK
28.2.13676358 in case AGP stripped the installed libraries.

```sh
python3 tool/verify_android_soak_runtime.py \
  example/build/app/outputs/flutter-apk/app-release.apk adb "$serial" \
  com.example.flutter_vless_example > "$trial/runtime.json"
```

Use the normal Example UI to enter the full profile JSON, enable VPN mode,
connect and grant the emulator VPN permission. Confirm the TUN address is
26.26.26.1 and that both native workers belong to Example. Keep the same
workers alive throughout the comparison.

## Measurements

Use a fresh remote filename. `adb shell -T` passes the fixture manifest via
standard input. Each invocation writes one JSON receipt to standard output.
Use unique base ports and receipt files for repeated tests.

```sh
remote="/data/local/tmp/release-client-$$.jar"
adb -s "$serial" push "$trial/client.jar" "$remote"
adb -s "$serial" shell chmod 444 "$remote"
probe="CLASSPATH=$remote /system/bin/app_process /system/bin test.vless.release.Probe"
adb -s "$serial" shell -T "$probe smoke 20999" < "$trial/fixture.b64" > "$trial/smoke.json"
adb -s "$serial" shell -T "$probe churn 21000 3" < "$trial/fixture.b64" > "$trial/churn.json"
adb -s "$serial" shell -T "$probe bulk 21999" < "$trial/fixture.b64" > "$trial/bulk.json"
```

* `smoke PORT` sends one short exchange using ID 799.
* `churn BASE WAVES` schedules 200 connections per wave at 100 ms intervals.
  Choose one to three waves. Each uses a distinct range of 200 source
  ports. Positions 100–119 bind the original ports from positions 0–19
  ten seconds later. Each complete pair requires a successful original
  exchange and close before reuse, 5,120 request bytes verified by the
  server, 8,192 checked response bytes, matching ID and EOF. Three waves
  should give 540 fresh and 60 repeated successes. Check `late_ms` and
  `reuse_after_ms` for scheduling stalls and compare the IDs with the
  host log. An error in `bind` is separate from a `connect` timeout.
* `bulk PORT` checks 300 one-MiB blocks at five blocks per second.
  `block_us` records completion offsets from the verified header.
  Throughput is measured up to the last verified block. EOF is timed
  separately. Require all bytes, EOF, at least 41.93 Mbit/s and a maximum
  gap below one second. A timing failure preserves the delivery result.

A nonzero exit, missing result, incomplete evidence or a failed check
requires investigation. Preserve the failing receipt before any rerun.
The shell client checks the application data path. Collect CPU, memory
and worker continuity independently on the same emulator. Repeat with
`vless-raw-reality-vision` and `vless-xhttp-h2-tls` using fresh host
fixtures and profiles. Compare the original and updated APKs under the
same conditions. Do not mix the results with the
standalone test VPN.

## Concurrent transfer and port reuse

Keep the same VPN session after the three standalone waves. Start a bulk
reader on a new port and schedule three waves one second later. For the
WebSocket comparison, the following commands continue the setup above.
Use distinct ports, log offsets and output paths for each run. Both probes
read the manifest independently. Preserve both receipts even if one exits
with an error.

```sh
bulk_status=0
churn_status=0
adb -s "$serial" shell -T "$probe bulk 24850" < "$trial/fixture.b64" > "$trial/mixed-bulk.json" &
bulk_pid=$!
sleep 1
adb -s "$serial" shell -T "$probe churn 24000 3" < "$trial/fixture.b64" > "$trial/mixed.json" || churn_status=$?
wait "$bulk_pid" || bulk_status=$?
test "$churn_status" = 0 && test "$bulk_status" = 0
```

Check the actual overlap on the guest monotonic clock. For every repeated
port, the interval from `start_ms` through `start_ms + total_ms` must lie
between the bulk row's `start_ms + header_ms` and `start_ms + payload_ms`.
The last fresh connections can finish after the bulk transfer. Each churn
process numbers requests from zero, so compare origin IDs only against its
own segment of the log. Report the bulk timing gate separately from the
byte and port checks. Keep CPU and RSS samples for the entire churn run
and check that both worker PIDs and their process start times stay the same.

## One-hour TCP test

Use the same Release APK, external JAR and local origin. Start a fresh fixture
for this run and use unused source ports. Keep the emulator awake. The TLS
certificate covers two hours so a new handshake also works after the soak.
The `indexed` mode accepts 10 seconds for a preflight or 3,600 seconds for
the measurement. It sends five 1 MiB blocks per second with a one-based
big-endian sequence number in the first four bytes. The remaining bytes
match the regular bulk pattern. The client checks every block, counts bytes
with 64-bit arithmetic and records its completion on Android's elapsed
realtime clock. Standard error shows progress every ten seconds. Require the
final JSON and EOF even when progress is complete.

For a fresh campaign after the setup section, use the same `probe` command
prefix as in Measurements. Start a separate resource sampler before the
hour. The example below uses Bash. It keeps all failures for analysis
and schedules each group relative to the bulk launch.

```bash
set -e
adb -s "$serial" shell -T "$probe indexed 18888 10" < "$trial/fixture.b64" \
  > "$trial/preflight.json" 2> "$trial/preflight.err" || true
python3 - "$trial/preflight.json" <<'PYTHON'
import json, sys
with open(sys.argv[1]) as f:
    probe = json.load(f)
if not probe["delivered"] or probe["rows"][0]["verified_bytes"] != 50 * 1024**2:
    raise SystemExit("Failed byte verification in preflight")
PYTHON
run_hour() {
  local start=$SECONDS failed=0 k delay port label reader
  adb -s "$serial" shell -T "$probe indexed 19000 3600" < "$trial/fixture.b64" \
    > "$trial/bulk.json" 2> "$trial/bulk.err" &
  reader=$!
  for ((k=0; k<12; k++)); do
    delay=$((start + 180 + 300*k - SECONDS))
    if ((delay > 0)); then sleep "$delay"; fi
    if ! kill -0 "$reader" 2>/dev/null; then failed=1; break; fi
    port=$((21000 + 600*k))
    printf -v label 'churn-%02d' "$((k+1))"
    adb -s "$serial" shell -T "$probe churn $port 3" < "$trial/fixture.b64" \
      > "$trial/$label.json" 2> "$trial/$label.err" || failed=1
  done
  wait "$reader" || failed=1
  sleep 180
  adb -s "$serial" shell -T "$probe smoke 19200" < "$trial/fixture.b64" \
    > "$trial/after.json" || failed=1
  return "$failed"
}
run_hour
```

Record the preflight timing verdict separately. Its purpose is to verify the
50 MiB exchange before the hour. The hourly timing check includes the final
block and requires at least 41.93 Mbit/s with no gap of one second or more.
Verify 18,000 consecutive block receipts (18,874,368,000 bytes), 7,200 short
connections, 720 successful port reuses and one fresh exchange after idle.
For each group, check IDs 0–599 against its own log segment. Keep all 36
waves inside the download window. Compare `first_ns` and `block_us` with
guest uptime, converting both to seconds. Report CPU mean, p99 and maximum in the loaded window. Report idle and warm-up memory separately.

## Cleanup

Disconnect the test Example through its UI. Remove the owned client JAR
with `adb -s "$serial" shell rm "$remote"`, terminate the specific fixture
process with `kill -TERM "$fixture_pid"` and wait for its exit. Remove the
private manifest and generated profile. Discard the test AVD once all
measurements finish.
