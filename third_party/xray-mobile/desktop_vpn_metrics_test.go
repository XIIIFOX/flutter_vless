//go:build macos || (darwin && !ios)

package XRay

import (
	"encoding/json"
	"runtime"
	"runtime/debug"
	"testing"
)

func readDesktopVPNMetricsForTest(t *testing.T) desktopVPNRuntimeMetrics {
	t.Helper()
	var snapshot desktopVPNRuntimeMetrics
	if err := json.Unmarshal([]byte(GetDesktopVPNRuntimeMetrics()), &snapshot); err != nil {
		t.Fatalf("read native runtime metrics: %v", err)
	}
	return snapshot
}

func TestDesktopVPNRuntimeMetrics(t *testing.T) {
	previousLimit := debug.SetMemoryLimit(-1)
	previousGOGC := debug.SetGCPercent(100)
	defer debug.SetMemoryLimit(previousLimit)
	defer debug.SetGCPercent(previousGOGC)
	SetDesktopVPNMemoryLimit()

	before := readDesktopVPNMetricsForTest(t)
	const allocationSize = 2 << 20
	retained := make([]byte, allocationSize)
	runtime.GC()
	after := readDesktopVPNMetricsForTest(t)
	runtime.KeepAlive(retained)

	if after.GOGC != 100 || after.MemoryLimitBytes != desktopVPNMemoryLimitBytes {
		t.Fatalf("snapshot did not identify desktop policy: %+v", after)
	}
	if after.GOMAXPROCS != uint64(runtime.GOMAXPROCS(0)) || after.Goroutines == 0 {
		t.Fatalf("snapshot did not identify running Go workers: %+v", after)
	}
	if after.HeapLiveBytes < allocationSize || after.HeapGoalBytes == 0 ||
		after.RuntimeMemoryBytes < after.HeapLiveBytes || after.HeapAllocatedTotalBytes-before.HeapAllocatedTotalBytes < allocationSize {
		t.Fatalf("snapshot did not account for retained allocation: before=%+v after=%+v", before, after)
	}
	if after.GCCycles <= before.GCCycles || after.GCCPUSeconds < before.GCCPUSeconds ||
		after.GoCPUTotalSeconds < before.GoCPUTotalSeconds || after.GCMarkAssistCPUSeconds < before.GCMarkAssistCPUSeconds ||
		after.GCMarkDedicatedCPUSeconds < before.GCMarkDedicatedCPUSeconds ||
		after.GCMarkIdleCPUSeconds < before.GCMarkIdleCPUSeconds {
		t.Fatalf("snapshot did not expose cumulative GC counters: before=%+v after=%+v", before, after)
	}
	if after.GCLimiterLastEnabledCycle > after.GCCycles+1 {
		t.Fatalf("GC limiter reported an unstarted collection: %+v", after)
	}
}
