"""Bound one Darwin UDP receive turn in a disposable r2 HEV source tree."""
from pathlib import Path
import sys

from instrument import replace


SIGNATURE = """static int
hev_socks5_session_udp_fwd_b (HevSocks5SessionUDP *self, HevSocks5UDPMsg *msgv,
                              char *buf, unsigned int num)"""

WRAPPER = SIGNATURE + """
{
    int pressure = 0;
#if defined(__APPLE__) && !defined(MSG_WAITFORONE)
    HevSocks5 *base = HEV_SOCKS5 (self);
    if (num && base->type == HEV_SOCKS5_TYPE_UDP_IN_UDP && base->udp_associated) {
        /* Darwin's fallback reads one datagram per MSG_DONTWAIT call. Parse
         * and forward before reading another so malformed packets and hard
         * errors cannot discard earlier progress or consume later packets. */
        for (unsigned int i = 0; i < num; ++i) {
            int res = hev_socks5_session_udp_fwd_b_once (
                self, msgv + i, buf + UDP_SOCKS5_RECV_BUF_SIZE * i, 1, &pressure);
            if (res < 0)
                return res;
            if (!res)
                return i != 0;
            if (pressure || !base->timeout)
                break;
        }
        return 1;
    }
#endif
    return hev_socks5_session_udp_fwd_b_once (self, msgv, buf, num, &pressure);
}
"""


def patch(src):
    path = src / 'src/hev-socks5-session-udp.c'
    session = path.read_text()
    core = (src / 'src/core/src/hev-socks5-udp.c').read_text()
    task = (src / 'third-part/hev-task-system/src/lib/io/socket/hev-task-io-socket.c').read_text()
    if ('res = hev_socks5_udp_recvmmsg (HEV_SOCKS5_UDP (self), msgv, num, 1);' not in session
            or 'nonblock = MSG_DONTWAIT;' not in core
            or 'hev_task_io_socket_recvmmsg (fd, mvec, num, nonblock,' not in core
            or 'r = recvmsg (fd, &msgv[c].msg_hdr, flags & ~MSG_WAITALL);' not in task):
        raise ValueError('Expected the nonblocking Darwin r2 UDP path')
    once = SIGNATURE[:-1].replace('_fwd_b (', '_fwd_b_once (') + ', int *pressure)'
    session = replace(session, SIGNATURE + '\n{', once + '\n{')
    sleep = '            hev_task_sleep (1);'
    session = replace(session, sleep, '            *pressure = 1;\n' + sleep)
    end = '    /* The socket made progress even when every consumed datagram was dropped. */\n    return 1;\n}\n'
    session = replace(session, end, end + '\n' + WRAPPER)
    path.write_text(session)


if __name__ == '__main__':
    patch(Path(sys.argv[1]))
