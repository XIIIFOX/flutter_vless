#!/usr/bin/env python3
"""Build a diagnostic iPhoneOS HEV slice without changing the drain tree.

python3 -B tool/fixtures/ios_owned_profile/hev_queue.py \
    build/dec16-udp/hev/drain/source build/dec16-udp/qhev

The final link must supply fv_udp_pop and fv_udp_seen. The provider must
validate BOTH endpoints and the association on the first wire reply, wake
the receiver via its normal socket, and invalidate state before fd reuse.
"""
from pathlib import Path
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile


FIXTURES = Path(__file__).resolve().parents[1]
DIGESTS = {
    'src/core/src/hev-socks5-udp.c': '13e20b8c5dcec0ec157ad14ac6403307699f8cfaddbe048a5b69c855fc6e4c7a',
    'src/core/src/hev-socks5.h': 'dbdb8e694e5fb8abd3fa15b75ecbd8b9e7a9d1fd1c3561d01f81be08606c08f3',
    'src/core/src/hev-socks5.c': 'c5533250e3c209ee3b86a6d24db04500c5b5116cd42d4c8aff501b2ab53b8735',
    'src/hev-socks5-session-udp.c': '66b182e2bc97d83ed49d251a5a81991b186cf6bdcc0b1371becad3b5b6721b2a',
}

HOOK = r'''
#include <TargetConditionals.h>
#if (TARGET_OS_IOS && !TARGET_OS_SIMULATOR) || defined(FV_QUEUE_UNIT_TEST)
#define FV_QUEUE_ADAPTER 1
#include <arpa/inet.h>

extern int fv_udp_pop (int fd, struct msghdr *msg);
extern void fv_udp_seen (int fd, struct msghdr *msg, size_t actual);

/* The UDP fd belongs to this single HEV association until destruction.
 * HEV uses an AF_INET6 socket even for an IPv4 SOCKS5 reply. */
static int
fv_connected_loopback (int fd)
{
    struct sockaddr_storage ss = { 0 };
    socklen_t len = sizeof (ss);
    if (getpeername (fd, (struct sockaddr *)&ss, &len) != 0)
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
#endif
'''

READ = r'''#ifdef FV_QUEUE_ADAPTER
    HevSocks5 *assoc = HEV_SOCKS5 (self);
    int queued = 0;
    int eligible = num && nonblock && !needs_peer &&
                   assoc->type == HEV_SOCKS5_TYPE_UDP_IN_UDP;
    if (eligible) {
        int saved = errno;
        if (!assoc->fv_loopback)
            assoc->fv_loopback = fv_connected_loopback (fd) ? 1 : -1;
        eligible = assoc->fv_loopback == 1;
        if (eligible)
            queued = fv_udp_pop (fd, &mvec[0].msg_hdr);
        errno = saved;
    }
    if (queued > 0) {
        if ((size_t)queued > iov[0].iov_len)
            mvec[0].msg_hdr.msg_flags |= MSG_TRUNC;
        mvec[0].msg_len = queued;
        res = 1;
    } else {
#endif
        res = hev_task_io_socket_recvmmsg (fd, mvec, num, nonblock,
                                           task_io_yielder, self);
#ifdef FV_QUEUE_ADAPTER
        if (eligible && res == 1 && !(mvec[0].msg_hdr.msg_flags & MSG_TRUNC)) {
            int saved = errno;
            fv_udp_seen (fd, &mvec[0].msg_hdr, mvec[0].msg_len);
            errno = saved;
        }
    }
#endif'''


def replace(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f'Unexpected template near {old!r}')
    return text.replace(old, new)


def patch(src):
    for name, sha in DIGESTS.items():
        path = src / name
        if path.resolve() != path or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError(f'Expected the verified iOS drain tree at {name}')
    core = src / 'src/core/src'
    header = core / 'hev-socks5.h'
    field = '    HevSocks5AddrFamily addr_family;'
    header.write_text(replace(header.read_text(), field, field + '\n    int fv_loopback;'))
    base = core / 'hev-socks5.c'
    init = '    self->timeout = -1;'
    base.write_text(replace(base.read_text(), init, init + '\n    self->fv_loopback = 0;'))
    udp = core / 'hev-socks5-udp.c'
    anchor = '#define UDP_BUF_SIZE 1500'
    text = replace(udp.read_text(), anchor, anchor + '\n' + HOOK)
    udp.write_text(replace(text, '''    res = hev_task_io_socket_recvmmsg (fd, mvec, num, nonblock, task_io_yielder,
                                       self);''', READ))


STUBS = r'''
static int family, pops, seen, queued, endpoint_checks;
int fake_getpeername (int fd, struct sockaddr *addr, socklen_t *len)
{
    assert (fd == 9912 && *len >= sizeof (struct sockaddr_in6));
    ++endpoint_checks;
    if (!family) return -1;
    if (family == 4) {
        struct sockaddr_in v4 = { .sin_family = AF_INET, .sin_port = htons (45678) };
        v4.sin_addr.s_addr = htonl (INADDR_LOOPBACK);
        memcpy (addr, &v4, sizeof (v4));
        *len = sizeof (v4);
    } else {
        struct sockaddr_in6 v6 = { .sin6_family = AF_INET6, .sin6_port = htons (45678) };
        v6.sin6_addr.s6_addr[10] = v6.sin6_addr.s6_addr[11] = 255;
        v6.sin6_addr.s6_addr[12] = 127;
        v6.sin6_addr.s6_addr[15] = family == 6 ? 1 : 2;
        memcpy (addr, &v6, sizeof (v6));
        *len = sizeof (v6);
    }
    return 0;
}
int fv_udp_pop (int fd, struct msghdr *msg)
{
    assert (fd == 9912 && !msg->msg_flags && !msg->msg_name);
    assert (msg->msg_iovlen == 1 && msg->msg_iov[0].iov_len == 4234);
    ++pops;
    if (!queued || !seen) return 0;
    unsigned char frame[] = {0, 0, 0, 1, 192, 0, 2, 42, 0xb2, 0x6e, 0xa5, 'Q'};
    memcpy (msg->msg_iov[0].iov_base, frame, sizeof (frame));
    --queued;
    return sizeof (frame);
}
void fv_udp_seen (int fd, struct msghdr *msg, size_t actual)
{
    assert (fd == 9912 && !msg->msg_flags && actual == 12);
    assert (msg->msg_iovlen == 1 && ((char *)msg->msg_iov[0].iov_base)[11] != 'Q');
    ++seen;
}
'''

CASES = r'''
    puts ("Darwin UDP drain: 14 offline cases passed");
    for (int i = 4; i <= 6; i += 2) {
        family = i;
        pops = seen = endpoint_checks = 0;
        queued = 2;
        check (5, 1, GOOD, "a^b.", 4, 1, "aQQb");
        assert (pops == 5 && seen == 2 && !queued && endpoint_checks == 1);
    }
    pops = seen = endpoint_checks = 0;
    check (5, 0, GOOD, "ab", 1, 1, "a");
    assert (!pops && !seen && !endpoint_checks);
    family = 7;
    check (5, 1, GOOD, "a.", 2, 1, "a");
    assert (!pops && !seen && endpoint_checks == 1);
    family = 6;
    check (5, 1, GOOD, "*.", 2, 1, "");
    assert (pops == 2 && !seen);
    check (5, 1, GOOD, "!", 1, -1, "");
    assert (pops == 3 && !seen);
    puts ("HEV queue: 6 offline cases passed");
'''



# Exercise the real C ring as well, without opening a socket. The scripted
# recvmsg boundary replays the single native head validated by fake_send.
PAIR = r'''
static int fake_endpoint (int fd, struct sockaddr *addr, socklen_t *len, int peer)
{
    assert ((fd == 9912 || fd == 9913) && *len >= sizeof (struct sockaddr_in6));
    uint16_t port = htons (fd == 9912 ? (peer ? 3001 : 3002) : (peer ? 3002 : 3001));
    if (fd == 9913) {
        struct sockaddr_in v4 = { .sin_family = AF_INET, .sin_port = port };
        v4.sin_addr.s_addr = htonl (INADDR_LOOPBACK);
        memcpy (addr, &v4, sizeof (v4));
        *len = sizeof (v4);
    } else {
        struct sockaddr_in6 v6 = { .sin6_family = AF_INET6, .sin6_port = port };
        v6.sin6_addr.s6_addr[10] = v6.sin6_addr.s6_addr[11] = 255;
        v6.sin6_addr.s6_addr[12] = 127;
        v6.sin6_addr.s6_addr[15] = 1;
        memcpy (addr, &v6, sizeof (v6));
        *len = sizeof (v6);
    }
    return 0;
}
int fake_getpeername (int fd, struct sockaddr *addr, socklen_t *len)
{
    return fake_endpoint (fd, addr, len, 1);
}
int fake_getsockname (int fd, struct sockaddr *addr, socklen_t *len)
{
    return fake_endpoint (fd, addr, len, 0);
}
int fake_getsockopt (int fd, int level, int name, void *val, socklen_t *len)
{
    assert (level == SOL_SOCKET && name == SO_TYPE && *len == sizeof (int));
    *(int *)val = SOCK_DGRAM;
    return 0;
}
ssize_t fake_send (int fd, const void *buf, size_t count, int flags)
{
    assert (fd == 9913 && count == 12 && flags == MSG_DONTWAIT);
    assert (((const char *)buf)[11] == 'a');
    return count;
}
#define send fake_send
#define getsockname fake_getsockname
#define getsockopt fake_getsockopt
'''

PAIR_CASES = r'''
    unsigned char frame[] = {0, 0, 0, 1, 192, 0, 2, 42, 0xb2, 0x6e, 0xa5, 'a'};
    for (int i = 0; i < 8; ++i) {
        frame[11] = 'a' + i;
        assert (fv_udp_push (9913, frame, sizeof (frame)) == 1);
    }
    check (10, 1, GOOD, "a.", 2, 1, "abcdefgh");
    assert (fv_udp_stat (0) == 1 && fv_udp_stat (1) == 7 &&
            fv_udp_stat (2) == 7 && fv_udp_stat (3) == 0);
    puts ("HEV and C queue: 8 exact replies, 1 native head, 7 pops, no errors");
'''


def offline(src):
    harness = FIXTURES / 'hev-udp'
    stubs = (harness / 'udp-errno-test.c').read_text().split('static int run (enum Mode')[0]
    for start, end in [('ssize_t fake_recvmsg (', 'ssize_t fake_sendmsg ('),
                       ('err_t udp_sendfrom (', 'int hev_socks5_addr_from_sockaddr6 (')]:
        stubs = stubs[:stubs.index(start)] + stubs[stubs.index(end):]
    runner = replace((harness / 'run.sh').read_text(), '-Drecvmsg=fake_recvmsg',
                     '-Drecvmsg=fake_recvmsg -Dconnect=fake_connect -Dgetpeername=fake_getpeername -DFV_QUEUE_UNIT_TEST')
    test = (FIXTURES / 'intel_attribution/test_udp_drain.c').read_text()
    test = replace(test, '    puts ("Darwin UDP drain: 14 offline cases passed");', CASES)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / 'udp-errno-test.c').write_text(stubs + STUBS + test)
        (path / 'run.sh').write_text(runner)
        subprocess.run(['bash', str(path / 'run.sh'), str(src)], check=True)
        ring = Path(__file__).with_name('udp_queue.c').read_text()
        combined = replace(test, CASES, PAIR_CASES)
        (path / 'udp-errno-test.c').write_text(stubs + PAIR + ring + '\n' + combined)
        subprocess.run(['bash', str(path / 'run.sh'), str(src)], check=True)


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
    for symbol in ('_fv_udp_pop', '_fv_udp_seen'):
        if symbols.count(symbol) != 1:
            raise RuntimeError(f'Missing expected reference to {symbol}')
    if subprocess.check_output(['xcrun', 'lipo', '-archs', str(lib)], text=True).strip() != 'arm64':
        raise RuntimeError('Expected iPhoneOS arm64')
    line = hashlib.sha256(lib.read_bytes()).hexdigest()+'  '+lib.name+'\n'
    (out / 'SHA256SUMS').write_text(line)
    print(line, end='')


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    source = Path(sys.argv[1]).resolve(strict=True)
    destination = Path(sys.argv[2]).resolve()
    if source in destination.parents:
        raise ValueError('Output must be outside the input tree')
    destination.mkdir()
    os.environ['ZERO_AR_DATE'] = '1'
    os.environ['TMPDIR'] = str(destination)
    copy = destination / 'source'
    shutil.copytree(source, copy, symlinks=True, ignore=shutil.ignore_patterns('build', 'bin'))
    patch(copy)
    offline(copy)
    build(copy, destination)
