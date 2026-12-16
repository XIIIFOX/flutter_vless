"""Reproduce the pinned workers and build a diagnostic or clean UDP candidate."""
import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile

from build import BASE, HERE, NATIVE, CANDIDATE_HASH, QUEUE_HASH, check


def diagnostic_source(work):
    src = work/"controlled"
    shutil.copytree(work/"patched", src)
    target = src/"proxy/socks5.go"
    original = check(target.read_bytes(), "d7da52490b205d608ac0468164be624aa0cf06b402c0dc67b5c3b40c720f64a0").decode()
    text = original.replace("DialUDP(*M.Metadata)", "DialUDP(metadata *M.Metadata)")
    text = text.replace("go func() {\n\t\tio.Copy(io.Discard, c)",
        "pc = fixtureSocket(pc, ss.Addr(), metadata)\n\tgo func() {\n\t\tio.Copy(io.Discard, c)")
    if text.count("fixtureSocket(pc,") != 1 or text.count("DialUDP(metadata *M.Metadata)") != 1:
        raise ValueError("Unexpected SOCKS UDP implementation")
    target.write_text(text)
    shutil.copyfile(HERE/"queue.go.in", src/"proxy/fixture_buffer_android.go")
    return src


def build_worker(work, sdk, clean):
    env = dict(os.environ, GOENV="off", GOFLAGS="-modcacherw", GOTOOLCHAIN="local",
               GOWORK="off", GOOS="android", GOARCH="arm64", CGO_ENABLED="1",
               GOAMD64="v1", GOCACHE=str(work/"cache"), GOPATH=str(work/"go"),
               GOMODCACHE=str(work/"mod"), GIT_CEILING_DIRECTORIES=str(work), GOPROXY="off")
    host = {"Darwin": "darwin-x86_64", "Linux": "linux-x86_64"}[platform.system()]
    env["CC"] = str(sdk/"ndk/28.2.13676358/toolchains/llvm/prebuilt"/host/"bin/aarch64-linux-android35-clang")
    for lib, sha in NATIVE.items():
        check((work/"lib/arm64-v8a"/lib).read_bytes(), sha)
    options = []
    if clean:
        # Use the same overlay as the application candidate. No fixture receiver.
        src, overlay = work/"patched", work/"clean-overlay"
        script = HERE.parents[3]/"third_party/tun2socks-udp-queue/prepare.py"
        subprocess.run([sys.executable, "-B", script, "android", src, overlay],
                       env=env, cwd=src, check=True)
        options.append("-overlay=" + str(overlay/"overlay.json"))
    else:
        src = diagnostic_source(work)
    exe = work/("libcandidate.so" if clean else "libqueue.so")
    subprocess.run(["go", "build", *options, "-mod=readonly", "-buildvcs=false", "-buildmode=pie",
                    "-trimpath", "-ldflags", "-s -w", "-o", exe, "."], cwd=src, env=env, check=True)
    subprocess.run(["go", "mod", "verify"], cwd=src, env=env, check=True)
    check(exe.read_bytes(), CANDIDATE_HASH if clean else QUEUE_HASH)
    return exe


def rebuild(maven, output, sdk, clean):
    spec = importlib.util.spec_from_file_location("tcp_builder", BASE/"build.py")
    tcp = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tcp)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp).resolve()
        tcp.build(work/"repro.apk", sdk, work, maven)
        payload = build_worker(work, sdk, clean).read_bytes()
        with output.open("xb") as f:
            f.write(payload)
        print(output.name, hashlib.sha256(payload).hexdigest())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--maven", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--candidate", action="store_true", help="Build the clean, budgeted UDP overlay")
    args = parser.parse_args()
    rebuild(args.maven.resolve(), args.out.resolve(), Path(os.environ["ANDROID_HOME"]).resolve(), args.candidate)
