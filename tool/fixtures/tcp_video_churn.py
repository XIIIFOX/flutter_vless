"""Replay the signed Example's aggregate traffic envelope on the hosted Darwin fixture."""
import argparse
import asyncio
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import statistics
import struct
import time

if __package__:
    from .tcp_session_churn import exercise
else:
    from tcp_session_churn import exercise

FIELD_PROFILE = Path(__file__).with_name('macos_video_field_profile.json')
FIELD_SHA256 = '352d6fd71983e9b5a50bd6857ca8c5d6e65e7b0f09172c3ad601d13a9ab8cf3e'
STARTS = (3300, 3420, 3551)
BLOCK = 65536
# Immutable test data reused across writes. Each disk-free payload gets its own
# direction, window and block prefix, so order/cross-direction errors are visible.
BODY = hashlib.shake_256(b'owned macOS video traffic v1').digest(BLOCK)


def load_profile(path=FIELD_PROFILE):
    raw = Path(path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != FIELD_SHA256:
        raise ValueError('Measured field profile checksum mismatch')
    result = json.loads(raw)
    if result['window_ms'] != 5000 or len(result['windows']) != 720:
        raise ValueError('Expected the complete observed hour')
    return result


async def sleep_until(deadline):
    await asyncio.sleep(max(0, deadline - asyncio.get_running_loop().time()))


def chunks(amount, span):
    # At most 64 KiB per write and at least five pacing quanta per second.
    if not amount:
        return
    count = min(amount, max(math.ceil(span / .2), math.ceil(amount / BLOCK)))
    for index in range(count):
        size = amount * (index + 1) // count - amount * index // count
        yield index, size, (index + .5) * span / count


def block(direction, window, index, size):
    prefix = struct.pack('!BII', direction, window, index)
    return (prefix + BODY[:max(0, size - len(prefix))])[:size]


async def video(listener, connect, windows, span, start, record, *, clock_slack=10):
    loop = asyncio.get_running_loop()
    seen = [None] * len(windows)
    pacing = {"up": {}, "down": {}}
    payload_received = [asyncio.Event(), asyncio.Event()]
    ready_receipts = [dict() for _ in windows]
    await sleep_until(start)
    # This first accept is reserved for the single video flow. Subsequent
    # accepts are left on the same origin listener for the short-flow server.
    async def accept():
        s,_ = await loop.sock_accept(listener)
        return await asyncio.open_connection(sock=s)
    (cr,cw),(sr,sw) = await asyncio.wait_for(asyncio.gather(connect(),accept()),clock_slack)
    async def send(writer, direction):
        digest=hashlib.sha256()
        peaks=pacing[('up','down')[direction]]
        previous_drain=None
        for seq, row in enumerate(windows):
            for i,n,delay in chunks(row[direction],span):
                due = start + seq*span + delay
                await sleep_until(due)
                actual=loop.time()
                data=block(direction,seq,i,n)
                digest.update(data)
                writer.write(data)
                drain_start=loop.time()
                await asyncio.wait_for(writer.drain(),clock_slack)
                drain=loop.time()-drain_start
                # Bounded telemetry. A long drain can delay the next block,
                # while late wakeups may also occur without any backpressure.
                for metric,value in (('lateness_s',max(0.,actual-due)),('drain_s',drain)):
                    if metric not in peaks or value>peaks[metric]['value']:
                        peaks[metric]={'value':value,'window':seq,'block':i,'due_s':due-start,
                                       'actual_s':actual-start,'previous_drain_s':previous_drain}
                previous_drain=drain
        await sleep_until(start + len(windows)*span)
        # drain() acknowledges the local transport buffer only. A peer with
        # uplinkOnly=0 may terminate the remaining direction on origin FIN.
        # Each receiver validates its payload first, then both endpoints FIN.
        remaining=start+len(windows)*span+clock_slack-loop.time()
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in payload_received)),max(.05,remaining))
        writer.write_eof()
        await asyncio.wait_for(writer.drain(),clock_slack)
        return digest.hexdigest()
    async def receive(reader, direction):
        side=('up','down')[direction]
        digest=hashlib.sha256()
        for seq,row in enumerate(windows):
            amount=0
            last=None
            for i,n,due_rel in chunks(row[direction],span):
                # Empty windows may legally precede this block by minutes.
                deadline=start + seq*span + due_rel + clock_slack
                data=await asyncio.wait_for(reader.readexactly(n), max(.05,deadline-loop.time()))
                if data != block(direction,seq,i,n):
                    raise ValueError(f'Unexpected video bytes at {side} window {seq}, block {i}')
                digest.update(data)
                amount+=len(data)
                last=loop.time()-start
            ready_receipts[seq]['verified_'+side]=amount
            ready_receipts[seq]['last_'+side+'_s']=last
            if 'verified_up' in ready_receipts[seq] and 'verified_down' in ready_receipts[seq]:
                seen[seq] = {'seq':seq, 'expected_up':row[0], 'expected_down':row[1],
                             'unobserved_ms':row[2], **ready_receipts[seq]}
                record(seen[seq])
        payload_received[direction].set()
        remaining=start+len(windows)*span+clock_slack-loop.time()
        if await asyncio.wait_for(reader.read(1),max(.05,remaining)):
            raise ValueError('Extra video bytes after the final window')
        return digest.hexdigest()
    tasks=[asyncio.create_task(op) for op in (send(cw,0),receive(sr,0),send(sw,1),receive(cr,1))]
    try:
        sent_up,received_up,sent_down,received_down=await asyncio.gather(*tasks)
        if sent_up!=received_up or sent_down!=received_down or any(r is None for r in seen):
            raise ValueError('Video peer receipt mismatch')
        return {'connections':1,'origin_verified_eof':True,'client_verified_eof':True,
                'upload_bytes':sum(r['verified_up'] for r in seen),'download_bytes':sum(r['verified_down'] for r in seen),
                'upload_sha256':sent_up,'origin_upload_sha256':received_up,
                'download_sha256':received_down,'origin_download_sha256':sent_down,
                'max_send_lateness_s':max((d['lateness_s']['value'] for d in pacing.values() if d),default=0.),
                'pacing_peaks':pacing,'windows':seen}
    finally:
        for task in tasks: task.cancel()
        for writer in (cw,sw): writer.close()
        await asyncio.gather(*tasks,cw.wait_closed(),sw.wait_closed(),return_exceptions=True)


class PeerWire:
    """Track only per-flow control flags, including recycled ephemeral ports."""
    def __init__(self, port):
        self.port=port
        self.current={}
        self.flows=[]

    def record(self,line):
        match=re.search(rb'(\d+\.\d+)\s+IP\s+127\.0\.0\.1\.(\d+) > 127\.0\.0\.1\.(\d+): Flags \[([^]]+)\]',line)
        if not match:
            return
        ts=float(match[1]); src,dst=int(match[2]),int(match[3]); flags=match[4]
        if self.port not in (src,dst):
            return
        outgoing=dst==self.port
        port=src if outgoing else dst
        row=self.current.get(port)
        if outgoing and flags==b'S' and (row is None or 'fin' in row or 'reset' in row):
            row=self.current[port]={'syn':ts}
            self.flows.append(row)
        if not row:
            return
        if not outgoing and b'S' in flags and b'.' in flags: row.setdefault('ack',ts)
        if b'F' in flags: row.setdefault('fin',ts)
        if b'R' in flags: row.setdefault('reset',ts)

    @staticmethod
    def totals(rows):
        durations=[r['fin']-r['ack'] for r in rows if 'fin' in r and 'ack' in r]
        return {'syn':len(rows),'syn_ack':sum('ack' in r for r in rows),'with_fin':len(durations),
                'with_reset':sum('reset' in r for r in rows),
                'reset_before_fin':sum(r.get('reset',math.inf)<r.get('fin',math.inf) for r in rows),
                'median_syn_ack_to_first_fin_s':statistics.median(durations) if durations else None}

    def split(self,start,starts,duration=3600):
        video_flows=[r for r in self.flows if start-2 <= r['syn'] <= start+5]
        waves=[[r for r in self.flows if start+t-2<=r['syn']<=start+t+22] for t in starts]
        if len(video_flows)!=1 or len(video_flows)+sum(map(len,waves))!=len(self.flows):
            raise ValueError(f'Unexpected outer flow layout: {len(video_flows)} video, {[len(w) for w in waves]} short, {len(self.flows)} total')
        vr=self.totals(video_flows)
        vr['syn_ack_to_first_fin_s']=vr['median_syn_ack_to_first_fin_s']
        if not vr['with_fin'] or vr['syn_ack_to_first_fin_s'] < duration-3:
            raise ValueError('The single long-lived outer stream ended early')
        return vr,[self.totals(w) for w in waves]


@contextlib.asynccontextmanager
async def capture(port):
    proc=await asyncio.create_subprocess_exec('/usr/sbin/tcpdump','-nn','-tt','-l','-s','96','-i','lo0',
        f'ip and src host 127.0.0.1 and dst host 127.0.0.1 and tcp port {port} and (tcp[tcpflags] & (tcp-syn|tcp-fin|tcp-rst) != 0)',
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE)
    packets=PeerWire(port)
    async def consume():
        async for line in proc.stdout: packets.record(line)
    reader=asyncio.create_task(consume())
    async def wait_ready():
        while line := await proc.stderr.readline():
            if b'listening on lo0' in line: return
        raise RuntimeError('No capture on hosted loopback peer')
    monitor={'packets':packets,'kernel_drops':None}
    try:
        await asyncio.wait_for(wait_ready(),5)
        yield monitor
    finally:
        if proc.returncode is None: proc.send_signal(signal.SIGINT)
        await asyncio.wait_for(proc.wait(),5)
        await reader
        text=await proc.stderr.read()
        m=re.search(rb'(\d+) packets? dropped by kernel',text)
        monitor['kernel_drops']=int(m[1]) if m else None


async def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--ifindex',type=int,required=True)
    parser.add_argument('--config',type=Path,required=True)
    parser.add_argument('--start-unix',type=float,required=True)
    parser.add_argument('--output-dir',type=Path,required=True)
    args=parser.parse_args()
    if any(os.getenv(key)!=expected for key,expected in (
            ('GITHUB_ACTIONS','true'),('RUNNER_ENVIRONMENT','github-hosted'),('RUNNER_OS','macOS'))):
        raise SystemExit('This entry point requires the owned GitHub-hosted macOS runner')
    args.output_dir.mkdir(exist_ok=True,parents=True)
    now=time.time(); loop=asyncio.get_running_loop(); start=loop.time()+args.start_unix-now
    profile=load_profile()
    outbound,=[o for o in json.loads(args.config.read_text())['outbounds'] if o.get('tag')=='owned-vision']
    endpoint=outbound['settings']
    if (endpoint['address']!='127.0.0.1' or not 1024<=endpoint['port']<=65535
            or not socket.if_indextoname(args.ifindex).startswith('utun')):
        raise RuntimeError('Expected dedicated hosted Darwin utun and loopback Vision peer')
    async def connect():
        s=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
        try:
            s.setsockopt(socket.IPPROTO_IP,getattr(socket,'IP_BOUND_IF',25),args.ifindex)
            s.bind(('10.0.85.2',0)); s.setblocking(False)
            await loop.sock_connect(s,('192.0.2.1',80))
            return await asyncio.open_connection(sock=s)
        except BaseException:
            s.close()
            raise
    with socket.socket(fileno=os.dup(0)) as listener, (args.output_dir/'video-windows.jsonl').open('w',buffering=1) as journal:
        if listener.getsockname()[0]!='127.0.0.1':
            raise ValueError('Expected an inherited loopback TCP listener')
        listener.setblocking(False)
        def record(r):
            journal.write(json.dumps(r,separators=(',',':'))+'\n')
            if r['seq'] % 60==59:
                print(f"VIDEO progress: {r['seq']+1}/720 verified windows",flush=True)
        async def short_wave(idx,t):
            await sleep_until(start+t)
            actual=loop.time()-start
            with listener.dup() as fd:
                result=await exercise(fd,connect)
            return {'round':idx,'start_s':t,'actual_start_s':actual,**result}
        async with capture(endpoint['port']) as monitor:
            tasks=[asyncio.create_task(video(listener,connect,profile['windows'],5,start,record))]
            tasks.extend(asyncio.create_task(short_wave(i,t)) for i,t in enumerate(STARTS,1))
            try:
                result,*rounds=await asyncio.gather(*tasks)
                # Allow the peer FIN to reach the restricted capture before finalizing.
                deadline=loop.time()+4
                while sum('fin' in r for r in monitor['packets'].flows)<601 and loop.time()<deadline:
                    await asyncio.sleep(.1)
            finally:
                for task in tasks: task.cancel()
                await asyncio.gather(*tasks,return_exceptions=True)
    vr,wr=monitor['packets'].split(args.start_unix, STARTS)
    result['outer_tcp']=vr
    for r,w in zip(rounds,wr):
        w['capture_kernel_drops']=monitor['kernel_drops']
        r['outer_tcp']=w
    receipt={'duration_s':3600,'bin_s':5,'profile_sha256':FIELD_SHA256,
             'source_csv_sha256':profile['source_csv_sha256'],
             'origin_accepted':1+sum(r['origin_verified'] for r in rounds),'video':result,
             'rounds':rounds,'outer_capture_kernel_drops':monitor['kernel_drops']}
    (args.output_dir/'video-traffic.json').write_text(json.dumps(receipt,separators=(',',':'))+'\n')
    print('MACOS_VIDEO_CHURN_TRAFFIC='+json.dumps({'receipt':'video-traffic.json','connections':receipt['origin_accepted']}),flush=True)


if __name__=='__main__':
    asyncio.run(main())
