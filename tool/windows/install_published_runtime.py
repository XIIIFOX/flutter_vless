#!/usr/bin/env python3
"""Install and probe one fixed public Windows runtime; never build or repackage it."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import re
import subprocess
import sys
import urllib.request
import zipfile

from package_managed_runtime import capabilities

TAG = 'xray-windows-v26.12.22-r1'
ARCHIVE = 'Xray-windows-managed-64.zip'
ZIP_SHA256 = 'ac122dae05eac8bab93c932507189fc2601606e306d8c77e0b90cfe89f42045f'
CORE_SHA256 = 'b91586a41b30c025300482467aa252db980a0e85e1781a6de21f0140c8d1bfc5'
MANIFEST_SHA256 = '9e794e0e26f793dc5f45adfe711ce5fa8c5a7f3170f8b307b54f5294933cb59a'
PRODUCER_HEAD = '05b40410badcd5f1b1b64cde2b06e45393fc3256'
CORE_COMMIT = 'cb0b20ee851d7fd68a903756b0c6ae3cd6486349'
LIFETIME_PATCH_SCOPE = ['classic_dns', 'xhttp_h3_dial', 'xdrive_services', 'geodata_updater', 'xhttp_h2_listener_cleanup']
XHTTP_PATCH = 'third_party/xray-native-dns/xhttp_listener_lifetime_patch.py'
XHTTP_PATCH_SHA256 = '7ec90af2653c83085e5d0c0fd69d16a433f2cfdf81b52a145f0c912036508e4f'
XHTTP_SOURCE_SHA256 = 'd5d71ee1674d846969612c45e38f84dfbe3936afce4926acbeacbf6d97ee6e6e'
PROBE_PATCH = 'third_party/xray-native-dns/observatory_lifetime_patch.py'
PROBE_PATCH_SHA256 = 'b65a6ff35bc569540369ecb2e86e5ee4efa7d4c75ec534be809f20f42909b404'
FILES = {'xray.exe', 'geoip.dat', 'geosite.dat', 'LICENSE.xray-core'}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verify(archive, manifest):
    if sha(archive) != ZIP_SHA256 or sha(manifest) != MANIFEST_SHA256:
        raise ValueError('Published archive or manifest checksum differs')
    document = json.loads(manifest)
    expected = dict(success=True, head=PRODUCER_HEAD, platform='windows-amd64', core='26.12.22',
                    core_version='v1.260327.1-0.20261222153708-cb0b20ee851d',
                    module_sum='h1:fKiNm8MvviHMyYHbkBGort9bV0C5zzbIeDYP7h1Inaw=', go_version='go1.27.5',
                    core_commit=CORE_COMMIT, runtime_revision='26.12.22-r1',
                    archive=ARCHIVE, archive_sha256=ZIP_SHA256)
    capability = document.get('capabilities', {})
    balancer = document.get('balancer_diagnostics_capabilities', {})
    if any(document.get(k) != v for k, v in expected.items()) or document.get('success') is not True \
            or capability != {'stage': 'capabilities', 'code': 0, 'managed_service_lifetimes': 7} \
            or type(capability.get('code')) is not int or type(capability.get('managed_service_lifetimes')) is not int:
        raise ValueError('Published manifest identity or capabilities differ')
    if balancer != {'stage': 'capabilities', 'code': 0, 'capability': 1} \
            or type(balancer.get('code')) is not int or type(balancer.get('capability')) is not int:
        raise ValueError('Published manifest balancer capability differs')
    if document.get('lifetime_patch_scope') != LIFETIME_PATCH_SCOPE \
            or document.get('xhttp_listener_cleanup_applied') is not True \
            or document.get('xhttp_listener_cleanup_patch_sha256') != XHTTP_PATCH_SHA256 \
            or document.get('xhttp_listener_cleanup_source_sha256') != XHTTP_SOURCE_SHA256 \
            or not isinstance(document.get('source_sha256'), dict) \
            or document['source_sha256'].get(XHTTP_PATCH) != XHTTP_PATCH_SHA256:
        raise ValueError('Published XHTTP listener cleanup provenance differs')
    if document['source_sha256'].get(PROBE_PATCH) != PROBE_PATCH_SHA256:
        raise ValueError('Published leastPing probe cleanup provenance differs')
    with zipfile.ZipFile(io.BytesIO(archive)) as packed:
        if len(packed.infolist()) != len(FILES) or set(packed.namelist()) != FILES \
                or sum(row.file_size for row in packed.infolist()) > 256 * 1024 * 1024:
            raise ValueError('Published archive file set differs')
        files = {name: packed.read(name) for name in FILES}
    if document.get('files_sha256') != {name: sha(data) for name, data in files.items()} \
            or sha(files['xray.exe']) != CORE_SHA256:
        raise ValueError('Published extracted file checksums differ')
    data = files['xray.exe']; offset = int.from_bytes(data[60:64], 'little')
    if data[:2] != b'MZ' or data[offset:offset+6] != b'PE\0\0\x64\x86':
        raise ValueError('Published Core is not an AMD64 PE image')
    return document, files


def install(directory, archive, manifest):
    if sys.platform != 'win32':
        raise ValueError('Published runtime execution is restricted to Windows CI')
    directory = Path(directory)
    if directory.is_symlink() or (directory/'published-runtime-results.json').exists():
        raise ValueError('Published acceptance requires an owned fresh output')
    document, files = verify(archive, manifest)
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in files.items(): (directory/name).write_bytes(data)
    (directory/'published-runtime-manifest-results.json').write_bytes(manifest)
    executable = directory/'xray.exe'
    child = subprocess.run([str(executable), 'version'], capture_output=True, timeout=10, check=True)
    if len(child.stdout) > 4096 or child.stderr or not re.match(rb'^Xray 26\.12\.22 \(', child.stdout):
        raise ValueError('Published runtime version differs')
    actual = capabilities(executable)
    balancer = capabilities(executable, 'native-balancer')
    if any(sha((directory/name).read_bytes()) != sha(data) for name, data in files.items()):
        raise ValueError('Published files changed during probes')
    result = dict(success=True, runtime_source='published', tag=TAG, archive_sha256=ZIP_SHA256,
                  core_sha256=CORE_SHA256, manifest_sha256=MANIFEST_SHA256,
                  producer_head=PRODUCER_HEAD, lifetime_patch_scope=document['lifetime_patch_scope'],
                  xhttp_listener_cleanup_applied=True,
                  xhttp_listener_cleanup_patch_sha256=document['xhttp_listener_cleanup_patch_sha256'],
                  xhttp_listener_cleanup_source_sha256=document['xhttp_listener_cleanup_source_sha256'],
                  actual_version=child.stdout.decode().splitlines()[0], capabilities=actual,
                  balancer_diagnostics_capabilities=balancer)
    (directory/'published-runtime-results.json').write_text(json.dumps(result, indent=2)+'\n')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    args = parser.parse_args()
    if sys.platform != 'win32': parser.error('This probe runs only on Windows CI')
    def download(name, limit):
        with urllib.request.urlopen(f'https://github.com/XIIIFOX/flutter_vless/releases/download/{TAG}/{name}', timeout=45) as response:
            data = response.read(limit + 1)
        if len(data) > limit: raise ValueError('Published download exceeds its bound')
        return data
    print(json.dumps(install(args.directory, download(ARCHIVE, 256*1024*1024),
                             download('manifest.json', 2*1024*1024)), indent=2))
