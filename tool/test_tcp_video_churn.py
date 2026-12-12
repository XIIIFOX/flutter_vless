import asyncio
import hashlib
import socket
import unittest

from fixtures.tcp_video_churn import FIELD_SHA256, PeerWire, block, chunks, load_profile, video
from fixtures.tcp_session_churn import exercise


class FieldProfileTest(unittest.TestCase):
    def test_exact_published_envelope(self):
        profile=load_profile()
        self.assertEqual(len(FIELD_SHA256),64)
        self.assertEqual([sum(row[i] for row in profile['windows']) for i in range(3)],
                         [196709143,5918985642,9964])
        self.assertEqual(profile['windows'][386],[0,0,5000])

    def test_chunk_pacing_uses_the_entire_window(self):
        for size in (1,35,65537,49659289):
            frames=list(chunks(size,5))
            self.assertEqual(sum(f[1] for f in frames),size)
            self.assertLessEqual(max(f[1] for f in frames),65536)
            self.assertLess(frames[-1][2],5)
            self.assertGreaterEqual(frames[0][2],0)
            if size>1:
                self.assertGreaterEqual(frames[-1][2],4.9)

    def test_outer_long_flow_is_excluded_from_all_waves_and_port_reuse(self):
        w=PeerWire(15800)
        def packet(t,src,dst,flags):
            w.record(f'{t:.5f} IP 127.0.0.1.{src} > 127.0.0.1.{dst}: Flags [{flags}]'.encode())
        def flow(port,start,finish):
            packet(start,port,15800,'S');packet(start+.001,15800,port,'S.')
            packet(finish,15800,port,'F.')
        flow(31001,1000,4600)
        for t in (4300,4420,4551):
            flow(31002,t,t+.325)
        long,short=w.split(1000,[3300,3420,3551])
        self.assertEqual(long['with_fin'],1)
        self.assertEqual([s['syn'] for s in short],[1,1,1])
        self.assertTrue(all(.323<s['median_syn_ack_to_first_fin_s']<.325 for s in short))
        flow(31003,2000,2001)
        with self.assertRaisesRegex(ValueError,'layout'): w.split(1000,[3300,3420,3551])


class VideoLoopback(unittest.IsolatedAsyncioTestCase):
    async def test_delayed_drain_identifies_late_block_and_direction(self):
        class SlowWriter:
            first=True
            def __init__(self,writer): self.writer=writer
            def __getattr__(self,key): return getattr(self.writer,key)
            async def drain(self):
                if self.first:
                    self.first=False
                    await asyncio.sleep(.10)
                await self.writer.drain()
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen(2);listener.setblocking(False)
            async def connect():
                reader,writer=await asyncio.open_connection(*listener.getsockname())
                return reader,SlowWriter(writer)
            result=await video(listener,connect,[[65537,0,0]],.04,asyncio.get_running_loop().time(),lambda _:None)
        self.assertEqual(result['pacing_peaks']['down'],{})
        up=result['pacing_peaks']['up']
        self.assertEqual(up['drain_s']['block'],0)
        late=up['lateness_s']
        self.assertEqual((late['window'],late['block']),(0,1))
        self.assertGreaterEqual(late['previous_drain_s'],.09)
        self.assertAlmostEqual(late['actual_s']-late['due_s'],result['max_send_lateness_s'])

    async def test_corrupted_payload_fails_even_with_the_right_byte_count(self):
        class CorruptWriter:
            def __init__(self,writer): self.writer=writer
            def __getattr__(self,key): return getattr(self.writer,key)
            def write(self,data): self.writer.write(data[:-1]+bytes([data[-1]^1]))
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen(2);listener.setblocking(False)
            async def connect():
                reader,writer=await asyncio.open_connection(*listener.getsockname())
                return reader,CorruptWriter(writer)
            with self.assertRaisesRegex(ValueError,'Unexpected video bytes at up'):
                await video(listener,connect,[[101,0,0]],.02,asyncio.get_running_loop().time(),lambda _:None)
    async def test_fin_waits_for_both_payload_receipts_under_backpressure(self):
        observations={}
        class SlowReader:
            def __init__(self,reader): self.reader=reader
            def __getattr__(self,key): return getattr(self.reader,key)
            async def readexactly(self,n):
                await asyncio.sleep(.08)
                data=await self.reader.readexactly(n)
                observations['last_client_read']=asyncio.get_running_loop().time()
                return data
        class TimestampFin:
            def __init__(self,writer): self.writer=writer
            def __getattr__(self,key): return getattr(self.writer,key)
            def write_eof(self):
                observations['client_fin']=asyncio.get_running_loop().time()
                self.writer.write_eof()
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen(2);listener.setblocking(False)
            async def connect():
                reader,writer=await asyncio.open_connection(*listener.getsockname())
                return SlowReader(reader),TimestampFin(writer)
            result=await video(listener,connect,[[200,200,0]],.02,asyncio.get_running_loop().time(),lambda _:None)
        self.assertTrue(result['origin_verified_eof'] and result['client_verified_eof'])
        self.assertGreaterEqual(observations['client_fin'],observations['last_client_read'])

    async def test_video_and_independent_overlapping_short_flows(self):
        windows=[[20001,90001,0],[0,0,100],[5521,143001,0]]
        span=.12
        with socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen(32);listener.setblocking(False)
            async def connect(): return await asyncio.open_connection(*listener.getsockname())
            start=asyncio.get_running_loop().time()+.02
            received=[]
            video_job=asyncio.create_task(video(listener,connect,windows,span,start,received.append))
            await asyncio.sleep(.075)
            with listener.dup() as short_listener:
                short=await exercise(short_listener,connect,count=4,rate=40,hold=.02)
            result=await video_job
        self.assertEqual(short['origin_verified'],4)
        self.assertEqual(result['connections'],1)
        self.assertTrue(result['origin_verified_eof'] and result['client_verified_eof'])
        self.assertEqual(result['windows'],received)
        for direction,name in enumerate(('upload','download')):
            h=hashlib.sha256()
            for seq,row in enumerate(windows):
                for i,n,_ in chunks(row[direction],span): h.update(block(direction,seq,i,n))
            self.assertEqual(result[name+'_sha256'],h.hexdigest())
            self.assertEqual(result['origin_'+name+'_sha256'],h.hexdigest())
        self.assertIsNone(received[1]['last_down_s'])
        self.assertEqual(result['download_bytes'],233002)


if __name__=='__main__':
    unittest.main()
