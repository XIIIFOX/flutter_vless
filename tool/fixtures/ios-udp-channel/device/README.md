# Repeating the signed iPhone UDP test

The [library and simulator checks](../../../../third_party/xray-ios-udp/README.md)
work with a normal checkout. This page covers the separate hardware test.
It needs a dedicated test device, permission to occupy its VPN, a disabled
test profile belonging to Example, and a working local Apple Development
identity. Keep an ordinary signed Release for restoration. Do not remove
or repurpose a user's VPN configuration. The test only runs on the phone.

## Reproduce the temporary host

Build the ordinary Release Example first. Run
`python3 tool/fixtures/ios-udp-channel/check-extension.py <ordinary.app>`
on the untouched bundle. Save that bundle outside the transient build
directory. A production extension must never include the test harness.

[prepare-host.py](prepare-host.py) reads the archived
[161 fixture inputs](https://github.com/XIIIFOX/flutter_vless/tree/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/tool/fixtures)
from the local Git object database, reconstructs the sender in a temporary
directory and applies [the host changes](release-driver.patch). A shallow
clone needs that historical commit for this step. No branch switch is needed.
Only the app delegate and app-side types enter the result. The script checks
the exact Swift source digest and refuses to overwrite an existing file.

~~~sh
fixture=tool/fixtures/ios-udp-channel
work=$(mktemp -d)
python3 "$fixture/device/prepare-host.py" "$work/AppDelegate.swift"
~~~

For the optional TCP controls add `--tcp-controls`. Use a disposable
copy of Example to build the host with this delegate and the Swift
conditions `FLUTTER_VLESS_IOS_OWNED_PERF_RUNNER` and
`FLUTTER_VLESS_IOS_LOOPBACK_FIXTURE`. Embed the entire original signed
`PlugIns/XrayTunnel.appex` from the saved ordinary Release, then sign the
outer host again with its original entitlements. Verify both signatures
and compare every extension file before installing. Keep keys, app bundles,
input files, original receipts, device logs and Instruments captures private.

## Workload

1. Install over the matching Example without uninstalling. Launch the host
   with `--flutter-vless-owned-perf=preflight`. Require exactly one owned
   disabled test profile, no enabled ordinary managers and no active VPN.
   The test host rechecks ownership at connection and restoration.
2. Use the archived [TLS input helper](https://github.com/XIIIFOX/flutter_vless/blob/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/tool/fixtures/ios_owned_profile/prepare_owned_tls.py)
   with the local Xray executable. Supply its single-use certificate input
   in the app data container as `tmp/fv-ios-owned-loopback-tls-input.json`.
   Keep the app in the foreground. Start the confirmed test with
   `--flutter-vless-owned-perf=loopback-udp`,
   `--flutter-vless-owned-loopback-transport=ws-tls`,
   `--flutter-vless-owned-perf-exclusive-vpn-confirmed`,
   `--owned-udp-flows=1` and `--owned-udp-seconds=3600`. Use the default
   1,280-byte payload, 4,096 packets/s, burst 8, 512 KiB receive socket.
   The host selects VLESS WebSocket with TLS and UDP for this phase.
3. Attach Instruments Activity Monitor over USB to the new XrayTunnel
   process before traffic starts. Keep one uninterrupted recording through
   disconnect. Measure only this process. Leave the local peer and verifier
   in the host. Record stacks in separate short trials.
4. Retrieve the new `tmp/fv-ios-owned-perf-result.json` from the app data
   container after completion. Verify a fresh result, the disabled test
   profile, the original configuration reference and provider exit. Restore
   the saved ordinary app over the host, preserving app data. Verify its
   bundle location and version on the device.

### Short controls

Use the same signature, ownership, restoration and receipt checks
for every new connection. For UDP set `--owned-udp-seconds=60` and
`--owned-udp-flows=4` or `--owned-udp-flows=8`. Keep the aggregate rate
at 4,096 packets/s. Verify the count, order, bytes and destination
on each association, including packets received after the last scheduled
send. Keep full Activity Monitor traces separate from shorter recordings
that include Time Profiler.

For TCP prepare the delegate with `--tcp-controls`. Use the same exclusive
test confirmation, omit the UDP flags and select one pair of arguments
per new connection.

| `--flutter-vless-owned-perf` | `--flutter-vless-owned-loopback-transport` | Verify |
| --- | --- | --- |
| `loopback-smoke` | `vision-tls` | 50 MiB |
| `loopback-smoke` | `ws-tls` | 50 MiB |
| `loopback-reconnect` | `xhttp-h2-tls` | 50 MiB |
| `loopback-balancer` | `vision-tls-balancer` | 50 MiB on each distinct node |

Record time to the last byte separately from time to EOF. The balancer
reports timing for the last response. See the [165 measurements](https://github.com/XIIIFOX/flutter_vless/blob/67db3c94208babb405358e6b051b8a6709f1054a/doc/release/ios-signed-hour-165.md#short-controls-on-165)
for the coverage and limitations of each recording.

## Export and replay

Use the Instruments trace for this process and a fresh output directory.
The [exporter](../export-hour.py) verifies the signed bundles again, reads
only the named counters and excludes device identifiers and profile data.
It retains tail samples and rejects a different provider or incomplete hour.
The [checker](../check-hour.py) recomputes CPU from time deltas, checks
offered and delivered traffic and flags even a single 50% interval for
[review](../../../../doc/release/performance-acceptance.md).

~~~sh
xcrun xctrace export --input "$trace" \
  --xpath '/trace-toc/run[@number="1"]/data/table[@schema="sysmon-process"]' \
  --output "$work/process.xml"
xcrun xctrace export --input "$trace" \
  --xpath '/trace-toc/run[@number="1"]/data/table[@schema="device-thermal-state-intervals"]' \
  --output "$work/thermal.xml"
python3 "$fixture/export-hour.py" "$ordinary" "$driver" "$receipt" \
  "$work/process.xml" "$work/thermal.xml" "$work/metrics"
python3 "$fixture/memory-windows.py" "$work/process.xml" "$work/metrics" \
  > "$work/memory.csv"
python3 "$fixture/check-hour.py" "$work/metrics"
python3 "$fixture/test-hour.py"
~~~

The optional memory table checks each sample time, footprint, resident
size and compressed memory count against the hour. It also exposes
anonymous, private and shared memory medians in bytes. Compute the last
row from all in-hour intervals. Medians of the six windows can differ
from the whole-hour median. These counters overlap.

## Separate sample of Go, HEV and the native UDP channel

Run a separate 60 s trial with `--owned-udp-seconds=60` and one flow.
After the extension appears, record 42 s of the provider using Instruments
Time Profiler at a 1 ms interval with Activity Monitor enabled. Export
the selected process only. The [pilot exporter](export-pilot.py) reads
seconds 4 through 41, checks the signed image UUID and counts samples by
core label and by the closest recognized frame to the leaf. The Go group
includes Xray and mobile bindings. HEV includes its native dependencies.
Frames in the operating system can be charged to their caller.

~~~sh
xcrun xctrace export --input "$pilot" \
  --xpath '/trace-toc/run[@number="1"]/data/table[@schema="time-profile"]' \
  --output "$work/time-profile.xml"
python3 "$fixture/device/export-pilot.py" "$ordinary" "$driver" \
  "$work/time-profile.xml" "$work/profile"
~~~

This exporter targets the symbol layout and core labels on the tested
iPhone. Inspect the linked symbol ranges again for any other build.
For each stack group, divide its millisecond count by 380 to estimate
its percentage of one CPU over 38 seconds. Counts measure sampled time.
They cannot count packets or give a component breakdown of an hour
recorded with Activity Monitor alone.
