package proxy

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"net"
	"testing"
)

const bufferSize = 65535 // tunnel.copyPacketData -> buffer.MaxSegmentSize

// Only ReadFrom exists on the fake. An unexpected operation fails the test
// rather than falling back to the network.
type memoryPacket struct {
	net.PacketConn
	frame []byte
}

func (src *memoryPacket) ReadFrom(b []byte) (int, net.Addr, error) {
	return copy(b, src.frame), nil, nil
}

type reader interface {
	ReadFrom([]byte) (int, net.Addr, error)
}

func numericFrame(family, size int) (*memoryPacket, *net.UDPAddr, []byte) {
	ip := net.ParseIP("192.0.2.17").To4()
	atyp := byte(1)
	if family == 6 {
		ip = net.ParseIP("2001:db8:41::42").To16()
		atyp = 4
	}
	frame := append([]byte{0, 0, 0, atyp}, ip...)
	frame = binary.BigEndian.AppendUint16(frame, 18082)
	body := make([]byte, size)
	for i := range body {
		body[i] = byte(i*31 + 93)
	}
	return &memoryPacket{frame: append(frame, body...)}, &net.UDPAddr{IP: ip, Port: 18082}, body
}

func TestReceivedRange(t *testing.T) {
	for _, family := range []int{4, 6} {
		ipUDP, socks := 28, 10
		if family == 6 {
			ipUDP, socks = 48, 22
		}
		for _, size := range []int{0, 1, 1280, 1500 - ipUDP, 4000 - ipUDP, 8192 - socks} {
			t.Run(fmt.Sprintf("IPv%d/%d", family, size), func(t *testing.T) {
				src, peer, body := numericFrame(family, size)
				n := len(src.frame)
				if n != socks+size {
					t.Fatal("wrong wire size")
				}
				for _, candidate := range []bool{false, true} {
					b := make([]byte, bufferSize)
					for i := range b {
						b[i] = byte(i*29 + 23)
					}
					tail := bytes.Clone(b[n:])
					got, addr, err := newReader(src, candidate).ReadFrom(b)
					udp, ok := addr.(*net.UDPAddr)
					if err != nil || !ok || !udp.IP.Equal(peer.IP) || udp.Port != peer.Port ||
						got != size || !bytes.Equal(b[:got], body) {
						t.Fatalf("candidate=%t count=%d peer=%v err=%v", candidate, got, addr, err)
					}
					// The first n bytes are the received frame, not just its payload.
					if same := bytes.Equal(b[n:], tail); same != candidate {
						t.Fatalf("candidate=%t unchanged beyond wire length=%t", candidate, same)
					}
				}
			})
		}
	}
}

func BenchmarkDatagram(b *testing.B) {
	for _, family := range []int{4, 6} {
		src, _, body := numericFrame(family, 1280)
		// Reverse the order in the second pair to reduce timing drift.
		for phase, label := range []string{"original", "bounded", "bounded", "original"} {
			b.Run(fmt.Sprintf("IPv%d/%d-%s", family, phase+1, label), func(b *testing.B) {
				pc := newReader(src, label == "bounded")
				buf := make([]byte, bufferSize)
				b.ReportAllocs()
				b.SetBytes(int64(len(body)))
				for b.Loop() {
					if n, _, err := pc.ReadFrom(buf); n != len(body) || err != nil {
						b.Fatal("unexpected response", n, err)
					}
				}
				if !bytes.Equal(buf[:len(body)], body) {
					b.Fatal("unexpected body")
				}
			})
		}
	}
}
