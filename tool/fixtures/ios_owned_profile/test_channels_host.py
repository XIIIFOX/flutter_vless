"""Exercise the actual SDK bridge on macOS, with socket-only and channel tests."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def run(routing):
    here = Path(__file__).resolve().parent
    core = routing.resolve(strict=True) / "Core"
    socks = core / "proxy/socks"
    # This directory belongs to a disposable SDK copy. No Go module-cache
    # source is edited. The bridge's iOS build suffix is removed in this copy.
    if (socks / "fixture_channels_ios.c").read_bytes() != (here / "udp_channels.c").read_bytes():
        raise ValueError("The test must use the exact same registry as the SDK")
    env = dict(os.environ, GOWORK="off", CGO_ENABLED="1", GOTOOLCHAIN="local")
    with tempfile.TemporaryDirectory(dir=core, prefix="fvtest-") as work:
        tmp = Path(work)
        for source in ("temp_udp_listen.go", "fixture_channels_ios.go", "fixture_channels_ios.c"):
            shutil.copyfile(socks / source, tmp / source.replace("_ios.", "."))
        for test in ("connected_peer_test", "channels_host", "channels_test"):
            shutil.copyfile(here / (test + ".go.in"), tmp / (test + ".go"))
        subprocess.run(["go", "test", "-race", "-mod=readonly", "-count=4", "."],
                       check=True, cwd=tmp, env=env, timeout=300)
        exe = tmp / "registry-test"
        subprocess.run(["cc", "-O2", "-std=c11", "-Wall", "-Wextra", "-Werror", "-pthread", "-x", "c",
                        str(here / "udp_channels_test.c.in"), "-o", str(exe)], check=True)
        subprocess.run([str(exe)], check=True, timeout=60)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Pass a freshly prepared channels SDK routing directory")
    run(Path(sys.argv[1]))
