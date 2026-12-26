package xdrive_test

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/xtls/xray-core/app/dispatcher"
	apppolicy "github.com/xtls/xray-core/app/policy"
	"github.com/xtls/xray-core/app/proxyman"
	_ "github.com/xtls/xray-core/app/proxyman/inbound"
	_ "github.com/xtls/xray-core/app/proxyman/outbound"
	xnet "github.com/xtls/xray-core/common/net"
	"github.com/xtls/xray-core/common/protocol"
	"github.com/xtls/xray-core/common/serial"
	"github.com/xtls/xray-core/core"
	"github.com/xtls/xray-core/proxy/socks"
	"github.com/xtls/xray-core/transport/internet"
	"github.com/xtls/xray-core/transport/internet/stat"
	"github.com/xtls/xray-core/transport/internet/xdrive"
)

const nativeIdleProbeProtocol = "native-xdrive-idle-observer"

type nativeIdleProbeKey struct{}
type nativeIdleProbe struct {
	connection chan *xdrive.Conn
	read       chan struct{}
	readOnce   sync.Once
}

// The alias observes the actual production transport return and first read. It
// neither substitutes storage nor changes context, Close, bytes or deadlines.
type nativeIdleObservedConn struct {
	*xdrive.Conn
	probe *nativeIdleProbe
}

func (c *nativeIdleObservedConn) Read(b []byte) (int, error) {
	c.probe.readOnce.Do(func() { close(c.probe.read) })
	return c.Conn.Read(b)
}

// Core imports xdrive as of 26.12.22. Only the test table entry is
// replaced. Use the same dialer and the real stream and connection objects.
func registerNativeIdleObservation(t *testing.T) {
	t.Helper()
	if _, exists := core.Transports[nativeIdleProbeProtocol]; exists {
		t.Fatal("duplicate observation transport")
	}
	observer := core.Transports["xdrive"]
	observer.NewDialer = internet.DialerFromFunc(func(ctx context.Context, dest xnet.Destination, stream *internet.MemoryStreamConfig) (stat.Connection, error) {
		probe, ok := ctx.Value(nativeIdleProbeKey{}).(*nativeIdleProbe)
		if !ok || core.FromContext(ctx) == nil {
			return nil, errors.New("idle observation requires actual Core dispatch")
		}
		raw, err := xdrive.Dial(ctx, dest, stream)
		if err != nil {
			return nil, err
		}
		conn, ok := raw.(*xdrive.Conn)
		if !ok {
			_ = raw.Close()
			return nil, errors.New("unexpected production XDRIVE connection type")
		}
		probe.connection <- conn
		return &nativeIdleObservedConn{Conn: conn, probe: probe}, nil
	})
	core.Transports[nativeIdleProbeProtocol] = observer
	t.Cleanup(func() { delete(core.Transports, nativeIdleProbeProtocol) })
}

// This diagnostic deliberately uses actual Core.NewWithContext/Start/Dial and
// the ordinary proxyman + SOCKS Process/Close path. It must not infer a Core bug
// from a standalone context or a fabricated feature's Close implementation.
func TestAcceptanceXdriveActualCoreCloseDrainsIdleWorker(t *testing.T) {
	if !strings.EqualFold(os.Getenv("CI"), "true") || !strings.EqualFold(os.Getenv("GITHUB_ACTIONS"), "true") {
		t.Fatal("idle transport diagnostic is remote Actions only")
	}
	registerNativeIdleObservation(t)
	listed := make(chan struct{})
	var listOnce sync.Once
	service := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if !strings.HasPrefix(r.Header.Get("Authorization"), "AWS4-HMAC-SHA256 Credential=synthetic-access/") {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		if r.URL.Query().Get("list-type") == "2" {
			_, _ = io.WriteString(w, "<ListBucketResult/>")
			listOnce.Do(func() { close(listed) })
			return
		}
		if r.Method == http.MethodPut {
			_, _ = io.Copy(io.Discard, r.Body)
			w.WriteHeader(http.StatusOK)
			return
		}
		if r.Method == http.MethodDelete {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		w.WriteHeader(http.StatusNotFound)
	}))
	probe := &nativeIdleProbe{connection: make(chan *xdrive.Conn, 1), read: make(chan struct{})}
	parent, forceCancel := context.WithCancel(context.WithValue(context.Background(), nativeIdleProbeKey{}, probe))
	cloud := &xdrive.Config{Service: "s3", RemoteFolder: "idle-proof", Secrets: []string{"synthetic-access", "synthetic-secret"},
		S3:             &xdrive.S3Config{Endpoint: service.URL, Bucket: "synthetic-bucket", PathStyle: true},
		PollIntervalMs: 3_600_000, MaxPollIntervalMs: 3_600_000, EagerWindowMs: 1}
	configuration := &core.Config{
		App: []*serial.TypedMessage{
			serial.ToTypedMessage(&dispatcher.Config{}),
			serial.ToTypedMessage(&proxyman.InboundConfig{}),
			serial.ToTypedMessage(&proxyman.OutboundConfig{}),
			serial.ToTypedMessage(&apppolicy.Config{Level: map[uint32]*apppolicy.Policy{0: {Timeout: &apppolicy.Policy_Timeout{Handshake: &apppolicy.Second{Value: 3600}}}}}),
		},
		Outbound: []*core.OutboundHandlerConfig{{Tag: "idle-cloud",
			SenderSettings: serial.ToTypedMessage(&proxyman.SenderConfig{StreamSettings: &internet.StreamConfig{
				ProtocolName:      nativeIdleProbeProtocol,
				TransportSettings: []*internet.TransportConfig{{ProtocolName: nativeIdleProbeProtocol, Settings: serial.ToTypedMessage(cloud)}},
			}}),
			ProxySettings: serial.ToTypedMessage(&socks.ClientConfig{Server: &protocol.ServerEndpoint{Address: xnet.NewIPOrDomain(xnet.LocalHostIP), Port: 9}}),
		}},
	}
	var instance *core.Instance
	var caller xnet.Conn
	var cloudConn *xdrive.Conn
	t.Cleanup(func() {
		forceCancel()
		if caller != nil {
			_ = caller.Close()
		}
		if cloudConn != nil {
			_ = cloudConn.Close()
		}
		if instance != nil {
			_ = instance.Close()
		}
		service.CloseClientConnections()
		service.Close()
	})
	var err error
	instance, err = core.NewWithContext(parent, configuration)
	if err != nil {
		t.Fatal(err)
	}
	coreContext := instance.Ctx
	owner, ok := internet.NativeServiceLifetimeFromContext(coreContext)
	if !ok || core.FromContext(coreContext) != instance {
		t.Fatal("actual Core factory did not supply its managed context")
	}
	if err := instance.Start(); err != nil {
		t.Fatal(err)
	}
	caller, err = core.Dial(coreContext, instance, xnet.TCPDestination(xnet.IPAddress(xnet.IP{192, 0, 2, 99}), 80))
	if err != nil {
		t.Fatal(err)
	}
	select {
	case cloudConn = <-probe.connection:
	case <-time.After(3 * time.Second):
		t.Fatal("actual outbound feature did not create an XDRIVE connection")
	}
	for _, ready := range []<-chan struct{}{probe.read, listed} {
		select {
		case <-ready:
		case <-time.After(3 * time.Second):
			t.Fatal("actual SOCKS handshake/read or initial cloud poll did not start")
		}
	}
	wake, chunks, ok := xdrive.NativeIdleWALChannels(cloudConn)
	if !ok {
		t.Fatal("S3 fixture did not select actual WAL reader")
	}
	// The SOCKS handshake has already written its greeting (which calls Wake)
	// and is waiting for Read. Once that existing wake is consumed, the empty
	// poll has returned and the reader is in its one-hour idle wait. Do not
	// enqueue another wake into the nested minimum-poll timer.
	deadline := time.Now().Add(2 * time.Second)
	for len(wake) != 0 {
		if time.Now().After(deadline) {
			t.Fatal("WAL worker did not consume idle synchronization wake")
		}
		runtime.Gosched()
	}
	select {
	case <-chunks:
		t.Fatal("WAL reader stopped before the actual Core.Close observation")
	default:
	}
	if err := instance.Close(); err != nil {
		t.Fatal(err)
	}
	if parent.Err() != nil || coreContext.Err() == nil {
		t.Fatal("Core.Close must cancel its instance and preserve the caller")
	}
	select {
	case <-owner.Done():
	default:
		t.Fatal("actual Core.Close did not close its cloud service owner")
	}
	select {
	case _, open := <-chunks:
		if open {
			t.Fatal("unexpected cloud payload in idle fixture")
		}
	case <-time.After(time.Second):
		t.Fatal("idle WAL worker survived actual Core.Close; caller preserved, instance cancelled")
	}
	t.Log("actual Core/dispatcher/SOCKS/XDRIVE idle reader drained; caller preserved; own cleanup follows")
}
