#!/usr/bin/env python3
"""Build a standalone native Windows Xray pair for the loopback GC test."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
PATCH = ROOT / 'third_party/xray-vision-record-cursor.patch'


def log_command(path, command, **options):
    with path.open('w', encoding='utf-8') as output:
        subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, check=True, **options)
    print(path.read_text(encoding='utf-8', errors='replace'), end='', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    go = Path(shutil.which('go')).resolve()
    git = str(Path(shutil.which('git')).resolve())
    output = args.output.resolve()
    output.mkdir(parents=True)
    legacy = output / 'legacy'
    subprocess.run([sys.executable, str(ROOT / 'tool/build_native_routing_cli.py'),
                    '--go', str(go), '--goos', 'windows', '--goarch', 'amd64', '--output', str(legacy)],
                   timeout=900, check=True)
    provenance = json.loads((legacy / 'result.json').read_text(encoding='utf-8'))
    if (provenance['goos'], provenance['goarch'], provenance['go_version']) != ('windows', 'amd64', 'go1.27.3'):
        raise RuntimeError('The baseline must use the pinned Windows x64 Go toolchain')
    base = legacy / 'xray.exe'
    candidate = output / 'xray-cursor.exe'
    if hashlib.sha256(base.read_bytes()).hexdigest() != provenance['artifact_sha256']:
        raise RuntimeError('Baseline executable differs from the pinned builder receipt')
    core = output / 'Core'
    shutil.copytree(legacy / 'Core', core)
    # The disposable copy can be inside an ignored directory in this repo.
    # Do not let git apply look for and use the enclosing worktree.
    patch_environment = dict(os.environ, GIT_CEILING_DIRECTORIES=str(output))
    for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE'):
        patch_environment.pop(key, None)
    for check in (['--check'], []):
        subprocess.run([git, 'apply', *check, '--', str(PATCH)], cwd=core, env=patch_environment, timeout=30, check=True)
    if not (core / 'proxy/vision_record_test.go').is_file():
        raise RuntimeError('The pinned cursor test was not applied to the disposable source')
    tags = '-tags=' + provenance['tags']
    environment = dict(os.environ, GOFLAGS='', GOTOOLCHAIN='local', GOWORK='off',
                       CGO_ENABLED='0', GOOS='windows', GOARCH='amd64')
    for key in ('GOEXPERIMENT', 'GOAMD64'):
        environment.pop(key, None)
    if os.name == 'nt':
        log_command(output / 'record-tests.log',
                    [str(go), 'test', '-mod=readonly', tags, './proxy',
                     '-run', '^TestIsCompleteRecord', '-count=1', '-v'],
                    cwd=core, env=environment, timeout=180)
    log_command(output / 'cursor-build.log',
                [str(go), 'build', '-mod=readonly', '-trimpath', '-buildvcs=false', tags,
                 '-ldflags=-s -w -buildid=', '-o', str(candidate), './main'],
                cwd=core, env=environment, timeout=600)
    receipts = {'go': provenance['go_version'], 'core': provenance['core_commit'], 'tags': provenance['tags'],
                'target': 'windows/amd64', 'patch_sha256': hashlib.sha256(PATCH.read_bytes()).hexdigest()}
    for role, binary in (('legacy', base), ('cursor', candidate)):
        metadata = subprocess.check_output([str(go), 'version', '-m', str(binary)], env=environment, text=True)
        if '\tbuild\tGOOS=windows\n' not in metadata or '\tbuild\tGOARCH=amd64\n' not in metadata:
            raise RuntimeError(f'{role} build metadata does not identify native Windows x64')
        (output / (role + '-build.txt')).write_text(metadata, encoding='utf-8')
        receipts[role + '_sha256'] = hashlib.sha256(binary.read_bytes()).hexdigest()
    if receipts['legacy_sha256'] == receipts['cursor_sha256']:
        raise RuntimeError('Cursor and legacy binaries must be distinct')
    (output / 'vision-build-result.json').write_text(json.dumps(receipts, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
