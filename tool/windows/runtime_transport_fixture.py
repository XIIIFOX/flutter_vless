"""Owned VLESS peers for the disposable Windows Wintun exact-byte test."""
from contextlib import contextmanager, ExitStack
from pathlib import Path
import socket
import ssl
import sys
from tempfile import TemporaryDirectory

# The shared protocol generator also serves as the desktop proxy control.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import test_protocol_runtime_matrix as protocol
import runtime_smoke as smoke


VISION = 'vless-raw-reality-vision'
TRANSPORTS = (VISION, 'vless-websocket-tls', 'vless-xhttp-h2-tls')
SERVER_NAME = protocol.SNI


def port_on(address):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind((address, 0))
        return listener.getsockname()[1]


def tls_contexts(directory, cert):
    cert_pem = '\n'.join(cert['certificate']) + '\n'
    cert_path = directory / 'origin-cert.pem'
    key_path = directory / 'origin-key.pem'
    cert_path.write_text(cert_pem, encoding='ascii')
    # The pinned `xray tls cert` gives this PKCS#8 key an RSA PEM label.
    key_path.write_text('\n'.join(cert['key']).replace('RSA PRIVATE KEY', 'PRIVATE KEY') + '\n', encoding='ascii')
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.minimum_version = ssl.TLSVersion.TLSv1_3
    server.load_cert_chain(cert_path, key_path)
    client = ssl.create_default_context(cadata=cert_pem)
    client.minimum_version = ssl.TLSVersion.TLSv1_3
    return server, client


def isolate_tcp_eof(peer, transport):
    """Positive control on the test peer only. Never change client or socket deadlines."""
    if (transport != 'vless-websocket-tls' or 'policy' in peer or
            [r['protocol'] for r in peer['inbounds']] != ['vless'] or
            [r['protocol'] for r in peer['outbounds']] != ['freedom']):
        raise ValueError('EOF timing control requires the isolated VLESS origin')
    peer['policy'] = {'levels': {'0': {'uplinkOnly': 2}}}


def churn_peer(peer, transport, seconds):
    """Return a peer-only control. Preserve the client and the origin allowlist."""
    if (transport not in TRANSPORTS or type(seconds) is not int or seconds not in (1, 2)
            or 'policy' in peer or [i['protocol'] for i in peer['inbounds']] != ['vless']
            or [o['protocol'] for o in peer['outbounds']] != ['freedom']):
        raise ValueError('Expected an isolated VLESS short TCP peer')
    freedom = peer['outbounds'][0]
    settings = freedom['settings']
    if set(settings) != {'redirect', 'finalRules'}:
        raise ValueError('Unexpected Freedom settings in TCP control')
    # Create a new settings object. Both arms opt into the same dedicated
    # level. Only its uplinkOnly value differs, never the inbound level.
    return dict(peer, outbounds=[dict(freedom, settings=dict(settings, userLevel=1))],
                policy={'levels': {'1': {'uplinkOnly': seconds}}})


def isolate_client_eof(config, transport):
    """Select a separate level for the test TCP outbound. Leave the UDP relay at level zero."""
    payloads = [o for o in config['outbounds'] if o.get('tag') == 'payload']
    if (transport != 'vless-websocket-tls' or 'policy' in config or len(payloads) != 1
            or payloads[0]['protocol'] != 'vless' or 'address' not in payloads[0]['settings']
            or 'level' in payloads[0]['settings']):
        raise ValueError('EOF timing control requires the isolated VLESS client')
    payloads[0]['settings']['level'] = 1
    # AddApi supplies all four counters when the policy root is absent.
    # With a caller policy it supplies only inbound defaults. Keep the same
    # statistics as the baseline, including the calibrated UDP outbound.
    config['policy'] = {
        'levels': {'1': {'uplinkOnly': 2}},
        'system': {'statsInboundUplink': True, 'statsInboundDownlink': True,
                   'statsOutboundUplink': True, 'statsOutboundDownlink': True},
    }
    return config['policy']['levels']['1']['uplinkOnly']


@contextmanager
def start(core, underlay, transport, payload_server, *, tcp_eof_control=False, churn_peer_seconds=None):
    if tcp_eof_control and churn_peer_seconds is not None:
        raise ValueError('TCP and sustained UDP peer controls are mutually exclusive')
    case = next(case for case in protocol.CASES if case.name == transport and case.name in TRANSPORTS)
    with TemporaryDirectory(prefix='wintun-fixture-') as name, ExitStack() as owned:
        directory = Path(name)
        cert, pin = protocol.certificate(core)
        server_tls, client_tls = tls_contexts(directory, cert)
        origin = smoke.start_profile_server(owned, payload_server((protocol.LOOPBACK, 0), server_tls))
        origin_port = origin.server_address[1]
        reality_port = None
        if transport == VISION:
            reality_port = port_on(protocol.LOOPBACK)
            target = {'log': {'loglevel': 'warning'}, 'inbounds': [{
                'listen': protocol.LOOPBACK, 'port': reality_port, 'protocol': 'http',
                'streamSettings': protocol.transport('raw', {}, {'certificates': [cert]}, ['h2'])}],
                'outbounds': [{'protocol': 'blackhole'}]}
            owned.enter_context(protocol.core_process(core, directory, 'tls-decoy', target))
        peer_port = port_on(underlay)
        peer, client = protocol.peers(core, case, peer_port, 0, origin_port, cert, pin, reality_port)
        # Windows binds the candidate outbound to its checked underlay; the
        # local VLESS peer listens on that address. Its restricted Freedom
        # inbound path still forwards solely to the private loopback origin.
        peer['inbounds'][0]['listen'] = underlay
        if tcp_eof_control:
            isolate_tcp_eof(peer, transport)
            origin.eof_control = peer['policy']['levels']['0']['uplinkOnly']
        if churn_peer_seconds is not None:
            peer = churn_peer(peer, transport, churn_peer_seconds)
            origin.churn_peer_seconds = peer['policy']['levels']['1']['uplinkOnly']
        outbound = client['outbounds'][0]
        outbound['settings']['address'] = underlay
        outbound['tag'] = 'payload'
        owned.enter_context(protocol.core_process(core, directory, 'vless-peer', peer))
        yield origin, client_tls, outbound
