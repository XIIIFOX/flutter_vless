"""Check the timer decomposition with a simulated late wake and a slow send."""
import unittest

from sender_trace import analyze, policy


def fixture():
    rows = []
    bins = [0]*5
    start = end = last = 100.
    total = dict(planned_packets=40*8,sent=40*8,sent_by_100ms=bins,max_lag_ms=0.,max_wake_lag_ms=0.,
                 max_send_gap_ms=0.,max_burst_ms=0.)
    for i in range(40):
        ideal = start+i/512
        due = max(ideal, rows[i-32][4]+1/32) if i>=32 else ideal
        before = end+.00001
        after = max(due,before) + (.17 if i in (1,33) else 0)
        began = after+.000001
        end = began+(.05 if i==37 else .0001)
        waits = int(before<due)
        rows.append([ideal,due,before,after,began,end,waits,0,8])
        bins[int((end-start)*10)] += 8
        for key,x in [('max_lag_ms',began-ideal),('max_wake_lag_ms',began-due),
                      ('max_send_gap_ms',began-last),('max_burst_ms',end-began)]:
            total[key] = max(total[key],x*1000)
        last = began
    total['sender_seconds'] = end-start
    return rows,start,total,[{'kind':'work','from':100.11,'to':100.12}]


class TimerTests(unittest.TestCase):
    def test_slow_send_and_late_pacing(self):
        report, gaps = analyze(*fixture())
        self.assertEqual(report['gaps_40ms'],3)
        self.assertEqual(report['late_waits_40ms'],2)
        self.assertEqual(report['late_cap_waits_40ms'],1)
        self.assertEqual(report['independent_work_inside'],1)
        self.assertEqual(report['stalled_bursts'],1)
        self.assertEqual([r['group'] for r in gaps],[1,33,37,38])
        self.assertAlmostEqual(gaps[1]['oversleep_ms'],170.)
        self.assertEqual(gaps[-1]['oversleep_ms'],0.)
        for r in gaps:
            self.assertAlmostEqual(r['gap_ms'],sum(r[k] for k in
                ('previous_group_ms','before_check_ms','wait_ms','after_check_ms')))

    def test_slice_evidence(self):
        row = dict(calls=2,waited=1,interrupted=0)
        sliced = 'FV_SENDER_POLICY=1,1,46875,24000000.0'
        self.assertEqual(policy('ipv6-sliced',[sliced],row),1)
        for log in ([],[sliced,sliced], [sliced.replace('46875','46876')], [sliced.replace('1,1','1,3')]):
            with self.assertRaises(ValueError):
                policy('ipv4-sliced',log,row)
        with self.assertRaises(ValueError):
            policy('ipv6-whole',[sliced],row)

    def test_bad_trace_fails(self):
        for i,k,v in [(3,0,100.),(33,1,100.1),(8,2,float('nan')),(33,3,200.),
                      (1,6,0),(1,7,2),(4,8,7)]:
            f = fixture()
            f[0][i][k] = v
            with self.subTest(i=i,k=k), self.assertRaises(ValueError):
                analyze(*f)
        for key,value in [('sent',300),('sent_by_100ms',[8]*41),('max_wake_lag_ms',0.)]:
            f = fixture()
            f[2][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                analyze(*f)


if __name__=='__main__':
    unittest.main()
