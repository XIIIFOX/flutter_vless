package xdrive

import (
	"context"
	"encoding/json"
	"encoding/pem"
	"encoding/xml"
	"github.com/xtls/xray-core/transport/internet"
	"github.com/xtls/xray-core/transport/internet/tls"
	"io"
	"mime"
	"mime/multipart"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	xnet "github.com/xtls/xray-core/common/net"
)

// CI-only real loopback I/O; run on the ordinary patched Core copy, not the
// separately restricted native-DNS prototype. No cloud account is contacted.
func TestAcceptanceXdriveS3RequestsSigningFrontingAndClose(t *testing.T) {
	var mu sync.Mutex
	objects := make(map[string][]byte)
	started, drained, forced := make(chan struct{}), make(chan struct{}), make(chan struct{})
	var startOnce, drainOnce sync.Once
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, readError := io.ReadAll(io.LimitReader(r.Body, 1<<20))
		if readError != nil || r.Host != "storage-origin.invalid:8989" || verifyNativeFixtureS3Signature(r, body, "synthetic-access", "synthetic-secret") != nil {
			w.WriteHeader(http.StatusForbidden)
			return
		}
		key := strings.TrimPrefix(r.URL.Path, "/base/synthetic-bucket/")
		if key == "synthetic-prefix/stream" && r.Method == "GET" {
			defer drainOnce.Do(func() { close(drained) })
			w.WriteHeader(http.StatusOK)
			_, _ = w.Write([]byte("progress"))
			w.(http.Flusher).Flush()
			startOnce.Do(func() { close(started) })
			ticker := time.NewTicker(10 * time.Millisecond)
			defer ticker.Stop()
			for {
				select {
				case <-r.Context().Done():
					return
				case <-forced:
					return
				case <-ticker.C:
					if _, err := w.Write([]byte("progress")); err != nil {
						return
					}
					w.(http.Flusher).Flush()
				}
			}
		}
		mu.Lock()
		defer mu.Unlock()
		if r.URL.Query().Get("list-type") == "2" {
			page := s3ListPage{}
			for key := range objects {
				if strings.HasPrefix(key, r.URL.Query().Get("prefix")) {
					page.Contents = append(page.Contents, struct{ Key string }{key})
				}
			}
			_ = xml.NewEncoder(w).Encode(page)
			return
		}
		switch r.Method {
		case "PUT":
			objects[key] = body
			w.WriteHeader(http.StatusOK)
		case "GET":
			if data, ok := objects[key]; ok {
				_, _ = w.Write(data)
			} else {
				w.WriteHeader(http.StatusNotFound)
				_, _ = io.WriteString(w, "<Error><Code>NoSuchKey</Code></Error>")
			}
		case "DELETE":
			delete(objects, key)
			w.WriteHeader(http.StatusNoContent)
		default:
			w.WriteHeader(http.StatusMethodNotAllowed)
		}
	}))
	t.Cleanup(func() { close(forced); server.CloseClientConnections(); server.Close() })
	address, _ := url.Parse(server.URL)
	port, _ := strconv.Atoi(address.Port())
	stream := nativeS3Stream()
	stream.ProtocolSettings.(*Config).S3.Endpoint = "http://storage-origin.invalid:8989/base"
	stream.Destination = &xnet.Destination{Address: xnet.LocalHostIP, Port: xnet.Port(port), Network: xnet.Network_TCP}
	ctx, owner := ContextWithNativeLifetime(context.Background())
	defer owner.Close()
	base, err := nativeTestStorage(ctx, stream)
	if err != nil {
		t.Fatal(err)
	}
	storage := nativeTestSession(t, base).(*s3Storage)
	if err := storage.Put(ctx, "proof/payload", []byte("native-s3-proof")); err != nil {
		t.Fatal(err)
	}
	data, err := storage.Get(ctx, "proof/payload")
	if err != nil || string(data) != "native-s3-proof" {
		t.Fatal("S3 data mismatch", err)
	}
	entries, err := storage.List(ctx, "proof")
	if err != nil || len(entries) != 1 || entries[0].Name != "payload" {
		t.Fatal("S3 listing mismatch", err)
	}
	if err := storage.Delete(ctx, "proof/payload"); err != nil {
		t.Fatal(err)
	}
	requestDone := make(chan error, 1)
	go func() { _, err := storage.Get(context.Background(), "stream"); requestDone <- err }()
	select {
	case <-started:
	case <-time.After(2 * time.Second):
		t.Fatal("owned stream did not start")
	}
	owner.Close()
	select {
	case err := <-requestDone:
		if err == nil {
			t.Fatal("stream succeeded after owner cancellation")
		}
	case <-time.After(2 * time.Second):
		t.Fatal("S3 request/retry loop survived Core ownership close")
	}
	select {
	case <-drained:
	case <-time.After(2 * time.Second):
		t.Fatal("S3 server handler did not drain")
	}
	if owner.ResourceCount() != 0 {
		t.Fatal("closed owner retained cloud cache")
	}
}

func TestAcceptanceXdriveGoogleDriveRequestsAndFreshOwner(t *testing.T) {
	server := new(nativeDriveFixture)
	host := httptest.NewTLSServer(server)
	defer host.Close()
	stream := nativeS3Stream()
	stream.ProtocolSettings = &Config{Service: "google-drive", RemoteFolder: "synthetic-folder",
		Secrets: []string{"synthetic-client", "synthetic-secret", "synthetic-refresh"}}
	nativeDriveLoopback(t, stream, host)
	for generation := 0; generation < 2; generation++ {
		ctx, owner := ContextWithNativeLifetime(context.Background())
		func() {
			defer owner.Close()
			base, err := nativeTestStorage(ctx, stream)
			if err != nil {
				t.Fatal(err)
			}
			storage := nativeTestSession(t, base).(*driveStorage)
			if err := storage.writeFile(ctx, "fixtureID", streamsDir+"/payload", driveFile{}, []byte("native-drive-proof"), nil, nil); err != nil {
				t.Fatal(err)
			}
			data, err := storage.getMedia(ctx, "fixtureID", 1024)
			if err != nil || string(data) != "native-drive-proof" {
				t.Fatal("Drive data mismatch", err)
			}
			entries, err := storage.List(ctx, streamsDir)
			if err != nil || len(entries) != 1 || entries[0].Name != "payload" {
				t.Fatal("Drive listing mismatch", err)
			}
			if err := storage.Delete(ctx, streamsDir+"/payload"); err != nil {
				t.Fatal(err)
			}
		}()
		if owner.ResourceCount() != 0 {
			t.Fatal("closed Drive cache retained")
		}
	}
	server.mu.Lock()
	tokens := server.tokens
	remaining := len(server.payload)
	server.mu.Unlock()
	if tokens != 2 || remaining != 0 {
		t.Fatalf("restart reused token cache or remote fixture objects: tokens=%d files=%d", tokens, remaining)
	}
}

// The upstream Drive API uses fixed HTTPS URLs. Exercise its real transport,
// including the fronting destination, with a private loopback trust root.
func nativeDriveLoopback(t *testing.T, stream *internet.MemoryStreamConfig, server *httptest.Server) {
	t.Helper()
	address, err := url.Parse(server.URL)
	if err != nil || address.Hostname() != "127.0.0.1" {
		t.Fatal("expected numeric loopback", err)
	}
	port, err := strconv.Atoi(address.Port())
	if err != nil {
		t.Fatal(err)
	}
	stream.Destination = &xnet.Destination{Address: xnet.LocalHostIP, Port: xnet.Port(port), Network: xnet.Network_TCP}
	stream.SecurityType = "tls"
	cert := pem.EncodeToMemory(&pem.Block{Type: "CERTIFICATE", Bytes: server.Certificate().Raw})
	stream.SecuritySettings = &tls.Config{ServerName: address.Hostname(), DisableSystemRoot: true,
		Certificate: []*tls.Certificate{{Certificate: cert, Usage: tls.Certificate_AUTHORITY_VERIFY}}}
}

type nativeDriveFixture struct {
	mu      sync.Mutex
	tokens  int
	payload []byte
	file    driveFile
}

func (f *nativeDriveFixture) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	f.mu.Lock()
	defer f.mu.Unlock()
	if r.URL.Path == "/token" && r.Method == http.MethodPost {
		f.tokens++
		_, _ = io.WriteString(w, `{"access_token":"fake-token","expires_in":3600}`)
		return
	}
	if r.Header.Get("Authorization") != "Bearer fake-token" {
		w.WriteHeader(http.StatusUnauthorized)
		return
	}
	switch {
	case r.Method == http.MethodPost && r.URL.Path == "/upload/drive/v3/files":
		_, params, err := mime.ParseMediaType(r.Header.Get("Content-Type"))
		if err != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		parts := multipart.NewReader(r.Body, params["boundary"])
		meta, err := parts.NextPart()
		if err != nil || json.NewDecoder(meta).Decode(&f.file) != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		payload, err := parts.NextPart()
		if err != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		f.payload, err = io.ReadAll(io.LimitReader(payload, 4096))
		if err != nil {
			w.WriteHeader(http.StatusBadRequest)
			return
		}
		_ = json.NewEncoder(w).Encode(f.file)
	case r.Method == http.MethodGet && r.URL.Path == "/drive/v3/files":
		_ = json.NewEncoder(w).Encode(map[string]any{"files": []driveFile{f.file}})
	case r.Method == http.MethodGet && r.URL.Path == "/drive/v3/files/"+f.file.ID && r.URL.Query().Get("alt") == "media":
		_, _ = w.Write(f.payload)
	case r.Method == http.MethodDelete && r.URL.Path == "/drive/v3/files/"+f.file.ID:
		f.file = driveFile{}
		f.payload = nil
		w.WriteHeader(http.StatusNoContent)
	default:
		http.NotFound(w, r)
	}
}

// Exercise Dial itself. Constructing storage directly misses regressions that
// promote the logical VLESS peer to a physical destination before S3 starts.
func TestAcceptanceXdriveServiceDialUsesOnlyExplicitFront(t *testing.T) {
	for _, explicit := range []bool{false, true} {
		t.Run(map[bool]string{false: "service-url", true: "explicit-front"}[explicit], func(t *testing.T) {
			var logicalHits, accepted atomic.Int32
			trap := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
				logicalHits.Add(1)
				w.WriteHeader(http.StatusForbidden)
			}))
			defer trap.Close()
			var authority atomic.Value
			service := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				body, err := io.ReadAll(io.LimitReader(r.Body, 1<<20))
				if err != nil || r.Method != "PUT" || r.Host != authority.Load() ||
					!strings.HasPrefix(r.URL.Path, "/synthetic-bucket/synthetic-prefix/sessions/") ||
					verifyNativeFixtureS3Signature(r, body, "synthetic-access", "synthetic-secret") != nil {
					t.Error("session announcement changed the S3 authority, path or signature")
				} else {
					accepted.Add(1)
				}
				// Stop before the stream reader starts. No external storage exists.
				w.WriteHeader(http.StatusForbidden)
			}))
			defer service.Close()
			address := func(server *httptest.Server) xnet.Destination {
				u, _ := url.Parse(server.URL)
				port, _ := strconv.Atoi(u.Port())
				return xnet.TCPDestination(xnet.LocalHostIP, xnet.Port(port))
			}
			stream := nativeS3Stream()
			urlForService := service.URL
			if explicit {
				front := address(service)
				stream.Destination = &front
				// The signer must keep this authority while the request goes to front.
				urlForService = trap.URL
			}
			authority.Store(strings.TrimPrefix(urlForService, "http://"))
			stream.ProtocolSettings.(*Config).S3.Endpoint = urlForService
			ctx, owner := ContextWithNativeLifetime(context.Background())
			defer owner.Close()
			ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
			defer cancel()
			if conn, err := Dial(ctx, address(trap), stream); err == nil {
				conn.Close()
				t.Fatal("negative S3 response opened a stream")
			}
			if logicalHits.Load() != 0 || accepted.Load() != 1 {
				t.Fatalf("logical endpoint requests=%d signed announcements=%d", logicalHits.Load(), accepted.Load())
			}
		})
	}
}
