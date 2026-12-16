"""Compile the fixture's real sender with a deterministic local sendto stub."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

FIXTURES = Path(__file__).resolve().parents[1]
APP = Path("example/ios/Runner/AppDelegate.swift")


def sender_source(folder):
    target = folder / APP
    target.parent.mkdir(parents=True)
    shutil.copyfile(FIXTURES.parents[1] / APP, target)
    for version in ("142", "146-delta", "154-udp-delta", "154-go-delta",
                    "156-attribution-delta", "157-flows-delta", "159-sender-delta"):
        patch = FIXTURES / f"ios-owned-profile-{version}.patch"
        subprocess.run(["git", "apply", "--include=" + str(APP), str(patch)], check=True, cwd=folder)
    source = target.read_text().split("private enum OwnedPerformanceUDP {", 1)[1]
    sender = source[source.index("  final class Sender:"):source.index("  struct Flow {")]
    if sender.count("Darwin.sendto(") != 1:
        raise ValueError("unexpected send path")
    return sender.replace("Darwin.sendto(", "stub(")


STUB = """
import Foundation
import Darwin

enum Probe {
  static let size = 1280, rate = 4096, burst = 8, count = 24
  static let size4 = socklen_t(MemoryLayout<sockaddr_in>.size)
  static var now: Double { ProcessInfo.processInfo.systemUptime }

  static func stub(_ limit: Int32, _ packet: UnsafeRawPointer, _ bytes: Int,
                   _ flags: Int32, _ peer: UnsafePointer<sockaddr>, _ length: socklen_t) -> Int {
    let id = Int32(bigEndian: packet.load(as: Int32.self))
    if id < abs(limit) { return bytes }
    if limit < 0 { return bytes - 1 }
    errno = ENOBUFS
    return -1
  }
"""

CHECK = """
}

for flows in [1, 4, 8] {
  for limit in -24...24 {
    let sender = Probe.Sender()
    sender.send(fd: Int32(limit), peers: Array(repeating: sockaddr_in(), count: flows),
                start: Probe.now, templates: Array(repeating: 0, count: Probe.size * 256))
    precondition(sender.sent == abs(limit))
    precondition(sender.code == (abs(limit) == 24 ? 0 : (limit < 0 ? EIO : ENOBUFS)))
    precondition(sender.bins.reduce(0, +) == sender.sent, "partial burst missing from sender bins")
  }
}
"""


@unittest.skipUnless(sys.platform == "darwin", "requires Swift and Darwin clocks")
class SenderTests(unittest.TestCase):
    def test_partial_burst_accounting(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            source = folder / "sender.swift"
            source.write_text(STUB + sender_source(folder) + CHECK)
            subprocess.run(["xcrun", "swiftc", str(source), "-o", "sender"], cwd=folder, check=True)
            subprocess.run(["./sender"], cwd=folder, check=True, timeout=30)


if __name__ == "__main__":
    unittest.main()
