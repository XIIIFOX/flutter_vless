"""Run macOS loopback and metrics tests on a prepared diagnostic SDK.

Use the producer's Go 1.27.3 and populated module cache. Test files are
overlaid, so the producer's pinned source tree does not change.
"""
import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def run(routing):
    root = Path(routing).resolve(strict=True)
    package = root / "Core/proxy/freedom"
    for generated, source in [("fixture_read8_darwin.go", "freedom_batch.go.in"),
                              ("fixture_read8_other.go", "freedom_batch_other.go.in")]:
        if (package / generated).read_bytes() != (HERE / source).read_bytes():
            raise ValueError(f"Expected generated read8 source at {package / generated}")
    env = dict(os.environ, GOWORK="off", GOTOOLCHAIN="local", GOMAXPROCS="2",
               CGO_ENABLED="1", GOFLAGS="-p=2", GOPROXY="off")
    tool = subprocess.check_output(["go", "env", "GOVERSION", "GOOS"], env=env, text=True)
    if tool.splitlines() != ["go1.27.3", "darwin"]:
        raise ValueError("Use the producer's Go 1.27.3 on macOS")
    linked = subprocess.check_output(
        ["go", "list", "-m", "-f", "{{.Replace.Dir}}", "github.com/xtls/xray-core"],
        env=env, text=True, cwd=root / "mobile")
    if Path(linked.strip()).resolve() != root / "Core":
        raise ValueError("Expected mobile to link the same generated Core tree")
    tests = [(package, "freedom_batch_test.go.in", ["-race"]),
             (root / "mobile", "freedom_batch_metrics_test.go.in", [])]
    with tempfile.TemporaryDirectory() as work:
        for directory, template, options in tests:
            virtual = directory / "fixture_read8_test.go"
            if virtual.exists() or virtual.is_symlink():
                raise ValueError(f"Unexpected test in the SDK at {virtual}")
            overlay = Path(work) / "overlay.json"
            overlay.write_text(json.dumps({"Replace": {str(virtual): str(HERE / template)}}))
            for value in ("0", "1"):
                print(f"{directory.name} FV_MAC_READ8={value}", flush=True)
                subprocess.run(["go", "test", *options, "-mod=readonly", f"-overlay={overlay}",
                                "-run", "^TestRead8", "-count=2", "-timeout=45s", "-v", "."],
                               cwd=directory, env=dict(env, FV_MAC_READ8=value),
                               check=True, timeout=300)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("routing", type=Path)
    run(cli.parse_args().routing)
