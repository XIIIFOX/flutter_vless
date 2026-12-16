"""Test real host UDP saturation and recovery against a private Android source copy."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile


def run(worker):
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
        subprocess.run(["go", "test", "-vet=off", "-mod=readonly", "-race", "-count=3",
                        "-overlay", path, "-run", "^TestFV", "-v", "./proxy"],
                       cwd=worker, timeout=180, check=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass the Android tun2socks worker source directory")
    run(Path(sys.argv[1]))
