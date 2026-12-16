"""Verify the generated Go startup switches in fresh processes, with no traffic.

After spill_sdk.install and with Go 1.27.3 on PATH:
python3 -B test_spill_sdk.py /path/to/disposable/routing
"""
import argparse
import itertools
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from spill_sdk import METRICS

# Compile the actual mobile collector against the generated Core packages.
# No stub for the Go init hook, queue registry, cgo switches or JSON tags.
TEST = """
package XRay

import (
    "encoding/json"
    "os"
    "testing"
)

func TestMacUDPSettings(t *testing.T) {
    var snapshot map[string]any
    if err := json.Unmarshal([]byte(GetDesktopVPNRuntimeMetrics()), &snapshot); err != nil {
        t.Fatal(err)
    }
    for key, option := range map[string]string{
        "pressure64_enabled": "FV_MAC_PRESSURE64",
        "spill_enabled": "FV_MAC_SPILL",
    } {
        enabled := os.Getenv("FV_MAC_CHANNELS") == "2" && os.Getenv(option) == "1"
        if snapshot[key] != enabled {
            t.Fatalf("%s=%v, expected %v", key, snapshot[key], enabled)
        }
    }
    guarded := os.Getenv("FV_MAC_SPILL_GUARD") == "1" && snapshot["spill_enabled"] == true
    if snapshot["guard_enabled"] != guarded {
        t.Fatalf("guard_enabled=%v, expected %v", snapshot["guard_enabled"], guarded)
    }
    for _, key := range []string{"queue_overflow", "guard_waits", "guard_resumed", "guard_expired",
                                 "guard_cancelled", "guard_ns", "guard_max_ns"} {
        if snapshot[key] != float64(0) {
            t.Fatalf("invalid startup counter %s=%v", key, snapshot[key])
        }
    }
}
"""


def check(routing):
    root = Path(routing).resolve(strict=True)
    env = dict(os.environ, GOWORK="off", GOTOOLCHAIN="local", CGO_ENABLED="1",
               GOPROXY="off", GOMAXPROCS="2", GOFLAGS="-p=2")
    if subprocess.check_output(["go", "env", "GOVERSION"], text=True, env=env).strip() != "go1.27.3":
        raise ValueError("Use the producer's Go 1.27.3")
    with tempfile.TemporaryDirectory(dir=root / "Core", prefix="fvmode-") as work:
        folder = Path(work)
        shutil.copyfile(root / METRICS, folder / Path(METRICS).name)
        (folder / "metrics_test.go").write_text(TEST)
        exe = folder / "settings.test"
        subprocess.run(["go", "test", "-mod=readonly", "-c", "-o", exe, "."],
                       cwd=folder, env=env, check=True, timeout=300)
        switches = (None, "0", "1", "yes")
        cases = itertools.product("01234", switches, ("0", "1"), switches)
        for mode, pressure, spill, guard in cases:
            trial = dict(env, FV_MAC_CHANNELS=mode, FV_MAC_SPILL=spill)
            for name, setting in (("FV_MAC_PRESSURE64", pressure), ("FV_MAC_SPILL_GUARD", guard)):
                if setting is None:
                    trial.pop(name, None)
                else:
                    trial[name] = setting
            subprocess.run([exe, "-test.run=^TestMacUDPSettings$"], cwd=folder,
                           env=trial, check=True, timeout=10)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("routing", type=Path)
    check(cli.parse_args().routing)
