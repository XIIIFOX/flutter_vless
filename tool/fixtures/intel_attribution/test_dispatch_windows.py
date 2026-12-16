"""CPU windows, delayed Swift snapshots, channel transitions and old logs."""
import unittest

from dispatch_windows import associations, counters, groups
from udp_video import BATCH_KEYS, CHANNEL_KEYS, GUARD_KEYS


def row(began, end):
    return [0, 0, 0, 0, began, end, 0, 0, 8]


def window(number, seconds, sent=8, peak=125):
    return dict(window=number, elapsed_s=seconds, seconds=1, sent=sent, max_burst_ms=peak)


def frame(n, error=0, new=True):
    go = dict.fromkeys(CHANNEL_KEYS, 0)
    go.update(queue_mode=2, gomaxprocs=1, peer_writes=1+n*8, queue_heads=1+min(n,2),
              queue_errors=error, queue_queued=7*min(n,2), queue_popped=7*min(n,2),
              queue_peak=7 if n else 0, queue_active=1)
    if new:
        go.update(dict.fromkeys(BATCH_KEYS, 0))
        go.update(mb_one=1, mb_eight_plus=n, mb_packets=1+n*8, mb_chunks8=1+n,
                  mb_max=8 if n else 1, queue_overflow=error)
    return dict(go=go, time=100+n, sys=n/8)


def samples(new=True):
    return [frame(n, int(n>=2), new) for n in range(7)]


class DispatchTest(unittest.TestCase):
    def test_completion_and_swift_boundary(self):
        # The second burst straddles the CPU boundary but completes before
        # the verifier locks the sender. The last burst ends at the boundary.
        trace = [row(100,100.125), row(100.875,101.125), row(101.875,102)]
        w = [window(1,1,16,250), window(2,2)]
        a, b = list(groups(trace,100,w))
        self.assertEqual((a['groups'],a['sample_lead_groups'],a['trace_sent']), (1,1,8))
        self.assertEqual((b['groups'],b['burst_mean_us'],b['burst_p90_us']), (2,187500,250000))
        self.assertEqual(b['sample_lead_groups'], 0)

    def test_empty_and_nearest_rank(self):
        data = [row(101+i/16,101+i/16+(i+1)/256) for i in range(10)]
        w = [window(1,1,0,0), window(2,2,80,10000/256)]
        a,b = list(groups(data,100,w))
        self.assertEqual(a['groups'],0)
        self.assertIsNone(a['burst_mean_us'])
        self.assertIsNone(a['burst_p90_us'])
        self.assertEqual(b['burst_p90_us'],9*1e6/256)

    def test_clock_or_sender_mismatch(self):
        trace = [row(100,100.125), row(101,101.125)]
        for windows in ([window(1,1)], [window(1,1,8,90),window(2,2)],
                        [window(1,1),window(2,2.1)], [window(1,1,7),window(2,2)],
                        [window(1,1),window(3,2)]):
            with self.assertRaises(ValueError):
                list(groups(trace,100,windows))

    def test_preempted_sender_before_lock(self):
        # The completion timestamp precedes the Swift counter by one group.
        w = [window(1,1,0,0), window(2,2)]
        a,b = list(groups([row(100,100.125)],100,w))
        self.assertEqual((a['sample_lead_groups'], b['trace_sent']), (-1,0))
        with self.assertRaises(ValueError):
            list(groups([row(100,100.125),row(100.5,100.625)],100,w))

    def test_partial_tail_and_no_individual_timestamps(self):
        trace = [row(100,100.125), row(101,101.125)]
        trace[-1][-1] = 3
        a,b = list(groups(trace,100,[window(1,1),window(2,2,3)]))
        self.assertEqual((a['trace_sent'],b['trace_sent']), (8,3))
        self.assertFalse(set(b).intersection({'ideal','due','before','after','began','end','time'}))

    def test_prefix_transition_and_native(self):
        a,b,c = list(counters(samples(), 'single', [window(i,i) for i in [1,2,3]]))
        self.assertEqual([x['path'] for x in (a,b,c)], ['channel','mixed','native'])
        self.assertEqual((a['queue_heads'],a['peer_writes'],a['mb_packets'],a['mb_one']), (1,8,8,0))
        self.assertEqual((b['queue_overflow'],b['queue_peak_to_date'],b['mb_max_to_date']), (1,7,8))
        self.assertEqual((c['queue_errors'],c['queue_heads'],c['process_system_pct']), (0,0,12.5))

    def test_old_build(self):
        data = list(counters(samples(False), 'single', [window(i,i) for i in [1,2,3]]))
        self.assertNotIn('mb_packets',data[0])
        self.assertNotIn('queue_overflow',data[-1])
        self.assertIsNone(data[0]['mb_max_to_date'])

    def test_grouped_deltas_exclude_setup(self):
        data = samples()
        for i,sample in enumerate(data):
            sample['go'].update(group_enabled=True,group_calls=i,group_packets=8*i,
                                group_offered=8*i,group_scalar=1)
        windows = [window(i,i) for i in [1,2,3]]
        for row in counters(data,'grouped',windows):
            self.assertIs(row['group_enabled'],True)
            self.assertEqual((row['group_calls'],row['group_packets'],row['group_offered'],
                              row['group_scalar']), (1,8,8,0))
        with self.assertRaises(ValueError):
            list(counters(data,'borrow',windows))
        del data[-1]['go']['group_packets']
        with self.assertRaises(ValueError):
            list(counters(data,'grouped',windows))

    def test_read8_deltas_exclude_setup_and_keep_group_counters(self):
        windows = [window(i,i) for i in [1,2,3]]
        for name,enabled in (('grouped',False),('read8',True)):
            data = samples()
            for i,sample in enumerate(data):
                sample['go'].update(group_enabled=True,group_calls=i,group_packets=8*i,
                                    group_offered=8*i,group_scalar=1,read8_enabled=enabled,
                                    read8_calls=(i+1)*enabled,read8_packets=(8*i+1)*enabled,
                                    read8_multi=i*enabled,read8_errors=0)
            for row in counters(data,name,windows):
                self.assertIs(row['group_enabled'],True)
                self.assertIs(row['read8_enabled'],enabled)
                self.assertEqual((row['group_calls'],row['group_packets']), (1,8))
                self.assertEqual((row['read8_calls'],row['read8_packets'],row['read8_multi'],
                                  row['read8_errors']), (1,8,1,0) if enabled else (0,0,0,0))
            del data[-1]['go']['read8_multi']
            with self.assertRaises(ValueError):
                list(counters(data,name,windows))

    def test_counter_reversal_or_partial_schema(self):
        for key,value in [('queue_heads',0),('mb_packets',1),('queue_mode',1),
                          ('queue_queued',False),('gomaxprocs',2),('mb_chunks8',None)]:
            data = samples()
            data[2]['go'][key] = value
            with self.assertRaises(ValueError):
                list(counters(data,'single',[window(i,i) for i in [1,2,3]]))

    def test_spill_pending_drains_and_channel_returns(self):
        data = [frame(n) for n in range(7)]
        for i,sample in enumerate(data):
            sample['go'].update(group_enabled=True,group_calls=i,group_packets=8*i,group_offered=8*i,
                                group_scalar=1,read8_enabled=True,read8_calls=i+1,read8_packets=8*i+1,
                                read8_multi=i,read8_errors=0,spill_enabled=True,
                                spill_started=int(i>0),spill_sent=4*int(i>0),spill_seen=4*int(i>=2),
                                spill_resumed=int(i>=2),spill_pending=4*int(i==1),spill_peak=4*int(i>0),
                                queue_overflow=int(i>0))
        windows = [window(i,i) for i in [1,2,3]]
        a,b,c = list(counters(data,'spill',windows))
        self.assertEqual([x['path'] for x in (a,b,c)],['spill','spill','channel'])
        self.assertEqual((a['spill_sent'],a['spill_pending'],a['spill_started']),(4,4,1))
        self.assertEqual((b['spill_seen'],b['spill_pending'],b['spill_resumed']),(4,0,1))
        self.assertEqual(c['spill_peak_to_date'],4)
        self.assertNotIn('spill_peak',c)
        for i,sample in enumerate(data):
            sample['go'].update(pressure64_enabled=True,queue_peak=64 if i else 0)
        controlled = list(counters(data,'spill',windows,pressure=True))
        self.assertTrue(all(w['pressure64_enabled'] and w['queue_peak_to_date']==64 for w in controlled))
        with self.assertRaises(ValueError):
            list(counters(data,'spill',windows))
        for sample in data:
            sample['go']['pressure64_enabled'] = False
        data[3]['go']['queue_errors'] = 1
        for f in data[4:]:
            f['go']['queue_errors'] = 1
        self.assertEqual(list(counters(data,'spill',windows))[-1]['path'],'mixed')
        with self.assertRaises(ValueError):
            list(counters(data,'read8',windows))
        del data[-1]['go']['spill_seen']
        with self.assertRaises(ValueError):
            list(counters(data,'spill',windows))

    def test_guard_deltas_and_running_max(self):
        windows = [window(i,i) for i in [1,2,3]]
        data = [frame(n) for n in range(7)]
        for i,sample in enumerate(data):
            sent,seen = min(i,2)*128,min(max(i-1,0),2)*128
            sample['go'].update(group_enabled=True,group_calls=16*i,group_packets=128*i,
                                group_offered=128*i,group_scalar=1,read8_enabled=True,read8_calls=16*i+1,
                                read8_packets=128*i+1,read8_multi=16*i,read8_errors=0,spill_enabled=True,
                                spill_started=int(i>0),spill_sent=sent,spill_seen=seen,
                                spill_resumed=int(i>=3),spill_pending=sent-seen,spill_peak=128*int(i>0),
                                queue_overflow=int(i>0),pressure64_enabled=True,queue_peak=64 if i else 0,
                                guard_enabled=True,guard_waits=min(i,2),guard_resumed=min(max(i-1,0),2),
                                guard_cancelled=0,guard_expired=0,guard_ns=100*int(i>=2)+40*int(i>=3),
                                guard_max_ns=100*int(i>=2))
        a,b,c = list(counters(data,'guard',windows,pressure=True))
        self.assertTrue(all(r['guard_enabled'] and r['spill_enabled'] for r in (a,b,c)))
        self.assertEqual([(r['guard_waits'],r['guard_resumed'],r['guard_ns'],r['guard_max_ns_to_date'])
                          for r in (a,b,c)],[(1,0,0,0),(1,1,100,100),(0,1,40,100)])
        self.assertNotIn('guard_max_ns',c)
        with self.assertRaises(ValueError):
            list(counters(data,'guard',windows))
        for sample in data:
            sample['go']['guard_enabled'] = False
        with self.assertRaises(ValueError):
            list(counters(data,'spill',windows,pressure=True))
        for sample in data:
            sample['go'].update(dict.fromkeys(GUARD_KEYS,0))
        self.assertFalse(any(r['guard_enabled'] for r in counters(data,'spill',windows,pressure=True)))
        del data[-1]['go']['guard_waits']
        with self.assertRaises(ValueError):
            list(counters(data,'spill',windows,pressure=True))

    def test_no_phantom_sample(self):
        with self.assertRaises(ValueError):
            list(counters(samples(),'single',[window(1,1),window(2,2)]))

    def test_clock_duplicate_and_skew(self):
        for t in (101.0,102.001):
            data = samples()
            data[2]['time'] = t
            with self.assertRaises(ValueError):
                list(counters(data,'single',[window(i,i) for i in [1,2,3]]))

    def test_fixed_work_only_when_observed(self):
        rows = [dict(cpu_pct=1, socket_us=1, hash_us=3, work_samples=5, queue_heads=1),
                dict(cpu_pct=2, socket_us=2, hash_us=2, work_samples=1, queue_heads=2),
                dict(cpu_pct=3, socket_us=0, hash_us=4, work_samples=0, queue_heads=1)]
        self.assertEqual(associations(rows), {'socket_us':1.0, 'hash_us':-1.0, 'queue_heads':0.0})
        rows[0]['socket_us'] = None
        self.assertNotIn('socket_us',associations(rows))

    def test_correlation_omits_constants_and_missing_data(self):
        rows = [dict(cpu_pct=i, queue_heads=1, burst_mean_us=10-i) for i in range(3)]
        self.assertEqual(associations(rows), {'burst_mean_us':-1.0})
        self.assertEqual(associations([]), {})


if __name__ == '__main__':
    unittest.main()
