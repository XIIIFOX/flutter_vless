"""Install the test-only multichannel UDP bridge in a fresh connected-peer iOS SDK tree."""
import hashlib
from pathlib import Path
import subprocess
import sys

from connected_peer import replace


DIGESTS = {
    "Core/proxy/socks/temp_udp_listen.go": "5ce501342f1829963db0f6b5cf92e226cd7e09482dd7c2955dfae634b1ad265a",
    "mobile/probe_ios.go": "8d51f68511fcdb6c7deac3c4004f45b9de1726fd0424144d07b714cc38389b2e",
    "mobile/desktop_vpn_metrics.go": "6e62bd04a62e026a41b98939143d6a7f10548fe1f60a2c94b423625acce1262c",
}
NAMES = ("Heads", "Queued", "Popped", "Errors", "Empty", "Stale", "Active", "Peak", "Disposed")

BRIDGE = """
package socks

/*
#include <stdint.h>
#include <stddef.h>
extern uint64_t fv_tx_register(int);
extern void fv_tx_unregister(uint64_t);
extern int fv_tx_push(uint64_t, const void *, size_t);
extern unsigned long long fv_udp_stat(int);
*/
import "C"

import (
    "net"
    "sync"
    "sync/atomic"
    "unsafe"
)

var probeQueueEnabled atomic.Bool
func SetProbeQueue(enable bool) { probeQueueEnabled.Store(enable) }

// Each TempUDPConn has exactly one channel, including after descriptor reuse.
// The C shim duplicates the descriptor inside Control. Registration happens
// only after the SOCKS handshake and the connected peer's loopback checks.
type probeChannel struct {
    send sync.Mutex
    mu sync.Mutex
    closed bool
    token C.uint64_t
}

func (ch *probeChannel) register(fd uintptr) {
    if !probeQueueEnabled.Load() { return }
    ch.mu.Lock()
    defer ch.mu.Unlock()
    if !ch.closed && ch.token == 0 {
        ch.token = C.fv_tx_register(C.int(fd))
    }
}

func (ch *probeChannel) close() {
    ch.mu.Lock()
    defer ch.mu.Unlock()
    ch.closed = true
    if ch.token != 0 {
        C.fv_tx_unregister(ch.token)
        ch.token = 0
    }
}

func (ch *probeChannel) reply(udp *net.UDPConn, payload []byte) (int, error) {
    ch.send.Lock()
    defer ch.send.Unlock()
    ch.mu.Lock()
    if ch.closed {
        ch.mu.Unlock()
        return 0, net.ErrClosed
    }
    var n C.int
    if ch.token != 0 {
        // A zero length also puts this association in native-only mode.
        n = C.fv_tx_push(ch.token, unsafe.Pointer(unsafe.SliceData(payload)), C.size_t(len(payload)))
    }
    ch.mu.Unlock()
    switch n {
    case 1:
        return len(payload), nil
    case 0:
        // Never hold the close lock across a Go network wait.
        return udp.Write(payload)
    default:
        return 0, net.ErrClosed
    }
}
"""


def patch(root):
    root = root.resolve(strict=True)
    data = {}
    for filename, digest in DIGESTS.items():
        path = root / filename
        if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Expected fresh connected peer input in {filename}")
        data[path] = path.read_text()
    writer, policy, metrics = data
    shim = writer.with_name("fixture_channels_ios.go")
    ring = writer.with_name("fixture_channels_ios.c")
    source = Path(__file__).with_name("udp_channels.c").read_bytes()
    if shim.exists() or ring.exists():
        raise FileExistsError("Use a new fixture tree")
    current = replace(data[writer], "type fixturePeer struct {", "type fixturePeer struct {\nchannel probeChannel")
    current = replace(current, "p.connected.Store(udp)", "p.channel.register(fd)\np.connected.Store(udp)")
    current = replace(current, "n, err = udp.Write(b)", "n, err = c.peer.channel.reply(udp, b)")
    data[writer] = replace(current, "c.AssociatedTCPConn.Close()",
                           "if c.peer != nil { c.peer.channel.close() }\nc.AssociatedTCPConn.Close()")
    current = replace(data[policy], 'case "peer",', 'case "queue", "peer",')
    data[policy] = replace(current, 'socks.SetProbePeer(arm == "peer")',
                           'socks.SetProbePeer(arm == "peer" || arm == "queue")\nsocks.SetProbeQueue(arm == "queue")')
    fields = "\n".join(f'Queue{name} uint64 `json:"queue_{name.lower()}"`' for name in NAMES)
    anchor = "type desktopVPNRuntimeMetrics struct {"
    current = replace(data[metrics], anchor, anchor + "\n" + fields)
    targets = ", ".join("snapshot.Queue" + name for name in NAMES)
    anchor = "encoded, err := json.Marshal(snapshot)"
    data[metrics] = replace(current, anchor, targets + " = socks.ProbeQueueMetrics()\n" + anchor)
    values = ", ".join(f"uint64(C.fv_udp_stat({n}))" for n in range(len(NAMES)))
    result = ", ".join(["uint64"] * len(NAMES))
    data[shim] = BRIDGE + f"func ProbeQueueMetrics() ({result}) {{ return {values} }}\n"
    outputs = {path: subprocess.check_output(["gofmt"], input=text, text=True) for path, text in data.items()}
    for path, text in outputs.items():
        path.write_text(text)
    ring.write_bytes(source)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    patch(Path(sys.argv[1]))
