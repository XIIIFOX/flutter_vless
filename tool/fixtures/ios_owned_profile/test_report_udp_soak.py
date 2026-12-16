"""Simulate journal failures separately from measured device evidence."""
import json
from pathlib import Path
import tempfile
import unittest

from report_udp_cpu import summary, write
from report_udp_soak import COUNTERS, analyze, cpu_below_limit, fixed_windows
from test_report_udp_cpu import trial


def fake(seconds):
    r = trial(1)
    n = 4096 * seconds
    r.update(planned=n, sent=n, received=n, verifiedBytes=n*1280, seconds=float(seconds),
             lastBodyAt=1.+seconds, transferEndedAt=1.+seconds, sampleSeconds=seconds, sampleFilesOK=True,
             mbps=41.94304, offeredMbps=41.94304, rate=4096, senderSeconds=float(seconds))
    r["perFlow"][0].update(sent=n, received=n, verifiedBytes=n*1280)
    for k in ("sentBy100ms","receivedBy100ms"):
        r[k] = r[k]*(seconds//60) + [0]*100
    ticks,go,provider = [],[],[]
    for i,t in enumerate([0]+list(range(3,seconds+1,5))+[seconds+3]):
        kind = 1 if not i else 2 if t>seconds else 0
        data = dict(uptime_ns=t*10**9,hev=1,go=8,missed=0,left=0,added=0,
                    hev_us=t*80000,go_us=t*350000,user_us=t*180000,system_us=t*260000,
                    hev_sys_us=t*50000,go_sys_us=t*201000,threads=15)
        tag = dict(seq=i+1,kind=kind,pid=7,generation=3)
        ticks.append(dict(data,**tag,ready=1,hev_running=1))
        if not kind:
            provider.append(dict(uptime_ns=t*10**9+10000,pid=7,generation=3,ready=1,hev_running=1,
                                 cpu_us=t*440000,up_packets=0,up_bytes=0,down_packets=t*4096,
                                 down_bytes=t*4096*1312,footprint_bytes=14000000))
        if not kind and i%12:
            continue
        m = dict.fromkeys(COUNTERS,0)
        m.update(r["goAfter"]["metrics"],heap_goal_bytes=4900000,goroutines=79)
        total = min(n,max(0,t-1)*4096)
        m.update(peer_writes=total+1,queue_heads=total//2+1,queue_queued=total//2,queue_popped=total//2)
        go.append(dict(tag,metrics=m,uptime_ns=t*10**9+20000))
        if kind:
            r["goBefore" if kind==1 else "goAfter"] = dict(go[-1],cpu=[data],sampleOK=True,
                           goRows=len(go),cpuRows=len(ticks),sampleSeconds=seconds,arm="queue")
    return r,ticks,go,provider


class Journal(unittest.TestCase):
    def test_fixed_bins_keep_boundary_delays_and_tail(self):
        r = fake(180)[0]
        send,recv = r["sentBy100ms"],r["receivedBy100ms"]
        send[:1800] = [410,409,410,409,410]*360
        recv[:1800] = send[:1800]
        recv[49] -= 10
        recv[50] += 10
        recv[1799] -= 1
        recv[1800] += 1
        rows = list(fixed_windows("t",r))
        self.assertEqual(len(rows),37)
        self.assertEqual(rows[0]["sent_minus_received"],10)
        self.assertEqual(rows[1]["sent_minus_received"],0)
        self.assertTrue(rows[-1]["tail"])
        self.assertIsNone(rows[-1]["mbit_s"])
        recv[1800] += 1
        with self.assertRaisesRegex(ValueError,"packet timeline"):
            list(fixed_windows("t",r))

    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)/"s99"
        self.root.mkdir()
        (self.root/"hev.txt").write_text("channels-wait")

    def get(self,r,ticks,go,provider):
        write(self.root/"provider.csv",provider)
        write(self.root/"cpu.csv",ticks)
        (self.root/"go.jsonl").write_text("".join(json.dumps(s)+"\n" for s in go))
        (self.root/"receipt.json").write_text(json.dumps(r))
        return analyze(self.root)

    def test_pilot_and_hour_keep_both_edges(self):
        for seconds in (180,3600):
            rows,windows,flows,pairs,brackets,runtime,bins=self.get(*fake(seconds))
            self.assertTrue(rows[0]["passed"])
            self.assertEqual(len(windows),seconds//5-1)
            self.assertEqual(len(windows),len(pairs))
            self.assertEqual(len(brackets),seconds//5+1)
            self.assertEqual(len(runtime),seconds//60+2)
            self.assertEqual(len(bins),seconds//60)
            self.assertEqual(brackets[0]["start_s"],-1)
            self.assertEqual(brackets[-1]["end_s"],seconds+2)
            with self.assertRaises(ValueError):
                summary(self.root)

    def test_lost_or_wrong_samples(self):
        for mutate in (lambda r,c,g,p: c.pop(9),lambda r,c,g,p:g.pop(1),
                       lambda r,c,g,p:c[2].update(ready=0),lambda r,c,g,p:c[3].update(pid=11),
                       lambda r,c,g,p:g[1].update(seq=9),lambda r,c,g,p:g[2]["metrics"].update(gogc=20),
                       lambda r,c,g,p:p[5].update(uptime_ns=p[5]["uptime_ns"]+11_000_000),
                       lambda r,c,g,p:r.update(sampleFilesOK=False),
                       lambda r,c,g,p:r.update(transferEndedAt=200.)):
            dataset=fake(180)
            mutate(*dataset)
            with self.assertRaises(ValueError):
                self.get(*dataset)

    def test_keep_over_budget_and_partial_intervals(self):
        data=fake(180)
        data[1][1]["user_us"]+=180000 # exactly 50% in first bracket
        self.assertFalse(self.get(*data)[0][0]["passed"])
        data=fake(180)
        data[1][1]["missed"]=1
        self.assertFalse(self.get(*data)[0][0]["passed"])
        data=fake(180)
        data[3][3]["cpu_us"]+=400000
        self.assertFalse(self.get(*data)[0][0]["passed"])

    def test_require_matching_cumulative_provider_cpu(self):
        # A constant offset leaves all provider rates unchanged. A missing
        # counter also looks harmless if the only test is a 50% ceiling.
        for change in (lambda n:0, lambda n:n//2, lambda n:n+200000, lambda n:n-1):
            data=fake(180)
            for p in data[3]:
                p["cpu_us"]=change(p["cpu_us"])
            result=self.get(*data)[0][0]
            self.assertLess(result["provider_peak_pct"],50)
            self.assertFalse(result["paired_ok"])
            self.assertFalse(result["passed"])
        data=fake(180)
        for p in data[3]:
            p["cpu_us"]+=5
        self.assertTrue(self.get(*data)[0][0]["passed"])

    def test_provider_edges_are_gated_without_extra_export_rows(self):
        for edge in ("cold","first","last","after"):
            data=fake(180)
            p=data[3]
            # The first poll can predate readiness. Only the process CPU
            # delta is comparable across setup or teardown.
            p.insert(0,dict(p[0],uptime_ns=500_010_000 if edge=="first" else 0,
                            cpu_us=0,ready=0,hev_running=0))
            p.append(dict(p[-1],uptime_ns=p[-1]["uptime_ns"]+5_000_000_000,
                          cpu_us=p[-1]["cpu_us"]+(2500000 if edge=="last" else 2200000)))
            if edge=="after":
                p.append(dict(p[-1],uptime_ns=p[-1]["uptime_ns"]+5_000_000_000,
                              cpu_us=p[-1]["cpu_us"]+3000000))
            summary,windows,_,pairs,*_=self.get(*data)
            self.assertEqual(len(pairs),len(windows))
            self.assertEqual(summary[0]["provider_peak_pct"],44)
            for key in ("paired_ok","passed"):
                self.assertEqual(summary[0][key],edge in ("cold","after"),edge)

    def test_periodic_tick_after_last_body_is_still_paired(self):
        receipt,ticks,go,provider=fake(180)
        # A periodic tick at 182 s lies between the last body (181 s) and
        # the final anchor (183 s), so it has no interior pair.
        t=182
        ticks.insert(-1,dict(ticks[-1],kind=0,uptime_ns=t*10**9,hev_us=t*80000,
                             go_us=t*350000,user_us=t*180000,system_us=t*260000,
                             hev_sys_us=t*50000,go_sys_us=t*201000))
        ticks[-1]["seq"]=go[-1]["seq"]=len(ticks)
        receipt["goAfter"].update(seq=len(ticks),cpuRows=len(ticks))
        provider.append(dict(provider[-1],uptime_ns=t*10**9+10000,cpu_us=t*440000))
        self.assertTrue(self.get(receipt,ticks,go,provider)[0][0]["passed"])
        provider.pop()
        self.assertFalse(self.get(receipt,ticks,go,provider)[0][0]["paired_ok"])

    def test_integer_threshold(self):
        rows=[dict(uptime_ns=1_000_000_000_000_001,cpu_us=123),
              dict(uptime_ns=1_000_005_000_000_001,cpu_us=2500123)]
        self.assertFalse(cpu_below_limit(rows,("cpu_us",),1e6,1e6+5))
        rows[-1]["cpu_us"]-=1
        self.assertTrue(cpu_below_limit(rows,("cpu_us",),1e6,1e6+5))

    def test_silent_gaps_and_attribution(self):
        data=fake(180)
        bins=data[0]["receivedBy100ms"]
        bins[100]+=sum(bins[80:100])
        bins[80:100]=[0]*20
        with self.assertRaises(ValueError):
            self.get(*data)
        for mutate in (lambda r,c,g,p:p[3].update(footprint_bytes=0),
                       lambda r,c,g,p:g[1]["metrics"].update(queue_active=0),
                       lambda r,c,g,p:c[3].update(go_us=c[3]["go_us"]+600000)):
            data=fake(180)
            mutate(*data)
            self.assertFalse(self.get(*data)[0][0]["passed"])


if __name__=="__main__":
    unittest.main()
