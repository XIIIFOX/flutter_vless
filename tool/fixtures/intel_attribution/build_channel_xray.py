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
C_SYMBOLS = {"_fv_mac_credit_enable", "_fv_credit_snapshot", "_fv_fifo_snapshot",
             "_fv_rx_register", "_fv_rx_unregister", "_fv_rx_seen", "_fv_rx_pop", "_fv_queue_wait_snapshot",
             "_fv_tx_register", "_fv_tx_unregister", "_fv_mac_pressure64_enable", "_fv_mac_pressure64_enabled",
             "_fv_mac_guard_enable", "_fv_guard_snapshot", "_fv_mac_spill_enable", "_fv_spill_snapshot", "_fv_tx_group", "_fv_tx_push", "_fv_tx_offer", "_fv_udp_stat", "_fv_mac_channels_enable"}
WAIT_FIELDS = (
    ("QueueWaits", "queue_waits"), ("QueueResumed", "queue_resumed"),
    ("QueueTimeouts", "queue_timeouts"), ("QueueCancelled", "queue_cancelled"),
    ("QueueWaitNS", "queue_wait_ns"), ("QueueWaitMaxNS", "queue_wait_max_ns"),
    ("QueueExpired", "queue_expired"), ("QueueRetries", "queue_retries"),
)

# Only one sender can own all 256 slots. All state, including the eligibility
# check and the sole waiter's lifetime, is protected by fv_lock. Go serializes
# writes per association through the native fallback, but close may interrupt.
WAIT_STATE = """
enum { FV_RELEASE = 32 };
_Static_assert(FV_POOL - FV_RELEASE > FV_PER_PAIR, "saturation hysteresis");
enum { FV_WAITS, FV_RESUMED, FV_TIMEOUTS, FV_CANCELLED, FV_WAIT_NS, FV_MAX_NS, FV_EXPIRED, FV_RETRIES, FV_WAIT_NSTATS };
static struct {
    pthread_cond_t available;
    uint64_t waiting, spent;
    unsigned long long stats[FV_WAIT_NSTATS];
} fv_pressure = { .available = PTHREAD_COND_INITIALIZER };
_Static_assert(sizeof(fv) + sizeof(fv_lock) + sizeof(fv_pressure) +
               sizeof(fv_mac_mode) + sizeof(fv_mac_overflow) < 464 * 1024, "macOS UDP budget");

void fv_queue_wait_snapshot(unsigned long long *dst)
{
    pthread_mutex_lock(&fv_lock);
    memcpy(dst, fv_pressure.stats, sizeof(fv_pressure.stats));
    pthread_mutex_unlock(&fv_lock);
}

static void fv_notify(void)
{
    if (fv_pressure.waiting) pthread_cond_signal(&fv_pressure.available);
}

/* A single relative wait per saturation episode. No retries on a spurious
 * wake. Measure actual elapsed time including scheduling and re-locking.
 * The native path remains available if HEV has not freed a slot. */
static int fv_pause(uint64_t token)
{
    const struct timespec limit = { .tv_nsec = 2000000 };
    fv_pressure.waiting = fv_pressure.spent = token;
    ++fv_pressure.stats[FV_WAITS];
    uint64_t start = clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
    int rc = pthread_cond_timedwait_relative_np(&fv_pressure.available, &fv_lock, &limit);
    uint64_t elapsed = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) - start;
    fv_pressure.waiting = 0;
    /* A timeout can race a pop before pthread re-acquires the mutex.
     * Count the return code independently from successful admission. */
    if (rc == ETIMEDOUT) ++fv_pressure.stats[FV_EXPIRED];
    fv_pressure.stats[FV_WAIT_NS] += elapsed;
    if (elapsed > fv_pressure.stats[FV_MAX_NS]) fv_pressure.stats[FV_MAX_NS] = elapsed;
    return rc;
}
"""

WAIT_BEFORE_ADMISSION = """
    /* A first attempt must always see a full pool. In mode 4 count any
     * slots already released between the two cgo calls toward the batch.
     * Once there is enough room the retry goes straight to admission. */
    if ((s->count == FV_POOL ||
         (retry && s->count > FV_POOL - FV_RELEASE && atomic_load(&fv_mac_mode) == 4)) &&
        fv.in_use == s->count && fv.stats[FV_ACTIVE] == 1 &&
        s->confirmed && (s->state == FV_DRAIN || s->state == FV_HEAD) &&
        atomic_load(&fv_mac_mode) >= 3 && !fv_pressure.waiting && fv_pressure.spent != token) {
        if (!retry) {
            ++fv_pressure.stats[FV_RETRIES];
            result = 2;  /* caller must release the Go close lock first */
            goto end;
        }
        uint64_t rx = s->rx;
        waited = 1;
        wait_rc = fv_pause(token);
        /* Slots, descriptors, and addresses can all be reused during a wait.
         * Never forward the suspended payload through a replacement socket. */
        if (s->tx != token || s->rx != rx) {
            result = -1;
            goto end;
        }
        if (s->disabled) goto end;
        /* Re-evaluate the ordinary admission rules under the lock. In
         * particular, a fully drained and rearmed RX needs a real head,
         * and a second active pair restores the 128-slot limit. */
    }
"""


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
    """Same pool. Mode 3 signals one free slot, mode 4 signals 32."""
    sys.path.insert(0, str(FIXTURES))
    from connected_peer import replace
    source = checked(FIXTURES / "udp_channels.c",
                     "cae5b7b8db046099fefe52e568abc33c5c1b44908beac17c16f954c1b1a05299")
    source = replace(source, "#include <unistd.h>", """#include <unistd.h>
#include <stdatomic.h>
#include <errno.h>
#include <time.h>

static atomic_int fv_mac_mode;
static _Atomic unsigned long long fv_mac_overflow;
unsigned long long fv_queue_overflow(void) { return atomic_load(&fv_mac_overflow); }
void fv_mac_channels_enable(int mode) {
    atomic_store(&fv_mac_mode, (mode >= 1 && mode <= 4) ? mode : 0);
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
             (fv.stats[FV_ACTIVE] != 1 || atomic_load(&fv_mac_mode) < 2))) {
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
    anchor = "static uint16_t fv_port("
    source = replace(source, anchor, WAIT_STATE + "\n" + anchor)
    source = replace(source, "    if (match->tx && match->rx) fv.stats[FV_ACTIVE]++;", """    if (match->tx && match->rx) {
        fv.stats[FV_ACTIVE]++;
        fv_notify();
    }""")
    source = replace(source, "        if (s->tx && s->rx) fv.stats[FV_ACTIVE]--;", """        if (s->tx && s->rx) {
            fv.stats[FV_ACTIVE]--;
            fv_notify();
        }""")
    source = replace(source, "    fv.in_use--;", """    fv.in_use--;
    /* Keep a single wake threshold. No polling, second wait or additional
     * clock read. Close and pair changes signal independently of capacity. */
    if (fv_pressure.waiting &&
        fv.in_use == FV_POOL - (atomic_load(&fv_mac_mode) == 4 ? FV_RELEASE : 1))
        fv_notify();
    if (s->count == FV_PER_PAIR && fv_pressure.spent == s->tx) fv_pressure.spent = 0;""")
    anchor = "    if (!s->disabled) fv.stats[FV_FALLBACK]++;"
    source = replace(source, anchor, anchor + """
    if (fv_pressure.waiting && fv_pressure.waiting == s->tx && atomic_load(&fv_mac_mode) == 4)
        fv_notify();""")
    anchor = "int fv_tx_push(uint64_t token, const void *buf, size_t len)\n{"
    source = replace(source, anchor, """/* Additionally 2: retry once without the caller's close lock. */
int fv_tx_offer(uint64_t token, const void *buf, size_t len, int retry)
{
    int waited = 0, wait_rc = 0;""")
    source = replace(source, "    if (s->disabled) goto end;", """    /* The original RX cannot be replaced under a live TX token:
     * unregister disables the tuple until both tokens have retired. */
    if (retry && !s->rx) {
        result = -1;
        goto end;
    }
    if (s->disabled) goto end;""")
    anchor = "    if (s->state == FV_DRAIN || s->state == FV_HEAD) {"
    source = replace(source, anchor, WAIT_BEFORE_ADMISSION + anchor)
    source = replace(source, "    result = 1;\nend:\n    pthread_mutex_unlock(&fv_lock);", """    result = 1;
end:
    if (waited) {
        if (result == 1) ++fv_pressure.stats[FV_RESUMED];
        else if (!result && wait_rc == ETIMEDOUT) ++fv_pressure.stats[FV_TIMEOUTS];
        else ++fv_pressure.stats[FV_CANCELLED];
    }
    pthread_mutex_unlock(&fv_lock);""")
    source += """
/* Standalone C callers have no Go close lock. Use the same two phases. */
int fv_tx_push(uint64_t token, const void *buf, size_t len)
{
    int rc = fv_tx_offer(token, buf, len, 0);
    return rc == 2 ? fv_tx_offer(token, buf, len, 1) : rc;
}
"""
    with output.open("x") as f:
        f.write(source)


def mac_bridge(bridge):
    """Adapt the byte-pinned, formatted iOS Go shim in a private copy."""
    sys.path.insert(0, str(FIXTURES))
    import connected_peer as peer
    bridge = peer.replace(bridge, "extern uint64_t fv_tx_register(int);", """extern void fv_mac_channels_enable(int);
extern unsigned long long fv_queue_overflow(void);
extern void fv_queue_wait_snapshot(unsigned long long *);
extern int fv_tx_offer(uint64_t, const void *, size_t, int);
extern uint64_t fv_tx_register(int);""")
    bridge = peer.replace(bridge, "func SetProbeQueue(enable bool) { probeQueueEnabled.Store(enable) }", """
func ProbeOverflow() uint64 { return uint64(C.fv_queue_overflow()) }
func ProbeWaitMetrics() [8]uint64 {
    var counts [8]C.ulonglong
    C.fv_queue_wait_snapshot(&counts[0])
    return [8]uint64{uint64(counts[0]), uint64(counts[1]), uint64(counts[2]),
                 uint64(counts[3]), uint64(counts[4]), uint64(counts[5]), uint64(counts[6]), uint64(counts[7])}
}
func SetProbeQueue(mode int) {
    C.fv_mac_channels_enable(C.int(mode))
    probeQueueEnabled.Store(mode >= 1 && mode <= 4)
}
""")
    bridge = peer.replace(bridge, "var n C.int\n\tif ch.token != 0 {",
                          "var n C.int\n\ttoken := ch.token\n\tif token != 0 {")
    args = "token, unsafe.Pointer(unsafe.SliceData(payload)), C.size_t(len(payload))"
    bridge = peer.replace(bridge, "n = C.fv_tx_push(ch." + args + ")",
                          "n = C.fv_tx_offer(" + args + ", 0)")
    bridge = peer.replace(bridge, "switch n {", """
    // Keep send locked across both attempts and udp.Write for wire order.
    // Only the second attempt may wait. close can retire the token then.
    if n == 2 {
        n = C.fv_tx_offer(""" + args + """, 1)
    }
    switch n {""")
    return subprocess.check_output(["gofmt"], input=bridge, text=True)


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
        with (root / peer.SOCKS).with_name("fixture_channels_darwin.go").open("x") as target:
            target.write(mac_bridge(bridge))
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
    # Keep the byte-pinned MultiBuffer instrumentation intact. Add the wait
    # policy and its counters after both existing checks have succeeded.
    path = root / peer.METRICS
    metrics = path.read_text()
    anchor = "case \"2\":\n\t\tmacQueueMode = 2"
    metrics = peer.replace(metrics, anchor, anchor + '\ncase "3":\nmacQueueMode = 3\ncase "4":\nmacQueueMode = 4')
    anchor = "type desktopVPNRuntimeMetrics struct {"
    metrics = peer.replace(metrics, anchor, anchor + "".join(
        f'\n{name} uint64 `json:"{key}"`' for name, key in WAIT_FIELDS))
    anchor = "encoded, err := json.Marshal(snapshot)"
    read = "wait := socks.ProbeWaitMetrics()\n" + "".join(
        f"snapshot.{name} = wait[{i}]\n" for i, (name, _) in enumerate(WAIT_FIELDS))
    metrics = peer.replace(metrics, anchor, read + anchor)
    path.write_text(subprocess.check_output(["gofmt"], input=metrics, text=True))
    import channel_latency
    channel_latency.install(path)
    import group_sdk
    group_sdk.install(root, mac=True)
    import freedom_batch
    freedom_batch.install(root)
    import spill_sdk
    spill_sdk.install(root)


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
        markers = (b"FV_MAC_CREDIT", b"FV_MAC_READER_STALL", b"guard_credit", b"reader_ns",
                   b"FV_MAC_SPILL_GUARD", b"guard_max_ns", b"FV_MAC_PRESSURE64", b"pressure64_enabled", b"FV_MAC_SPILL", b"spill_seen",
                   b"FV_MAC_READ8", b"read8_packets", b"FV_MAC_GROUP", b"group_offered", b"FV_MAC_CHANNELS",
                   b"peer_writes", b"queue_stale", b"queue_mode", b"queue_overflow", b"mb_chunks8",
                   b"/sched/latencies:seconds", b"/sched/pauses/total/gc:seconds", b"gc_pause")
        if any(name not in payload for name in markers + tuple(key.encode() for _, key in WAIT_FIELDS)):
            raise ValueError(f"Missing diagnostic SDK markers for {arch}")


if __name__ == "__main__":
    actions = {"prepare": prepare, "install": install, "verify": verify}
    if sys.argv[1] == "ring":
        ring(Path(sys.argv[2]))
    else:
        actions[sys.argv[1]](Path(sys.argv[2]).resolve(strict=True))
