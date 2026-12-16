#!/usr/bin/env python3
"""Install the opt-in Android FIN experiment in a disposable Xray Core copy."""
import argparse
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
PIN = HERE.parents[4] / "third_party/xray-vpn-routing/pin-manifest.json"
COMMIT = "676eaf66f8f05d4d558ee7a74b4736623d3feeb9"
OUTBOUND = "proxy/vless/outbound/outbound.go"
# go.mod may already contain the Android mobile replacement. The hot path
# below and go.sum must still be byte-identical to the pinned source.
INPUTS = {
    OUTBOUND: "c8fe91583d2de7d507a8cfb8766e543558910ded8110431076c914443e154537",
    "go.sum": "d36f2d9ff1786fd06aa382b718375a4d50336d4d50ebcb4573110a4c1eae25fc",
    "proxy/socks/server.go": "6247a63dc3d4d14f7e0d0cd52582692e9507bb85970ae3bdb67dd89537e1c363",
    "common/buf/io.go": "9e4e311aeba0c4d14cdcad5a7e0a246faa9e1868982ddb311d00ec282507566b",
    "common/buf/writer.go": "c4bbc5d026ade18877a89d9c7dcc7f28e7ce9a025df3b847686388e702c39b5c",
    "common/task/task.go": "fe387a8e47158aefc6135505861245401c7c49d7df60759f25f61761453fcb0e",
    "transport/internet/websocket/connection.go": "9dab111b322846525fd23b8361e9aff5578c236388e39dc6fd27b938a423fe80",
}
GENERATED = (
    "proxy/vless/outbound/fixture_fin.go",
    "proxy/vless/outbound/fixture_fin_test.go",
    "transport/internet/websocket/fixture_fin_ws.go",
)


def apply(core):
    root = Path(core)
    if root.is_symlink() or root.name != "Core" or (root / ".git").exists():
        raise ValueError("Expected disposable Core copy")
    root = root.resolve(strict=True)
    if "/pkg/mod/" in root.as_posix() or (root / "go.mod").read_text().splitlines()[0] != "module github.com/xtls/xray-core":
        raise ValueError("Refusing non-Core source or module cache")
    if json.loads(PIN.read_text())["core_commit"] != COMMIT:
        raise ValueError("Unexpected Core revision")
    for name, digest in INPUTS.items():
        path = root / name
        if (path.resolve() != path or path.stat().st_nlink != 1
                or hashlib.sha256(path.read_bytes()).hexdigest() != digest):
            raise ValueError(f"Unexpected Core input {name}")
    files = {}
    for name in GENERATED:
        path = root / name
        if path.exists() or path.is_symlink() or path.parent.resolve() != path.parent:
            raise ValueError(f"Unexpected probe output {name}")
        files[path] = (HERE / (path.name + ".in")).read_bytes()

    original = root / OUTBOUND
    text = original.read_text()
    before = "task.OnSuccess(getResponse, task.Close(clientWriter))"
    if text.count(before) != 1 or text.count('\n\t"strings"') != 1:
        raise ValueError("Unexpected VLESS response path")
    changed = text.replace('\n\t"strings"', '\n\t"os"\n\t"strings"').replace(
        before, "fixtureOnResponse(ctx, request, requestAddons.Flow, conn, clientWriter, getResponse, os.Stdout)")
    for path, data in files.items():
        with path.open("xb") as target:
            target.write(data)
    original.write_text(changed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("core", type=Path)
    apply(parser.parse_args().core)
