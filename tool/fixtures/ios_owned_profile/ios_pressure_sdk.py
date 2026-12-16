"""Install bounded queue admission into an isolated grouped iOS test SDK."""
import hashlib
from pathlib import Path
import subprocess
import sys

from connected_peer import METRICS, replace

HERE = Path(__file__).resolve().parent
BRIDGE = "Core/proxy/socks/fixture_channels_ios"
PINS = {
    BRIDGE + ".c": "cbee9be5ae1fca39c3e7b619f28d5806102857aa562c7ec56f3597c508f32d7e",
    BRIDGE + ".go": "414b81a820b94e86532aa6d0ae42c9c4767ed12590437e86d6b93164c77c1f0e",
    METRICS: "63e580e058350f07e0608fa5bf8b5e9fcc01629c1f6b8416ba2a753cc094ac69",
}
FIELDS = ("Waits", "Resumed", "Expired", "Cancelled", "Rejected")


def registry(source):
    source = replace(source, "unsigned disabled, confirmed, pending;",
                     "unsigned disabled, confirmed, pending, exhausted;")
    anchor = "static uint16_t fv_port("
    source = replace(source, anchor, (HERE / "ios_pressure.c.in").read_text() + "\n" + anchor)
    for anchor in ("    fv.in_use--;", "            s->confirmed = 1;", "            s->state = FV_IDLE;"):
        pad = anchor[:len(anchor) - len(anchor.lstrip())]
        source = replace(source, anchor, anchor + f"\n{pad}s->exhausted = 0;\n{pad}fv_ios_notify();")
    source = replace(source, "        if (s->tx && s->rx) fv.stats[FV_ACTIVE]--;",
                     "        fv_ios_notify();\n        if (s->tx && s->rx) fv.stats[FV_ACTIVE]--;")
    source = replace(source, "    if (!s->disabled) fv.stats[FV_FALLBACK]++;",
                     "    fv_ios_notify();\n    if (!s->disabled) fv.stats[FV_FALLBACK]++;")
    # A group can refill a shared slot without calling the scalar offer.
    source = replace(source, "    s->count += count;", "    if (count) s->exhausted = 0;\n    s->count += count;")
    source = replace(source, "int fv_tx_push(uint64_t token, const void *buf, size_t len)",
                     "int fv_ios_offer(uint64_t token, const void *buf, size_t len, int retry)")
    source = replace(source, "    if (s->disabled) goto end;", """    if (retry && (!s->rx || s->disabled)) {
        result = -1;
        goto end;
    }
    if (s->disabled) goto end;""")
    source = replace(source, """    if (s->state == FV_DRAIN || s->state == FV_HEAD) {
        if (s->count == FV_PER_PAIR || fv.in_use == FV_POOL) {
            fv_fallback(s);
            goto end;
        }""", """    result = fv_ios_admit(s, retry);
    if (result != 1) goto end;
    result = 0;
    if (fv_ios_queues(s)) {""")
    source = replace(source, """        /* No enqueue until a complete native reply has been matched. Count
         * simultaneous startup packets so none can be overtaken by a batch. */""",
                     """        /* Each batch starts with one native head. A startup mismatch
         * discards the withheld tail before it can reach the reader. */""")
    return source


def bridge(source):
    source = replace(source, "extern int fv_tx_push(uint64_t, const void *, size_t);",
                     """extern int fv_ios_offer(uint64_t, const void *, size_t, int);
extern void fv_ios_pressure_stats(unsigned long long *);""")
    source = replace(source, '"sync/atomic"', '"sync/atomic"\n"syscall"')
    source = replace(source, "var n C.int\n\tif ch.token != 0 {", "var n C.int\n token := ch.token\n if token != 0 {")
    source = replace(source, """n = C.fv_tx_push(ch.token, unsafe.Pointer(unsafe.SliceData(payload)), C.size_t(len(payload)))
	}
	ch.mu.Unlock()
	switch n {""", """n = C.fv_ios_offer(token, unsafe.Pointer(unsafe.SliceData(payload)), C.size_t(len(payload)), 0)
    }
    ch.mu.Unlock()
    // Keep ch.send for ordering, allow Close to cancel the wait.
    if n == 2 {
        n = C.fv_ios_offer(token, unsafe.Pointer(unsafe.SliceData(payload)), C.size_t(len(payload)), 1)
    }
    switch n {
    case -2:
        return 0, syscall.ENOBUFS""")
    return source + """
func ProbePressureMetrics() (uint64, uint64, uint64, uint64, uint64) {
    var counts [5]C.ulonglong
    C.fv_ios_pressure_stats(&counts[0])
    return uint64(counts[0]), uint64(counts[1]), uint64(counts[2]), uint64(counts[3]), uint64(counts[4])
}
"""


def install(root):
    root = root.resolve(strict=True)
    originals = {}
    for name, digest in PINS.items():
        file = root / name
        if (file.resolve(strict=True) != file or not file.is_file() or file.stat().st_nlink != 1
                or hashlib.sha256(file.read_bytes()).hexdigest() != digest):
            raise ValueError(f"Expected fresh grouped iOS source {name}")
        originals[name] = file.read_text()
    anchor = "type desktopVPNRuntimeMetrics struct {"
    fields = "".join('\nQueuePressure%s uint64 `json:"queue_pressure_%s"`' % (k, k.lower()) for k in FIELDS)
    metrics = replace(originals[METRICS], anchor, anchor + fields)
    anchor = "encoded, err := json.Marshal(snapshot)"
    metrics = replace(metrics, anchor, ", ".join("snapshot.QueuePressure" + k for k in FIELDS)
                      + " = socks.ProbePressureMetrics()\n" + anchor)
    files = {BRIDGE + ".go": bridge(originals[BRIDGE + ".go"]), METRICS: metrics}
    out = {k: subprocess.check_output(["gofmt"], input=v, text=True) for k, v in files.items()}
    out[BRIDGE + ".c"] = registry(originals[BRIDGE + ".c"])
    for name, code in out.items():
        (root / name).write_text(code)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass a freshly generated grouped iOS fixture routing tree")
    install(Path(sys.argv[1]))
