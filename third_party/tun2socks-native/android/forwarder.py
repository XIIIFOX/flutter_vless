"""One reviewed gVisor source transformation shared with the TCP regressions."""
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
PIN = json.loads((HERE.parent / "pin-manifest.json").read_text())
GV = "v0.0.0-20250828211149-1f30edfbb5d4"
GV_SUM = "h1:dYE7x98x3StwL1Ezt6vtZmfIMupziz7CPhivLZxAFA8="
BEFORE = "073698db91e4217baf74b248d6ba4082750b0072e5bd6748e0576a195307dd12"
AFTER = "c5015975594c478b9cfcedb9b634fabd4784e90fc32172c84fa63e8887da7784"


def check_sources(root, expected):
    tcp = root / "pkg/tcpip/transport/tcp"
    data = b"".join((tcp / name).read_bytes() for name in ("connect.go", "endpoint.go", "forwarder.go"))
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError(f"Unexpected gVisor TCP sources in {root}")


def apply_patch(root, env):
    patch = HERE / "gvisor-forwarder-timewait.patch"
    if hashlib.sha256(patch.read_bytes()).hexdigest() != "b4d594f89248bd90db274b494592bc14af6fd29db0043f5d6780f8ccc1bf6569":
        raise ValueError("Unexpected forwarder patch")
    check_sources(root, BEFORE)
    subprocess.run(["git", "apply", "--unidiff-zero", patch], check=True, cwd=root, env=env)
    check_sources(root, AFTER)
