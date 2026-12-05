package XRay

import (
	"fmt"
	"runtime/debug"
	"runtime/metrics"
)

const desktopVPNMemoryLimitBytes = 192 * 1024 * 1024

// SetDesktopVPNMemoryLimit gives desktop routing tables and active flows
// room to grow between collections. SetMemoryLimit is the mobile policy.
func SetDesktopVPNMemoryLimit() {
	debug.SetGCPercent(100)
	debug.SetMemoryLimit(desktopVPNMemoryLimitBytes)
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
