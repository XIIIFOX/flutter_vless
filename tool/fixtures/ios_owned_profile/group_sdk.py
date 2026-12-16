"""Add an opt-in SOCKS response fast path to a fresh diagnostic SDK only."""
import hashlib
from pathlib import Path
import subprocess
import sys

from connected_peer import METRICS, POLICY, replace

HERE = Path(__file__).resolve().parent
SERVER = "Core/proxy/socks/server.go"
DISPATCH = "Core/transport/internet/udp/dispatcher.go"


def registry_suffix(mac):
    return ("\n#define FV_GROUP_MAC 1\n" if mac else "\n") + (HERE / "udp_group.c.in").read_text()


def install(root, *, mac):
    root = root.resolve(strict=True)
    package = root / "Core/proxy/socks"
    bridge = "Core/proxy/socks/fixture_channels_" + ("darwin" if mac else "ios")
    pins = {
        SERVER: "6247a63dc3d4d14f7e0d0cd52582692e9507bb85970ae3bdb67dd89537e1c363",
        DISPATCH: ("caf629753898b727aec9d6530761a185d9e136530a072d097a6e4322540d5bce" if mac else
                   "9e06e827a720ea06be3f5a0961f3c981d5bcfb5e660b757180c31e20de36fa7d"),
    }
    # The Mac builder generates both halves in the same process, after pinning
    # upstream and applying its queue, scheduler and dispatch instrumentation.
    if not mac:
        pins.update({
            bridge + ".go": "2f47e24afe2c86fbe543269439be1acf024a9da6133350d8780398a1e8b12a58",
            bridge + ".c": "cae5b7b8db046099fefe52e568abc33c5c1b44908beac17c16f954c1b1a05299",
            POLICY: "6a85a083c5d5ab74f8d3cb2f9dcb19f25082e80324d4315713286811e8f532c9",
            METRICS: "472a9b70fa35691235ee2133ad75f929aeb1c807c014d2a66fc2c8556a876fa7",
        })
    for name, digest in pins.items():
        if hashlib.sha256((root / name).read_bytes()).hexdigest() != digest:
            raise ValueError(f"Unrecognized diagnostic source {name}")
    hook = "ProbeGroup func(context.Context, buf.MultiBuffer) bool"
    code = replace((root / DISPATCH).read_text(), "type Dispatcher struct {",
                   "type Dispatcher struct {\n" + hook)
    code = replace(code, "go handleInput(ctx, entry, dest, v.callback, v.callClose)",
                   "go handleInput(ctx, entry, dest, v.callback, v.callClose, v.ProbeGroup)")
    code = replace(code, "callback ResponseCallback, callClose func() error) {",
                   "callback ResponseCallback, callClose func() error, group func(context.Context, buf.MultiBuffer) bool) {")
    code = replace(code, "\t\ttimer.Update()\n\t\tfor _, b := range mb {",
                   "timer.Update()\nif group != nil && group(ctx, mb) { continue }\nfor _, b := range mb {")
    files = {
        DISPATCH: code,
        SERVER: replace((root / SERVER).read_text(), "defer udpServer.RemoveRay()",
                        "udpServer.ProbeGroup = probeResponseGroup(conn)\ndefer udpServer.RemoveRay()"),
        bridge + ".go": replace((root / (bridge + ".go")).read_text(),
            "\tdefer ch.send.Unlock()\n\tch.mu.Lock()",
            """defer ch.send.Unlock()
            return ch.replyLocked(udp, payload)
        }
        func (ch *probeChannel) replyLocked(udp *net.UDPConn, payload []byte) (int, error) {
            ch.mu.Lock()"""),
    }

    fields = ("Enabled", "Calls", "Packets", "Offered", "Scalar")
    anchor = "type desktopVPNRuntimeMetrics struct {"
    declarations = "".join(
        '\nGroup%s %s `json:"group_%s"`' % (key, "bool" if key == "Enabled" else "uint64", key.lower())
        for key in fields)
    metrics = replace((root / METRICS).read_text(), anchor, anchor + declarations)
    anchor = "encoded, err := json.Marshal(snapshot)"
    files[METRICS] = replace(metrics, anchor,
        ", ".join("snapshot.Group" + key for key in fields) + " = socks.ProbeGroupMetrics()\n" + anchor)
    if mac:
        anchor = "socks.SetProbeQueue(macQueueMode)"
        files[METRICS] = replace(files[METRICS], anchor, anchor +
                                 '\nsocks.SetProbeGroup(macQueueMode == 2 && os.Getenv("FV_MAC_GROUP") == "1")')
    else:
        anchor = 'socks.SetProbeQueue(arm == "queue")'
        files[POLICY] = replace((root / POLICY).read_text(), anchor, anchor + '\nsocks.SetProbeGroup(arm == "queue")')
    formatted = {name: subprocess.check_output(["gofmt"], input=text, text=True) for name, text in files.items()}
    with (package / "fixture_response_group.go").open("x") as target:
        target.write((HERE / "udp_group.go.in").read_text())
    with (root / (bridge + ".c")).open("a") as target:
        target.write(registry_suffix(mac))
    for name, text in formatted.items():
        (root / name).write_text(text)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass a freshly prepared iOS channels SDK routing directory")
    install(Path(sys.argv[1]), mac=False)
