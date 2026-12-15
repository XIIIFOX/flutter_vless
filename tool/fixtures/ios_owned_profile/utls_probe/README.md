# Encrypted TCP read-ahead probe

This diagnostic isolates the uTLS reader used by Xray v26.11.9 on the
WebSocket path. In the [pinned reader](https://github.com/refraction-networking/utls/blob/a13c59ffe98b/conn.go#L808-L839),
the first call to read an encrypted record header may start with a small
buffer. The candidate reserves 16 KiB in the same buffer on first use.
[bytes.Buffer.Grow](https://pkg.go.dev/bytes#Buffer.Grow) changes available
capacity. The existing reads, TLS record validation, deadlines and EOF
handling still apply. The experiment keeps the Gorilla WebSocket buffers
at 4 KiB, above TLS.

Run on Darwin arm64 from the repository root. Supply a local Go 1.27.3 tree,
the Go module download cache containing the pinned archives, and a fresh
output directory. No module downloads from the internet are allowed. The
script sets a file-only proxy, verifies the copied inputs and puts Go caches
and the altered uTLS copy inside the new directory.

    bash tool/fixtures/ios_owned_profile/utls_probe/run.sh \
      "$GO_ROOT" "$HOME/go/pkg/mod/cache/download" "$NEW_DIRECTORY"

The client launches a separate HTTPS/WebSocket server on 127.0.0.1 with
an ephemeral port. It trusts the fixture certificate, checks the hostname
and verifies TLS 1.3 and HTTP/1.1. The process exits on completion or timeout.
Each trial sends 40,960 binary messages in groups of eight at 4,096 per
second. Each message contains a two-byte UDP length followed by 1,280 bytes
including a unique sequence number. The receiver verifies order and every
payload byte. This models VLESS UDP length framing on the fixture's port
443 route. It omits VLESS authentication, XUDP, the Xray dispatcher, HEV
and the VPN extension. The measurements describe only this local reader.

The order is ABBA then BAAB, where A uses the original capacity policy and
B reserves 16 KiB. Each trial uses fresh processes. The receiver uses one
Go execution slot, GOGC 10 and a 30 MiB soft limit. Files include
trials.jsonl, summary.txt and build-info.txt. CPU is process user plus
system time from getrusage, divided by first-to-last verified payload
duration and expressed as a percentage of one logical CPU. Sampling starts
before waiting for the first frame and ends immediately after the last.
The peer process and handshake are excluded. Compare within the same host
and workload, keeping all runs.

Each call counted in calls is a TCP connection Read below uTLS. The
[Go polling loop](https://go.dev/src/internal/poll/fd_unix.go) can retry a
read after waiting, so these counts cannot identify the exact number of
kernel calls. The slow field counts calls lasting at least 100 microseconds.
It includes scheduling delays. Small reads return at most 1,500 bytes,
big reads return more than 4,096 bytes. The bytes field includes encrypted
framing and may include a close alert. Throughput only counts payload.
