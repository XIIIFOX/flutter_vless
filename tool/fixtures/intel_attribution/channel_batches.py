"""Count existing Xray UDP downlink batches in the private macOS channel SDK.

Call install(output / "routing") after the channel adapter and before the
producer seals the copied tree. No timers, extra reads or payload retention.
"""
import hashlib
from pathlib import Path
import subprocess


CORE = "v1.260327.1-0.20261109052709-676eaf66f8f0"
DISPATCHER = "Core/transport/internet/udp/dispatcher.go"
METRICS = "mobile/desktop_vpn_metrics.go"
# The producer's routing overlay adds payload.Release() on getInboundRay
# failure. Pin the result, not the untouched upstream module cache.
DISPATCHER_SHA = "9e06e827a720ea06be3f5a0961f3c981d5bcfb5e660b757180c31e20de36fa7d"
METRICS_SHA = "9a6abfc8cdfab71b573758374f5c87ac6c0fa7f766c61c856c24873fcf7fda12"
FIELDS = (
    ("MBEmpty", "mb_empty"), ("MBOne", "mb_one"), ("MBTwoThree", "mb_two_three"),
    ("MBFourSeven", "mb_four_seven"), ("MBEightPlus", "mb_eight_plus"),
    ("MBPackets", "mb_packets"), ("MBChunks8", "mb_chunks8"), ("MBMax", "mb_max"),
)

COUNTERS = """
// Monotonic, process-wide counters for successful ReadMultiBuffer calls.
// Snapshot fields are independent. Reconcile totals only after traffic drains.
var fixtureMB struct {
    bins [5]atomic.Uint64
    packets, chunks8, max atomic.Uint64
}

func observeFixtureMB(n int) {
    switch {
    case n == 0:
        fixtureMB.bins[0].Add(1)
        return
    case n == 1:
        fixtureMB.bins[1].Add(1)
    case n <= 3:
        fixtureMB.bins[2].Add(1)
    case n <= 7:
        fixtureMB.bins[3].Add(1)
    default:
        fixtureMB.bins[4].Add(1)
    }
    count := uint64(n)
    fixtureMB.packets.Add(count)
    fixtureMB.chunks8.Add((count + 7) / 8)
    for old := fixtureMB.max.Load(); count > old; old = fixtureMB.max.Load() {
        if fixtureMB.max.CompareAndSwap(old, count) {
            break
        }
    }
}

// ProbeMultiBufferMetrics is read only by the fixture's desktop JSON encoder.
func ProbeMultiBufferMetrics() [8]uint64 {
    return [8]uint64{
        fixtureMB.bins[0].Load(), fixtureMB.bins[1].Load(), fixtureMB.bins[2].Load(),
        fixtureMB.bins[3].Load(), fixtureMB.bins[4].Load(),
        fixtureMB.packets.Load(), fixtureMB.chunks8.Load(), fixtureMB.max.Load(),
    }
}
"""


def pinned(root, name, digest):
    path = root / name
    if (path.resolve(strict=True) != path or not path.is_file() or path.stat().st_nlink != 1
            or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
        raise ValueError(f"Expected a fresh pinned macOS channel copy at {name}")
    return path.read_text()


def once(text, anchor, replacement):
    if text.count(anchor) != 1:
        raise ValueError(f"Unexpected channel SDK near {anchor!r}")
    return text.replace(anchor, replacement)


def install(root):
    root = Path(root)
    if root.name != "routing" or root.is_symlink():
        raise ValueError("Expected the producer's routing scratch directory")
    root = root.resolve(strict=True)
    lines = (root / "mobile/go.mod").read_text().splitlines()
    if f"github.com/xtls/xray-core {CORE}" not in (line.strip() for line in lines):
        raise ValueError("Unexpected Xray Core version")
    source = pinned(root, DISPATCHER, DISPATCHER_SHA)
    metrics = pinned(root, METRICS, METRICS_SHA)
    source = once(source, '"sync"', '"sync"\n\t"sync/atomic"')
    anchor = "\t\ttimer.Update()\n\t\tfor _, b := range mb {"
    source = once(source, anchor, "\t\tobserveFixtureMB(len(mb))\n" + anchor) + COUNTERS

    metrics = once(metrics, "import (", 'import (\nfixtureUDP "github.com/xtls/xray-core/transport/internet/udp"')
    anchor = "type desktopVPNRuntimeMetrics struct {"
    fields = "".join(f'\n{name} uint64 `json:"{key}"`' for name, key in FIELDS)
    metrics = once(metrics, anchor, anchor + fields)
    anchor = "encoded, err := json.Marshal(snapshot)"
    read = "mb := fixtureUDP.ProbeMultiBufferMetrics()\n"
    read += "".join(f"snapshot.{name} = mb[{i}]\n" for i, (name, _) in enumerate(FIELDS))
    metrics = once(metrics, anchor, read + anchor)
    # Validate both inputs and format both outputs before touching the copy.
    formatted = {name: subprocess.check_output(["gofmt"], input=text, text=True)
                 for name, text in ((DISPATCHER, source), (METRICS, metrics))}
    for name, text in formatted.items():
        (root / name).write_text(text)
