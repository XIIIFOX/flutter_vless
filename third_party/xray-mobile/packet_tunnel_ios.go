//go:build ios && flutter_vless_ios_udp

package XRay

import (
	"runtime"

	"github.com/xtls/xray-core/proxy/socks"
)

// EnablePacketTunnelUDPV1 is called only by the iOS packet tunnel before
// starting Xray. App-side proxy and preflight processes retain Go defaults.
func EnablePacketTunnelUDPV1() {
	runtime.GOMAXPROCS(1)
	socks.EnablePacketTunnelUDPV1()
}
