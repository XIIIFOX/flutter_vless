"""Prepare or verify the disposable four-packet HEV downlink trial at MTU 8000."""
import argparse
import json
import subprocess
import tempfile
from pathlib import Path

from intel_history import require
from mtu_hev import replace_once


FIXTURE = Path(__file__).resolve().parents[1]/'hev-batch'
MARKER = 'FV_HEV_BATCH_STATS='


def prepare(src, bridge, output):
    """Keep the original bridge for the control. Only the candidate arms its socketpair."""
    root = subprocess.check_output(['git', '-C', src, 'rev-parse', '--show-toplevel'], text=True).strip()
    require(Path(root).resolve() == src.resolve(), 'expected an isolated HEV checkout')
    require(output.resolve() != bridge.resolve(), 'the reference bridge must stay intact')
    require('UDP_SOCKS5_RECV_BUF_SIZE >= 8234 ? 8000 : 0;' in (src/'src/hev-main.c').read_text(),
            'prepare the 8000-byte HEV trial first')

    # The original experiment added the declarations next to optional churn counters.
    # This experiment has no need for those counters or their locks.
    header = src/'src/hev-main.h'
    anchor = 'void hev_socks5_tunnel_quit (void);'
    declarations = replace_once(header.read_text(), anchor, anchor + '''
void fv_arm_tcp_batch_fd (int fd);
void fv_disarm_tcp_batch_fd (int fd);''')
    patch = (FIXTURE/'hev.patch').read_text()
    patch = replace_once(patch, 'FV_COUNT = 8, FV_MTU = 4000', 'FV_COUNT = 4, FV_MTU = 8000')
    patch = replace_once(patch, '2..8 big-endian', '2..4 big-endian')
    patch = replace_once(patch, 'append #9', 'append #5')
    patch = replace_once(patch, 'if (tun_fd >= 0 && expected_fd == tun_fd)',
                         'if (tun_fd >= 0 && expected_fd == tun_fd && hev_config_get_tunnel_mtu () == FV_MTU)')
    apply = ['git', '-C', src, 'apply', '--exclude=src/hev-main.h']
    subprocess.run([*apply, '--check', '-'], input=patch, text=True, check=True)

    swift = (FIXTURE/'swift.patch').read_text()
    for old, new in [('4 + 8 * (2 + 4000)', '4 + 4 * (2 + 8000)'),
                     ('256 - 8', '256 - 4'), ('packets.count - start < 8', 'packets.count - start < 4'),
                     ('mtu: min(4000, mtu)', 'mtu: mtu'),
                     ('guard frame.count >= 4, frame.count <= maxGroupBytes,',
                      'guard mtu == 8000, frame.count >= 4, frame.count <= maxGroupBytes,'),
                     ('fv_arm_tcp_batch_fd(workerDescriptor)',
                      'if mtu == 8000 { fv_arm_tcp_batch_fd(workerDescriptor) }')]:
        swift = replace_once(swift, old, new)
    with tempfile.TemporaryDirectory() as tmp:
        candidate = Path(tmp)/'TunnelPacketBridge.swift'
        candidate.write_bytes(bridge.read_bytes())
        subprocess.run(['patch', '-F', '0', '-s', candidate], cwd=tmp, input=swift, text=True, check=True)
        subprocess.run([*apply, '-'], input=patch, text=True, check=True)
        header.write_text(declarations)
        output.parent.mkdir(exist_ok=True, parents=True)
        output.write_bytes(candidate.read_bytes())


def validate(stats, phase):
    keys = ('packets', 'bytes', 'datagrams', 'groups', 'fallbacks', 'aborts', 'waits', 'recoveries', 'cancelled')
    require(all(type(stats[k]) is int and stats[k] >= 0 for k in keys), 'invalid HEV counters')
    require(not stats['aborts'] and not stats['cancelled'], 'aborted or cancelled TCP output')
    require(stats['recoveries'] <= stats['waits'] and bool(stats['waits']) == bool(stats['recoveries']),
            'incomplete backpressure recovery')
    groups, datagrams, packets = stats['groups'], stats['datagrams'], stats['packets']
    # Each successful non-group datagram carries one packet. HEV also emits
    # ungrouped control frames outside the measured tcp_output calls.
    grouped = packets - (datagrams-groups)
    require(0 < groups <= datagrams and 2*groups <= grouped <= 4*groups,
            'missing or inconsistent two-to-four packet groups')
    require(24*packets <= stats['bytes'] <= 8004*packets and packets <= phase['down_packets'],
            'invalid batch accounting')
    require(phase['tunnel_mtu'] == 8000 and phase['tcp_client_snd_mss'] == 7960,
            'wrong MTU or TCP MSS')
    require(phase['verified_bytes'] == phase['tcp_client_kernel_rx_bytes'] > 0 and not phase['failed'],
            'incomplete transfer')
    return dict(phase=phase['phase'], **stats, grouped_packets=grouped,
                datagrams_saved=packets-datagrams)


def verify(log):
    native = json.loads(log.with_suffix('.json').read_text())
    stats = [json.loads(line[len(MARKER):]) for line in log.read_text().splitlines() if line.startswith(MARKER)]
    require(len(stats) == 2 and [p['phase'] for p in native['phases']] == ['first_connection', 'reconnected'],
            'need separate HEV receipts for transfer and reconnect')
    require(native['worker_lifecycle_verified'] and native['exact_transfer_verified']
            and native['exact_owned_host_route_restored'] and native['vision']['verified'],
            'incomplete Vision transfer or cleanup')
    for item, phase in zip(stats, native['phases']):
        print(json.dumps(validate(item, phase)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', type=Path, metavar='LOG')
    parser.add_argument('paths', nargs='*', type=Path, metavar='PATH')
    args = parser.parse_args()
    if args.verify and not args.paths:
        verify(args.verify)
    elif not args.verify and len(args.paths) == 3:
        prepare(*args.paths)
    else:
        parser.error('pass HEV_SOURCE INPUT_BRIDGE OUTPUT_BRIDGE or --verify LOG')
