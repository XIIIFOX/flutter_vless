#!/usr/bin/env python3
"""Compare the HEV binary target resolved by SwiftPM with its pinned public archive."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile
import zipfile

from package_apple_core_preview import digest, tree


ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'ios/flutter_vless'
FRAMEWORK = 'HevSocks5Tunnel.xcframework'
# The adapter files, including its MIT license, are byte-for-byte copies of
# Tun2SocksKit 5.15.0 at 6cd93d0583db031d576ff1796f832f65f3aee06a.
ADAPTER = {
    'LICENSE': 'af7a2fe6fd77ac0f84ae84c3995dbb6ffe431afbcec5cc38f63de8a82591d6a8',
    'Sources/Tun2SocksKit/Tunnel.swift': '00c74fc4809e2f328cd2dd9d844bf9bf5c6c178b849049fdf95c08aac4d5a69b',
    'Sources/Tun2SocksKitC/Tun2SocksKitC.c': '909c50607a29630c8b3ba42ccb712816ced4a96ad97d346cab88e3b0ebfc02a2',
    'Sources/Tun2SocksKitC/Tun2SocksKitC.h': '11008be8b5729c47ca7cf64930519f5fc0d4a36ee8b9d453f137de2043a8e3fc',
    'Sources/Tun2SocksKitC/Tun2SocksKitC.modulemap': '4cd551aceb06582cc81ffa700789df2695b45524647f06251e2d00bce63b378e',
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('framework', type=Path)
    args = parser.parse_args()
    if tree(PACKAGE / 'Vendor/Tun2SocksKit') != ADAPTER:
        raise ValueError('Vendored Tun2SocksKit adapter differs from 5.15.0')
    document = json.loads(subprocess.check_output(
        ['swift', 'package', '--package-path', str(PACKAGE), 'dump-package'], text=True, timeout=60))
    target, = [entry for entry in document['targets'] if entry['name'] == 'HevSocks5Tunnel']
    if (target['type'] != 'binary' or not re.fullmatch(r'[0-9a-f]{64}', target['checksum']) or
            target['url'] != 'https://github.com/XIIIFOX/flutter_vless/releases/download/'
                             'hev-ios-v2.15.0-r1/HevSocks5Tunnel.xcframework.zip'):
        raise ValueError('Expected the pinned iOS HEV binary target')
    with tempfile.TemporaryDirectory() as tmp:
        archive = Path(tmp) / (FRAMEWORK + '.zip')
        subprocess.run(['curl', '--fail', '--location', '--retry', '3', '--max-time', '90',
                        '--silent', '--show-error', target['url'], '-o', archive], check=True)
        if digest(archive) != target['checksum']:
            raise ValueError('Public HEV archive differs from the SwiftPM checksum')
        with zipfile.ZipFile(archive) as packed:
            files = [entry for entry in packed.infolist() if not entry.is_dir()]
            if not all(entry.filename.startswith(FRAMEWORK + '/') for entry in files):
                raise ValueError('Unexpected public HEV archive layout')
            expected = {entry.filename[len(FRAMEWORK) + 1:]: hashlib.sha256(packed.read(entry)).hexdigest()
                        for entry in files}
            if len(expected) != len(files) or tree(args.framework) != expected:
                raise ValueError('Resolved HEV differs from the public iOS release')
    print('Verified iOS HEV from', target['url'], 'SHA-256', target['checksum'])


if __name__ == '__main__':
    main()
