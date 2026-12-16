"""Loopback-only C group checks on the iOS registry and macOS mode 2."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def check(mac, sanitizer):
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        registry = root / "udp_channels.c"
        if mac:
            sys.path.insert(0, str(HERE.parent / "intel_attribution"))
            from build_channel_xray import ring
            ring(registry)
        else:
            shutil.copyfile(HERE / "udp_channels.c", registry)
        with registry.open("a") as out:
            out.write("\n")
            if mac:
                out.write("#define FV_GROUP_MAC 1\n")
            out.write((HERE / "udp_group.c.in").read_text())
        shutil.copyfile(HERE / "udp_channels_test.c.in", root / "base_channel_test.h")
        flags = ["-O1", "-g", "-std=c11", "-Wall", "-Wextra", "-Werror", "-fno-omit-frame-pointer",
                 "-fsanitize=" + sanitizer, "-fno-sanitize-recover=all", "-pthread", "-I", root]
        exe = root / "check"
        print("macOS mode 2" if mac else "iOS", sanitizer, flush=True)
        subprocess.run(["clang", *flags, "-x", "c", HERE / "udp_group_test.c.in", "-o", exe],
                       cwd=root, check=True, timeout=90)
        subprocess.run([exe], cwd=root, check=True, timeout=90)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--thread", action="store_true", help="Run TSan instead of ASan + UBSan")
    args = cli.parse_args()
    for apple_desktop in (False, True):
        check(apple_desktop, "thread" if args.thread else "address,undefined")
