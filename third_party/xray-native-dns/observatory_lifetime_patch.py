"""Close each one-shot HTTP probe's connection in the pinned Core."""

PATH = 'app/observatory/observer.go'
UPSTREAM_SHA256 = {PATH: 'd9369a9f6636899b6cba7657561237ca57ae1611f33403d818f1b8e3a18e2111'}


def apply(root, replace):
    if (root / PATH).read_text().count('DisableKeepAlives: true,') != 1:
        raise ValueError('Observatory probes must already disable keep-alives')
    replace(PATH,
            '\t\tTLSHandshakeTimeout: time.Second * 5,\n\t}\n\thttpClient :=',
            '\t\tTLSHandshakeTimeout: time.Second * 5,\n\t}\n\tdefer httpTransport.CloseIdleConnections()\n\thttpClient :=')
