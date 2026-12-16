"""Install the opt-in spill proof on a disposable Darwin read8 SDK."""
import hashlib
from pathlib import Path
import subprocess

from freedom_batch import METRICS, replace

HERE = Path(__file__).resolve().parent
BRIDGE = "Core/proxy/socks/fixture_channels_darwin.go"
REGISTRY = "Core/proxy/socks/fixture_channels_darwin.c"
PINS = {
    BRIDGE: "a4b45b962fecf3eea4fc25346ecf452b53f0a62b2ecabcda17d4ea28e3f08d1a",
    REGISTRY: "d73de7a2548f3da88db4d4c57d51b27e68b1f646895a46b69d159cb7c29077f2",
    METRICS: "309e199d9dd64920ee8826035b085fa521c0700ce83b9a32f04ec1d2c94dc7ad",
}
FIELDS = ("Enabled", "Started", "Sent", "Seen", "Resumed", "Pending", "Peak")
GUARD_FIELDS = ("Enabled", "Waits", "Resumed", "Expired", "Cancelled", "NS", "MaxNS")


def checked(name, text):
    if hashlib.sha256(text.encode()).hexdigest() != PINS[name]:
        raise ValueError(f"Unexpected pre-spill input {name}")
    return text


def registry(text):
    """Apply after ring() + group_sdk.registry_suffix(True), never to iOS."""
    text = checked(REGISTRY, text)
    anchor = "struct fv_channel {"
    text = replace(text, anchor, """#include <CommonCrypto/CommonDigest.h>
struct fv_spill_proof {
    uint64_t pending;
    uint64_t guard_spent;
    CC_SHA256_CTX tx, rx;
};

struct fv_channel {
    struct fv_spill_proof spill;""")
    anchor = "static uint16_t fv_port("
    spill = (HERE / "spill.c.in").read_text()
    fifo = (HERE / "spill_fifo.c.in").read_text()
    spill = replace(spill, "/* FV_FIFO_IMPLEMENTATION */", fifo)
    # Keep the new storage independent of the historical registry budget.
    spill = replace(spill, "void fv_mac_credit_enable(", "static void fv_fifo_select(void);\nvoid fv_mac_credit_enable(")
    spill = replace(spill, "fv_guard.extended = extended;", "fv_guard.extended = extended;\n    fv_fifo_select();")
    text = replace(text, anchor, spill + "\n" + anchor)
    text = replace(text, "    fv.in_use--;", """    fv.in_use--;
    if (fv_fifo.enabled && fv_guard.waiting && fv_fifo.used == FV_FIFO_POOL)
        fv_guard_notify();""")

    # Both paths enforce one admission bound. The original scalar offer
    # owns overflow accounting after every partial group and handoff.
    anchor = """(s->count >= FV_PER_PAIR &&
             (fv.stats[FV_ACTIVE] != 1 || atomic_load(&fv_mac_mode) < 2))"""
    text = replace(text, anchor, """(s->count >= FV_PRESSURE64 &&
             s->count >= fv_mac_admission_limit(s, atomic_load(&fv_mac_mode)))""")
    text = replace(text, "if (fv.stats[FV_ACTIVE] == 1) limit = FV_POOL;",
                   "limit = fv_mac_admission_limit(s, 2);")

    # Never reactivate on either kind of retirement. Preserve the aggregate
    # sent-seen deficit as evidence even after the slot is recycled.
    for spaces in (4, 8):
        prefix = "\n" + " " * spaces
        anchor = prefix + "s->disabled = 1;"
        text = replace(text, anchor, anchor + prefix + "if (s->spill.pending || fv_fifo.enabled) fv_guard_notify();" +
                       prefix + "if (!fv_fifo.enabled) memset(&s->spill, 0, sizeof(s->spill));")
    text = replace(text, "    fv.stats[FV_DISPOSED] += s->count;",
                   "    if (fv_fifo.enabled) fv_fifo_discard(s);\n    fv.stats[FV_DISPOSED] += s->count;")
    anchor = "    if (s->state == FV_DRAIN || s->state == FV_HEAD) {"
    # This guard must precede the state switch. HEV may have verified
    # the whole spill and entered IDLE while this producer was asleep.
    text = replace(text, anchor, """    if (fv_fifo.enabled) {
        /* Only the first socket datagram has dedicated head storage.
         * Every subsequent offer may enter an ordinary slot, including
         * one that sleeps across the transition to DRAIN. */
        if (s->state != FV_NEW && len > FV_BYTES) {
            fv_fallback(s);
            goto end;
        }
        int decision = fv_fifo_admit(s, retry);
        if (decision != 1) {
            result = decision;
            goto end;
        }
        /* Keep just one native packet outstanding during startup. The
         * receiver cannot pop the suffix until it verifies that head.
         * A mismatch retires the suffix through fv_discard. */
        if (s->state == FV_PROOF) {
            result = fv_fifo_push(s, buf, len);
            goto end;
        }
    }
    if (!fv_fifo.enabled && s->spill.pending >= FV_GUARD_LIMIT &&
        fv_guard.stats[FV_GUARD_ENABLED] && s->spill.guard_spent < FV_GUARD_BUDGET_NS &&
        atomic_load(&fv_mac_mode) == 2) {
        if (!retry) {
            result = 2;
            goto end;
        }
        int decision = fv_guard_pause(s);
        if (decision != 1) {
            result = decision;
            goto end;
        }
    }
""" + anchor + """
        if (s->spill.pending) {
            /* No enqueue behind a real send even if HEV has freed slots. */
            result = fv_spill_send(s, buf, len);
            if (!result) fv_fallback(s);
            goto end;
        }""")
    anchor = "            atomic_fetch_add(&fv_mac_overflow, 1);"
    text = replace(text, anchor, anchor + """
            if (fv_spill[FV_SPILL_ENABLED] && atomic_load(&fv_mac_mode) == 2 &&
                s->confirmed && (s->pending == (unsigned)(s->state == FV_HEAD))) {
                result = fv_spill_send(s, buf, len);
                if (result) goto end;
            }""")

    # Preserve the original HEAD confirmation, then the original DRAIN
    # prefix. Consume a socket suffix only once both have completed.
    anchor = "    } else if (s->state != FV_NEW || s->tx) {"
    text = replace(text, anchor, """    } else if (s->state == FV_DRAIN && s->spill.pending && !s->disabled && !fv_fifo.enabled) {
        if (!fv_spill_seen(s, msg, actual)) fv_fallback(s);
""" + anchor)
    anchor = """        if (!s->count) {
            /* The next producer observes IDLE"""
    text = replace(text, anchor, """        if (!s->count && s->spill.pending && fv_fifo.enabled) {
            struct fv_fifo_list *q = &fv_fifo.lists[s - fv.channels];
            const struct fv_frame *frame = &fv_fifo.slots[q->first - 1];
            if (!fv_transfer(msg, frame->data, frame->len, 1)) {
                result = -2;
            } else {
                msg->msg_flags = 0;
                msg->msg_namelen = msg->msg_controllen = 0;
                result = frame->len;
                fv_fifo_remove(s, 1);
            }
        } else if (!s->count && s->spill.pending) {
            /* No synthetic EAGAIN or immediate WAITIO before socket drain. */
            result = 0;
        } else if (!s->count) {
            /* The next producer observes IDLE""")
    anchor = "if (s->tx != token || !s->rx || s->disabled || !s->confirmed ||"
    text = replace(text, anchor, anchor + " s->spill.pending ||")
    start = text.index("int fv_rx_pop(")
    anchor = "    if (s->rx != token) {"
    return text[:start] + replace(text[start:], anchor, "    fv_pause_reader(s, token);\n" + anchor)


def install(root):
    root = Path(root).resolve(strict=True)
    inputs = {}
    for name in PINS:
        path = root / name
        if path.resolve(strict=True) != path or not path.is_file() or path.stat().st_nlink != 1:
            raise ValueError(f"Expected a private SDK copy at {path}")
        inputs[name] = checked(name, path.read_text())

    code = registry(inputs[REGISTRY])
    anchor = "extern void fv_mac_channels_enable(int);"
    bridge = replace(inputs[BRIDGE], anchor, anchor + """
extern void fv_mac_pressure64_enable(int);
extern int fv_mac_pressure64_enabled(void);
extern void fv_mac_guard_enable(int);
extern void fv_fifo_snapshot(unsigned long long *);
extern void fv_mac_credit_enable(int, int);
extern void fv_credit_snapshot(unsigned long long *);
extern void fv_guard_snapshot(unsigned long long *);
extern void fv_mac_spill_enable(int);
extern void fv_spill_snapshot(unsigned long long *);""")
    bridge = replace(bridge, '"net"', '"net"\n"syscall"')
    bridge = replace(bridge, "switch n {", "switch n {\ncase -3:\nreturn 0, syscall.ENOBUFS")
    bridge += """
func ProbeFIFOMetrics() (bool, uint64, uint64, uint64) {
    var counts [4]C.ulonglong
    C.fv_fifo_snapshot(&counts[0])
    return counts[0] == 1, uint64(counts[1]), uint64(counts[2]), uint64(counts[3])
}

func SetProbePressure64(enabled bool) {
    var selected C.int
    if enabled { selected = 1 }
    C.fv_mac_pressure64_enable(selected)
}

func ProbePressure64Enabled() bool { return C.fv_mac_pressure64_enabled() == 1 }

func SetProbeGuard(enabled bool) {
    var selected C.int
    if enabled { selected = 1 }
    C.fv_mac_guard_enable(selected)
}

func SetProbeCredit(credit, inject bool) {
    var c, i C.int
    if credit { c = 1 }
    if inject { i = 1 }
    C.fv_mac_credit_enable(c,i)
}

func ProbeCreditMetrics() (bool, bool, [3]uint64) {
    var v [5]C.ulonglong
    C.fv_credit_snapshot(&v[0])
    return v[0] == 1, v[1] == 1, [3]uint64{uint64(v[2]),uint64(v[3]),uint64(v[4])}
}

func ProbeGuardMetrics() (bool, uint64, uint64, uint64, uint64, uint64, uint64) {
    var values [7]C.ulonglong
    C.fv_guard_snapshot(&values[0])
    return values[0] == 1, uint64(values[1]), uint64(values[2]), uint64(values[3]),
        uint64(values[4]), uint64(values[5]), uint64(values[6])
}

func SetProbeSpill(enabled bool) {
    var selected C.int
    if enabled { selected = 1 }
    C.fv_mac_spill_enable(selected)
}

func ProbeSpillMetrics() (bool, uint64, uint64, uint64, uint64, uint64, uint64) {
    var values [7]C.ulonglong
    C.fv_spill_snapshot(&values[0])
    return values[0] == 1, uint64(values[1]), uint64(values[2]), uint64(values[3]),
        uint64(values[4]), uint64(values[5]), uint64(values[6])
}
"""
    anchor = "socks.SetProbeQueue(macQueueMode)"
    metrics = replace(inputs[METRICS], anchor, anchor +
                      '\nsocks.SetProbeSpill(macQueueMode == 2 && os.Getenv("FV_MAC_SPILL") == "1")'
                      '\nsocks.SetProbeGuard(macQueueMode == 2 && os.Getenv("FV_MAC_SPILL_GUARD") == "1")'
                      '\nsocks.SetProbeCredit(os.Getenv("FV_MAC_CREDIT") == "1", os.Getenv("FV_MAC_READER_STALL") == "1")'
                      '\nsocks.SetProbePressure64(macQueueMode == 2 && os.Getenv("FV_MAC_PRESSURE64") == "1")')
    anchor = "type desktopVPNRuntimeMetrics struct {"
    declarations = "".join(
        '\nSpill%s %s `json:"spill_%s"`' % (key, "bool" if key == "Enabled" else "uint64", key.lower())
        for key in FIELDS)
    declarations += "".join(
        '\nGuard%s %s `json:"guard_%s"`' % (key, "bool" if key == "Enabled" else "uint64",
                                        "max_ns" if key == "MaxNS" else key.lower())
        for key in GUARD_FIELDS)
    metrics = replace(metrics, anchor, anchor + declarations +
                      '\nFIFOEnabled bool `json:"fifo_enabled"`\nFIFOUsed uint64 `json:"fifo_used"`'
                      '\nFIFORejected uint64 `json:"fifo_rejected"`\nFIFODisposed uint64 `json:"fifo_disposed"`'
                      '\nGuardCredit bool `json:"guard_credit"`\nReaderStall bool `json:"reader_stall"`'
                      '\nReaderNS [3]uint64 `json:"reader_ns"`' +
                      '\nPressure64Enabled bool `json:"pressure64_enabled"`'
                      '\nRead8Buffer bool `json:"read8_buffer"`'
                      '\nRead8Sockets uint64 `json:"read8_sockets"`'
                      '\nRead8Before uint64 `json:"read8_before"`'
                      '\nRead8After uint64 `json:"read8_after"`'
                      '\nRead8Failures uint64 `json:"read8_failures"`'
                      '\nGatherEnabled bool `json:"gather_enabled"`'
                      '\nGatherCalls uint64 `json:"gather_calls"`'
                      '\nGatherJoined uint64 `json:"gather_joined"`'
                      '\nGatherExtra uint64 `json:"gather_extra"`'
                      '\nGatherNS uint64 `json:"gather_ns"`'
                      '\nGatherMax uint64 `json:"gather_max"`')
    anchor = "encoded, err := json.Marshal(snapshot)"
    metrics = replace(metrics, anchor,
        "snapshot.FIFOEnabled, snapshot.FIFOUsed, snapshot.FIFORejected, snapshot.FIFODisposed = socks.ProbeFIFOMetrics()\n" +
        ", ".join("snapshot.Spill" + key for key in FIELDS) + " = socks.ProbeSpillMetrics()\n" +
        ", ".join("snapshot.Guard" + key for key in GUARD_FIELDS) + " = socks.ProbeGuardMetrics()\n" +
        "snapshot.GuardCredit, snapshot.ReaderStall, snapshot.ReaderNS = socks.ProbeCreditMetrics()\n" +
        "snapshot.Read8Buffer, snapshot.Read8Sockets, snapshot.Read8Before, snapshot.Read8After, " +
        "snapshot.Read8Failures = freedom.ProbeRead8Budget()\n" +
        "snapshot.GatherEnabled, snapshot.GatherCalls, snapshot.GatherJoined, snapshot.GatherExtra, " +
        "snapshot.GatherNS, snapshot.GatherMax = freedom.ProbeGather()\n" +
        "snapshot.Pressure64Enabled = socks.ProbePressure64Enabled()\n" + anchor)
    changes = {name: subprocess.check_output(["gofmt"], input=text, text=True)
               for name, text in ((BRIDGE, bridge), (METRICS, metrics))}
    changes[REGISTRY] = code
    for name, text in changes.items():
        (root / name).write_text(text)
