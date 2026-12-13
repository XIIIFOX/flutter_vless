"""Check all deadlines offline, without starting a tunnel."""
from pathlib import Path
import subprocess
import tempfile

from cpu_replay import prepare


def test_schedule():
    root = Path(__file__).parent
    original = (root.parent/'macos_native_tcp_utun_probe.swift').read_text()
    hour = prepare(original, uniform_hour=True)
    assert 'replayDeadline' not in hour
    assert hour.count('let scheduledAt = started + Double(index) / Double(chunksPerSecond)') == 1
    assert hour.count('row["interior_reads"]') == 1
    assert hour.count('emitReceipt("FV_ADAPTER_CPU"') == 1
    source = prepare(original)
    assert source.count('let scheduledAt = started + replayDeadline(') == 1
    assert source.count('emitReceipt("FV_ADAPTER_CPU"') == 1
    with tempfile.TemporaryDirectory() as tmp:
        program = Path(tmp)/'main.swift'
        program.write_text((root/'cpu_replay.swift').read_text() + '''
for i in 0...800 {
    precondition(replayDeadline(i, total: 800) == Double(i) / 80)
}
let expected = [5.0, 5, 5, 5.35, 6.10, 3.55, 5.35, 6.10, 3.55, 5, 5, 5]
for i in 0..<14400 {
    let dt = replayDeadline(i+1, total: 14400) - replayDeadline(i, total: 14400)
    precondition(abs(dt * 400 - expected[i / 400 % 12]) < 1e-8)
}
precondition(replayDeadline(14400, total: 14400) == 180)
''')
        subprocess.run(['xcrun', 'swift', str(program)], check=True, timeout=60)
    print('PASS six balanced pairs of 75 MiB transfers and one uniform reconnect')


if __name__ == '__main__':
    test_schedule()
