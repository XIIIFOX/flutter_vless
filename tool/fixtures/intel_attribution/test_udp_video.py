"""Verify the download generator and the receiver-side accounting."""
import shutil
import subprocess
import unittest
from udp_video import (PAYLOAD, PPS, SECONDS, TARGET, GROUP_KEYS, QUEUE_WAIT_KEYS, READ8_KEYS, batch_receipt,
                       buffer_path, channel_environment, channel_receipt, generate, group_receipt,
                       pressure_pair, read8_receipt, scheduler_receipt, relief_receipt, validate, wait_receipt,
                       GUARD_KEYS, SPILL_KEYS, guard_receipt, spill_receipt)
from udp_drain_stats import counters
from udp_path import reconcile, udp_full


def spill_samples(enabled=True, episodes=True):
    baseline = dict(peer_attempts=1,peer_success=1,peer_writes=1,queue_heads=1,queue_queued=0,queue_popped=0,
                    queue_errors=0,queue_empty=1,queue_stale=0,queue_active=1,queue_peak=0,
                    queue_disposed=0,queue_mode=2,gomaxprocs=1,group_enabled=True,read8_enabled=True,
                    mb_empty=0,mb_one=1,mb_two_three=0,mb_four_seven=0,mb_eight_plus=0,
                    mb_packets=1,mb_chunks8=1,mb_max=1,queue_overflow=0,
                    spill_enabled=enabled, **dict.fromkeys(SPILL_KEYS,0))
    final = dict(baseline,peer_writes=321,queue_heads=16,queue_queued=305,queue_popped=305,
                 mb_eight_plus=40,mb_packets=321,mb_chunks8=41,mb_max=8,queue_peak=256)
    if episodes:
        final.update(spill_started=2,spill_sent=5,spill_seen=5,spill_resumed=2,spill_peak=3,
                     queue_overflow=2,queue_queued=300,queue_popped=300)
    frames = [dict(state=state,time=i,go=dict(final)) for i,state in
              enumerate(('start','transfer','end','idle','idle','idle'))]
    frames[0]['go'] = baseline
    if episodes:
        frames[1]['go'].update(queue_overflow=1,queue_queued=256,queue_popped=256,peer_writes=275,
                               spill_started=1,spill_sent=3,spill_seen=1,
                               spill_pending=2,spill_resumed=0)
    return frames


def guard_samples(enabled=True, outcome='guard_resumed'):
    frames = spill_samples()
    for i,f in enumerate(frames):
        g = f['go']
        g.update(pressure64_enabled=True,queue_peak=min(64,g['queue_peak']),
                 guard_enabled=enabled, **dict.fromkeys(GUARD_KEYS,0))
        if not i or not outcome:
            continue
        # A wait can straddle two samples. Only finished waits have elapsed times.
        g.update(queue_queued=128 if i==1 else 175,queue_popped=128 if i==1 else 175,
                 peer_writes=272 if i==1 else 321,spill_sent=128 if i==1 else 130,
                 spill_seen=0 if i==1 else 130,spill_peak=128,spill_pending=128 if i==1 else 0)
        if enabled:
            g['guard_waits'] = 1
            if i>=2:
                g.update(guard_ns=21000000,guard_max_ns=21000000,**{outcome:1})
    return frames


def receipts():
    def row(t):
        return dict(seconds=t, sent=PPS*t, received=PPS*t, bytes=PPS*t*PAYLOAD,
                    mbit_s=TARGET, offered_mbit_s=TARGET, bad_packets=0, duplicates=0, reordered=0,
                    cpu_pct=57, origin_cpu_pct=5, client_cpu_pct=7, remaining_cpu_pct=45,
                    hev_cpu_pct=9, peak_rss_bytes=4096, rss_bytes=4000, max_gap_ms=80)
    return ([dict(row(5),window=i+1) for i in range(SECONDS//5)],
            dict(row(SECONDS),planned_packets=PPS*SECONDS,planned_seconds=SECONDS,passed=True,
                 sender_seconds=SECONDS, sent_by_100ms=[PPS*SECONDS],unsent=0,lost=0))


class VideoTest(unittest.TestCase):
    def test_receive_budget_requires_readback_on_both_arms(self):
        from udp_video import budget_receipt
        env = {'FV_MAC_READ8_BUFFER':'1'}
        channel_environment(env,'guard','single',pressure=True,credit=True)
        self.assertNotIn('FV_MAC_READ8_BUFFER',env)
        self.assertEqual(budget_receipt([{'go':{}}],False),{})
        with self.assertRaises(ValueError):
            budget_receipt([{'go':{}}],True)
        for enabled in (False,True):
            data = dict(read8_buffer=enabled,read8_sockets=1,read8_failures=0,
                        read8_before=786896,read8_after=(1<<20 if enabled else 786896))
            self.assertEqual(budget_receipt([{'go':data}],enabled),data)
            for name,value in [('read8_buffer',not enabled),('read8_sockets',2),('read8_after',16),
                               ('read8_before',0),('read8_failures',1),('read8_sockets',True)]:
                with self.assertRaises(ValueError):
                    budget_receipt([{'go':data},{'go':dict(data,**{name:value})}],enabled)

    def test_controlled_queue_pair(self):
        for setting in ('default','single','wake32'):
            cases, policy = pressure_pair(setting)
            self.assertEqual(policy,'single' if setting=='single' else 'default')
            self.assertEqual([ip for ip,_,_ in cases], ['ipv6','ipv6','ipv4','ipv4'])
            self.assertEqual([arm for _,_,arm in cases], ['relief','wake32','wake32','relief']
                             if setting=='wake32' else ['borrow','relief','relief','borrow'])
        with self.assertRaises(ValueError):
            pressure_pair('other')

    def test_grouped_comparison_policy(self):
        from report_udp_comparison import paired_variants
        for selected,policy,n in (('grouped','default',4),('grouped-single','single',1),
                                  ('read8','default',4),('read8-single','single',1),
                                  ('spill-single','single',1),('spill-pressure','single',1),
                                  ('spill-guard','single',1)):
            cases,actual = pressure_pair(selected)
            self.assertEqual(actual,policy)
            a,b = ('grouped','read8') if selected.startswith('read8') else ('borrow','grouped')
            if selected in ('spill-single','spill-pressure'):
                a,b = 'read8','spill'
            elif selected=='spill-guard':
                a,b = 'spill','guard'
            self.assertEqual(cases,[('ipv6',0,a),('ipv6',0,b),('ipv4',0,b),('ipv4',0,a)])
            rows = []
            for ip,_,arm in cases:
                env = dict(FV_MAC_GROUP='1',FV_MAC_READ8='1',FV_MAC_CHANNELS='4',GOMAXPROCS='7',
                           FV_MAC_SPILL='1',FV_MAC_PRESSURE64='1',FV_MAC_SPILL_GUARD='1')
                pressure = selected in ('spill-pressure','spill-guard')
                channel_environment(env,arm,actual,pressure=pressure)
                expected = dict(FV_MAC_CHANNELS='2')
                if pressure:
                    expected['FV_MAC_PRESSURE64'] = '1'
                if arm in ('grouped','read8','spill','guard'):
                    expected['FV_MAC_GROUP'] = '1'
                if arm in ('read8','spill','guard'):
                    expected['FV_MAC_READ8'] = '1'
                if arm in ('spill','guard'):
                    expected['FV_MAC_SPILL'] = '1'
                if arm=='guard':
                    expected['FV_MAC_SPILL_GUARD'] = '1'
                if policy=='single':
                    expected['GOMAXPROCS'] = '1'
                self.assertEqual(env,expected)
                rows.append(dict(mode=ip+'-'+arm,group_comparison=selected,
                                 relief=dict(policy=policy,parallelism=n)))
            self.assertEqual(paired_variants(rows),{a,b})
            for wrong in (rows[::-1],rows[:2]+rows[:1:-1],
                          [dict(r,group_comparison='read8' if b=='grouped' else 'grouped') for r in rows],
                          [dict(rows[0],group_comparison='single')]+rows[1:],
                          [dict(rows[0],relief=dict(policy=policy,parallelism=n+1))]+rows[1:],
                          [dict(r,relief=dict(policy='single' if n>1 else 'default',parallelism=n)) for r in rows]):
                with self.assertRaises(ValueError):
                    paired_variants(wrong)
        for arm in (None,'control','single','channels','wake32','relief'):
            env = dict(FV_MAC_GROUP='1',FV_MAC_READ8='1',FV_MAC_SPILL='1',FV_MAC_PRESSURE64='1',
                       FV_MAC_SPILL_GUARD='1')
            channel_environment(env,arm,'disabled')
            self.assertNotIn('FV_MAC_SPILL_GUARD',env)
            self.assertNotIn('FV_MAC_PRESSURE64',env)
            self.assertNotIn('FV_MAC_SPILL',env)
            self.assertNotIn('FV_MAC_READ8',env)
            self.assertNotIn('FV_MAC_GROUP',env)
        for arm,policy in (('read8','default'),('grouped','single'),(None,'disabled')):
            with self.assertRaises(ValueError):
                channel_environment({},arm,policy,pressure=True)
        with self.assertRaises(ValueError):
            channel_environment({},'guard','single')

    def test_grouped_volume_and_control(self):
        # Setup singleton, two eight-packet fragments and one two-packet fallback.
        stats = dict(group_enabled=True,queue_mode=2,group_calls=3,group_packets=16,
                     group_offered=18,group_scalar=3,mb_packets=19,mb_one=1,mb_chunks8=4)
        total = dict(sent=18)
        def series(last):
            return [dict(state=s,go=dict(last)) for s in ('start','transfer','end','idle','idle','idle')]
        samples = series(stats)
        samples[0]['go'].update(group_calls=0,group_packets=0,group_offered=0,group_scalar=1)
        # Independent in-flight atomics need not form a coherent sum in one sample.
        samples[1]['go'].update(group_offered=10)
        receipt = group_receipt(samples,'grouped',total)
        self.assertEqual(group_receipt(samples,'read8',total),receipt)
        self.assertEqual(receipt,{k:stats[k] for k in ('group_enabled',)+GROUP_KEYS})
        for n in (2,8):
            edge = dict(stats,group_calls=1,group_packets=n,group_offered=n,group_scalar=1,
                        mb_packets=n+1,mb_chunks8=2)
            self.assertEqual(group_receipt(series(edge),'grouped',dict(sent=n))['group_packets'],n)
        control = dict(stats,group_enabled=False,**dict.fromkeys(GROUP_KEYS,0))
        self.assertIs(group_receipt(series(control),'borrow',total)['group_enabled'],False)
        for key in GROUP_KEYS:
            with self.subTest(key=key),self.assertRaises(ValueError):
                group_receipt(series(dict(control,**{key:1})),'borrow',total)
            with self.subTest(key=key),self.assertRaises(ValueError):
                broken = series(stats)
                broken[2]['go'][key] -= 1
                group_receipt(broken,'grouped',total)
        for key,bad in (('group_enabled',False),('group_enabled',1),('queue_mode',3),
                        ('group_calls',1),('group_calls',4),('group_calls',True),
                        ('group_offered',19),('group_offered',15),('group_scalar',2),
                        ('group_packets',0),('group_packets',16.),('mb_packets',20)):
            with self.subTest(key=key,bad=bad), self.assertRaises(ValueError):
                group_receipt(series(dict(stats,**{key:bad})),'grouped',total)
        for broken in (dict(stats,group_calls=3,group_offered=5,group_packets=5,group_scalar=14),
                       dict(stats,group_calls=0,group_offered=0,group_packets=0,group_scalar=19)):
            with self.assertRaises(ValueError):
                group_receipt(series(broken),'grouped',total)
        for key in ('group_enabled',)+GROUP_KEYS:
            broken = series(control)
            del broken[-1]['go'][key]
            with self.assertRaises(ValueError):
                group_receipt(broken,'borrow',total)
        with self.assertRaises(ValueError):
            group_receipt(samples,'grouped',dict(sent=19))
        for index in (0,1,-1):
            broken = series(stats)
            broken[index]['go']['group_enabled'] = False
            with self.assertRaises(ValueError):
                group_receipt(broken,'grouped',total)

    def test_read8_and_grouped_control(self):
        stats = dict(read8_enabled=True,queue_mode=2,read8_calls=4,read8_multi=2,
                     read8_packets=17,read8_errors=0,mb_packets=17)
        total = dict(sent=16)
        def series(last):
            return [dict(state=s,go=dict(last)) for s in ('start','transfer','end','idle','idle','idle')]
        samples = series(stats)
        samples[0]['go'].update(read8_calls=2,read8_packets=1,read8_multi=0)
        samples[1]['go'].update(read8_calls=3,read8_packets=2,read8_multi=2)
        self.assertEqual(read8_receipt(samples,'read8',total),
                         {k:stats[k] for k in ('read8_enabled',)+READ8_KEYS})
        control = dict(stats,read8_enabled=False,**dict.fromkeys(READ8_KEYS,0))
        self.assertIs(read8_receipt(series(control),'grouped',total)['read8_enabled'],False)
        for key in READ8_KEYS:
            with self.subTest(key=key),self.assertRaises(ValueError):
                read8_receipt(series(dict(control,**{key:1})),'grouped',total)
            broken = series(stats)
            broken[-2]['go'][key] -= 1
            with self.subTest(key=key),self.assertRaises(ValueError):
                read8_receipt(broken,'read8',total)
        for key in ('read8_enabled',)+READ8_KEYS:
            broken = series(control)
            del broken[0]['go'][key]
            with self.subTest(key=key),self.assertRaises(ValueError):
                read8_receipt(broken,'grouped',total)
        for key,bad in (('read8_enabled',False),('read8_enabled',1),('queue_mode',3),
                        ('read8_calls',2),('read8_calls',19),('read8_calls',True),
                        ('read8_packets',16),('read8_packets',17.),('read8_multi',0),
                        ('read8_multi',1),('read8_multi',5),('read8_calls',17),
                        ('read8_errors',1),('mb_packets',16)):
            with self.subTest(key=key,bad=bad), self.assertRaises(ValueError):
                read8_receipt(series(dict(stats,**{key:bad})),'read8',total)
        with self.assertRaises(ValueError):
            read8_receipt(samples,'read8',dict(sent=17))
        with self.assertRaises(ValueError):
            read8_receipt(series(dict(stats,read8_calls=10,read8_multi=9)),'read8',total)
        with self.assertRaises(ValueError):
            read8_receipt(samples[:-1],'read8',total)
        for i in (0,1,-1):
            broken = series(stats)
            broken[i]['go']['read8_enabled'] = False
            with self.assertRaises(ValueError):
                read8_receipt(broken,'read8',total)

    def test_bounded_wait_coverage_and_no_exercise(self):
        for mode,arm in ((2,'borrow'),(3,'relief'),(4,'wake32'),(2,'grouped'),(2,'read8')):
            baseline = dict.fromkeys(QUEUE_WAIT_KEYS,0)
            baseline.update(gomaxprocs=1,gogc=100,memory_limit_bytes=201326592,queue_mode=mode,queue_peak=250)
            samples = [dict(state=state,go=baseline.copy()) for state in ('start','load','end','idle','idle','idle')]
            self.assertEqual(relief_receipt(samples,arm,'single')['queue_waits'],0)
            with self.assertRaises(ValueError):
                relief_receipt(samples,arm,'default')
            for sample in samples[1:]:
                sample['go'].update(queue_peak=256,queue_retries=3,queue_waits=2,queue_resumed=2,
                                    queue_wait_ns=30000,queue_wait_max_ns=20000)
            if arm in ('borrow','grouped','read8'):
                with self.assertRaises(ValueError):
                    relief_receipt(samples,arm,'single')
                continue
            self.assertEqual(relief_receipt(samples,arm,'single')['queue_resumed'],2)
            for k,v in (('queue_waits',3),('queue_expired',3),('queue_retries',1),('queue_resumed',-1),('queue_timeouts',1),
                        ('queue_wait_max_ns',50000),('queue_wait_ns',50000),
                        ('queue_mode',2),('queue_peak',255),('gomaxprocs',2)):
                broken = samples[:-1]+[dict(state='idle',go=dict(samples[-1]['go'],**{k:v}))]
                with self.subTest(key=k),self.assertRaises(ValueError):
                    relief_receipt(broken,arm,'single')

    def test_scheduler_uses_one_queue_and_fixed_policy(self):
        for arm, observed in [('single',1),('borrow',4),('borrow',3)]:
            samples = [dict(state=state,go=dict(gomaxprocs=observed,gogc=100,
                       memory_limit_bytes=201326592,queue_mode=2))
                       for state in ('start','load','end','idle','idle','idle')]
            self.assertEqual(scheduler_receipt(samples,arm), observed)
            with self.assertRaises(ValueError):
                scheduler_receipt(samples, 'borrow' if arm=='single' else 'single')
            for pos in (0,1,-1):
                for key in samples[pos]['go']:
                    with self.subTest(key=key,pos=pos), self.assertRaises(ValueError):
                        altered = list(samples)
                        altered[pos] = dict(samples[pos],go=dict(samples[pos]['go'],**{key:0}))
                        scheduler_receipt(altered,arm)

    def test_udp_dispatch_counters_at_idle(self):
        r = dict(mb_empty=0,mb_one=3,mb_two_three=1,mb_four_seven=1,mb_eight_plus=1,
                 mb_packets=27,mb_chunks8=7,mb_max=16,queue_overflow=1,queue_errors=1)
        samples = [dict(state=s,go=dict(r)) for s in ('start','end','idle','idle','idle')]
        samples[0]['go']['mb_packets'] -= 1
        self.assertEqual(batch_receipt(samples,dict(sent=26))['mb_chunks8'],7)
        for k,v in (('mb_packets',30),('mb_chunks8',5),('mb_max',5),('queue_overflow',2),('mb_one',-1)):
            with self.subTest(key=k), self.assertRaises(ValueError):
                batch_receipt(samples[:-1]+[dict(state='idle',go=dict(r,**{k:v}))],dict(sent=26))

    def test_spill_balances_and_real_rearm(self):
        from report_udp_comparison import observe_channel, observe_spill
        total = dict(sent=320)
        for enabled,episodes in ((False,False),(True,False),(True,True)):
            arm = 'spill' if enabled else 'read8'
            frames = spill_samples(enabled,episodes)
            spill = spill_receipt(frames,arm,total)
            channel = channel_receipt(frames,arm,total)
            trial = dict(total=total,passed=True,issues=[],spill=spill,channels=channel)
            rec = observe_channel(trial,frames,arm)
            extra = observe_spill(trial,frames,arm,rec)
            self.assertTrue(extra['spill_verified'])
            self.assertIs(extra['spill_rearmed'],episodes)
            self.assertEqual(extra['writes_unaccounted'],0)
            self.assertEqual(rec['writes_outside_queue'],5 if episodes else 0)
            self.assertEqual(batch_receipt(frames,total,spill=enabled)['queue_overflow'],2 if episodes else 0)
            if episodes:
                with self.assertRaises(ValueError):
                    batch_receipt(frames,total)
                with self.assertRaises(ValueError):
                    observe_spill(dict(trial,spill=dict(spill,spill_seen=4)),frames,arm,rec)
                with self.assertRaises(ValueError):
                    observe_spill(trial,frames,arm,dict(rec,writes_outside_queue=6))

    def test_spill_telemetry_is_strict(self):
        total = dict(sent=320)
        for index,change in ((0,dict(spill_enabled=1)),(2,dict(spill_enabled=False)),(1,dict(gomaxprocs=2)),
            (1,dict(read8_enabled=False)),(1,dict(group_enabled=False)),(1,dict(queue_mode=4)),
            (1,dict(spill_pending=True)),(1,dict(spill_pending=0)),(1,dict(spill_resumed=2)),
            (1,dict(spill_started=3)),(-1,dict(queue_overflow=3)),(-1,dict(queue_errors=1)),
            (-1,dict(queue_peak=255)),(-1,dict(peer_writes=322)),(-1,dict(queue_heads=17)),
            (-1,dict(spill_sent=6,spill_pending=1)),(-1,dict(spill_peak=5)),(-1,dict(queue_popped=299)),
            (-1,dict(spill_started=3,queue_overflow=3)),(-1,dict(spill_resumed=1))):
            frames = spill_samples()
            frames[index]['go'].update(change)
            for fn in (channel_receipt,spill_receipt):
                with self.subTest(change=change,index=index,fn=fn),self.assertRaises(ValueError):
                    fn(frames,'spill',total)
        for key in ('spill_enabled',)+SPILL_KEYS:
            data = spill_samples(False,False)
            del data[-1]['go'][key]
            with self.subTest(missing=key),self.assertRaises(ValueError):
                spill_receipt(data,'read8',total)
        with self.assertRaises(ValueError):
            spill_receipt(spill_samples(False,True),'read8',total)
        with self.assertRaises(ValueError):
            channel_receipt(spill_samples(True,False),'read8',total)

    def test_pressure_requires_evidence_in_both_arms_and_recovery_only_in_candidate(self):
        from report_udp_comparison import observe_channel, observe_spill
        total = dict(sent=320)
        for arm,episodes in (('read8',False),('spill',False),('spill',True)):
            frames = spill_samples(arm=='spill',episodes)
            for f in frames:
                f['go'].update(pressure64_enabled=True,queue_peak=min(64,f['go']['queue_peak']))
            trial = dict(total=total,passed=True,issues=[],group_comparison='spill-pressure',
                         channels=channel_receipt(frames,arm,total,pressure=True))
            channel = observe_channel(trial,frames,arm)
            self.assertTrue(channel['channel_verified'])
            if arm=='spill' and not episodes:
                with self.assertRaisesRegex(ValueError,'not exercised'):
                    spill_receipt(frames,arm,total,pressure=True)
                with self.assertRaises(ValueError):
                    observe_spill(trial,frames,arm,channel)
                trial.update(passed=False,issues=['spill pressure not exercised'])
            else:
                trial['spill'] = spill_receipt(frames,arm,total,pressure=True)
            extra = observe_spill(trial,frames,arm,channel)
            self.assertTrue(extra['pressure64_enabled'])
            self.assertIs(extra['spill_verified'],trial['passed'])
            self.assertIs(extra['spill_rearmed'],episodes)
            with self.assertRaises(ValueError):
                channel_receipt(frames,arm,total)
            for index,change in ((0,dict(pressure64_enabled=1)),(-1,dict(pressure64_enabled=False)),
                                 (1,dict(queue_peak=65)),(-1,dict(queue_peak=65))):
                before = frames[index]['go']
                frames[index]['go'] = dict(before,**change)
                with self.assertRaises(ValueError):
                    channel_receipt(frames,arm,total,pressure=True)
                frames[index]['go'] = before
            if episodes:
                frames[-1]['go']['queue_peak'] = 63
                with self.assertRaises(ValueError):
                    spill_receipt(frames,arm,total,pressure=True)
            del frames[0]['go']['pressure64_enabled']
            with self.assertRaises(ValueError):
                channel_receipt(frames,arm,total,pressure=True)

    def test_matched_reader_stalls(self):
        for comparison in ('spill-credit','spill-credit-single'):
            pressure = comparison=='spill-credit'
            cases, policy = pressure_pair(comparison)
            self.assertEqual(policy,'single')
            self.assertEqual([x[-1] for x in cases], ['spill','guard','guard','spill'])
            for arm in ('guard','spill'):
                on = arm=='guard'
                env = {'FV_MAC_CREDIT':'1','FV_MAC_READER_STALL':'1'}
                channel_environment(env,arm,policy,pressure=pressure,credit=True)
                self.assertEqual(env.get('FV_MAC_CREDIT'), '1' if on else None)
                self.assertEqual(env.get('FV_MAC_PRESSURE64'), '1' if pressure else None)
                self.assertEqual(env['FV_MAC_READER_STALL'],'1')
                frames = guard_samples(on)
                for i,f in enumerate(frames):
                    f['go'].update(guard_credit=on,reader_stall=True,pressure64_enabled=pressure,
                                   reader_ns=([61000000,86000000,116000000] if i>1 else [0]*3))
                self.assertEqual(guard_receipt(frames,arm,comparison)['guard_credit'],on)
                for field,value in [('guard_credit',not on),('reader_stall',False),
                                    ('reader_ns',[61000000,86000000,0]),
                                    ('reader_ns',[61000000,86000000,116000001]),
                                    ('reader_ns',[61000000,84000000,116000000]),
                                    ('reader_ns',[0,0,0]),('reader_ns',[0,0,115000000])]:
                    original = frames[-1]['go'][field]
                    frames[-1]['go'][field] = value
                    with self.assertRaises(ValueError):
                        guard_receipt(frames,arm,comparison)
                    frames[-1]['go'][field] = original
                with self.assertRaises(ValueError):
                    guard_receipt(frames,arm,'spill-guard')
                channel_environment(env,'spill','single')
                self.assertNotIn('FV_MAC_CREDIT',env)
                self.assertNotIn('FV_MAC_READER_STALL',env)

    def test_guard_exercise_and_recovery_are_separate(self):
        from report_udp_comparison import observe_channel, observe_spill, observe_guard
        total = dict(sent=320)
        for arm,outcome in (('spill','guard_resumed'),('guard','guard_resumed'),('guard',None),
                            ('guard','guard_expired'),('guard','guard_cancelled')):
            enabled = arm=='guard'
            frames = guard_samples(enabled,outcome)
            trial = dict(total=total,passed=True,issues=[],group_comparison='spill-guard',
                         channels=channel_receipt(frames,arm,total,pressure=True),
                         spill=spill_receipt(frames,arm,total,pressure=True))
            if enabled and outcome!='guard_resumed':
                reason = 'incomplete spill guard' if outcome else 'spill guard not exercised'
                with self.assertRaisesRegex(ValueError,reason):
                    guard_receipt(frames,arm)
                with self.assertRaisesRegex(ValueError,'unrecorded guard'):
                    observe_guard(trial,frames,arm)
                trial.update(passed=False,issues=[reason])
            else:
                trial['guard'] = guard_receipt(frames,arm)
                wrong = dict(trial,guard=dict(trial['guard'],guard_waits=enabled))
                with self.assertRaisesRegex(ValueError,'guard receipt'):
                    observe_guard(wrong,frames,arm)
            guard = observe_guard(trial,frames,arm)
            self.assertIs(guard['guard_enabled'],enabled)
            self.assertIs(guard['guard_verified'],trial['passed'])
            self.assertIs(guard['guard_exercised'],enabled and bool(outcome))
            channel = observe_channel(trial,frames,arm)
            self.assertTrue(channel['channel_verified'])
            detail = observe_spill(trial,frames,arm,channel)
            self.assertTrue(detail['spill_rearmed'])
            self.assertEqual(detail['writes_unaccounted'],0)

    def test_guard_rejects_mixed_controls_and_counter_drift(self):
        for key,value in (('guard_enabled',1),('guard_waits',2),('guard_ns',21000001),
                          ('guard_max_ns',21000001),('guard_resumed',True),('guard_cancelled',-1),
                          ('spill_peak',129),('guard_expired',1),('guard_resumed',0),
                          ('pressure64_enabled',False),('group_enabled',False),('read8_enabled',False),
                          ('spill_enabled',False),('gomaxprocs',2)):
            frames = guard_samples()
            frames[-1]['go'][key] = value
            with self.subTest(key=key),self.assertRaises(ValueError):
                guard_receipt(frames,'guard')
        for key in GUARD_KEYS:
            frames = guard_samples()
            del frames[1]['go'][key]
            with self.assertRaises(ValueError):
                guard_receipt(frames,'guard')
            frames = guard_samples(False)
            frames[-1]['go'][key] = 1
            with self.assertRaises(ValueError):
                guard_receipt(frames,'spill')
            with self.assertRaisesRegex(ValueError,'unexpected spill guard'):
                channel_receipt(frames,'spill',dict(sent=320),pressure=True)
        with self.assertRaises(ValueError):
            guard_receipt(guard_samples(),'spill')

    def test_failed_spill_is_retained_and_never_credited(self):
        from report_udp_comparison import observe_channel, observe_spill
        frames = spill_samples()
        for f in frames[2:]:
            f['go'].update(queue_errors=1, queue_queued=299,queue_popped=299)
        trial = dict(total=dict(sent=320),passed=False,issues=['inactive or invalid channel','unreconciled UDP spill'])
        row = observe_channel(trial,frames,'spill')
        detail = observe_spill(trial,frames,'spill',row)
        self.assertFalse(detail['spill_verified'])
        self.assertFalse(detail['spill_rearmed'])
        self.assertEqual(detail['writes_unaccounted'],1)
        for override in (dict(passed=True),dict(issues=[])):
            with self.assertRaises(ValueError):
                observe_spill(dict(trial,**override),frames,'spill',row)

    def test_channel_switch_and_packet_balance(self):
        full = dict(peer_attempts=1, peer_success=1, peer_writes=101, queue_heads=11,
                    queue_queued=90, queue_popped=90, queue_errors=0, queue_empty=9,
                    queue_stale=0, queue_active=1, queue_peak=17, queue_disposed=0)
        empty = dict.fromkeys(full,0)
        def trial(arm, values):
            samples = [dict(state=state,go=values) for state in ('start','end','idle','idle','idle')]
            return channel_receipt(samples,arm,dict(sent=100))
        self.assertEqual(full,trial('channels',full))
        upgraded = dict(full,queue_mode=2,queue_peak=230,peer_writes=401,queue_queued=390,queue_popped=390)
        samples = [dict(state=s,go=upgraded) for s in ('start','end','idle','idle','idle')]
        self.assertEqual(upgraded,channel_receipt(samples,'borrow',dict(sent=400)))
        with self.assertRaises(ValueError):
            channel_receipt(samples,'channels',dict(sent=400))
        with self.assertRaises(ValueError):
            trial('borrow',full)
        self.assertEqual(empty,trial('control',empty))
        with self.assertRaises(ValueError):
            trial('control',full)
        with self.assertRaises(ValueError):
            trial('channels',empty)
        for k, v in (('peer_attempts',2), ('peer_writes',100), ('queue_heads',10), ('queue_popped',89),
                     ('queue_errors',1), ('queue_peak',257), ('queue_stale',1), ('queue_active',0),
                     ('queue_empty',0), ('queue_disposed',1), ('queue_peak',True)):
            with self.subTest(key=k), self.assertRaises(ValueError):
                trial('channels',dict(full,**{k:v}))

    def test_only_confirmed_missing_input_keeps_unverified_group_and_read8(self):
        from report_udp_comparison import observe_group
        # 321 arrived at the dispatcher, including one setup reply. Of
        # 321 payloads sent by the generator only 320 reached the verifier.
        total = dict(sent=321,received=320,lost=1)
        failed = dict(total=total,passed=False,group_comparison='spill-single',read8_checked=True,
                      issues=['inexact delivery','inconsistent UDP dispatch volume',
                              'unreconciled UDP grouping','unreconciled UDP read8'])
        frames = spill_samples()
        for f in frames:
            f['go'].update(group_calls=40,group_packets=300,group_offered=320,group_scalar=21,
                           read8_calls=41,read8_multi=40,read8_packets=321,read8_errors=0)
        for fn in (group_receipt,read8_receipt):
            with self.assertRaises(ValueError):
                fn(frames,'spill',total)
        with self.assertRaises(ValueError):
            batch_receipt(frames,total,spill=True)
        row = observe_group(failed,frames,'spill',read8=True)
        self.assertEqual((row['dispatch_missing'],row['read8_packets'],row['group_scalar']),(1,321,21))
        self.assertIs(row['group_verified'],False)
        self.assertIs(row['read8_verified'],False)
        for change in (dict(passed=True),dict(issues=failed['issues'][:-1]),
                       dict(issues=failed['issues'][1:]),dict(dispatch={}),dict(read8={}),
                       dict(read8_checked=False),dict(total=dict(sent=320,received=319,lost=1)),
                       dict(total=dict(sent=322,received=321,lost=1))):
            with self.subTest(change=change),self.assertRaises(ValueError):
                observe_group(dict(failed,**change),frames,'spill',read8=True)
        for k,v in (('group_enabled',False),('group_scalar',20),('group_packets',200),
                    ('read8_packets',320),('read8_errors',1),('mb_chunks8',1)):
            broken = frames[:-1]+[dict(state='idle',go=dict(frames[-1]['go'],**{k:v}))]
            with self.subTest(key=k),self.assertRaises(ValueError):
                observe_group(failed,broken,'spill',read8=True)
        # Historic shared try skipped the second receipt on group failure.
        legacy = dict(failed,group_comparison='read8-single',issues=failed['issues'][:-1])
        del legacy['read8_checked']
        for f in frames:
            f['go'].update(spill_enabled=False,queue_overflow=0,**dict.fromkeys(SPILL_KEYS,0))
        old = observe_group(legacy,frames,'read8',read8=True)
        self.assertFalse(old['read8_verified'])
        with self.assertRaises(ValueError):
            observe_group(dict(legacy,group_comparison='spill-single'),frames,'read8',read8=True)
        for f in frames:
            f['go'].update(read8_enabled=False,**dict.fromkeys(READ8_KEYS,0))
        self.assertFalse(observe_group(legacy,frames,'grouped',read8=True)['read8_verified'])
        disabled = dict(legacy,read8_checked=True,read8=read8_receipt(frames,'grouped',total))
        self.assertTrue(observe_group(disabled,frames,'grouped',read8=True)['read8_verified'])
        self.assertFalse(observe_group(legacy,frames,'grouped',read8=False)['group_verified'])

    def test_fallback_is_recorded_and_never_accepted(self):
        from report_udp_comparison import observe_channel
        m = dict(peer_attempts=1,peer_success=1,peer_writes=201,queue_heads=3,queue_peak=128,
                 queue_queued=128,queue_popped=128,queue_active=1,queue_errors=1,queue_empty=1,
                 queue_stale=0,queue_disposed=0)
        frames = [dict(state=s,time=i,go=m) for i,s in enumerate(('start','end','idle','idle','idle'))]
        t = dict(total=dict(sent=200),issues=['inactive or invalid channel'],passed=False)
        row = observe_channel(t,frames,'channels')
        self.assertFalse(row['channel_verified'])
        self.assertEqual(row['writes_outside_queue'],70)
        for override in (dict(passed=True),dict(issues=[])):
            with self.assertRaises(ValueError):
                observe_channel(dict(t,**override),frames,'channels')

    def test_native_wait_identifies_both_binaries(self):
        tag = "FV_HEV_NATIVE_WAIT="
        self.assertEqual(wait_receipt(tag+"1,321,320,0", "wait")["direct"], 320)
        self.assertFalse(wait_receipt(tag+"0,0,0,0", "drain")["enabled"])
        for which, numbers in (("plain", "0,0,0,0"), ("drain", "1,4,4,0"), ("wait", "0,0,0,0"),
                               ("wait", "1,0,0,0"), ("wait", "1,3,7,0"), ("wait", "1,4,4,1"),
                               ("drain", "0,3,3,0"), ("wait", "1,1,1,0\n"+tag+"1,1,1,0")):
            with self.subTest(which=which, numbers=numbers), self.assertRaises(ValueError):
                wait_receipt(tag + numbers, which)

    @unittest.skipUnless(shutil.which('swift'), 'requires Swift')
    def test_deadlines_and_solicitation(self):
        source = generate()
        def part(start, end):
            return source[source.index(start):source.index(end)]
        fixture = ('import Foundation\n' + part('private func bytes16(', 'private struct UDPEndpoint')
                   + part('private let videoSize', 'private func videoBody')
                   + part('private struct VideoReceive', 'private func runVideo('))
        subprocess.run(['swift', '-'], text=True, check=True, input=fixture + """
precondition(VideoReceive(received: 8, control: 1).complete(8))
precondition(!VideoReceive(received: 7).complete(8))
precondition(!VideoReceive(received: 8, reordered: 1).complete(8))
precondition(!VideoReceive(received: 8, duplicates: 1).complete(8))
precondition(!VideoReceive(received: 8, bad: 1).complete(8))
private var clock = VideoClock()
let period = 8.0 / 4096
for i in 0..<4 {
    let ideal = Double(i) * period
    precondition(clock.deadline(ideal) == ideal)
    clock.record(7.0 / 1000)
}
precondition(clock.deadline(4 * period) == 7.0 / 1000 + 2 * period)
precondition(clock.deadline(1) == 1)
var packet = Data(repeating: 0, count: 64)
packet[0] = 96
packet[5] = 24
packet[6] = 58
packet[7] = 255
packet[40] = 135
let sum = checksum([0,24,0,58,135,0])
packet.replaceSubrange(42..<44, with: bytes16(Int(sum)))
precondition(isSolicitation(packet))
packet[7] = 64
precondition(!isSolicitation(packet))
packet[7] = 255
packet[63] = 1
precondition(!isSolicitation(packet))
""")
        subprocess.run(['swift','-D','FV_SENDER_TRACE','-'],text=True,check=True,input=fixture+"""
for scale: UInt64 in [24000000, 1000000000] {
    let step = (scale + 511) / 512
    for target in [step-1, step, step+1, 16*step+1, UInt64.max] {
        let start = target == UInt64.max ? target-16*step : 0
        precondition(nextWake(now: start, due: target, limit: .max) == target)
        var t = start
        while t < target {
            let w = nextWake(now: t, due: target, limit: step)
            precondition(w > t && w <= target && w-t <= step)
            t = w
        }
        precondition(t == target)
    }
}
""")
        # A coalesced timer may wake 18 ms late throughout the entire run.
        # The recovery probe must still respect its rolling bound and avoid
        # skipping an ID or advancing a group ahead of its absolute deadline.
        subprocess.run(['swift','-D','FV_VIDEO_RECOVERY','-'],text=True,check=True,input=fixture+"""
private var clock = VideoClock()
var starts = [Double]()
var now = 0.0
precondition(videoGroups == 32)
for i in 0..<(4096 * 60 / 8) {
    let ideal = Double(i) / 512
    let due = clock.deadline(ideal)
    if now < due { now = due + 0.018 }
    precondition(now >= ideal)
    if i >= 32 { precondition(now - starts[i - 32] >= 0.03125 - 1e-10) }
    starts.append(now)
    clock.record(now)
}
precondition(now <= 60.03)
""")

    def test_isolated_reply(self):
        text = generate()
        self.assertNotIn('print("ORIGIN reply=', text)
        self.assertIn('MSG_DONTWAIT, $0, senderLength',text)
        self.assertEqual(text.count('try runVideo('),1)
        self.assertNotIn('udp-recv-buffer-size:',text)
        self.assertIn(r'"\n  udp-recv-buffer-size: \(requested)\n"',generate(True))

    def test_capacity_and_counters(self):
        data = """FV_UDP_PEER=786896,2097152,2097152
FV_UDP_PATH_BEFORE=2,60,2
FV_UDP_XRAY_BEFORE=outbound>>>loopback>>>traffic>>>downlink>>>1280
FV_UDP_XRAY_BEFORE=inbound>>>hev>>>traffic>>>downlink>>>1290
FV_UDP_PATH_AFTER=11,12000,11
FV_UDP_XRAY_AFTER=inbound>>>hev>>>traffic>>>downlink>>>14190
FV_UDP_XRAY_AFTER=outbound>>>loopback>>>traffic>>>downlink>>>14080"""
        result = buffer_path(data,2097152)
        self.assertEqual(result['bridge_packets'],9)
        self.assertEqual(result['xray']['outbound>>>loopback>>>traffic>>>downlink'],12800)
        with self.assertRaises(ValueError):
            buffer_path('FV_UDP_ROLES=1,2,1,true,true\n'+data,2097152)
        self.assertEqual(buffer_path('FV_UDP_ROLES=1,1,1,false,true\n'+data,2097152),result)
        dup = 'FV_UDP_ROLES=1,1,2,true,true\n'
        self.assertEqual(buffer_path(dup+data,2097152,channels=True),result)
        with self.assertRaises(ValueError):
            buffer_path(dup+data,2097152)
        with self.assertRaises(ValueError):
            buffer_path(dup+dup+data,2097152,channels=True)
        with self.assertRaises(ValueError):
            buffer_path('FV_UDP_ROLES=1,1,1,false,true\n'+data,2097152,channels=True)
        with self.assertRaises(ValueError):
            buffer_path('FV_UDP_ROLES=1,1,0,false,true\n'+data,2097152)
        with self.assertRaises(ValueError):
            buffer_path(data.replace(',2097152,2097152',',2097152,524288'),2097152)

    def test_receive_turns(self):
        baseline = 'FV_HEV_TURNS=1,0,3,11,0,0,0,0,0,0,0,0,0'
        grouped = 'FV_HEV_TURNS=1,0,3,1,0,0,0,0,0,0,0,0,1'
        total = {'received':10}
        self.assertEqual(counters(baseline,False,total)['packets'],11)
        self.assertEqual(counters(grouped,True,total)['packets'],11)
        with self.assertRaises(ValueError):
            counters(baseline,True,total)
        with self.assertRaises(ValueError):
            counters(grouped,True,{'received':9})

    def test_loss_across_stages(self):
        drops = udp_full('udp:\n\t2 dropped due to full socket buffers\n')
        total = dict(sent=12,received=10,lost=2,control_packets=1)
        path = dict(hev_packets=11,bridge_packets=11,hev_bytes=10*1332+68,
                    xray={'inbound>>>hev>>>traffic>>>downlink':12*1302,
                          'outbound>>>loopback>>>traffic>>>downlink':12*1280})
        row = reconcile('ipv6',total,path,drops)
        self.assertTrue(row['matches_missing_ids'] and row['full_xray_volume'] and row['matched_egress'])
        path['bridge_packets'] -= 1
        path['xray']['inbound>>>hev>>>traffic>>>downlink'] -= 1
        row = reconcile('ipv6',total,path,drops+1)
        self.assertFalse(row['matches_missing_ids'] or row['full_xray_volume'] or row['matched_egress'])
        with self.assertRaises(ValueError):
            reconcile('ipv6',total,path,-1)

    def test_windows(self):
        rows,end = receipts()
        self.assertEqual(validate(rows,end),[])
        for r in (rows[1],end):
            delta = 5 if r is not end else 5/len(rows)
            r['remaining_cpu_pct'] += delta
            r['cpu_pct'] += delta
        self.assertEqual(validate(rows,end),['CPU limit in 2'])

    def test_full_rate_with_one_missing_packet(self):
        rows,end = receipts()
        for r in (rows[0],end):
            r['received'] -= 1
            r['bytes'] -= PAYLOAD
            r['mbit_s'] = 8*r['bytes']/r['seconds']/1e6
        end['lost'] = 1
        self.assertEqual(validate(rows,end),['inexact delivery'])
        end['lost'] = 0
        with self.assertRaises(ValueError):
            validate(rows,end)

    def test_out_of_order_at_full_rate(self):
        rows,end = receipts()
        # A stale probe may have set passed=True after seeing every ID.
        rows[1]['reordered'] = end['reordered'] = 1
        self.assertIn('inexact delivery',validate(rows,end))
        end['reordered'] = 0
        rows[2]['reordered'] = -1
        with self.assertRaisesRegex(ValueError,'reordered'):
            validate(rows,end)

    def test_paired_report_rechecks_order_and_rate(self):
        from report_udp_comparison import recheck_gate
        for arm,target in (('relief','channel'), ('wake32','channel'), ('grouped','channel'),
                           ('read8','channel'), ('spill','channel'), ('guard','channel'), ('sliced','native wait')):
            rows,end = receipts()
            trial = dict(total=end,passed=True,issues=[])
            recheck_gate(trial, rows, arm)
            rows[-1]['reordered'] = end['reordered'] = 1
            with self.subTest(arm=arm), self.assertRaisesRegex(ValueError,'original gate'):
                recheck_gate(trial, rows, arm)
            recheck_gate(dict(trial,passed=False,issues=['inexact delivery']),rows,arm)
            rows[-1]['reordered'] = end['reordered'] = 0
            # Below the paired 41.93 floor, still within the generic 1% tolerance.
            for r in (rows[-1],end):
                r['seconds'] += .05
                r['mbit_s'] = r['offered_mbit_s'] = 8*r['bytes']/r['seconds']/1e6
            self.assertEqual(validate(rows,end),[])
            with self.subTest(arm=arm), self.assertRaisesRegex(ValueError,'original gate'):
                recheck_gate(trial,rows,arm)
            recheck_gate(dict(trial,passed=False,issues=[target+' delivery target']),rows,arm)
            for r in (rows[-1],end):
                r['seconds'] += 1
                r['mbit_s'] = r['offered_mbit_s'] = 8*r['bytes']/r['seconds']/1e6
            recheck_gate(dict(trial,passed=False,issues=['phase rate']),rows,arm)
            with self.assertRaisesRegex(ValueError,'original gate'):
                recheck_gate(trial,rows,arm)

    def test_overtime_and_drain(self):
        rows,end = receipts()
        rows.append(dict(rows[0],window=13))
        for r in rows:
            r['control_packets'] = 0
        rows[0]['control_packets'] = 1
        end.update(control_packets=1,clock_groups=4,drain_ms=2001,timed_out=True,missing_ranges=0,
                   longest_missing=0,first_missing=-1,last_missing=-1,sender_seconds=65,seconds=65)
        rows[-1].update(received=0,sent=0)
        for r in (rows[-1],end):
            r['bytes'] = r['received']*PAYLOAD
            r['mbit_s'] = r['offered_mbit_s'] = 8*r['bytes']/r['seconds']/1e6
        self.assertIn('origin timeout',validate(rows,end))
        end['missing_ranges'] = 1
        with self.assertRaises(ValueError):
            validate(rows,end)


if __name__ == '__main__':
    unittest.main()
