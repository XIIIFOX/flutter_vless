#!/usr/bin/env python3
import argparse
import hashlib
import json
import os
from pathlib import Path
import ssl
import subprocess

parser = argparse.ArgumentParser()
parser.add_argument('xray', type=Path)
parser.add_argument('output', type=Path)
args = parser.parse_args()
os.umask(0o077)
sni = 'ios.owned.fixture.invalid'
material = json.loads(subprocess.check_output([args.xray, 'tls', 'cert', '-domain', sni, '-name', sni, '-expire', '2h'], timeout=10))
certificate = material['certificate']
encoded = ssl.PEM_cert_to_DER_cert('\n'.join(certificate))
with args.output.open('x') as stream:
    json.dump({'certificate': certificate, 'key': material['key'], 'pin': hashlib.sha256(encoded).hexdigest()}, stream)
print('Prepared ephemeral owner-only certificate input')
