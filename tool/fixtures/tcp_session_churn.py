"""One paced series for the hosted native TCP memory regression.

The ordinary client and the controlled origin run outside the measured process.
The origin's listening FD is inherited via stdin. Each request and response is
identified and checked independently; the client must also receive orderly EOF.
"""
import argparse
import asyncio
import json
import os
from pathlib import Path
import re
import signal
import socket
import statistics
import struct

UPLOAD_BYTES = 5 * 1024
DOWNLOAD_BYTES = 8 * 1024


def payload(sequence, size, salt):
    return struct.pack('!I', sequence) + bytes([(sequence + salt) % 251]) * (size - 4)


async def exercise(listener, connect, *, count=200, rate=10, hold=0.32):
    loop = asyncio.get_running_loop()
    seen = set()
    server_errors = []
    handlers = set()
    start_times = {}
    lifetimes = []
    application_timings = {k: [] for k in ("connect", "first_byte", "last_byte", "eof")}
    completed = set()

    async def handle(reader, writer):
        this = asyncio.current_task()
        handlers.add(this)
        try:
            request = await asyncio.wait_for(reader.readexactly(UPLOAD_BYTES), 6)
            seq, = struct.unpack_from('!I', request)
            if seq >= count or seq in seen or request != payload(seq, UPLOAD_BYTES, 17):
                raise ValueError('wrong or duplicate request payload at origin')
            seen.add(seq)
            await asyncio.sleep(hold)
            writer.write(payload(seq, DOWNLOAD_BYTES, 93))
            await asyncio.wait_for(writer.drain(), 6)
        except Exception as error:
            server_errors.append(str(error))
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 2)
            except Exception as error:
                server_errors.append(str(error))
            handlers.remove(this)

    async def client(seq):
        start_times[seq] = loop.time()
        reader, writer = await connect()
        application_timings["connect"].append(loop.time() - start_times[seq])
        try:
            writer.write(payload(seq, UPLOAD_BYTES, 17))
            await writer.drain()
            first = await reader.readexactly(1)
            application_timings["first_byte"].append(loop.time() - start_times[seq])
            if first + await reader.readexactly(DOWNLOAD_BYTES - 1) != payload(seq, DOWNLOAD_BYTES, 93):
                raise ValueError(f'wrong response payload for connection {seq}')
            application_timings["last_byte"].append(loop.time() - start_times[seq])
            # Both endpoints have finished writing the declared payload. Send a
            # real FIN here rather than making the intermediary time out an idle uplink.
            writer.write_eof()
            await writer.drain()
            if await reader.read(1):
                raise ValueError(f'trailing response bytes for connection {seq}')
            application_timings["eof"].append(loop.time() - start_times[seq])
            completed.add(seq)
        finally:
            writer.close()
            await writer.wait_closed()
        lifetimes.append(loop.time() - start_times[seq])

    server = await asyncio.start_server(handle, sock=listener, backlog=256)
    jobs = []
    async with server:
        start = loop.time()
        for seq in range(count):
            await asyncio.sleep(max(0, start + seq / rate - loop.time()))
            jobs.append(asyncio.create_task(asyncio.wait_for(client(seq), 8)))
        results = await asyncio.gather(*jobs, return_exceptions=True)
        if handlers:
            await asyncio.wait_for(asyncio.gather(*list(handlers)), 8)
    failures = [repr(v) for v in results if isinstance(v, BaseException)] + server_errors
    if failures or len(completed) != count or completed != seen:
        raise RuntimeError(f'{len(completed)}/{count} verified connections, origin {len(seen)}; {failures[:3]}')
    delay = max(abs(start_times[i] - (start + i / rate)) for i in range(count))
    return {'connections': len(completed), 'origin_verified': len(seen), 'client_verified_eof': len(completed),
            'upload_bytes': count * UPLOAD_BYTES, 'download_bytes': count * DOWNLOAD_BYTES,
            'duration_s': count / rate, 'offered_connections_per_s': rate, 'hold_s': hold,
            'launch_span_s': start_times[count - 1] - start_times[0], 'max_schedule_error_s': delay,
            'median_connection_lifetime_s': statistics.median(lifetimes),
            'application_median_s': {k: statistics.median(v) for k,v in application_timings.items()}}


class WireSessions:
    """Only packet timestamps/flags for the fixture's single loopback Vision peer."""

    def __init__(self, port):
        self.port = port
        self.flows = {}

    def record(self, line):
        match = re.search(rb'(\d+\.\d+)\s+IP\s+127\.0\.0\.1\.(\d+) > 127\.0\.0\.1\.(\d+): Flags \[([^]]+)\]', line)
        if not match:
            return
        ts = float(match[1])
        src, dst = int(match[2]), int(match[3])
        flags = match[4]
        if self.port not in (src,dst):
            return
        sender_is_client = dst == self.port
        ephemeral = src if sender_is_client else dst
        if sender_is_client and flags == b'S':
            self.flows.setdefault(ephemeral, {'syn':ts})
        f = self.flows.get(ephemeral)
        if f:
            if not sender_is_client and b'S' in flags and b'.' in flags:
                f.setdefault('syn_ack', ts)
            if b'F' in flags:
                f.setdefault('first_fin', ts)
            if b'R' in flags:
                f.setdefault('reset', ts)

    def receipt(self):
        durations = [f['first_fin']-f['syn_ack'] for f in self.flows.values()
                     if 'syn_ack' in f and 'first_fin' in f]
        return {'syn':len(self.flows),'syn_ack':sum('syn_ack' in f for f in self.flows.values()),
                'with_fin':len(durations),'with_reset':sum('reset' in f for f in self.flows.values()),
                'reset_before_fin':sum('reset' in f and f['reset'] < f.get('first_fin',float('inf')) for f in self.flows.values()),
                'median_syn_ack_to_first_fin_s': statistics.median(durations) if durations else None}


async def with_wire_observer(port, operation):
    # No packet data or addresses are retained; the capture filter excludes
    # every interface/endpoint other than the fixture's non-public REALITY peer.
    observer = await asyncio.create_subprocess_exec(
        '/usr/sbin/tcpdump','-nn','-tt','-l','-s','96','-i','lo0',
        f'ip and host 127.0.0.1 and tcp port {port} and (tcp[tcpflags] & (tcp-syn|tcp-fin|tcp-rst) != 0)',
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    packets = WireSessions(port)
    async def consume():
        async for line in observer.stdout:
            packets.record(line)
    task = asyncio.create_task(consume())
    try:
        # tcpdump can print preliminary platform warnings before the ready line.
        async def ready():
            while True:
                line = await observer.stderr.readline()
                if not line:
                    raise RuntimeError('No BPF observation of owned TCP endpoint')
                if b'listening on lo0' in line:
                    return
        await asyncio.wait_for(ready(), 5)
        traffic = await operation()
        # Allow buffered BPF records to reach stdout before interrupting capture.
        deadline = asyncio.get_running_loop().time() + 3
        while packets.receipt()['with_fin'] < traffic['connections'] and asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(.1)
    finally:
        if observer.returncode is None:
            observer.send_signal(signal.SIGINT)
        await asyncio.wait_for(observer.wait(), 5)
        await task
    report = packets.receipt()
    trailer = await observer.stderr.read()
    drops = re.search(rb'(\d+) packets? dropped by kernel', trailer)
    report['capture_kernel_drops'] = int(drops[1]) if drops else None
    traffic['outer_tcp'] = report
    return traffic


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ifindex', type=int, required=True)
    parser.add_argument('--round', type=int, choices=(1, 2, 3), required=True)
    parser.add_argument('--config', type=Path, required=True)
    args = parser.parse_args()
    client = json.loads(args.config.read_text())
    outbound, = [v for v in client['outbounds'] if v.get('tag') == 'owned-vision']
    endpoint = outbound['settings']
    if endpoint['address'] != '127.0.0.1' or not 1024 <= endpoint['port'] <= 65535:
        raise RuntimeError('Outer connection field must be the controlled local Vision peer')
    with socket.socket(fileno=os.dup(0)) as listener:
        if listener.getsockname()[0] != '127.0.0.1' or not socket.if_indextoname(args.ifindex).startswith('utun'):
            raise RuntimeError('Expected the owned loopback listener and Darwin utun')
        async def connect():
            # Match the protected native fixture route even if another interface has a default route.
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.setsockopt(socket.IPPROTO_IP, getattr(socket, 'IP_BOUND_IF', 25), args.ifindex)
                sock.bind(('10.0.85.2', 0))
                sock.setblocking(False)
                await asyncio.get_running_loop().sock_connect(sock, ('192.0.2.1', 80))
                return await asyncio.open_connection(sock=sock)
            except BaseException:
                sock.close()
                raise
        receipt = await with_wire_observer(endpoint['port'], lambda: exercise(listener, connect))
        receipt['round'] = args.round
        print('MACOS_TCP_CHURN_TRAFFIC=' + json.dumps(receipt), flush=True)


if __name__ == '__main__':
    asyncio.run(main())
