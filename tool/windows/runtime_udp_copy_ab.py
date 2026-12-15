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
    modes = [mode for mode in ("copy", "receive", "adaptive", "origin") if os.getenv(f"UDP_{mode.upper()}_AB") == "true"]
    if (len(modes) != 1 or os.getenv("VLESS_FIXTURE_TRANSPORT") != f"udp-{modes[0]}-ab"
            or any(os.getenv(key) == "true" for key in ("UDP_WORKER_AB", "UDP_RECOVERY_PAIR", "TCP_CHURN"))):
        raise SystemExit("Requires exactly one admitted UDP tun2socks comparison")
    if not ab.PINNED.items() <= ab.hashes(directory).items():
        raise AssertionError("Unexpected published runtime")
    return modes[0]


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def bounded(original):
    anchor = b"addr, payload, err := socks5.DecodeUDPPacket(b)"
    if original.count(anchor) != 1 or original.count(b"copy(b, payload)") != 1:
        raise ValueError("Pinned SOCKS decoder changed")
    return original.replace(anchor, anchor.replace(b"(b)", b"(b[:n])"))


def receive_buffer(original, *, adaptive=False):
    # Insert once, after socket creation and before the goroutine takes
    # ownership of it. The named error also triggers upstream TCP cleanup.
    signature = b"func (ss *Socks5) DialUDP(*M.Metadata)"
    anchor = b"pc, err := dialer.ListenPacket(\"udp\", \"\")"
    start = b"\tgo func() {"
    if original.count(signature) != 1 or original.count(anchor) != 1:
        raise ValueError("Pinned SOCKS dialer changed")
    head, tail = original.split(anchor)
    if tail.count(start) != 1 or b"socks5.DecodeUDPPacket(b)" not in tail:
        raise ValueError("Expected upstream UDP receiver and association lifetime")
    check = (b"\tif err = fixtureReceiveBuffer(pc, ss.Addr(), fixtureMetadata); err != nil {\n"
             b"\t\tpc.Close()\n\t\treturn nil, err\n\t}\n")
    if adaptive:
        check = b"\tpc = fixtureAdaptiveSocket(pc, ss.Addr(), fixtureMetadata)\n"
    if b"\r\n" in original:
        check = check.replace(b"\n", b"\r\n")
    return (head.replace(signature, signature.replace(b"*M.Metadata", b"fixtureMetadata *M.Metadata"))
            + anchor + tail.replace(start, check + start))


def require_clean(source):
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, timeout=15, text=True)
    if head.strip() != REVISION or subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=all"], cwd=source, timeout=15):
        raise AssertionError("Expected the clean tun2socks v2.6.0 checkout")


def build(source, target, arm, mode, *, checkpoints=False):
    # The source tree stays clean. Both builds overlay the exact same path.
    # Run a socket-free regression on the real ReadFrom, then omit the test
    # file from the executable builds.
    decoder = source / "proxy" / "socks5.go"
    original = decoder.read_bytes()
    backing = target / "socks5.go"
    patch = {"copy": bounded, "receive": receive_buffer,
             "adaptive": lambda raw: receive_buffer(raw, adaptive=True)}[mode]
    backing.write_bytes(original if arm == "A" else patch(original))
    overlay = target / "overlay.json"
    files = {str(decoder): str(backing)}
    adaptive = mode == "adaptive" and arm == "B"
    if mode in ("receive", "adaptive") and arm == "B":
        helper = target / f"fixture_{mode}_windows.go"
        shutil.copyfile(Path(__file__).resolve().with_name(f"udp_{mode}_fixture_windows.go.in"), helper)
        files[str(decoder.with_name(helper.name))] = str(helper)
    test = target / "fixture_test.go"
    shutil.copyfile(Path(__file__).resolve().with_name("udp_copy_fixture_test.go.in"), test)
    test_path = source / "proxy" / "flutter_vless_copy_test.go"
    tests = {str(test_path): str(test)}
    pattern = "^TestFlutterVlessCopy$"
    if adaptive:
        traffic = target / "fixture_adaptive_test.go"
        shutil.copyfile(Path(__file__).resolve().with_name("udp_adaptive_fixture_test.go.in"), traffic)
        tests[str(decoder.with_name(traffic.name))] = str(traffic)
        pattern = "^Test(FlutterVlessCopy|AdaptiveAdmission|AdaptiveLoopback)$"
    overlay.write_text(json.dumps({"Replace": {**files, **tests}}), encoding="utf-8")
    env = dict(os.environ, GOTOOLCHAIN="local", GOOS="windows", GOARCH="amd64", GOAMD64="v1",
               CGO_ENABLED="0", GOWORK="off", GOFLAGS="")
    if subprocess.check_output(["go", "env", "GOVERSION"], cwd=source, env=env,
                               timeout=15, text=True).strip() != GO:
        raise RuntimeError("Need the published tun2socks Go toolchain")
    output = subprocess.run(["go", "test", "-mod=readonly", "-vet=off", "-count=1", "-v",
                             "-overlay", str(overlay), "-run", pattern, "./proxy"],
                            cwd=source, env=dict(env, VLESS_COPY_ARM=arm if mode == "copy" else "A"),
                            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
    print(output.stdout, flush=True)
    if output.returncode or "--- PASS: TestFlutterVlessCopy " not in output.stdout:
        raise AssertionError("SOCKS decoder or socket admission tests failed or missing")
    waves = []
    if adaptive:
        waves = [json.loads(line.split("=", 1)[1]) for line in output.stdout.splitlines()
                 if line.startswith("ADAPTIVE_WAVE=")]
        if ("--- PASS: TestAdaptiveAdmission " not in output.stdout or
                "--- PASS: TestAdaptiveLoopback " not in output.stdout or
                [row["wave"] for row in waves] != [1, 2] or
                any(row["verified"] != 16384 or row["promoted"] + row["denied"] != row["sockets"] or
                    row["sockets"] != 64 or not 0 < row["peak_extra"] <= 8388608 or
                    row["after_close"] != 0 or min(row["promoted"], row["denied"]) < 1 for row in waves)):
            raise AssertionError("Missing or invalid adaptive loopback budget evidence")
    extra = {}
    if checkpoints:
        if not adaptive or arm != 'B':
            raise ValueError("Checkpoints require the dedicated adaptive B worker")
        import runtime_udp_checkpoint
        extra = runtime_udp_checkpoint.overlay(source, target)
        if not extra or files.keys() & extra.keys():
            raise ValueError("Missing or overlapping stage instrumentation")
        files.update(extra)
    overlay.write_text(json.dumps({"Replace": files}), encoding="utf-8")
    binary = target / TUN
    subprocess.run(["go", "build", *FLAGS, "-overlay", str(overlay), "-o", str(binary), "."],
                   cwd=source, env=env, check=True, timeout=300)
    subprocess.run(["go", "mod", "verify"], cwd=source, env=env, check=True, timeout=90)
    require_clean(source)
    return dict(tun_sha256=digest(binary), source_sha256=digest(backing), read_from_test=True,
                checkpoint_inputs=sorted(digest(Path(path)) for path in extra.values()),
                bounded_copy=mode == "copy" and arm == "B",
                loopback_waves=waves,
                helper_sha256=digest(helper) if mode in ("receive", "adaptive") and arm == "B" else None)


class CopyPair:
    def __init__(self, directory, mode="copy", *, factor="queue", checkpoints=False):
        if checkpoints and (mode != "origin" or factor != "parallelism"):
            raise ValueError("Only instrument the sustained comparison")
        if mode not in ("copy", "receive", "adaptive", "origin"):
            raise ValueError("Unexpected tun2socks experiment")
        self.mode = mode
        self.factor = factor
        if self.factor not in ("queue", "parallelism", "phase") or (self.factor != "queue" and mode != "origin"):
            raise ValueError("Invalid origin comparison")
        source = directory.parent / "windows-copy-src"
        require_clean(source)
        self.directory = directory
        self.shared = {name: digest(directory / name) for name in SHARED}
        arms = {}
        # Both origin trials run the very same adaptive executable.
        origin = mode == "origin"
        for arm in (("B",) if origin else ("A", "B")):
            target = directory / (mode + "-" + arm)
            target.mkdir()
            for name in SHARED:
                shutil.copyfile(directory / name, target / name)
            arms[arm] = build(source, target, arm, "adaptive" if origin else mode, checkpoints=checkpoints)
        if origin:
            arms["A"] = arms["B"]
        elif arms["A"]["tun_sha256"] == arms["B"]["tun_sha256"]:
            raise AssertionError("Overlay did not change the test executable")
        self.receipt = dict(mode=mode, revision=REVISION, toolchain=GO, flags=FLAGS, shared=self.shared,
                            go_sum_sha256=digest(source / "go.sum"), arms=arms,
                            control_matches_release=arms["A"]["tun_sha256"] == ab.PINNED[TUN],
                            gomaxprocs_env="unset", scope="Two rebuilt tun2socks binaries, published Xray and Wintun")
        if origin:
            scopes = {
                "queue": "Only B requests 512 KiB SO_RCVBUF on the Xray SOCKS UDP outbound.",
                "parallelism": "Both request 512 KiB on Xray. B sets GOMAXPROCS=1 for both workers.",
                "phase": "Both request 512 KiB on Xray. B shifts group phase by up to 0.977 ms.",
            }
            self.receipt.update(scope=scopes[self.factor], factor=self.factor, xray_capacity_readback=False)
            if self.factor == "parallelism":
                self.receipt["gomaxprocs_env"] = {"A": "unset", "B": "1"}
        ab.write(directory / (mode + "-build-results.json"), self.receipt)

    def probe(self, arm):
        target = self.directory / (self.mode + "-" + ("B" if self.mode == "origin" else arm))
        if (any(digest(target / name) != checksum for name, checksum in self.shared.items())
                or digest(target / TUN) != self.receipt["arms"][arm]["tun_sha256"]):
            raise AssertionError("Rebuilt trial files changed between measurements")
        return target / "runtime_probe.exe"

    def receive_receipt(self, report, trial):
        mode = "adaptive" if self.mode == "origin" else self.mode
        if mode not in ("receive", "adaptive") or (self.mode != "origin" and report["arm"] != "B"):
            raise ValueError("Only the receive-buffer candidate produces a receipt")
        pid = report["samples"]["udp"][0]["processes"]["tun2socks"]["pid"]
        folder = self.directory / (self.mode + "-B")
        path = folder / f"udp-{mode}-{pid}.json"
        if list(folder.glob(f"udp-{mode}-*.json")) != [path]:
            raise AssertionError("Expected exactly one owned SOCKS receive-buffer receipt")
        data = json.loads(path.read_text(encoding="utf-8"))
        if (data["pid"] != pid or data["status"] != "ok" or data["family"] != int(report["transport"][-1])
                or not 0 < data["before"] < data["requested"] == data["after"] == 524288):
            raise AssertionError("The candidate receive buffer was not confirmed by Winsock")
        if mode == "adaptive" and (data["burst"] != 32 or not 0 <= data["window_us"] <= 100000
                                        or data["budget"] != 8388608):
            raise AssertionError("The adaptive promotion did not match the expected workload")
        # Move the per-PID evidence away before Windows can reuse that PID.
        path.rename(self.directory / (trial.name + "-buffer.json"))
        return data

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
    mode = admit(directory)
    import psutil
    pair = CopyPair(directory, mode, factor=os.getenv("UDP_ORIGIN_FACTOR") or "queue")
    if not ab.compare(directory, psutil, ab.ProcessCycles(), copy_pair=pair)["passed"]:
        raise SystemExit(f"UDP {mode} ABBA gates failed. See ab-results.json.")


if __name__ == "__main__":
    main()
