"""Exercise the actual Go runtime counters without starting a tunnel."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

import channel_latency as delay


class Latency(unittest.TestCase):
    def test_histograms(self):
        src = """package main
import (
    "encoding/json"
    "fmt"
    "runtime"
    "runtime/metrics"
)
type desktopVPNRuntimeMetrics struct {
   Idle float64
}
func snapshotGo() {
    const (
        live = iota
\t\tgoCPUIdle
\t)
    samples := [...]metrics.Sample{
        live:{Name:"/gc/gogc:percent"},goCPUIdle:{Name:"/cpu/classes/idle:cpu-seconds"},
    }
    metrics.Read(samples[:])
    snapshot := desktopVPNRuntimeMetrics{
        Idle:samples[goCPUIdle].Value.Float64(),
    }
    data,err:=json.Marshal(snapshot)
    if err!=nil { panic(err) }
    fmt.Println(string(data))
}
func main() {
    snapshotGo()
    for i:=0;i<1000;i++ { runtime.Gosched() }
    runtime.GC()
    snapshotGo()
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'latency.go'
            path.write_text(src)
            delay.install(path)
            before = path.read_bytes()
            with self.assertRaises(ValueError):
                delay.install(path)
            self.assertEqual(path.read_bytes(),before)
            result = subprocess.check_output(['go','run',str(path)],cwd=tmp,text=True,timeout=90,
                env=dict(os.environ,GOWORK='off',GOTOOLCHAIN='local',GOPROXY='off',GOMAXPROCS='2'))
        a,b = [json.loads(v) for v in result.splitlines()]
        self.assertGreater(delay.latency_delta(a,b)['gc_pause_observations'],0)
        self.assertGreater(delay.latency_delta(a,b)['runnable_observations'],0)

    def test_clock_boundaries_and_negative_buckets(self):
        def row(values):
            return dict(runnable=values,gc_pause=values)
        a,b = row([10,8,7,5,3,1]),row([14,12,10,7,4,1])
        result = delay.latency_report([dict(go=v) for v in (a,b,b,b,b)])
        self.assertEqual(result['gc_pause_observations'],4)
        self.assertEqual(result['runnable_ge_16777216ns'],2)
        for malformed in (None,[],[0]*7,[14,10,10,7,4,1],[14,12,10,7,4,0],[14,12,10,7,4,True]):
            with self.assertRaises(ValueError):
                delay.latency_delta(a,row(malformed))
        with self.assertRaises(ValueError):
            delay.latency_report([dict(go=a)]*5)


if __name__ == '__main__':
    unittest.main()
