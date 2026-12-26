#!/usr/bin/env python3
"""Install fixed public Apple SDK bytes in CI and verify them after runtime tests."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

from package_apple_core_preview import digest, git_bindings, safe_name, tree
from prepare_apple_classic_core import BALANCER_DIAGNOSTICS_INPUTS, IOS_UDP_INPUTS

ROOT = Path(__file__).resolve().parents[1]
HEAD = '05b40410badcd5f1b1b64cde2b06e45393fc3256'
PRODUCER_CHECKOUT = Path('build/apple-published-producer')
CORE_COMMIT = 'cb0b20ee851d7fd68a903756b0c6ae3cd6486349'
CORE_VERSION = '26.12.22'
REVISION = 'r1'
XHTTP_LISTENER_PATCH = 'third_party/xray-native-dns/xhttp_listener_lifetime_patch.py'
XHTTP_LISTENER_SOURCE_SHA256 = 'a2127bcebcf384111d072737d0d51c953e019ed917f797786faa602f82821566'
LIFETIME_SOURCE_SCOPES = {
    'classic_dns': 'third_party/xray-native-dns/classic_lifetime_patch.py',
    'xhttp_h3_dial': 'third_party/xray-native-dns/h3_lifetime_patch.py',
    'xdrive_services': 'third_party/xray-native-dns/xdrive_lifetime_patch.py',
    'geodata_updater': 'third_party/xray-native-dns/geodata_lifetime_patch.py',
    'xhttp_h2_listener_cleanup': XHTTP_LISTENER_PATCH,
}
DARWIN_BINDING_PATCH = 'third_party/xray-native-dns/darwin_interface_bind_patch.py'
RELEASE_INPUTS = (
    'third_party/xray-native-dns/observatory_lifetime_patch.py',
    'third_party/xray-native-dns/tcp_dns_lifetime_patch.py',
    'third_party/xray-native-dns/ws_tls_lifetime_patch.py',
    'third_party/xray-mobile/desktop_vpn_memory.go',
)
PINS = {
    'ios': {'zip': 'c27965bf3b899bbaeb3873dcd6d982f3e615391d8088d073c0a4f003c6ff589c',
            'manifest': '562cee348cec0c7698f5b1cf54c8677c1631bd8fb8eff3c96ee8ac28b55ba48f'},
    'macos': {'zip': 'e5d778e113115835d272fe8a0343aa3c76a2b3bfbe4518d01a71a6643389f78e',
              'manifest': 'ef2b7c3c644562deb0754dd4d1447bdda1075cc6ae1480d2126809864c844dfe'},
}
PATHS = {
    'ios': {'package': 'ios/flutter_vless/Package.swift', 'framework': 'ios/XRay.xcframework'},
    'macos': {'package': 'packages/flutter_vless_macos/macos/flutter_vless_macos/Package.swift',
              'framework': 'packages/flutter_vless_macos/macos/XRay.xcframework'},
}


def verify_archive(platform, archive, manifest):
    if digest(archive) != PINS[platform]['zip'] or digest(manifest) != PINS[platform]['manifest']:
        raise ValueError('Published Apple archive or manifest checksum differs')
    document = json.loads(manifest.read_text())
    expected = dict(success=True, platform=platform, head=HEAD, release_version=CORE_VERSION, runtime_revision=REVISION,
                    core_commit=CORE_COMMIT, archive='XRay.xcframework.zip', archive_sha256=PINS[platform]['zip'])
    if any(document.get(k) != v for k, v in expected.items()) or document.get('success') is not True \
            or any(type(document.get(k)) is not int or document[k] != 1 for k in
                   ['routing_capability_expected', 'darwin_interface_binding_capability_expected',
                    'balancer_diagnostics_capability_expected']):
        raise ValueError('Published Apple source identity or capability metadata differs')
    sources = document.get('source_sha256')
    required_sources = [*LIFETIME_SOURCE_SCOPES.values(), DARWIN_BINDING_PATCH, *RELEASE_INPUTS,
                        *BALANCER_DIAGNOSTICS_INPUTS]
    if platform == 'ios':
        required_sources += list(IOS_UDP_INPUTS)
        capability = document.get('ios_udp_capability_expected')
        exports = document.get('strong_exports')
        slices = {'ios-arm64/arm64', 'ios-arm64_x86_64-simulator/arm64', 'ios-arm64_x86_64-simulator/x86_64'}
        if type(capability) is not int or capability != 1 or not isinstance(exports, dict) or set(exports) != slices:
            raise ValueError('Missing iOS packet tunnel UDP capability or slice')
        for symbols in exports.values():
            for symbol in ('XRayEnablePacketTunnelUDPV1', 'flv_udp_receiver_v1'):
                line = symbols.get(symbol) if isinstance(symbols, dict) else None
                if not isinstance(line, str) or not line.endswith(' _' + symbol) or 'external' not in line \
                        or re.search(r'weak|undefined', line, re.I):
                    raise ValueError('Missing iOS packet tunnel UDP export')
    elif 'ios_udp_capability_expected' in document:
        raise ValueError('Unexpected packet tunnel UDP capability for macOS')
    if not isinstance(sources, dict) or any(not isinstance(sources.get(name), str)
            or not re.fullmatch('[0-9a-f]{64}', sources[name]) for name in required_sources) \
            or document.get('xhttp_listener_cleanup_applied') is not True \
            or document.get('xhttp_listener_cleanup_patch_sha256') != sources[XHTTP_LISTENER_PATCH] \
            or document.get('xhttp_listener_cleanup_source_sha256') != XHTTP_LISTENER_SOURCE_SHA256 \
            or document.get('go_version') != 'go1.27.5' \
            or document.get('root_ca_filter_toolchain_minimum') != 'go1.27.3' \
            or type(document.get('h2buf_cap_kib')) is not int or document['h2buf_cap_kib'] != 128:
        raise ValueError('Published Apple listener cleanup or qualified lifetime source binding differs')
    files = document['framework_sha256']
    if not files: raise ValueError('Published Apple file map is empty')
    for name in files: safe_name(name)
    with zipfile.ZipFile(archive) as packed:
        if len(packed.infolist()) != len(files) or set(packed.namelist()) != {'XRay.xcframework/'+name for name in files}:
            raise ValueError('Published Apple archive file set differs')
        for name, expected_hash in files.items():
            value = hashlib.sha256()
            with packed.open('XRay.xcframework/'+name) as source:
                for block in iter(lambda: source.read(1024*1024), b''): value.update(block)
            if value.hexdigest() != expected_hash: raise ValueError('Published Apple archive file checksum differs')
    return document


def verify_preferred(root, platform, document):
    primary = root/PATHS[platform]['framework']
    preferred = (root/PATHS[platform]['package']).parent/'XRay.xcframework'
    if preferred.is_symlink():
        if preferred.resolve() != primary.resolve():
            raise ValueError('Preferred Apple SDK alias targets a foreign cache')
    elif preferred.exists() and tree(preferred) != document['framework_sha256']:
        raise ValueError('Preferred package-local cached Apple SDK differs')


def verify_installed(root, platform, document):
    if tree(root/PATHS[platform]['framework']) != document['framework_sha256']:
        raise ValueError('Installed Apple SDK differs from published bytes')
    verify_preferred(root, platform, document)


def verify_producer(root, bindings):
    """Check released SDK inputs against the checkout used to build them."""
    producer = root/PRODUCER_CHECKOUT
    checkout, revision = subprocess.check_output(
        ['git', 'rev-parse', '--show-toplevel', 'HEAD'], cwd=producer, text=True, timeout=30,
    ).splitlines()
    if Path(checkout).resolve() != producer.resolve() or revision != HEAD:
        raise ValueError('Published Apple SDK producer checkout differs')
    git_bindings(producer, HEAD, bindings)


def install(root, platform, archive, manifest):
    document = verify_archive(platform, archive, manifest)
    package = (root/PATHS[platform]['package']).read_text()
    if re.findall(r'let xrayReleaseTag = "([^"]+)"', package) != [f'xray-{platform}-v{CORE_VERSION}-{REVISION}'] \
            or re.findall(r'let xrayChecksum = "([0-9a-f]{64})"', package) != [PINS[platform]['zip']]:
        raise ValueError('SwiftPM public SDK pins differ')
    verify_producer(root, document['source_sha256'])
    verify_preferred(root, platform, document)
    destination = root/PATHS[platform]['framework']
    if destination.is_symlink(): raise ValueError('Apple SDK destination must be a real directory')
    with tempfile.TemporaryDirectory(prefix='published-apple-', dir=archive.parent) as folder:
        with zipfile.ZipFile(archive) as packed: packed.extractall(folder)
        extracted = Path(folder)/'XRay.xcframework'
        if tree(extracted) != document['framework_sha256']: raise ValueError('Extracted Apple SDK differs')
        if destination.exists(): shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(extracted, destination)
    verify_installed(root, platform, document)
    result = dict(success=True, platform=platform, runtime_source='published', tag=f'xray-{platform}-v{CORE_VERSION}-{REVISION}',
                  producer_head=HEAD, core_commit=CORE_COMMIT, archive_sha256=PINS[platform]['zip'],
                  manifest_sha256=PINS[platform]['manifest'], framework_sha256=document['framework_sha256'],
                  xhttp_listener_cleanup_applied=True,
                  xhttp_listener_cleanup_patch_sha256=document['xhttp_listener_cleanup_patch_sha256'],
                  xhttp_listener_cleanup_source_sha256=document['xhttp_listener_cleanup_source_sha256'],
                  verified_derived_lifetime_scope=list(LIFETIME_SOURCE_SCOPES),
                  runtime_checks_pending=True)
    output = root/'build/published_apple_runtime'/platform; output.mkdir(parents=True, exist_ok=True)
    (output/'result.json').write_text(json.dumps(result, indent=2)+'\n')
    return result


def finish(root, platform):
    output = root/'build/published_apple_runtime'/platform
    document = verify_archive(platform, output/'XRay.xcframework.zip', output/'manifest.json')
    verify_producer(root, document['source_sha256'])
    verify_installed(root, platform, document)
    log_path = root/f'build/{platform}_privacy_runtime_probe/runtime.log'; log = log_path.read_text()
    markers = ['RUNTIME='+CORE_VERSION, 'APPLE_GEODATA_LIFETIME_CAPABILITY_PASS=1', 'APPLE_XDRIVE_LIFETIME_CAPABILITY_PASS=2',
               'APPLE_DARWIN_INTERFACE_BIND_CAPABILITY_PASS=1', 'APPLE_FAKEDNS_SDK_PASS=2', 'APPLE_DNS_DATA_MAPS_SDK_PASS=2',
               'NATIVE_ROUTING_RUNTIME_PASS=0', 'NATIVE_ROUTING_RUNTIME_PASS=1', 'NATIVE_ROUTING_RUNTIME_DRAIN_PASS',
               'APPLE_BALANCER_DIAGNOSTICS_SDK_PASS=3']
    if any(log.splitlines().count(marker) != 1 for marker in markers):
        raise ValueError('Published Apple runtime capability or routing proof is incomplete')
    result = json.loads((output/'result.json').read_text())
    result.update(runtime_checks_pending=False, post_test_framework_unchanged=True,
                  actual_version=CORE_VERSION, actual_capabilities={'geodata': 1, 'xdrive': 2, 'darwin_binding': 1},
                  runtime_log_sha256=digest(log_path), runtime_markers=markers,
                  optional_skip_lines=[line for line in log.splitlines() if 'SKIP' in line])
    (output/'result.json').write_text(json.dumps(result, indent=2)+'\n')
    return result


def argument_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-installed', action='store_true')
    parser.add_argument('--platform', choices=['all', 'ios', 'macos'], default='all',
                        help='Select one SDK for a platform-only CI job; default checks both.')
    return parser


def selected_platforms(platform):
    if platform == 'all':
        return ['ios', 'macos']
    if platform in PATHS:
        return [platform]
    raise ValueError('Unknown Apple SDK platform')


def main():
    parser = argument_parser()
    args = parser.parse_args()
    if sys.platform != 'darwin' or os.environ.get('GITHUB_ACTIONS') != 'true':
        parser.error('Public SDK installation and runtime qualification run only on macOS CI')
    for platform in selected_platforms(args.platform):
        output = ROOT/'build/published_apple_runtime'/platform
        if args.verify_installed:
            result = finish(ROOT, platform)
        else:
            output.mkdir(parents=True, exist_ok=False)
            for name, limit in [('XRay.xcframework.zip', 512*1024*1024), ('manifest.json', 2*1024*1024)]:
                url = f'https://github.com/XIIIFOX/flutter_vless/releases/download/xray-{platform}-v{CORE_VERSION}-{REVISION}/{name}'
                with urllib.request.urlopen(url, timeout=45) as response, (output/name).open('xb') as target:
                    count = 0
                    while block := response.read(1024*1024):
                        count += len(block)
                        if count > limit: raise ValueError('Public Apple download exceeds bound')
                        target.write(block)
            # Example can link the checked-in SDK before a download. Catch stale
            # bundles before the installer replaces them with the published bytes.
            document = verify_archive(platform, output/'XRay.xcframework.zip', output/'manifest.json')
            verify_installed(ROOT, platform, document)
            result = install(ROOT, platform, output/'XRay.xcframework.zip', output/'manifest.json')
        print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
