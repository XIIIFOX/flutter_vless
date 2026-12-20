"""Generate an optional Go build overlay. The pinned checkout remains unmodified."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
PINS = {
    "android": "d7da52490b205d608ac0468164be624aa0cf06b402c0dc67b5c3b40c720f64a0",
    "windows": "f97317b1493819bf36dfdbb83fa425e10cae389898595bf217c72ce453382d9c",
}
MARK = "go func() {\n\t\tio.Copy(io.Discard, c)"
HOOK = "pc = fvLocalQueue(pc, ss.Addr(), addr.UDPAddr(), ss.user != \"\" && ss.pass != \"\")\n\t"


def render(original, platform):
    # Both application Close and control EOF must operate on the wrapper.
    raw = original.replace(b"\r\n", b"\n")
    if hashlib.sha256(raw).hexdigest() != PINS[platform]:
        raise ValueError("Unexpected tun2socks implementation")
    text = raw.decode("utf-8")
    if text.count(MARK) != 1 or text.count("bindAddr := addr.UDPAddr()") != 1:
        raise ValueError("Unexpected SOCKS UDP control ownership")
    return text.replace(MARK, HOOK + MARK)


def prepare(src, out, platform):
    src = src.resolve(strict=True)
    cache = Path(subprocess.check_output(["go", "env", "GOMODCACHE"], cwd=src, text=True, timeout=30).strip()).resolve()
    if any(tree == cache or cache in tree.parents for tree in (src, out.resolve())):
        raise ValueError("Go overlays need an independent copy outside GOMODCACHE")
    file = src / "proxy/socks5.go"
    if file.resolve(strict=True) != file or not file.is_file():
        raise ValueError("Unexpected SOCKS source file")
    override = render(file.read_bytes(), platform)
    out = out.resolve()
    if out == src or src in out.parents or out.exists():
        raise ValueError("Use a fresh directory outside tun2socks")
    inputs = ["adaptive.go", "capacity_unix.go", "capacity_windows.go", "adaptive_test.go", "association_test.go"]
    for name in inputs:
        if (file.parent / name).exists() or (file.parent / name).is_symlink():
            raise ValueError("Overlay filename collision")
    out.mkdir(mode=0o700)
    copy = out / file.name
    copy.write_text(override)
    mapping = {str(file): str(copy)}
    for name in inputs:
        dest = out / name
        dest.write_bytes((HERE / (name + ".in")).read_bytes())
        mapping[str(file.parent / name)] = str(dest)
    (out / "overlay.json").write_text(json.dumps({"Replace": mapping}, indent=2) + "\n")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("platform", choices=PINS)
    cli.add_argument("source", type=Path)
    cli.add_argument("out", type=Path)
    args = cli.parse_args()
    prepare(args.source, args.out, args.platform)
