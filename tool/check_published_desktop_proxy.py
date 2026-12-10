"""Exercise the verified Windows CLI or embedded macOS SDK on a disposable Actions runner."""
import hashlib
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CONSUMER = ROOT / 'build/consumer'
BUILD = CONSUMER / 'build'
APPLE_TAG = 'xray-macos-v26.11.9-r2'
APPLE_ARCHIVE = '697de12072a0d7e623eec836fca5dace991d9597c1848c99b862f6cd73da9a96'
WINDOWS_PE = '09e0fdcbf410abb9a0707be8f8ccbbe280a16e1b68a9fae4ab8eba6a914d72b8'


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def apple():
    url = f'https://github.com/XIIIFOX/flutter_vless/releases/download/{APPLE_TAG}/XRay.xcframework.zip'
    archive = BUILD / 'macos-xray.zip'
    with urllib.request.urlopen(url, timeout=90) as stream:
        archive.write_bytes(stream.read())
    if sha(archive) != APPLE_ARCHIVE:
        raise ValueError('Unexpected published Apple archive')
    framework = CONSUMER / 'packages/flutter_vless_macos/macos/XRay.xcframework'
    with zipfile.ZipFile(archive) as packed:
        expected = {item.filename.removeprefix('XRay.xcframework/'): hashlib.sha256(packed.read(item)).hexdigest()
                    for item in packed.infolist() if not item.is_dir()}
    actual = {path.relative_to(framework).as_posix(): sha(path) for path in framework.rglob('*') if path.is_file()}
    if expected != actual:
        raise ValueError('The checkout differs from the public Apple framework')
    slice_dir = framework / 'macos-arm64_x86_64'
    library = slice_dir / 'libXRay.a'
    client = BUILD / 'embedded-client'
    subprocess.run(['xcrun', 'clang', '-O2', '-mmacosx-version-min=13.0', '-fobjc-arc', '-fmodules',
                    '-I', slice_dir/'Headers', ROOT/'tool/fixtures/macos_xray_sdk_client.m', library,
                    '-Wl,-dead_strip', '-framework', 'Foundation', '-lresolv', '-o', client], check=True)
    return client, dict(tag=APPLE_TAG, archive_sha256=sha(archive), static_library_sha256=sha(library))


def windows():
    folder = BUILD / 'managed'
    subprocess.run([sys.executable, CONSUMER/'tool/windows/install_published_runtime.py',
                    '--directory', folder], check=True)
    receipt = json.loads((folder/'published-runtime-results.json').read_text())
    client = folder/'xray.exe'
    if sha(client) != WINDOWS_PE or receipt['core_sha256'] != WINDOWS_PE or not receipt['success']:
        raise ValueError('The executable differs from the published Windows release')
    return client, {key:receipt[key] for key in ('tag', 'archive_sha256', 'core_sha256')}


def prepare():
    BUILD.mkdir(exist_ok=True)
    if os.environ['RUNNER_OS'] == 'macOS':
        client, receipt = apple()
    elif os.environ['RUNNER_OS'] == 'Windows':
        client, receipt = windows()
    else:
        raise ValueError('Unsupported runner')
    receipt.update(consumer=os.environ['CONSUMER'], arch=platform.machine(), binary_sha256=sha(client))
    (BUILD/'proxy-runtime.json').write_text(json.dumps(receipt,indent=2)+'\n')
    with Path(os.environ['GITHUB_ENV']).open('a',encoding='utf-8') as env:
        print(f'XRAY_PROFILE_TEST_NEW_CORE={client}', file=env)
        if os.environ['RUNNER_OS'] == 'macOS':
            print(f'XRAY_LOCATION_ASSET={CONSUMER / "example/macos/Runner/xray"}', file=env)
            print('FLVLESS_SDK_REFRESH=on', file=env)


def verify():
    receipt = json.loads((BUILD/'proxy-runtime.json').read_text())
    if sha(Path(os.environ['XRAY_PROFILE_TEST_NEW_CORE'])) != receipt['binary_sha256']:
        raise ValueError('Measured binary differs from the prepared binary')
    rows = [json.loads(line) for line in (BUILD/'proxy-routing-results/results.jsonl').read_text().splitlines()]
    for strategy in ['random','roundRobin','leastPing','leastLoad']:
        case = [row for row in rows if row['strategy'] == strategy]
        loads = [r for r in case if r['phase'] == 'load']
        passed, = (r for r in case if r['phase'] == 'pass')
        if not loads or loads[-1]['end_s'] < 60 or any(
                r['cpu_one_core'] is None or r['cpu_one_core'] < 0 or r['memory_bytes'] <= 0 for r in loads):
            raise ValueError(f'Incomplete measurements for {strategy}')
        if not passed['verified_bytes'] or sum(r['verified_bytes'] for r in loads) != passed['verified_bytes']:
            raise ValueError(f'Incomplete byte counts for {strategy}')
        if strategy in ('leastLoad','leastPing'):
            recovery, = (r for r in case if r['phase'] == 'recovery')
            print(strategy, 'failover / recovery ms', recovery['failover_ms'], recovery['recovery_ms'])
        print(strategy, 'verified', passed['verified_bytes'])


if __name__ == '__main__':
    if os.environ.get('RUNNER_ENVIRONMENT') != 'github-hosted':
        raise SystemExit('Use the hosted desktop workflow')
    head = subprocess.check_output(['git','-C',CONSUMER,'rev-parse','HEAD'],text=True).strip()
    if head != os.environ['CONSUMER']:
        raise SystemExit('Unexpected consumer checkout')
    {'prepare':prepare, 'verify':verify}[sys.argv[1]]()
