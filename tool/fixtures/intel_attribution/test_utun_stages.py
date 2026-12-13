#!/usr/bin/env python3
"""Exercise the instrumented Swift ledger and block timings offline, with no tunnel or sockets."""
from pathlib import Path
import json
import subprocess
import sys
import tempfile

swift = Path(sys.argv[1]).read_text()
def section(start, end):
    i = swift.index(start)
    return swift[i:swift.index(end, i)]

program = '''
import Foundation
import Darwin

// A blocked read for bytes 7..11 followed by a short third read.
private var reads = 0
private func fixtureRead(_ fd: Int32, _ dst: UnsafeMutableRawPointer, _ count: Int, _ flags: Int32) -> Int {
    reads += 1
    if reads == 1 { errno = EINTR; return -1 }
    if reads == 3 { Thread.sleep(forTimeInterval: 0.01) }
    let n = reads == 2 ? 7 : reads == 3 ? 5 : count
    memset(dst, 0x7b, n)
    return n
}

''' + section('private func emitReceipt(', 'private func command(').replace('let count = recv(', 'let count = fixtureRead(') + section('private struct UtunWrites {', 'private struct DownlinkProgress') + '''
private struct Flow {
    var writes = UtunWrites()
''' + section('    func stages(start:', '    func expectWorkerStop(').replace('lock.withLock { writes.lookup(start: start, end: end, slowest: slowest) }', 'writes.lookup(start: start, end: end, slowest: slowest)') + '''
}
private func testLedger() throws {
    var flow = Flow()
    let originTiming = OriginTiming()
    let blockSize = 65536
    let chunks = 3600 * 80
    let offered = chunks * blockSize
    let firstSequence = UInt32.max - 123
    flow.writes.syn(firstSequence &- 1)
    var offset = 0
    while offset < offered {
        let n = min(3960, offered - offset)
        let seq = firstSequence &+ UInt32(truncatingIfNeeded: offset)
        let at = Double(offset) / 5242880.0
        flow.writes.record(sequence: seq, length: n, batch: at, started: at, completed: at + 0.0001)
        offset += n
    }
    precondition(flow.writes.nextOffset == offered)
    precondition(flow.writes.lookup(start: 0, end: blockSize, slowest: 7).status == "expired")
    precondition(flow.writes.lookup(start: offered, end: offered+1, slowest: offered).status == "write_not_recorded")
    let premature = flow.writes.lookup(start: offered - blockSize, end: offered, slowest: offered - 16)
    precondition(premature.status == "complete")
    precondition(premature.first!.start < offered-blockSize)
    precondition(premature.first!.end > offered-blockSize)
    precondition(premature.last!.end == offered)
    for i in chunks-513..<chunks {
        let now = ProcessInfo.processInfo.systemUptime
        originTiming.recordGeneration(sequence: i, scheduledAt: now, pacingStartedAt: now, payloadStartedAt: now)
        originTiming.recordSendReturn(sequence: i, startedAt: now)
    }
    precondition(originTiming.block(chunks-513) == nil)
    precondition(originTiming.block(chunks-512) != nil)
''' + section('        func attachBlockStages(', '        // The client may finish a receive') + '''
    let timing = try readExactBlock(-1, expected: Data(repeating: 0x7b, count: blockSize), streamOffset: offered-blockSize)
    precondition(timing.calls == 3 && timing.slowestOffset == offered-blockSize+7 && timing.slowestBytes == 5)
    var event: [String: Any] = [:]
    attachBlockStages(&event, chunk: chunks-1, timing: timing)
    emitReceipt("STAGES", event)
    flow.writes.record(sequence: 123, length: 1, batch: 1, started: 1, completed: 1)
    precondition(flow.writes.lookup(start: offered, end: offered+1, slowest: offered).status == "noncontiguous_or_missing_syn")
    precondition(flow.writes.nextOffset == offered)
    reads = 3
    do {
        _ = try readExactBlock(-1, expected: Data(repeating: 0x42, count: 256), streamOffset: offered)
        preconditionFailure("corrupt payload must fail")
    } catch let e as TransferFailure {
        precondition(e.kind == "byte_mismatch" && e.streamOffset == offered)
    }
}
try testLedger()
'''
with tempfile.TemporaryDirectory() as td:
    src = Path(td)/'main.swift'
    exe = Path(td)/'test'
    src.write_text(program)
    subprocess.run(['xcrun','swiftc','-O',str(src),'-o',str(exe)], check=True)
    line = subprocess.check_output([str(exe)], text=True, timeout=25)
    row = json.loads(line.split('STAGES=',1)[1])
    if not (row['utun_trace_status']=='complete' and row['block_index']==287999
            and row['origin_previous_send_returned_uptime_s']<=row['origin_generated_uptime_s']
            and row['utun_last']['end_offset_exclusive']==18874368000):
        raise ValueError('bad stage receipt')
    for stage, offset in [('utun_first',row['stream_offset']), ('utun_previous_last', row['stream_offset']-1),
                          ('utun_last',18874367999), ('utun_slowest_recv',row['client_slowest_recv_offset'])]:
        if not row[stage]['start_offset'] <= offset < row[stage]['end_offset_exclusive']:
            raise ValueError('incorrect byte mapping')
print('PASS Swift stage ledger: hour offsets, TCP sequence wrap, inter-block segments, truncated history, discontinuity, multi-recv and checksum guard')
