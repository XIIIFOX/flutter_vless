package observatory

import (
	"context"
	"net"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	xnet "github.com/xtls/xray-core/common/net"
	"github.com/xtls/xray-core/features/routing"
	"github.com/xtls/xray-core/transport/internet/tagged"
)

func TestNativeObservatoryProbeClosesConnectionAfterResponse(t *testing.T) {
	const probes = 4
	closed := make(chan struct{}, probes)
	server := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusNoContent)
	}))
	server.Config.ConnState = func(_ net.Conn, state http.ConnState) {
		if state == http.StateClosed {
			closed <- struct{}{}
		}
	}
	server.Start()
	defer server.Close()

	originalDialer := tagged.Dialer
	defer func() { tagged.Dialer = originalDialer }()
	tagged.Dialer = func(ctx context.Context, _ routing.Dispatcher, _ xnet.Destination, _ string) (net.Conn, error) {
		return (&net.Dialer{}).DialContext(ctx, "tcp", server.Listener.Addr().String())
	}

	observer := Observer{ctx: context.Background(), config: &Config{ProbeUrl: server.URL}}
	for index := 0; index < probes; index++ {
		if result := observer.probe("loopback"); !result.Alive {
			t.Fatalf("probe %d failed: %s", index, result.LastErrorReason)
		}
		select {
		case <-closed:
		case <-time.After(2 * time.Second):
			t.Fatalf("probe %d left its HTTP connection open after a successful 204 response", index)
		}
	}
}
