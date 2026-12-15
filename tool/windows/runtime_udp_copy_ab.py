"""Build the same pinned tun2socks twice on the admitted Windows UDP runner."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import runtime_udp_downlink as udp
import runtime_udp_worker_ab as ab


REVISION = "4127937ea7c450a5230b273f406c9410acec2be7"
GO = "go1.23.1"
MODULE = "github.com/xjasonlyu/tun2socks/v2"
TUN = "tun2socks.exe"
SHARED = ("runtime_probe.exe", "xray.exe", "wintun.dll", "geoip.dat", "geosite.dat")
FLAGS = ("-trimpath", "-mod=readonly", "-buildvcs=false", "-ldflags",
         f"-w -s -buildid= -X {MODULE}/internal/version.Version=v2.6.0 "
         f"-X {MODULE}/internal/version.GitCommit={REVISION[:7]}")


def admit(directory):
    udp.admit(directory, None, False, False)
    if (os.getenv("UDP_COPY_AB") != "true" or os.getenv("VLESS_FIXTURE_TRANSPORT") != "udp-copy-ab"
            or any(os.getenv(key) == "true" for key in ("UDP_WORKER_AB", "UDP_RECOVERY_PAIR", "TCP_CHURN"))):
        raise SystemExit("Requires the dedicated UDP copy workflow")
    if not ab.PINNED.items() <= ab.hashes(directory).items():
        raise AssertionError("Unexpected published runtime")


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bounded(original):
    anchor = b"addr, payload, err := socks5.DecodeUDPPacket(b)"
    if original.count(anchor) != 1 or original.count(b"copy(b, payload)") != 1:
        raise ValueError("Pinned SOCKS decoder changed")
    return original.replace(anchor, anchor.replace(b"(b)", b"(b[:n])"))


def require_clean(source):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, timeout=15, text=True)
    if head.strip() != REVISION or subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=all"], cwd=source, timeout=15):
        raise AssertionError("Expected the clean tun2socks v2.6.0 checkout")


def build(source, target, arm):
    # The source tree stays clean. Both builds overlay the exact same path.
    # Run a socket-free regression on the real ReadFrom, then omit the test
    # file from the executable builds.
    decoder = source / "proxy" / "socks5.go"
    original = decoder.read_bytes()
    backing = target / "socks5.go"
    backing.write_bytes(original if arm == "A" else bounded(original))
    overlay = target / "overlay.json"
    files = {str(decoder): str(backing)}
    test = target / "fixture_test.go"
    shutil.copyfile(Path(__file__).resolve().with_name("udp_copy_fixture_test.go.in"), test)
    test_path = source / "proxy" / "flutter_vless_copy_test.go"
    overlay.write_text(json.dumps({"Replace": {**files, str(test_path): str(test)}}), encoding="utf-8")
    env = dict(os.environ, GOTOOLCHAIN="local", GOOS="windows", GOARCH="amd64", GOAMD64="v1",
               CGO_ENABLED="0", GOWORK="off", GOFLAGS="")
    if subprocess.check_output(["go", "env", "GOVERSION"], cwd=source, env=env,
                               timeout=15, text=True).strip() != GO:
        raise RuntimeError("Need the published tun2socks Go toolchain")
    output = subprocess.run(["go", "test", "-mod=readonly", "-vet=off", "-count=1", "-v",
                             "-overlay", str(overlay), "-run", "^TestFlutterVlessCopy$", "./proxy"],
                            cwd=source, env=dict(env, VLESS_COPY_ARM=arm),
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    print(output.stdout, flush=True)
    if output.returncode or "--- PASS: TestFlutterVlessCopy " not in output.stdout:
        raise AssertionError("Real SOCKS decoder copy check failed or missing")
    overlay.write_text(json.dumps({"Replace": files}), encoding="utf-8")
    binary = target / TUN
    subprocess.run(["go", "build", *FLAGS, "-overlay", str(overlay), "-o", str(binary), "."],
                   cwd=source, env=env, check=True, timeout=300)
    subprocess.run(["go", "mod", "verify"], cwd=source, env=env, check=True, timeout=90)
    require_clean(source)
    return dict(tun_sha256=digest(binary), source_sha256=digest(backing), read_from_test=True)


class CopyPair:
    def __init__(self, directory):
        source = directory.parent / "windows-copy-src"
        require_clean(source)
        self.directory = directory
        self.shared = {name: digest(directory / name) for name in SHARED}
        arms = {}
        for arm in ("A", "B"):
            target = directory / ("copy-" + arm)
            target.mkdir()
            for name in SHARED:
                shutil.copyfile(directory / name, target / name)
            arms[arm] = build(source, target, arm)
        if arms["A"]["tun_sha256"] == arms["B"]["tun_sha256"]:
            raise AssertionError("Overlay did not change the test executable")
        self.receipt = dict(revision=REVISION, toolchain=GO, flags=FLAGS, shared=self.shared,
                            go_sum_sha256=digest(source / "go.sum"), arms=arms,
                            control_matches_release=arms["A"]["tun_sha256"] == ab.PINNED[TUN],
                            gomaxprocs_env="unset", scope="Two rebuilt tun2socks binaries, published Xray and Wintun")
        ab.write(directory / "copy-build-results.json", self.receipt)

    def probe(self, arm):
        target = self.directory / ("copy-" + arm)
        if (any(digest(target / name) != checksum for name, checksum in self.shared.items())
                or digest(target / TUN) != self.receipt["arms"][arm]["tun_sha256"]):
            raise AssertionError("Rebuilt trial files changed between measurements")
        return target / "runtime_probe.exe"

    @staticmethod
    def verify_cleanup():
        # No writes to the network. A previous capture route or address makes
        # the next trial ineligible, even if both workers already exited.
        check = (
            "$routes = @(Get-NetRoute -InterfaceAlias flutter_vless_tun -ErrorAction SilentlyContinue "
            "| Where-Object { $_.DestinationPrefix -in '0.0.0.0/1','128.0.0.0/1','10.0.85.53/32','::/1','8000::/1' }); "
            "$v4 = @(Get-NetIPAddress -InterfaceAlias flutter_vless_tun -IPAddress '10.0.85.2' "
            "-ErrorAction SilentlyContinue); $v6 = @(" + udp.smoke.tunnel_ipv6_rows() + "); "
            "if ($routes.Count -or $v4.Count -or $v6.Count) { exit 1 }; exit 0"
        )
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", check],
                       timeout=20, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, type=Path)
    directory = parser.parse_args().directory.resolve()
    admit(directory)
    import psutil
    pair = CopyPair(directory)
    if not ab.compare(directory, psutil, ab.ProcessCycles(), copy_pair=pair)["passed"]:
        raise SystemExit("UDP copy ABBA gates failed. See ab-results.json.")


if __name__ == "__main__":
    main()
