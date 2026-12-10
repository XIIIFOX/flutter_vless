import asyncio
import socket
import unittest

from fixtures.tcp_session_churn import DOWNLOAD_BYTES, UPLOAD_BYTES, exercise
from summarize_macos_tcp_churn import analyze, FIELD_FOOTPRINT_GROWTH_BYTES


class ShortConnectionsTest(unittest.IsolatedAsyncioTestCase):
    async def test_paced_duplex_connections_verify_eof_on_loopback(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            listener.listen()
            port = listener.getsockname()[1]
            async def connect():
                return await asyncio.open_connection('127.0.0.1', port)
            row = await exercise(listener, connect, count=8, rate=50, hold=.05)
        self.assertEqual((row['origin_verified'], row['client_verified_eof']), (8,8))
        self.assertEqual((row['upload_bytes'],row['download_bytes']), (8*UPLOAD_BYTES,8*DOWNLOAD_BYTES))
        self.assertGreaterEqual(row['median_connection_lifetime_s'], .05)
        self.assertLess(row['launch_span_s'], .35)


def evidence():
    samples, traffic = [], []
    def add(stage, seq, seconds, created, destroyed):
        samples.append(dict(stage=stage,round=seq,elapsed_s=seconds,pid=51,process_cpu_s=seconds*.05,
                            go={'gc_cycles': int(seconds//8),'gc_cpu_seconds':seconds*.01,
                                'heap_allocated_total_bytes':int(seconds*40000),'heap_live_bytes':64,
                                'goroutines':20,'runtime_memory_bytes':256}, footprint_bytes=16384,
                            rss_bytes=32768, malloc_in_use_bytes=4096, malloc_allocated_bytes=8192,
                            hev_created=created,hev_destroyed=destroyed,hev_live=created-destroyed,
                            hev_ring_bytes=65536*(created-destroyed),bridge_queued_bytes=0,
                            bridge_up_packets=created*12,bridge_down_packets=created*14))
    add('baseline_start',0,0,0,0)
    for t in range(1,6): add('baseline',0,t,0,0)
    t = 6
    for seq in range(1,4):
        previous=(seq-1)*200
        add('before_burst',seq,t,previous,previous)
        for tick in range(40):
            created = previous+min(tick*5+1,200)
            add('burst',seq,t+tick/2+.1,created,max(previous,created-3))
        for seconds in range(61):
            stage='drain_'+str(seconds) if seconds in (0,5,30,60) else 'draining'
            add(stage,seq,t+20.4+seconds,previous+200,previous+200)
        traffic.append(dict(round=seq,connections=200,origin_verified=200,client_verified_eof=200,
                            upload_bytes=1024000,download_bytes=1638400,duration_s=20,offered_connections_per_s=10,
                            hold_s=.32,launch_span_s=19.9,max_schedule_error_s=.01,median_connection_lifetime_s=.35))
        t+=81
    return samples,traffic


class ReportTest(unittest.TestCase):
    def test_exact_delivery_and_quiescence(self):
        samples,traffic=evidence()
        result=analyze(samples,traffic)
        self.assertEqual(result['errors'],[])
        self.assertEqual(len(result['rounds']),3)
        self.assertEqual(result['post_observation_interventions'],{})

    def test_rejects_missing_connections_pacing_and_leaked_sessions(self):
        for mutation in ('corrupt','pacing','session','ring','queue','clock','missing','unobserved','growth'):
            with self.subTest(mutation=mutation):
                samples,traffic=evidence()
                if mutation=='corrupt':
                    traffic[1]['origin_verified']-=1
                elif mutation=='pacing':
                    traffic[1]['max_schedule_error_s']=3
                elif mutation=='session':
                    samples[-1].update(hev_destroyed=599,hev_live=1,hev_ring_bytes=65536)
                elif mutation=='ring':
                    samples[-1]['hev_ring_bytes']=65536
                elif mutation=='queue':
                    samples[-1]['bridge_queued_bytes']=321
                elif mutation=='clock':
                    samples[-1]['elapsed_s']+=5
                elif mutation=='missing':
                    samples.pop()
                elif mutation=='unobserved':
                    samples[:]=[r for r in samples if r['round']!=1 or not 11<r['elapsed_s']<19]
                else:
                    for r in samples:
                        if r['stage']=='drain_60':
                            r['footprint_bytes']+=FIELD_FOOTPRINT_GROWTH_BYTES*r['round']
                self.assertTrue(analyze(samples,traffic)['errors'])


if __name__=='__main__':
    unittest.main()
