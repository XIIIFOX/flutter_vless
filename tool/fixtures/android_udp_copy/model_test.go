package proxy

// Standalone cost model for the two valid numeric address forms exercised by
// copy_test.go. The --source test replaces this entire file with pinned code.
import (
	"encoding/binary"
	"net"
)

type modeled struct {
	src       net.PacketConn
	candidate bool
}

func newReader(src net.PacketConn, candidate bool) reader { return &modeled{src, candidate} }

func (m *modeled) ReadFrom(buf []byte) (int, net.Addr, error) {
	n, _, err := m.src.ReadFrom(buf)
	if err != nil {
		return 0, nil, err
	}
	header := 10
	if buf[3] == 4 {
		header = 22
	}
	peer := &net.UDPAddr{
		IP:   append(net.IP(nil), buf[4:header-2]...),
		Port: int(binary.BigEndian.Uint16(buf[header-2 : header])),
	}
	end := len(buf)
	if m.candidate {
		end = n
	}
	copy(buf, buf[header:end])
	return n - header, peer, nil
}
