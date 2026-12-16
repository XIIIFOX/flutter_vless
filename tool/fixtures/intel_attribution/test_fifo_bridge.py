"""Exercise the private Darwin FIFO through Xray's Go bridge on loopback.

After build_channel_xray.py install, with Go 1.27.3 on PATH:
python3 -B test_fifo_bridge.py /path/to/disposable/routing
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from build_channel_xray import FIXTURES, ring
from freedom_batch import replace
import spill_sdk


def check(routing):
    root = Path(routing).resolve(strict=True)
    core = root / "Core"
    socks = core / "proxy/socks"
    registry = root / spill_sdk.REGISTRY
    env = dict(os.environ, GOWORK="off", GOTOOLCHAIN="local", CGO_ENABLED="1",
               GOMAXPROCS="2", GOFLAGS="-p=2", GOPROXY="off", FV_MAC_SPILL_FIFO="1")
    if subprocess.check_output(["go", "env", "GOVERSION", "GOOS"], env=env,
                               text=True).split() != ["go1.27.3", "darwin"]:
        raise ValueError("Use the producer's Go 1.27.3 on macOS")
    with tempfile.TemporaryDirectory(dir=core, prefix="fvfifo-") as work:
        expected = Path(work) / "registry.c"
        ring(expected)
        from group_sdk import registry_suffix
        if registry.read_text() != spill_sdk.registry(expected.read_text() + registry_suffix(True)):
            raise ValueError("Regenerate the private SDK with the current Darwin FIFO")
        if (socks / "fixture_response_group.go").read_bytes() != (FIXTURES / "udp_group.go.in").read_bytes():
            raise ValueError("Unexpected response group implementation")

        # Build a disposable package inside Core, with the real generated
        # sockets, C registry and group encoder. Never edit the SDK package.
        tmp = Path(work) / "socks"
        tmp.mkdir()
        for source in [registry, *socks.glob("*.go")]:
            if not source.name.endswith("_test.go"):
                shutil.copyfile(source, tmp / source.name)
        for test in ("connected_peer_test", "channels_host"):
            shutil.copyfile(FIXTURES / (test + ".go.in"), tmp / (test + ".go"))
        helper = (FIXTURES / "udp_group_test.go.in").read_text()
        helper = replace(helper, "SetProbeQueue(true)", "SetProbeQueue(2)")
        helper = replace(helper, "SetProbeQueue(false)", "SetProbeQueue(0)")
        helper = replace(helper, "const groupLimit = 128", "const groupLimit = 256")
        (tmp / "udp_group_test.go").write_text(helper)
        shutil.copyfile(Path(__file__).with_name("fifo_bridge_test.go.in"), tmp / "fifo_bridge_test.go")
        for mode in ("1", "reserve"):
            subprocess.run(["go", "test", "-race", "-mod=readonly", "-run", "^TestFIFOBridge$",
                            "-count=3", "-timeout=40s", "-v", "."],
                           check=True, cwd=tmp, env=dict(env, FV_MAC_SPILL_FIFO=mode), timeout=300)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("routing", type=Path)
    check(cli.parse_args().routing)
