package xdrive

// NativeIdleWALChannels exposes read-only WAL signals solely in the test
// binary. The external test imports Core, which itself imports xdrive.
func NativeIdleWALChannels(c *Conn) (<-chan struct{}, <-chan []byte, bool) {
	reader, ok := c.reader.(*walReader)
	if !ok {
		return nil, nil, false
	}
	return reader.wake, reader.chunks(), true
}
