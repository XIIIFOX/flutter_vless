#!/usr/bin/env python3
"""Build a test-only immediate WAITIO variant from a clean HEV channels tree.

python3 -B tool/fixtures/ios_owned_profile/hev_channels_wait.py \
    build/dec16-udp/hev-channels/source build/dec16-udp/hev-channels-wait

Invariant for the pinned Darwin scheduler:
* fv_rx_pop returns -1 only when it has moved DRAIN to IDLE under the
  producer's lock. Earlier enqueue wins and is read instead. Later data
  must start with a real UDP head, including native fallback sends.
* EV_CLEAR stays installed on UDP. Recheck TCP read registration once
  (EV_ADD also updates an existing filter) before taking the shortcut.
  A positive control read is not proof of emptiness, so yield and recheck
  buffered control bytes / EOF. A failed watch keeps the old rescan.
* There is no HEV task switch from the synthetic miss to WAITIO. The sole
  kqueue consumer removes the task from RUNNING before polling. An event
  after the miss is therefore either pending or wakes a waiting task. The
  next turn attempts native RX even for an unrelated or spurious wakeup.
  Timer expiry and the HEV stop event retain the existing sleep/wakeup path.
* Pressure and exhausted budgets never consume a synthetic empty marker.
  A pending upload, timeout, or lack of a successful drain disallows the
  shortcut. No timer delay, new wakeup fd or SDK function is introduced.

These invariants assume a functioning socket and scheduler, and do not
guarantee delivery of packets that the kernel or the peer drops.
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from hev_channels import FIXTURES, build, offline, replace


DIGESTS = {
    'src/hev-socks5-session-udp.c': 'ad04dec159a104b91a86ed60a561e93abd39d7e7c2f3fcd9e289896155305e26',
    'src/core/src/hev-socks5-udp.c': 'd4e1c5be565852baecd8a9c22053bdfc49f157b00af53653bce10d2116767718',
    'src/core/src/hev-socks5.h': '797ac0fdde0d8567cba95692b0993a8e82dbf608220ebc974317fcefd4e3fddd',
    'src/core/src/hev-socks5-misc.c': '134d009bbda4be03b697e5eb55e372da3cd581a3b3066a6f0545d9522290d2a6',
    'src/hev-socks5-session.c': '32bb327bb8c9f2554ce3c55abce019bdc8a570dfd26d0cb669aee5d295a165ad',
    'third-part/hev-task-system/src/kern/core/hev-task-system-schedule.c':
        '5768faae7958515dc65b84f63c70a2286fc8b1ebee96d054693d30537beedca4',
    'third-part/hev-task-system/src/kern/io/hev-task-io-reactor-kqueue.c':
        '3f4fa0ba5d520e413904fe1543739acafef47194a6c080e66c2322d0cec802a7',
    'third-part/hev-task-system/src/kern/io/hev-task-io-reactor-kqueue.h':
        'cf5d8372be4238f012f09b26f0488610e927c1e1b62754065cb2b0acc4d4e644',
    'third-part/hev-task-system/src/kern/time/hev-task-timer.c':
        '4d5f04b502ad69ef037d2071eeaaa5fc12bbfe6e11b43a577d589fbcc95f1b9c',
}


def patch(src):
    for name, digest in DIGESTS.items():
        path = src / name
        if path.resolve(strict=True) != path or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f'Expected the verified iOS channels tree at {name}')
    header = src / 'src/core/src/hev-socks5.h'
    anchor = '    int fv_authenticated;'
    header.write_text(replace(header.read_text(), anchor, anchor + '\n    int fv_drained;'))
    udp = src / 'src/core/src/hev-socks5-udp.c'
    anchor = '    int queued = 0;'
    text = replace(udp.read_text(), anchor, anchor + '\n    owner->fv_drained = 0;')
    anchor = '            errno = queued == -1 ? EAGAIN : EIO;'
    udp.write_text(replace(text, anchor, '            owner->fv_drained = queued == -1;\n' + anchor))
    session = src / 'src/hev-socks5-session-udp.c'
    anchor = '    }\n\n    res = hev_socks5_task_io_yielder (type, data);'
    text = replace(session.read_text(), anchor, '''#if defined(FV_HEV_CHANNELS)
        /* A byte and FIN can share one EV_CLEAR notification. */
        if (res > 0 && self->fv_rx_token && self->timeout > 0)
            type = HEV_TASK_YIELD;
#endif
''' + anchor)
    anchor = '    if (watched >= 0 && num > 0)'
    text = replace(text, anchor, '''    HevSocks5 *channel = HEV_SOCKS5 (self);
    int control_watch = 0;
''' + anchor)
    anchor = '        if (res_f >= 0)'
    text = replace(text, anchor, '''#if defined(FV_HEV_CHANNELS)
        channel->fv_drained = 0;
#endif
''' + anchor)
    anchor = '        if (task_io_yielder (type, self))'
    session.write_text(replace(text, anchor, '''#if defined(FV_HEV_CHANNELS)
        /* Both EV_CLEAR watches remain installed. No HEV task can run
         * between the last pop and the scheduler's transition to WAITING. */
        if (res_b > 0 && !res_f && !self->frames && channel->timeout > 0 &&
            channel->fv_rx_token && channel->fv_drained) {
            if (!control_watch)
                control_watch = hev_task_add_fd (task, channel->fd, POLLIN) < 0 ? -1 : 1;
            if (control_watch > 0)
                type = HEV_TASK_WAITIO;
        }
#endif
''' + anchor))


def host(src, tmp, control):
    task = tmp / 'task'
    if not task.exists():
        shutil.copytree(src / 'third-part/hev-task-system', task, symlinks=True,
                        ignore=shutil.ignore_patterns('build', 'bin'))
        subprocess.run(['make', '-C', str(task), '-j4', 'CC=xcrun clang', 'static'],
                       stdout=subprocess.DEVNULL, check=True)
    core = src / 'src/core/src'
    lwip = src / 'third-part/lwip/src'
    include = [src / 'src', src / 'src/misc', src / 'src/core/include', core,
               src / 'third-part/yaml/include', task / 'include', task / 'src',
               lwip / 'include', lwip / 'ports/include', Path(__file__).parent]
    cc = ['xcrun', 'clang', '-O2', '-ftrivial-auto-var-init=pattern', '-DFV_CHANNEL_UNIT_TEST',
          *['-I' + str(d) for d in include]]
    if control:
        cc += ['-DFV_WAIT_CONTROL']
    obj = tmp / 'udp.o'
    subprocess.run([*cc, '-Dfv_rx_pop=observe_pop', '-c', str(core / 'hev-socks5-udp.c'), '-o', str(obj)],
                   check=True)
    test = tmp / 'wait-test.c'
    shutil.copyfile(Path(__file__).with_name('hev_channels_wait_test.c.in'), test)
    exe = tmp / 'wait-test'
    subprocess.run([*cc, '-Wl,-dead_strip', str(test), str(obj), str(core / 'hev-socks5-misc.c'),
                    str(core / 'hev-socks5.c'), str(src / 'src/misc/hev-list.c'),
                    str(task / 'bin/libhev-task-system.a'), '-o', str(exe)], check=True)
    subprocess.run([str(exe)], timeout=25, check=True)


def main(root, out):
    if root == out or root in out.parents:
        raise ValueError('Use a fresh destination outside the input tree')
    out.mkdir()
    os.environ['TMPDIR'] = str(out)
    os.environ['ZERO_AR_DATE'] = '1'
    src = out / 'source'
    shutil.copytree(root, src, symlinks=True, ignore=shutil.ignore_patterns('build', 'bin'))
    patch(src)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        host(root, Path(tmp), True)
        host(src, Path(tmp), False)
    subprocess.run(['bash', str(FIXTURES / 'hev-udp/run.sh'), str(src)], check=True)
    subprocess.run([sys.executable, '-B', str(FIXTURES / 'intel_attribution/test_udp_drain.py'), str(src)], check=True)
    offline(src, real=False)
    offline(src, real=True)
    build(src, out)


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]).resolve(strict=True), Path(sys.argv[2]).resolve())
