# Adaptive local UDP receive queue

This optional Go build overlay applies to Android tun2socks
`57550350c847c469aaa26a4748f4e51b6629ee7b` and Windows tun2socks
`4127937ea7c450a5230b273f406c9410acec2be7`. It does not change published
libraries, native network settings or Flutter defaults. Use an independent
checkout of the selected worker. [Go overlays](https://pkg.go.dev/cmd/go)
cannot replace files in the module cache. The helper also checks the
platform-specific digest of `proxy/socks5.go` before writing anything.

```sh
python3 -B third_party/tun2socks-udp-queue/prepare.py android "$SRC" "$OUT"
cd "$SRC"
go test -vet=off -mod=readonly -race -count=3 -overlay "$OUT/overlay.json" -run '^TestFV' ./proxy
```

Use absolute paths and a new output directory outside the source tree.
Select `windows` for the other worker. Run the race tests on a supported
host with a C toolchain. The Windows job also runs the loopback tests on
the target OS without race instrumentation before building its worker.
Pass `-overlay "$OUT/overlay.json"` to the normal build in the selected
checkout. Keep release inputs, Go version and flags pinned separately.
The Android port-reuse patch is independent of this overlay.

## Behavior

After UDP ASSOCIATE, wrap only a UDP socket for a literal localhost
SOCKS proxy with credentials configured. A relay must match the proxy
address or inherit it from a wildcard reply. Count packets only from that
endpoint. Scope checks affect queue sizing only. The original handshake,
datagram parsing, delivery, deadlines and close errors remain intact.
No application destination or test port is hard-coded. The ordinary path
has no experiment files, pauses, background poller or diagnostic logs.

When 32 responses arrive within 100 ms, request at most 512 KiB of receive
capacity for that association. On [Linux and Android](https://man7.org/linux/man-pages/man7/socket.7.html)
the request accounts for the kernel doubling SO_RCVBUF. On
[Winsock](https://learn.microsoft.com/en-us/windows/win32/winsock/sol-socket-socket-options)
request the desired size directly. Read the actual socket value after the
request. The admission limit is 8 MiB of **additional socket capacity**
per worker process. It cannot predict resident memory or the number of
packets the OS will accept. A budget denial requires another burst after
one second. Once the decision is final, each read checks one atomic flag.

Setting the option is best effort. Preserve a full reservation when
readback fails. Attempt to restore the previous capacity on an unexpected
reduction or overshoot. Charge any remaining measured overshoot to block
further admissions when the OS exceeds the budget. The OS may prevent
restoring an earlier value. A terminal close releases its reservation
exactly once even when control EOF and the caller race. No syscall error
during tuning changes the return value of an already successful receive.

Tests include a real authenticated loopback SOCKS association and EOF while
a read is pending, source and endpoint scope, readback on 64 sockets,
budget denial and retry, concurrent closes, a terminal close error, kernel
clamping and synthetic overshoot. The performance experiment must still
verify exact delivery and whole-worker CPU with a real TUN adapter.
