"""Private build hook for the pinned macOS producer. No changes to the checkout."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

FIXTURES = Path(__file__).resolve().parents[1] / "ios_owned_profile"
BUILD_SHA = "d656906936cc11f9cd862b946f36df20c391bb84dcafd867fc6fe32d52f4fbcf"
METRICS_SHA = "cd2aa9666a435441601287c14e531a62f76da32ebd3186aa8db66a653d0e6fb9"
CORE = "v1.260327.1-0.20261109052709-676eaf66f8f0"
BUILD_TAG = "//go:build macos || (darwin && !ios)"
C_SYMBOLS = {"_fv_rx_register", "_fv_rx_unregister", "_fv_rx_seen", "_fv_rx_pop",
             "_fv_tx_register", "_fv_tx_unregister", "_fv_tx_push", "_fv_udp_stat", "_fv_mac_channels_enable"}


def checked(path, expected):
    if path.is_symlink() or not path.is_file() or path.stat().st_nlink != 1:
        raise ValueError(f"Expected a private regular file at {path}")
    if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Unexpected pinned input {path.name}")
    return path.read_text()


def prepare(out):
    script = out / "producer/tool/build_apple_core_preview.sh"
    source = checked(script, BUILD_SHA)
    # Install only in the producer's disposable routing tree, before it records
    # hashes. Keep the producer's own post-bind source-integrity checks.
    anchor = "state = {'success':False,"
    if source.count(anchor) != 1 or source.count("    unset GOFLAGS") != 1:
        raise ValueError("Producer staging layout changed")
    hook = """import os
subprocess.run([sys.executable, '-B', os.environ['FV_CHANNEL_PATCH'], 'install', str(output)], check=True)
"""
    source = source.replace(anchor, hook + anchor)
    script.write_text(source.replace("    unset GOFLAGS", "    export GOFLAGS=-p=2"))


def ring(output):
    """Keep the original pool. Mode 2 lets a sole pair use its free slots."""
    sys.path.insert(0, str(FIXTURES))
    from connected_peer import replace
    source = checked(FIXTURES / "udp_channels.c",
                     "cae5b7b8db046099fefe52e568abc33c5c1b44908beac17c16f954c1b1a05299")
    source = replace(source, "#include <unistd.h>", """#include <unistd.h>
#include <stdatomic.h>

static atomic_int fv_mac_mode;
static _Atomic unsigned long long fv_mac_overflow;
unsigned long long fv_queue_overflow(void) { return atomic_load(&fv_mac_overflow); }
void fv_mac_channels_enable(int mode) {
    atomic_store(&fv_mac_mode, (mode == 1 || mode == 2) ? mode : 0);
}
enum { FV_PROOF_MAX = 4234 };""")
    source = replace(source, "    uint16_t src, dst;\n    if (!fv_socket",
                     "    if (!atomic_load(&fv_mac_mode)) return 0;\n    uint16_t src, dst;\n    if (!fv_socket")
    source = replace(source, "        if (s->count == FV_PER_PAIR || fv.in_use == FV_POOL) {", """
        /* Registration, retirement, allocation and pop use this same lock.
         * A second pair can arrive with >128 frames already admitted.
         * Retain those frames and drain them ahead of any native fallback.
         * A retired TX may also have an unread prefix occupying the pool. */
        if (fv.in_use >= FV_POOL ||
            (s->count >= FV_PER_PAIR &&
             (fv.stats[FV_ACTIVE] != 1 || atomic_load(&fv_mac_mode) != 2))) {
            atomic_fetch_add(&fv_mac_overflow, 1);""")
    source = replace(source, "    struct fv_frame head;", """    struct { unsigned short len; unsigned char data[FV_PROOF_MAX]; } head;
    unsigned short native_len[FV_PER_PAIR];
    unsigned proof_seen;""")
    source = replace(source, "sizeof(fv) < 448 * 1024", "sizeof(fv) < 464 * 1024")
    source = replace(source, "!buf || !len || len > FV_BYTES", """!buf || !len ||
        len > ((s->state == FV_NEW || s->state == FV_PROOF) ? FV_PROOF_MAX : FV_BYTES)""")
    source = replace(source, "        ++s->pending;", """        if (s->state == FV_PROOF)
            s->native_len[(s->proof_seen + s->pending) % FV_PER_PAIR] = (unsigned short)len;
        ++s->pending;""")
    source = replace(source, "const struct fv_frame *frame, int write",
                     "const unsigned char *data, size_t length, int write")
    first = source.index("static int fv_transfer(")
    last = source.index("void fv_rx_seen(")
    transfer = source[first:last].replace("frame->len", "length").replace("frame->data", "data")
    source = source[:first] + transfer + source[last:]
    source = replace(source, "fv_transfer(msg, frame, 1)", "fv_transfer(msg, frame->data, frame->len, 1)")
    source = replace(source, """        if ((s->state == FV_HEAD || !s->confirmed) &&
            (actual != s->head.len || !fv_transfer(msg, &s->head, 0))) {""", """        int bad_proof = s->state == FV_PROOF && (
            !msg || (msg->msg_flags & (MSG_TRUNC | MSG_CTRUNC)) ||
            actual != s->native_len[s->proof_seen % FV_PER_PAIR]);
        if (bad_proof || ((s->state == FV_HEAD || !s->confirmed) &&
            (actual != s->head.len || !fv_transfer(msg, s->head.data, s->head.len, 0)))) {""")
    source = replace(source, "            s->confirmed = 1;", """            if (s->state == FV_PROOF) s->proof_seen++;
            s->confirmed = 1;""")
    with output.open("x") as f:
        f.write(source)


def install(out):
    sys.path.insert(0, str(FIXTURES))
    import connected_peer as peer
    import channels_sdk as channels

    root = out / "routing"
    check = subprocess.check_output(["go", "list", "-m", "-f", "{{.Replace.Dir}}",
                                     "github.com/xtls/xray-core"], cwd=root / "mobile", text=True)
    if Path(check.strip()).resolve() != root / "Core":
        raise ValueError("Expected the producer's local Xray Core copy")
    desktop = checked(root / peer.METRICS, METRICS_SHA)
    checked(root / peer.SOCKS, peer.DIGESTS[peer.SOCKS])
    # Run both existing byte-pinned transformations unchanged on three scratch
    # files. Neither the iOS policy nor its Go runtime settings enter the build.
    template = (FIXTURES / "build_udp_attribution_sdk.sh").read_text()
    policy = template.split("cat > third_party/xray-mobile/probe_ios.go <<'EOF'\n", 1)[1].split("\nEOF\n", 1)[0]
    with tempfile.TemporaryDirectory(dir=out) as stage:
        scratch = Path(stage)
        socks = scratch / peer.SOCKS
        socks.parent.mkdir(parents=True)
        (scratch / "mobile").mkdir()
        shutil.copyfile(root / peer.SOCKS, socks)
        (scratch / peer.POLICY).write_text(subprocess.check_output(["gofmt"], input=policy, text=True))
        (scratch / peer.METRICS).write_text(desktop.replace(BUILD_TAG, "//go:build ios")
            .replace("GetDesktopVPNRuntimeMetrics", "GetProbeRuntimeMetrics"))
        peer.patch(scratch)
        channels.patch(scratch)
        shutil.copyfile(socks, root / peer.SOCKS)
        bridge = socks.with_name("fixture_channels_ios.go").read_text()
        bridge = peer.replace(bridge, "extern uint64_t fv_tx_register(int);",
                              "extern void fv_mac_channels_enable(int);\nextern unsigned long long fv_queue_overflow(void);\nextern uint64_t fv_tx_register(int);")
        bridge = peer.replace(bridge, "func SetProbeQueue(enable bool) { probeQueueEnabled.Store(enable) }", """
func ProbeOverflow() uint64 { return uint64(C.fv_queue_overflow()) }
func SetProbeQueue(mode int) {
    C.fv_mac_channels_enable(C.int(mode))
    probeQueueEnabled.Store(mode == 1 || mode == 2)
}
""")
        with (root / peer.SOCKS).with_name("fixture_channels_darwin.go").open("x") as target:
            target.write(subprocess.check_output(["gofmt"], input=bridge, text=True))
        ring((root / peer.SOCKS).with_name("fixture_channels_darwin.c"))
        metrics = (scratch / peer.METRICS).read_text().replace("//go:build ios", BUILD_TAG)
        metrics = metrics.replace("GetProbeRuntimeMetrics", "GetDesktopVPNRuntimeMetrics")
    metrics = peer.replace(metrics, "import (", 'import (\n"os"')
    metrics = peer.replace(metrics, "type desktopVPNRuntimeMetrics struct {",
                           'type desktopVPNRuntimeMetrics struct {\nQueueMode int `json:"queue_mode"`\nQueueOverflow uint64 `json:"queue_overflow"`')
    metrics = peer.replace(metrics, "snapshot := desktopVPNRuntimeMetrics{",
                           "snapshot := desktopVPNRuntimeMetrics{\nQueueMode: macQueueMode,\nQueueOverflow: socks.ProbeOverflow(),")
    metrics += """
// A process-lifetime choice. Do not change scheduler or memory policy here.
var macQueueMode int

func init() {
    switch os.Getenv("FV_MAC_CHANNELS") {
    case "1":
        macQueueMode = 1
    case "2":
        macQueueMode = 2
    }
    socks.SetProbePeer(macQueueMode != 0)
    socks.SetProbeQueue(macQueueMode)
}
"""
    if not metrics.startswith(BUILD_TAG) or "func GetDesktopVPNRuntimeMetrics() string {" not in metrics:
        raise ValueError("Desktop metrics ABI changed")
    (root / peer.METRICS).write_text(subprocess.check_output(["gofmt"], input=metrics, text=True))
    import channel_batches
    channel_batches.install(root)


def verify(out):
    state = json.loads((out / "routing-preview.json").read_text())
    if not state["success"] or state["core"] != CORE or not state["copies_unchanged"]:
        raise ValueError("Unexpected preview result")
    header = (out / "Headers/XRay.objc.h").read_text()
    if "XRayGetDesktopVPNRuntimeMetrics" not in header or "XRaySetProbe" in header or "XRayGetProbe" in header:
        raise ValueError("Unexpected desktop bindings")
    archive = out / "libXRay.a"
    if set(subprocess.check_output(["lipo", "-archs", archive], text=True).split()) != {"x86_64", "arm64"}:
        raise ValueError("Both Universal macOS slices are required")
    for arch in ("arm64", "x86_64"):
        symbols = subprocess.check_output(["nm", "-arch", arch, "-gUj", archive], text=True)
        missing = C_SYMBOLS.difference(symbols.splitlines())
        if missing:
            raise ValueError(f"Missing HEV channel symbols for {arch}: {sorted(missing)}")
        with tempfile.TemporaryDirectory(dir=out) as stage:
            thin = Path(stage) / "libXRay.a"
            subprocess.run(["lipo", archive, "-thin", arch, "-o", thin], check=True)
            payload = thin.read_bytes()
        if any(name not in payload for name in (b"FV_MAC_CHANNELS", b"peer_writes", b"queue_stale", b"queue_mode", b"queue_overflow", b"mb_chunks8")):
            raise ValueError(f"Missing diagnostic SDK markers for {arch}")


if __name__ == "__main__":
    actions = {"prepare": prepare, "install": install, "verify": verify}
    if sys.argv[1] == "ring":
        ring(Path(sys.argv[2]))
    else:
        actions[sys.argv[1]](Path(sys.argv[2]).resolve(strict=True))
