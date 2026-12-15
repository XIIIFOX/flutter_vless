"""Build the portable UDP queue independently of the diagnostic worker."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

import runtime_udp_copy_ab as pair
import runtime_udp_worker_ab as ab

TESTS = ("Scope", "Delivery", "Pressure", "Readback", "Retry", "Close", "Association")
SOURCE = Path(__file__).resolve().parents[2] / "third_party/tun2socks-udp-queue"


class Portable:
    verify_cleanup = staticmethod(pair.CopyPair.verify_cleanup)

    def __init__(self, directory):
        source = directory.parent / "windows-copy-src"
        pair.require_clean(source)
        self.directory = folder = directory / "portable-B"
        folder.mkdir()
        self.shared = {name: pair.digest(directory / name) for name in pair.SHARED}
        for name in self.shared:
            shutil.copyfile(directory / name, folder / name)
        env = dict(os.environ, GOTOOLCHAIN="local", GOOS="windows", GOARCH="amd64", GOAMD64="v1",
                   CGO_ENABLED="0", GOWORK="off", GOFLAGS="")
        if subprocess.check_output(["go", "env", "GOVERSION"], cwd=source, env=env,
                                   timeout=15, text=True).strip() != pair.GO:
            raise RuntimeError("Need the published tun2socks Go toolchain")
        subprocess.run([sys.executable, "-B", str(SOURCE / "prepare.py"), "windows", str(source),
                        str(folder / "queue")], check=True, env=env, timeout=60)
        overlay = str(folder / "queue/overlay.json")
        tests = subprocess.run(["go", "test", "-mod=readonly", "-vet=off", "-count=1", "-v",
                                "-overlay", overlay, "-run", "^TestFV", "./proxy"],
                               cwd=source, env=env, text=True, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=300)
        print(tests.stdout, flush=True)
        if tests.returncode or not all("--- PASS: TestFV" + name + " " in tests.stdout for name in TESTS):
            raise RuntimeError("Missing portable UDP queue tests")
        binary = folder / pair.TUN
        subprocess.run(["go", "build", *pair.FLAGS, "-overlay", overlay, "-o", str(binary), "."],
                       check=True, cwd=source, env=env, timeout=300)
        subprocess.run(["go", "mod", "verify"], cwd=source, env=env, check=True, timeout=90)
        pair.require_clean(source)
        image = binary.read_bytes()
        if not all(name in image for name in (b"proxy.fvLocalQueue", b"proxy.(*fvQueue).promote")):
            raise AssertionError("Missing queue in tun2socks")
        self.receipt = dict(revision=pair.REVISION, toolchain=pair.GO, shared=self.shared,
                            tests=list(TESTS), arms={"B": dict(tun_sha256=pair.digest(binary))},
                            runtime_socket_readback=False,
                            sources={p.name: pair.digest(p) for p in (folder / "queue").glob("*.go")})
        ab.write(directory / "portable-build-results.json", self.receipt)

    def probe(self, arm):
        if (arm != "B" or pair.digest(self.directory / pair.TUN) != self.receipt["arms"][arm]["tun_sha256"] or
                any(pair.digest(self.directory / n) != h for n,h in self.shared.items())):
            raise AssertionError("Portable worker identity changed")
        return self.directory / "runtime_probe.exe"
