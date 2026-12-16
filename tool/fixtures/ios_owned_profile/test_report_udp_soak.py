"""Simulate journal failures separately from measured device evidence."""
import json
from pathlib import Path
import tempfile
import unittest

from report_udp_cpu import summary, write
from report_udp_soak import COUNTERS, analyze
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
