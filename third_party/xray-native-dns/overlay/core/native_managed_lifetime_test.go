package core

import (
	"context"
	"sync/atomic"
	"testing"

	"github.com/xtls/xray-core/app/geodata"
	"github.com/xtls/xray-core/common/serial"
	"github.com/xtls/xray-core/transport/internet"
)

// Track the child registered by xruntime.NewInstance on its caller.
type nativeServiceParent struct {
	context.Context
	done   chan struct{}
	active atomic.Int32
}

func (p *nativeServiceParent) Done() <-chan struct{} { return p.done }
func (p *nativeServiceParent) AfterFunc(func()) func() bool {
	p.active.Add(1)
	return func() bool { p.active.Add(-1); return true }
}

func TestAcceptanceManagedCoreCloseAndFailedConstruction(t *testing.T) {
	parent := &nativeServiceParent{Context: context.Background(), done: make(chan struct{})}
	open := func() (*Instance, *internet.NativeServiceLifetime) {
		s, err := NewWithContext(parent, &Config{})
		if err != nil {
			t.Fatal(err)
		}
		t.Cleanup(func() { _ = s.Close() })
		owner, ok := internet.NativeServiceLifetimeFromContext(s.Ctx)
		if !ok {
			t.Fatal("missing instance service lifetime")
		}
		return s, owner
	}
	first, firstOwner := open()
	second, secondOwner := open()
	if err := first.Close(); err != nil {
		t.Fatal(err)
	}
	select {
	case <-firstOwner.Done():
	default:
		t.Fatal("Core.Close did not cancel its service lifetime")
	}
	select {
	case <-secondOwner.Done():
		t.Fatal("another Core was cancelled")
	default:
	}
	if parent.Err() != nil || first.Ctx.Err() == nil || second.Ctx.Err() != nil {
		t.Fatal("Core.Close did not isolate the instance cancellation")
	}
	if err := second.Close(); err != nil || parent.active.Load() != 0 {
		t.Fatal("Core retained its parent subscription", err)
	}
	bad := &Config{App: []*serial.TypedMessage{serial.ToTypedMessage(&geodata.Config{Cron: "invalid-schedule"})}}
	if failed, err := NewWithContext(parent, bad); err == nil || failed != nil {
		t.Fatal("invalid construction succeeded")
	}
	if parent.active.Load() != 0 || parent.Err() != nil {
		t.Fatal("failed construction retained its lifetime or cancelled its caller")
	}
}
