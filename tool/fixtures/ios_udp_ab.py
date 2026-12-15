"""Generate disposable iOS UDP HEV variants and reconcile one-session receipts."""
from pathlib import Path
import hashlib
import shutil
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent / 'intel_attribution'))
from instrument import replace


def prepare(source, folder, variant):
    if variant not in ('stock', 'single', 'drain'):
        raise ValueError('unknown HEV variant')
    target = folder / 'source'
    shutil.copytree(source, target, ignore=shutil.ignore_patterns('.git', 'build', 'bin', '*.o', '*.dep'))
    session = target / 'src/hev-socks5-session-udp.c'
    core = target / 'src/core/src/hev-socks5-udp.c'
    tunnel = target / 'src/hev-socks5-tunnel.c'
    if variant != 'stock':
        # The scheduler and its single UDP session run on one worker thread.
        # Add just one integer addition after a successful receive. No logging,
        # socket inspection, per-packet clock or cross-thread polling in flight.
        code = replace(core.read_text(), '    if (!HEV_SOCKS5 (self)->udp_associated) {\n        struct sockaddr *saddr',
                       '''    extern size_t fv_udp_reads;
    fv_udp_reads += res;
    if (!HEV_SOCKS5 (self)->udp_associated) {
        struct sockaddr *saddr''')
        core.write_text(code)
        code = replace(session.read_text(), '    num = hev_config_get_misc_udp_copy_buffer_nums ();\n    fd = hev_socks5_udp_get_fd (HEV_SOCKS5_UDP (self));',
                       '''    num = hev_config_get_misc_udp_copy_buffer_nums ();
    fd = hev_socks5_udp_get_fd (HEV_SOCKS5_UDP (self));
    extern int fv_udp_capacity, fv_udp_sessions, fv_udp_budget;
    socklen_t capacity_len = sizeof (fv_udp_capacity);
    fv_udp_budget = num;
    ++fv_udp_sessions;
    if (getsockopt (fd, SOL_SOCKET, SO_RCVBUF, &fv_udp_capacity, &capacity_len) < 0)
        fv_udp_capacity = -1;''')
        if variant == 'drain':
            # Keep upstream errors, EOF and EAGAIN behaviour. A turn is bounded,
            # only after association, with one datagram per nonblocking read.
            code = replace(code, '''        if (res_b >= 0)
            res_b = hev_socks5_session_udp_fwd_b (self, num);''',
                           '''        if (res_b >= 0) {
            HevSocks5 *s = HEV_SOCKS5 (self);
            if (s->type == HEV_SOCKS5_TYPE_UDP_IN_UDP && s->udp_associated && num == 10) {
                for (int j = 0; j < num; j++) {
                    res_b = hev_socks5_session_udp_fwd_b (self, 1);
                    if (res_b == 0) {
                        res_b = (j > 0);
                        break;
                    }
                    if (res_b < 0 || !s->timeout)
                        break;
                }
            } else {
                res_b = hev_socks5_session_udp_fwd_b (self, num);
            }
        }''')
        session.write_text(code)
        code = replace(tunnel.read_text(), 'static size_t stat_tx_packets;', '''#include <stdio.h>
size_t fv_udp_reads;
int fv_udp_capacity, fv_udp_sessions, fv_udp_budget, fv_fd_errors, fv_fd_errno;
static size_t stat_tx_packets;''')
        code = replace(code, '    if (s <= 0) {\n        if (errno == EAGAIN)', '''    if (s <= 0) {
        ++fv_fd_errors;
        fv_fd_errno = errno;
        if (errno == EAGAIN)''')
        # Existing stat_rx_packets counts successful frame writes, not reads.
        # Print once on the same thread, before HEV clears its counters.
        code = replace(code, '    stat_tx_packets = 0;', r'''    printf ("IOS_UDP_HEV=%zu,%zu,%zu,%d,%d,%d,%d,%d\n",
            fv_udp_reads, stat_rx_packets, stat_rx_bytes, fv_udp_sessions,
            fv_udp_capacity, fv_udp_budget, fv_fd_errors, fv_fd_errno);
    stat_tx_packets = 0;''')
        tunnel.write_text(code)
    with (folder / 'build-info.txt').open('w') as stream:
        print('HEV 2.15.0', variant, file=stream)
        for file in (session, core, tunnel):
            print(hashlib.sha256(file.read_bytes()).hexdigest(), file.relative_to(target), file=stream)


def reconcile(lines, variant, total, tail):
    def values(tag):
        return [s[len(tag):] for s in lines if s.startswith(tag)]

    def xray(when):
        result = {}
        for record in values('FV_UDP_XRAY_' + when + '='):
            name, value = record.rsplit('>>>', 1)
            if name in result:
                raise ValueError('duplicate Xray counter')
            result[name] = int(value)
        return result

    before, after = xray('BEFORE'), xray('AFTER')
    report = dict(xray_before=before, xray_after=after)
    issues = []
    counts = dict(origin=total['sent'])
    # An IPv4 SOCKS UDP datagram adds ten bytes. Control-channel setup
    # bytes have already been counted by the pre-transfer snapshot.
    for role, name, size in (('xray_outbound', 'outbound>>>loopback>>>traffic>>>downlink', 1280),
                             ('xray_inbound', 'inbound>>>hev>>>traffic>>>downlink', 1290)):
        if name not in before or name not in after:
            issues.append('missing ' + name)
            continue
        diff = after[name] - before[name]
        report[role + '_delta_bytes'] = diff
        if diff < 0 or diff % size:
            issues.append('non-integral ' + name)
        else:
            counts[role] = diff // size
    if variant != 'stock':
        receipt, = values('IOS_UDP_HEV=')
        reads, frames, size, sessions, capacity, budget, errors, last_errno = map(int, receipt.split(','))
        setup, = values('IOS_UDP_READY mtu=1500 setup_ns=')
        controls = int(setup) + total['control_packets'] + sum(row['control_packets'] for row in tail)
        control_bytes, = map(int, values('IOS_UDP_NS_WIRE_BYTES='))
        report['hev'] = dict(reads=reads, frames=frames, frame_bytes=size, sessions=sessions,
                             control_frames=controls, control_wire_bytes=control_bytes, capacity=capacity,
                             budget=budget, fd_errors=errors, last_errno=last_errno)
        if sessions != 1 or budget != 10 or capacity != 524288:
            issues.append('unexpected HEV session count, receive buffer or budget')
        if errors:
            issues.append('failed HEV fd writes')
        # One 36-byte warm-up UUID precedes the measured stream. Every frame
        # on the synthetic descriptor includes a four-byte family prefix.
        counts['hev_recv'] = reads - 1
        counts['hev_fd'] = frames - controls - 1
        if size - control_bytes - (36 + 32) != counts['hev_fd'] * (1280 + 32):
            issues.append('unclassified HEV frame sizes')
    counts['client_verified'] = total['received']
    report['packet_counts'] = counts
    keys = list(counts)
    gaps = {a + '_to_' + b: counts[a] - counts[b] for a, b in zip(keys, keys[1:])}
    report['deficits'] = gaps
    if any(v < 0 for v in gaps.values()) or sum(gaps.values()) != total['lost']:
        issues.append('inconsistent path counts')
    return report, issues


if __name__ == '__main__':
    prepare(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
