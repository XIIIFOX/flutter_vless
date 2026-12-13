"""Compile only the clock on macOS and test absolute deadlines without any networking."""
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess

from instrument import pace

root = Path(__file__).parent
with TemporaryDirectory() as scratch:
    main = Path(scratch)/'main.swift'
    probe = root.parent/'macos_native_tcp_utun_probe.swift'
    staged = Path(scratch)/'probe.swift'
    staged.write_text(probe.read_text())
    subprocess.run(['patch','-s',str(staged)], input=(root/'stages.patch').read_bytes(),check=True)
    test = pace(staged.read_text())
    assert test.count('originTiming.deadlines.wait(until: scheduledAt)') == 1
    assert test.count('row["origin_timer"]') == 1
    main.write_text('import Darwin\nimport Foundation\n' + (root/'pacing.swift').read_text() + '''
private var clock = OriginDeadlines()
let target = ProcessInfo.processInfo.systemUptime + 0.003
clock.wait(until: target)
precondition(ProcessInfo.processInfo.systemUptime >= target - 0.000001)
clock.wait(until: target - 1)
clock.record(index: 1, deadline: 23, resumed: 23.249)
clock.record(index: 2, deadline: 24, resumed: 24.250)
clock.record(index: 43727, deadline: 1395.618953261, resumed: 1396.611872813)
precondition(clock.waits == 3 && clock.late250ms == 2 && clock.slowestBlock == 43727)
precondition(abs(clock.maxOvershoot - 0.992919552) < 1e-8)
print("PASS absolute deadlines and historical sender overrun")
''')
    binary = Path(scratch)/'timer'
    subprocess.run(['xcrun','swiftc','-O',str(main),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True,timeout=10)
