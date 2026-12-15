#!/usr/bin/env python3
"""Run the hosted Darwin TCP fixture through one owned VLESS REALITY/Vision peer."""
import argparse
from contextlib import ExitStack, contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import shutil
import subprocess
import sys
import tempfile
import threading
import time

import test_protocol_runtime_matrix as fixture


ROOT = Path(__file__).resolve().parents[1]
DESTINATION = '192.0.2.1'
HEAP_DOMAINS = 770_000
PRESERVE = ('CI', 'GITHUB_ACTIONS', 'GITHUB_REF', 'GITHUB_EVENT_NAME', 'RUNNER_ENVIRONMENT',
            'RUNNER_OS', 'RUNNER_ARCH', 'GITHUB_WORKFLOW', 'GITHUB_JOB')


def configurations(core, pressure, certificate_lifetime='1h'):
    used = set()
    origin, socks, server_port, decoy_port = [fixture.unused_port(socket.SOCK_STREAM, used) for _ in range(4)]
    cert, pin = fixture.certificate(core, lifetime=certificate_lifetime)
    case = next(case for case in fixture.CASES if case.name == 'vless-raw-reality-vision')
    server, client = fixture.peers(core, case, server_port, socks, origin, cert, pin, decoy_port)
    allow = {'type': 'field', 'ip': [f'{DESTINATION}/32'], 'port': '80', 'network': 'tcp'}
    server['outbounds'][0]['tag'] = 'owned-origin'
    server['outbounds'].insert(0, {'protocol': 'blackhole', 'tag': 'deny'})
    server['routing'] = {'rules': [dict(allow, outboundTag='owned-origin')]}
    server['log'] = {'loglevel': 'warning', 'access': ''}

    client['log'] = {'loglevel': 'none'}
    client['inbounds'] = [{
        'listen': fixture.LOOPBACK, 'port': socks, 'protocol': 'socks',
        'settings': {'auth': 'password', 'accounts': [{'user': 'soak-user', 'pass': 'soak-password'}]},
    }]
    client['outbounds'][0]['tag'] = 'owned-vision'
    client['outbounds'].insert(0, {'protocol': 'blackhole', 'tag': 'deny'})
    rules = [dict(allow, outboundTag='owned-vision')]
    if pressure:
        rules.append({'type': 'field', 'outboundTag': 'deny', 'domain': [
            f'full:entry-{i:06d}.gc-workload.fixture.invalid' for i in range(HEAP_DOMAINS)
        ]})
    client['routing'] = {'domainStrategy': 'AsIs', 'rules': rules}

    decoy = {'log': {'loglevel': 'warning'}, 'inbounds': [{
        'listen': fixture.LOOPBACK, 'port': decoy_port, 'protocol': 'http',
        'streamSettings': fixture.transport('raw', {}, {'certificates': [cert]}, ['h2']),
    }], 'outbounds': [{'protocol': 'blackhole'}]}
    return (origin, socks), client, server, decoy


def verify_runner(churn=False):
    approved_push = (churn and os.environ.get('GITHUB_JOB') == 'macos-tcp-churn' and
                     os.environ.get('GITHUB_WORKFLOW') == 'macOS short TCP regression' and
                     os.environ.get('GITHUB_EVENT_NAME') == 'push')
    expected = {'CI': 'true', 'GITHUB_ACTIONS': 'true',
                'GITHUB_EVENT_NAME': 'push' if approved_push else 'workflow_dispatch',
                'RUNNER_ENVIRONMENT': 'github-hosted', 'RUNNER_OS': 'macOS',
                'GITHUB_REF': 'refs/heads/fr/macos-connected-progress-cpu'}
    arches = {'X64': 'x86_64', 'ARM64': 'arm64'}
    if (os.environ.get('GITHUB_JOB') not in ('macos-intel-desktop-vpn-soak', 'macos-released-default', 'macos-tcp-churn') or
            any(os.environ.get(key) != value for key, value in expected.items()) or
            arches.get(os.environ.get('RUNNER_ARCH')) != os.uname().machine or os.geteuid() == 0):
        raise SystemExit('Run from the dedicated GitHub-hosted macOS Vision job')


def sample_host(stream, stop):
    datagram = b'c' * 128
    datagrams = 4096
    hash_block = b'v' * 65536
    hash_blocks = 128
    expected_hash = hashlib.sha256(hash_block * hash_blocks).digest()

    def write(row):
        stream.write(json.dumps(row, separators=(',', ':')) + '\n')
        stream.flush()

    interval_ns = 30_000_000_000
    scheduled_ns = time.monotonic_ns() + 1_000_000_000
    try:
        sender, receiver = socket.socketpair(socket.AF_UNIX, socket.SOCK_DGRAM)
        with sender, receiver:
            sender.setblocking(False)
            receiver.setblocking(False)
            while not stop.wait(max(0, scheduled_ns - time.monotonic_ns()) / 1e9):
                started_ns = time.monotonic_ns()
                started_unix_ns = time.time_ns()
                cpu_before = time.thread_time_ns()
                for _ in range(datagrams):
                    sender.send(datagram)
                    if receiver.recv(len(datagram)) != datagram:
                        raise ValueError('Calibration datagram mismatch')
                cpu_after_socket = time.thread_time_ns()
                after_socket_ns = time.monotonic_ns()
                hasher = hashlib.sha256()
                for _ in range(hash_blocks):
                    hasher.update(hash_block)
                if hasher.digest() != expected_hash:
                    raise ValueError('Calibration hash mismatch')
                cpu_after_sha = time.thread_time_ns()
                finished_ns = time.monotonic_ns()
                write({
                    'scheduled_monotonic_ns': scheduled_ns,
                    'started_monotonic_ns': started_ns,
                    'started_unix_ns': started_unix_ns,
                    'finished_monotonic_ns': finished_ns,
                    'wake_delay_ns': max(0, started_ns - scheduled_ns),
                    'datagrams': datagrams,
                    'datagram_bytes': len(datagram),
                    'socket_wall_ns': after_socket_ns - started_ns,
                    'socket_thread_cpu_ns': cpu_after_socket - cpu_before,
                    'sha256_bytes': len(hash_block) * hash_blocks,
                    'sha256_wall_ns': finished_ns - after_socket_ns,
                    'sha256_thread_cpu_ns': cpu_after_sha - cpu_after_socket,
                })
                scheduled_ns += interval_ns
                if scheduled_ns <= finished_ns:
                    scheduled_ns = finished_ns + interval_ns
    except (OSError, ValueError) as error:
        write({'error': str(error), 'monotonic_ns': time.monotonic_ns()})


@contextmanager
def host_calibration(path):
    stop = threading.Event()
    with path.open('x') as stream:
        worker = threading.Thread(target=sample_host, args=(stream, stop), name='host-calibration')
        worker.start()
        try:
            yield
        finally:
            stop.set()
            worker.join()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--core', type=Path, required=True)
    parser.add_argument('--probe', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--profile', choices=('normal', 'pressure'), required=True)
    parser.add_argument('--endpoint', choices=('default', 'nodelay', 'steady'), help='Run 10s first (180s for steady) + 10s reconnect')
    parser.add_argument('--study-mtu', choices=('4000', '8000'))
    parser.add_argument('--lldb', action='store_true', help='Intercept faults in the dedicated hosted Intel trial')
    parser.add_argument('--shipped-runtime', action='store_true', help='Use the explicitly compiled published runtime fixture')
    parser.add_argument('--long-shipped-normal', action='store_true', help='Run one hour of the published normal profile')
    parser.add_argument('--long-prepared-normal', action='store_true', help='Run one hour of the prepared normal profile')
    parser.add_argument('--calibrate-host', action='store_true', help='Measure independent host work during a one-hour replay')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--video-churn', action='store_true', help='Replay the hourly field trace with three late short TCP waves')
    modes.add_argument('--churn', action='store_true', help='Three 20-second waves of ten short TCP connections/s')
    args = parser.parse_args()
    if args.study_mtu and (os.environ.get('RUNNER_ARCH') != 'X64' or
            not (args.endpoint == 'steady' or (args.long_prepared_normal and args.study_mtu == '8000'))):
        parser.error('The MTU study requires an explicit Intel endpoint replay or candidate hour')
    any_churn = args.churn or args.video_churn
    if any_churn and (args.profile != 'normal' or args.endpoint or args.lldb or args.shipped_runtime or
                       args.long_shipped_normal or args.long_prepared_normal or args.calibrate_host):
        parser.error('TCP churn requires the normal, instrumented Vision fixture')
    if args.lldb and (args.endpoint!='default' or os.environ.get('RUNNER_ARCH')!='X64'):
        parser.error('LLDB requires the controlled Intel endpoint trial')
    if args.endpoint and (args.profile != 'normal' or args.shipped_runtime or args.long_prepared_normal or args.long_shipped_normal or args.calibrate_host):
        parser.error('Endpoint diagnostics require the normal released profile only')
    if args.long_shipped_normal and not args.shipped_runtime:
        parser.error('The long normal profile requires the published runtime fixture')
    if args.long_prepared_normal and (args.shipped_runtime or args.profile != 'normal' or not args.calibrate_host):
        parser.error('The long prepared replay requires the normal prepared profile and host calibration')
    if args.calibrate_host and not (args.long_shipped_normal or args.long_prepared_normal):
        parser.error('Host calibration requires a one-hour replay')
    verify_runner(churn=any_churn)
    core, probe, output = (path.resolve() for path in (args.core, args.probe, args.output))
    if f'Xray {fixture.VERSION} ' not in fixture.command(core, 'version'):
        raise SystemExit('The owned peer requires the pinned Xray')
    output.mkdir(mode=0o700)
    pressure = args.profile == 'pressure'
    long_normal = (args.long_shipped_normal or args.long_prepared_normal) and not pressure
    if args.video_churn:
        duration, reconnect, deadline = 3600, 0, 3900
    elif args.churn:
        duration, reconnect, deadline = 0, 0, 330
    elif args.endpoint:
        duration, reconnect, deadline = (180, 10, 225) if args.endpoint == 'steady' else (10, 10, 45)
    elif long_normal:
        duration, reconnect, deadline = 3600, 10, 3700
    elif args.shipped_runtime:
        duration, reconnect, deadline = (90, 10, 180) if pressure else (600, 10, 700)
    else:
        duration, reconnect, deadline = (2700, 10, 2800) if pressure else (30, 5, 90)

    with tempfile.TemporaryDirectory(prefix='macos-native-vision-') as scratch, ExitStack() as stack:
        private = Path(scratch)
        (origin, socks), client, server, decoy = configurations(core, pressure, '3h' if long_normal or args.video_churn else '1h')
        if any_churn:
            # The normal remote freedom outbound keeps the upload side for one
            # second after the verified response finishes. The observed field
            # peer closed short streams immediately. Change only this owned
            # server's *post-response* grace period, never the measured client.
            server['policy'] = {'levels': {'0': {'uplinkOnly': 0}}}
        client_path = private / 'client.json'
        with client_path.open('x') as stream:
            json.dump(client, stream, separators=(',', ':'))
        del client
        stack.enter_context(fixture.core_process(core, private, 'decoy', decoy))
        peer, _, _ = stack.enter_context(fixture.core_process(core, private, 'peer', server))
        command = ['sudo', '-n', '--preserve-env=' + ','.join(PRESERVE), '/usr/bin/python3',
                   str(ROOT / 'tool/run_apple_runtime_probe.py'), '--timeout', str(deadline), '--',
                   str(probe), '--owned-vision', str(client_path), str(origin), str(socks), args.profile]
        if args.video_churn:
            command.append('--video-churn')
        elif args.churn:
            command.append('--churn')
        elif long_normal:
            command.append('--long-shipped-normal' if args.shipped_runtime else '--long-prepared-normal')
        elif args.endpoint:
            command.append('--endpoint-'+args.endpoint)
        if args.lldb:
            # Keep memory settings, routing, throughput checks and the controlled peer identical.
            command=command[:command.index('/usr/bin/python3')+1]+[str(ROOT/'tool/run_owned_lldb_probe.py'),
                    str(output/'lldb.json'),*command[command.index(str(probe)):]]
        launched_at=time.time()
        with (output / 'native-tcp-utun.log').open('xb') as log, subprocess.Popen(
                command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT) as child, ExitStack() as capture:
            if args.calibrate_host:
                capture.enter_context(host_calibration(output / 'host-calibration.jsonl'))
            next_heartbeat = time.monotonic()
            for line in child.stdout:
                log.write(line)
                log.flush()
                if args.video_churn:
                    if line.startswith(b'MACOS_TCP_CHURN_VM='):
                        continue
                    if line.startswith(b'MACOS_VIDEO_CHURN_SAMPLE='):
                        now = time.monotonic()
                        if now < next_heartbeat:
                            continue
                        next_heartbeat = now + 60
                sys.stdout.buffer.write(line)
                sys.stdout.buffer.flush()
            probe_status = child.wait()
        if probe_status in (132,133,134,135,136,138,139) and args.endpoint:
            # Never collect the raw report or inspect any unrelated process.
            with (output / 'native-tcp-utun.log').open('rb') as log:
                pids=re.findall(rb'^PROBE_PROCESS_STARTED=owned-child;pid=([1-9][0-9]{0,9})$',log.read(32768),re.M)
            receipt={'matched':False}
            if len(pids)==1:
                try:
                    reply=subprocess.check_output(['sudo','-n','/usr/bin/python3',str(ROOT/'tool/collect_owned_macos_probe_crash.py'),
                                                   str(probe),pids[0].decode(),str(launched_at)],text=True,timeout=30)
                    receipt=json.loads(reply)
                except (OSError,ValueError,subprocess.SubprocessError): pass
            (output/'probe-crash.json').write_text(json.dumps(receipt,indent=2)+'\n')
        if args.churn:
            if probe_status == 0 and (private/'churn-baseline.pprof').is_file():
                assert command[-1] == '--churn'
                with (output/'idle-control.log').open('xb') as control_log:
                    control = subprocess.run([*command[:-1], '--churn-idle-control'], cwd=ROOT,
                                             stdin=subprocess.DEVNULL, stdout=control_log, stderr=subprocess.STDOUT)
                if control.returncode:
                    probe_status = control.returncode
            # Keep collected profiles even if a later resource or traffic gate failed.
            for label in ('baseline', 'natural_end', 'after_gc', 'after_return_pages', 'idle_natural', 'idle_after_gc'):
                path = private / f'churn-{label}.pprof'
                if path.is_file() and not path.is_symlink():
                    shutil.copyfile(path, output / path.name)
        if args.video_churn:
            for path in private.iterdir():
                if (path.name in ('video-driver.log', 'video-traffic.json', 'video-windows.jsonl') or
                        re.fullmatch(r'video-[a-zA-Z0-9_-]+\.pprof', path.name)):
                    if path.is_file() and not path.is_symlink():
                        shutil.copyfile(path, output / path.name)
        peer_log = (private / 'peer.log').read_text(errors='replace')
        acceptances = len(re.findall(r'\baccepted tcp:192\.0\.2\.1:80(?=\s|$)', peer_log))
        peer_receipt = {'transport': 'vless-raw-reality-vision', 'inner_tls': False, 'profile': args.profile,
                        'synthetic_heap_domains': HEAP_DOMAINS if pressure else 0,
                        'owned_peer_verified_acceptances': acceptances, 'peer_alive_at_probe_exit': peer.poll() is None}
        if any_churn:
            peer_receipt['peer_post_response_uplink_grace_s'] = server['policy']['levels']['0']['uplinkOnly']
            peer_receipt['probe_exit_status'] = probe_status
            peer_receipt['darwin_vm_regions_expected'] = (args.video_churn or (output/'churn-baseline.pprof').is_file())
        (output / 'vision-peer.json').write_text(json.dumps(peer_receipt, indent=2) + '\n')
    if args.video_churn:
        from summarize_macos_video_churn import write_report
        write_report(output, probe_status, peer_receipt)
        return
    if args.churn:
        from summarize_macos_tcp_churn import write_report
        write_report(output, probe_status, peer_receipt)
        return
    runner_source = output.parent / 'runner.txt'
    (output / 'runner.txt').write_text(runner_source.read_text())
    summarize = [sys.executable, str(ROOT / 'tool/summarize_macos_native_tcp_utun.py'), str(output),
                 str(probe_status), str(duration), str(reconnect), '--vision', args.profile]
    if args.shipped_runtime:
        summarize.append('--shipped-runtime')
    if args.endpoint:
        summarize.extend(['--endpoint', args.endpoint])
    if args.study_mtu:
        summarize.extend(['--study-mtu', args.study_mtu])
    if long_normal:
        summarize.append('--long-shipped-normal' if args.shipped_runtime else '--long-prepared-normal')
    subprocess.run(summarize, check=True)


if __name__ == '__main__':
    main()
