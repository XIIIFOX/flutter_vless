package xdrive

import (
	"context"
	"io"

	"github.com/xtls/xray-core/common/errors"
	"github.com/xtls/xray-core/transport/internet"
)

// NativeLifetime is owned by one Core instance, not by a process or a request.
// Storage identity additionally includes the actual compiled stream pointer:
// identical cloud credentials must not reuse another handler's socket policy.
type NativeLifetime = internet.NativeServiceLifetime
type nativeStorageKey struct {
	stream   *internet.MemoryStreamConfig
	identity string
}

func ContextWithNativeLifetime(parent context.Context) (context.Context, *NativeLifetime) {
	_, owner := internet.ContextWithNativeServiceLifetime(parent)
	return owner.ServiceContext(), owner
}

// A Core's feature context is deliberately not cancelled by service Close.
// Every cloud worker therefore links the request's values/cancellation to the
// separate owned service context. Close releases its registration as well.
func nativeWorkerContext(ctx context.Context) (context.Context, func()) {
	owner, ok := internet.NativeServiceLifetimeFromContext(ctx)
	if !ok {
		return context.WithCancel(ctx)
	}
	return nativeOperationContext(ctx, owner.ServiceContext())
}

func nativeLifetimeContext(contexts []context.Context) context.Context {
	if len(contexts) != 0 && contexts[0] != nil {
		return contexts[0]
	}
	return context.Background()
}

// Keep the request's Core/handler values, while cancellation is also owned by
// its Core. This closes retry/backoff loops, not only an individual HTTP dial.
func nativeOperationContext(ctx, owner context.Context) (context.Context, func()) {
	if owner == nil {
		return ctx, func() {}
	}
	operation, cancel := context.WithCancel(ctx)
	stop := context.AfterFunc(owner, cancel)
	if owner.Err() != nil {
		cancel()
	}
	return operation, func() { stop(); cancel() }
}

// Each registry entry holds one root lease. Other leases belong to the
// upstream Dial and Serve paths, which release them after admission/close.
type nativeStorageRoot struct{ *storageOwner }

func (r nativeStorageRoot) Close() error { return r.release("") }

func newNativeStorage(ctx context.Context, compiled, stream *internet.MemoryStreamConfig, config *Config) (*storageOwner, error) {
	if compiled == nil || stream == nil || config == nil {
		return nil, errors.New("Invalid XDRIVE stream")
	}
	owner, owned := internet.NativeServiceLifetimeFromContext(ctx)
	if !owned || config.Service == "local" {
		return newStorage(stream, config)
	}
	if owner.ServiceContext().Err() != nil {
		return nil, context.Canceled
	}
	if stream.FinalMask.HasMasks() {
		// As upstream, opaque masks may not share any transport.
		return newStorage(stream, config, owner.ServiceContext())
	}
	key := nativeStorageKey{stream: compiled, identity: shareKey(stream, config)}
	resource, err := owner.Resource(key, func(ownerContext context.Context) (io.Closer, error) {
		storage, err := newStorage(stream, config, ownerContext)
		if err != nil {
			return nil, err
		}
		return nativeStorageRoot{storage}, nil
	})
	if err != nil {
		return nil, err
	}
	storage := resource.(nativeStorageRoot).storageOwner
	sharedMu.Lock()
	defer sharedMu.Unlock()
	if owner.ServiceContext().Err() != nil || storage.sessions[""] == 0 {
		return nil, context.Canceled
	}
	storage.sessions[""]++
	return storage, nil
}
