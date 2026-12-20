"""Build a test-only, instrumented 1 MiB ring with the actual overflow guard."""
import argparse
import json
from pathlib import Path
import shutil

import build as base
import pressure
import trace


def produce(output):
    with base.workspace(output, pressure.GO, vendor=True) as (src, env, _):
        work = src.parent
        trace.overlays(src)
        guarded = pressure.overlays(src, env)
        mapping = json.loads((work / "trace-small.json").read_bytes())["Replace"]
        wg = trace.instrument(trace.WG, (src / guarded[trace.WG]).read_bytes().decode())
        wg = trace.replace(wg, "wt.StartSession(0x800000) // Ring capacity, 8 MiB",
                           "wt.StartSession(0x100000) // Test-only 1 MiB ring")
        wg = trace.replace(wg, "packet, err = tun.fvWaitForSpace(packetSize)", """before := time.Now()
			packet, err = tun.fvWaitForSpace(packetSize)
			outcome := "error"
			if err == windows.ERROR_BUFFER_OVERFLOW {
				outcome = "overflow"
			} else if err == nil {
				outcome = "allocated"
			}
			fvtrace.Waited(id, time.Since(before), outcome)""")
        io = trace.instrument(trace.IO, (src / guarded[trace.IO]).read_bytes().decode())
        counters = (src / mapping[trace.TRACE]).read_bytes().decode()
        counters = trace.replace(counters, "type wireStats struct {",
                                 'type wireStats struct {\n\tWaits []waitEvent `json:"waits"`')
        counters = trace.replace(counters, "out := wireStats{previous71()",
                                 "out := wireStats{waitEvents(), previous71()")
        counters += (trace.HERE / "probe.go.in").read_bytes().decode().replace("\r\n", "\n")
        for key, text in ((trace.WG, wg), (trace.IO, io), (trace.TRACE, counters)):
            (src / mapping[key]).write_bytes(text.encode())
        trace.verify_tests(src, env)
        hashes = {k: base.sha(src / path) for k, path in mapping.items()}
        worker = work / "probe.exe"
        image = base.compile_worker(src, env, worker, [*trace.FLAGS, "-overlay=../trace-small.json"], pressure.GO)
        trace.check_source(src)
        base.run(["go", "mod", "verify"], src, env)
        base.check({k: base.sha(src / path) for k, path in mapping.items()} == hashes, "Probe changed")
        dest = output / "probe" / "tun2socks.exe"
        dest.parent.mkdir(parents=True)
        shutil.copyfile(worker, dest)
        base.check(base.sha(dest) == image, "Copied diagnostic worker differs")
        base.write_json(output / "manifest.json", dict(
            success=True, published=False, module=base.MODULE, go_version=pressure.GO,
            source_version=base.VERSION, source_commit=base.COMMIT, pins=trace.PINS, overlays=hashes,
            source_sha256=trace.PINS[base.SOURCE], applied_sha256=base.APPLIED, queue_slots=pressure.QUEUE,
            ring_bytes={"probe": 1 << 20}, sha256={"probe": image}))
        print("Diagnostic pressure probe SHA-256", image)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    produce(parser.parse_args().output.absolute())
