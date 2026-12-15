#!/usr/bin/env python3
"""Patch a disposable iOS metrics routing tree before building the probe SDK.

Usage: python3 connected_peer.py /path/to/metrics/routing
Use a fresh extension process per arm. Counters are process lifetime totals.
The mobile module must point at *this copy* of Core when building.
"""

import hashlib
from pathlib import Path
import subprocess
import sys


SOCKS = "Core/proxy/socks/temp_udp_listen.go"
POLICY = "mobile/probe_ios.go"
METRICS = "mobile/desktop_vpn_metrics.go"
DIGESTS = {
    SOCKS: "538a8937f93bb50eb25220e83d2fa9f11b1288cb64f51b314cbf5c3e0d8b8935",
    POLICY: "0080b452e23e3fdfd012170bc53cc7705f6e03f75890342a52c12e13c7dd02c6",
    METRICS: "bfabbebf63f63d30c0821a24b95153ab88db5078aaf2a5ce02130ec576d4a08c",
}

PEER = """
// Diagnostic only. One localhost peer per SOCKS5 UDP ASSOCIATE, learned
// through the usual IP/port checks before the first datagram is dispatched.
var probePeerEnabled atomic.Bool
var peerAttempts, peerSuccess, peerWrites atomic.Uint64

func SetProbePeer(enable bool) { probePeerEnabled.Store(enable) }
func ProbePeerMetrics() (uint64, uint64, uint64) {
    return peerAttempts.Load(), peerSuccess.Load(), peerWrites.Load()
}

type fixturePeer struct {
    tried atomic.Bool
    connected atomic.Pointer[net.UDPConn]
}

func (p *fixturePeer) pin(pc net.PacketConn, remote *net.UDPAddr) error {
    if !p.tried.CompareAndSwap(false, true) {
        return nil
    }
    peerAttempts.Add(1)
    udp, ok := pc.(*net.UDPConn)
    loop := [4]byte{127, 0, 0, 1}
    ip := remote.IP.To4()
    if !ok || ip == nil || [4]byte(ip) != loop || remote.Zone != "" ||
        remote.Port <= 0 || remote.Port > 65535 {
        return nil
    }
    raw, err := udp.SyscallConn()
    if err != nil {
        return nil
    }
    var unexpected error
    err = raw.Control(func(fd uintptr) {
        sa, err := unix.Getsockname(int(fd))
        local, ok := sa.(*unix.SockaddrInet4)
        if err != nil || !ok || local.Addr != loop || local.Port <= 0 {
            return
        }
        dst := &unix.SockaddrInet4{Addr: loop, Port: remote.Port}
        if err := unix.Connect(int(fd), dst); err != nil {
            // Only fall back to WriteTo on a known unconnected socket.
            sa, check := unix.Getpeername(int(fd))
            if check == unix.ENOTCONN {
                return
            }
            addr, ok := sa.(*unix.SockaddrInet4)
            if check != nil || !ok || addr.Addr != dst.Addr || addr.Port != dst.Port {
                unexpected = err
                return
            }
        }
        p.connected.Store(udp)
        peerSuccess.Add(1)
    })
    if err != nil {
        return err
    }
    return unexpected
}
"""


def replace(text, old, new, count=1):
    if text.count(old) != count:
        raise SystemExit(f"Unexpected probe template near {old!r}")
    return text.replace(old, new)


def transform(files):
    source = replace(files[SOCKS], '"time"', '"time"\n\n"golang.org/x/sys/unix"')
    source = replace(source, "struct {\n\tnet.PacketConn",
                     "struct {\n\tnet.PacketConn\npeer *fixturePeer")
    source = replace(source, "t.ExpectedRemote.Store(expectedRemote)", """
    if probePeerEnabled.Load() {
        t.peer = &fixturePeer{}
    }
    t.ExpectedRemote.Store(expectedRemote)""")
    source = replace(source, "\t\t\t\tc.Timer.Update()", """
    if c.peer != nil {
        if err := c.peer.pin(c.PacketConn, remote); err != nil {
            return 0, err
        }
    }
    c.Timer.Update()""", count=2)
    source = replace(source, "return c.PacketConn.WriteTo", """if c.peer != nil {
        if udp := c.peer.connected.Load(); udp != nil {
            n, err = udp.Write(b)
            if err == nil && n == len(b) {
                peerWrites.Add(1)
            }
            return n, err
        }
    }
    return c.PacketConn.WriteTo""")
    files[SOCKS] = source + PEER
    for name in (POLICY, METRICS):
        files[name] = replace(files[name], "import (",
                              'import (\n"github.com/xtls/xray-core/proxy/socks"\n')
    policy = replace(files[POLICY], 'case "p1",', 'case "peer", "p1",')
    files[POLICY] = replace(policy, "return true",
                            'socks.SetProbePeer(arm == "peer")\nreturn true')
    metrics = replace(files[METRICS], "type desktopVPNRuntimeMetrics struct {",
                      """type desktopVPNRuntimeMetrics struct {
    PeerAttempts uint64 `json:"peer_attempts"`
    PeerSuccess uint64 `json:"peer_success"`
    PeerWrites uint64 `json:"peer_writes"`""")
    files[METRICS] = replace(metrics, "encoded, err := json.Marshal(snapshot)",
                             """snapshot.PeerAttempts, snapshot.PeerSuccess, snapshot.PeerWrites = socks.ProbePeerMetrics()
    encoded, err := json.Marshal(snapshot)""")


def patch(root):
    root = root.resolve(strict=True)
    files = {}
    for name, digest in DIGESTS.items():
        path = root / name
        if path.resolve(strict=True) != path or path.stat().st_nlink != 1:
            raise SystemExit(f"Expected a private regular copy of {name}")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f"Expected unmodified v26.11.9 diagnostic source in {name}")
        files[name] = data.decode()
    transform(files)
    formatted = {name: subprocess.run(["gofmt"], input=text, text=True,
                                      stdout=subprocess.PIPE, check=True).stdout
                 for name, text in files.items()}
    for name, text in formatted.items():
        (root / name).write_text(text)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    patch(Path(sys.argv[1]))
