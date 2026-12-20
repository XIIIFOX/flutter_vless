#!/usr/bin/env python3
"""Verify reviewed native inputs; does not generate or accept new checksums."""
import hashlib
import json
from pathlib import Path

root = Path(__file__).resolve().parents[1] / "android_runtime/xray_android"
expected = json.loads((root / "runtime-inputs.sha256.json").read_text())
workers = json.loads((root.parents[1] / "packages/flutter_vless_android/android/tun2socks.sha256.json").read_text())
abis = {"arm64-v8a", "armeabi-v7a", "x86", "x86_64"}
required = {f"jniLibs/{abi}/{name}" for abi in abis for name in ("libxray.so", "libtun2socks.so")}
if set(expected) != required | {"assets/geoip.dat", "assets/geosite.dat"} or set(workers) != abis:
    raise SystemExit("Incomplete Android runtime or worker manifests")
for abi, value in workers.items():
    if expected[f"jniLibs/{abi}/libtun2socks.so"] != value:
        raise SystemExit(f"Wrong Android TCP worker pin for {abi}")
for name, digest in expected.items():
    path = root / "src/main" / name
    if path.is_symlink() or not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise SystemExit(f"Untrusted Android runtime input: {name}")
print(f"Verified {len(expected)} pinned native runtime inputs")
