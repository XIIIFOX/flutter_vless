"""Verify the channels-wait tree and prepare a disposable HEV pressure probe."""
import argparse
from hashlib import sha256
from pathlib import Path
import shutil

HERE = Path(__file__).resolve().parent
BUILD = HERE.parents[3] / "build"
PINS = {
    "src": "0fe7b190eadf76c9ccc56256c3fc511108a802d7dbc18ae78723a2d01b991f47",
    "third-part/hev-task-system": "bef10e8e964791b77c87aa55077ddd5cb4c2134a37a87b53923946af4bd58459",
    "third-part/lwip": "37b9d36880c8d1d79cba51b879fc409d82c79fd31330b0cd26708a8c991a7197",
}


def verify(root):
    for path, expected, digest in (
        (HERE.parent / "udp_channels.c", HERE.parent / "udp_channels.c",
         "cae5b7b8db046099fefe52e568abc33c5c1b44908beac17c16f954c1b1a05299"),
        (root / "third-part/yaml/include/yaml.h", root / "third-part/yaml/src/yaml.h",
         "eb808d2552fd4241b5dc912f2b654ce3ad9feb053e0d76cfa6ea6fbd1b463d91"),
    ):
        if path.resolve(strict=True) != expected or sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(f"Expected pinned header or registry at {path.name}")
    for folder, expected in PINS.items():
        h = sha256()
        for path in sorted((root / folder).rglob("*")):
            relative = path.relative_to(root)
            if {"build", "bin", ".git"}.intersection(relative.parts):
                continue
            if path.is_symlink() and root not in path.resolve(strict=True).parents:
                raise ValueError(f"External HEV link {relative}")
            if path.is_file() and (path.name == "Makefile" or path.suffix in (".h", ".c", ".S", ".mk")):
                h.update(str(relative).encode() + b"\0" + sha256(path.read_bytes()).digest())
        if h.hexdigest() != expected:
            raise ValueError(f"Expected pinned iOS channels-wait input for {folder}")


def once(text, key, value):
    if text.count(key) != 1:
        raise ValueError(f"Expected one occurrence of {key}")
    return text.replace(key, value)


def copy_source(root, out):
    root = root.resolve(strict=True)
    out = out.resolve()
    if (BUILD.is_symlink() or BUILD not in out.parents or root == out or
            root in out.parents or out in root.parents):
        raise ValueError("Use a fresh output in this worktree's build directory")
    verify(root)
    out.mkdir(parents=True, exist_ok=False)
    src = out / "source"
    shutil.copytree(root, src, symlinks=True, ignore=shutil.ignore_patterns("build", "bin", ".git"))
    verify(src)
    return src


def install(src):
    """Only call on the fresh, verified copy. No patch is active without the define."""
    if BUILD not in src.resolve().parents or src.name != "source":
        raise ValueError("Expected disposable source")
    verify(src)
    session = src / "src/hev-socks5-session-udp.c"
    writer = src / "src/hev-tunnel-macos.h"
    tunnel = src / "src/hev-socks5-tunnel.c"
    for path in (session, writer, tunnel):
        if path.resolve() != path or path.stat().st_nlink != 1:
            raise ValueError("Unshared HEV files required")
    text = session.read_text()
    marker = "static int\nhev_socks5_session_udp_fwd_b_once ("
    text = once(text, marker, '''#if defined(FV_HEV_PRESSURE) && FV_HEV_PRESSURE == 1 && defined(FV_HEV_CHANNELS)
#include "fv-pressure.h"
#endif

''' + marker)
    start = text.index("        hev_task_mutex_lock (self->mutex);\n        err = udp_sendfrom (")
    end = text.index("        pbuf_free (b);", start)
    # Keep the old implementation verbatim for unregistered/native sessions.
    original = text[start:end]
    text = once(text, original, '''#if defined(FV_HEV_PRESSURE) && FV_HEV_PRESSURE == 1 && defined(FV_HEV_CHANNELS)
        HevSocks5 *channel = HEV_SOCKS5 (self);
        if (channel->type == HEV_SOCKS5_TYPE_UDP_IN_UDP &&
            channel->udp_associated && channel->fv_rx_token) {
            err = fv_pressure_send (self, b, &saddr, port, pressure);
        } else
#endif
        {
''' + "".join("    " + line if line.strip() else line for line in original.splitlines(True)) + "        }\n\n")
    # lwIP can report success on a fragmented write even if an individual
    # output failed. Record actual acceptance at the syscall boundary.
    marker = "    /* Darwin reports socket buffer pressure using either error. */"
    hook = '''#if defined(FV_HEV_PRESSURE) && FV_HEV_PRESSURE == 1
#if (TARGET_OS_IOS && !TARGET_OS_SIMULATOR) || defined(FV_CHANNEL_UNIT_TEST)
    extern void fv_pressure_output (ssize_t, size_t, int);
    extern _Thread_local int fv_pressure_writer_active;
    int saved = errno;
    if (fv_pressure_writer_active) {
        fv_pressure_output (res, sizeof (type) + buf->tot_len, saved);
        /* A nonnegative return leaves errno unspecified. For a prefix-only
         * write the caller otherwise classifies stale errno as a real failure.
         * The observer has already marked the packet ambiguous, so the session
         * consumes the pressure indication without replaying it. */
        if (res >= 0 && (size_t)res <= sizeof (type))
            saved = EAGAIN;
    }
    errno = saved;
#endif
#endif
'''
    insertion = once(writer.read_text(), "#include <errno.h>", "#include <errno.h>\n#include <TargetConditionals.h>")
    insertion = once(insertion, marker, hook + marker)
    anchor = "static int\ntask_io_yielder"
    owner = once(tunnel.read_text(), anchor, '''#if defined(FV_HEV_PRESSURE) && FV_HEV_PRESSURE == 1
#if (TARGET_OS_IOS && !TARGET_OS_SIMULATOR) || defined(FV_CHANNEL_UNIT_TEST)
_Thread_local int fv_pressure_writer_active;
#endif
#endif

''' + anchor)
    with (session.parent / "fv-pressure.h").open("xb") as f:
        f.write((HERE / "pressure.h.in").read_bytes())
    writer.write_text(insertion)
    tunnel.write_text(owner)
    session.write_text(text)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("source", type=Path)
    cli.add_argument("out", type=Path)
    cli.add_argument("--enable", action="store_true", required=True, help="Prepare test sources only")
    args = cli.parse_args()
    src = copy_source(args.source, args.out)
    install(src)
    verify(args.source.resolve(strict=True))
    print(f"Test copy: {src}\nOpt in at compile time with -DFV_HEV_PRESSURE=1")
