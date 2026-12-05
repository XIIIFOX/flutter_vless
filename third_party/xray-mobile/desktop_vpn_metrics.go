//go:build macos || (darwin && !ios)

package XRay

import (
	"encoding/json"
	"runtime/metrics"
)

type desktopVPNRuntimeMetrics struct {
	GOMAXPROCS                uint64  `json:"gomaxprocs"`
	Goroutines                uint64  `json:"goroutines"`
	GOGC                      uint64  `json:"gogc"`
	MemoryLimitBytes          uint64  `json:"memory_limit_bytes"`
	RuntimeMemoryBytes        uint64  `json:"runtime_memory_bytes"`
	HeapLiveBytes             uint64  `json:"heap_live_bytes"`
	HeapGoalBytes             uint64  `json:"heap_goal_bytes"`
	HeapAllocatedTotalBytes   uint64  `json:"heap_allocated_total_bytes"`
	HeapScannableBytes        uint64  `json:"heap_scannable_bytes"`
	StackScannableBytes       uint64  `json:"stack_scannable_bytes"`
	GCCycles                  uint64  `json:"gc_cycles"`
	GCLimiterLastEnabledCycle uint64  `json:"gc_limiter_last_enabled_cycle"`
	GCCPUSeconds              float64 `json:"gc_cpu_seconds"`
	GCMarkAssistCPUSeconds    float64 `json:"gc_mark_assist_cpu_seconds"`
	GCMarkDedicatedCPUSeconds float64 `json:"gc_mark_dedicated_cpu_seconds"`
	GCMarkIdleCPUSeconds      float64 `json:"gc_mark_idle_cpu_seconds"`
	GoCPUTotalSeconds         float64 `json:"go_cpu_total_seconds"`
	GoCPUIdleSeconds          float64 `json:"go_cpu_idle_seconds"`
}

// GetDesktopVPNRuntimeMetrics returns numeric Go runtime diagnostics as JSON.
// CPU estimates are comparable only with other Go CPU classes. The heap-live
// gauge is from the last collection and the allocation and CPU totals are
// cumulative for this process. This call does not trigger a collection.
func GetDesktopVPNRuntimeMetrics() string {
	const (
		procs = iota
		goroutines
		gogc
		memoryLimit
		memoryTotal
		heapReleased
		heapLive
		heapGoal
		heapAllocated
		heapScannable
		stackScannable
		gcCycles
		gcLimiterLastEnabled
		gcCPU
		gcMarkAssistCPU
		gcMarkDedicatedCPU
		gcMarkIdleCPU
		goCPUTotal
		goCPUIdle
	)
	samples := [...]metrics.Sample{
		procs:                {Name: "/sched/gomaxprocs:threads"},
		goroutines:           {Name: "/sched/goroutines:goroutines"},
		gogc:                 {Name: "/gc/gogc:percent"},
		memoryLimit:          {Name: "/gc/gomemlimit:bytes"},
		memoryTotal:          {Name: "/memory/classes/total:bytes"},
		heapReleased:         {Name: "/memory/classes/heap/released:bytes"},
		heapLive:             {Name: "/gc/heap/live:bytes"},
		heapGoal:             {Name: "/gc/heap/goal:bytes"},
		heapAllocated:        {Name: "/gc/heap/allocs:bytes"},
		heapScannable:        {Name: "/gc/scan/heap:bytes"},
		stackScannable:       {Name: "/gc/scan/stack:bytes"},
		gcCycles:             {Name: "/gc/cycles/total:gc-cycles"},
		gcLimiterLastEnabled: {Name: "/gc/limiter/last-enabled:gc-cycle"},
		gcCPU:                {Name: "/cpu/classes/gc/total:cpu-seconds"},
		gcMarkAssistCPU:      {Name: "/cpu/classes/gc/mark/assist:cpu-seconds"},
		gcMarkDedicatedCPU:   {Name: "/cpu/classes/gc/mark/dedicated:cpu-seconds"},
		gcMarkIdleCPU:        {Name: "/cpu/classes/gc/mark/idle:cpu-seconds"},
		goCPUTotal:           {Name: "/cpu/classes/total:cpu-seconds"},
		goCPUIdle:            {Name: "/cpu/classes/idle:cpu-seconds"},
	}
	metrics.Read(samples[:])
	snapshot := desktopVPNRuntimeMetrics{
		GOMAXPROCS:                samples[procs].Value.Uint64(),
		Goroutines:                samples[goroutines].Value.Uint64(),
		GOGC:                      samples[gogc].Value.Uint64(),
		MemoryLimitBytes:          samples[memoryLimit].Value.Uint64(),
		RuntimeMemoryBytes:        samples[memoryTotal].Value.Uint64() - samples[heapReleased].Value.Uint64(),
		HeapLiveBytes:             samples[heapLive].Value.Uint64(),
		HeapGoalBytes:             samples[heapGoal].Value.Uint64(),
		HeapAllocatedTotalBytes:   samples[heapAllocated].Value.Uint64(),
		HeapScannableBytes:        samples[heapScannable].Value.Uint64(),
		StackScannableBytes:       samples[stackScannable].Value.Uint64(),
		GCCycles:                  samples[gcCycles].Value.Uint64(),
		GCLimiterLastEnabledCycle: samples[gcLimiterLastEnabled].Value.Uint64(),
		GCCPUSeconds:              samples[gcCPU].Value.Float64(),
		GCMarkAssistCPUSeconds:    samples[gcMarkAssistCPU].Value.Float64(),
		GCMarkDedicatedCPUSeconds: samples[gcMarkDedicatedCPU].Value.Float64(),
		GCMarkIdleCPUSeconds:      samples[gcMarkIdleCPU].Value.Float64(),
		GoCPUTotalSeconds:         samples[goCPUTotal].Value.Float64(),
		GoCPUIdleSeconds:          samples[goCPUIdle].Value.Float64(),
	}
	encoded, err := json.Marshal(snapshot)
	if err != nil {
		return ""
	}
	return string(encoded)
}
