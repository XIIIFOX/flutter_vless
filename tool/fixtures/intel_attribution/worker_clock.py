"""Measure time actively executing vs elapsed time at the two Swift handoffs."""
from pathlib import Path
import sys
from instrument import replace


def instrument(bridge, probe, root):
    b = bridge.read_text()
    b = replace(b,'import HevSocks5Tunnel','import HevSocks5Tunnel\n'+Path(__file__).with_suffix('.swift').read_text())
    b = replace(b,'''            self.queue.async {
                self.readPending = false''','''            let submitted = WorkerInterval()
            defer { submitted.finish("submit_call", count: packets.count) }
            self.queue.async {
                let handling = WorkerInterval()
                defer {
                    handling.finish("encode_and_flush", count: packets.count)
                    WorkerHistory.shared.add("submitted_to_started", submitted.began, handling.began, 0, packets.count)
                }
                self.readPending = false''')
    b = replace(b,'''    private func receiveFromWorker() {
        guard !closed else { return }''','''    private func receiveFromWorker() {
        let receiving = WorkerInterval()
        guard !closed else { return }''')
    b = replace(b,'''        if active && !packets.isEmpty {
            if flow.writePackets''','''        receiving.finish("receive_datagrams", count: packets.count)
        if active && !packets.isEmpty {
            let writing = WorkerInterval()
            defer { writing.finish("write_flow", count: packets.count) }
            if flow.writePackets''')
    s = probe.read_text()
    s = replace(s,'''                var packets: [Data] = []
                for _ in 0..<64''','''                let drain = WorkerInterval()
                var packets: [Data] = []
                for _ in 0..<64''')
    s = replace(s,'''                    completionHandler(packets, Array(repeating: NSNumber(value: AF_INET), count: packets.count))''',
                '''                    drain.finish("utun_read_batch", count: packets.count)
                    let completion = WorkerInterval()
                    completionHandler(packets, Array(repeating: NSNumber(value: AF_INET), count: packets.count))
                    completion.finish("completion", count: packets.count)''')
    s = replace(s,'''        let startedAt = ProcessInfo.processInfo.systemUptime
        let (count, error)''','''        let receive = WorkerInterval()
        let startedAt = ProcessInfo.processInfo.systemUptime
        let (count, error)''')
    s = replace(s,'''        let returnedAt = ProcessInfo.processInfo.systemUptime''',
                '''        let returnedAt = ProcessInfo.processInfo.systemUptime
        if offset > 0 { receive.finish("client_interior_recv") }''')
    s = replace(s,'                row["socket_clock"] = socketClock.receipt(from: clockBegin, to: timing.verifiedAt)',
                '''                row["socket_clock"] = socketClock.receipt(from: clockBegin, to: timing.verifiedAt)
                row["worker_events"] = WorkerHistory.shared.events(from: clockBegin-0.010, until: timing.verifiedAt)''')
    stage=root/'src/fv-stage.h'
    session=root/'src/hev-socks5-session-tcp.c'
    h=replace(stage.read_text(),'    uint64_t offset, end, enter, before_read, after_read, after_output;',
              '''    uint64_t offset, end, enter, before_read, after_read, after_output, cpu_start, cpu_duration;''')
    h=replace(h,'    fv_now.after_output = fv_clock();','''    fv_now.after_output = fv_clock();
    fv_now.cpu_duration = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID)-fv_now.cpu_start;''')
    h=replace(h,'s.acknowledged,s.output_errors};','s.acknowledged,s.output_errors,s.cpu_duration};')
    c=replace(session.read_text(),'    fv_now.enter = fv_clock();','''    fv_now.enter = fv_clock();
    fv_now.cpu_start = clock_gettime_nsec_np(CLOCK_THREAD_CPUTIME_ID);''')
    s=replace(s,'var v = [UInt64](repeating: 0, count: 12)', 'var v = [UInt64](repeating: 0, count: 13)')
    s=replace(s,'"errors":v[11]]','"errors":v[11],"worker_cpu_ns":v[12]]')
    bridge.write_text(b)
    probe.write_text(s)
    stage.write_text(h)
    session.write_text(c)


if __name__=='__main__':
    instrument(*map(Path,sys.argv[1:4]))
