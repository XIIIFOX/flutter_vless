"""Build the ordinary Android VPN worker without changing the module cache."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile

from forwarder import PIN, GV, GV_SUM, HERE, apply_patch

ANDROID = HERE.parents[2] / "packages/flutter_vless_android/android"
RUNTIME = HERE.parents[2] / "android_runtime/xray_android"
WORKERS = RUNTIME / "src/main/jniLibs"
TARGETS = {
    "arm64-v8a": ("arm64", "aarch64-linux-android"),
    "armeabi-v7a": ("arm", "armv7a-linux-androideabi"),
    "x86": ("386", "i686-linux-android"),
    "x86_64": ("amd64", "x86_64-linux-android"),
}


def build(work, ndk, output, check):
    host = {"Darwin": "darwin-x86_64", "Linux": "linux-x86_64"}[platform.system()]
    tools = ndk.resolve() / "toolchains/llvm/prebuilt" / host / "bin"
    if "Pkg.Revision = 28.2.13676358" not in (ndk / "source.properties").read_text():
        raise ValueError("Expected NDK 28.2.13676358")
    env = dict(os.environ, GOENV="off", GOFLAGS="-modcacherw", GOTOOLCHAIN="local",
               GOWORK="off", GIT_CEILING_DIRECTORIES=str(work), GOMODCACHE=str(work / "mod"),
               GOARM="7", GOAMD64="v1", GOARM64="v8.0", GO386="sse2", CGO_ENABLED="1",
               GOOS="android", GOARCH="arm64", CC=str(tools / "aarch64-linux-android23-clang"))

    def run(*cmd, cwd=work):
        return subprocess.check_output(cmd, cwd=cwd, env=env, text=True)

    def module(spec, digest):
        info = json.loads(run("go", "mod", "download", "-json", spec))
        if info["Sum"] != digest or info["Version"] != spec.split("@")[1]:
            raise ValueError(f"Unverified module: {spec}")
        return Path(info["Dir"])

    if run("go", "env", "GOVERSION").strip() != "go1.26.3":
        raise ValueError("Expected Go 1.26.3")
    src, gv = work / "tun2socks", work / "gvisor"
    shutil.copytree(module(PIN["module"] + "@" + PIN["module_version"], PIN["module_sum"]),
                    src, copy_function=shutil.copyfile)
    shutil.copytree(module("gvisor.dev/gvisor@" + GV, GV_SUM), gv, copy_function=shutil.copyfile)
    apply_patch(gv, env)
    run("go", "mod", "edit", "-replace=gvisor.dev/gvisor=../gvisor", cwd=src)
    # Share FD ownership and the strict local SOCKS parser, without any preview
    # engine, UDP, DNS, routing, diagnostics or test-server changes.
    shared = HERE.parent / "overlay/main/nativepreview"
    shutil.copyfile(HERE / "main_linux.go", src / "main.go")
    for name in ("private_linux.go", "policy.go"):
        shutil.copyfile(shared / name, src / name)
    run("go", "list", "-mod=readonly", "-deps", ".", cwd=src)
    run("go", "mod", "verify", cwd=src)
    env["GOPROXY"] = "off"
    digests = {}
    for abi, (arch, triple) in TARGETS.items():
        env.update(GOARCH=arch, CC=str(tools / (triple + "23-clang")))
        path = work / abi / "libtun2socks.so"
        path.parent.mkdir()
        run("go", "build", "-mod=readonly", "-buildvcs=false", "-trimpath", "-buildmode=pie",
            "-ldflags", "-s -w -buildid= -linkmode=external -extldflags=-Wl,-z,max-page-size=16384",
            "-o", path, ".", cwd=src)
        loads = [line.split() for line in run(tools / "llvm-readelf", "-Wl", path).splitlines()
                 if line.lstrip().startswith("LOAD ")]
        if not loads or any(int(line[-1], 16) != 16384 for line in loads):
            raise ValueError(f"Unexpected ELF alignment: {abi}")
        digests[abi] = hashlib.sha256(path.read_bytes()).hexdigest()
        print(abi, digests[abi], flush=True)
    for abi in TARGETS:
        path = output / abi / "libtun2socks.so"
        if check:
            if hashlib.sha256(path.read_bytes()).hexdigest() != digests[abi]:
                raise ValueError(f"Rebuild does not match {abi}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(work / abi / path.name, path)
    manifest = ANDROID / "tun2socks.sha256.json"
    if check and json.loads(manifest.read_text()) != digests:
        raise ValueError("Worker checksums do not match")
    runtime_manifest = RUNTIME / "runtime-inputs.sha256.json"
    inputs = json.loads(runtime_manifest.read_text())
    for abi, digest in digests.items():
        key = f"jniLibs/{abi}/libtun2socks.so"
        if check and inputs[key] != digest:
            raise ValueError(f"Runtime manifest differs for {abi}")
        inputs[key] = digest
    if not check and output == WORKERS:
        runtime_manifest.write_text(json.dumps(inputs, indent=2) + "\n")
        manifest.write_text(json.dumps(digests, indent=2) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ndk", type=Path, default=os.getenv("ANDROID_NDK_HOME"))
    parser.add_argument("--output", type=Path, default=WORKERS)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not args.ndk:
        parser.error("Set ANDROID_NDK_HOME")
    with tempfile.TemporaryDirectory(prefix="android-worker-") as tmp:
        build(Path(tmp).resolve(), args.ndk, args.output.resolve(), args.check)
