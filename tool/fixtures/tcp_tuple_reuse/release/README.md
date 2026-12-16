# TCP port reuse through the Android Release Example

This is a traffic generator for a dedicated emulator. The unmodified Release
Example owns the VPN. The separate shell process contains no VPN, TUN worker,
Xray binary, proxy or credentials. Build the client with JDK 21, API 35 and
Build Tools 35.0.0. The host fixture needs Python with TLS 1.3 and a local
Xray 26.11.9 executable. Use only a newly created test AVD without other
profiles. Select its serial on every adb command.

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
base APK. Record the SHA-256 digests of the packaged workers for this ABI.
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
[standalone test VPN](../android/README.md).

Disconnect the test Example through its UI. Remove the owned client JAR
with `adb -s "$serial" shell rm "$remote"`, terminate the specific fixture
process with `kill -TERM "$fixture_pid"` and wait for its exit. Remove the
private manifest and generated profile. Discard the test AVD once all
measurements finish.
