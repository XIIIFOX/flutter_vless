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
LIBRARY = 'libhev-socks5-tunnel.a'
NOTICES = 'THIRD_PARTY_NOTICES.txt'
ARCHES = ('arm64', 'x86_64')


def package(inputs, destination, head):
    sources = [ROOT / '.github/workflows/apple-runtime-build.yml',
               ROOT / 'tool/package_macos_hev.py', ROOT / 'tool/build_macos_hev_candidate.sh',
               PATCHES / 'module.modulemap', *sorted(PATCHES.glob('*.patch'))]
    checksums = {p.relative_to(ROOT).as_posix(): digest(p) for p in sources}
    git_bindings(ROOT, head, checksums)
    slices = []
    receipts = {}
    for arch in ARCHES:
        directory = inputs / ('hev-slice-' + arch)
        receipt = (directory / 'build-info.txt').read_text().splitlines()
        if receipt[0] != head or arch not in receipt:
            raise ValueError('Unexpected checkout or architecture: ' + arch)
        for patch in PATCHES.glob('*.patch'):
            if digest(patch) + '  ' + patch.name not in receipt:
                raise ValueError('Different patch: ' + patch.name)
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
    manifest = dict(head=head, platform='macos', architectures=ARCHES, archive=archive.name,
                    archive_sha256=digest(archive), source_sha256=checksums,
                    framework_sha256=files, native_builds=receipts)
    (destination / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    (destination / 'SHA256SUMS').write_text(digest(archive) + '  ' + archive.name + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--inputs', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--head', required=True)
    args = parser.parse_args()
    package(args.inputs.resolve(), args.output, args.head)
