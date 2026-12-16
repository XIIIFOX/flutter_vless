# TCP tuple reuse in the Android forwarder

This offline regression uses [tun2socks 57550350c847](https://github.com/xjasonlyu/tun2socks/blob/57550350c847/core/tcp.go#L46-L79) and [gVisor 1f30edfbb5d4](https://github.com/google/gvisor/blob/1f30edfbb5d4/pkg/tcpip/transport/tcp/connect.go#L1447-L1490). The forwarder registers a protocol handler. In the pinned gVisor code, a newer SYN in TIME_WAIT can reach a listening socket, but a transparent forwarder has no listening socket. The [Android worker patch](../../../third_party/tun2socks-native/android/gvisor-forwarder-timewait.patch) gives the original forwarder a chance to admit that SYN after the listener lookup and safety checks.

## Run

Use Python 3.9+, Git and Go 1.25+ from the repository root. The optional first command downloads the pinned public Go modules from proxy.golang.org into a **new** cache directory. It also runs the comparison. Subsequent runs need only the local module archives.

```sh
python3 tool/fixtures/tcp_tuple_reuse/run.py --cache build/tuple-modules --fetch
python3 tool/fixtures/tcp_tuple_reuse/run.py --cache build/tuple-modules --android-delay
python3 tool/fixtures/tcp_tuple_reuse/run.py --cache build/tuple-modules --race
```

The runner reads the [tun2socks pin](../../../third_party/tun2socks-native/pin-manifest.json), checks the module sums and verifies the three changed TCP files before and after applying the zero-context patch. Both builds use disposable copies, the same test and isolated Go caches. Go may print “downloading” when copying archives from the local file proxy. Dependency downloads are disabled for the tests.

See [Release Example](release/README.md) for the installed VPN test using the same patch.

## Interpretation

* Two in-memory IPv4 stacks exchange three verified bytes and close. The forwarder closes first. The test checks that the guest released the port while the server remained in TIME_WAIT. Five parallel clients then reuse the same address and port pairs with newer sequence numbers.
* A passing original build reproduces all five deadlines with retransmissions, no SYN+ACK, no RST and no new accepts. The candidate must complete all five exchanges on the first SYN. Fresh ports must work in both builds. A replay of the actual first SYN must leave the original TIME_WAIT endpoint intact.
* Fourteen candidate-only unit cases cover timestamp, sequence, flags, checksum, forwarder identity, admission limits and dispatch. An exact half-range jump is ambiguous and must be rejected. A duplicate new SYN queued at handoff must never elicit a reset. After reservation succeeds the old endpoint freezes and discards its pending segments. The default pause and dial deadline are 1.2 and 1.5 seconds. `--android-delay` uses 9 and 8 seconds.
* The guest uses gVisor's retransmission schedule. The Android emulator observed seven SYNs per timeout, while this model may send four over eight seconds. No Android kernel, VPN interface, proxy, TLS or external server participates. The test cannot certify device performance or production binaries.
* `--race` adds instrumentation overhead. A failed initial exchange, guest port release or fresh-port control invalidates the run. Keep those failures separate from repeated SYN timeouts. Avoid treating instrumented timings as latency estimates.
