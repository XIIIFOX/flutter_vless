#!/usr/bin/env python3
"""Instrument scratch HEV before applying patches and compare owned macOS probes."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys


# The HEV worker is single-threaded. Each probe owns one worker and one
# UDP flow. No packet is consumed by the interrupted call. Record the first
# subsequent call separately so a second socket or a silent no-op cannot pass.
HOOK = r"""
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static ssize_t
fv_udp_CALL (ARGS)
{
    static int state;
    static int interrupted_fd;
    const char *token = getenv ("FV_UDP_EINTR");

    if (token && strcmp (token, "CALL") == 0) {
        if (!state) {
            state = 1;
            interrupted_fd = fd;
            fprintf (stderr, "FV_UDP_EINTR=CALL action=interrupt fd=%d\n", fd);
            errno = EINTR;
            return -1;
        }
        if (state == 1) {
            state = 2;
            fprintf (stderr, "FV_UDP_EINTR=CALL action=retry fd=%d same=%d\n",
                     fd, fd == interrupted_fd);
        }
    }
    return CALL (PARAMS);
}
#ifdef CALL
#undef CALL
#endif
#define CALL fv_udp_CALL

"""


def instrument(src):
    edits = []
    for path, start, end, name, args, params in [
        ('third-part/hev-task-system/src/lib/io/socket/hev-task-io-socket.c',
         'EXPORT_SYMBOL int\nhev_task_io_socket_recvmmsg (',
         'EXPORT_SYMBOL int\nhev_task_io_socket_sendmmsg (',
         'recvmsg', 'int fd, struct msghdr *msg, int flags', 'fd, msg, flags'),
        ('src/hev-socks5-session-udp.c', 'static int\ntask_io_yielder (',
         'static int\nhev_socks5_session_udp_fwd_f (',
         'recv', 'int fd, void *buf, size_t n, int flags', 'fd, buf, n, flags'),
    ]:
        source = src / path
        old = source.read_text()
        if old.count(start) != 1 or old.count(end) != 1 or 'FV_UDP_EINTR' in old:
            raise ValueError(f'unexpected HEV source or hook already installed in {source}')
        body = old[old.index(start):old.index(end)]
        if body.count(' = ' + name + ' (') != 1 or 'errno == EINTR' in body:
            raise ValueError(f'expected unpatched r2 {name} path')
        hook = HOOK.replace('CALL', name).replace('ARGS', args).replace('PARAMS', params)
        if name == 'recv':
            # A broken control socket retires the association. Whether the SOCKS
            # server processed the datagram before seeing EOF is a race.
            point = '        if (task_io_yielder (type, self))\n            break;'
            if old.count(point) != 1:
                raise ValueError('missing HEV control exit')
            old = old.replace(point, r'''        if (task_io_yielder (type, self)) {
            /* Only the yielding call on the first send can retire this
             * association prematurely. Normal stop after PASS also sets
             * timeout to zero, but has no forward progress in that turn. */
            if (res_f == 1 && !HEV_SOCKS5 (self)->timeout && getenv ("FV_UDP_EINTR") &&
                !strcmp (getenv ("FV_UDP_EINTR"), "recv"))
                fprintf (stderr, "FV_UDP_CONTROL=retired timeout=0 forwarded=%d\n", res_f);
            break;
        }''')
        edits.append((source, old.replace(start, hook + start).replace(end, f'#undef {name}\n\n' + end)))
    for source, new in edits:
        source.write_text(new)


def validate(status, output, which, mode, fault, size):
    lines = output.splitlines()
    failing = which == 'baseline' and bool(fault)
    stage = 'timeout' if failing else 'success'
    code = 1 if failing else 0
    family = 2 if mode == 'ipv4' else 30
    errors = []

    def check(ok, label):
        if not ok:
            errors.append(label)

    def require(line):
        check(lines.count(line) == 1, line)

    def selected(prefix):
        return [s for s in lines if s.startswith(prefix)]

    check(status == code, f'expected natural exit {code}, got {status}')
    check(selected('PROBE_PROCESS_EXIT=') == [f'PROBE_PROCESS_EXIT=status-{code}'], 'wrapper exit')
    check(len(selected('PROBE_PROCESS_STARTED=owned-child;pid=')) == 1, 'one owned child')
    check(not selected(('PROBE_TIMEOUT=', 'PROBE_INTERRUPTED=', 'bridge failure')), 'wrapper or bridge failure')
    require(f'CORE=26.12.22 MODE={mode} MTU=4000 REQUEST={size} REPLY={size}')
    require('UDP_POLICY=gogc=100 gomemlimit_bytes=201326592')
    closed = failing and fault == 'recv'
    if closed:
        require('FV_UDP_CONTROL=retired timeout=0 forwarded=1')
    else:
        check(not selected('FV_UDP_CONTROL='), 'unexpected control retirement')
    early = closed and 'FAIL origin receive errno=35' in lines
    if early:
        check(not selected(('ORIGIN ', 'UDP_LATE ', 'XRAY_COUNT ')), 'unexpected delivery after early close')
    else:
        require(f'ORIGIN family={family} expected={size} received={size}')
        require(f'ORIGIN reply={size}')
        if not closed:
            for direction in ('uplink', 'downlink'):
                require(f'XRAY_COUNT stage={stage} outbound>>>loopback>>>traffic>>>{direction}>>>{size}')

    events = selected('FV_UDP_EINTR=')
    if fault:
        first = re.fullmatch(rf'FV_UDP_EINTR={fault} action=interrupt fd=(\d+)', events[0]) if events else None
        check(bool(first), 'one requested interrupt')
        expected = events[:1]
        if first and not failing:
            expected.append(f'FV_UDP_EINTR={fault} action=retry fd={first[1]} same=1')
        check(events == expected, 'wrong token count, retry, order or socket')
    else:
        check(not events, 'interrupt in clean control')

    if early:
        check(selected('FAIL ') == ['FAIL origin receive errno=35'], 'unexpected origin error')
        check(not selected(('RETURN ', 'PASS ')), 'unexpected response')
    elif failing:
        check(len(selected('HEV_TIMEOUT ')) == 1 and len(selected('UDP_TIMEOUT stage=reply ')) == 1,
              'expected HEV reverse timeout')
        require('UDP_LATE original=false marker=false')
        check(not selected(('RETURN ', 'PASS ')), 'unexpected response')
        failures = selected('FAIL ')
        check(len(failures) == 1 and failures[0].startswith('FAIL Error Domain=NSPOSIXErrorDomain Code=60 '),
              'expected only the reply deadline, no crash or teardown failure')
    else:
        check(not selected(('FAIL ', 'UDP_LATE ', 'HEV_TIMEOUT ', 'UDP_TIMEOUT ')), 'unexpected failure')
        require(f'RETURN expected={size} received={size}')
        require(f'PASS embedded UDP mode={mode} exact request={size} exact reply={size} transport checksums and reverse tuple')
    return errors


def compare(baseline, patched, results):
    if baseline.samefile(patched):
        raise ValueError('expected two independently linked probes')
    results.mkdir(parents=True, exist_ok=True)
    failed = []
    for mode, size in [('ipv4', 3972), ('ipv6', 3952)]:
        for fault in ['', 'recvmsg', 'recv']:
            for which, probe in [('baseline', baseline), ('patched', patched)]:
                name = f'eintr-{which}-{mode}-{fault or "clean"}'
                command = [sys.executable, 'tool/run_apple_runtime_probe.py', '--timeout', '30',
                           '--', str(probe.resolve()), mode, str(size), str(size)]
                env = dict(os.environ, FV_UDP_DESKTOP='1', FV_UDP_DIAGNOSE='1', FV_UDP_EINTR=fault)
                with (results / (name + '.log')).open('x') as log:
                    run = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         text=True, env=env)
                    log.write(run.stdout)
                errors = validate(run.returncode, run.stdout, which, mode, fault, size)
                if errors:
                    failed.append(name)
                    print(f'FAIL {name} {" | ".join(errors)}', flush=True)
                else:
                    outcome = ('exact reply' if not run.returncode else
                               'premature association close' if fault == 'recv' else 'reproduced reverse timeout')
                    print(f'PASS {name} {outcome}', flush=True)
    if failed:
        raise SystemExit(f'{len(failed)}/12 interrupt checks failed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest='action')
    commands.add_parser('inject').add_argument('src', type=Path)
    pair = commands.add_parser('compare')
    for name in ('baseline', 'patched', 'results'):
        pair.add_argument(name, type=Path)
    args = parser.parse_args()
    if (sys.platform != 'darwin' or os.getenv('GITHUB_ACTIONS') != 'true'
            or os.getenv('RUNNER_ENVIRONMENT') != 'github-hosted'
            or os.getenv('GITHUB_JOB') != 'macos-released-udp'):
        raise SystemExit('Requires the hosted macos-released-udp job')
    if args.action == 'inject':
        instrument(args.src)
    else:
        compare(args.baseline, args.patched, args.results)


if __name__ == '__main__':
    main()
