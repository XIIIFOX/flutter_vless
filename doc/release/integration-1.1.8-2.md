# 1.1.8+2 integration record

[PR 32](https://github.com/XIIIFOX/flutter_vless/pull/32) combines the platform
changes for release review. Follow the [performance criteria](performance-acceptance.md)
when interpreting a run. Keep the results for sustained traffic separate
from deliberate queue exhaustion and recovery.

## Source branches

The integration uses the latest compatible changes from each line of work.
The original commits retain the historical diagnostics, failed controls,
superseded build inputs and one-off instrumentation. Reproducing an old
run requires its specific inputs and harness.

| Source branch | Revision | Included work and superseded experiments |
| --- | --- | --- |
| `fr/vpn-performance-1.1.8-2` | `a98d006b` | Identical tree on main at `369900f8` via #30. Includes forwarding restart, lifecycle, diagnostics, progress animation and routing tests. |
| `fr/vpn-native-producers` | `ede44768` | Identical tree on main at `7803fdd4` via #31. Provides native packaging and provenance checks. |
| `fr/performance-macos-0842d9d0` | `aca2c88b` | Polling, UI and connected-state work continued in #30. The current desktop policy uses the r2 Core functions. |
| `fr/performance-windows-0842d9d0` | `c1ecdc11` | Paired TCP and UDP fixture ports, sustained proxy and tunnel coverage. Current checks select the published release explicitly. |
| `fr/vpn-local-before-r2` | `cc3f6af2` | Local checkpoint for the same UI, routing, worker and desktop measurements. Retain the r2 lifecycle and memory policy in place of its earlier fixed-limit experiment. |
| `fr/ios-hev-session-buffers` | `b12b151f` | Move session buffers off worker stacks. Both Apple platforms now build from the same patch series. |
| `fr/ios-hev-release-consumer` | `f98734d5` | Bundled Swift and C adapter and license. The final package uses HEV with UDP recovery. Historical background controls remain with that build. |
| `fr/vpn-optimization-qualification` | `bfcce979` | Simulator validation for two full transfers and 24 simultaneous sessions, with a separate arm64 device link check. |
| `fr/macos-connected-progress-cpu` | [b07c2e31](https://github.com/XIIIFOX/flutter_vless/tree/b07c2e312953e4d4ddf2e4baa667a80fb6491ded/doc/release) | Apple HEV queue pressure and recovery, Windows regression fixtures, Android TCP tuple reuse. The later Android-only commits `cbb82c8a` and `a3a96314` cover mixed and hourly transfers. Experimental in-process mailboxes and instrumented Go builds stay out of distribution. |
| `fr/vpn-runtime-r2` | [#32](https://github.com/XIIIFOX/flutter_vless/pull/32) | Native version selection, desktop memory controls, startup capability checks, shipped HEV, Release Example and integration checks. |

## Apple runtime verification

The pinned [HEV build](../../tool/build_apple_queue_hev.sh) prepares the device,
simulator and universal macOS libraries with local patches. Verify each
`HEV-SHA256SUMS` from its Vendor directory. The iOS simulator checks the
packet path with a test adapter. Signed hardware testing uses the extension
directly. The hosted Intel check builds the Release Example, verifies symbols
in the bundle and tests the actual libraries through a controlled packet bridge.
Validating the installed extension and operating system routes on a physical
Apple Silicon Mac is a separate manual step.

A blocked queue for 100 ms must deliver the held reply and subsequent
datagrams. If the scheduler stretches that pause beyond the test tolerance,
the measurement records the actual hold and requires another valid sample.
A deliberate 350 ms block exceeds the retry budget. Record whether the held
packet arrived and require subsequent delivery on the same pair and the
neighbouring pair, over IPv4 and IPv6. A failure to resume forwarding always
fails the check.
