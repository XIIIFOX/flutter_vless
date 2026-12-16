#!/usr/bin/env python3
"""Run the generated SDK's SOCKS grouping and fallback tests on loopback.

After group_sdk.install, run with Go 1.27.3 on PATH:
python3 -B test_udp_group_go.py /path/to/disposable/routing [--mac]
"""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from group_sdk import registry_suffix

HERE = Path(__file__).resolve().parent


def run(routing, mac=False, ios_pressure=False):
    core = Path(routing).resolve(strict=True) / "Core"
    socks = core / "proxy/socks"
    suffix = "darwin" if mac else "ios"
    registry = socks / f"fixture_channels_{suffix}.c"
    has_spill = False
    if mac and ios_pressure:
        raise ValueError("The pressure SDK is iOS only")
    if mac:
        sys.path.insert(0, str(HERE.parent / "intel_attribution"))
        import build_channel_xray
        import spill_sdk
        with tempfile.TemporaryDirectory() as tmp:
            original = Path(tmp) / "registry.c"
            build_channel_xray.ring(original)
            base = original.read_text() + registry_suffix(True)
        current = spill_sdk.registry(base)
        allowed = {base, current}
        # The first spill-only archive predates the opt-in pressure test.
        legacy = "85ccf02d5928e3da2b1f2d18d826bd071f16683401311174d220aa76e1da3a31"
        pressure_only = "ecccffe7b81441135675ec4866621e7da4a0500e797ca85f7e7701354024e9d5"
        digest = hashlib.sha256(registry.read_bytes()).hexdigest()
        if digest in (legacy, pressure_only):
            allowed.add(registry.read_text())
        has_spill = registry.read_text() != base
    else:
        base = (HERE / "udp_channels.c").read_text() + registry_suffix(False)
        if ios_pressure:
            from ios_pressure_sdk import registry as adapt
            base = adapt(base)
        allowed = {base}
    if registry.read_text() not in allowed or (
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
        if ios_pressure:
            # The first native proof now has one withheld scalar follower.
            before = "h.send(groupSeries(2), [4]uint64{1, 0, 2, 2}, 0)"
            if test.count(before) != 1:
                raise ValueError("Missing startup proof check")
            test = test.replace(before, "h.send(groupSeries(2), [4]uint64{1, 0, 2, 2}, 1)")
        (tmp / "udp_group_test.go").write_text(test)
        if has_spill:
            shutil.copyfile(HERE.parent / "intel_attribution/spill_bridge_test.go.in",
                            tmp / "spill_bridge_test.go")
        selection = "^TestUDPGroup"
        if ios_pressure:
            # The original acceptedPrefix asserts permanent fallback. Keep
            # that test in the baseline build and require recovery here.
            shutil.copyfile(HERE / "ios_pressure_test.go.in", tmp / "ios_pressure_test.go")
            selection = "^TestIOSPressure$|^TestUDPGroup$"
        command = ["go", "test", "-race", "-mod=readonly", "-run", selection,
                   "-count=4", "-timeout=60s", "-v", "."]
        if ios_pressure:
            command[2:2] = ["-skip", "^TestUDPGroup$/^acceptedPrefix$"]
        subprocess.run(command, check=True, cwd=tmp, env=env, timeout=300)
        if has_spill and digest != legacy:
            pressure = test.replace("const groupLimit = 256", "const groupLimit = 64")
            pressure = pressure.replace("SetProbeQueue(2)",
                "SetProbeQueue(2)\nSetProbePressure64(true)\n"
                'if !ProbePressure64Enabled() { panic("pressure option ignored") }')
            pressure = pressure.replace("SetProbeQueue(0)", "SetProbePressure64(false)\nSetProbeQueue(0)")
            (tmp / "udp_group_test.go").write_text(pressure)
            print("Repeating with pressure limit 64", flush=True)
            subprocess.run(command, check=True, cwd=tmp, env=env, timeout=300)
            if digest != pressure_only:
                shutil.copyfile(HERE.parent / "intel_attribution/guard_bridge_test.go.in",
                                tmp / "guard_bridge_test.go")
                # Isolate the cumulative native counters from the ordinary
                # group tests and the prior legacy peak assertion.
                guarded = ["^TestNativeGuard$" if arg == "^TestUDPGroup" else arg for arg in command]
                subprocess.run(guarded, check=True, cwd=tmp, env=env, timeout=300)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("routing", type=Path)
    cli.add_argument("--mac", action="store_true", help="Test the generated Darwin mode 2 queue")
    cli.add_argument("--ios-pressure", action="store_true", help="Test the iOS bounded admission SDK")
    options = cli.parse_args()
    run(options.routing, options.mac, options.ios_pressure)
