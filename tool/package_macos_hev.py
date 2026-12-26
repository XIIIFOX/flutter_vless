#!/usr/bin/env python3
"""Combine two native HEV builds from the same checkout into a SwiftPM binary."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import zipfile

from package_apple_core_preview import digest, git_bindings, tree

ROOT = Path(__file__).resolve().parents[1]
PATCHES = ROOT / 'third_party/hev-macos-candidate'
RELEASE = 'hev-macos-v2.15.0-r2'
# The separate vendored Apple build also applies three UDP recovery patches.
# Only the inputs that the original r2 producer actually applies belong here.
R2_PATCHES = {
    'hev-tunnel.patch', 'hev-socks5-core.patch', 'hev-mtu4000-capability.patch',
    'hev-stats-atomic.patch', 'hev-session-buffers.patch', 'hev-tcp-nodelay.patch',
}
LIBRARY = 'libhev-socks5-tunnel.a'
NOTICES = 'THIRD_PARTY_NOTICES.txt'
ARCHES = ('arm64', 'x86_64')


def native_checks(directory):
    markers = {
        'stack.log': 'PASS bounded HEV session stack',
        'stats.log': 'PASS independent counters and reset after writer stop',
        'packets.log': 'PASS macOS shipped HEV: IPv4 TCP bulk, IPv6 TCP/UDP over IPv4 proxy, clean shutdown',
    }
    results = {}
    for name, marker in markers.items():
        path = directory / name
        if marker not in path.read_text().splitlines():
            raise ValueError('Missing native HEV verification in ' + name)
        results[name] = digest(path)
    return results


def check_patch_receipt(receipt, patches):
    if not R2_PATCHES.issubset(p.name for p in patches):
        raise ValueError('The r2 release requires the session buffer and TCP patches')
    for patch in patches:
        if receipt.count(digest(patch) + '  ' + patch.name) != 1:
            raise ValueError('Missing or mismatched patch: ' + patch.name)


def package(inputs, destination, head):
    patches = [PATCHES / name for name in sorted(R2_PATCHES)]
    sources = [ROOT / p for p in ('.github/workflows/apple-runtime-build.yml', 'tool/package_macos_hev.py',
                                   'tool/build_macos_hev_candidate.sh', 'tool/check_macos_hev_stack.sh',
                                   'tool/test_macos_hev_atomic_stats.py', 'tool/test_macos_packet_bridge.sh',
                                   'tool/fixtures/macos_packet_bridge_probe.swift', 'tool/run_apple_runtime_probe.py',
                                   'packages/flutter_vless_macos/macos/flutter_vless_macos/Sources/'
                                   'flutter_vless_macos_tunnel_support/TunnelPacketBridge.swift')]
    sources.extend([PATCHES / 'module.modulemap', *patches])
    checksums = {p.relative_to(ROOT).as_posix(): digest(p) for p in sources}
    git_bindings(ROOT, head, checksums)
    slices = []
    receipts = {}
    checks = {}
    for arch in ARCHES:
        directory = inputs / ('hev-slice-' + arch)
        receipt = (directory / 'build-info.txt').read_text().splitlines()
        if receipt[0] != head or arch not in receipt:
            raise ValueError('Unexpected checkout or architecture: ' + arch)
        check_patch_receipt(receipt, patches)
        for name in (NOTICES, 'slice/Headers/module.modulemap',
                     'slice/Headers/hev-socks5-tunnel.h', 'slice/' + LIBRARY):
            if digest(directory / name) + '  ' + name not in receipt:
                raise ValueError('Different build output: ' + name)
        native = directory / 'slice' / LIBRARY
        actual = subprocess.check_output(['xcrun', 'lipo', '-archs', native], text=True)
        if actual.split() != [arch]:
            raise ValueError('Invalid native library: ' + arch)
        slices.append(native)
        receipts[arch] = receipt
        checks[arch] = native_checks(directory)

    headers = slices[0].parent / 'Headers'
    notices = slices[0].parents[1] / NOTICES
    if (tree(headers) != tree(slices[1].parent / 'Headers')
            or digest(notices) != digest(slices[1].parents[1] / NOTICES)
            or digest(headers / 'module.modulemap') != digest(PATCHES / 'module.modulemap')):
        raise ValueError('HEV headers or notices differ')

    destination.mkdir(parents=True)
    archive = destination / 'HevSocks5Tunnel.xcframework.zip'
    with tempfile.TemporaryDirectory() as tmp:
        universal = Path(tmp) / LIBRARY
        framework = Path(tmp) / 'HevSocks5Tunnel.xcframework'
        subprocess.run(['xcrun', 'lipo', '-create', *slices, '-output', universal], check=True)
        for arch, native in zip(ARCHES, slices):
            recovered = Path(tmp) / (arch + '.a')
            subprocess.run(['xcrun', 'lipo', universal, '-thin', arch, '-output', recovered], check=True)
            if digest(recovered) != digest(native):
                raise ValueError('Packaged HEV differs from the tested slice: ' + arch)
        subprocess.run(['xcodebuild', '-create-xcframework', '-library', universal,
                        '-headers', headers, '-output', framework], check=True)
        if digest(framework / 'macos-arm64_x86_64' / LIBRARY) != digest(universal):
            raise ValueError('Invalid XCFramework layout')
        shutil.copyfile(notices, framework / NOTICES)
        files = tree(framework)
        with zipfile.ZipFile(archive, 'x') as packed:
            for path in sorted(files):
                entry = zipfile.ZipInfo(framework.name + '/' + path, (2000, 1, 1, 0, 0, 0))
                entry.external_attr = 0o100644 << 16
                packed.writestr(entry, (framework / path).read_bytes(), zipfile.ZIP_DEFLATED)
    manifest = dict(head=head, tag=RELEASE, platform='macos', architectures=ARCHES, archive=archive.name,
                    archive_sha256=digest(archive), source_sha256=checksums,
                    framework_sha256=files, native_builds=receipts, native_check_sha256=checks)
    (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    (destination / 'SHA256SUMS').write_text(manifest['archive_sha256'] + '  ' + archive.name + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--head', required=True)
    args = parser.parse_args()
    package(args.inputs.resolve(), args.output, args.head)
