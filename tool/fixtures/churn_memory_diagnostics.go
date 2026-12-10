// Diagnostic-only gomobile overlay for the hosted short TCP connection probe.
// Copy into the matching XRay wrapper for the instrumented build only.
package XRay

import (
	"encoding/json"
	"runtime"
	"runtime/debug"
	"runtime/metrics"
)

// GetChurnRuntimeMetrics samples Go's memory classes without collecting garbage.
func GetChurnRuntimeMetrics() string {
	names := [...]string{
		"/memory/classes/heap/objects:bytes",
		"/memory/classes/heap/free:bytes",
		"/memory/classes/heap/unused:bytes",
		"/memory/classes/heap/released:bytes",
		"/memory/classes/heap/stacks:bytes",
		"/memory/classes/total:bytes",
		"/gc/heap/frees:bytes",
		"/gc/heap/objects:objects",
	}
	samples := make([]metrics.Sample, len(names))
	for i, name := range names {
		samples[i].Name = name
	}
	metrics.Read(samples)
	values := make(map[string]uint64, len(samples))
	for _, sample := range samples {
		if sample.Value.Kind() != metrics.KindUint64 {
			return ""
		}
		values[sample.Name] = sample.Value.Uint64()
	}
	data, err := json.Marshal(values)
	if err != nil {
		return ""
	}
	return string(data)
}

// RunChurnMemoryDiagnostic is called only after all unforced samples are complete.
func RunChurnMemoryDiagnostic(action string) string {
	switch action {
	case "gc":
		runtime.GC()
	case "return_pages":
		debug.FreeOSMemory()
	default:
		return ""
	}
	return action
}
