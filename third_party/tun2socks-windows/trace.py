#!/usr/bin/env python3
"""Build Windows UDP diagnostic workers with the normal and stress-only Wintun rings."""
import argparse
import json
from pathlib import Path
import shutil

import build as base

HERE = Path(__file__).resolve().parent
TUNNEL = "tunnel/udp.go"
IO = "core/device/iobased/endpoint.go"
WG = "vendor/golang.zx2c4.com/wireguard/tun/tun_windows.go"
TRACE = "fvtrace/fvtrace.go"
PINS = {
    **base.PIN,
    IO: "21073093b46b5638dc23bbab6448d541e478151f7d6de655c6ea8576c87a42e0",
    WG: "17bf249a5438f1850ec2aced69b5d1af745129d5194f161373420df19df6e199",
    "vendor/gvisor.dev/gvisor/pkg/tcpip/link/channel/channel.go":
        "8c1ae6b1da82c3e69cefaad66eeb4c60cb11a2162cdce50bec7e7c4d29dd2b20",
    "vendor/gvisor.dev/gvisor/pkg/tcpip/stack/nic.go":
        "7d6ca65e1075ce7fa0594978db5feac841fc197ba99a7b49e2d8d9e307a049c7",
}
RINGS = {"trace": 0x800000, "trace-small": 0x100000}
# Overlaying a dependency in GOMODCACHE is not permitted. Vendor into the
# disposable module copy and overlay precisely one verified dependency file.
FLAGS = ["-mod=vendor", *base.FLAGS[1:]]
IMPORT = 'import (\n\t"' + base.MODULE + '/fvtrace"\n'


def replace(source, old, new):
    base.check(source.count(old) == 1, "Changed Go instrumentation site: " + old)
    return source.replace(old, new)


def instrument(path, text):
    text = replace(text, "import (\n", IMPORT)
    if path == base.SOURCE:
        text = replace(text, """	addr, payload, err := socks5.DecodeUDPPacket(b[:n])
	if err != nil {""", """	id := fvtrace.Socks(b[:n])
	fvtrace.Mark(fvtrace.SocksRead, id)
	addr, payload, err := socks5.DecodeUDPPacket(b[:n])
	if err != nil {
		fvtrace.Mark(fvtrace.DecodeError, id)""")
        text = replace(text, "if udpAddr == nil {", """if udpAddr == nil {
		fvtrace.Mark(fvtrace.DecodeError, id)""")
        return replace(text, "copy(b, payload)", """copy(b, payload)
	fvtrace.Mark(fvtrace.SocksDecoded, fvtrace.Datagram(udpAddr, b[:len(payload)]))""")
    if path == TUNNEL:
        text = replace(text, "n, _, err := src.ReadFrom(buf)", "n, from, err := src.ReadFrom(buf)")
        text = replace(text, """if _, err = dst.WriteTo(buf[:n], to); err != nil {""",
                       """id := uint32(fvtrace.Ignore)
		if to == nil {
			id = fvtrace.Datagram(from, buf[:n])
			fvtrace.Mark(fvtrace.GvisorWrite, id)
		}
		written, err := dst.WriteTo(buf[:n], to)
		if id != fvtrace.Ignore {
			if err != nil || written != n {
				fvtrace.Mark(fvtrace.GvisorError, id)
			} else {
				fvtrace.Mark(fvtrace.GvisorOK, id)
			}
		}
		if err != nil {""")
        return replace(text, "if from != nil && from.String() != pc.dst {",
                       """if from != nil && from.String() != pc.dst {
			fvtrace.Mark(fvtrace.NatDrop, fvtrace.Datagram(from, p[:n]))""")
    if path == IO:
        return replace(text, "if _, err := e.rw.Write(buf.Flatten()); err != nil {",
                       """frame := buf.Flatten()
	id := fvtrace.IPv6(frame[e.offset:])
	fvtrace.Mark(fvtrace.IOWrite, id)
	if _, err := e.rw.Write(frame); err != nil {
		fvtrace.Mark(fvtrace.IOError, id)""")
    base.check(path == WG, "Unexpected instrumentation path")
    text = replace(text, "packet, err := tun.session.AllocateSendPacket(packetSize)",
                   """id := fvtrace.BeforeWire(buf[offset:])
		packet, err := tun.session.AllocateSendPacket(packetSize)""")
    text = replace(text, "tun.session.SendPacket(packet)", """tun.session.SendPacket(packet)
			fvtrace.AfterWire(fvtrace.RingSent, id, buf[offset:])""")
    text = replace(text, "return i, os.ErrClosed", """fvtrace.AfterWire(fvtrace.RingError, id, buf[offset:])
			return i, os.ErrClosed""")
    text = replace(text, "case windows.ERROR_BUFFER_OVERFLOW:", """case windows.ERROR_BUFFER_OVERFLOW:
			fvtrace.AfterWire(fvtrace.RingOverflow, id, buf[offset:])""")
    return replace(text, 'return i, fmt.Errorf("Write failed: %w", err)',
                   """fvtrace.AfterWire(fvtrace.RingError, id, buf[offset:])
			return i, fmt.Errorf("Write failed: %w", err)""")


def check_source(src):
    for path, digest in PINS.items():
        base.check(base.sha(src / path) == digest, "Changed pinned source: " + path)
    base.check(base.sha(src.parent / "socks5.go") == base.APPLIED, "Changed read boundary overlay")


def overlays(src):
    check_source(src)
    work = src.parent
    base.check(not (src / "fvtrace").exists(), "Diagnostic package collision")
    (src / "fvtrace").mkdir()
    mapping = {TRACE: "../fvtrace.go"}
    for name in ("fvtrace.go", "fvtrace_test.go"):
        (work / name).write_bytes((HERE / (name + ".in")).read_bytes().replace(b"\r\n", b"\n"))
    for path in (base.SOURCE, TUNNEL, IO, WG):
        original = work / "socks5.go" if path == base.SOURCE else src / path
        out = "trace-" + Path(path).name
        (work / out).write_bytes(instrument(path, original.read_bytes().decode()).encode())
        mapping[path] = "../" + out
    normal = "wt.StartSession(0x800000) // Ring capacity, 8 MiB"
    wg = (src / mapping[WG]).read_bytes().decode()
    base.check(wg.count(normal) == 1, "Unexpected Wintun ring")
    tests = {**mapping, "fvtrace/fvtrace_test.go": "../fvtrace_test.go",
             "proxy/udp_read_test.go": "../udp_read_test.go"}
    base.write_json(work / "trace-test.json", {"Replace": tests})
    base.write_json(work / "trace.json", {"Replace": mapping})
    small = replace(wg, normal, "wt.StartSession(0x100000) // Stress only, 1 MiB")
    (work / "small.go").write_bytes(small.encode())
    base.write_json(work / "trace-small.json", {"Replace": {**mapping, WG: "../small.go"}})


def overlay_hashes(src):
    result = {}
    for key in (*RINGS, "trace-test"):
        path = src.parent / (key + ".json")
        mapping = json.loads(path.read_bytes())["Replace"]
        result[key] = {"sha256": base.sha(path), "files": {p: base.sha(src / f) for p, f in mapping.items()}}
    return result


def verify_tests(src, env):
    tests = base.run(["go", "test", "-mod=vendor", "-vet=off", "-overlay=../trace-test.json",
                      "-count=1", "-v", "-run=^TestFV", "./proxy", "./fvtrace"], src, env)
    for name in ("ReadBoundary", "ReadAlternating", "Trace", "RingModel", "GVisorQueue"):
        base.check("--- PASS: TestFV" + name + " " in tests, "Missing test " + name)
    print("Candidate boundary, tagged counters, trace reader and synthetic ring checks passed.", flush=True)


def compile_workers(src, env):
    hashes = {}
    for name in RINGS:
        output = src.parent / (name + ".exe")
        hashes[name] = base.compile_worker(src, env, output, [*FLAGS, "-overlay=../" + name + ".json"])
    base.check(len(set(hashes.values())) == len(RINGS), "Wintun control did not change")
    return hashes


def produce(output):
    output = output.absolute()
    with base.workspace(output, vendor=True) as (src, env, _):
        work = src.parent
        overlays(src)
        overlays_before = overlay_hashes(src)
        verify_tests(src, env)
        hashes = compile_workers(src, env)
        check_source(src)
        base.run(["go", "mod", "verify"], src, env)
        base.check(overlay_hashes(src) == overlays_before, "Changed diagnostic overlay")
        manifest = dict(success=True, published=False, module=base.MODULE, go_version=base.GO,
                        source_version=base.VERSION, source_commit=base.COMMIT, module_sum=base.SUM,
                        go_mod_sum=base.MOD_SUM, source_sha256=PINS[base.SOURCE], applied_sha256=base.APPLIED,
                        pins=PINS, overlays=overlays_before, flags=FLAGS, ring_bytes=RINGS, sha256=hashes)
        output.mkdir(parents=True)
        for name in RINGS:
            path = output / name / "tun2socks.exe"
            path.parent.mkdir()
            shutil.copyfile(work / (name + ".exe"), path)
            base.check(base.sha(path) == hashes[name], "Copied binary checksum mismatch")
        base.write_json(output / "manifest.json", manifest)
        base.check(json.loads((output / "manifest.json").read_bytes()) == manifest, "Manifest mismatch")
        print("Windows amd64 diagnostic SHA-256", hashes)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    produce(parser.parse_args().output)
