#!/usr/bin/env python3
"""Build a test-only ARM64 APK. Does not start or configure an emulator."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(HERE.parent))
from run import PIN, GV, check_sources, BEFORE, AFTER


VERSION = "26.11.9-protect2"
# Consumer f5ed9874, example/android/gradle/verification-metadata.xml.
PUBLISHED = {
    "aar": "a609a972b55229026980b1be45fa7b94f83ece1f9db243085df5d75c38cb6b50",
    "pom": "716da3511ff9d7f5f0e18695a0d003495b83fc9e7c0ec0ad80b0114357f21ea3",
}


def published_xray(directory, tun):
    """Use only the pinned Maven payload, never the older source-tree Xray."""
    import io
    files = {}
    for suffix, expected in PUBLISHED.items():
        payload = (directory / f"xray-android-{VERSION}.{suffix}").read_bytes()
        if hashlib.sha256(payload).hexdigest() != expected:
            raise ValueError(f"Unverified Maven {suffix}")
        files[suffix] = payload
    with zipfile.ZipFile(io.BytesIO(files["aar"])) as aar:
        if aar.read("jni/arm64-v8a/libtun2socks.so") != tun:
            raise ValueError("Published tun2socks differs from verified fixture control")
        return aar.read("jni/arm64-v8a/libxray.so")


def build(dest, sdk, work, maven=None):
    tools = sdk / "build-tools/35.0.0"
    android = sdk / "platforms/android-35/android.jar"
    host = {"Darwin": "darwin-x86_64", "Linux": "linux-x86_64"}[platform.system()]
    ndk = sdk / "ndk/28.2.13676358/toolchains/llvm/prebuilt" / host
    cc = ndk / "bin/aarch64-linux-android35-clang"
    env = dict(os.environ, GOENV="off", GOFLAGS="-modcacherw", GOTOOLCHAIN="local",
               GOWORK="off", GOOS="android", GOARCH="arm64", CGO_ENABLED="1",
               GOAMD64="v1", CC=str(cc), GOCACHE=str(work / "cache"),
               GOPATH=str(work / "go"), GOMODCACHE=str(work / "mod"),
               GIT_CEILING_DIRECTORIES=str(work), GOPRIVATE="", GONOPROXY="none",
               GONOSUMDB="none", GOSUMDB="sum.golang.org", GOPROXY="https://proxy.golang.org")

    def cmd(*args, cwd=work, capture=False):
        result = subprocess.run(args, cwd=cwd, env=env, text=True, check=True,
                                stdout=subprocess.PIPE if capture else None)
        return result.stdout

    def module(spec, digest):
        info = json.loads(cmd("go", "mod", "download", "-json", spec, capture=True))
        if info["Sum"] != digest or info["Version"] != spec.split("@")[1]:
            raise ValueError(f"unexpected module: {spec}")
        return Path(info["Dir"])

    cmd("go", "version")
    src = module(PIN["module"] + "@" + PIN["module_version"], PIN["module_sum"])
    gv = module("gvisor.dev/gvisor@" + GV, "h1:dYE7x98x3StwL1Ezt6vtZmfIMupziz7CPhivLZxAFA8=")
    candidate = work / "gvisor"
    shutil.copytree(gv, candidate, copy_function=shutil.copyfile)
    check_sources(candidate, BEFORE)
    cmd("git", "apply", "--unidiff-zero", HERE.parent / "gvisor-forwarder-timewait.patch", cwd=candidate)
    check_sources(candidate, AFTER)

    lib = work / "lib/arm64-v8a"
    lib.mkdir(parents=True)
    artifact = ROOT / "android_runtime/xray_android"
    binary = "jniLibs/arm64-v8a/libtun2socks.so"
    published = artifact / "src/main" / binary
    expected = json.loads((artifact / "runtime-inputs.sha256.json").read_text())[binary]
    if hashlib.sha256(published.read_bytes()).hexdigest() != expected:
        raise ValueError("published ARM64 worker does not match the manifest")
    shutil.copyfile(published, lib / "libpublished.so")
    if maven is not None:
        (lib / "libxray.so").write_bytes(published_xray(maven, published.read_bytes()))
    for arm in ("stock", "patched"):
        path = work / arm
        shutil.copytree(src, path, copy_function=shutil.copyfile)
        shutil.copyfile(HERE / "fixture.go.in", path / "fixture_android.go")
        main = path / "main.go"
        text = main.read_text()
        if text.count("func init() {") != 1 or text.count("engine.Insert(key)") != 1:
            raise ValueError("unexpected tun2socks entry point")
        main.write_text(text.replace("func init() {", 'var fixtureSocket string\nfunc init() {\n flag.StringVar(&fixtureSocket, "sock-path", "", "private emulator socket")')
                        .replace("engine.Insert(key)", "key.Device = fixtureTUN(fixtureSocket)\n engine.Insert(key)"))
        if arm == "patched":
            cmd("go", "mod", "edit", "-replace=gvisor.dev/gvisor=../gvisor", cwd=path)
        out = lib / ("lib" + arm + ".so")
        cmd("go", "build", "-mod=readonly", "-buildvcs=false", "-buildmode=pie",
            "-trimpath", "-ldflags", "-s -w", "-o", out, ".", cwd=path)
        cmd("go", "mod", "verify", cwd=path)
    classes = work / "out"
    classes.mkdir()
    cmd("javac", "--release", "11", "-cp", android, "-d", classes, *sorted(HERE.glob("*.java")))
    cmd(tools / "d8", "--min-api", "29", "--lib", android, "--output", work,
        *sorted(classes.rglob("*.class")))
    cmd(tools / "aapt2", "link", "-I", android, "--manifest", HERE / "AndroidManifest.xml",
        "-o", "unsigned.apk")
    with zipfile.ZipFile(work / "unsigned.apk", "a", compression=zipfile.ZIP_DEFLATED) as apk:
        for entry in [work / "classes.dex", *sorted(lib.glob("*.so"))]:
            apk.write(entry, entry.relative_to(work))
            print(entry.name, hashlib.sha256(entry.read_bytes()).hexdigest())
    cmd(tools / "zipalign", "-p", "-f", "4", "unsigned.apk", "aligned.apk")
    # Use a throwaway local debug signing identity only inside this build.
    cmd("keytool", "-genkeypair", "-noprompt", "-alias", "fixture", "-keyalg", "RSA",
        "-dname", "CN=Emulator Test", "-validity", "2", "-keystore", "test.jks",
        "-storepass", "android", "-keypass", "android")
    cmd(tools / "apksigner", "sign", "--ks", "test.jks", "--ks-pass", "pass:android",
        "--out", "tuple.apk", "aligned.apk")
    cmd(tools / "apksigner", "verify", "tuple.apk")
    with zipfile.ZipFile(work / "tuple.apk") as apk:
        for path in lib.glob("*.so"):
            key = path.relative_to(work).as_posix()
            if apk.namelist().count(key) != 1 or apk.read(key) != path.read_bytes():
                raise ValueError(f"Packaged worker mismatch: {path.name}")
    with dest.open("xb") as f:
        f.write((work / "tuple.apk").read_bytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--maven", type=Path, help="Directory holding pinned Xray AAR and POM")
    parser.add_argument("--sdk", type=Path, default=Path(os.environ.get("ANDROID_HOME", ".")))
    args = parser.parse_args()
    if args.out.exists():
        parser.error("Choose a new APK output path")
    with tempfile.TemporaryDirectory(prefix="android-tuple-") as tmp:
        build(args.out, args.sdk.resolve(), Path(tmp).resolve(), args.maven)
