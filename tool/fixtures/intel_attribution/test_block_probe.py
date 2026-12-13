"""Offline replay of block 623 and independent ranking of waits after byte zero."""
from pathlib import Path
import subprocess
import tempfile

from block_probe import instrument
from instrument import pace

root = Path(__file__).parent
with tempfile.TemporaryDirectory() as temp:
    scratch = Path(temp)
    probe = scratch/'probe.swift'
    probe.write_bytes((root.parent/'macos_native_tcp_utun_probe.swift').read_bytes())
    subprocess.run(['patch','-s',str(probe)],input=(root/'stages.patch').read_bytes(),check=True)
    probe_text = pace(probe.read_text())
    # fv_start/lookup hooks are external to the two structs used below.
    for stride in (1,16):
        code = instrument(probe_text,stride)
        assert f'let burstSize = {stride}' in code
        for count in (800,288000):
            slots = [i//stride*stride + stride//2 for i in range(count)]
            assert slots[0] == stride//2 and slots[-1] == count - stride + stride//2
            assert slots[::stride] == list(range(stride//2,count,stride))
            if stride == 16:
                # Recorded 10.1211 s failure, last group formerly due at 9.9875 s.
                duration = (slots[-1]/80 + .1134436 + .019809666)
                assert abs(count*65536*8/duration/1e6 - 41.94304) < .4194304
    start = code.index('private struct TransferFailure:')
    end = code.index('// Diagnostic sender only.',start)
    source = r'''
import Darwin
import Foundation

private var call = 0
private func readPart(_ fd: Int32, _ dst: UnsafeMutableRawPointer, _ n: Int, _ flags: Int32) -> Int {
    call += 1
    let size = call == 1 ? 23736 : n
    memset(dst,0x7b,size)
    return size
}
''' + code[start:end].replace('let count = recv(', 'let count = readPart(') + r'''
private func test() throws {
    let index = 623, offset = index * 65536
    let actual = try readExactBlock(-1, expected: Data(repeating:0x7b,count:65536), streamOffset:offset)
    precondition(actual.interior?.offset == 40852664 && actual.interior?.bytes == 41800)
    var samples = InteriorEvents()
    // Deterministic elapsed times. A larger initial delay and many smaller
    // interior waits must leave the historical 1.94 s event in first place.
    for chunk in 0..<640 {
        let pos = chunk * 65536
        let first = Double(chunk)*5
        let delay = chunk == index ? 1.940688836 : chunk == 626 ? 0.37558 : 0.002
        let prefix = chunk == 626 ? 31632 : 23736
        let part = InteriorReceive(offset:pos+prefix, bytes:65536-prefix, start:first, end:first+delay)
        let test = BlockReceiveTiming(readStartedAt:first-2, firstReceiveAt:first,
            lastReceiveAt:first+delay, verifiedAt:first+delay, calls:2, slowestOffset:pos,
            slowestBytes:prefix, slowestStart:first-2, slowestEnd:first,
            largestBetweenCalls:0, interior:part)
        samples.record(chunk:chunk,timing:test,previous:first-2)
        samples.drain(through:chunk-4,attach:attach)
    }
    samples.drain(through:640,attach:attach)
    let r = samples.receipt
    let top = r["longest"] as! [[String:Any]]
    precondition(r["pending"] as! Int == 0 && r["split_blocks"] as! Int == 640)
    precondition(r["ge_1s"] as! Int == 1 && r["ge_250ms"] as! Int == 2)
    precondition(top.count == 12 && top[0]["offset"] as! Int == 40852664)
    precondition(top[1]["offset"] as! Int == 626*65536+31632)
    var acks = AckTimes()
    acks.add(number:4,uptime:10)
    acks.add(number:4,uptime:40)
    precondition(acks.last(number:4,before:30) == 10)
    precondition(acks.last(number:4,before:8) == nil)
    for i in 0..<4096 { acks.add(number:9,uptime:UInt64(50+i)) }
    precondition(acks.last(number:4,before:5000) == nil)
}
private func attach(_ row: inout [String:Any], _ index:Int, _ t:BlockReceiveTiming) {
    row["block_index"] = index
    row["offset"] = t.slowestOffset
}
try test()
print("PASS interior offset replay, independent ranking, ACK duplicates and expiry")
'''
    src = scratch/'main.swift'
    src.write_text(source)
    binary = scratch/'test'
    subprocess.run(['xcrun','swiftc','-O',str(src),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True,timeout=15)
