"""Portable regression for the experimental queue. No driver or VPN required."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class PressureTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("go"), "A Go installation is needed for the portable queue tests")
    def test_queue_recovery_on_host(self):
        env = dict(os.environ, GOWORK="off", GOFLAGS="")
        for key in ("GOOS", "GOARCH"):
            env.pop(key, None)
        with tempfile.TemporaryDirectory() as work:
            files = ("udp_ring_queue.go", "udp_ring_queue_test.go")
            for name in files:
                shutil.copyfile(Path(__file__).with_name(name + ".in"), Path(work) / name)
            subprocess.run(["go", "test", "-count=1", *files], cwd=work, env=env, check=True, timeout=180)


if __name__ == "__main__":
    unittest.main()
