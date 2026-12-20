package socks

/*
#cgo noescape fv_ios_offer
#cgo nocallback fv_ios_offer
#include <stdint.h>
#include <stddef.h>
extern uint64_t fv_tx_register(int, uint16_t);
extern void fv_tx_unregister(uint64_t);
extern int fv_ios_offer(uint64_t, const void *, size_t);
*/
import "C"

import (
	"net"
	"sync"
	"sync/atomic"
	"syscall"
	"time"
	"unsafe"
)

// Only the extension's entry point enables this in its private Go runtime.
var tunnelUDPEnabled atomic.Bool

func EnablePacketTunnelUDPV1() { tunnelUDPEnabled.Store(true) }

type tunnelChannel struct {
	once   sync.Once
	mu     sync.Mutex
	closed bool
	token  atomic.Uint64
	send   sync.Mutex
}

// Called only after TempUDPConn has accepted the source IP and port. The C
// registry matches both endpoints to HEV before connecting a duplicated fd.
// An ordinary SOCKS client keeps its original unconnected PacketConn.
func (ch *tunnelChannel) pin(pc net.PacketConn, peer *net.UDPAddr) {
	ch.once.Do(func() {
		udp, ok := pc.(*net.UDPConn)
		if !ok || peer == nil || peer.Zone != "" || peer.Port <= 0 || peer.Port > 65535 ||
			!peer.IP.Equal(net.IPv4(127, 0, 0, 1)) {
			return
		}
		raw, err := udp.SyscallConn()
		if err != nil {
			return
		}
		ch.mu.Lock()
		defer ch.mu.Unlock()
		if ch.closed {
			return
		}
		_ = raw.Control(func(fd uintptr) {
			ch.token.Store(uint64(C.fv_tx_register(C.int(fd), C.uint16_t(peer.Port))))
		})
	})
}

func (ch *tunnelChannel) close() {
	// Don't wait for send: a blocked writer is woken by unregister. Keep the
	// old generation on the Go object so a late reply cannot reach WriteTo.
	ch.mu.Lock()
	defer ch.mu.Unlock()
	if !ch.closed {
		ch.closed = true
		if token := ch.token.Load(); token != 0 {
			C.fv_tx_unregister(C.uint64_t(token))
		}
	}
}

func (t *TempUDPConn) replyLocked(data []byte) (int, error) {
	if len(data) == 0 {
		return 0, syscall.EINVAL
	}
	// The full FIFO has its own one-shot wait in C. Only a native send
	// rejected before committing any bytes is retried here. Always check
	// the generation again after sleeping. No socket lock is held.
	for delay := time.Millisecond; ; delay *= 2 {
		rc := int(C.fv_ios_offer(C.uint64_t(t.channel.token.Load()),
			unsafe.Pointer(unsafe.SliceData(data)), C.size_t(len(data))))
		switch rc {
		case 1:
			return len(data), nil
		case -1:
			return 0, net.ErrClosed
		case -2:
			return 0, syscall.ENOBUFS
		case -3:
			// Retire only the affected SOCKS association and never replay
			// an unacknowledged, possibly delivered wakeup.
			_ = t.Close()
			return 0, net.ErrClosed
		}
		if rc >= -1000 {
			return 0, syscall.EIO
		}
		err := syscall.Errno(-1000 - rc)
		if (err != syscall.EAGAIN && err != syscall.ENOBUFS) || delay > 16*time.Millisecond {
			return 0, err
		}
		time.Sleep(delay)
	}
}
