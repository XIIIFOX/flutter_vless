"""Loopback-only test of the generated macOS registry, without SDK or VPN."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
FIXTURES = HERE.parent / "ios_owned_profile"


def check(sanitizer, fifo_only=False):
    sys.path.insert(0, str(FIXTURES))
    import build_channel_xray
    import group_sdk
    import spill_sdk

    with tempfile.TemporaryDirectory() as work:
        root = Path(work)
        registry = root / "udp_channels.c"
        build_channel_xray.ring(registry)
        combined = registry.read_text() + group_sdk.registry_suffix(True)
        registry.write_text(spill_sdk.registry(combined))
        print("Registry SHA-256", hashlib.sha256(registry.read_bytes()).hexdigest(), flush=True)
        shutil.copyfile(FIXTURES / "udp_channels_test.c.in", root / "base_channel_test.h")
        groups = (FIXTURES / "udp_group_test.c.in").read_text()
        if groups.count("int main(void)") != 1:
            raise ValueError("Unexpected group harness")
        (root / "group_test.h").write_text(groups.replace("int main(void)", "int legacy_groups(void)"))
        flags = ["-O1", "-g", "-std=c11", "-Wall", "-Wextra", "-Werror", "-fno-omit-frame-pointer",
                 "-fsanitize=" + sanitizer, "-fno-sanitize-recover=all", "-pthread", "-I", root]
        exe = root / "check"
        subprocess.run(["xcrun", "clang", *flags, "-x", "c", HERE / "spill_registry_test.c.in",
                        "-o", exe], cwd=root, check=True, timeout=90)
        # Each process has a fresh registry, including cumulative error counts.
        failures = []
        modes = ("legacy", "healthy", "failure", "retirement", "stress",
                     "pressure64-legacy", "pressure64", "pressure64-stress",
                     "pressure64-unguarded", "pressure64-guard", "pressure64-guard-timeout",
                     "pressure64-unguarded-small", "pressure64-guard-timeout-small",
                     "pressure64-guard-tx", "pressure64-guard-rx", "pressure64-guard-truncate",
                     "pressure64-guard-race", "pressure64-guard-error",
                     "pressure64-credit-583", "credit-583", "pressure64-credit-775", "credit-775",
                     "pressure64-credit-timeout", "guard-inject", "credit-inject", "credit-inject-close",
                     "pressure64-credit-extended-timeout", "pressure64-credit-extended-drain",
                     "pressure64-credit-extended-close")
        fifo = tuple("pressure64-credit-fifo-" + kind for kind in
                     ("loss", "timeout", "drain", "close-tx", "close-rx", "shared", "proof",
                      "proof-mismatch", "proof-size")) + ("credit-fifo-repeat", "credit-fifo-reserve",
                                                         "credit-fifo-reserve-close")
        for mode in fifo if fifo_only else modes + fifo:
            print(f"macOS spill {mode} {sanitizer}", flush=True)
            env = dict(os.environ, FV_MAC_CREDIT_EXTENDED="1" if "-extended-" in mode else "0")
            env["FV_MAC_SPILL_FIFO"] = "1" if mode in fifo else "0"
            if mode.startswith("credit-fifo-reserve"):
                env["FV_MAC_SPILL_FIFO"] = "reserve"
            try:
                subprocess.run([exe, mode], cwd=root, check=True, timeout=90, env=env)
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
                print(f"{mode} failed: {exc}", file=sys.stderr, flush=True)
                failures.append(mode)
        if failures:
            raise SystemExit("Failed spill checks: " + ", ".join(failures))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--thread", action="store_true", help="Run TSan instead of ASan + UBSan")
    cli.add_argument("--fifo-only", action="store_true", help="Run the independent FIFO recovery cases")
    args = cli.parse_args()
    check("thread" if args.thread else "address,undefined", args.fifo_only)
