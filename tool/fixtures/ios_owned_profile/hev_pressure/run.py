#!/usr/bin/env python3
"""Compile a host control and optionally the bounded HEV pressure candidate."""
import argparse
import csv
import os
from pathlib import Path
import shutil
import subprocess

from prepare import HERE, copy_source, install, verify


def headers(src):
    task = src / "third-part/hev-task-system"
    lwip = src / "third-part/lwip"
    core = src / "src/core/src"
    inc = [src / "src", src / "src/misc", src / "src/core/include", core, src / "third-part/yaml/include",
           task / "include", task / "src", lwip / "src/include", lwip / "src/ports/include"]
    return ["-I" + str(p) for p in inc]


def check_iphoneos(src, out):
    """Relocatable link of the two actual arm64 units, without host injection."""
    sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
    version = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"], text=True).strip()
    cc = ["xcrun", "--sdk", "iphoneos", "clang", "-O2", "-target", "arm64-apple-ios12.0",
          "-isysroot", sdk, *headers(src)]
    session = "hev-socks5-session-udp"
    writer = "hev-socks5-tunnel"
    output = "_fv_pressure_output"
    active = "_fv_pressure_writer_active"
    getter = "_fv_hev_pressure_stat"
    symbols = {output, active, getter}
    for arm in (0, 1):
        for unit in (session, writer):
            obj = out / f"arm64-{arm}-{unit}.o"
            subprocess.run([*cc, f"-DFV_HEV_PRESSURE={arm}", "-c", src / "src" / f"{unit}.c", "-o", obj],
                           check=True, timeout=60)
    # Other HEV/lwIP objects remain external. Only the pressure interface
    # must resolve here, and each half-enabled pair must have a missing peer.
    with (out / "link-checks.csv").open("w", newline="") as stream:
        rows = csv.writer(stream, lineterminator="\n")
        rows.writerow(["session", "writer", "defined", "unresolved", "pressure_pair"])
        for s, w in ((0, 0), (0, 1), (1, 0), (1, 1)):
            linked = out / f"linked-{s}{w}.o"
            subprocess.run(["xcrun", "--sdk", "iphoneos", "ld", "-r", "-arch", "arm64", "-platform_version",
                            "ios", "12.0", version, "-o", linked, out / f"arm64-{s}-{session}.o",
                            out / f"arm64-{w}-{writer}.o"], check=True, timeout=60)
            defined, unresolved = [
                symbols.intersection(subprocess.check_output(["xcrun", "nm", flag, linked], text=True).splitlines())
                for flag in ("-gjU", "-ju")
            ]
            expected = ({output, getter} if s else set()) | ({active} if w else set())
            missing = set() if s == w else {active if s else output}
            if defined != expected or unresolved != missing:
                raise ValueError(f"Unexpected pressure linkage in {linked.name}")
            rows.writerow([s, w, " ".join(sorted(defined)), " ".join(sorted(unresolved)),
                           "reject" if unresolved else "ok"])


def execute(binary):
    result = subprocess.run([binary], check=True, stdout=subprocess.PIPE, timeout=40)
    rows = list(csv.DictReader(result.stdout.decode().splitlines()))
    if len(rows) != 53 or len({(r["family"], r["case"]) for r in rows}) != len(rows):
        raise ValueError("Missing or repeated scenario")
    return result.stdout, rows


def build_and_run(src, out, variant):
    task = src / "third-part/hev-task-system"
    lwip = src / "third-part/lwip"
    core = src / "src/core/src"
    cc = ["xcrun", "clang", "-O2", "-ftrivial-auto-var-init=pattern", "-DFV_CHANNEL_UNIT_TEST=1",
          *headers(src), "-I" + str(HERE.parent), "-I" + str(out)]
    if variant != "control":
        cc.append(f"-DFV_HEV_PRESSURE={int(variant == 'retry')}")
    obj = out / f"{variant}-udp.o"
    subprocess.run([*cc, "-c", core / "hev-socks5-udp.c", "-o", obj], check=True, timeout=60)
    test = out / "probe.c"
    shutil.copyfile(HERE / "host.c.in", test)
    # Keep the actual netif implementation and native counters. The test
    # provides only tun_fd and an injected Darwin writev implementation.
    c = (src / "src/hev-socks5-tunnel.c").read_text()
    add = c[c.index("static inline void\nhev_stats_add"):c.index("static int\ntask_io_yielder")]
    output = c[c.index("static err_t\nnetif_output_handler"):]
    (out / "netif.inc").write_text(add + output[:output.index("static void\n")])
    binary = out / variant
    subprocess.run([*cc, "-Wl,-dead_strip", test, obj, core / "hev-socks5-misc.c",
                    core / "hev-socks5.c", src / "src/hev-socks5-session.c", src / "src/misc/hev-utils.c",
                    task / "bin/libhev-task-system.a", lwip / "bin/liblwip.a",
                    "-o", binary], check=True, timeout=60)
    raw, rows = execute(binary)
    (out / f"{variant}.csv").write_bytes(raw)
    return rows


def main(source, out, candidate, iphoneos, repeats):
    src = copy_source(source, out)
    out = src.parent
    os.environ.update(TMPDIR=str(out), ZERO_AR_DATE="1")
    for lib in ("hev-task-system", "lwip"):
        with (out / f"{lib}.log").open("w") as log:
            subprocess.run(["make", "-C", src / "third-part" / lib, "-j4", "CC=xcrun clang", "static"],
                           stdout=log, check=True, timeout=120)
    control = build_and_run(src, out, "control")
    if candidate:
        install(src)
        disabled = build_and_run(src, out, "disabled")
        for prior, current in zip(control, disabled):
            if dict(prior, wall_ms="") != dict(current, wall_ms=""):
                raise ValueError("Pressure gate changed control behavior")
        retry = build_and_run(src, out, "retry")
        if [(r["family"], r["case"], r["offered"]) for r in control] != [
                (r["family"], r["case"], r["offered"]) for r in retry]:
            raise ValueError("Different workload")
        if iphoneos:
            check_iphoneos(src, out)
    if repeats:
        arms = ("control", "disabled", "retry") if candidate else ("control",)
        fields = ["iteration", "mode", *(retry if candidate else control)[0]]
        with (out / "repeat.csv").open("w", newline="") as stream:
            log = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            log.writeheader()
            for number in range(1, repeats + 1):
                for arm in arms:
                    _, measurements = execute(out / arm)
                    for row in measurements:
                        log.writerow(dict(row, iteration=number, mode=arm))
    verify(source)
    print(f"Checked {len(control)} scenarios per arm in {out}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--enable", action="store_true", help="Also test the bounded retry arm")
    cli.add_argument("--check-iphoneos", action="store_true", help="Also compile both arm64 patches on and off")
    cli.add_argument("--repeat", type=int, default=0, help="Record extra runs of each arm in repeat.csv")
    args = cli.parse_args()
    if args.check_iphoneos and not args.enable:
        cli.error("--check-iphoneos requires --enable")
    if args.repeat < 0:
        cli.error("--repeat must be nonnegative")
    main(args.source.resolve(strict=True), args.out, args.enable, args.check_iphoneos, args.repeat)
