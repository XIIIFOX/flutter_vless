package inbound

import (
	"context"
	"reflect"
	"sync"

	"github.com/xtls/xray-core/common"

	"github.com/xtls/xray-core/app/routing"
	"github.com/xtls/xray-core/common/net"
	"github.com/xtls/xray-core/common/session"
	"github.com/xtls/xray-core/core/configpb"
	"github.com/xtls/xray-core/proxy"

	"github.com/xtls/xray-core/transport/internet/stat"
)

// Called after the real AlwaysOn constructor and before handler publication.
// Only the exact compiled private key is selected; caller/API handlers retain
// their original proxy, workers, interfaces, routing and lifetime behavior.
func bindNativeRoutingInput(ctx context.Context, config *configpb.InboundHandlerConfig, h *AlwaysOnInboundHandler) error {
	owner, present := routing.NativeRoutingOwnerFromContext(ctx)
	if !present {
		return nil
	}
	if owner == nil || h == nil {
		return routing.ErrNativeRoutingScope
	}
	instance := routing.NativeRoutingInstance(ctx)
	input, err := owner.BindInput(ctx, instance, config, h)
	if err != nil || input == nil {
		return err
	}
	user, ok := nativeRoutingTCPControl(h, instance)
	if !ok {
		_ = input.Close()
		return routing.ErrNativeRoutingPolicy
	}
	if err := input.ValidateAuthUser(user); err != nil {
		_ = input.Close()
		return err
	}
	h.Proxy = &nativeRoutingInboundProxy{Inbound: h.Proxy, input: input, handler: h}
	return nil
}

// The concrete SOCKS type depends on the runtime. Check the actual message
// returned by CreateProxy using its type-specific validator.
func nativeRoutingTCPControl(h *AlwaysOnInboundHandler, instance any) (string, bool) {
	s, ok := h.proxyConfig.(interface{ NativeRoutingUser() (string, bool) })
	if !ok || h.Proxy == nil || h.Ctx == nil || routing.NativeRoutingInstance(h.Ctx) != instance {
		return "", false
	}
	r := h.receiverConfig
	if r == nil || r.Listen == nil || r.PortList == nil || len(r.PortList.Range) != 1 || r.ReceiveOriginalDestination || len(h.workers) != 1 {
		return "", false
	}
	address := r.Listen.AsAddress()
	if address == nil || !address.Family().IsIP() || !address.IP().IsLoopback() {
		return "", false
	}
	port := r.PortList.Range[0]
	if port == nil || port.From == 0 || port.From > 65535 || port.From != port.To {
		return "", false
	}
	if stream := r.StreamSettings; stream != nil && (stream.SecurityType != "" || len(stream.SecuritySettings) != 0 ||
		(stream.ProtocolName != "" && stream.ProtocolName != "raw")) {
		return "", false
	}
	networks := h.Proxy.Network()
	if len(networks) != 1 || networks[0] != net.Network_TCP {
		return "", false
	}
	w := h.workers[0]
	if w == nil || w.handler != h || w.gateway.Network != net.Network_TCP ||
		w.gateway.Address == nil || !w.gateway.Address.Family().IsIP() ||
		!w.gateway.Address.IP().Equal(address.IP()) || w.gateway.Port.Value() != uint16(port.From) {
		return "", false
	}
	return s.NativeRoutingUser()
}

type nativeRoutingInboundProxy struct {
	proxy.Inbound
	input   *routing.NativeRoutingInput
	handler *AlwaysOnInboundHandler
	once    sync.Once
	err     error
}

func (p *nativeRoutingInboundProxy) Process(ctx context.Context, network net.Network, conn stat.Connection, dispatcher routing.Dispatcher) error {
	inbound := session.InboundFromContext(ctx)
	// Never replace the connection or lend a capsule to borrowed metadata.
	// tcpWorker's stats wrapper is already installed in both positions here.
	if inbound == nil || network != net.Network_TCP || conn == nil || reflect.ValueOf(conn).Kind() != reflect.Pointer ||
		reflect.ValueOf(conn).IsNil() || inbound.Conn != conn {
		return routing.ErrNativeRoutingScope
	}
	bound, release, err := p.input.Begin(ctx, routing.NativeRoutingInstance(ctx), p.handler, routing.NativeRoutingMetadata{Conn: conn, Tag: inbound.Tag})
	if err != nil {
		return err
	}
	closed := make(chan struct{})
	stop := context.AfterFunc(bound, func() { defer close(closed); _ = conn.Close() })
	defer func() {
		if !stop() {
			<-closed
		}
		release()
	}()
	if err := bound.Err(); err != nil {
		return err
	}
	// Authentication and Name/User population remain the real SOCKS server's
	// work. The policy grants nothing until the later routedDispatch hook.
	return p.Inbound.Process(bound, network, conn, dispatcher)
}

func (p *nativeRoutingInboundProxy) Close() error {
	p.once.Do(func() {
		_ = p.input.Close()
		p.err = common.Close(p.Inbound)
	})
	return p.err
}
func (h *AlwaysOnInboundHandler) NativeRoutingTag() string { return h.Tag }
