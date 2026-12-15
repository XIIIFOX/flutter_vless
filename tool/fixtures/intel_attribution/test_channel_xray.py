"""Loopback tests of the exact macOS C generated for Xray. No SDK or device.

python3 -B tool/fixtures/intel_attribution/test_channel_xray.py            # ASan + UBSan
python3 -B tool/fixtures/intel_attribution/test_channel_xray.py --thread   # TSan
"""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile

from build_channel_xray import FIXTURES, ring


def check(thread):
    sanitizer = "thread" if thread else "address,undefined"
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        # Keep the borrowed fixture and its quoted include in the same private
        # directory, so the C source under test is always the generated one.
        registry = folder / "udp_channels.c"
        ring(registry)
        shutil.copyfile(FIXTURES / "udp_channels_test.c.in", folder / "base_channel_test.h")
        print("macOS channel registry", hashlib.sha256(registry.read_bytes()).hexdigest(), sanitizer, flush=True)
        executable = folder / "test_channels"
        subprocess.run(["clang", "-O1", "-g", "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-fno-omit-frame-pointer", "-fsanitize=" + sanitizer, "-fno-sanitize-recover=all",
                        "-pthread", "-I", folder, Path(__file__).with_suffix(".c").resolve(), "-o", executable],
                       cwd=folder, check=True, timeout=90)
        for mode in ("0", "1", "2"):
            subprocess.run([executable, mode], cwd=folder, check=True, timeout=90)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--thread", action="store_true")
    check(cli.parse_args().thread)
