"""Close each one-shot HTTP probe's connection in the pinned Core."""

PATH = 'app/observatory/observer.go'
UPSTREAM_SHA256 = {PATH: '13695e0edc373d198afe7b423b83ae7f19b9cad666856be4d3cf647040a2f434'}


def apply(root, replace):
    replace(PATH,
            '\t\tTLSHandshakeTimeout: time.Second * 5,\n\t}\n\thttpClient :=',
            '''\t\tTLSHandshakeTimeout: time.Second * 5,
		// The transport handles exactly one probe, so another request cannot
		// reuse its idle connections.
		DisableKeepAlives: true,
	}
	defer httpTransport.CloseIdleConnections()
	httpClient :=''')
