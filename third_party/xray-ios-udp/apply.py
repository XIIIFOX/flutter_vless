"""Install the packet-tunnel reply path in the disposable iOS Core copy."""
import hashlib
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
TEMP = 'proxy/socks/temp_udp_listen.go'
SERVER = 'proxy/socks/server.go'
DISPATCHER = 'app/routing/udp.go'
# Hashes after the common transport and DNS patches, before this overlay.
BASE = {
    TEMP: '803dcaeef7f33b093def55535cf66b4d6f90d9cf2af7454ac6ee51c9881ae605',
    SERVER: 'c33c6517ba9017d482d579e0516784b86cb9495ce5198fdb1ea38ed6ef3e85ac',
    DISPATCHER: '4990b3c80f525762029752f2b2edd1f27d5bd0e2eb3fb9b8f884a52b0ff8339f',
}
OVERLAY = {
    'flv_udp_receiver.h': 'proxy/socks/flv_udp_receiver.h',
    'channel.go': 'proxy/socks/flutter_vless_channel_darwin.go',
    'channel.c': 'proxy/socks/flutter_vless_channel_darwin.c',
    'group.go': 'proxy/socks/flutter_vless_group_darwin.go',
}


def apply(source, copy, *, go='go'):
    if source.resolve() == copy.resolve() or copy.is_symlink() or source.resolve() in copy.resolve().parents:
        raise ValueError('iOS UDP requires a fresh, separate Core copy')
    files = {}
    for name in (*BASE, *OVERLAY.values()):
        path = copy / name
        if path.is_symlink() or path.resolve() != copy.resolve() / name:
            raise ValueError('Symlink in iOS UDP input')
        if name in BASE:
            if path.samefile(source / name) or hashlib.sha256(path.read_bytes()).hexdigest() != BASE[name]:
                raise ValueError('Unexpected iOS UDP input: ' + name)
            files[name] = path.read_text()
        elif path.exists():
            raise ValueError('Existing iOS UDP overlay')

    def edit(file, old, new, count=1):
        if files[file].count(old) != count:
            raise ValueError('iOS UDP anchor changed: ' + file)
        files[file] = files[file].replace(old, new)

    edit(TEMP, 't.ExpectedRemote.Store(expectedRemote)',
         'if tunnelUDPEnabled.Load() { t.channel = new(tunnelChannel) }\n\tt.ExpectedRemote.Store(expectedRemote)')
    edit(TEMP, 'net.PacketConn\n\tAssociatedTCPConn', 'net.PacketConn\n\tchannel *tunnelChannel\n\tAssociatedTCPConn')
    edit(TEMP, '\t\t\t\tc.Timer.Update()', '\t\t\t\tif c.channel != nil { c.channel.pin(c.PacketConn, remote) }\n'
         '\t\t\t\tc.Timer.Update()', 2)
    edit(TEMP, 'return c.PacketConn.WriteTo(b, c.ExpectedRemote.Load())', '''if c.channel != nil && c.channel.token.Load() != 0 {
        c.channel.send.Lock()
        defer c.channel.send.Unlock()
        return c.replyLocked(b)
    }
    return c.PacketConn.WriteTo(b, c.ExpectedRemote.Load())''')
    edit(TEMP, 'c.Timer.SetTimeout(0)', 'if c.channel != nil { c.channel.close() }\n\tc.Timer.SetTimeout(0)')
    # Configured before the first Dispatch. A false result leaves the entire
    # MultiBuffer with the original callback. True consumes every buffer.
    edit(DISPATCHER, 'type UDPDispatcher struct {', '''type UDPDispatcher struct {
    ResponseGroup func(context.Context, buf.MultiBuffer) bool''')
    edit(DISPATCHER, 'v.callback)', 'v.callback, v.ResponseGroup)')
    edit(DISPATCHER, 'callback UDPResponseCallback) {',
         'callback UDPResponseCallback, group func(context.Context, buf.MultiBuffer) bool) {')
    edit(DISPATCHER, '\t\ttimer.Update()\n\t\tfor _, b := range mb {',
         '\t\ttimer.Update()\n\t\tif group != nil && group(ctx, mb) { continue }\n\t\tfor _, b := range mb {')
    edit(SERVER, 'defer udpServer.Close()',
         'udpServer.ResponseGroup = tunnelResponseGroup(conn)\n\tdefer udpServer.Close()')

    gofmt = Path(subprocess.check_output([go, 'env', 'GOROOT'], text=True).strip()) / 'bin/gofmt'
    for name, data in files.items():
        (copy / name).write_bytes(subprocess.check_output([str(gofmt)], input=data.encode()))
    for src, dst in OVERLAY.items():
        (copy / dst).write_bytes((HERE / src).read_bytes())
