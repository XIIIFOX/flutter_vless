"""Instrument the disposable Darwin r2 UDP drain for a WAITIO comparison.

Apply after udp_drain_stats.py and udp_drain.py. Compile the control normally
and the candidate with -DFV_HEV_NATIVE_WAIT=1 on the whole clean build.
Host tests use only ephemeral loopback sockets on the runner architecture.

The pinned nonblocking Darwin read is recvmsg with EINTR retry. Record real
EAGAIN there, before parsing can fail with leftover errno. Only a successful
forward followed by that empty result may skip the extra runnable turn.
The forward queue, pressure, timeout and full batch guards remain in force.

A single HEV scheduler observes both EV_CLEAR filters and changes a task to
WAITING before polling. No HEV switch occurs between EAGAIN, checking the
control socket and that transition. Earlier input was read, later arrivals
are pending in kqueue or wake the waiting task. Control data can share a
notification with FIN, so positive recv always retains a runnable turn.
On failure to register either descriptor the experimental splice stops.
Like udp_drain_stats.py, counters assume a single session per process.
"""
from pathlib import Path
import hashlib
import platform
import shutil
import subprocess
import sys
import tempfile

from instrument import replace


EXPECTED = {
    'src/hev-socks5-session-udp.c': 'dc162ade3a51c85f58b47fea0ea679c11c5878c21f39c31f18b323a84707acfa',
    'src/core/src/hev-socks5-udp.c': '13e20b8c5dcec0ec157ad14ac6403307699f8cfaddbe048a5b69c855fc6e4c7a',
    'src/core/src/hev-socks5.h': 'dbdb8e694e5fb8abd3fa15b75ecbd8b9e7a9d1fd1c3561d01f81be08606c08f3',
    'src/core/src/hev-socks5-misc.c': '134d009bbda4be03b697e5eb55e372da3cd581a3b3066a6f0545d9522290d2a6',
    'third-part/hev-task-system/src/lib/io/socket/hev-task-io-socket.c':
        '374dfa140d3892e105170b5c6523ce975c80a6e484148fd74de290a1720e01f1',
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
    for name, digest in EXPECTED.items():
        path = src / name
        if (path.resolve(strict=True) != path or path.stat().st_nlink != 1 or
                hashlib.sha256(path.read_bytes()).hexdigest() != digest):
            raise ValueError(f'Expected the verified instrumented r2 drain at {name}')
    header = src / 'src/core/src/hev-socks5.h'
    core = src / 'src/core/src/hev-socks5-udp.c'
    session = src / 'src/hev-socks5-session-udp.c'
    anchor = '    HevSocks5AddrFamily addr_family;'
    private = replace(header.read_text(), anchor, anchor + '''
#if FV_HEV_NATIVE_WAIT
    int fv_empty, fv_forwarded;
#endif''')
    private = replace(private, '#include <hev-object.h>', '''#include <hev-object.h>
#ifndef FV_HEV_NATIVE_WAIT
#define FV_HEV_NATIVE_WAIT 0
#endif
#if FV_HEV_NATIVE_WAIT && (!defined(__APPLE__) || defined(MSG_WAITFORONE))
#error "Expected the Darwin recvmsg fallback"
#endif''')
    anchor = '''    res = hev_task_io_socket_recvmmsg (fd, mvec, num, nonblock, task_io_yielder,
                                       self);'''
    udp = replace(core.read_text(), anchor, anchor + '''
#if FV_HEV_NATIVE_WAIT
    HEV_SOCKS5 (self)->fv_empty = !needs_peer && num == 1 && nonblock == MSG_DONTWAIT &&
                                  res == -1 && errno == EAGAIN;
#endif''')
    anchor = 'static unsigned long long fv_read_bins[11], fv_turn, fv_blocked, fv_dropped;'
    code = replace(session.read_text(), anchor, anchor + '''
static unsigned long long fv_eligible, fv_direct, fv_watch_errors;''')
    anchor = '    }\n\n    res = hev_socks5_task_io_yielder (type, data);'
    code = replace(code, anchor, '''#if FV_HEV_NATIVE_WAIT
        if (res > 0 && self->timeout > 0) {
            /* EV_CLEAR can coalesce a data byte with more bytes and FIN. */
            type = HEV_TASK_YIELD;
        } else if (res < 0 && self->fv_empty) {
            /* Here only EAGAIN survived the EINTR loop and EOF check. */
            fv_direct++;
            type = HEV_TASK_WAITIO;
        }
#endif
''' + anchor)
    anchor = '''        if (err != ERR_OK) {
            LOG_D ("%p socks5 session udp fwd b send", self);
            return -1;
        }'''
    code = replace(code, anchor, anchor + '''
#if FV_HEV_NATIVE_WAIT
        if (!*pressure)
            HEV_SOCKS5 (self)->fv_forwarded = 1;
#endif''')
    anchor = '''    if (hev_task_mod_fd (task, fd, POLLIN | POLLOUT) < 0)
        hev_task_add_fd (task, fd, POLLIN | POLLOUT);'''
    code = replace(code, anchor, '''#if FV_HEV_NATIVE_WAIT
    HevSocks5 *sock = HEV_SOCKS5 (self);
    if (sock->type == HEV_SOCKS5_TYPE_UDP_IN_UDP) {
        if (fd < 0 || sock->fd < 0 || sock->fd == fd ||
            (hev_task_mod_fd (task, fd, POLLIN | POLLOUT) < 0 &&
             hev_task_add_fd (task, fd, POLLIN | POLLOUT) < 0) ||
            hev_task_add_fd (task, sock->fd, POLLIN) < 0) {
            fv_watch_errors++;
            goto fv_done;
        }
    } else
#endif
    {
        if (hev_task_mod_fd (task, fd, POLLIN | POLLOUT) < 0)
            hev_task_add_fd (task, fd, POLLIN | POLLOUT);
    }''')
    anchor = '        fv_turn = 0;'
    code = replace(code, anchor, anchor + '''
#if FV_HEV_NATIVE_WAIT
        sock->fv_empty = sock->fv_forwarded = 0;
#endif''')
    anchor = '        if (fv_turn <= 10)'
    code = replace(code, anchor, '''#if FV_HEV_NATIVE_WAIT
        sock->fv_empty = sock->fv_empty && sock->fv_forwarded &&
                         sock->timeout > 0 && !res_f && !self->frames &&
                         res_b > 0 && sock->type == HEV_SOCKS5_TYPE_UDP_IN_UDP;
        if (sock->fv_empty)
            fv_eligible++;
#endif
''' + anchor)
    anchor = '    hev_free (msgv);'
    code = replace(code, anchor, r'''#if FV_HEV_NATIVE_WAIT
fv_done:
#endif
    fprintf (stderr, "FV_HEV_NATIVE_WAIT=%d,%llu,%llu,%llu\n",
             FV_HEV_NATIVE_WAIT, fv_eligible, fv_direct, fv_watch_errors);
''' + anchor)
    for path, data in ((header, private), (core, udp), (session, code)):
        path.write_text(data)


def test(src, tmp):
    task = tmp / 'task'
    shutil.copytree(src / 'third-part/hev-task-system', task, symlinks=True,
                    ignore=shutil.ignore_patterns('build', 'bin', '.git'))
    subprocess.run(['make', '-C', str(task), '-j4', 'CC=xcrun clang', 'static'],
                   check=True, stdout=subprocess.DEVNULL)
    core = src / 'src/core/src'
    lwip = src / 'third-part/lwip/src'
    include = [src / 'src', src / 'src/misc', src / 'src/core/include', core,
               src / 'third-part/yaml/include', task / 'include', task / 'src',
               lwip / 'include', lwip / 'ports/include']
    cc = ['xcrun', 'clang', '-O2', '-ftrivial-auto-var-init=pattern', *['-I' + str(d) for d in include]]
    obj = tmp / 'socket.o'
    subprocess.run([*cc, '-Drecvmsg=trace_recvmsg', '-c', str(task / 'src/lib/io/socket/hev-task-io-socket.c'),
                    '-o', str(obj)], check=True)
    exe = tmp / 'native-wait'
    for mode in (0, 1):
        flags = ['-DFV_HEV_NATIVE_WAIT=1'] if mode else []
        subprocess.run([*cc, *flags, '-Wl,-dead_strip', str(Path(__file__).with_name('test_udp_native_wait.c')),
                        str(obj), str(core / 'hev-socks5-udp.c'), str(core / 'hev-socks5-misc.c'),
                        str(core / 'hev-socks5.c'), str(src / 'src/misc/hev-list.c'),
                        str(task / 'bin/libhev-task-system.a'), '-o', str(exe)], check=True)
        run = subprocess.run([str(exe)], text=True, capture_output=True, timeout=30)
        if run.returncode:
            sys.stderr.write(run.stderr)
            raise RuntimeError(f'HEV native wait test failed ({mode})')
        marker = f'FV_HEV_NATIVE_WAIT={mode},{1024 * mode},{1024 * mode},0'
        if run.stderr.splitlines()[0] != marker:
            raise ValueError(f'Incorrect wait counters for mode {mode}')
        print(platform.machine(), run.stdout.strip())


if __name__ == '__main__':
    source = Path(sys.argv[1]).resolve(strict=True)
    patch(source)
    with tempfile.TemporaryDirectory() as folder:
        test(source, Path(folder))
