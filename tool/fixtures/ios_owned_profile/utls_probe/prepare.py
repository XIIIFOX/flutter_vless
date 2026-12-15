"""Inject one capacity reservation in a verified private uTLS module copy."""
import hashlib
from pathlib import Path
import shutil
import stat


VERSION = 'v1.8.3-0.20261108164504-a13c59ffe98b'
MODULE = 'github.com/refraction-networking/utls'
DIGEST = 'b4c524b115adc5c5e6e6eec28ad56e4021af1302ece963340ccd406fd14531b2'


def prepare():
    source = Path('modules') / (MODULE + '@' + VERSION)
    local = Path('utls')
    shutil.copytree(source, local)
    conn = local / 'conn.go'
    if hashlib.sha256(conn.read_bytes()).hexdigest() != DIGEST:
        raise ValueError('Expected the pinned uTLS reader')
    conn.chmod(stat.S_IRUSR | stat.S_IWUSR)
    text = conn.read_text()
    signature = 'func (c *Conn) readFromUntil(r io.Reader, n int) error {'
    if text.count(signature) != 1:
        raise ValueError('Unexpected reader signature')
    hook = ('var ProbeReadAhead int\n\n' + signature +
            '\n\tif c.rawInput.Cap()==0 && ProbeReadAhead>0 { c.rawInput.Grow(ProbeReadAhead) }')
    conn.write_text(text.replace(signature, hook))
    with open('go.mod', 'a') as f:
        f.write('\nreplace ' + MODULE + ' => ./utls\n')


if __name__ == '__main__':
    prepare()
