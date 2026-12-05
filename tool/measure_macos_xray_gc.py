#!/usr/bin/env python3
"""Measure Xray GC against verified VLESS traffic on a closed loopback fixture."""
import argparse
from collections import Counter
import concurrent.futures
from contextlib import contextmanager, ExitStack
import hashlib
from http.client import HTTPConnection, HTTPSConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import signal
import socket
import ssl
from statistics import median
import subprocess
import sys
import threading
import time
from typing import NamedTuple

import test_protocol_runtime_matrix as fixture

SOURCE = Path(__file__).resolve().parents[1]
FLOWS = 8
SLOTS_PER_SECOND = 2
BLOCK_BYTES = 5 * 1024**2 // (FLOWS * SLOTS_PER_SECOND)
MIB = 1024**2
TRANSPORTS = ('vless-raw-reality-vision', 'vless-websocket-tls', 'vless-xhttp-h2-tls')
ENDPOINT_HEADER = 'X-Fixture-Endpoint'
RETENTION_SCENARIOS = {'short': (170, 'compare', 60, 124), 'long': (3600, 'adaptive', 2460, 2760)}


class Endpoint(NamedTuple):
    tag: str
    port: int


def wait_until(target):
    time.sleep(max(0, target - time.monotonic()))


def body_for(path, endpoint):
    return hashlib.shake_256(f'{endpoint}:{path}'.encode()).digest(BLOCK_BYTES)


class Origin(BaseHTTPRequestHandler):
    def do_GET(self):
        if not re.fullmatch(r'/fixture/[0-9]+/[0-9]+', self.path):
            self.send_error(404)
            return
        endpoint = self.server.fixture_endpoint
        payload = body_for(self.path, endpoint)
        self.send_response(200)
        self.send_header(ENDPOINT_HEADER, endpoint)
        self.send_header('Content-Length', str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_):
        pass


@contextmanager
def serve_origin(tag, tls_context):
    with ThreadingHTTPServer((fixture.LOOPBACK, 0), Origin) as server:
        server.fixture_endpoint = tag
        if tls_context:
            server.socket = tls_context.wrap_socket(server.socket, server_side=True)
        worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05})
        worker.start()
        try:
            yield Endpoint(tag, server.server_port)
        finally:
            server.shutdown()
            worker.join(timeout=3)
            if worker.is_alive():
                raise RuntimeError('Fixture origin did not stop')


@contextmanager
def running_core(core, out, role, config, environment):
    config_path = out / (role + '.json')
    config_path.write_text(json.dumps(config))
    log_path = out / (role + '.log')
    with log_path.open('xb') as log:
        proc = subprocess.Popen([str(core), 'run', '-config', str(config_path)], env=environment,
                                stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        try:
            embedded = role == 'client' and 'FLVLESS_SDK_REFRESH' in environment
            started = time.monotonic()
            # Continue observing a late SDK startup so its transfer can be
            # measured. The completed trial still enforces the 20 s deadline.
            deadline = started + (60 if embedded else 20)
            while True:
                startup_log = log_path.read_text(errors='replace')
                ready = 'Xray 26.11.9 started' in startup_log
                if ready or proc.poll() is not None or time.monotonic() >= deadline:
                    break
                time.sleep(0.025)
            if embedded:
                startup = {
                    'elapsed_s': time.monotonic() - started,
                    'ready': ready, 'exit_code': proc.poll(),
                    'gc_events': sum(line.startswith('gc ') for line in startup_log.splitlines()),
                }
                if proc.poll() is None:
                    startup['cpu_s'], startup['rss_mib'] = process_sample(proc.pid)
                (out / 'startup.json').write_text(json.dumps(startup) + '\n')
            if not ready:
                reason = 'deadline exceeded' if proc.poll() is None else f'exit {proc.returncode}'
                raise RuntimeError(f'{role} did not start ({reason}). See {log_path}')
            yield proc, log_path
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=4)


def process_sample(pid):
    if os.name == 'nt':
        import psutil

        process = psutil.Process(pid)
        with process.oneshot():
            cpu = process.cpu_times()
            return cpu.user + cpu.system, process.memory_info().rss / MIB
    cpu, rss = subprocess.check_output(['/bin/ps', '-p', str(pid), '-o', 'time=,rss='], text=True).split()
    return sum(float(part) * 60**i for i, part in enumerate(reversed(cpu.split(':')))), int(rss) / 1024


def summarize_minutes(windows, first_rss):
    minutes = []
    for offset in range(0, len(windows), 12):
        frames = windows[offset:offset + 12]
        seconds = sum(frame['window_s'] for frame in frames)
        verified = sum(frame['verified_bytes'] for frame in frames)
        start_rss = windows[offset - 1]['rss_mib'] if offset else first_rss
        minutes.append({'minute': len(minutes) + 1, 'elapsed_s': frames[-1]['elapsed_s'], 'seconds': seconds,
                        'verified_bytes': verified, 'download_mbit_s': verified * 8 / 1e6 / seconds,
                        'cpu_mean_percent_one_core': sum(frame['cpu_percent_one_core'] * frame['window_s']
                                                        for frame in frames) / seconds,
                        'cpu_peak_percent_one_core': max(frame['cpu_percent_one_core'] for frame in frames),
                        'rss_start_mib': start_rss, 'rss_end_mib': frames[-1]['rss_mib'],
                        'rss_peak_mib': max(start_rss, max(frame['rss_mib'] for frame in frames)),
                        'zero_payload_windows': sum(frame['verified_bytes'] == 0 for frame in frames)})
    return minutes


def drive_flow(index, port, start, duration, origin_tls, endpoint_tags, abort, receipts=None):
    if receipts is None:
        receipts = []
    for slot in range(duration * SLOTS_PER_SECOND):
        target = start + slot / SLOTS_PER_SECOND + index / 32
        if abort.wait(max(0, target - time.monotonic())):
            break
        path = f'/fixture/{index}/{slot}'
        if origin_tls:
            connection = HTTPSConnection(fixture.LOOPBACK, port, timeout=4, context=origin_tls)
            connection.set_tunnel(fixture.SNI, 18080)
            request_target = path
        else:
            connection = HTTPConnection(fixture.LOOPBACK, port, timeout=4)
            request_target = f'http://{fixture.DESTINATION}:18080{path}'
        try:
            connection.request('GET', request_target, headers={'Connection': 'close'})
            reply = connection.getresponse()
            data = reply.read(BLOCK_BYTES + 1)
            endpoint = reply.getheader(ENDPOINT_HEADER)
            if reply.status != 200 or endpoint not in endpoint_tags or data != body_for(path, endpoint):
                raise RuntimeError(f'Unexpected HTTP transfer for local session {index}/{slot}')
            receipts.append((time.monotonic(), len(data), endpoint))
        finally:
            connection.close()
    return receipts


def build_trial_configuration(core, endpoints, cert, pin, heap_domains, transport_name):
    ports = {endpoint.port for endpoint in endpoints}
    client_port = fixture.unused_port(socket.SOCK_STREAM, ports)
    transport = next(c for c in fixture.CASES if c.name == transport_name)
    reality_port = None
    target = None
    destination = {'ip': [f'{fixture.DESTINATION}/32']}
    if transport_name == 'vless-raw-reality-vision':
        reality_port = fixture.unused_port(socket.SOCK_STREAM, ports)
        target = {'log': {'loglevel': 'warning'}, 'inbounds': [{
            'listen': fixture.LOOPBACK, 'port': reality_port, 'protocol': 'http',
            'streamSettings': fixture.transport('raw', {}, {'certificates': [cert]}, ['h2'])}],
            'outbounds': [{'protocol': 'blackhole'}]}
        destination = {'domain': [f'full:{fixture.SNI}']}
    servers = []
    outbounds = [{'protocol': 'blackhole', 'tag': 'deny'}]
    for endpoint in endpoints:
        server_port = fixture.unused_port(socket.SOCK_STREAM, ports)
        server, client = fixture.peers(core, transport, server_port, client_port,
                                       endpoint.port, cert, pin, reality_port)
        servers.append((endpoint.tag, server))
        outbound = client['outbounds'][0]
        outbound['tag'] = endpoint.tag
        outbounds.append(outbound)
    client['outbounds'] = outbounds
    balanced = len(endpoints) > 1
    forwarding = {'balancerTag': 'fixture-round-robin'} if balanced else {'outboundTag': endpoints[0].tag}
    client['routing'] = {'rules': [
        {'type': 'field', **destination, 'port': '18080', **forwarding},
        {'type': 'field', 'domain': ['geosite:cn', 'geosite:geolocation-!cn', 'geosite:youtube', 'geosite:google'], 'outboundTag': 'deny'},
        {'type': 'field', 'ip': ['geoip:cn', 'geoip:private'], 'outboundTag': 'deny'},
    ]}
    if balanced:
        client['routing']['balancers'] = [{'tag': 'fixture-round-robin', 'selector': ['fixture-peer-'],
                                           'strategy': {'type': 'roundRobin'}}]
    if heap_domains:
        client['routing']['rules'].append({
            'type': 'field', 'outboundTag': 'deny',
            'domain': [f'full:entry-{i:06d}.gc-workload.fixture.invalid' for i in range(heap_domains)],
        })
    return client_port, target, servers, client, balanced


def wait_flight(process, log, pattern):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline and process.poll() is None:
        text = log.read_text(errors='replace')
        if 'FLIGHT_ERROR:' in text:
            raise RuntimeError(f'Xray trace setup/snapshot failed. See {log}')
        if match := re.search(pattern, text, re.M):
            return match
        time.sleep(0.01)
    raise RuntimeError(f'Xray did not acknowledge a flight-recorder command. See {log}')


def run(core, out, label, gc, limit, seconds, endpoints, config, heap_domains, processors,
        transport_name, origin_tls, client_core, trace_enabled, retention=None):
    out.mkdir(mode=0o700)
    client_port, target, servers, client, balanced = config
    env = fixture.child_env()
    assets = str(SOURCE / 'example/macos/Runner/xray')
    common = dict(env, XRAY_LOCATION_ASSET=assets)
    settings = dict(common, GODEBUG='gctrace=1', GOGC=str(gc), GOMEMLIMIT=limit)
    if processors:
        settings['GOMAXPROCS'] = str(processors)
    sdk_trial = label.startswith('embedded-')
    if sdk_trial:
        settings['FLVLESS_SDK_REFRESH'] = 'on' if label == 'embedded-refresh' else 'off'
        if retention is not None:
            ramp, drop = retention
            settings.update(FLVLESS_PRESSURE_RAMP_S=str(ramp), FLVLESS_PRESSURE_DROP_S=str(drop))
    if trace_enabled is not None:
        settings['FLUTTER_VLESS_FIXTURE_TRACE_DIR'] = str(out.resolve())
        settings['FLUTTER_VLESS_FIXTURE_TRACE_ENABLED'] = '1' if trace_enabled else '0'
    with ExitStack() as stack:
        if target:
            stack.enter_context(running_core(core, out, 'reality-target', target, common))
        for tag, server in servers:
            stack.enter_context(running_core(core, out, tag, server, common))
        process, trace = stack.enter_context(running_core(client_core, out, 'client', client, settings))
        pool = stack.enter_context(concurrent.futures.ThreadPoolExecutor(max_workers=FLOWS))
        abort = threading.Event()
        stack.callback(abort.set)
        if trace_enabled is not None:
            _, rss_before_arm = process_sample(process.pid)
            process.send_signal(signal.SIGUSR2)
            armed = wait_flight(process, trace, r'^FLIGHT_ARMED=(true|false)$')
            if (armed[1] == 'true') != trace_enabled:
                raise RuntimeError('Xray acknowledged a different flight-recorder policy')
        before_gc = sum(line.startswith('gc ') for line in trace.read_text().splitlines())
        initial_cpu, initial_rss = process_sample(process.pid)
        start = time.monotonic()
        load_wall_start_ms = time.time_ns() // 1_000_000 if retention is not None else None
        endpoint_tags = {endpoint.tag for endpoint in endpoints}
        progress = (stack.enter_context((out / 'retention-progress.jsonl').open('x', buffering=1))
                    if retention is not None else None)
        flow_receipts = [[] for _ in range(FLOWS)] if progress is not None else [None] * FLOWS

        def record_progress(event, sample, failure_type=None):
            if progress is None:
                return
            sampled_at, cpu, rss = sample
            row = {
                'event': event, 'elapsed_s': sampled_at - start, 'monotonic_s': sampled_at,
                'cpu_total_s': cpu, 'rss_mib': rss,
                'verified_bytes': sum(len(flow) for flow in flow_receipts) * BLOCK_BYTES,
            }
            if failure_type is not None:
                row['failure_type'] = failure_type
            progress.write(json.dumps(row) + '\n')

        jobs = [pool.submit(drive_flow, index, client_port, start, seconds, origin_tls, endpoint_tags, abort,
                            flow_receipts[index]) for index in range(FLOWS)]
        resource_samples = [(start, initial_cpu, initial_rss)]
        peak_rss = initial_rss
        record_progress('start', resource_samples[0])
        try:
            for offset in range(5, seconds, 5):
                wait_until(start + offset)
                for job in jobs:
                    if job.done():
                        job.result()
                sampled_at = time.monotonic()
                cpu, rss = process_sample(process.pid)
                resource_samples.append((sampled_at, cpu, rss))
                record_progress('sample', resource_samples[-1])
                peak_rss = max(peak_rss, rss)
            receipts = sorted(receipt for job in jobs for receipt in job.result(timeout=seconds + 4))
            checked = sum(n for _, n, _ in receipts)
            endpoint_counts = Counter(tag for _, _, tag in receipts)
            wait_until(start + seconds)
            ended = time.monotonic()
            elapsed = ended - start
            final_cpu, final_rss = process_sample(process.pid)
            resource_samples.append((ended, final_cpu, final_rss))
            record_progress('finish', resource_samples[-1])
        except BaseException as error:
            abort.set()
            record_progress('failure_last_resource_sample', resource_samples[-1], type(error).__name__)
            raise
        lines = trace.read_text().splitlines()
        gc_records = [line for line in lines if line.startswith('gc ')][before_gc:]
        if checked != FLOWS * SLOTS_PER_SECOND * seconds * BLOCK_BYTES or process.poll() is not None:
            raise RuntimeError('Incomplete bounded run')
        if set(endpoint_counts) != endpoint_tags or max(endpoint_counts.values()) - min(endpoint_counts.values()) > 1:
            raise RuntimeError(f'Unexpected verified endpoint distribution: {dict(endpoint_counts)}')
        result = {'policy': label, 'gogc': gc, 'memory_limit': limit, 'seconds': elapsed,
                'transport': transport_name, 'https_inside_tunnel': origin_tls is not None,
                'balancer': 'roundRobin' if balanced else None,
                'endpoints': {tag: {'connections': count, 'verified_bytes': count * BLOCK_BYTES}
                              for tag, count in sorted(endpoint_counts.items())},
                'xray_client_executable': str(client_core), 'xray_server_executable': str(core),
                'synthetic_heap_domains': heap_domains, 'gomaxprocs': processors,
                'new_connections': FLOWS * SLOTS_PER_SECOND * seconds,
                'verified_bytes': checked, 'mbit_s': checked * 8 / 1e6 / elapsed,
                'client_cpu_percent_one_core': (final_cpu - initial_cpu) * 100 / elapsed,
                'client_rss_peak_mib': max(peak_rss, final_rss), 'client_gc_events_during_run': len(gc_records),
                'last_gc_trace': gc_records[-1] if gc_records else None}
        after_gc_mib = [int(match[1]) for record in gc_records
                        if (match := re.search(r'\b\d+->\d+->(\d+) MB,', record))]
        result['median_heap_after_gc_mib'] = median(after_gc_mib) if after_gc_mib else None
        windows = []
        for before, after in zip(resource_samples, resource_samples[1:]):
            width = after[0] - before[0]
            verified = sum(n for at, n, _ in receipts if before[0] < at <= after[0])
            windows.append({'elapsed_s': after[0] - start, 'window_s': width, 'verified_bytes': verified,
                            'download_mbit_s': verified * 8 / 1e6 / width,
                            'cpu_percent_one_core': (after[1] - before[1]) * 100 / width,
                            'rss_mib': after[2]})
        if sdk_trial:
            readings = [json.loads(line.removeprefix('SDK_METRICS=')) for line in lines
                        if line.startswith('SDK_METRICS=')]
            samples = [row['runtime'] for row in readings]
            if len(samples) < seconds // 3 or not all(s['gogc'] == gc for s in samples):
                raise RuntimeError('Missing embedded SDK policy or resource samples')
            previous = None
            transitions = []
            for row in readings:
                current = row['runtime']['memory_limit_bytes'] // MIB
                if current != previous:
                    transitions.append({'elapsed_s': row['elapsed_s'], 'limit_mib': current})
                    previous = current
            result['embedded_sdk'] = {
                'startup': json.loads((out / 'startup.json').read_text()),
                'samples': len(samples),
                'limit_changes': transitions,
                'limits_mib': sorted({s['memory_limit_bytes'] // MIB for s in samples}),
                'last_limit_mib': samples[-1]['memory_limit_bytes'] // MIB,
                'peak_heap_live_mib': max(s['heap_live_bytes'] for s in samples) / MIB,
                'gc_cycles': samples[-1]['gc_cycles'] - samples[0]['gc_cycles'],
                'gc_cpu_s': samples[-1]['gc_cpu_seconds'] - samples[0]['gc_cpu_seconds'],
            }
            result['client_config_sha256'] = hashlib.sha256((out / 'client.json').read_bytes()).hexdigest()
            if retention is not None:
                result['pressure_fixture'] = {
                    'load_wall_start_ms': load_wall_start_ms,
                    'fixture_retained_bytes': sorted({row['fixture_retained_bytes'] for row in readings}),
                    'ramp_after_start_s': ramp,
                    'drop_after_start_s': drop,
                }
        if trace_enabled is not None:
            process.send_signal(signal.SIGUSR1)
            captured = wait_flight(process, trace, r'^FLIGHT_RESULT bytes=(\d+) elapsed_ns=(\d+)$')
            recorded_bytes, dump_ns = map(int, captured.groups())
            trace_file = out / 'event.trace'
            if trace_enabled:
                if recorded_bytes <= 0 or recorded_bytes > 4 * MIB or recorded_bytes != trace_file.stat().st_size:
                    raise RuntimeError('Xray trace is missing or exceeded the hard file cap')
                if trace_file.stat().st_mode & 0o777 != 0o600:
                    raise RuntimeError('Xray trace is not private')
            elif recorded_bytes or trace_file.exists():
                raise RuntimeError('An off leg unexpectedly emitted a trace')
            result['flight_recorder'] = {'enabled': trace_enabled, 'bytes': recorded_bytes,
                                         'capture_and_stop_elapsed_ms': dump_ns / 1e6,
                                         'rss_before_arm_mib': rss_before_arm,
                                         'rss_at_traffic_start_mib': initial_rss}
            result['client_config_sha256'] = hashlib.sha256((out / 'client.json').read_bytes()).hexdigest()
        result['windows'] = windows
        result['minutes'] = summarize_minutes(windows, initial_rss)
        if sum(window['verified_bytes'] for window in windows) != checked or any(
                window['verified_bytes'] == 0 for window in windows):
            raise RuntimeError('A scheduled download window was empty or a confirmed payload fell outside the measured interval')
        return result


def check_embedded_trials(results, heap_domains):
    if any(r['embedded_sdk']['startup']['elapsed_s'] > 20 for r in results):
        raise RuntimeError('The embedded SDK missed its 20 s startup deadline')
    if len({r['client_config_sha256'] for r in results}) != 1:
        raise RuntimeError('The embedded SDK trials used different configurations')
    adaptive = next(r for r in results if r['policy'] == 'embedded-refresh')
    limits = adaptive['embedded_sdk']['limits_mib']
    if min(limits) != 192 or max(limits) > 384:
        raise RuntimeError('The measured SDK policy is outside the desktop budget')
    if any(abs(r['mbit_s'] / 41.94304 - 1) > 0.01 for r in results):
        raise RuntimeError('Embedded SDK throughput deviated from the offered rate by more than 1%')
    if heap_domains < 770_000:
        return
    if max(limits) == 192 or adaptive['embedded_sdk']['peak_heap_live_mib'] <= 192:
        raise RuntimeError('The SDK did not adapt to the oversized live heap')
    if adaptive['client_cpu_percent_one_core'] >= 50 or adaptive['minutes'][-1]['cpu_mean_percent_one_core'] >= 50:
        raise RuntimeError('The adaptive SDK exceeded the sustained CPU target')
    for fixed in results:
        if fixed is adaptive:
            continue
        if fixed['embedded_sdk']['limits_mib'] != [192] or fixed['client_gc_events_during_run'] < 5 * fixed['seconds']:
            raise RuntimeError('The fixed-limit control did not reproduce GC pressure')
        if (adaptive['client_gc_events_during_run'] > fixed['client_gc_events_during_run'] / 4 or
                adaptive['client_cpu_percent_one_core'] >= fixed['client_cpu_percent_one_core']):
            raise RuntimeError('The desktop policy did not relieve measured GC pressure')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--seconds', type=int, help='Duration for each ordinary run, 5 through 2700 seconds')
    parser.add_argument('--heap-domains', default=0, type=int)
    parser.add_argument('--gomaxprocs', type=int)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--xray', type=Path, required=True, help='Pinned server/decoy executable, and default client')
    parser.add_argument('--client-xray', type=Path, help='Use this executable only for the client')
    parser.add_argument('--transport', choices=TRANSPORTS, default='vless-websocket-tls')
    parser.add_argument('--balancer', action='store_true', help='Require equal verified traffic through two roundRobin peers')
    comparison = parser.add_mutually_exclusive_group()
    comparison.add_argument('--compare-desktop-limit-mib', type=int,
                            help='Compare 96 MiB against this experimental soft limit, both at GOGC 100')
    comparison.add_argument('--compare-xray-client', type=Path,
                            help='Compare this client binary against --xray at GOGC 100 / 96 MiB; keep the server fixed')
    comparison.add_argument('--compare-ios-gogc', action='store_true',
                            help='Compare GOGC 10/100/10 at 30 MiB in a standalone process on macOS')
    comparison.add_argument('--only-limit', type=int, metavar='MIB', help='Run one GOGC 100 trial with this soft limit in MiB')
    comparison.add_argument('--desktop-sdk', choices=('compare', 'adaptive'),
                            help='Run the embedded macOS SDK with adaptive memory, optionally between two fixed controls')
    comparison.add_argument('--retention-fixture', choices=tuple(RETENTION_SCENARIOS),
                            help='Apply delayed synthetic retention using the standalone retention SDK client')
    comparison.add_argument('--compare-flight-trace', type=int, metavar='MIB',
                            help='Compare off/on/off with a test-only tagged Xray built with the fixture flight hook')
    args = parser.parse_args()
    retention = None
    if args.retention_fixture:
        if args.seconds is not None or args.balancer or args.transport != 'vless-raw-reality-vision':
            parser.error('Retention fixtures fix the duration and use one REALITY/Vision peer')
        args.seconds, args.desktop_sdk, ramp, drop = RETENTION_SCENARIOS[args.retention_fixture]
        retention = (ramp, drop)

        def stop_retention_fixture(_signum, _frame):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, stop_retention_fixture)
    elif args.seconds is None:
        args.seconds = 25
    if args.desktop_sdk and (sys.platform != 'darwin' or args.client_xray is None):
        parser.error('--desktop-sdk requires macOS and the compiled macos_xray_sdk_client as --client-xray')
    max_domains = 800_000 if args.desktop_sdk else 500_000
    if not 0 <= args.heap_domains <= max_domains or (args.gomaxprocs is not None and not 1 <= args.gomaxprocs <= 10):
        parser.error('Heap and processor fixture settings are outside the supported bounds')
    if retention is None and not 5 <= args.seconds <= 2700:
        parser.error('Duration must be between 5 and 2700 seconds')
    if args.compare_desktop_limit_mib is not None and not 97 <= args.compare_desktop_limit_mib <= 256:
        parser.error('Experimental desktop soft limit must be between 97 and 256 MiB')
    if args.only_limit is not None and not 1 <= args.only_limit <= 256:
        parser.error('Desktop soft limit must be between 1 and 256 MiB')
    if args.client_xray is not None and args.compare_xray_client is not None:
        parser.error('Use --client-xray or --compare-xray-client, not both')
    if args.transport == 'vless-raw-reality-vision' and not ssl.HAS_TLSv1_3:
        parser.error('The REALITY/Vision fixture needs a Python interpreter with TLS 1.3 support')
    if args.compare_flight_trace is not None and not (
        sys.platform == 'darwin' and args.transport == 'vless-raw-reality-vision'
        and not args.balancer and args.client_xray is None
        and 60 <= args.seconds <= 2700 and 1 <= args.compare_flight_trace <= 256
    ):
        parser.error('Flight comparisons require macOS, one Vision peer, one Xray binary, at least 60 seconds per leg, '
                     'and a fixed 1–256 MiB budget')
    core = args.xray.resolve()
    client_core = args.client_xray.resolve() if args.client_xray else core
    experimental_client = args.compare_xray_client.resolve() if args.compare_xray_client else None
    binaries = {}
    for binary in dict.fromkeys(path for path in (core, client_core, experimental_client) if path):
        version = fixture.command(binary, 'version').splitlines()[0]
        if not version.startswith(f'Xray {fixture.VERSION} '):
            parser.error(f'{binary} must report Xray {fixture.VERSION}')
        binaries[binary] = {'version': version, 'sha256': hashlib.sha256(binary.read_bytes()).hexdigest()}
    args.output.mkdir(mode=0o700)
    cert, pin = fixture.certificate(core, lifetime='3h') if retention is not None else fixture.certificate(core)
    server_tls = None
    origin_tls = None
    if args.transport == 'vless-raw-reality-vision':
        cert_pem = '\n'.join(cert['certificate']) + '\n'
        certificate_path = args.output / 'fixture-cert.pem'
        certificate_path.write_text(cert_pem)
        if retention is not None:
            subprocess.run(['/usr/bin/openssl', 'x509', '-in', str(certificate_path), '-noout', '-checkend', '7200'],
                           check=True, capture_output=True, timeout=5)
        key_path = args.output / 'fixture-key.pem'
        with open(key_path, 'x', opener=lambda path, flags: os.open(path, flags, 0o600)) as key_file:
            # The pinned `xray tls cert` labels this PKCS#8 fixture key as RSA.
            key_file.write('\n'.join(cert['key']).replace('RSA PRIVATE KEY', 'PRIVATE KEY') + '\n')
        server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_tls.minimum_version = ssl.TLSVersion.TLSv1_3
        server_tls.load_cert_chain(certificate_path, key_path)
        origin_tls = ssl.create_default_context(cadata=cert_pem)
        origin_tls.minimum_version = ssl.TLSVersion.TLSv1_3
    cases = [('mobile-before', 10, '30MiB', client_core), ('desktop', 100, '96MiB', client_core),
             ('mobile-repeat', 10, '30MiB', client_core)]
    if args.compare_desktop_limit_mib is not None:
        trial_limit = f'{args.compare_desktop_limit_mib}MiB'
        cases = [('desktop-96-before', 100, '96MiB', client_core), ('desktop-experimental', 100, trial_limit, client_core),
                 ('desktop-96-repeat', 100, '96MiB', client_core)]
    if experimental_client:
        cases = [('stock-client-before', 100, '96MiB', core),
                 ('experimental-client', 100, '96MiB', experimental_client),
                 ('stock-client-repeat', 100, '96MiB', core)]
    if args.compare_ios_gogc:
        cases = [('ios-gogc10-before', 10, '30MiB', client_core),
                 ('candidate-gogc100', 100, '30MiB', client_core),
                 ('ios-gogc10-repeat', 10, '30MiB', client_core)]
    if args.only_limit is not None:
        cases = [('desktop-single', 100, f'{args.only_limit}MiB', client_core)]
    if args.desktop_sdk:
        legs = (['fixed-before', 'refresh', 'fixed-after'] if args.desktop_sdk == 'compare' else ['refresh'])
        cases = [('embedded-' + name, 100, '192MiB', client_core) for name in legs]
    flight = {}
    if args.compare_flight_trace is not None:
        flight = {'flight-off-before': False, 'flight-on': True, 'flight-off-repeat': False}
        cases = [(label, 100, f'{args.compare_flight_trace}MiB', client_core) for label in flight]
    results = []
    try:
        with ExitStack() as stack:
            endpoints = [stack.enter_context(serve_origin(f'fixture-peer-{i + 1}', server_tls))
                         for i in range(2 if args.balancer else 1)]
            shared_config = (build_trial_configuration(core, endpoints, cert, pin, args.heap_domains, args.transport)
                             if flight or args.desktop_sdk else None)
            for name, gc, limit, trial_core in cases:
                config = shared_config or build_trial_configuration(core, endpoints, cert, pin, args.heap_domains,
                                                                     args.transport)
                trial = run(core, args.output / name, name, gc, limit, args.seconds, endpoints,
                            config, args.heap_domains, args.gomaxprocs, args.transport, origin_tls,
                            trial_core, flight.get(name), retention=retention)
                trial['xray_client_binary'] = binaries[trial_core]
                trial['xray_server_binary'] = binaries[core]
                results.append(trial)
                print(json.dumps({key: value for key, value in trial.items() if key not in ('windows', 'minutes')}), flush=True)
    finally:
        (args.output/'report.json').write_text(json.dumps(results, indent=2)+'\n')
    if min(result['mbit_s'] for result in results) < 40.5:
        raise RuntimeError('A verified trial fell below 40.5 Mbit/s')
    if args.desktop_sdk:
        check_embedded_trials(results, args.heap_domains)
    if args.compare_desktop_limit_mib is not None or experimental_client or args.compare_ios_gogc or flight or args.desktop_sdk:
        rates = [trial['mbit_s'] for trial in results]
        if min(rates) / max(rates) < 0.99:
            raise RuntimeError(f'Throughputs were not comparable: {rates}')


if __name__ == '__main__':
    main()
