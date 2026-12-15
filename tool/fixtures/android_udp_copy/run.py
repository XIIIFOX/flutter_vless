"""Isolated Go benchmark. No live sockets, module downloads or edits to inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PIN = json.loads((HERE.parents[2] / "third_party/tun2socks-native/pin-manifest.json").read_text())


def extract(text, start):
    if text.count(start) != 1:
        raise ValueError(f"Unexpected declaration: {start}")
    pos = text.index(start)
    return text[pos:text.index("\n}", pos) + 2] + "\n"


def staged_source(dest, source):
    files = {}
    for path, expected in PIN["upstream_sha256"].items():
        data = (source / path).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError(f"Input does not match the pinned {path}")
        files[path] = data.decode()
    # Limit the dependency graph to the method, its actual decoder and the
    # standard library. No proxy engine, dialer, credentials or fd are required.
    transport = files["transport/socks5/socks5.go"]
    directory = dest / "transport/socks5"
    directory.mkdir(parents=True)
    types = transport[transport.index("type Atyp ="):transport.index("\n)", transport.index("type Atyp =")) + 2]
    fragments = [types, "type Addr []byte"] + [extract(transport, prefix) for prefix in (
        "func (a Addr) Valid(", "func (a Addr) UDPAddr(", "func SplitAddr(", "func DecodeUDPPacket(")]
    (directory / "decode.go").write_text(
        'package socks5\nimport ("net"; "encoding/binary"; "bytes"; "errors")\n' + "\n".join(fragments))
    proxy = files["proxy/socks5.go"]
    original = extract(proxy, "func (pc *socksPacketConn) ReadFrom(")
    (dest / "proxy").mkdir()
    path = dest / "proxy/socks5.go"
    path.write_text(proxy)
    # Exact SHA-256 above and a whole-file comparison below bound the one-line diff.
    subprocess.run(["git", "apply", "--unidiff-zero", str(HERE / "received-length.patch")], cwd=dest, check=True)
    candidate = extract(path.read_text(), "func (pc *socksPacketConn) ReadFrom(")
    if candidate == original or path.read_text().replace("DecodeUDPPacket(b[:n])", "DecodeUDPPacket(b)") != proxy:
        raise ValueError("The method must differ only in the length passed to DecodeUDPPacket")
    path.unlink()
    (dest / "reader_test.go").write_text(
        'package proxy\nimport ("net"; "fmt"; "local.test/udpcopy/transport/socks5")\n'
        + extract(proxy, "type socksPacketConn struct {") + candidate
        + "type originalPacketConn socksPacketConn\n"
        + original.replace("*socksPacketConn", "*originalPacketConn")
        + """
func newReader(src net.PacketConn, bounded bool) reader {
    if bounded { return &socksPacketConn{PacketConn: src} }
    return &originalPacketConn{PacketConn: src}
}
""")


def android_compile(root, env):
    ndk = Path(os.environ.get("ANDROID_NDK_HOME", Path.home() / "Library/Android/sdk/ndk/28.2.13676358"))
    tools, = (ndk / "toolchains/llvm/prebuilt").glob("*/bin")
    for arch, target in (("amd64", "x86_64"), ("arm64", "aarch64")):
        cc = tools / f"{target}-linux-android21-clang"
        print(f"Compile only: android/{arch}, {cc}", flush=True)
        subprocess.run(["go", "test", "-c", "-buildmode=pie", "-trimpath",
                        "-ldflags=-s -w -buildid= -linkmode=external -extldflags '-Wl,-z,max-page-size=16384'",
                        "-o", str(root / f"test-{arch}")],
                       env=dict(env, CGO_ENABLED="1", GOOS="android", GOARCH=arch, CC=str(cc)), cwd=root, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Local copy of the exact pinned upstream checkout")
    parser.add_argument("--android-build-check", action="store_true")
    parser.add_argument("--android-output", type=Path,
                        help="Save the two standalone test binaries in a new directory without launching them")
    parser.add_argument("--check-only", action="store_true", help="Run the correctness checks without benchmarking")
    args = parser.parse_args()
    env = dict(os.environ, GOTOOLCHAIN="local", GOWORK="off", GOFLAGS="", GOENV="off",
               GOPROXY="off", GOSUMDB="off", GOTELEMETRY="off")
    with tempfile.TemporaryDirectory(prefix="udp-copy-") as work:
        root = Path(work)
        (root / "go.mod").write_text("module local.test/udpcopy\n\ngo 1.25\n")
        shutil.copyfile(HERE / "copy_test.go", root / "copy_test.go")
        if args.source:
            print("Pinned methods", PIN["commit"], "(exact files)", flush=True)
            staged_source(root, args.source)
        else:
            print("Standalone synthetic cost model (no upstream code)", flush=True)
            shutil.copyfile(HERE / "model_test.go", root / "model_test.go")
        subprocess.run(["go", "version"], cwd=root, env=env, check=True)
        if args.android_build_check or args.android_output:
            android_compile(root, env)
        if args.android_output:
            args.android_output.mkdir()
            for name in ("test-amd64", "test-arm64"):
                shutil.copyfile(root / name, args.android_output / name)
        command = ["go", "test", "-trimpath", "-cpu=1", "-v"]
        if not args.check_only:
            command += ["-bench=BenchmarkDatagram", "-benchmem", "-benchtime=250ms", "-count=3"]
        result = subprocess.run(command, cwd=root, env=env, stdout=subprocess.PIPE, text=True)
        print(result.stdout)
        if result.returncode:
            sys.exit(result.returncode)
        if not args.check_only:
            for family in ("IPv4", "IPv6"):
                for label in ("original", "bounded"):
                    pattern = rf"^BenchmarkDatagram/{family}/[1-4]-{label}(?:-1)?\s+\d+\s+([0-9.]+)\s+ns/op"
                    values = list(map(float, re.findall(pattern, result.stdout, re.M)))
                    if len(values) != 6:
                        raise ValueError(f"Incomplete benchmark for {family} {label}")
                    print(f"{family} {label} median {statistics.median(values):.2f} ns/op "
                          f"[{min(values):.2f}, {max(values):.2f}], n={len(values)}")


if __name__ == "__main__":
    main()
