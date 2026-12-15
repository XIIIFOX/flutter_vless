"""Raise the MTU capability of the disposable HEV CPU experiment only."""
from pathlib import Path
import sys


MTU = 8000
# A full IPv4 UDP payload and the longest SOCKS5 domain-address header.
CAPACITY = MTU - 20 - 8 + (2 + 1 + 1 + 1 + 255 + 2)


def replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError(f'Unexpected HEV r2 source at {old!r}')
    return text.replace(old, new)


def prepare(root):
    src = root / 'src'
    constants = src / 'hev-config-const.h'
    main = src / 'hev-main.c'
    # The r2 session owns one bounded heap allocation. Its existing stack
    # floor also follows the UDP capacity for both arms of the experiment.
    udp = (src / 'hev-socks5-session-udp.c').read_text()
    for anchor in ('msgv = hev_malloc (num * (sizeof (*msgv) + UDP_SOCKS5_RECV_BUF_SIZE));',
                   'msgv[i].buf = buf + UDP_SOCKS5_RECV_BUF_SIZE * i;',
                   'msgv[i].len = UDP_SOCKS5_RECV_BUF_SIZE;',
                   'if (msgv[i].truncated)'):
        if udp.count(anchor) != 1:
            raise ValueError(f'Unexpected HEV UDP session at {anchor!r}')
    header = replace_once(constants.read_text(), 'A 4000-byte IPv4 packet', f'A {MTU}-byte IPv4 packet')
    header = replace_once(header, 'UDP_SOCKS5_RECV_BUF_SIZE = 4234;',
                          f'UDP_SOCKS5_RECV_BUF_SIZE = {CAPACITY};')
    code = replace_once(main.read_text(), 'return UDP_SOCKS5_RECV_BUF_SIZE >= 4234 ? 4000 : 0;',
                        f'return UDP_SOCKS5_RECV_BUF_SIZE >= {CAPACITY} ? {MTU} : 0;')
    constants.write_text(header)
    main.write_text(code)


if __name__ == '__main__':
    prepare(Path(sys.argv[1]))
