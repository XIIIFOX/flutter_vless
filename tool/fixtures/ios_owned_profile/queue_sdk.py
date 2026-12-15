"""Add an opt-in single-association UDP ring to a fresh copy of the peer fixture."""
from pathlib import Path
import subprocess
import sys

from connected_peer import replace


BRIDGE = """
package socks

/*
#include <stddef.h>
extern int fv_udp_push(int, const void *, size_t);
extern unsigned long long fv_udp_stat(int);
*/
import "C"

import (
    "errors"
    "net"
    "sync/atomic"
    "unsafe"
)

var probeQueueEnabled atomic.Bool

func SetProbeQueue(enable bool) { probeQueueEnabled.Store(enable) }
func ProbeQueueMetrics() (uint64, uint64, uint64, uint64) {
    return uint64(C.fv_udp_stat(0)), uint64(C.fv_udp_stat(1)),
           uint64(C.fv_udp_stat(2)), uint64(C.fv_udp_stat(3))
}

func probeReply(udp *net.UDPConn, payload []byte) (int, error) {
    // Let the setup response pass through the original socket. No raw FD
    // escapes this callback. The C side copies the complete SOCKS datagram.
    if !probeQueueEnabled.Load() || peerWrites.Load() == 0 || len(payload) == 0 {
        return udp.Write(payload)
    }
    conn, err := udp.SyscallConn()
    if err != nil { return 0, err }
    var n C.int
    err = conn.Control(func(fd uintptr) {
        n = C.fv_udp_push(C.int(fd), unsafe.Pointer(&payload[0]), C.size_t(len(payload)))
    })
    if err != nil { return 0, err }
    switch n {
    case 0:
        return udp.Write(payload)
    case 1:
        return len(payload), nil
    default:
        return 0, errors.New("fixture enqueue failed")
    }
}
"""


def patch(root, until_empty=False):
    root = root.resolve(strict=True)
    socks = root / "Core/proxy/socks"
    mobile = root / "mobile"
    writer = socks / "temp_udp_listen.go"
    policy = mobile / "probe_ios.go"
    metrics = mobile / "desktop_vpn_metrics.go"
    shim = socks / "fixture_queue_ios.go"
    ring = socks / "fixture_queue_ios.c"
    if shim.exists() or ring.exists():
        raise ValueError("use a fresh copy of the connected peer fixture")
    data = {writer: replace(writer.read_text(), "n, err = udp.Write(b)", "n, err = probeReply(udp, b)"),
            shim: BRIDGE}
    current = replace(policy.read_text(), 'case "peer",', 'case "queue", "peer",')
    data[policy] = replace(current, 'socks.SetProbePeer(arm == "peer")',
                           'socks.SetProbePeer(arm == "peer" || arm == "queue")\nsocks.SetProbeQueue(arm == "queue")')
    names = ("Heads", "Queued", "Popped", "Errors")
    fields = "\n".join(f'Queue{name} uint64 `json:"queue_{name.lower()}"`' for name in names)
    anchor = "type desktopVPNRuntimeMetrics struct {"
    current = replace(metrics.read_text(), anchor, anchor + "\n" + fields)
    targets = ", ".join("snapshot.Queue" + name for name in names)
    anchor = "encoded, err := json.Marshal(snapshot)"
    data[metrics] = replace(current, anchor, targets + " = socks.ProbeQueueMetrics()\n" + anchor)
    source = Path(__file__).with_name("udp_queue.c").read_bytes()
    if until_empty:
        source = b"#define FV_UNTIL_EMPTY 1\n" + source
    for path, contents in data.items():
        path.write_text(subprocess.check_output(["gofmt"], input=contents, text=True))
    ring.write_bytes(source)


if __name__ == "__main__":
    if len(sys.argv) != 2 and not (len(sys.argv) == 3 and sys.argv[2] == "--until-empty"):
        raise SystemExit(__doc__)
    patch(Path(sys.argv[1]), len(sys.argv) == 3)
