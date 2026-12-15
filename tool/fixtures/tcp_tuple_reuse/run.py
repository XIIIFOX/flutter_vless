"""Compare the pinned TCP forwarder with a temporary TIME_WAIT candidate."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PIN = json.loads((HERE.parents[2] / "third_party/tun2socks-native/pin-manifest.json").read_text())
GV = "v0.0.0-20250828211149-1f30edfbb5d4"
BEFORE = "073698db91e4217baf74b248d6ba4082750b0072e5bd6748e0576a195307dd12"
AFTER = "f45b0197c1ef1e1cb605580c2471ab39a6bb7eea9099a016d749f2addb741371"


def check_sources(root, expected):
    tcp = root / "pkg/tcpip/transport/tcp"
    data = b"".join((tcp / name).read_bytes() for name in ("connect.go", "endpoint.go", "forwarder.go"))
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Unexpected gVisor TCP sources in {root}")


def run(args, work):
    archive = args.cache.resolve() / "cache/download"
    if args.fetch and args.cache.exists():
        raise ValueError("--fetch requires a new cache directory")
    if not args.fetch and not archive.is_dir():
        raise ValueError("Missing offline Go module cache. See README for one-time setup.")
    env = dict(os.environ, GOENV="off", GOFLAGS="-modcacherw", GOTOOLCHAIN="local",
               GOWORK="off", GOCACHE=str(work / "cache"), GOPATH=str(work / "go"),
               GOMODCACHE=str(work / "modules"), GOPRIVATE="", GONOPROXY="none",
               GOSUMDB="off", GOVCS="*:off", GIT_CEILING_DIRECTORIES=str(work),
               GOPROXY="https://proxy.golang.org" if args.fetch else archive.as_uri(),
               TUPLE_ANDROID_DELAY="1" if args.android_delay else "0")

    def go(*cmd, cwd=work, capture=False):
        result = subprocess.run(["go", *cmd], check=True, cwd=cwd, env=env, text=True,
                                stdout=subprocess.PIPE if capture else None)
        return result.stdout

    # Go recalculates h1 from the zip in a fresh cache, even in offline mode.
    go("version")
    package = PIN["module"] + "@" + PIN["module_version"]
    upstream = json.loads(go("mod", "download", "-json", package, capture=True))
    if upstream["Sum"] != PIN["module_sum"] or not package.endswith("57550350c847"):
        raise ValueError("Unexpected tun2socks module")
    source = work / "src"
    shutil.copytree(upstream["Dir"], source, copy_function=shutil.copyfile)
    if hashlib.sha256((source / "go.mod").read_bytes()).hexdigest() != PIN["upstream_sha256"]["go.mod"]:
        raise ValueError("Unexpected tun2socks go.mod")
    shutil.copyfile(HERE / "tuple_reuse_test.go.in", source / "core/tuple_reuse_test.go")
    go("list", "-mod=readonly", "-deps", "-test", "./core", cwd=source, capture=True)
    env["GOPROXY"] = "off"
    gv = json.loads(go("mod", "download", "-json", "gvisor.dev/gvisor", cwd=source, capture=True))
    if gv["Version"] != GV or gv["Sum"] != "h1:dYE7x98x3StwL1Ezt6vtZmfIMupziz7CPhivLZxAFA8=":
        raise ValueError("Unexpected gVisor module")
    if args.fetch:
        args.cache.mkdir(parents=True)
        shutil.copytree(work / "modules/cache/download", archive)
    candidate = work / "candidate"
    shutil.copytree(gv["Dir"], candidate, copy_function=shutil.copyfile)
    check_sources(candidate, BEFORE)
    subprocess.run(["git", "apply", "--unidiff-zero", str(HERE / "gvisor-forwarder-timewait.patch")],
                   check=True, cwd=candidate, env=env)
    check_sources(candidate, AFTER)
    shutil.copyfile(HERE / "guard_test.go.in", candidate / "pkg/tcpip/transport/tcp/tuple_guard_test.go")
    test = ["test", "-mod=readonly", "-count=1", "-parallel=8", "-timeout=90s", "-v"]
    if args.race:
        test.append("-race")
    for arm in ("original", "candidate"):
        env["TUPLE_EXPECT_STALL"] = "1" if arm == "original" else "0"
        print(f"{arm}: {package}, gVisor {GV}", flush=True)
        if arm == "candidate":
            go("mod", "edit", "-replace=gvisor.dev/gvisor=../candidate", cwd=source)
            go(*test, "-run=^TestTimeWaitAdmission$", "gvisor.dev/gvisor/pkg/tcpip/transport/tcp", cwd=source)
        go(*test, "-run=^TestTuple", "./core", cwd=source)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", type=Path, required=True, help="Local Go module cache directory")
    parser.add_argument("--fetch", action="store_true", help="Seed a NEW directory using proxy.golang.org")
    parser.add_argument("--android-delay", action="store_true", help="9 second pause and 8 second deadline")
    parser.add_argument("--race", action="store_true", help="Enable Go's race detector")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="tcp-tuple-") as directory:
        run(options, Path(directory).resolve())
