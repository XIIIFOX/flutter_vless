# Android TCP tuple reuse fixture

Use a fresh disposable ranchu emulator only. This debuggable APK is separate from
the plugin and Example. Its launch activity requires the caller to hold
`android.permission.DUMP`. The VPN service is private, requires prior VPN
approval, and routes only this package to `198.18.0.10/32`. The authenticated
loopback peer handles only TCP CONNECT to port 18083 and never dials a destination.

From the repository root, set `ANDROID_HOME` and use JDK 21, Android API 35,
Build Tools 35.0.0, NDK 28.2.13676358, Go 1.26.3 and Python 3.9+. The builder
downloads pinned source modules, verifies the edits and creates a single-use
APK with a temporary local test identity. It makes no device changes.

```sh
python3 -B tool/fixtures/tcp_tuple_reuse/android/build.py --out build/tuple-test.apk
```

Use the serial of the dedicated ARM64 emulator for every adb command. Install
that APK only there and grant its test VPN permission only on that emulator.
Launch a single trial with the command below. Substitute the desired arm and
set the bulk flag to true for a separate 60-second data transfer.

```sh
adb -s "$AVD_SERIAL" shell am start -W -S -n test.vless.tuple/.Launch --es arm patched --ez bulk false
```

Remove any previous receipt for that arm with the fixture's `run-as` identity
before a new trial. Poll for the new JSON via `run-as test.vless.tuple`.
Allow at least 70 seconds for the three-wave test. Only use fresh receipts.

1. Package the verified published worker as `libpublished.so`. Build
   `libstock.so` and `libpatched.so` from the same clean tun2socks revision
   `57550350c847`, tools and dependencies. Include the same `fixture.go.in`
   receiver in both local builds. Apply the gVisor change only to `patched`.
2. Run `published`, `stock` and `patched` separately using the shell launcher's
   `arm` extra. Collect each fresh `files/<arm>.json` before stopping the app.
   Each wave schedules 200 connections at 10/s. Attempts 100–119 reuse the first
   20 ports. The patched arm runs three waves with distinct port ranges.
   Compare the first wave directly. Check per-attempt failures, payload and EOF,
   peer errors, reply counts and worker liveness.
3. For throughput, run separately with boolean `bulk=true`. Inspect
   `files/<arm>-bulk.json` for 4,800 verified 64 KiB blocks, gaps and elapsed
   time. The target is 41.94304 Mbit/s for 60 seconds. A missing receipt is a
   failed trial. Remove the APK and discard the emulator.

The test receiver accepts one TUN descriptor via `tuple.sock` inside the app's
private 0700 directory and checks the marker, ancillary data and TUN flags.
The published binary reports a dirty source tree. Its local edits are unpublished,
so only the two controlled source builds isolate the patch. This fixture excludes
Xray, remote servers, external traffic and production packaging.
