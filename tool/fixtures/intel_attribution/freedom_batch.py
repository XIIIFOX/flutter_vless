"""Install the opt-in macOS UDP read experiment after group_sdk.install."""
import hashlib
from pathlib import Path
import subprocess

HERE = Path(__file__).resolve().parent
READER = "Core/proxy/freedom/freedom.go"
METRICS = "mobile/desktop_vpn_metrics.go"
PINS = {
    READER: "c3b162c361d114612616fe0067ff47e63bf3b0f212ed66f1a2d1b02c608cc48a",
    METRICS: "77fc8ecc9e3dcdd068fdb5816d7eef97181769c4c07213912241e08ffcd5c854",
}
FIELDS = ("Enabled", "Calls", "Packets", "Multi", "Errors")


def replace(text, anchor, value):
    if text.count(anchor) != 1:
        raise ValueError(f"Expected exactly one occurrence of {anchor!r}")
    return text.replace(anchor, value)


def checked(root, path):
    file = root / path
    if file.resolve(strict=True) != file or not file.is_file() or file.stat().st_nlink != 1:
        raise ValueError(f"Expected an unshared SDK file at {file}")
    data = file.read_bytes()
    if hashlib.sha256(data).hexdigest() != PINS[path]:
        raise ValueError(f"Unexpected pinned input {path}")
    return data.decode()


def install(root):
    root = Path(root).resolve(strict=True)
    reader = checked(root, READER)
    metrics = checked(root, METRICS)
    directory = (root / READER).parent
    files = {
        directory / "fixture_read8_darwin.go": (HERE / "freedom_batch.go.in").read_text(),
        directory / "fixture_read8_other.go": (HERE / "freedom_batch_other.go.in").read_text(),
    }
    for path in files:
        if path.exists() or path.is_symlink():
            raise ValueError(f"Expected fresh SDK at {path}")
    anchor = "return &PacketReader{"
    files[root / READER] = replace(reader, anchor, """if r := fixtureRead8(c, h, defaultRule, UDPOverride, DialDest, counter); r != nil {
            return r
        }
        """ + anchor)
    anchor = "import ("
    metrics = replace(metrics, anchor, anchor + '\n"github.com/xtls/xray-core/proxy/freedom"')
    anchor = "type desktopVPNRuntimeMetrics struct {"
    declarations = "".join(
        '\nRead8%s %s `json:"read8_%s"`' % (key, "bool" if key == "Enabled" else "uint64", key.lower())
        for key in FIELDS)
    metrics = replace(metrics, anchor, anchor + declarations)
    anchor = "encoded, err := json.Marshal(snapshot)"
    files[root / METRICS] = replace(metrics, anchor,
        ", ".join("snapshot.Read8" + key for key in FIELDS) + " = freedom.ProbeRead8Metrics()\n" + anchor)
    formatted = {path: subprocess.check_output(["gofmt"], input=text, text=True)
                 for path, text in files.items()}
    for path, text in formatted.items():
        with path.open("w" if path in (root / READER, root / METRICS) else "x") as output:
            output.write(text)
