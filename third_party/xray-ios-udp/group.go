package socks

/*
#cgo noescape fv_tx_group
#cgo nocallback fv_tx_group
#include <stdint.h>
#include <stddef.h>
extern int fv_tx_group(uint64_t, const void *, size_t, size_t,
    const void *, size_t, const void *, size_t, const void *, size_t, const void *, size_t,
    const void *, size_t, const void *, size_t, const void *, size_t, const void *, size_t);
*/
import "C"

import (
	"context"
	"unsafe"

	"github.com/xtls/xray-core/common/buf"
	xnet "github.com/xtls/xray-core/common/net"
	"github.com/xtls/xray-core/common/protocol"
	"github.com/xtls/xray-core/features/stats"
	"github.com/xtls/xray-core/transport/internet/stat"
)

// Keep the ordinary dispatcher on every other protocol, before peer
// verification and for unfamiliar connection wrappers.
func tunnelResponseGroup(conn stat.Connection) func(context.Context, buf.MultiBuffer) bool {
	if !tunnelUDPEnabled.Load() {
		return nil
	}
	var out stats.Counter
	if counter, ok := conn.(*stat.CounterConnection); ok {
		conn, out = counter.Connection, counter.WriteCounter
	}
	t, ok := conn.(*TempUDPConn)
	if !ok || t.channel == nil {
		return nil
	}
	return func(ctx context.Context, mb buf.MultiBuffer) bool {
		request := protocol.RequestHeaderFromContext(ctx)
		if t.channel.token.Load() == 0 || request == nil {
			return false
		}
		t.tunnelFlush(out, request, mb)
		return true
	}
}

// SOCKS uses the current payload's override when present. A missing
// override reuses the request header, never the preceding packet's tuple.
func tunnelTarget(b *buf.Buffer, r *protocol.RequestHeader) (xnet.Address, xnet.Port) {
	if b.UDP != nil {
		return b.UDP.Address, b.UDP.Port
	}
	return r.Address, r.Port
}

// Take an immediately available prefix only. The pinned core represents
// IP addresses as comparable [4]byte / [16]byte values. Domain names,
// empty packets and unusual sizes stay on Xray's ordinary encoder.
func tunnelPrefix(mb buf.MultiBuffer, req *protocol.RequestHeader) int {
	if len(mb) < 2 {
		return len(mb)
	}
	a, port := tunnelTarget(mb[0], req)
	if a == nil || !a.Family().IsIP() {
		return 1
	}
	maxPayload := int32(1536 - 10)
	if a.Family().IsIPv6() {
		maxPayload -= 12
	}
	for i, b := range mb {
		if i == 8 {
			return i
		}
		target, p := tunnelTarget(b, req)
		if p != port || target != a || b.Len() == 0 || b.Len() > maxPayload {
			if i == 0 {
				return 1
			}
			return i
		}
	}
	return len(mb)
}

func (t *TempUDPConn) tunnelFlush(out stats.Counter, req *protocol.RequestHeader, mb buf.MultiBuffer) {
	for len(mb) > 0 {
		size := tunnelPrefix(mb, req)
		t.tunnelChunk(out, req, mb[:size])
		mb = mb[size:]
	}
}

// Hold the same ordering lock across a partially accepted batch and its
// fallback. A close can invalidate the token between any two offers.
// Each payload remains live until either that offer or its scalar write ends.
func (t *TempUDPConn) tunnelChunk(out stats.Counter, req *protocol.RequestHeader, chunk buf.MultiBuffer) {
	ch := t.channel
	ch.send.Lock()
	defer ch.send.Unlock()
	defer buf.ReleaseMulti(chunk)
	accepted := 0
	if len(chunk) > 1 {
		address, port := tunnelTarget(chunk[0], req)
		header, err := EncodeUDPPacket(&protocol.RequestHeader{Address: address, Port: port}, nil)
		if err == nil {
			t.Timer.Update()
			accepted = ch.offerGroup(header.Bytes(), chunk)
			if accepted > 0 {
				count := int64(accepted) * int64(header.Len())
				for _, b := range chunk[:accepted] {
					count += int64(b.Len())
				}
				if out != nil {
					out.Add(count)
				}
			}
			header.Release()
		}
	}
	if accepted == len(chunk) {
		return
	}
	for _, b := range chunk[accepted:] {
		address, port := tunnelTarget(b, req)
		if address == nil {
			continue
		}
		packet, err := EncodeUDPPacket(&protocol.RequestHeader{Address: address, Port: port}, b.Bytes())
		if err != nil {
			continue
		}
		t.Timer.Update()
		n, err := t.replyLocked(packet.Bytes())
		if err == nil && out != nil {
			out.Add(int64(n))
		}
		packet.Release()
	}
}

func (ch *tunnelChannel) offerGroup(header []byte, chunk buf.MultiBuffer) int {
	var part [8][]byte
	for i, b := range chunk {
		part[i] = b.Bytes()
	}
	// Pass pointers to byte arrays individually. No slice header or array
	// of Go pointers crosses the boundary. C consumes every pointer inline.
	return int(C.fv_tx_group(C.uint64_t(ch.token.Load()), unsafe.Pointer(unsafe.SliceData(header)),
		C.size_t(len(header)), C.size_t(len(chunk)),
		unsafe.Pointer(unsafe.SliceData(part[0])), C.size_t(len(part[0])),
		unsafe.Pointer(unsafe.SliceData(part[1])), C.size_t(len(part[1])),
		unsafe.Pointer(unsafe.SliceData(part[2])), C.size_t(len(part[2])),
		unsafe.Pointer(unsafe.SliceData(part[3])), C.size_t(len(part[3])),
		unsafe.Pointer(unsafe.SliceData(part[4])), C.size_t(len(part[4])),
		unsafe.Pointer(unsafe.SliceData(part[5])), C.size_t(len(part[5])),
		unsafe.Pointer(unsafe.SliceData(part[6])), C.size_t(len(part[6])),
		unsafe.Pointer(unsafe.SliceData(part[7])), C.size_t(len(part[7]))))
}
