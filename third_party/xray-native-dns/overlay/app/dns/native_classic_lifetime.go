package dns

import (
	"sync"

	"github.com/xtls/xray-core/common/errors"
)

// Serialize registration and timer startup with final Close. The timer
// callback uses the request-map lock independently.
type nativeClassicLifetime struct {
	mu        sync.Mutex
	closed    bool
	closeOnce sync.Once
	closeErr  error
}

func (s *ClassicNameServer) closeNativeClassicLifetime() error {
	s.nativeLifetime.closeOnce.Do(func() {
		s.nativeLifetime.mu.Lock()
		s.nativeLifetime.closed = true
		cleanupErr := s.requestsCleanup.Close()
		s.Lock()
		s.requests = make(map[uint16]*udpDnsRequest)
		s.Unlock()
		s.nativeLifetime.mu.Unlock()

		// Interrupt pending I/O outside the request and registration locks.
		s.nativeLifetime.closeErr = errors.Combine(s.udpServer.Close(), cleanupErr, s.cacheController.Close())
	})
	return s.nativeLifetime.closeErr
}
