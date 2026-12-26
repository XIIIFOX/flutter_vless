package xdrive

import (
	"context"
	"net/http"
	"sync"
	"testing"
	"time"

	"github.com/xtls/xray-core/transport/internet"
)

func nativeS3Stream() *internet.MemoryStreamConfig {
	return &internet.MemoryStreamConfig{ProtocolSettings: &Config{Service: "s3", RemoteFolder: "synthetic-prefix",
		Secrets: []string{"synthetic-access", "synthetic-secret"}, S3: &S3Config{Endpoint: "http://127.0.0.1:18095", Bucket: "synthetic-bucket", PathStyle: true}}}
}

func TestNativeServiceOwnerClosePreservesCoreContextAndMetadata(t *testing.T) {
	type markerKey struct{}
	parent, cancel := context.WithCancel(context.WithValue(context.Background(), markerKey{}, "core-metadata"))
	defer cancel()
	coreContext, owner := internet.ContextWithNativeServiceLifetime(parent)
	defer owner.Close()
	serviceContext := owner.ServiceContext()
	if serviceContext == coreContext || coreContext.Value(markerKey{}) != "core-metadata" || serviceContext.Value(markerKey{}) != "core-metadata" {
		t.Fatal("Core/service contexts lost their separate lifetime or caller metadata")
	}
	for _, ctx := range []context.Context{coreContext, serviceContext} {
		if found, ok := internet.NativeServiceLifetimeFromContext(ctx); !ok || found != owner {
			t.Fatal("owner metadata was not inherited")
		}
	}
	owner.Close()
	if parent.Err() != nil || coreContext.Err() != nil {
		t.Fatal("service Close cancelled the caller or Core feature context")
	}
	select {
	case <-serviceContext.Done():
	default:
		t.Fatal("service Close did not cancel its owned child")
	}
	cancel()
	if coreContext.Err() != context.Canceled {
		t.Fatal("Core feature context stopped inheriting caller cancellation")
	}
}

func TestNativeXdriveSlotAndListenerWorkersFollowOwnedLifetime(t *testing.T) {
	type markerKey struct{}
	parent, forceCancel := context.WithCancel(context.WithValue(context.Background(), markerKey{}, "worker-metadata"))
	defer forceCancel()
	coreContext, owner := internet.ContextWithNativeServiceLifetime(parent)
	defer owner.Close()
	listener, releaseListener := nativeWorkerContext(coreContext)
	if listener.Value(markerKey{}) != "worker-metadata" {
		t.Fatal("listener lost caller metadata")
	}
	releaseListener()
	if coreContext.Err() != nil || owner.ServiceContext().Err() != nil {
		t.Fatal("closing one listener revoked Core or sibling service ownership")
	}
	listener, releaseListener = nativeWorkerContext(coreContext)
	defer releaseListener()
	p := paramsFromConfig(&Config{PollIntervalMs: 3_600_000, MaxPollIntervalMs: 3_600_000})
	store, err := newDriveStorage(nil, &Config{Service: "google-drive", RemoteFolder: "test-folder", Secrets: []string{"test", "test", "test"}}, owner.ServiceContext())
	if err != nil {
		t.Fatal(err)
	}
	defer store.Close()
	// No network: the real slot reader blocks at its first OAuth exchange.
	blocked := &nativeBlockingTransport{started: make(chan struct{})}
	store.tokenClient = &http.Client{Transport: blocked}
	ring := lazyRing("owned-idle-worker", 2, []string{"a", "b", "c", "d", "e", "f"})
	closed := make(chan struct{})
	worker, releaseWorker := nativeWorkerContext(coreContext)
	connection := newSlotConn(worker, store, ring.Up, ring.Down, p, nil, nil, func() { releaseWorker(); close(closed) })
	defer connection.Close()
	select {
	case <-blocked.started:
	case <-time.After(time.Second):
		t.Fatal("slot worker never reached fake OAuth")
	}
	owner.Close()
	if parent.Err() != nil || coreContext.Err() != nil {
		t.Fatal("cloud worker cancellation escaped to Core/caller")
	}
	// Owner cancellation links through context.AfterFunc, whose callback runs
	// asynchronously. Observe completion, without assuming scheduler order.
	select {
	case <-listener.Done():
		if listener.Err() != context.Canceled {
			t.Fatal("listener closed without owned cancellation")
		}
	case <-time.After(time.Second):
		t.Fatal("idle listener survived service owner Close")
	}
	if parent.Err() != nil || coreContext.Err() != nil {
		t.Fatal("completed worker cancellation escaped to Core/caller")
	}
	select {
	case _, open := <-connection.reader.chunks():
		if open {
			t.Fatal("unexpected payload from empty slot fixture")
		}
	case <-time.After(time.Second):
		t.Fatal("idle slot reader survived service owner Close")
	}
	_ = connection.Close()
	select {
	case <-closed:
	default:
		t.Fatal("real Conn.Close did not release worker callback")
	}
}

func nativeTestStorage(ctx context.Context, stream *internet.MemoryStreamConfig) (*storageOwner, error) {
	if stream == nil {
		return newNativeStorage(ctx, nil, nil, nil)
	}
	return newNativeStorage(ctx, stream, stream, stream.ProtocolSettings.(*Config))
}

func nativeTestSession(t *testing.T, root *storageOwner) backend {
	t.Helper()
	child, release, err := root.session("test-session")
	if err := root.release(""); err != nil {
		t.Fatal(err)
	}
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(release)
	return child
}

func TestNativeXdriveStorageCannotEscapeItsCoreOrCompiledSocketPolicy(t *testing.T) {
	parent, cancel := context.WithCancel(context.Background())
	defer cancel()
	first, owner := ContextWithNativeLifetime(parent)
	defer owner.Close()
	second, otherOwner := ContextWithNativeLifetime(parent)
	defer otherOwner.Close()
	stream := nativeS3Stream()
	a, err := nativeTestStorage(first, stream)
	if err != nil {
		t.Fatal(err)
	}
	b, err := nativeTestStorage(first, stream)
	if err != nil || a != b {
		t.Fatal("same owner/compiled stream lost its cache")
	}
	c, err := nativeTestStorage(second, stream)
	if err != nil || a == c {
		t.Fatal("cloud cache escaped into another Core")
	}
	clone := *stream
	clone.SocketSettings = &internet.SocketConfig{Interface: "synthetic-different-underlay"}
	d, err := nativeTestStorage(first, &clone)
	if err != nil || a == d {
		t.Fatal("cloud cache reused another compiled socket policy")
	}
	for _, root := range []*storageOwner{a, b, c, d} {
		if err := root.release(""); err != nil {
			t.Fatal(err)
		}
	}
	owner.Close()
	owner.Close()
	sharedMu.Lock()
	retained := len(a.sessions) + len(d.sessions)
	other := c.sessions[""]
	sharedMu.Unlock()
	if retained != 0 || other != 1 {
		t.Fatal("service root leases crossed owner lifetime")
	}
	if owner.ResourceCount() != 0 || parent.Err() != nil || second.Err() != nil {
		t.Fatal("close retained cache or cancelled a foreign owner")
	}
	select {
	case <-owner.Done():
	default:
		t.Fatal("Core lifetime was not cancelled")
	}
	if _, err := nativeTestStorage(first, stream); err == nil {
		t.Fatal("closed Core admitted a cloud request")
	}
	if _, err := nativeTestStorage(first, nil); err == nil {
		t.Fatal("nil stream accepted")
	}
}

type nativeBlockingTransport struct {
	started chan struct{}
	once    sync.Once
}

func (n *nativeBlockingTransport) CloseIdleConnections() {}

func (n *nativeBlockingTransport) RoundTrip(r *http.Request) (*http.Response, error) {
	n.once.Do(func() { close(n.started) })
	<-r.Context().Done()
	return nil, r.Context().Err()
}

func TestNativeXdriveCoreCloseCancelsTokenOrServiceRequestWithoutStallWait(t *testing.T) {
	parent, forcedCancel := context.WithCancel(context.Background())
	defer forcedCancel()
	ctx, owner := ContextWithNativeLifetime(parent)
	defer owner.Close()
	blocked := &nativeBlockingTransport{started: make(chan struct{})}
	transport := &serviceTransport{ctx: ctx, h1Hosts: new(sync.Map), secure: blocked, stall: time.Minute}
	request, _ := http.NewRequestWithContext(context.Background(), "GET", "https://no-socket.invalid/", nil)
	done := make(chan error, 1)
	go func() { _, err := transport.RoundTrip(request); done <- err }()
	select {
	case <-blocked.started:
	case <-time.After(time.Second):
		t.Fatal("controlled request did not start")
	}
	owner.Close()
	select {
	case err := <-done:
		if err == nil {
			t.Fatal("cancelled request succeeded")
		}
	case <-time.After(time.Second):
		t.Fatal("request survived Core.Close")
	}
	if _, err := transport.RoundTrip(request); err == nil {
		t.Fatal("closed transport admitted another request")
	}
}

func TestNativeXdriveCoreCloseCancelsSharedOAuthRefresh(t *testing.T) {
	ownerContext, owner := ContextWithNativeLifetime(context.Background())
	defer owner.Close()
	transport := &nativeBlockingTransport{started: make(chan struct{})}
	storage := &driveStorage{driveShared: &driveShared{
		nativeContext: ownerContext,
		tokenClient:   &http.Client{Transport: transport},
		tokenLock:     make(chan struct{}, 1),
	}}
	waiter, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan error, 1)
	go func() {
		_, err := storage.accessToken(waiter)
		done <- err
	}()
	select {
	case <-transport.started:
	case <-time.After(time.Second):
		t.Fatal("shared refresh did not start")
	}
	cancel()
	select {
	case <-done:
		t.Fatal("one waiter's cancellation interrupted the shared refresh")
	default:
	}
	owner.Close()
	select {
	case err := <-done:
		if err == nil {
			t.Fatal("refresh succeeded after Core.Close")
		}
	case <-time.After(time.Second):
		t.Fatal("shared refresh survived Core.Close")
	}
}

func TestNativeXdriveOperationKeepsCoreValuesAndCancelsRetryWait(t *testing.T) {
	type identity struct{}
	request := context.WithValue(context.Background(), identity{}, "owned-core-value")
	ctx, owner := ContextWithNativeLifetime(context.Background())
	defer owner.Close()
	operation, release := nativeOperationContext(request, ctx)
	defer release()
	if operation.Value(identity{}) != "owned-core-value" {
		t.Fatal("operation lost caller metadata")
	}
	owner.Close()
	select {
	case <-operation.Done():
	case <-time.After(time.Second):
		t.Fatal("operation/retry context survived owner close")
	}
	if request.Err() != nil {
		t.Fatal("operation cancelled caller context")
	}
}
