"""Exercise socket recovery on the host or build the same test for Android arm64."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def run(worker, android_out=None, cc=None):
    worker = worker.resolve(strict=True)
    test = Path(__file__).with_name("queue_recovery_test.go.in").resolve()
    script = test.parents[4] / "third_party/tun2socks-udp-queue/prepare.py"
    with tempfile.TemporaryDirectory() as work:
        overlay = Path(work) / "overlay"
        subprocess.run([sys.executable, "-B", script, "android", worker, overlay], check=True)
        path = overlay / "overlay.json"
        manifest = json.loads(path.read_text())
        manifest["Replace"][str(worker / "proxy/fixture_recovery_test.go")] = str(test)
        path.write_text(json.dumps(manifest))
        cmd = ["go", "test", "-vet=off", "-mod=readonly", "-overlay", path]
        if android_out is None:
            subprocess.run([*cmd, "-race", "-count=3", "-run", "^TestFV", "-v", "./proxy"],
                           cwd=worker, timeout=180, check=True)
            return
        env = dict(os.environ, GOOS="android", GOARCH="arm64", CGO_ENABLED="1",
                   CC=str(cc.resolve(strict=True)))
        binary = Path(work) / "recovery.test"
        subprocess.run([*cmd, "-c", "-o", binary, "./proxy"], env=env,
                       cwd=worker, timeout=300, check=True)
        with android_out.open("xb") as dest:
            dest.write(binary.read_bytes())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("worker", type=Path)
    parser.add_argument("--android-out", type=Path, help="Fresh path for the Android test ELF")
    parser.add_argument("--cc", type=Path, help="NDK aarch64-linux-android26-clang driver")
    args = parser.parse_args()
    if bool(args.android_out) != bool(args.cc):
        parser.error("Supply both --android-out and --cc to cross-compile")
    run(args.worker, args.android_out, args.cc)
