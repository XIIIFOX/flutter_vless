"""Offline checks for the temporary Intel MTU candidate. No HEV worker runs."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from mtu_hev import prepare


class Capacity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        src = self.root / 'src'
        src.mkdir()
        self.header = src / 'hev-config-const.h'
        self.header.write_text('/* A 4000-byte IPv4 packet */\nstatic const int UDP_SOCKS5_RECV_BUF_SIZE = 4234;')
        self.main = src / 'hev-main.c'
        self.main.write_text('return UDP_SOCKS5_RECV_BUF_SIZE >= 4234 ? 4000 : 0;')
        self.udp = src / 'hev-socks5-session-udp.c'
        self.udp.write_text('''msgv = hev_malloc (num * (sizeof (*msgv) + UDP_SOCKS5_RECV_BUF_SIZE));
        msgv[i].buf = buf + UDP_SOCKS5_RECV_BUF_SIZE * i;
        msgv[i].len = UDP_SOCKS5_RECV_BUF_SIZE;
        if (msgv[i].truncated) continue;''')

    def test_capacity_covers_largest_header(self):
        prepare(self.root)
        self.assertIn('UDP_SOCKS5_RECV_BUF_SIZE = 8234;', self.header.read_text())
        self.assertEqual(self.main.read_text(), 'return UDP_SOCKS5_RECV_BUF_SIZE >= 8234 ? 8000 : 0;')
        with self.assertRaises(ValueError):
            prepare(self.root)

    def test_no_partial_edits_on_drift(self):
        for path in (self.udp, self.main):
            before = path.read_text()
            path.write_text('')
            with self.assertRaises(ValueError):
                prepare(self.root)
            self.assertIn('4234', self.header.read_text())
            path.write_text(before)


def check_library(archive):
    src = archive.parent.parent / 'source' / 'src'
    with tempfile.TemporaryDirectory() as tmp:
        program = Path(tmp) / 'config.c'
        program.write_text(r'''
#include <stdio.h>
#include "hev-main.h"
#include "hev-config.h"

int main(int argc, char **argv) {
    (void)argv;
    const unsigned char yaml[] =
        "tunnel:\n  mtu: 8000\nmisc:\n  task-stack-size: 86016\n  tcp-buffer-size: 65536\n";
    const unsigned char limited[] =
        "tunnel:\n  mtu: 8000\nmisc:\n  task-stack-size: 86016\n  tcp-buffer-size: 65536\n  udp-copy-buffer-nums: 5\n";
    int bounded = argc == 2;
    if (hev_config_init_from_str(bounded ? limited : yaml,
            (bounded ? sizeof(limited) : sizeof(yaml)) - 1) != 0) return 1;
    unsigned mtu = hev_socks5_tunnel_flutter_vless_max_mtu();
    int batch = hev_config_get_misc_udp_copy_buffer_nums();
    int stack = hev_config_get_misc_task_stack_size();
    printf("HEV max MTU %u, UDP batch %d, task stack %d\n", mtu, batch, stack);
    int ok = mtu == 8000 && hev_config_get_tunnel_mtu() == mtu &&
             batch == (bounded ? 5 : 10) && stack == (bounded ? 86016 : 20480 + 8234 * batch);
    hev_config_fini();
    return ok ? 0 : 1;
}
''')
        binary = Path(tmp) / 'config'
        subprocess.run(['xcrun', 'clang', '-Wall', '-Wextra', '-Werror', '-I', src,
                        program, archive, '-o', binary], check=True)
        subprocess.run([binary], check=True, timeout=10)
        subprocess.run([binary, 'bounded'], check=True, timeout=10)


if __name__ == '__main__':
    if len(sys.argv) == 2:
        check_library(Path(sys.argv.pop()).resolve())
    unittest.main()
