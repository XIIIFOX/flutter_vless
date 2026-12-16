#!/usr/bin/env python3
"""Prepare one macOS HEV slice for the local peer and channel experiments.

Run after apply_macos_hev_udp.sh and before any drain or stats patches.
    python3 -B tool/fixtures/intel_attribution/prepare_channel_hev.py SOURCE REGISTRY_C
Then clean and rebuild the entire HEV slice with -DFV_HEV_CHANNELS=1.
Use exactly the same slice in both trials. The linked Xray SDK owns the C
registry and enables TX only in the channel trial. FV_HEV_TURNS assumes
one session per process. No TUN, VPN or external service is used here.
"""
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from build_channel_xray import ring
import udp_drain
import udp_drain_stats
from instrument import replace

HERE = Path(__file__).resolve().parent
SHARED = HERE.parent / 'ios_owned_profile'
sys.path.insert(0, str(SHARED))
import hev_channels
import hev_channels_wait
import group_sdk
import spill_sdk


# Pinned r2 with UDP interruption and mapdns fixes. Check the scheduler
# and socket code in addition to the files written by the shared patches.
SESSION = 'src/hev-socks5-session-udp.c'
HEADER = 'src/core/src/hev-socks5.h'
INPUTS = {
    **hev_channels_wait.DIGESTS,
    **hev_channels.DIGESTS,
    SESSION: '19f50e071b589cf323ee310f2eea3b0a3c544b8ba450b51880ca5de4118e9996',
    'third-part/hev-task-system/src/lib/io/socket/hev-task-io-socket.c':
        '374dfa140d3892e105170b5c6523ce975c80a6e484148fd74de290a1720e01f1',
}


def verify(root):
    for name, digest in INPUTS.items():
        path = root / name
        if (path.resolve(strict=True) != path or path.stat().st_nlink != 1 or
                hashlib.sha256(path.read_bytes()).hexdigest() != digest):
            raise ValueError(f'Expected the clean macOS r2 UDP tree at {name}')


def patch(src):
    # The iOS 158 digest checks run on the identical, uninstrumented files.
    udp_drain.patch(src)
    hev_channels.patch(src)
    hev_channels_wait.patch(src)
    header = src / HEADER
    guard = '''#if (TARGET_OS_IOS && !TARGET_OS_SIMULATOR) || defined(FV_CHANNEL_UNIT_TEST)
#include <errno.h>
#include <stdint.h>
#define FV_HEV_CHANNELS 1
#endif'''
    header.write_text(replace(header.read_text(), guard, '''#if defined(FV_CHANNEL_UNIT_TEST)
#define FV_HEV_CHANNELS 1
#endif
#if defined(FV_HEV_CHANNELS)
#if !TARGET_OS_OSX || FV_HEV_CHANNELS != 1
#error "Expected the macOS channel fixture"
#endif
#include <errno.h>
#include <stdint.h>
#endif'''))


def check_objects(src, tmp):
    """Compile the real flag (without FV_CHANNEL_UNIT_TEST) on this runner."""
    task = src / 'third-part/hev-task-system'
    lwip = src / 'third-part/lwip/src'
    include = [src / 'src', src / 'src/misc', src / 'src/core/include', src / 'src/core/src',
               src / 'third-part/yaml/include', task / 'include', task / 'src',
               lwip / 'include', lwip / 'ports/include']
    cc = ['xcrun', '--sdk', 'macosx', 'clang', '-O2', '-Wall', '-Werror', '-mmacosx-version-min=12.0',
          '-DFV_HEV_CHANNELS=1', *['-I' + str(d) for d in include]]
    symbols = set()
    for name in sorted(hev_channels.DIGESTS):
        if not name.endswith('.c'):
            continue
        obj = tmp / (Path(name).stem + '.o')
        subprocess.run([*cc, '-c', str(src / name), '-o', str(obj)], check=True)
        undefined = subprocess.check_output(['xcrun', 'nm', '-ju', str(obj)], text=True)
        symbols.update(s for s in undefined.splitlines() if s.startswith('_fv_'))
    expected = {'_fv_rx_register', '_fv_rx_unregister', '_fv_rx_pop', '_fv_rx_seen'}
    if symbols != expected:
        raise ValueError(f'Unexpected macOS HEV channel symbols: {symbols}')
    return cc


def check_boundary(src, tmp, cc, registry):
    """Test one binary with the real generated Mac registry on and off."""
    core = src / 'src/core/src'
    exe = tmp / 'test-channel-hev'
    # The shared host harness builds the task system for this host. Link
    # against that same target. HEV objects above still target macOS 12.
    host_cc = [arg for arg in cc if not arg.startswith('-mmacosx-version-min=')]
    subprocess.run([*host_cc, '-Wl,-dead_strip', str(HERE / 'test_prepare_channel_hev.c'),
                    str(registry), str(tmp / 'hev-socks5-udp.o'), str(tmp / 'hev-socks5.o'),
                    str(core / 'hev-socks5-misc.c'), str(src / 'src/misc/hev-list.c'),
                    str(tmp / 'task/bin/libhev-task-system.a'), '-o', str(exe)], check=True)
    for mode in ('off', 'on'):
        for family in ('ipv4', 'ipv6'):
            run = subprocess.run([str(exe), mode, family], text=True, capture_output=True, timeout=15)
            if run.returncode:
                sys.stderr.write(run.stderr)
                run.check_returncode()
            turns = udp_drain_stats.counters(run.stderr, True, {'received': 256})
            if turns['blocked'] or turns['dropped']:
                raise ValueError(f'Unexpected backpressure during {family} channel test')
            print(run.stdout.strip(), turns['turns'])


def prepare(root, registry):
    verify(root)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp).resolve(strict=True)
        expected = folder / 'expected.c'
        ring(expected)
        source = spill_sdk.registry(expected.read_text() + group_sdk.registry_suffix(True))
        if registry.read_bytes() != source.encode():
            raise ValueError('Expected the generated Xray macOS channel registry')
        print(hashlib.sha256(registry.read_bytes()).hexdigest(), registry.name)
        stage = folder / 'source'
        shutil.copytree(root, stage, symlinks=True, ignore=shutil.ignore_patterns('build', 'bin', '.git'))
        patch(stage)
        subprocess.run([sys.executable, '-B', str(HERE / 'test_udp_drain.py'), str(stage)], check=True)
        hev_channels.offline(stage, real=False)
        hev_channels.offline(stage, real=True)
        hev_channels_wait.host(stage, folder, control=False)
        # Install the single-session histogram only after the multi-session
        # lifecycle tests. Check its output in one process per arm and family.
        udp_drain_stats.prepare(stage)
        cc = check_objects(stage, folder)
        check_boundary(stage, folder, cc, registry)

        # Only publish the six checked source files after every test passes.
        verify(root)
        for name in sorted(hev_channels.DIGESTS):
            data = (stage / name).read_bytes()
            (root / name).write_bytes(data)
            print(hashlib.sha256(data).hexdigest(), name)


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    prepare(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve(strict=True))
