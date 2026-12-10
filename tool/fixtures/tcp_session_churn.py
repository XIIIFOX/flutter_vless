"""One paced series for the hosted native TCP memory regression.

The ordinary client and the controlled origin run outside the measured process.
The origin's listening FD is inherited via stdin. Each request and response is
identified and checked independently; the client must also receive orderly EOF.
"""
import argparse
import asyncio
import json
import os
import socket
import statistics
import struct
import time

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
        try:
            writer.write(payload(seq, UPLOAD_BYTES, 17))
            await writer.drain()
            if await reader.readexactly(DOWNLOAD_BYTES) != payload(seq, DOWNLOAD_BYTES, 93):
                raise ValueError(f'wrong response payload for connection {seq}')
            if await reader.read(1):
                raise ValueError(f'trailing response bytes for connection {seq}')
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
            'median_connection_lifetime_s': statistics.median(lifetimes)}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ifindex', type=int, required=True)
    parser.add_argument('--round', type=int, choices=(1, 2, 3), required=True)
    args = parser.parse_args()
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
        receipt = await exercise(listener, connect)
        receipt['round'] = args.round
        print('MACOS_TCP_CHURN_TRAFFIC=' + json.dumps(receipt), flush=True)


if __name__ == '__main__':
    asyncio.run(main())
