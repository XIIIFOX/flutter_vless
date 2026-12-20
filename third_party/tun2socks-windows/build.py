#!/usr/bin/env python3
"""Build a test-only pair of Windows UDP workers from the same pinned source."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import statistics
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
MODULE = "github.com/xjasonlyu/tun2socks/v2"
VERSION = "v2.6.0"
COMMIT = "4127937ea7c450a5230b273f406c9410acec2be7"
GO = "go1.23.1"
SUM = "h1:gI9saJT3XgH4e6v9jBuHRLwK7l3aN9YFWec/SsDTDx4="
MOD_SUM = "h1:35AwqxIxnMkfBfT0UJ1Lku7PZm2ZiZJ8sxHyp0gt1yw="
SOURCE = "proxy/socks5.go"
PIN = {
    SOURCE: "f97317b1493819bf36dfdbb83fa425e10cae389898595bf217c72ce453382d9c",
    "transport/socks5/socks5.go": "1db500e8d535127e193cb902078574fd22cb294a5957e211a511fe895a3deb32",
    "buffer/pool.go": "b355e66370ca1e7e8055a2bdf516c1dddb489092d2eb87727fbcdbd2c9e8fa8b",
    "tunnel/udp.go": "5e495cba1261ed99d100abae356edbfa4971e077521e83ce2829327c98b143a3",
    "go.mod": "f119727bf29ad9d76204a7e781a9f23ef7b9734a91f031feb638dcfc3ebf39b7",
    "go.sum": "8d69c51330c8f1a740704e9ea5c651014237891849929f61f44e7588cefbb879",
}
APPLIED = "43c6d09482c77f06983b387db6944c5c255f577a93c4c8dceb1d4f0334839939"
FLAGS = ["-mod=readonly", "-trimpath", "-buildvcs=false", "-ldflags=-s -w -buildid="]
VARIANTS = ("control", "candidate")
ORDER = ("control", "candidate", "candidate", "control") * 2


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, obj):
    path.write_bytes((json.dumps(obj, sort_keys=True) + "\n").encode())


def run(cmd, cwd, env, expect_failure=False):
    p = subprocess.run(cmd, cwd=cwd, env=env, text=True, timeout=360,
                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if expect_failure:
        check(p.returncode == 1 and "--- FAIL: TestFVReadBoundary " in p.stdout
              and "FV_READ_TOUCHED_UNUSED_TAIL" in p.stdout
              and p.stdout.count("--- FAIL:") == 1, "Missing control failure: " + p.stdout[-1200:])
    elif p.returncode:
        raise RuntimeError(f"{cmd[0]} failed ({p.returncode}): {p.stdout[-1500:]}")
    return p.stdout


def check_tree(src):
    for name, expected in PIN.items():
        check(sha(src / name) == expected, "Pinned file changed: " + name)


def prepare(work, env):
    # The temporary main module supplies BOTH checksums before the first fetch.
    (work / "go.mod").write_text(
        f"module test.invalid/windows-udp\n\ngo 1.23.1\n\nrequire {MODULE} {VERSION}\n", encoding="ascii")
    (work / "go.sum").write_text(
        f"{MODULE} {VERSION} {SUM}\n{MODULE} {VERSION}/go.mod {MOD_SUM}\n", encoding="ascii")
    meta = json.loads(run(["go", "mod", "download", "-json", MODULE + "@" + VERSION], work, env))
    check((meta["Path"], meta["Version"], meta["Sum"], meta["GoModSum"]) ==
          (MODULE, VERSION, SUM, MOD_SUM), "Module pin mismatch")
    # Some module proxies omit VCS metadata. The independent go.sum pins are mandatory.
    check(meta.get("Origin", {}).get("Hash", COMMIT) == COMMIT, "Source revision mismatch")
    origin = Path(meta["Dir"]).resolve(strict=True)
    check(origin.is_relative_to(Path(env["GOMODCACHE"])) and not any(p.is_symlink() for p in origin.rglob("*")),
          "Unexpected downloaded source")
    src = work / "src"
    shutil.copytree(origin, src)
    check_tree(src)
    run(["go", "mod", "download"], src, env)
    env["GOPROXY"] = "off"
    run(["go", "mod", "verify"], src, env)
    return src


def overlay(src):
    # Limit the decoder and its overlapping copy to the bytes actually received.
    original = (src / SOURCE).read_bytes()
    patched = original.replace(b"socks5.DecodeUDPPacket(b)", b"socks5.DecodeUDPPacket(b[:n])")
    patched = patched.replace(b"\t// due to DecodeUDPPacket is mutable, record addr length\n", b"")
    patched = patched.replace(b"return n - len(addr) - 3, udpAddr, nil", b"return len(payload), udpAddr, nil")
    work = src.parent
    (work / "socks5.go").write_bytes(patched)
    check(sha(work / "socks5.go") == APPLIED, "Incorrect receive overlay")
    # Relative paths resolve from Go's working directory, also on Windows.
    change = {SOURCE: "../socks5.go"}
    write_json(work / "overlay.json", {"Replace": change})
    test = "udp_read_test.go"
    check(not (src / "proxy" / test).exists(), "Test file collision")
    (work / test).write_bytes((HERE / (test + ".in")).read_bytes().replace(b"\r\n", b"\n"))
    for name in VARIANTS:
        mapping = {"proxy/" + test: "../" + test}
        if name == "candidate":
            mapping.update(change)
        write_json(work / (name + "-test.json"), {"Replace": mapping})


def compare(src, env):
    work = src.parent
    tests = {}
    for name in VARIANTS:
        tests[name] = str(work / (name + ".test.exe"))
        run(["go", "test", "-c", "-vet=off", "-mod=readonly", f"-overlay=../{name}-test.json",
             "-o", tests[name], "./proxy"], src, env)
    run([tests["control"], "-test.run=^TestFVReadBoundary$"], src, env, expect_failure=True)
    passed = run([tests["candidate"], "-test.v", "-test.run=^TestFVRead"], src, env)
    for case in ("Boundary", "Alternating"):
        check("--- PASS: TestFVRead" + case + " " in passed, "Missing candidate regression test")
    print("Reproduced unused-tail copy on control. Candidate passed both read tests.", flush=True)
    results = {name: [] for name in VARIANTS}
    for name in ORDER:
        text = run([tests[name], "-test.cpu=1", "-test.run=^$", "-test.bench=^BenchmarkFVReadIPv6$",
                    "-test.benchtime=300ms"], src, env)
        row = re.search(r"^BenchmarkFVReadIPv6\s+(\d+)\s+([\d.]+) ns/op.*?([0-9]+) B/op\s+(\d+) allocs/op",
                        text, re.MULTILINE)
        check(row and float(row[2]) > 0, "Missing benchmark result")
        results[name].append(dict(iterations=int(row[1]), ns_per_op=float(row[2]),
                                  bytes_per_op=int(row[3]), allocs_per_op=int(row[4])))
    return results


def compile_worker(src, env, exe, flags, version=GO):
    win = dict(env, GOOS="windows", GOARCH="amd64", GOAMD64="v1")
    run(["go", "build", *flags, "-o", str(exe), "."], src, win)
    info = run(["go", "version", "-m", str(exe)], src, env)
    check(info.splitlines()[0].endswith(": " + version) and "\tpath\t" + MODULE + "\n" in info
          and all("\tbuild\t" + k + "\n" in info for k in
                  ("GOOS=windows", "GOARCH=amd64", "CGO_ENABLED=0", "GOAMD64=v1", "-trimpath=true")),
          "Windows executable provenance mismatch")
    return sha(exe)


def compile_pair(src, env):
    hashes = {}
    for name in VARIANTS:
        exe = src.parent / (name + ".exe")
        flags = ["-overlay=../overlay.json"] if name == "candidate" else []
        hashes[name] = compile_worker(src, env, exe, [*FLAGS, *flags])
    check(hashes["control"] != hashes["candidate"], "Overlay not applied")
    return hashes


@contextmanager
def workspace(output, version=GO, vendor=False):
    output = output.absolute()
    check(not output.exists() and not output.is_symlink(), "Use a fresh output directory")
    env = dict(os.environ, GOENV="off", GOFLAGS="", GO111MODULE="on", GOWORK="off",
               GOTOOLCHAIN="local", CGO_ENABLED="0", GOEXPERIMENT="")
    for key in ("GOOS", "GOARCH", "GOAMD64"):
        env.pop(key, None)
    with tempfile.TemporaryDirectory(prefix="fv-wudp-") as tmp:
        work = Path(tmp).resolve()
        host = json.loads(run(["go", "env", "-json", "GOVERSION", "GOHOSTOS", "GOHOSTARCH",
                               "GOMODCACHE"], work, env))
        check(host["GOVERSION"] == version, f"Require {version} in PATH, found {host['GOVERSION']}")
        check(not output.resolve().is_relative_to(Path(host["GOMODCACHE"]).resolve()),
              "Do not write inside the module cache")
        env.update(GOPATH=str(work / "gopath"), GOMODCACHE=str(work / "mod"), GOCACHE=str(work / "build"))
        proxy = env.get("GOPROXY", "")
        if not proxy.startswith("file://") or "," in proxy or "|" in proxy:
            env["GOPROXY"] = "https://proxy.golang.org"
        src = prepare(work, env)
        overlay(src)
        if vendor:
            # Go overlays cannot replace files inside the module cache.
            src.chmod(src.stat().st_mode | stat.S_IWUSR)
            run(["go", "mod", "vendor"], src, env)
        yield src, env, host


def build(output):
    output = output.absolute()
    with workspace(output) as (src, env, host):
        work = src.parent
        overlay_hash = sha(work / "overlay.json")
        samples = compare(src, env)
        hashes = compile_pair(src, env)
        check_tree(src)
        check(sha(work / "socks5.go") == APPLIED and sha(work / "overlay.json") == overlay_hash,
              "Overlay changed during the build")
        run(["go", "mod", "verify"], src, env)
        medians = {k: statistics.median(v["ns_per_op"] for v in rows) for k, rows in samples.items()}
        manifest = dict(success=True, published=False, module=MODULE, go_version=GO,
                        source_version=VERSION, source_commit=COMMIT, module_sum=SUM, go_mod_sum=MOD_SUM,
                        source_sha256=PIN[SOURCE], applied_sha256=sha(work / "socks5.go"),
                        overlay_sha256=overlay_hash, pins=PIN,
                        regression_sha256=sha(work / "udp_read_test.go"), flags=FLAGS, sha256=hashes,
                        benchmark_host=host["GOHOSTOS"] + "/" + host["GOHOSTARCH"],
                        benchmark_order=ORDER, benchmarks=samples, median_ns_per_op=medians)
        output.mkdir(parents=True)
        for name in VARIANTS:
            path = output / name / "tun2socks.exe"
            path.parent.mkdir()
            shutil.copyfile(work / (name + ".exe"), path)
            check(sha(path) == hashes[name], "Copied binary checksum mismatch")
        write_json(output / "manifest.json", manifest)
        check(json.loads((output / "manifest.json").read_bytes())["sha256"] == hashes,
              "Manifest checksum mismatch")
        print("Windows amd64 SHA-256", hashes)
        print("Host ReadFrom median ns/op", medians)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    build(parser.parse_args().output)
