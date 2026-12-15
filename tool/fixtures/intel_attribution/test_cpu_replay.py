"""Check all deadlines offline, without starting a tunnel."""
from pathlib import Path
import subprocess
import tempfile

from cpu_replay import confirmation, prepare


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
    assert 'window673: false' in source
    assert 'window673: true' in prepare(original, recovery='window-673')
    small, large = (prepare(original, recovery='window-673', study_mtu=n) for n in (4000, 8000))
    assert small == prepare(original, recovery='window-673')
    assert small.replace('private let mtu = 4000', 'private let mtu = 8000') == large
    candidate = confirmation(original)
    assert 'udp-copy-buffer-nums: 5' in candidate and 'udp-copy-buffer-nums: 5' not in large
    for token in ('private let mtu = 8000', 'row["interior_reads"]', 'let scheduledAt = started + replayDeadline('):
        assert candidate.count(token) == 1
    try:
        prepare(original, uniform_hour=True, recovery='window-673', study_mtu=8000)
    except ValueError:
        pass
    else:
        raise AssertionError('The normal hour must retain the consumer MTU')
    with tempfile.TemporaryDirectory() as tmp:
        program = Path(tmp)/'main.swift'
        program.write_text((root/'cpu_replay.swift').read_text() + '''
for fast in [false, true] {
    for i in 0...800 {
        precondition(replayDeadline(i, total: 800, window673: fast) == Double(i) / 80)
    }
    let recovery = fast ? [9.102780314, 3.479256702, 2.417962984] : [5.35, 6.10, 3.55]
    let expected = [5.0, 5, 5] + recovery + recovery + [5, 5, 5]
    for i in 0..<14400 {
        let dt = replayDeadline(i+1, total: 14400, window673: fast) - replayDeadline(i, total: 14400, window673: fast)
        precondition(abs(dt * 400 - expected[i / 400 % 12]) < 1e-8)
    }
    precondition(replayDeadline(14400, total: 14400, window673: fast) == 180)
}
for i in 0...288000 {
    let deadline = replayDeadline(i, total: 288000, window673: true)
    let start = i < 14400 ? 0 : 273600
    let expected = (14400..<273600).contains(i) ? Double(i) / 80 :
        Double(start) / 80 + replayDeadline(i - start, total: 14400, window673: true)
    precondition(abs(deadline - expected) < 1e-8)
}
''')
        subprocess.run(['xcrun', 'swift', str(program)], check=True, timeout=60)
    print('PASS six balanced pairs of 75 MiB transfers and one uniform reconnect')


if __name__ == '__main__':
    test_schedule()
