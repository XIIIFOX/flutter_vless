# iOS packet tunnel UDP replies

Example 165 uses the same packet tunnel library as a consuming iOS app.
The source checkout includes the candidate Xray and HEV XCFrameworks.
A package that downloads the published Xray 26.11.9-r2 archive uses the
original SOCKS UDP path with the HEV queue recovery from build 162.
The public URL and checksum stay pinned until a new runtime is published.

## Scope

The [iOS producer](../../ios/build_xray_ios.sh) overlays a disposable
copy of the pinned Xray Core after the shared routing and lifetime fixes.
Preparation verifies the three upstream file hashes and records the overlay
inputs. The Go module cache stays unchanged. Only the iOS provider calls
the new entry point before starting Xray, including routing and balancer
startup. It limits the extension to one Go P. The 30 MiB memory limit and
existing GC setting remain in place. The app's proxy process and other
operating systems do not opt in.

The [HEV build](../../tool/build_apple_queue_hev.sh) applies the iOS patch
after building both macOS slices. The iOS archive defines a weak provider
of the receiver interface that returns NULL. The matching Xray object
provides a strong implementation with the complete versioned table.
A single entry point keeps incompatible halves from activating individual
callbacks. Test both static link orders and inspect the actual app bundle.
A header check alone cannot establish which functions were linked.

## Packet and queue rules

* HEV registers only after SOCKS authentication, a successful UDP association
  and a working socket watch. Xray pins the local 127.0.0.1 endpoint after
  checking the first upload. The registry matches both loopback ports before
  connecting a duplicate sender descriptor. Unmatched clients, unsupported
  address families and associations beyond 16 retain ordinary UDP.
* Each burst starts with one actual SOCKS datagram. The kernel wakes HEV.
  It verifies the head length and bytes before draining the queued tail.
  The registry copies payloads immediately. No Go pointer is retained.
  An empty transition arms a new native head and permits one synthetic
  EAGAIN. HEV waits for I/O only with no upload pending and an active
  control watch. Closing either endpoint invalidates its generation.
* A receiver marks the interval from requesting a native read through
  acknowledgement, including EAGAIN. A read stalled between recvmsg and
  acknowledgement must not cause a false timeout. After two seconds, a
  new offer for an unacknowledged head checks the registered socket. With
  no read in flight and no bytes pending, retire that association without
  replaying a datagram whose delivery is unknown.
* Xray groups at most eight already available replies with the same IP
  address and port. Domain names and empty payloads use the ordinary
  encoder. A partially admitted group retains ownership of its suffix
  and its ordering lock. Oversized replies and their native tail drain
  through the socket before a new proof. A failed write receives no credit.
  Counters measure acceptance. Only a separate receiver verifies delivery.
* The pool holds 256 frames of up to 1,536 bytes, with a limit of 128 per
  pair and a static storage budget under 448 KiB. A full queue waits at
  most 750 ms. Cancellation wakes the writer. A reader that remains stuck
  gets explicit ENOBUFS refusals until space returns. Transient errors on
  a native send have a separate, bounded backoff of 1, 2, 4, 8 and 16 ms.
  No shared registry lock is held during the backoff.
* HEV still uses the build 162 utun recovery budget. A registered drain
  stops on the first pressured datagram even if a retry succeeds. It
  cannot multiply the budget by the number of frames in a batch.

## Reproduction on a Mac with Xcode

The following commands build into a fresh private directory and leave the
installed VPN untouched. The source copy in the build directory must stay
available for the Go tests and packaging checks.

~~~bash
out="$(mktemp -d /private/tmp/flutter-vless-ios.XXXXXXXX)"
BUILD_DIR="$out/producer" OUTPUT_XCFRAMEWORK="$out/XRay.xcframework" \
  XRAY_BALANCER_DIAGNOSTICS=1 bash ios/build_xray_ios.sh
bash tool/build_apple_queue_hev.sh "$out/hev"
COUNT=5 bash tool/fixtures/ios-udp-channel/test-core.sh "$out/producer/Core-classic"
bash tool/fixtures/ios-udp-channel/test-sanitizers.sh
bash tool/fixtures/ios-udp-channel/test-link.sh "$out/XRay.xcframework"
(cd ios/flutter_vless/Vendor && shasum -a 256 -c HEV-SHA256SUMS)
(cd example && flutter build ios --release --no-codesign)
python3 tool/fixtures/ios-udp-channel/check-extension.py example/build/ios/iphoneos/Runner.app
~~~

The last three commands verify the libraries from the checkout. The
link test accepts an optional second path to an extracted r2 XCFramework.
The extension check accepts --published for an Example built with r2.
The HEV producer runs the real kqueue scheduler tests before creating
the iOS archives. The Go test copies the prepared Core, injects socket
failures only in that copy, and runs the race detector. The C stress
test runs separately under AddressSanitizer, UBSan and ThreadSanitizer.

For the combined queue test set `SIMULATOR_UDID` to an already booted
iOS simulator when running `test-link.sh`. The simulator links the same
two archives as Example. The fixture accepts two local SOCKS connections
and calls Xray's native sender after each first upload. For IPv4 and IPv6
it fills HEV's output socket for 100 and 350 ms. After each hold it checks
that Xray can still submit a two-packet group and HEV returns both
distinct replies, in order, on both original connections. The 100 ms
case requires the held datagram too. The 350 ms case checks recovery
after the normal retry budget expires. The ordinary HEV-only test
continues to use its original shared UDP relay. Neither fixture enters
the remote Xray transport. The signed phone hour covers that code with
a VLESS WebSocket/TLS peer on the phone.
