"""Run offline tests on a disposable Darwin HEV tree after udp_drain.py."""
from pathlib import Path
import subprocess
import sys
import tempfile


def main(src):
    here = Path(__file__).resolve().parent
    offline = here.parent / 'hev-udp'
    # Reuse the r2 host boundary stubs and compiler flags with a scripted
    # datagram source. No socket is created and even connect is stubbed.
    stubs = (offline / 'udp-errno-test.c').read_text()
    stubs = stubs[:stubs.index('static int run (enum Mode')]
    for start, end in [('ssize_t fake_recvmsg (', 'ssize_t fake_sendmsg ('),
                       ('err_t udp_sendfrom (', 'int hev_socks5_addr_from_sockaddr6 (')]:
        stubs = stubs[:stubs.index(start)] + stubs[stubs.index(end):]
    runner = (offline / 'run.sh').read_text()
    if '-Drecvmsg=fake_recvmsg' not in runner:
        raise ValueError('Expected the offline HEV test compiler flags')
    runner = runner.replace('-Drecvmsg=fake_recvmsg',
                            '-Drecvmsg=fake_recvmsg -Dconnect=fake_connect')
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp)
        (path / 'udp-errno-test.c').write_text(stubs + (here / 'test_udp_drain.c').read_text())
        (path / 'run.sh').write_text(runner)
        subprocess.run(['bash', str(path / 'run.sh'), str(src.resolve())], check=True)


if __name__ == '__main__':
    main(Path(sys.argv[1]))
