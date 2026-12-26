package dispatcher_test

import (
	"context"
	"errors"
	"os"
	"runtime"
	"strings"
	"sync/atomic"
	"testing"

	"github.com/xtls/xray-core/app/commander"
	"github.com/xtls/xray-core/app/dispatcher"
	"github.com/xtls/xray-core/app/proxyman"
	"github.com/xtls/xray-core/app/routing"
	xnet "github.com/xtls/xray-core/common/net"
	"github.com/xtls/xray-core/common/serial"
	"github.com/xtls/xray-core/core"
	"github.com/xtls/xray-core/proxy/socks"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/wrapperspb"
)

type nativeConstructorStateKey struct{}

type nativeConstructorState struct {
	key                *core.InboundHandlerConfig
	owner              *routing.NativeRoutingOwner
	feature            *nativeConstructorFeature
	failure            error
	cleanupFailure     error
	closed             atomic.Int32
	started            atomic.Int32
	revokedBeforeClose bool
}

type nativeConstructorFeature struct {
	ctx   context.Context
	state *nativeConstructorState
}

func (*nativeConstructorFeature) Type() interface{} { return (*nativeConstructorFeature)(nil) }
func (f *nativeConstructorFeature) Start() error {
	f.state.started.Add(1)
	return errors.New("constructor fixture must not start")
}
func (f *nativeConstructorFeature) Close() error {
	f.state.closed.Add(1)
	if f.state.owner != nil {
		// Before revocation this exact key/actual instance would bind. Checking
		// here makes owner-before-Core cleanup ordering observable.
		input, err := f.state.owner.BindInput(context.WithoutCancel(f.ctx), core.FromContext(f.ctx), f.state.key, new(nativeConstructorHandler))
		f.state.revokedBeforeClose = errors.Is(err, routing.ErrNativeRoutingState)
		if input != nil {
			_ = input.Close()
		}
	}
	return f.state.cleanupFailure
}

type nativeConstructorHandler struct{}

func (*nativeConstructorHandler) NativeRoutingTag() string { return "managed-constructor" }

// Temporary, package-local command factory. The pinned runtime now decodes
// app types statically and exposes command factories for custom components.
func registerNativeConstructorFixture(t *testing.T) {
	t.Helper()
	name := serial.GetMessageType((*wrapperspb.StringValue)(nil))
	if _, exists := core.CommandServices[name]; exists {
		t.Fatal("constructor fixture name already used")
	}
	core.CommandServices[name] = core.CommandServiceCreator{
		NewConfig: func() proto.Message { return new(wrapperspb.StringValue) },
		Build: func(ctx context.Context, value proto.Message) (commander.Service, error) {
			state, ok := ctx.Value(nativeConstructorStateKey{}).(*nativeConstructorState)
			if !ok || state == nil || value.(*wrapperspb.StringValue).Value != "native-routing-constructor-fixture" {
				return nil, errors.New("invalid constructor fixture")
			}
			state.feature = &nativeConstructorFeature{ctx: ctx, state: state}
			core.FromContext(ctx).AddComponents(state.feature)
			return nil, state.failure
		},
	}
	t.Cleanup(func() { delete(core.CommandServices, name) })
}

// Actual NewWithContext failure path, deliberately CI-only even though its
// command factory is inert. Local default validation only compiles this test.
func TestNativeVPNRoutingRuntimeConstruction(t *testing.T) {
	if !strings.EqualFold(os.Getenv("CI"), "true") || runtime.GOOS == "darwin" && !strings.EqualFold(os.Getenv("GITHUB_ACTIONS"), "true") {
		t.Fatal("native VPN routing constructor runtime is CI-only")
	}
	registerNativeConstructorFixture(t)
	for _, optIn := range []bool{false, true} {
		name := "legacy-unseeded"
		if optIn {
			name = "opt-in-partial-core-cleanup"
		}
		t.Run(name, func(t *testing.T) {
			key := &core.InboundHandlerConfig{Tag: "managed-constructor",
				ReceiverSettings: serial.ToTypedMessage(&proxyman.ReceiverConfig{Listen: xnet.NewIPOrDomain(xnet.LocalHostIP), PortList: &xnet.PortList{Range: []*xnet.PortRange{{From: 17893, To: 17893}}}}),
				ProxySettings:    serial.ToTypedMessage(&socks.ServerConfig{AuthType: socks.AuthType_PASSWORD, Accounts: map[string]string{"private-constructor": "synthetic-constructor-password"}})}
			state := &nativeConstructorState{key: key, failure: errors.New("synthetic constructor failure"), cleanupFailure: errors.New("synthetic cleanup failure")}
			t.Cleanup(func() {
				if state.feature != nil && state.closed.Load() == 0 {
					_ = state.feature.Close()
				}
			})
			ctx := context.WithValue(context.Background(), nativeConstructorStateKey{}, state)
			if optIn {
				var err error
				state.owner, err = routing.NewNativeRoutingOwner(routing.NativeRoutingPolicy{Key: state.key, ManagedTag: state.key.Tag, AuthUser: "private-constructor"})
				if err != nil {
					t.Fatal(err)
				}
				t.Cleanup(func() { _ = state.owner.Close() })
				ctx, err = dispatcher.ContextWithNativeVPNRouting(ctx, state.owner, nil)
				if err != nil {
					t.Fatal(err)
				}
			}
			// A decode failure precedes partial instance construction.
			if optIn {
				early, err := routing.NewNativeRoutingOwner(routing.NativeRoutingPolicy{Key: key, ManagedTag: key.Tag, AuthUser: "private-constructor"})
				if err != nil {
					t.Fatal(err)
				}
				defer early.Close()
				earlyCtx, err := dispatcher.ContextWithNativeVPNRouting(context.Background(), early, nil)
				if err != nil {
					t.Fatal(err)
				}
				invalid := &core.Config{App: []*serial.TypedMessage{serial.ToTypedMessage(wrapperspb.Bool(true))}}
				if partial, err := core.NewWithContext(earlyCtx, invalid); partial != nil || err == nil {
					t.Fatal("unexpected success for unsupported app")
				}
				if _, err := early.BindInput(earlyCtx, new(core.Instance), key, new(nativeConstructorHandler)); !errors.Is(err, routing.ErrNativeRoutingState) {
					t.Fatalf("early error retained routing owner: %v", err)
				}
			}
			// A factory failure follows partial construction but precedes Start.
			configuration := &core.Config{App: []*serial.TypedMessage{
				serial.ToTypedMessage(&commander.Config{Service: []*serial.TypedMessage{
					serial.ToTypedMessage(wrapperspb.String("native-routing-constructor-fixture")),
				}}),
			}}
			instance, err := core.NewWithContext(ctx, configuration)
			if instance != nil {
				_ = instance.Close()
			}
			if instance != nil || err == nil || !strings.Contains(err.Error(), state.failure.Error()) || !strings.Contains(err.Error(), state.cleanupFailure.Error()) || state.feature == nil || state.started.Load() != 0 {
				t.Fatalf("constructor and cleanup errors or no-Start contract changed: %v", err)
			}
			if state.closed.Load() != 1 || optIn && !state.revokedBeforeClose {
				t.Fatal("partial Core was not closed once after owner revocation")
			}
		})
	}
}
