"""Guarded Classic DNS shutdown only; also usable without the full DNS overlay.

The caller supplies the checked replace(path, before, after) function and copies
only overlay/app/dns/native_classic_*.go into its disposable pinned Core tree.
"""


def apply(root, replace):
    replace('app/dns/nameserver_udp.go',
            'type ClassicNameServer struct {\n\tsync.RWMutex',
            'type ClassicNameServer struct {\n\tnativeLifetime nativeClassicLifetime\n\tsync.RWMutex')
    replace('app/dns/nameserver_udp.go',
            '''func (s *ClassicNameServer) addPendingRequest(req *udpDnsRequest) {
	s.Lock()
	id := req.msg.ID
	req.expire = time.Now().Add(time.Second * 8)
	s.requests[id] = req
	s.Unlock()
	common.Must(s.requestsCleanup.Start())
}''',
            '''func (s *ClassicNameServer) addPendingRequest(req *udpDnsRequest) bool {
	// Serialize admission plus timer Start against Close. RequestsCleanup
	// can run immediately after Start and takes the request-map mutex.
	s.nativeLifetime.mu.Lock()
	defer s.nativeLifetime.mu.Unlock()
	if s.nativeLifetime.closed { return false }
	s.Lock()
	id := req.msg.ID
	req.expire = time.Now().Add(time.Second * 8)
	s.requests[id] = req
	s.Unlock()
	common.Must(s.requestsCleanup.Start())
	return true
}''')
    replace('app/dns/nameserver_udp.go',
            '\t\t\ts.addPendingRequest(&newReq)\n',
            '\t\t\tif !s.addPendingRequest(&newReq) { return }\n')
    replace('app/dns/nameserver_udp.go',
            '\t\ts.addPendingRequest(udpReq)\n',
            '''		if !s.addPendingRequest(udpReq) {
			if noResponseErrCh != nil { noResponseErrCh <- errors.New("DNS server closed") }
			continue
		}
''')
    # Upstream now closes the individual servers and releases failed UDP
    # payloads. Keep both checks, then fence late registrations at server Close.
    if (root / 'app/dns/dns.go').read_text().count('_ = common.Close(client.server)') != 1:
        raise ValueError('Pinned Classic DNS shutdown mismatch')
    udp = (root / 'app/routing/udp.go').read_text()
    if udp.count('conn, err := v.getLink(ctx, destination)\n\tif err != nil {\n\t\tpayload.Release()') != 1:
        raise ValueError('Pinned Classic DNS payload ownership branch mismatch')
    replace('app/dns/nameserver_udp.go',
            'return errors.Combine(s.udpServer.Close(), s.requestsCleanup.Close(), s.cacheController.Close())',
            'return s.closeNativeClassicLifetime()')
