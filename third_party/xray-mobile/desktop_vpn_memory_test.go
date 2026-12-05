//go:build macos || (darwin && !ios)

package XRay

import (
	"fmt"
	"math"
	"runtime"
	"runtime/debug"
	"runtime/metrics"
	"testing"
	"time"
)

func TestDesktopMemoryBudgetTransitions(t *testing.T) {
	if !desktopVPNAdaptiveMemory {
		t.Skip("historical desktop budget")
	}
	at := time.Unix(1, 0)
	policy := desktopMemoryPolicy{limit: desktopVPNMemoryLimitBytes}
	update := func(at time.Time, retained uint64) int64 {
		policy.limit = policy.nextLimit(at, retained)
		return policy.limit
	}

	if limit := update(at, 232*desktopMiB); limit != 320*desktopMiB {
		t.Fatalf("growth did not jump directly to a rounded target: %d", limit)
	}
	if limit := update(at.Add(time.Second), math.MaxUint64); limit != desktopVPNMaxMemory {
		t.Fatalf("growth escaped its cap: %d", limit)
	}
	lowAt := at.Add(2 * time.Second)
	if limit := update(lowAt, 135*desktopMiB); limit != desktopVPNMaxMemory {
		t.Fatalf("immediately shrank on low pressure: %d", limit)
	}
	if limit := update(lowAt.Add(29*time.Second), 135*desktopMiB); limit != desktopVPNMaxMemory {
		t.Fatalf("shrank before hysteresis: %d", limit)
	}
	update(lowAt.Add(30*time.Second), 310*desktopMiB)
	if limit := update(lowAt.Add(31*time.Second), 135*desktopMiB); limit != desktopVPNMaxMemory {
		t.Fatalf("transient renewed pressure did not restart hysteresis: %d", limit)
	}

	for step := 1; step <= (desktopVPNMaxMemory-desktopVPNMemoryLimitBytes)/desktopVPNMemoryStep; step++ {
		now := lowAt.Add(31*time.Second + time.Duration(step)*desktopVPNMemoryShrinkDelay)
		want := desktopVPNMaxMemory - int64(step)*desktopVPNMemoryStep
		if limit := update(now, 135*desktopMiB); limit != want {
			t.Fatalf("shrink step %d: want %d, got %d", step, want, limit)
		}
	}
}

func TestDesktopMemoryRuntimeMetrics(t *testing.T) {
	previousLimit := debug.SetMemoryLimit(-1)
	previousGOGC := debug.SetGCPercent(100)
	desktopMemory.Lock()
	previousPolicy := desktopMemory.policy
	desktopMemory.policy = desktopMemoryPolicy{}
	desktopMemory.Unlock()
	defer func() {
		desktopMemory.Lock()
		desktopMemory.policy = previousPolicy
		debug.SetMemoryLimit(previousLimit)
		debug.SetGCPercent(previousGOGC)
		desktopMemory.Unlock()
	}()

	SetDesktopVPNMemoryLimit()
	at := time.Now()
	if !desktopVPNAdaptiveMemory {
		refreshDesktopMemoryLimit(at)
		if current := debug.SetMemoryLimit(-1); current != desktopVPNMemoryLimitBytes {
			t.Fatalf("historical control must remain fixed: %d", current)
		}
		return
	}

	// Establish a clean mark, then allocate beyond base without letting the
	// collector mark the temporary objects in this first measurement.
	debug.SetMemoryLimit(math.MaxInt64)
	debug.SetGCPercent(-1)
	runtime.GC()
	const retainedAllocation = 205 * desktopMiB
	heapOnly := make([]byte, retainedAllocation)
	samples := []metrics.Sample{{Name: "/memory/classes/heap/objects:bytes"}}
	metrics.Read(samples)
	unmarkedRetained := desktopRetainedBytes()
	runtime.KeepAlive(heapOnly)
	if samples[0].Value.Uint64() < retainedAllocation || unmarkedRetained >= retainedAllocation {
		t.Fatalf("unmarked objects affected the retained estimate: objects=%d retained=%d",
			samples[0].Value.Uint64(), unmarkedRetained)
	}

	SetDesktopVPNMemoryLimit()
	runtime.GC()
	refreshDesktopMemoryLimit(at)
	runtime.KeepAlive(heapOnly)
	grown := debug.SetMemoryLimit(-1)
	if grown <= desktopVPNMemoryLimitBytes || grown > desktopVPNMaxMemory {
		t.Fatalf("retained heap did not grow the Go limit: %d", grown)
	}
	SetDesktopVPNMemoryLimit()
	if result := GetRuntimeMemoryPolicy(); result != fmt.Sprintf("gogc=100 gomemlimit_bytes=%d", grown) {
		t.Fatalf("reapplying desktop policy lost adaptive state: %s", result)
	}

	runtime.GC()
	refreshDesktopMemoryLimit(at.Add(time.Second))
	if current := debug.SetMemoryLimit(-1); current != grown {
		t.Fatalf("immediate repeat changed limit: %d", current)
	}
	for elapsed := 2 * time.Second; elapsed <= 6*time.Minute; elapsed += 2 * time.Second {
		refreshDesktopMemoryLimit(at.Add(elapsed))
	}
	if current := debug.SetMemoryLimit(-1); current != desktopVPNMemoryLimitBytes {
		t.Fatalf("limit did not return to base with a reclaimed heap: %d", current)
	}

	// Another policy owner can still apply the mobile limits independently.
	const mobileBudget = 30 * desktopMiB
	debug.SetGCPercent(10)
	debug.SetMemoryLimit(mobileBudget)
	refreshDesktopMemoryLimit(at.Add(7 * time.Minute))
	if result := GetRuntimeMemoryPolicy(); result != "gogc=10 gomemlimit_bytes=31457280" {
		t.Fatalf("desktop refresh overrode independent runtime policy: %s", result)
	}
}
