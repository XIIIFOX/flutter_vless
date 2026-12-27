#!/usr/bin/env python3
"""Cold Example VPN consent and reconnect on a dedicated English API 35 emulator.

Install a fresh ordinary Example APK without pre-granting permissions. Put adb on
PATH, then run this script with --serial emulator-N --avd NAME. It uses only the
Example UI, Android's real consent dialogs and a loopback-only VLESS TCP fixture.
No emulator creation, permission overrides, app data resets or host VPN changes.
"""
import argparse
import json
import re
import secrets
import shlex
import socket
import socketserver
import subprocess
import threading
import time
import uuid
import xml.etree.ElementTree as ET

APP = 'com.example.flutter_vless_example'
VPN = 'com.android.vpndialogs'
NOTIFICATIONS = {'com.android.permissioncontroller', 'com.google.android.permissioncontroller'}
TARGET = '192.0.2.99'
PORT = 18083


def require(value, message):
    if not value:
        raise RuntimeError(message)


class Peer(socketserver.StreamRequestHandler):
    """Accept one controlled VLESS destination. Never dial the requested address."""

    def handle(self):
        self.connection.settimeout(5)
        try:
            if self.rfile.read(17) != b'\x00' + self.server.identity.bytes:
                return
            # No addons, TCP, two-byte port, IPv4 and the test-only destination.
            if self.rfile.read(9) != b'\x00\x01' + PORT.to_bytes(2, 'big') + b'\x01' + socket.inet_aton(TARGET):
                return
            if self.rfile.read(len(self.server.upload)) != self.server.upload:
                return
            self.server.verified_at = time.monotonic()
            self.wfile.write(b'\x00\x00' + self.server.download)
        except OSError:
            return


def profile(peer):
    return json.dumps({
        'inbounds': [],
        'outbounds': [
            {'protocol': 'blackhole', 'tag': 'deny'},
            {'protocol': 'vless', 'tag': 'test', 'settings': {
                'address': '10.0.2.2', 'port': peer.server_address[1],
                'id': str(peer.identity), 'encryption': 'none'}},
        ],
        'routing': {'rules': [{'type': 'field', 'network': 'tcp', 'ip': [TARGET + '/32'],
                                'port': str(PORT), 'outboundTag': 'test'}]},
    }, separators=(',', ':'))


def label(node):
    return (node.get('content-desc') or node.get('text') or '').strip()


def one(nodes):
    require(len(nodes) == 1, 'Expected one matching UI element')
    return nodes[0]


class Emulator:
    def __init__(self, serial, avd):
        require(re.fullmatch(r'emulator-[0-9]+', serial), 'A dedicated emulator serial is required')
        self.serial = serial
        require(self.adb('emu', 'avd', 'name').splitlines()[0] == avd and
                self.shell('getprop ro.kernel.qemu') == '1' and
                self.shell('getprop ro.build.version.sdk') == '35', 'Wrong AVD or Android image')
        require(not re.search(r'\btun\d+:', self.shell('ip addr show')), 'Another VPN is active')
        require(not self.shell('pidof ' + APP + ' || true'), 'Expected a cold Example launch')

    def adb(self, *args, **kwargs):
        return subprocess.check_output(['adb', '-s', self.serial, *args],
                                       timeout=30, text=True, **kwargs).strip()

    def shell(self, command, **kwargs):
        return self.adb('shell', '-T', command, **kwargs)

    def nodes(self, owners):
        # Wait for the next window instead of repeating a tap during a slow transition.
        deadline = time.monotonic() + 15
        while True:
            focus = self.shell('dumpsys window | grep mCurrentFocus')
            if any(package + '/' in focus for package in owners):
                break
            require(time.monotonic() < deadline, 'Expected window did not gain focus')
            time.sleep(.1)
        raw = self.adb('shell', '-tt', 'uiautomator dump /dev/tty')
        tree = ET.fromstring(raw[raw.index('<?xml'):raw.index('</hierarchy>') + len('</hierarchy>')])
        nodes = list(tree.iter('node'))
        require(nodes and nodes[0].get('package') in owners, 'Unexpected foreground UI')
        return [n for n in nodes if n.get('package') == nodes[0].get('package')]

    def focus(self, package):
        require(package + '/' in self.shell('dumpsys window | grep mCurrentFocus'), 'Foreground changed')

    def tap(self, node):
        x, y, right, bottom = map(int, re.findall('[0-9]+', node.get('bounds')))
        require(right > x and bottom > y and node.get('enabled') == 'true', 'Disabled UI element')
        self.focus(node.get('package'))
        start = time.monotonic()
        self.shell(f'input tap {(x + right) // 2} {(y + bottom) // 2}')
        return start

    def button(self, nodes, text):
        return self.tap(one([n for n in nodes if n.get('clickable') == 'true' and label(n) == text]))

    def enter_config(self, config):
        launch = self.shell('am start -W -n ' + APP + '/.MainActivity')
        require('LaunchState: COLD' in launch, 'Expected a cold Activity launch')
        nodes = self.nodes({APP})
        self.tap(one([n for n in nodes if n.get('class') == 'android.widget.EditText' and n.get('text') == '{}']))
        require(any(n.get('class') == 'android.widget.EditText' and n.get('focused') == 'true'
                    for n in self.nodes({APP})), 'Configuration field is not focused')
        self.focus(APP)
        self.shell('input keyevent KEYCODE_MOVE_END KEYCODE_DEL KEYCODE_DEL KEYCODE_FORWARD_DEL KEYCODE_FORWARD_DEL')
        require(any(n.get('class') == 'android.widget.EditText' and not n.get('text')
                    for n in self.nodes({APP})), 'Could not clear the default configuration')
        for offset in range(0, len(config), 40):
            self.focus(APP)
            self.shell('sh', input='input text ' + shlex.quote(config[offset:offset + 40]) + '\n')
        for _ in range(5):
            nodes = self.nodes({APP})
            if any(n.get('text') == config for n in nodes):
                break
        else:
            raise RuntimeError('Generated profile differs from editor text')
        if 'mInputShown=true' in self.shell('dumpsys input_method | grep mInputShown || true'):
            self.focus(APP)
            self.shell('input keyevent BACK')

    def consent(self, notifications, *, grant=True):
        # Denying notifications must not deny VPN access.
        action = f'com.android.permissioncontroller:id/permission_{notifications}_button'
        for owners, prompt, resource in (
            (NOTIFICATIONS, 'notifications', action),
            ({VPN}, 'vpn', 'android:id/button1' if grant else 'android:id/button2'),
        ):
            if owners == NOTIFICATIONS and notifications == 'already_allowed':
                continue
            nodes = self.nodes(owners)
            text = ' '.join(map(label, nodes))
            require('flutter_vless_example' in text and prompt in text.lower(), 'Unexpected consent dialog')
            start = self.tap(one([n for n in nodes if n.get('resource-id') == resource]))
        return start

    def decline_vpn(self):
        self.button(self.nodes({APP}), 'Connect')
        self.consent('allow', grant=False)
        nodes = self.nodes({APP})
        require(any(label(n) == 'Connect' for n in nodes) and
                any(label(n).startswith('DISCONNECTED\n') for n in nodes),
                'Declining VPN consent did not return Example to idle')
        # The snackbar moves the floating action button. Re-read its bounds
        # only after the denial has disappeared before testing an explicit retry.
        deadline = time.monotonic() + 10
        while any('permission denied' in label(n).lower() for n in nodes):
            require(time.monotonic() < deadline, 'Permission error did not clear')
            nodes = self.nodes({APP})
        require(not re.search(r'\btun\d+:', self.shell('ip addr show')),
                'Found an unexpected VPN after declining consent')

    def wait_for_tun(self, expected):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            if ('26.26.26.1/' in self.shell('ip -4 addr show')) == expected:
                return
            time.sleep(.1)
        raise RuntimeError('Example TUN did not reach the expected state')

    def cycle(self, peer, notifications=None):
        peer.verified_at = None
        peer.upload = secrets.token_hex(256).encode()
        peer.download = secrets.token_hex(4096).encode()
        start = self.button(self.nodes({APP}), 'Connect')
        if notifications:
            start = self.consent(notifications)
        self.wait_for_tun(True)
        tun_ms = round((time.monotonic() - start) * 1000)
        # The interface can appear before Android routes the shell UID through it.
        deadline = time.monotonic() + 5
        while not re.search(r' dev tun\d+ .*src 26\.26\.26\.1 ', self.shell('ip route get ' + TARGET)):
            require(time.monotonic() < deadline, 'Shell UID not routed into the Example VPN')
            time.sleep(.05)
        route_ms = round((time.monotonic() - start) * 1000)
        # A different UID initiates one request, with no second Connect or retry.
        response = self.shell(f'nc -w 5 -W 5 {TARGET} {PORT}', input=peer.upload.decode())
        require(peer.verified_at is not None and response.encode() == peer.download,
                'First VLESS stream did not return the challenge')
        traffic_ms = round((time.monotonic() - start) * 1000)
        nodes = self.nodes({APP})
        require(any(label(n).startswith('CONNECTED\n') for n in nodes), 'Example did not publish CONNECTED')
        self.button(nodes, 'Disconnect')
        self.wait_for_tun(False)
        nodes = self.nodes({APP})
        require(any(label(n) == 'Connect' for n in nodes) and
                any(label(n).startswith('DISCONNECTED\n') for n in nodes), 'Example did not return to idle')
        return {'from': 'vpn_consent_tap' if notifications else 'reconnect_tap',
                'notifications': notifications or 'no_dialog',
                'tun_observed_ms': tun_ms, 'uid_route_observed_ms': route_ms,
                'peer_verified_ms': round((peer.verified_at - start) * 1000),
                'traffic_verified_ms': traffic_ms,
                'upload_bytes': len(peer.upload), 'download_bytes': len(peer.download)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--serial', required=True)
    parser.add_argument('--avd', required=True)
    parser.add_argument('--notifications', choices=('allow', 'deny'), default='deny')
    parser.add_argument('--deny-vpn-first', action='store_true',
                        help='Decline VPN consent, then test explicit retry with --notifications allow')
    args = parser.parse_args()
    if args.deny_vpn_first and args.notifications != 'allow':
        parser.error('Use --notifications allow with --deny-vpn-first')
    emulator = Emulator(args.serial, args.avd)
    with socketserver.ThreadingTCPServer(('127.0.0.1', 0), Peer) as peer:
        peer.identity = uuid.uuid4()
        thread = threading.Thread(target=peer.serve_forever, daemon=True)
        thread.start()
        try:
            emulator.enter_config(profile(peer))
            if args.deny_vpn_first:
                emulator.decline_vpn()
            notification = 'already_allowed' if args.deny_vpn_first else args.notifications
            results = [emulator.cycle(peer, notification), emulator.cycle(peer)]
            print(json.dumps(results, indent=2))
        finally:
            peer.shutdown()
            thread.join()
            emulator.shell('am force-stop ' + APP)


if __name__ == '__main__':
    main()
