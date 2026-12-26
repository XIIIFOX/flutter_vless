"""Measure the isolated tun2socks read change. Never modify a release directory."""

import argparse
import json
from pathlib import Path
import shutil
import time

import release_ipv6_udp as udp

ORDER = ("control", "candidate", "candidate", "control")
SOURCE = {
    "go_version": "go1.23.1",
    "source_version": "v2.6.0",
    "source_commit": "4127937ea7c450a5230b273f406c9410acec2be7",
    "source_sha256": "f97317b1493819bf36dfdbb83fa425e10cae389898595bf217c72ce453382d9c",
    "applied_sha256": "43c6d09482c77f06983b387db6944c5c255f577a93c4c8dceb1d4f0334839939",
    "overlay_sha256": "94289d06b68c8cfcee35685b35cd1bdf38a05285f21da8107c3ce99f2f37186c",
}
COMMON = ("runtime_probe.exe", "xray.exe", "wintun.dll", "geoip.dat", "geosite.dat",
          "published-runtime-results.json", "published-runtime-manifest-results.json")


def verify_pair(pair):
    info = json.loads((pair / "manifest.json").read_bytes())
    udp.require(info.get("success") is True and info.get("published") is False
                and all(info.get(k) == v for k, v in SOURCE.items())
                and info.get("sha256") == udp.TEST_WORKERS, "Unrecognized tun2socks experiment")
    for flavor, expected in udp.TEST_WORKERS.items():
        path = pair / flavor / "tun2socks.exe"
        udp.require(path.is_file() and not path.is_symlink() and udp.digest(path) == expected,
                    f"Wrong {flavor} image")


def stage(base, pair, output, flavor):
    udp.require(flavor in udp.TEST_WORKERS, "Expected a test worker")
    udp.verify_release(base)
    verify_pair(pair)
    output.mkdir()
    for name in COMMON:
        shutil.copyfile(base / name, output / name)
    shutil.copyfile(pair / flavor / "tun2socks.exe", output / "tun2socks.exe")
    udp.verify_release(output, flavor)


def compare(args):
    base = args.directory.resolve()
    pair = base.with_name("tun-udp-pair")
    udp.require_host(base)
    udp.require(args.worker in ("pair", "candidate"), "Unexpected worker selection")
    paired = args.worker == "pair"
    udp.require(not paired or (args.seconds == 180 and args.sink == 2),
                "The paired control uses four 180 s sessions at 2 MiB")
    success = True
    for index, flavor in enumerate(ORDER if paired else ("candidate",)):
        folder = pair / f"trial-{index + 1}-{flavor}"
        stage(base, pair, folder, flavor)
        result = udp.trial(folder, args.seconds, args.sink, "sweep", "native", flavor)
        udp.require(result["cleanup"], "Previous workers did not stop cleanly")
        success &= result["success"]
        udp.verify_release(base)
        if paired and index < len(ORDER) - 1:
            time.sleep(2)  # let Wintun finish removing the owned interface
    return success


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, required=True)
    parser.add_argument("--seconds", type=int, required=True, choices=(180, 720, 3600))
    parser.add_argument("--sink", type=int, required=True, choices=(2, 8))
    parser.add_argument("--worker", required=True, choices=("pair", "candidate"))
    if not compare(parser.parse_args()):
        raise SystemExit(1)
