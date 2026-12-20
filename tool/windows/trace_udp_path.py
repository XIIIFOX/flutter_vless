"""Run instrumented UDP boundaries only on a fresh Windows Actions VM."""

import argparse
import json
from pathlib import Path
import shutil

from compare_udp_workers import COMMON, SOURCE
import release_ipv6_udp as udp
import tun_trace


def stage(base, root, flavor):
    udp.verify_release(base)
    manifest = json.loads((root / "manifest.json").read_bytes())
    udp.require(manifest.get("success") is True and manifest.get("published") is False
                and all(manifest.get(k) == v for k, v in SOURCE.items() if k != "overlay_sha256")
                and manifest.get("ring_bytes") == {"trace": 8 * 2**20, "trace-small": 2**20}
                and manifest.get("sha256") == tun_trace.HASHES,
                "Unrecognized instrumentation")
    worker = root / flavor / "tun2socks.exe"
    udp.require(not worker.is_symlink() and udp.digest(worker) == tun_trace.HASHES[flavor],
                "Wrong trace image")
    output = root / ("trial-1-" + flavor)
    output.mkdir()
    for name in COMMON:
        shutil.copyfile(base / name, output / name)
    shutil.copyfile(worker, output / "tun2socks.exe")
    udp.verify_release(output, flavor)
    return output


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--seconds", type=int, required=True, choices=(180, 720, 3600))
    parser.add_argument("--worker", required=True, choices=tuple(tun_trace.HASHES))
    parser.add_argument("--delayed-reads", action="store_true")
    args = parser.parse_args()
    base = args.directory.resolve()
    udp.require_host(base)
    folder = stage(base, base.with_name("tun-udp-trace"), args.worker)
    # Keep the application socket at 2 MiB on both machines. Only the
    # diagnostic ring size differs. Neither image qualifies a release.
    result = udp.trial(folder, args.seconds, 2, "sweep", "native", args.worker, delayed_reads=args.delayed_reads)
    udp.verify_release(base)
    if not result["success"]:
        raise SystemExit(1)
