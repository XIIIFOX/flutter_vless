//go:build darwin || linux

package androidreadiness

import (
	"bytes"
	"errors"
	"fmt"
	"io"
	"net"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	_ "github.com/xtls/xray-core/app/proxyman/inbound"
	_ "github.com/xtls/xray-core/app/proxyman/outbound"
	"github.com/xtls/xray-core/core"
	"github.com/xtls/xray-core/infra/conf/serial"
	"github.com/xtls/xray-core/transport/internet"
	"golang.org/x/sys/unix"
)

const probeHost = "198.51.100.1"

var probeMarker = []byte("owned-private-readiness")

func TestClassicSOCKSConnectReplyPrecedesOutboundConnect(t *testing.T) {
	for _, caseSpec := range []struct {
		name         string
		listen       bool
		deny         bool
		wantAttempts int32
	}{
		{name: "owned_local_responder", listen: true, wantAttempts: 1},
		{name: "controller_denial", listen: true, deny: true, wantAttempts: 5},
		{name: "local_TCP_connect_failure", wantAttempts: 5},
	} {
		t.Run(caseSpec.name, func(t *testing.T) {
			var listener *net.TCPListener
			var privatePort int
			if caseSpec.listen {
				listener = loopbackListener(t)
				defer listener.Close()
				privatePort = listener.Addr().(*net.TCPAddr).Port
			} else {
				privatePort = closedLoopbackPort(t)
			}

			var attempts atomic.Int32
			var permitted atomic.Int32
			address := fmt.Sprintf("127.0.0.1:%d", privatePort)
			previous := internet.Controllers
			internet.Controllers = []func(string, string, syscall.RawConn) error{
				func(_ string, destination string, raw syscall.RawConn) error {
					if destination != address {
						return errors.New("test dial is outside the owned private route")
					}
					attempts.Add(1)
					var kind int
					var socketError error
					if err := raw.Control(func(fd uintptr) {
						kind, socketError = unix.GetsockoptInt(int(fd), unix.SOL_SOCKET, unix.SO_TYPE)
					}); err != nil {
						return err
					}
					if socketError != nil || kind != unix.SOCK_STREAM {
						return errors.New("test controller did not receive a live TCP descriptor")
					}
					if caseSpec.deny {
						return errors.New("test controller denied the owned private dial")
					}
					permitted.Add(1)
					return nil
				},
			}
			t.Cleanup(func() { internet.Controllers = previous })
			proxyAddress := startClassicSOCKS(t, privatePort)
			client := connectAuthenticatedSOCKS(t, proxyAddress, privatePort)
			defer client.Close()

			if caseSpec.listen && !caseSpec.deny {
				if err := listener.SetDeadline(time.Now().Add(2 * time.Second)); err != nil {
					t.Fatal(err)
				}
				incoming, err := listener.AcceptTCP()
				if err != nil {
					t.Fatal(err)
				}
				if err := incoming.SetWriteDeadline(time.Now().Add(time.Second)); err != nil {
					incoming.Close()
					t.Fatal(err)
				}
				writeErr := writeAll(incoming, probeMarker)
				incoming.Close()
				if writeErr != nil {
					t.Fatal(writeErr)
				}
				if got := readExact(t, client, len(probeMarker)); !bytes.Equal(got, probeMarker) {
					t.Fatal("private responder bytes changed")
				}
			} else {
				var receive [1]byte
				if n, err := client.Read(receive[:]); n != 0 || !errors.Is(err, io.EOF) {
					t.Fatalf("expected zero-byte EOF after successful SOCKS CONNECT, got %d bytes: %v", n, err)
				}
				if listener != nil {
					if err := listener.SetDeadline(time.Now().Add(20 * time.Millisecond)); err != nil {
						t.Fatal(err)
					}
					unexpected, err := listener.AcceptTCP()
					if unexpected != nil {
						unexpected.Close()
					}
					var timeout net.Error
					if !errors.As(err, &timeout) || !timeout.Timeout() {
						t.Fatalf("private target unexpectedly reached despite controller denial: %v", err)
					}
				}
			}

			if got := attempts.Load(); got != caseSpec.wantAttempts {
				t.Fatalf("reserved Freedom dial count = %d, want %d", got, caseSpec.wantAttempts)
			}
			wantPermitted := caseSpec.wantAttempts
			if caseSpec.deny {
				wantPermitted = 0
			}
			if got := permitted.Load(); got != wantPermitted {
				t.Fatalf("test controller permitted %d dials, want %d", got, wantPermitted)
			}
		})
	}
}

func loopbackListener(t *testing.T) *net.TCPListener {
	t.Helper()
	listener, err := net.ListenTCP("tcp4", &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1)})
	if err != nil {
		t.Fatal(err)
	}
	return listener
}

func closedLoopbackPort(t *testing.T) int {
	t.Helper()
	allocation := loopbackListener(t)
	address := allocation.Addr().(*net.TCPAddr)
	if err := allocation.Close(); err != nil {
		t.Fatal(err)
	}
	// Darwin can drop SYNs for a socket that is bound but has not called listen.
	// Require a real prompt refusal before admitting this owned test destination.
	client, err := net.DialTimeout("tcp4", address.String(), time.Second)
	if client != nil {
		client.Close()
	}
	if !errors.Is(err, syscall.ECONNREFUSED) {
		t.Fatalf("test port must refuse a local connection immediately: %v", err)
	}
	return address.Port
}

func startClassicSOCKS(t *testing.T, targetPort int) string {
	t.Helper()
	allocation := loopbackListener(t)
	inboundPort := allocation.Addr().(*net.TCPAddr).Port
	allocation.Close()
	config := fmt.Sprintf(`{
  "log":{"loglevel":"none","access":"none","error":"none"},
  "inbounds":[{"tag":"private-input","listen":"127.0.0.1","port":%d,"protocol":"socks",
    "settings":{"auth":"password","accounts":[{"user":"test-user","pass":"test-password"}]},
    "sniffing":{"enabled":true,"routeOnly":true,"destOverride":["http","tls","quic"]}}],
  "outbounds":[{"tag":"reject-other-routes","protocol":"blackhole"},
    {"tag":"owned-private-route","protocol":"freedom","settings":{"redirect":"127.0.0.1:%d"}}],
  "routing":{"rules":[{"type":"field","inboundTag":["private-input"],"ip":["%s/32"],
    "network":"tcp","port":"%d","outboundTag":"owned-private-route"}]}
}`, inboundPort, targetPort, probeHost, targetPort)
	parsed, err := serial.LoadJSONConfig(strings.NewReader(config))
	if err != nil {
		t.Fatal(err)
	}
	instance, err := core.New(parsed)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := instance.Close(); err != nil {
			t.Error(err)
		}
	})
	if err := instance.Start(); err != nil {
		t.Fatal(err)
	}
	return fmt.Sprintf("127.0.0.1:%d", inboundPort)
}

// The Android readiness client sends the numeric destination in SOCKS domain form.
func connectAuthenticatedSOCKS(t *testing.T, address string, port int) net.Conn {
	t.Helper()
	client, err := net.DialTimeout("tcp4", address, time.Second)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { client.Close() })
	if err := client.SetDeadline(time.Now().Add(4 * time.Second)); err != nil {
		t.Fatal(err)
	}
	if err := writeAll(client, []byte{5, 1, 2}); err != nil {
		t.Fatal(err)
	}
	if reply := readExact(t, client, 2); !bytes.Equal(reply, []byte{5, 2}) {
		t.Fatalf("unexpected method reply %x", reply)
	}
	user, pass := "test-user", "test-password"
	auth := append([]byte{1, byte(len(user))}, user...)
	auth = append(append(auth, byte(len(pass))), pass...)
	if err := writeAll(client, auth); err != nil {
		t.Fatal(err)
	}
	if reply := readExact(t, client, 2); !bytes.Equal(reply, []byte{1, 0}) {
		t.Fatalf("unexpected authentication reply %x", reply)
	}
	command := append([]byte{5, 1, 0, 3, byte(len(probeHost))}, probeHost...)
	if err := writeAll(client, append(command, byte(port>>8), byte(port))); err != nil {
		t.Fatal(err)
	}
	if reply := readExact(t, client, 10); !bytes.Equal(reply[:4], []byte{5, 0, 0, 1}) {
		t.Fatalf("unexpected successful CONNECT reply: %x", reply[:4])
	}
	return client
}

func readExact(t *testing.T, reader io.Reader, length int) []byte {
	t.Helper()
	reply := make([]byte, length)
	if _, err := io.ReadFull(reader, reply); err != nil {
		t.Fatal(err)
	}
	return reply
}

func writeAll(writer io.Writer, data []byte) error {
	length, err := writer.Write(data)
	if err == nil && length != len(data) {
		return io.ErrShortWrite
	}
	return err
}
