"""Verify the installed API 35 load-test APK against the selected Maven pins."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile


ROOT = Path(__file__).resolve().parents[1]
VERSION = '26.11.9-protect1'


def worker_pins(version, repo=ROOT):
    # The signed release and the candidate have different workers on every ABI.
    if version == '26.11.9-protect1':
        path = repo / 'tool/fixtures/tcp_tuple_reuse/protect1.sha256.json'
    elif version == '26.11.9-protect3':
        path = repo / 'packages/flutter_vless_android/android/tun2socks.sha256.json'
    else:
        raise ValueError(f'Unreviewed worker version: {version}')
    return json.loads(path.read_text())


def sha(data):
    return hashlib.sha256(data).hexdigest()


def maven_file(component, suffix):
    name = f'xray-android-{VERSION}.{suffix}'
    pin, = component.findall(f'{{*}}artifact[@name="{name}"]/{{*}}sha256')
    gradle = Path(os.environ.get('GRADLE_USER_HOME', Path.home() / '.gradle'))
    cache = gradle / 'caches/modules-2/files-2.1/dev.tfox.fluttervless/xray-android' / VERSION
    file, = cache.glob('*/' + name)
    if sha(file.read_bytes()) != pin.attrib['value']:
        raise ValueError(f'Resolved artifact differs from consumer checksum: {name}')
    return file, pin.attrib['value']


def verify_payload(aar, apk, abi="x86_64", repo=ROOT, version=VERSION):
    """Match every file against Maven, including the reviewed TCP worker."""
    entries = {}
    manifest = worker_pins(version, repo)
    with zipfile.ZipFile(aar) as source, zipfile.ZipFile(apk) as installed:
        for name in ('libxray.so', 'libtun2socks.so', 'geoip.dat', 'geosite.dat'):
            library = name.endswith('.so')
            entry = (f'lib/{abi}/' if library else 'assets/') + name
            if installed.namelist().count(entry) != 1:
                raise ValueError(f'Expected exactly one {entry}')
            packaged = installed.read(entry)
            source_entry = (f'jni/{abi}/' if library else 'assets/') + name
            if source.namelist().count(source_entry) != 1:
                raise ValueError(f'Expected exactly one {source_entry}')
            published = source.read(source_entry)
            if name == 'libtun2socks.so' and sha(published) != manifest[abi]:
                raise ValueError(f'Android worker checksum mismatch for {abi}')
            stripped = library and published != packaged
            expected = published
            if stripped:
                # AGP can rewrite the symbol/string tables of stripped Go binaries.
                ndk = Path(os.environ['ANDROID_HOME']) / 'ndk/28.2.13676358'
                strip, = ndk.glob('toolchains/llvm/prebuilt/*/bin/llvm-strip')
                with tempfile.TemporaryDirectory() as tmp:
                    path = Path(tmp) / name
                    path.write_bytes(published)
                    subprocess.run([strip, '--strip-unneeded', path], check=True)
                    expected = path.read_bytes()
            if expected != packaged:
                raise ValueError(f'APK payload differs from the verified input: {name}')
            entries[name] = {'aar_sha256': sha(published), 'apk_sha256': sha(packaged), 'ndk_stripped': stripped}
    return entries


def main(apk, adb, serial, package):
    metadata = ROOT / 'example/android/gradle/verification-metadata.xml'
    component, = ET.parse(metadata).findall(
        './/{*}component[@group="dev.tfox.fluttervless"][@name="xray-android"]')
    if component.attrib['version'] != VERSION:
        raise ValueError('Consumer must pin the released Android runtime')
    aar, aar_digest = maven_file(component, 'aar')
    _, pom_digest = maven_file(component, 'pom')
    device = [adb, '-s', serial, 'shell']
    abi = subprocess.check_output([*device, 'getprop', 'ro.product.cpu.abi'], text=True).strip()
    if abi not in ('arm64-v8a', 'armeabi-v7a', 'x86_64', 'x86'):
        raise ValueError(f'Unsupported Android ABI {abi!r}')
    entries = verify_payload(aar, apk, abi)
    location = subprocess.check_output([*device, 'pm', 'path', package], text=True).strip()
    match = re.fullmatch(r'package:(/data/app/[a-zA-Z0-9._=~+/-]+/base\.apk)', location)
    if not match:
        raise ValueError('Expected one installed base APK')
    digest = subprocess.check_output([*device, 'sha256sum', match[1]], text=True).split()[0]
    if digest != sha(Path(apk).read_bytes()):
        raise ValueError('The installed APK differs from the verified Gradle output')
    print(json.dumps({
        'consumer': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
        'version': VERSION, 'abi': abi,
        'aar_sha256': aar_digest, 'pom_sha256': pom_digest, 'installed_apk_sha256': digest,
        'entries': entries,
    }, indent=2))


if __name__ == '__main__':
    main(*sys.argv[1:])
