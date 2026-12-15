#!/usr/bin/env python3
"""Offline iPhoneOS HEV channel adapter. Only modifies a private drain copy.

python3 -B tool/fixtures/ios_owned_profile/hev_channels.py \
    build/dec16-udp/hev/drain/source build/dec16-udp/hev-channels

The companion C registry must verify both endpoints on registration. An
IDLE transition may suppress only one empty receive. Only native heads can
begin another burst. The public SDK and the original source are never edited.
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from hev_queue import DIGESTS as BASE_DIGESTS, FIXTURES, replace


DIGESTS = {
    **BASE_DIGESTS,
    'src/core/src/hev-socks5-client.c': '2b6d5d2392188f0b52c4ba878d404dd3cb22fdf1a34b5120612493e296146049',
    'src/core/src/hev-socks5-client-udp.c': '38cc39a9dec8b84aee89aa2890cfb8d39b6f5783a79a6618c5020118df9739fe',
}

FIELDS = r'''
#if defined(FV_HEV_CHANNELS)
    uint64_t fv_rx_token;
    int fv_rx_fd;
    int fv_authenticated;
#endif
'''

LIFETIME = r'''
#if defined(FV_HEV_CHANNELS)
extern uint64_t fv_rx_register (int fd);
extern void fv_rx_unregister (uint64_t token);
extern int fv_rx_pop (uint64_t token, struct msghdr *msg);
extern void fv_rx_seen (uint64_t token, struct msghdr *msg, size_t actual);

static inline void
fv_rx_retire (HevSocks5 *s)
{
    uint64_t token = s->fv_rx_token;
    s->fv_rx_token = 0;
    s->fv_rx_fd = -1;
    s->fv_authenticated = 0;
    if (token) {
        int saved = errno;
        fv_rx_unregister (token);
        errno = saved;
    }
}
#endif
'''

OPEN = r'''
#if defined(FV_HEV_CHANNELS)
/* HEV creates AF_INET6 sockets for IPv4 addresses too. Only allow the
 * precise localhost endpoint used by the authenticated diagnostic SOCKS. */
static int
fv_rx_local (int fd, int peer)
{
    struct sockaddr_storage ss = { 0 };
    struct sockaddr *addr = (struct sockaddr *)&ss;
    socklen_t len = sizeof (ss);
    if ((peer ? getpeername (fd, addr, &len) : getsockname (fd, addr, &len)) < 0)
        return 0;
    if (ss.ss_family == AF_INET && len == sizeof (struct sockaddr_in)) {
        const struct sockaddr_in *v4 = (const struct sockaddr_in *)&ss;
        return v4->sin_port && v4->sin_addr.s_addr == htonl (INADDR_LOOPBACK);
    }
    if (ss.ss_family == AF_INET6 && len == sizeof (struct sockaddr_in6)) {
        const struct sockaddr_in6 *v6 = (const struct sockaddr_in6 *)&ss;
        static const uint8_t loop[] = {127, 0, 0, 1};
        return v6->sin6_port && IN6_IS_ADDR_V4MAPPED (&v6->sin6_addr) &&
               !memcmp (v6->sin6_addr.s6_addr + 12, loop, sizeof (loop));
    }
    return 0;
}

static void
fv_rx_attach (HevSocks5 *s, int fd)
{
    if (s->type != HEV_SOCKS5_TYPE_UDP_IN_UDP || !s->udp_associated ||
        !s->fv_authenticated || s->fv_rx_token || s->fd < 0 ||
        fd < 0 || s->fd == fd)
        return;
    s->fv_authenticated = 0;
    int saved = errno;
    if (fv_rx_local (s->fd, 1) && fv_rx_local (s->fd, 0) &&
        fv_rx_local (fd, 1) && fv_rx_local (fd, 0)) {
        s->fv_rx_token = fv_rx_register (fd);
        if (s->fv_rx_token)
            s->fv_rx_fd = fd;
    }
    errno = saved;
}
#endif
'''

READ = r'''#if defined(FV_HEV_CHANNELS)
    HevSocks5 *owner = HEV_SOCKS5 (self);
    uint64_t token = owner->fv_rx_token;
    int queued = 0;
    if (token) {
        /* Only the owning nonblocking drain reads a registered association.
         * Never switch a live channel to a second fd or a blocking reader. */
        if (needs_peer || num != 1 || !nonblock || fd != owner->fv_rx_fd ||
            owner->type != HEV_SOCKS5_TYPE_UDP_IN_UDP) {
            errno = EIO;
            return -1;
        }
        int saved = errno;
        queued = fv_rx_pop (token, &mvec[0].msg_hdr);
        errno = saved;
        if (queued < 0) {
            /* The registry may return synthetic empty only once per drain.
             * The next native head wakes the same EV_CLEAR descriptor. */
            errno = queued == -1 ? EAGAIN : EIO;
            return -1;
        }
    }
    if (queued > 0) {
        if ((size_t)queued > iov[0].iov_len) {
            errno = EMSGSIZE;
            return -1;
        }
        mvec[0].msg_len = queued;
        res = 1;
    } else {
#endif
        res = hev_task_io_socket_recvmmsg (fd, mvec, num, nonblock,
                                           task_io_yielder, self);
#if defined(FV_HEV_CHANNELS)
        if (token && res == 1) {
            int saved = errno;
            fv_rx_seen (token, &mvec[0].msg_hdr, mvec[0].msg_len);
            errno = saved;
        }
    }
#endif'''


def patch(src):
    for name, sha in DIGESTS.items():
        path = src / name
        if path.resolve() != path or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError(f'Expected the verified iOS drain tree at {name}')
    core = src / 'src/core/src'
    header = core / 'hev-socks5.h'
    text = replace(header.read_text(), '#include <hev-object.h>', '''#include <hev-object.h>
#include <TargetConditionals.h>
#if (TARGET_OS_IOS && !TARGET_OS_SIMULATOR) || defined(FV_CHANNEL_UNIT_TEST)
#include <errno.h>
#include <stdint.h>
#define FV_HEV_CHANNELS 1
#endif''')
    field = '    HevSocks5AddrFamily addr_family;'
    text = replace(text, field, field + FIELDS)
    header.write_text(replace(text, 'struct _HevSocks5Class\n{', LIFETIME + '\nstruct _HevSocks5Class\n{'))
    base = core / 'hev-socks5.c'
    init = '    self->timeout = -1;'
    base.write_text(replace(base.read_text(), init, init + '''
#if defined(FV_HEV_CHANNELS)
    self->fv_rx_token = 0;
    self->fv_rx_fd = -1;
    self->fv_authenticated = 0;
#endif'''))

    # The only success point shared by the two USER/PASS handshakes. The
    # presence of configured credentials alone does not establish auth.
    client = core / 'hev-socks5-client.c'
    text = replace(client.read_text(), '    if (pipeline)\n', '''#if defined(FV_HEV_CHANNELS)
    HEV_SOCKS5 (self)->fv_authenticated = 0;
#endif
    if (pipeline)
''')
    success = '    LOG_D ("%p socks5 client auth done", self);'
    client.write_text(replace(text, success, '''#if defined(FV_HEV_CHANNELS)
    HEV_SOCKS5 (self)->fv_authenticated =
        self->auth.user && *self->auth.user && self->auth.pass && *self->auth.pass;
#endif
''' + success))

    # Handshake read_response validates the ASSOCIATE status and connects
    # the UDP fd. Bind only after the receive buffer and kqueue are ready.
    session = src / 'src/hev-socks5-session-udp.c'
    anchor = 'typedef struct _HevSocks5UDPFrame HevSocks5UDPFrame;'
    text = replace(session.read_text(), anchor, OPEN + '\n' + anchor)
    text = replace(text, '''    if (hev_task_mod_fd (task, fd, POLLIN | POLLOUT) < 0)
        hev_task_add_fd (task, fd, POLLIN | POLLOUT);''', '''    int watched = hev_task_mod_fd (task, fd, POLLIN | POLLOUT);
    if (watched < 0)
        watched = hev_task_add_fd (task, fd, POLLIN | POLLOUT);
#if defined(FV_HEV_CHANNELS)
    if (watched >= 0 && num > 0)
        fv_rx_attach (HEV_SOCKS5 (self), fd);
#endif''')
    anchor = '    hev_free (msgv);'
    session.write_text(replace(text, anchor, '''#if defined(FV_HEV_CHANNELS)
    fv_rx_retire (HEV_SOCKS5 (self));
#endif
''' + anchor))
    # A second, idempotent retirement guards a teardown without normal
    # splice completion. Bind/connect failures occur before registration.
    client_udp = core / 'hev-socks5-client-udp.c'
    anchor = '    if (self->fd >= 0) {\n        hev_task_del_fd'
    client_udp.write_text(replace(client_udp.read_text(), anchor, '''#if defined(FV_HEV_CHANNELS)
    fv_rx_retire (HEV_SOCKS5 (self));
#endif
''' + anchor))
    udp = core / 'hev-socks5-udp.c'
    udp.write_text(replace(udp.read_text(), '''    res = hev_task_io_socket_recvmmsg (fd, mvec, num, nonblock, task_io_yielder,
                                       self);''', READ))


def build(src, out):
    sdk = subprocess.check_output(['xcrun', '--sdk', 'iphoneos', '--show-sdk-path'], text=True).strip()
    cc = 'xcrun --sdk iphoneos clang'
    with (out / 'build.log').open('w') as log:
        subprocess.run(['make', '-C', str(src), '-j4', 'REV_ID=00c7eb9', 'PP='+cc, 'CC='+cc,
                        'CFLAGS=-target arm64-apple-ios12.0 -isysroot '+sdk, 'static'],
                       check=True, stdout=log, stderr=subprocess.STDOUT)
    lib = out / 'libhev-socks5-tunnel.a'
    subprocess.run(['xcrun', 'libtool', '-static', '-no_warning_for_no_symbols', '-o', str(lib),
                    'bin/libhev-socks5-tunnel.a', 'third-part/lwip/bin/liblwip.a',
                    'third-part/yaml/bin/libyaml.a', 'third-part/hev-task-system/bin/libhev-task-system.a'],
                   cwd=src, check=True)
    symbols = subprocess.check_output(['xcrun', 'nm', '-ju', str(lib)], text=True).splitlines()
    expected = {f'_fv_rx_{s}' for s in ('register', 'unregister', 'pop', 'seen')}
    if {s for s in symbols if s.startswith('_fv_')} != expected:
        raise RuntimeError('Unexpected channel API')
    if subprocess.check_output(['xcrun', 'lipo', '-archs', str(lib)], text=True).strip() != 'arm64':
        raise RuntimeError('Expected iPhoneOS arm64')
    line = hashlib.sha256(lib.read_bytes()).hexdigest()+'  '+lib.name+'\n'
    (out / 'SHA256SUMS').write_text(line)
    print(line, end='')


def copy_source(source, destination):
    if source in destination.parents:
        raise ValueError('Output must be outside the input tree')
    destination.mkdir()
    os.environ['ZERO_AR_DATE'] = '1'
    os.environ['TMPDIR'] = str(destination)
    copy = destination / 'source'
    shutil.copytree(source, copy, symlinks=True, ignore=shutil.ignore_patterns('build', 'bin'))
    patch(copy)
    return copy


def offline(src, real):
    harness = FIXTURES / 'hev-udp'
    stubs = (harness / 'udp-errno-test.c').read_text().split('static int run (enum Mode')[0]
    for start, end in [('ssize_t fake_recvmsg (', 'ssize_t fake_sendmsg ('),
                       ('err_t udp_sendfrom (', 'int hev_socks5_addr_from_sockaddr6 (')]:
        stubs = stubs[:stubs.index(start)] + stubs[stubs.index(end):]
    stubs = replace(stubs, 'int hev_task_mod_fd (', 'static int watch_mode, watches;\nint hev_task_mod_fd (')
    stubs = replace(stubs, '{ assert (fd == 9912); return 0; }',
                    '{ assert (fd == 9912); ++watches; return watch_mode ? -1 : 0; }')
    stubs = replace(stubs, 'int hev_task_add_fd (HevTask *t, int fd, unsigned int e) { abort (); }',
                    'int hev_task_add_fd (HevTask *t, int fd, unsigned int e) { ++watches; return watch_mode == 2 ? -1 : 0; }')
    flags = ('-Drecvmsg=fake_recvmsg -Dconnect=fake_connect -Dgetpeername=fake_getpeername '
             '-Dgetsockname=fake_getsockname -Dgetsockopt=fake_getsockopt '
             '-Dsend=fake_send -DFV_CHANNEL_UNIT_TEST')
    if real:
        flags += ' -DREAL_CHANNELS'
    runner = replace((harness / 'run.sh').read_text(), '-Drecvmsg=fake_recvmsg', flags)
    test = (FIXTURES / 'intel_attribution/test_udp_drain.c').read_text().split('static void check (')[0]
    # Two distinct UDP fds can be live at once. Only the fake system boundary
    # accepts both numbers. The HEV adapter still enforces a single owner.
    stubs = replace(stubs, 'getfd (HevSocks5UDP *self) { return 9912; }',
                    'getfd (HevSocks5UDP *self) { return HEV_SOCKS5_CLIENT_UDP (self)->fd; }')
    test = replace(test, 'fd == 9912 && flags == MSG_DONTWAIT',
                   '(fd == 9912 || fd == 9922) && flags == MSG_DONTWAIT')
    core = src / 'src/core/src'
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        for out, cfile, start, end in [
            ('auth.inc', 'hev-socks5-client.c', 'static int\nhev_socks5_client_read_auth_creds (',
             'static int\nhev_socks5_client_read_response ('),
            ('destructor.inc', 'hev-socks5-client-udp.c', 'static void\nhev_socks5_client_udp_destruct (',
             'static void *\nhev_socks5_client_udp_iface ('),
        ]:
            text = (core / cfile).read_text()
            (path / out).write_text(text[text.index(start):text.index(end)])
        body = Path(__file__).with_name('hev_channels_test.c.in').read_text()
        (path / 'udp-errno-test.c').write_text(stubs + test + body)
        (path / 'run.sh').write_text(runner)
        if real:
            shutil.copyfile(Path(__file__).with_name('udp_channels.c'), path / 'udp_channels.c')
        subprocess.run(['bash', str(path / 'run.sh'), str(src)], check=True)


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    root = Path(sys.argv[1]).resolve(strict=True)
    out = Path(sys.argv[2]).resolve()
    src = copy_source(root, out)
    subprocess.run(['bash', str(FIXTURES / 'hev-udp/run.sh'), str(src)], check=True)
    subprocess.run([sys.executable, '-B', str(FIXTURES / 'intel_attribution/test_udp_drain.py'), str(src)], check=True)
    offline(src, real=False)
    offline(src, real=True)
    build(src, out)
