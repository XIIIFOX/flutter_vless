import asyncio
import socket
import unittest

from fixtures.tcp_session_churn import DOWNLOAD_BYTES, UPLOAD_BYTES, WireSessions, exercise
from macos_churn_vm_report import GROUP, MEASURES, TASK, region_delta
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
                            hold_s=.32,launch_span_s=19.9,max_schedule_error_s=.01,median_connection_lifetime_s=.35,
                            outer_tcp=dict(syn=200,syn_ack=200,with_fin=200,capture_kernel_drops=0,
                                           reset_before_fin=0,median_syn_ack_to_first_fin_s=.33),
                            application_median_s=dict(first_byte=.32,last_byte=.33,eof=.35)))
        t+=81
    return samples,traffic


class WireTimingTest(unittest.TestCase):
    def test_numeric_loopback_flags_and_retransmits(self):
        capture = WireSessions(7345)
        for t,src,dst,flags in [(1.0,50001,7345,'S'),(1.001,7345,50001,'S.'),(1.003,50001,7345,'S'),
                                (1.322,7345,50001,'F.'),(1.323,50001,7345,'F.')]:
            capture.record(f'{t:.6f} IP 127.0.0.1.{src} > 127.0.0.1.{dst}: Flags [{flags}], length 0'.encode())
        receipt = capture.receipt()
        self.assertEqual((receipt['syn'],receipt['syn_ack'],receipt['with_fin'],receipt['with_reset']),(1,1,1,0))
        self.assertAlmostEqual(receipt['median_syn_ack_to_first_fin_s'],.321)


class ReportTest(unittest.TestCase):
    def test_vm_delta_keeps_shared_and_private_regions_separate(self):
        private = {**dict.fromkeys(GROUP,0), **dict.fromkeys(MEASURES,0), 'share':2,
                   'writable':1, 'dirty':8192, 'regions':1}
        shared = {**private, 'share':4, 'external':1, 'writable':0, 'dirty':4096}
        base = {'task':dict.fromkeys(TASK,0), 'groups':[private,shared]}
        end = {'task':{**base['task'],'phys_footprint':512}, 'groups':[{**private,'dirty':12288}]}
        delta = region_delta(base,end)
        self.assertEqual(delta['task']['phys_footprint'],512)
        self.assertEqual({row['share_name']:row['dirty'] for row in delta['groups']},
                         {'private':4096,'shared':-4096})

    def test_warmed_footprint_jumps_and_cumulative_growth(self):
        limit = FIELD_FOOTPRINT_GROWTH_BYTES
        # A single jump with a flat next wave, one that recovers, and two
        # subthreshold rises all went undetected by the repeated-jump gate.
        cases = [
            ((0, limit, limit), 'post-cooldown footprint jumped'),
            ((0, limit, 0), 'post-cooldown footprint jumped'),
            ((0, 0, limit), 'post-cooldown footprint jumped'),
            ((0, limit // 2, limit), 'cumulative footprint growth'),
            ((limit, limit, limit), None),  # Cold first wave only.
        ]
        for deltas, expected_error in cases:
            with self.subTest(deltas=deltas):
                samples, traffic = evidence()
                for row in samples:
                    if row['stage']=='drain_60':
                        row['footprint_bytes'] += deltas[row['round']-1]
                result = analyze(samples, traffic)
                self.assertEqual(result['warmed_footprint']['first_to_last_cooled_delta_bytes'],
                                 deltas[2] - deltas[0])
                if expected_error:
                    self.assertTrue(any(expected_error in e for e in result['errors']))
                else:
                    self.assertEqual(result['errors'], [])

    def test_warmed_peak_that_recovers_before_sixty_seconds(self):
        samples, traffic = evidence()
        next(r for r in samples if r['round']==2 and r['stage']=='drain_30')['footprint_bytes'] += FIELD_FOOTPRINT_GROWTH_BYTES
        result = analyze(samples, traffic)
        self.assertTrue(any('warmed natural footprint peaked' in e for e in result['errors']))
        self.assertEqual(result['warmed_footprint']['first_to_last_cooled_delta_bytes'], 0)

    def test_exact_delivery_and_quiescence(self):
        samples,traffic=evidence()
        result=analyze(samples,traffic)
        self.assertEqual(result['errors'],[])
        self.assertEqual(len(result['rounds']),3)
        self.assertEqual(result['post_observation_interventions'],{})

    def test_rejects_missing_connections_pacing_and_leaked_sessions(self):
        for mutation in ('corrupt','pacing','session','ring','queue','clock','missing','unobserved','wire','growth'):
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
                elif mutation=='wire':
                    traffic[0]['outer_tcp']['median_syn_ack_to_first_fin_s']=2.33
                elif mutation=='unobserved':
                    samples[:]=[r for r in samples if r['round']!=1 or not 11<r['elapsed_s']<19]
                else:
                    for r in samples:
                        if r['stage']=='drain_60':
                            r['footprint_bytes']+=FIELD_FOOTPRINT_GROWTH_BYTES*r['round']
                self.assertTrue(analyze(samples,traffic)['errors'])


if __name__=='__main__':
    unittest.main()
