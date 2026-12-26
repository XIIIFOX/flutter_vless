package dispatcher_test

import (
	"context"
	"errors"
	"github.com/xtls/xray-core/app/routing"
	"github.com/xtls/xray-core/common/buf"
	"github.com/xtls/xray-core/common/net"
	"github.com/xtls/xray-core/common/pipe"
	"github.com/xtls/xray-core/common/session"
	"github.com/xtls/xray-core/core"
	"github.com/xtls/xray-core/proxy/vless/multiplex"
	"sync/atomic"
	"testing"
	"time"
)

type nativeMuxHandler struct{}

func (*nativeMuxHandler) NativeRoutingTag() string { return "managed" }

func TestNativeVPNRoutingMuxSessionRelease(t *testing.T) {
	// The real multiplex worker reuses a single in-memory carrier. No Core,
	// external transport, VPN or socket is started.
	key := &core.InboundHandlerConfig{Tag: "managed"}
	owner, err := routing.NewNativeRoutingOwner(routing.NativeRoutingPolicy{Key: key, ManagedTag: "managed", AuthUser: "private"})
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = owner.Close() })
	seed := routing.ContextWithNativeRoutingOwner(context.Background(), owner)
	instance, handler := new(core.Instance), new(nativeMuxHandler)
	input, err := owner.BindInput(seed, instance, key, handler)
	if err != nil {
		t.Fatal(err)
	}
	if err = owner.Seal(instance); err != nil {
		t.Fatal(err)
	}
	meta := routing.NativeRoutingMetadata{Conn: new(struct{ n int }), Tag: "managed", User: "private"}
	control, end, err := input.Begin(seed, instance, handler, meta)
	if err != nil {
		t.Fatal(err)
	}
	defer end()
	route := func() (context.Context, func()) {
		ctx, release, err := owner.BeginRoute(control, instance, meta)
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(release)
		ctx = session.ContextWithOutbounds(ctx, []*session.Outbound{{Target: net.TCPDestination(net.LocalHostIP, 80)}})
		return ctx, release
	}
	ctx, release := route()
	want := errors.New("admission rejected")
	err = multiplex.Dispatch(ctx, &buf.Link{}, func(context.Context, *multiplex.Session) error { return want })
	release()
	if err != want || ctx.Err() == nil {
		t.Fatal("failed admission kept its grant or masked its error")
	}

	carrier, cancel := context.WithCancel(t.Context())
	defer cancel()
	var opens atomic.Int32
	pool := multiplex.NewPool(carrier, multiplex.ClientStrategy{MaxInnerConns: 4, MaxReuseTimes: 4}, func(ctx context.Context) (context.Context, *buf.Link, error) {
		opens.Add(1)
		reader, writer := pipe.New()
		t.Cleanup(func() { _ = writer.Close() })
		return ctx, &buf.Link{Reader: reader, Writer: buf.Discard}, nil
	})
	type child struct {
		ctx     context.Context
		session *multiplex.Session
		done    chan error
	}
	start := func() child {
		t.Helper()
		ctx, release := route()
		reader, writer := pipe.New()
		t.Cleanup(func() { _ = writer.Close() })
		admitted := make(chan *multiplex.Session, 1)
		done := make(chan error, 1)
		go func() {
			done <- multiplex.Dispatch(ctx, &buf.Link{Reader: reader, Writer: buf.Discard}, func(ctx context.Context, s *multiplex.Session) error {
				if err := pool.Admit(ctx, s); err != nil {
					return err
				}
				admitted <- s
				return nil
			})
		}()
		select {
		case s := <-admitted:
			release()
			if _, granted, err := owner.Decision(ctx, instance, meta); err != nil || !granted || ctx.Err() != nil {
				t.Fatal("multiplex lost grant after dispatch return")
			}
			return child{ctx, s, done}
		case err := <-done:
			t.Fatal("unexpected admission failure", err)
		case <-time.After(2 * time.Second):
			t.Fatal("admission deadline")
		}
		return child{}
	}
	joined := func(c child) {
		t.Helper()
		select {
		case err := <-c.done:
			if err != nil {
				t.Fatal(err)
			}
		case <-time.After(2 * time.Second):
			t.Fatal("multiplex did not release its session")
		}
		if _, _, err := owner.Decision(c.ctx, instance, meta); err == nil || c.ctx.Err() == nil {
			t.Fatal("closed route retained authority")
		}
	}
	first, second := start(), start()
	if opens.Load() != 1 {
		t.Fatal("sibling streams did not reuse one carrier")
	}
	_ = first.session.Close()
	_ = first.session.Close()
	joined(first)
	if second.ctx.Err() != nil {
		t.Fatal("closing one session revoked a sibling")
	}
	_ = owner.Close()
	joined(second)
}
