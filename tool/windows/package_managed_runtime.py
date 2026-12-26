#!/usr/bin/env python3
"""Package a CI-qualified managed Windows Core; never publish it."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from package_apple_core_preview import digest, git_bindings, require_xhttp_listener_cleanup

ROOT = Path(__file__).resolve().parents[2]
CORE_VERSION = '26.12.22'
REVISION = f'{CORE_VERSION}-r1'
CORE_COMMIT = 'cb0b20ee851d7fd68a903756b0c6ae3cd6486349'
MODULE_VERSION = 'v1.260327.1-0.20261222153708-cb0b20ee851d'
MODULE_SUM = 'h1:fKiNm8MvviHMyYHbkBGort9bV0C5zzbIeDYP7h1Inaw='
GO_VERSION = 'go1.27.5'
MANAGED_TAGS = 'flutter_vless_vpn_routing_cli,flutter_vless_vpn_routing,flutter_vless_managed_service_lifetimes'
BALANCER_TAGS = f'{MANAGED_TAGS},flutter_vless_balancer_diagnostics,flutter_vless_balancer_diagnostics_cli'
BALANCER_INPUTS = (
    'third_party/xray-balancer-diagnostics/apply.py',
    'third_party/xray-balancer-diagnostics/overlay/app/dispatcher/balancer_diagnostics.go',
    'third_party/xray-balancer-diagnostics/overlay/main/native_balancer_cli.go',
    'third_party/xray-mobile/balancer_diagnostics.go',
    'third_party/xray-mobile/balancer_diagnostics_enabled.go',
    'third_party/xray-mobile/nativecli/balancer.go',
    'third_party/xray-mobile/nativecli/balancer_backend.go',
)


def capabilities(executable, command='native-services'):
    if sys.platform != 'win32':
        raise ValueError('Runtime execution is restricted to Windows CI')
    field, expected = {
        'native-services': ('managed_service_lifetimes', 7),
        'native-balancer': ('capability', 1),
    }[command]
    child = subprocess.run([str(executable), command, 'capabilities'],
                           capture_output=True, timeout=10, check=True)
    if len(child.stdout) > 4096 or child.stderr:
        raise ValueError('Unexpected capability output')
    value = json.loads(child.stdout)
    if value != {'stage': 'capabilities', 'code': 0, field: expected} \
            or type(value.get('code')) is not int or type(value.get(field)) is not int:
        raise ValueError(f'Unexpected {command} capability value')
    return value


def package(directory, producer_path, destination, head, repository=ROOT):
    directory, producer_path, destination, repository = map(Path, (directory, producer_path, destination, repository))
    if destination.exists() or destination.is_symlink() or producer_path.is_symlink():
        raise ValueError('A new package output and regular producer receipt are required')
    producer = json.loads(producer_path.read_text())
    if producer.get('core_commit') != CORE_COMMIT:
        raise ValueError('Managed release Core commit differs')
    if producer.get('core_module') != 'github.com/xtls/xray-core' \
            or producer.get('core_version') != MODULE_VERSION or producer.get('module_sum') != MODULE_SUM \
            or producer.get('go_version') != GO_VERSION or producer.get('cgo_enabled') is not False:
        raise ValueError('Managed release Core module or toolchain differs')
    producer_digest = digest(producer_path)
    required = ('success', 'source_snapshot_unchanged', 'module_cache_source_unchanged',
                'core_copy_unchanged', 'mobile_copy_unchanged', 'xdrive_lifetime_applied', 'geodata_lifetime_applied',
                'xhttp_listener_cleanup_applied')
    diagnostics = producer.get('tags') == BALANCER_TAGS
    expected_diagnostics = producer.get('balancer_diagnostics_capability_expected')
    if any(producer.get(k) is not True for k in required) \
            or (not diagnostics and producer.get('tags') != MANAGED_TAGS) \
            or producer.get('goos') != 'windows' or producer.get('goarch') != 'amd64' \
            or producer.get('lifetime_patch_scope') != ['classic_dns', 'xhttp_h3_dial', 'xdrive_services', 'geodata_updater', 'xhttp_h2_listener_cleanup']:
        raise ValueError('Incomplete managed Windows producer')
    sources = dict(producer['input_sha256'])
    if diagnostics:
        if type(expected_diagnostics) is not int or expected_diagnostics != 1 or not all(name in sources for name in BALANCER_INPUTS):
            raise ValueError('Incomplete balancer diagnostic producer')
    elif 'balancer_diagnostics_capability_expected' in producer:
        raise ValueError('Ordinary producer cannot claim balancer diagnostics')
    for name in ('tool/windows/package_managed_runtime.py', 'tool/windows/test_package_managed_runtime.py',
                 'tool/package_apple_core_preview.py',
                 '.github/workflows/windows-runtime.yml', 'tool/fixtures/xdrive-v26.10.29/LICENSE'):
        sources[name] = digest(repository/name)
    git_bindings(repository, head, sources)
    require_xhttp_listener_cleanup(producer, sources, Path(producer['core_source']),
                                   Path(producer['core_replacement']), repository)
    executable = directory/'xray.exe'
    if executable.is_symlink() or digest(executable) != producer.get('artifact_sha256'):
        raise ValueError('Selected Windows executable differs from its producer')
    data = executable.read_bytes()
    offset = int.from_bytes(data[60:64], 'little')
    if data[:2] != b'MZ' or data[offset:offset+6] != b'PE\x00\x00\x64\x86':
        raise ValueError('Expected an AMD64 Windows PE image')
    rows = json.loads((directory/'proxy-results.json').read_text())
    if not rows or any(row.get('passed') is not True for row in rows):
        raise ValueError('Windows routing and cleanup acceptance is incomplete')
    routed = {(row.get('host'), row.get('actual')) for row in rows
              if isinstance(row.get('host'), str) and isinstance(row.get('actual'), str)}
    required_routes = {(host, result) for host in ('2ip.ru', '2ip.io', 'myip.com')
                       for result in ('DIRECT-FIXTURE', 'PROXY-FIXTURE')}
    if not required_routes.issubset(routed) or sum(row.get('check') == 'owned traffic counter sample' for row in rows) != 2:
        raise ValueError('Windows reverse domain routing and traffic controls are incomplete')
    actual_capabilities = capabilities(executable)
    if diagnostics:
        actual_diagnostics = capabilities(executable, 'native-balancer')
    files = {'xray.exe': executable, 'LICENSE.xray-core': repository/'tool/fixtures/xdrive-v26.10.29/LICENSE'}
    for name in ('geoip.dat', 'geosite.dat'):
        path = directory/name
        expected = repository/'android_runtime/xray_android/src/main/assets'/name
        if path.is_symlink() or digest(path) != digest(expected):
            raise ValueError('Full project GeoDAT differs: '+name)
        files[name] = path
    hashes = {name: digest(path) for name, path in files.items()}
    destination.mkdir(parents=True)
    archive = destination/'Xray-windows-managed-64.zip'
    with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as target:
        for name, path in files.items():
            # Runner timestamps and local permissions must not change the release digest.
            entry = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            entry.create_system = 3
            entry.external_attr = (0o100755 if name == 'xray.exe' else 0o100644) << 16
            target.writestr(entry, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    with zipfile.ZipFile(archive) as target:
        if set(target.namelist()) != set(files) or any(hashlib.sha256(target.read(name)).hexdigest() != value for name, value in hashes.items()):
            raise ValueError('Windows archive bytes differ')
    if any(digest(files[name]) != value for name, value in hashes.items()):
        raise ValueError('Windows runtime changed during packaging')
    if digest(producer_path) != producer_digest:
        raise ValueError('Windows producer changed during packaging')
    git_bindings(repository, head, sources)
    require_xhttp_listener_cleanup(producer, sources, Path(producer['core_source']),
                                   Path(producer['core_replacement']), repository)
    # The first 26.12.22 release already includes balancer diagnostics.
    # A development build without them cannot claim its release identity.
    revision = REVISION if diagnostics else f'{CORE_VERSION}-preview'
    manifest = dict(success=True, head=head, platform='windows-amd64', runtime_revision=revision,
                    core=CORE_VERSION, core_commit=producer['core_commit'], producer_sha256=digest(producer_path),
                    core_version=MODULE_VERSION, module_sum=MODULE_SUM, go_version=GO_VERSION,
                    acceptance_sha256=digest(directory/'proxy-results.json'),
                    capabilities=actual_capabilities, source_sha256=sources,
                    archive=archive.name, archive_sha256=digest(archive), files_sha256=hashes,
                    lifetime_patch_scope=producer['lifetime_patch_scope'],
                    xhttp_listener_cleanup_applied=True,
                    xhttp_listener_cleanup_patch_sha256=producer['xhttp_listener_cleanup_patch_sha256'],
                    xhttp_listener_cleanup_source_sha256=producer['xhttp_listener_cleanup_source_sha256'],
                    published=False)
    if diagnostics:
        manifest['balancer_diagnostics_capabilities'] = actual_diagnostics
    (destination/'manifest.json').write_text(json.dumps(manifest, indent=2)+'\n')
    (destination/'SHA256SUMS').write_text(digest(archive)+'  '+archive.name+'\n')
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('directory', 'producer', 'output', 'head'):
        parser.add_argument('--'+name, required=True)
    args = parser.parse_args()
    package(args.directory, args.producer, args.output, args.head)
