"""Socket-free tests of the macOS channel batch counters and JSON fields."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import channel_batches as batches


DISPATCHER = """package udp
import (
    "sync"
    "io"
)

type fakeReader struct { calls int }
func (r *fakeReader) ReadMultiBuffer() ([]int, error) {
    lengths := [...]int{0, 1, 2, 3, 4, 7, 8, 9, 16, 17}
    r.calls++
    if r.calls > len(lengths) { return make([]int, 19), io.EOF }
    return make([]int, lengths[r.calls-1]), nil
}
type fakeTimer struct { calls int }
func (t *fakeTimer) Update() { t.calls++ }

func handleInput() {
    input, timer := &fakeReader{}, &fakeTimer{}
    delivered := 0
    for {
        mb, err := input.ReadMultiBuffer()
        if err != nil { break }
\t\ttimer.Update()
\t\tfor _, b := range mb {
            delivered += b + 1
        }
    }
    if input.calls != 11 || timer.calls != 10 || delivered != 67 { panic("changed dispatch") }
}

func Exercise(n int) {
    var wg sync.WaitGroup
    for i := 0; i < n; i++ {
        wg.Add(1)
        go func(){ defer wg.Done(); handleInput() }()
    }
    wg.Wait()
}
"""

METRICS = """package XRay
import (
    "encoding/json"
)
type desktopVPNRuntimeMetrics struct {
    QueueMode int `json:"queue_mode"`
    QueueOverflow uint64 `json:"queue_overflow"`
}
func GetDesktopVPNRuntimeMetrics() string {
    snapshot := desktopVPNRuntimeMetrics{QueueMode: 2, QueueOverflow: 7}
    encoded, err := json.Marshal(snapshot)
    if err != nil { panic(err) }
    return string(encoded)
}
"""

GO_TEST = """package XRay
import (
    "encoding/json"
    "reflect"
    "testing"
    "github.com/xtls/xray-core/transport/internet/udp"
)

// go test -count repeats in a single process, like successive snapshots.
var exercises uint64

func TestBatches(t *testing.T) {
    check := func() {
        n, max := exercises, uint64(0)
        if n != 0 { max = 17 }
        want := map[string]uint64{
            "queue_mode": 2, "queue_overflow": 7,
            "mb_empty": n, "mb_one": n, "mb_two_three": 2*n,
            "mb_four_seven": 2*n, "mb_eight_plus": 4*n, "mb_packets": 67*n,
            "mb_chunks8": 13*n, "mb_max": max,
        }
        got := map[string]uint64{}
        err := json.Unmarshal([]byte(GetDesktopVPNRuntimeMetrics()), &got)
        if err != nil || !reflect.DeepEqual(got, want) { t.Fatalf("%v: %v, want %v", err, got, want) }
    }
    check()
    udp.Exercise(1)
    exercises++
    check()
    udp.Exercise(8)
    exercises += 8
    check()
}
"""


class BatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "routing"
        self.dispatcher = self.root / batches.DISPATCHER
        self.metrics = self.root / batches.METRICS
        self.dispatcher.parent.mkdir(parents=True)
        self.metrics.parent.mkdir()
        self.dispatcher.write_text(DISPATCHER)
        self.metrics.write_text(METRICS)
        self.module = self.root / "mobile/go.mod"
        self.module.write_text("module fixture\n\ngo 1.22\n\nrequire (\n"
                               f"\tgithub.com/xtls/xray-core {batches.CORE}\n)\n"
                               "replace github.com/xtls/xray-core => ../Core\n")
        (self.root / "Core/go.mod").write_text("module github.com/xtls/xray-core\n\ngo 1.22\n")

    def install_tiny(self):
        # Match only the two known tiny templates. The real installer has no
        # override for its pinned dispatcher or desktop metrics.
        with patch.multiple(batches,
                            DISPATCHER_SHA=hashlib.sha256(DISPATCHER.encode()).hexdigest(),
                            METRICS_SHA=hashlib.sha256(METRICS.encode()).hexdigest()):
            batches.install(self.root)

    def test_histogram_and_original_delivery(self):
        self.install_tiny()
        (self.root / "mobile/batches_test.go").write_text(GO_TEST)
        env = dict(os.environ, GOWORK="off", GOPROXY="off", GOTOOLCHAIN="local",
                   GOENV="off", GOTELEMETRY="off", GOFLAGS="")
        subprocess.run(["go", "test", "-count=4", "-mod=readonly", "."],
                       cwd=self.module.parent, check=True, env=env, timeout=120)
        with self.assertRaises(ValueError):
            self.install_tiny()

    def test_unpinned_or_shared_sources_are_untouched(self):
        with self.assertRaises(ValueError):
            batches.install(self.root)
        for path in (self.dispatcher, self.metrics, self.module):
            pristine = path.read_text()
            path.write_text("modified\n")
            with self.assertRaises(ValueError):
                self.install_tiny()
            self.assertEqual(path.read_text(), "modified\n")
            path.write_text(pristine)
        os.link(self.metrics, self.root / "alias")
        with self.assertRaises(ValueError):
            self.install_tiny()
        self.assertEqual(self.dispatcher.read_text(), DISPATCHER)
        self.assertEqual(self.metrics.read_text(), METRICS)


if __name__ == "__main__":
    unittest.main()
