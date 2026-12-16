"""Replay the private iOS pressure registry with the real Darwin HEV reader."""
import argparse
from pathlib import Path
import tempfile

from group_sdk import registry_suffix
from hev_channels_wait import host
from ios_pressure_sdk import HERE, registry


def verify(routing, hev):
    source = (routing / "Core/proxy/socks/fixture_channels_ios.c").read_text()
    if source != registry((HERE / "udp_channels.c").read_text() + registry_suffix(False)):
        raise ValueError("Expected the generated iOS pressure registry")
    with tempfile.TemporaryDirectory() as work:
        # host() stages the HEV test source in this directory. The host
        # producer is single-threaded, so fail if it ever requires a retry.
        tmp = Path(work)
        (tmp / "udp_channels.c").write_text(source + """
static int fv_tx_push(uint64_t token, const void *buf, size_t len)
{
    return fv_ios_offer(token, buf, len, 0);
}
""")
        host(hev.resolve(strict=True), tmp, False)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("routing", type=Path)
    cli.add_argument("hev_wait_source", type=Path)
    args = cli.parse_args()
    verify(args.routing, args.hev_wait_source)
