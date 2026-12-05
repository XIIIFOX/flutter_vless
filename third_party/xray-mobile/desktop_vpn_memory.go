//go:build macos || (darwin && !ios)

package XRay

import (
	"fmt"
	"runtime/debug"
	"runtime/metrics"
	"sync"
	"time"
)

const desktopVPNMemoryLimitBytes = 192 * 1024 * 1024
const desktopVPNAdaptiveMemory = true

const (
	desktopMiB                  = 1 << 20
	desktopVPNMaxMemory         = 384 * desktopMiB
	desktopVPNMemoryStep        = 32 * desktopMiB
	desktopVPNRefreshInterval   = 1500 * time.Millisecond
	desktopVPNMaximumSampleGap  = 10 * time.Second
	desktopVPNMemoryShrinkDelay = 30 * time.Second
)

var desktopMemory struct {
	sync.Mutex
	policy desktopMemoryPolicy
}

type desktopMemoryPolicy struct {
	limit         int64
	lastRefresh   time.Time
	belowTargetAt time.Time
}

// SetDesktopVPNMemoryLimit installs the desktop policy. A core restart in the
// same process can reuse an already adapted limit. SetMemoryLimit is the mobile
// policy and can change the runtime independently.
func SetDesktopVPNMemoryLimit() {
	desktopMemory.Lock()
	defer desktopMemory.Unlock()
	debug.SetGCPercent(100)
	if desktopMemory.policy.limit == 0 || debug.SetMemoryLimit(-1) != desktopMemory.policy.limit {
		desktopMemory.policy = desktopMemoryPolicy{limit: desktopVPNMemoryLimitBytes}
		debug.SetMemoryLimit(desktopVPNMemoryLimitBytes)
	}
}

// RefreshDesktopMemoryLimit samples the heap at existing host polling points.
// The runtime does not run an additional timer for this policy.
func RefreshDesktopMemoryLimit() {
	refreshDesktopMemoryLimit(time.Now())
}

func refreshDesktopMemoryLimit(now time.Time) {
	if !desktopVPNAdaptiveMemory {
		return
	}
	desktopMemory.Lock()
	defer desktopMemory.Unlock()

	policy := &desktopMemory.policy
	if policy.limit == 0 || debug.SetMemoryLimit(-1) != policy.limit ||
		(!policy.lastRefresh.IsZero() && now.Sub(policy.lastRefresh) < desktopVPNRefreshInterval) {
		return
	}
	if now.Sub(policy.lastRefresh) > desktopVPNMaximumSampleGap {
		policy.belowTargetAt = time.Time{}
	}
	policy.lastRefresh = now
	if next := policy.nextLimit(now, desktopRetainedBytes()); next != policy.limit {
		debug.SetMemoryLimit(next)
		policy.limit = next
	}
}

// desktopRetainedBytes counts heap reachable at the last GC and separate
// runtime storage. Allocated heap objects that have not yet been collected,
// idle pages, fragmentation and free runtime metadata do not drive growth.
func desktopRetainedBytes() uint64 {
	samples := [...]metrics.Sample{
		{Name: "/gc/heap/live:bytes"},
		{Name: "/memory/classes/heap/stacks:bytes"},
		{Name: "/memory/classes/os-stacks:bytes"},
		{Name: "/memory/classes/metadata/mcache/inuse:bytes"},
		{Name: "/memory/classes/metadata/mspan/inuse:bytes"},
		{Name: "/memory/classes/metadata/other:bytes"},
		{Name: "/memory/classes/profiling/buckets:bytes"},
		{Name: "/memory/classes/other:bytes"},
	}
	metrics.Read(samples[:])
	var retained uint64
	for _, sample := range samples {
		bytes := sample.Value.Uint64()
		if bytes >= desktopVPNMaxMemory-retained {
			return desktopVPNMaxMemory
		}
		retained += bytes
	}
	return retained
}

func desktopMemoryTarget(retained uint64) int64 {
	if retained >= desktopVPNMaxMemory {
		return desktopVPNMaxMemory
	}
	withHeadroom := int64(retained) + max(desktopVPNMemoryStep, int64(retained)/4)
	rounded := (withHeadroom + desktopVPNMemoryStep - 1) / desktopVPNMemoryStep * desktopVPNMemoryStep
	return min(desktopVPNMaxMemory, max(desktopVPNMemoryLimitBytes, rounded))
}

func (policy *desktopMemoryPolicy) nextLimit(now time.Time, retained uint64) int64 {
	target := desktopMemoryTarget(retained)
	switch {
	case target >= policy.limit:
		policy.belowTargetAt = time.Time{}
		return target
	case policy.belowTargetAt.IsZero():
		policy.belowTargetAt = now
	case now.Sub(policy.belowTargetAt) >= desktopVPNMemoryShrinkDelay:
		policy.belowTargetAt = now
		return max(target, policy.limit-desktopVPNMemoryStep)
	}
	return policy.limit
}

// GetRuntimeMemoryPolicy reads the effective Go runtime values for diagnostics.
func GetRuntimeMemoryPolicy() string {
	samples := []metrics.Sample{
		{Name: "/gc/gogc:percent"},
		{Name: "/gc/gomemlimit:bytes"},
	}
	metrics.Read(samples)
	return fmt.Sprintf("gogc=%d gomemlimit_bytes=%d", samples[0].Value.Uint64(), samples[1].Value.Uint64())
}
