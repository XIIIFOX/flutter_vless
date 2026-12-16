#!/usr/bin/env python3
"""Run the generated SDK's SOCKS grouping and fallback tests on loopback.

After group_sdk.install, run with Go 1.27.3 on PATH:
python3 -B test_udp_group_go.py /path/to/disposable/routing [--mac]
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from group_sdk import registry_suffix

HERE = Path(__file__).resolve().parent


def run(routing, mac=False):
    core = Path(routing).resolve(strict=True) / "Core"
    socks = core / "proxy/socks"
    suffix = "darwin" if mac else "ios"
    registry = socks / f"fixture_channels_{suffix}.c"
    if not registry.read_text().endswith(registry_suffix(mac)) or (
        socks / "fixture_response_group.go"
    ).read_bytes() != (HERE / "udp_group.go.in").read_bytes():
        raise ValueError("Expected the generated response group and matching registry")
    env = dict(os.environ, GOWORK="off", CGO_ENABLED="1", GOTOOLCHAIN="local",
               GOMAXPROCS="2", GOFLAGS="-p=2")
    if subprocess.check_output(["go", "env", "GOVERSION"], env=env, text=True).strip() != "go1.27.3":
        raise ValueError("Use the producer's Go 1.27.3")
    with tempfile.TemporaryDirectory(dir=core, prefix="fvgroup-") as work:
        tmp = Path(work)
        # Keep the upstream encoder and type graph. Only strip the iOS file
        # constraint inside the scratch package, never edit SDK sources.
        for source in [registry, *socks.glob("*.go")]:
            if not source.name.endswith("_test.go"):
                shutil.copyfile(source, tmp / source.name.replace("_ios.", "."))
        for test in ("connected_peer_test", "channels_host"):
            shutil.copyfile(HERE / (test + ".go.in"), tmp / (test + ".go"))
        test = (HERE / "udp_group_test.go.in").read_text()
        if mac:
            for a, b in (("SetProbeQueue(true)", "SetProbeQueue(2)"),
                         ("SetProbeQueue(false)", "SetProbeQueue(0)"),
                         ("const groupLimit = 128", "const groupLimit = 256")):
                if test.count(a) != 1:
                    raise ValueError("Missing Mac queue adaptation: " + a)
                test = test.replace(a, b)
        (tmp / "udp_group_test.go").write_text(test)
        subprocess.run(["go", "test", "-race", "-mod=readonly", "-run", "^TestUDPGroup",
                        "-count=4", "-timeout=60s", "-v", "."],
                       check=True, cwd=tmp, env=env, timeout=300)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("routing", type=Path)
    cli.add_argument("--mac", action="store_true", help="Test the generated Darwin mode 2 queue")
    options = cli.parse_args()
    run(options.routing, options.mac)
