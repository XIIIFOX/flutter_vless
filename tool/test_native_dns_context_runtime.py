#!/usr/bin/env python3
"""Build unpublished Core capability; run loopback acceptance only in CI."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import signal
import subprocess
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
CAPABILITY = ROOT / 'third_party/xray-native-dns'
EVIDENCE = ROOT / 'build/native_dns_context_runtime'
MANIFEST = json.loads((CAPABILITY / 'pin-manifest.json').read_text())
OUTPUT_JOIN_SECONDS = 10
MANAGED_RUNTIME_FIXTURES = (
    'transport/internet/xdrive/native_lifetime_test.go',
    'transport/internet/xdrive/native_cloud_runtime_test.go',
    'transport/internet/xdrive/native_cloud_auth_runtime_test.go',
    'core/native_managed_lifetime_test.go',
)


def runtime_authorized(environment=None, system=None):
    environment = os.environ if environment is None else environment
    system = platform.system() if system is None else system
    return environment.get('CI', '').lower() == 'true' and (
        system != 'Darwin' or environment.get('GITHUB_ACTIONS', '').lower() == 'true')


def stop_owned_process(process):
    """Only the child/tree whose new process group this runner created."""
    if os.name == 'nt':
        if process.poll() is not None:
            # Do not guess descendant PIDs after their parent has gone. Actual
            # runtime owns no workers; inherited output remains a failure.
            return
        # go compilation can own compiler children; runtime fixture owns none.
        try:
            subprocess.run(['taskkill', '/PID', str(process.pid), '/T', '/F'],
                           capture_output=True, timeout=15, check=False)
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    if process.poll() is None:
        process.kill()
    try:
        process.wait(timeout=15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)


def write_console(value):
    """Escape console-only unsupported characters; keep artifact text intact."""
    stream = sys.stdout
    encoding = getattr(stream, 'encoding', None)
    if encoding:
        value = value.encode(encoding, errors='backslashreplace').decode(encoding)
    stream.write(value)
    stream.flush()


def checked(name, command, *, cwd, environment, seconds, results):
    """Drain stdout/stderr independently of sinks; fail on incomplete evidence."""
    started = time.monotonic()
    output_errors = []
    errors_lock = threading.Lock()
    console_available = True

    def record_error(sink, operation, error):
        with errors_lock:
            output_errors.append({'sink': sink, 'operation': operation,
                                  'error': f'{type(error).__name__}: {error}'})

    def console(value):
        nonlocal console_available
        if console_available:
            try:
                write_console(value)
            except Exception as error:
                # A broken console must not stop draining the child's pipe.
                console_available = False
                record_error('console', 'write/flush', error)

    console(f'PHASE {name}: start\n')
    creation = ({'creationflags': subprocess.CREATE_NEW_PROCESS_GROUP}
                if os.name == 'nt' else {'start_new_session': True})
    log = None
    try:
        log = (EVIDENCE / f'{name}.log').open('w', encoding='utf-8')
    except Exception as error:
        record_error('log', 'open', error)
    output_eof = threading.Event()
    stop_sinks = threading.Event()
    try:
        process = subprocess.Popen(command, cwd=cwd, env=environment,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   text=True, encoding='utf-8', errors='replace', **creation)

        def reader():
            log_available = log is not None
            try:
                for line in process.stdout:
                    if stop_sinks.is_set():
                        continue
                    if log_available:
                        try:
                            log.write(line)
                            log.flush()
                        except Exception as error:
                            log_available = False
                            record_error('log', 'write/flush', error)
                    console(line)
                # Thread termination alone is not evidence of pipe EOF.
                output_eof.set()
            except Exception as error:
                record_error('pipe', 'read', error)

        output_thread = threading.Thread(target=reader, daemon=True)
        output_thread.start()
        timed_out = False
        try:
            code = process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            stop_owned_process(process)
            code = 124
        finally:
            if process.poll() is None:
                stop_owned_process(process)
            output_thread.join(timeout=OUTPUT_JOIN_SECONDS)
        if output_thread.is_alive():
            code = code or 125
            record_error('pipe', 'drain', TimeoutError('Child output did not reach EOF before drain deadline'))
            # An exited leader may still own compiler grandchildren holding
            # the pipe. Its Unix session/group ID is the one created above.
            stop_owned_process(process)
            output_thread.join(timeout=OUTPUT_JOIN_SECONDS)
        stop_sinks.set()
        if not output_thread.is_alive():
            try:
                process.stdout.close()
            except Exception as error:
                record_error('pipe', 'close', error)
        output_closed = not output_thread.is_alive() and output_eof.is_set() and process.stdout.closed
        if not output_closed:
            code = code or 126
    finally:
        if log is not None:
            try:
                log.close()
            except Exception as error:
                record_error('log', 'close', error)
    if output_errors:
        code = code or 126
    console(f'PHASE {name}: {"PASS" if code == 0 else "FAIL"} ({code})\n')
    # The final console write/flush is evidence too, including when child exit
    # and pipe EOF succeeded. Preserve a nonzero child/timeout status verbatim.
    if output_errors:
        code = code or 126
    result = {'name': name, 'exit_code': code, 'process_exit_code': process.returncode,
              'timed_out': timed_out, 'output_closed': output_closed,
              'output_eof': output_eof.is_set(),
              'output_errors': output_errors,
              'elapsed_seconds': round(time.monotonic() - started, 3)}
    results.append(result)
    if code:
        raise RuntimeError(f'{name} failed with status {code}')


def load_apply_module():
    spec = importlib.util.spec_from_file_location('native_dns_capability_apply', CAPABILITY / 'apply.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def require_selected_test_pass(output, name):
    if not re.search(r'^--- PASS: ' + re.escape(name) + r' \(', output, re.MULTILINE):
        raise RuntimeError('Selected actual runtime acceptance test did not report PASS')


def require_inline_ech_pass(output):
    modes = ['accepted', 'wrong_key', 'untrusted_root']
    marker = re.compile(r'^\s+ech_runtime_test\.go:\d+: INLINE_ECH_TLS13_PASS mode=(\w+)\r?$')
    seen = []
    for line in output.splitlines():
        if 'INLINE_ECH_TLS13_PASS' not in line:
            continue
        match = marker.fullmatch(line)
        if not match:
            raise RuntimeError('Inline ECH marker source or format changed')
        seen.append(match.group(1))
    names = ['TestAcceptanceInlineECH', *(f'TestAcceptanceInlineECH/{mode}' for mode in modes)]
    if sorted(seen) != sorted(modes) or any(
            len(re.findall(r'^\s*--- PASS: ' + re.escape(name) + r' \(', output, re.MULTILINE)) != 1
            for name in names) or re.search(r'^\s*--- (?:FAIL|SKIP): TestAcceptanceInlineECH', output, re.MULTILINE) \
            or not re.search(r'\nPASS\r?\n?\Z', output):
        raise RuntimeError('Inline ECH controls missing, duplicated, failed, skipped or not drained')
    return modes


def require_classic_lifetime_pass(output):
    names = [
        'TestNativeClassicLifetimeClosesBothFamilies',
        'TestNativeClassicLifetimeClosesBeforeQueryAndConcurrentClose',
        'TestNativeClassicLifetimeInterruptsBlockedDispatch',
        'TestNativeClassicLifetimeRegistrationStartCloseOrder',
        'TestNativeClassicLifetimeEDNSRetryAndLateAdmission',
        'TestNativeClassicLifetimeClosedDispatcherReleasesPayload',
    ]
    if re.search(r'^\s*--- (SKIP|FAIL): TestNativeClassicLifetime', output, re.MULTILINE) or any(
            len(re.findall(r'^--- PASS: ' + re.escape(name) + r' \(', output, re.MULTILINE)) != 1
            for name in names):
        raise RuntimeError('Classic DNS lifetime controls missing, duplicated, failed or skipped')
    return names


def checked_negative_control(name, command, *, cwd, environment, seconds, results, test, message):
    """Preserve the real nonzero result; accept only the expected joined FAIL."""
    count = len(results)
    try:
        checked(name, command, cwd=cwd, environment=environment, seconds=seconds, results=results)
    except RuntimeError:
        if len(results) != count + 1:
            raise
        result = results[-1]
        output = (EVIDENCE / (name + '.log')).read_text(encoding='utf-8')
        if result['exit_code'] != 1 or result['process_exit_code'] != 1 or result['timed_out'] or not result['output_closed'] or not result['output_eof'] or result['output_errors']:
            raise RuntimeError('Negative control did not fail cleanly with its expected test assertion')
        if len(re.findall(r'^--- FAIL: ' + re.escape(test) + r' \(', output, re.MULTILINE)) != 1 or message not in output:
            raise RuntimeError('Negative control failed for an unrelated reason')
        result['expected_negative_control'] = True
        result['expected_failure_test'] = test
        return
    raise RuntimeError('Broken ownership negative control unexpectedly passed')


def copy_managed_runtime_fixtures(ordinary):
    """Copy and bind every fixture before any ordinary-Core compilation."""
    bindings = {}
    for name in MANAGED_RUNTIME_FIXTURES:
        source = CAPABILITY / 'overlay' / name
        target = ordinary / name
        if source.is_symlink() or not source.is_file() or target.is_symlink():
            raise RuntimeError('Managed fixture must be a real file: ' + name)
        if target.exists():
            if target.read_bytes() != source.read_bytes():
                raise RuntimeError('Managed fixture copy mismatch: ' + name)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        bindings[name] = hashlib.sha256(target.read_bytes()).hexdigest()
    return bindings


def run_xdrive_full_relay(ordinary, go, environment, results, report):
    """Two actual Core peers use an independently implemented Python S3 API."""
    inputs = ['tool/xdrive_s3_fixture.py', 'tool/test_xdrive_s3_fixture.py',
              'tool/fixtures/xdrive_relay_runtime_test.go',
              'example/xdrive/s3.json', 'example/xdrive/google-drive.json']
    before = {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest() for name in inputs}
    report['xdrive_relay_source_sha256'] = before
    checked('xdrive-s3-fixture-guards', [sys.executable, '-u', str(ROOT / 'tool/test_xdrive_s3_fixture.py')],
            cwd=ROOT, environment=environment, seconds=30, results=results)
    package = ordinary / 'native_xdrive_relay_runtime'
    package.mkdir()
    target = package / 'relay_test.go'
    shutil.copyfile(ROOT / 'tool/fixtures/xdrive_relay_runtime_test.go', target)
    if hashlib.sha256(target.read_bytes()).hexdigest() != before['tool/fixtures/xdrive_relay_runtime_test.go']:
        raise RuntimeError('Full relay fixture copy mismatch')
    examples = package / 'testdata'
    examples.mkdir()
    for name in ('s3.json', 'google-drive.json'):
        shutil.copyfile(ROOT / 'example/xdrive' / name, examples / name)
    suffix = '.test.exe' if os.name == 'nt' else '.test'
    binary = EVIDENCE / ('xdrive-full-relay' + suffix)
    checked('xdrive-full-relay-compile', [go, 'test', '-c', '-o', str(binary), './native_xdrive_relay_runtime'],
            cwd=ordinary, environment=environment, seconds=300, results=results)
    spec = importlib.util.spec_from_file_location('xdrive_s3_loopback_fixture', ROOT / 'tool/xdrive_s3_fixture.py')
    fixture = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fixture)
    with fixture.running_server() as server:
        child_environment = dict(environment, FLUTTER_VLESS_XDRIVE_FIXTURE_URL=server.endpoint)
        selected = ['TestAcceptanceXdriveS3FullCoreRelay', 'TestAcceptanceXdriveExampleContracts']
        checked('xdrive-full-relay-runtime', [str(binary), '-test.run', '^(' + '|'.join(selected) + ')$', '-test.v', '-test.timeout=35s'],
                cwd=ordinary, environment=child_environment, seconds=45, results=results)
        output = (EVIDENCE / 'xdrive-full-relay-runtime.log').read_text(encoding='utf-8')
        for name in selected:
            require_selected_test_pass(output, name)
        for generation in (0, 1):
            if len(re.findall(r'^\s*--- PASS: ' + selected[0] + '/fresh-owner-' + str(generation) + r' \(', output, re.M)) != 1:
                raise RuntimeError('Full cloud relay owner generation missing')
        for name in ('s3.json', 'google-drive.json'):
            for suffix in ('', '/missing-encryption', '/default-multiplex', '/vision-flow', '/negative-multiplex', '/skip-udp443'):
                if len(re.findall(r'^\s*--- PASS: ' + re.escape(selected[1] + '/' + name + suffix) + r' \(', output, re.M)) != 1:
                    raise RuntimeError('Documented XDRIVE example contract check missing')
        results[-1]['selected_tests'] = selected
    counts = server.snapshot()
    report['xdrive_full_relay_s3_counts'] = counts
    report['xdrive_full_relay_server_closed'] = True
    if counts['active_connections'] or counts['handler_failures'] or counts['signature_failures'] or counts['request_failures'] or min(counts['PUT'], counts['GET'], counts['LIST']) <= 0 or min(counts['put_bytes'], counts['get_bytes']) < 128 * 1024:
        raise RuntimeError('Full relay did not produce clean authenticated object-store traffic')
    if any(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected for name, expected in before.items()) or hashlib.sha256(target.read_bytes()).hexdigest() != before['tool/fixtures/xdrive_relay_runtime_test.go']:
        raise RuntimeError('Full relay sources changed during execution')
    if any(hashlib.sha256((examples / name).read_bytes()).hexdigest() != before['example/xdrive/' + name] for name in ('s3.json', 'google-drive.json')):
        raise RuntimeError('Copied XDRIVE examples changed during execution')
    report['xdrive_relay_sources_unchanged'] = True


GEODATA_TEST = 'TestNativeGeoDataCloseCancelsNonIdleScheduledDownload'


def geodata_without_cancel(original):
    """Remove only the owned child cancellation from the pinned upstream Close."""
    name = 'app/geodata/geodata.go'
    if hashlib.sha256(original).hexdigest() != MANIFEST['upstream_sha256'][name]:
        raise RuntimeError('GeoDAT cancellation control source mismatch')
    anchor = b'\tif g.cancel != nil {\n\t\tg.cancel()\n\t}\n'
    if original.count(anchor) != 1 or original.index(anchor) < original.index(b'func (g *Instance) Close() error {'):
        raise RuntimeError('GeoDAT cancellation control boundary changed')
    return original.replace(anchor, b'\t// Negative control: omit child cancellation before joining cron.\n')


def require_geodata_pass(output, closes):
    require_selected_test_pass(output, GEODATA_TEST)
    counts = re.findall(r'^\s+native_geodata_lifetime_test\.go:\d+: GEODATA_IDLE_POOL_CLOSES=(\d+)\r?$',
                        output, re.MULTILINE)
    if counts != [str(closes)]:
        raise RuntimeError('Unexpected GeoDAT idle pool close count')


def run_managed_service_runtime(source, core, go, environment, results, report):
    """Only called behind the existing CI-only runtime admission boundary."""
    # The 26.12.22 upstream already cancels its own request. Prove it passes
    # unchanged, then break only that cancellation in a separate control.
    original = EVIDENCE / 'GeoDataOriginal'
    shutil.copytree(core, original)
    restored = {}
    for name in ('app/geodata/geodata.go', 'app/geodata/download.go'):
        shutil.copyfile(source / name, original / name)
        restored[name] = hashlib.sha256((original / name).read_bytes()).hexdigest()
        if restored[name] != MANIFEST['upstream_sha256'][name]:
            raise RuntimeError('GeoDAT upstream restoration mismatch: ' + name)
    report['geodata_original_source_sha256'] = restored
    suffix = '.test.exe' if os.name == 'nt' else '.test'
    baseline = EVIDENCE / ('geodata-original' + suffix)
    arguments = ['-test.run', '^' + GEODATA_TEST + '$', '-test.v', '-test.timeout=15s']
    checked('geodata-original-compile', [go, 'test', '-c', '-o', str(baseline), './app/geodata'],
            cwd=original, environment=environment, seconds=300, results=results)
    checked('geodata-original-close', [str(baseline), *arguments], cwd=original,
            environment=environment, seconds=25, results=results)
    require_geodata_pass((EVIDENCE / 'geodata-original-close.log').read_text(encoding='utf-8'), 1)
    results[-1].update(selected_tests=[GEODATA_TEST], idle_pool_closes=1)

    red = EVIDENCE / 'GeoDataNoCancellation'
    shutil.copytree(original, red)
    path = red / 'app/geodata/geodata.go'
    path.write_bytes(geodata_without_cancel(path.read_bytes()))
    report['geodata_negative_control_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    red_binary = EVIDENCE / ('geodata-no-cancellation' + suffix)
    checked('geodata-negative-compile', [go, 'test', '-c', '-o', str(red_binary), './app/geodata'],
            cwd=red, environment=environment, seconds=300, results=results)
    checked_negative_control('geodata-negative-close', [str(red_binary), *arguments],
        cwd=red, environment=environment, seconds=25, results=results,
        test=GEODATA_TEST, message='GeoDAT Close waited on a non-idle download')
    geodata_binary = EVIDENCE / ('geodata' + suffix)
    names = ['TestNativeGeoDataCloseCancelsNonIdleScheduledDownload', 'TestNativeGeoDataSwapFailureRestoresEveryOriginalAndCleansBackups', 'TestNativeGeoDataAssetCountAndOversizeMetadataRejectBeforeReplacement']
    checked('geodata-owned-runtime', [str(geodata_binary), '-test.run', '^TestNativeGeoData', '-test.v', '-test.timeout=20s'], cwd=core, environment=environment, seconds=30, results=results)
    output = (EVIDENCE / 'geodata-owned-runtime.log').read_text(encoding='utf-8')
    require_geodata_pass(output, 2)
    for name in names[1:]:
        require_selected_test_pass(output, name)
    results[-1].update(selected_tests=names, idle_pool_closes=2)

    # XDRIVE's shipped path uses ordinary protected Core, not the stricter
    # separately unpublished native-DNS transport admission prototype.
    routing = ROOT / 'third_party/xray-vpn-routing'
    dependencies = [routing / 'apply.py', routing / 'pin-manifest.json']
    report['managed_ordinary_copier_sha256'] = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in dependencies}
    spec = importlib.util.spec_from_file_location('managed_ordinary_apply', routing / 'apply.py')
    copier = importlib.util.module_from_spec(spec); spec.loader.exec_module(copier)
    ordinary = EVIDENCE / 'ManagedOrdinary'
    copier.copy_and_apply_lifetimes(source, ordinary, go=go, routing=False)
    report['managed_runtime_fixture_sha256'] = copy_managed_runtime_fixtures(ordinary)
    tracked = [*MANIFEST['upstream_sha256'], 'transport/internet/native_service_lifetime.go', 'transport/internet/xdrive/native_lifetime.go', 'main/native_services_cli.go', *MANAGED_RUNTIME_FIXTURES]
    report['managed_ordinary_source_sha256'] = {name: hashlib.sha256((ordinary / name).read_bytes()).hexdigest() for name in tracked}
    for label, package, selection, names in [
        ('xdrive-cloud', 'transport/internet/xdrive', '^TestAcceptanceXdrive', ['TestAcceptanceXdriveServiceDialUsesOnlyExplicitFront', 'TestAcceptanceXdriveS3RequestsSigningFrontingAndClose', 'TestAcceptanceXdriveS3SignatureVerifierVector', 'TestAcceptanceXdriveGoogleDriveRequestsAndFreshOwner', 'TestAcceptanceXdriveGoogleOAuthAndAPIHTTPAuthenticationAndCancellation']),
        ('managed-core', 'core', '^TestAcceptanceManagedCoreCloseAndFailedConstruction$', ['TestAcceptanceManagedCoreCloseAndFailedConstruction']),
    ]:
        binary = EVIDENCE / (label + suffix)
        checked(label + '-compile', [go, 'test', '-c', '-o', str(binary), './' + package], cwd=ordinary, environment=environment, seconds=300, results=results)
        checked(label + '-runtime', [str(binary), '-test.run', selection, '-test.v', '-test.timeout=25s'], cwd=ordinary, environment=environment, seconds=35, results=results)
        for name in names: require_selected_test_pass((EVIDENCE / (label + '-runtime.log')).read_text(encoding='utf-8'), name)
        results[-1]['selected_tests'] = names
    launcher = EVIDENCE / ('managed-core.exe' if os.name == 'nt' else 'managed-core')
    checked('managed-cli-build', [go, 'build', '-trimpath', '-buildvcs=false', '-o', str(launcher), './main'], cwd=ordinary, environment=environment, seconds=300, results=results)
    checked('managed-cli-capabilities', [str(launcher), 'native-services', 'capabilities'], cwd=ordinary, environment=environment, seconds=10, results=results)
    reply = json.loads((EVIDENCE / 'managed-cli-capabilities.log').read_text(encoding='utf-8'))
    if reply != {'stage': 'capabilities', 'code': 0, 'managed_service_lifetimes': 7}: raise RuntimeError('Actual managed CLI capabilities differ')
    report['managed_cli_sha256'] = hashlib.sha256(launcher.read_bytes()).hexdigest()

    run_xdrive_full_relay(ordinary, go, environment, results, report)

    # A deliberately broken Close remains compilable. The test must detect
    # this missing cancellation and force its own parent cleanup after failure.
    negative = EVIDENCE / 'XdriveNoCancellation'
    shutil.copytree(ordinary, negative)
    path = negative / 'transport/internet/native_service_lifetime.go'
    text = path.read_text(); before = '\tn.cancel()\n'
    if text.count(before) != 1: raise RuntimeError('XDRIVE cancellation negative-control boundary changed')
    path.write_text(text.replace(before, '\t// Negative control: owner cancellation deliberately omitted.\n'))
    report['xdrive_negative_control_sha256'] = hashlib.sha256(path.read_bytes()).hexdigest()
    binary = EVIDENCE / ('xdrive-no-cancellation' + suffix)
    checked('xdrive-negative-compile', [go, 'test', '-c', '-o', str(binary), './transport/internet/xdrive'], cwd=negative, environment=environment, seconds=300, results=results)
    checked_negative_control('xdrive-negative-close', [str(binary), '-test.run', '^TestNativeXdriveCoreCloseCancelsTokenOrServiceRequestWithoutStallWait$', '-test.v', '-test.timeout=10s'],
        cwd=negative, environment=environment, seconds=20, results=results,
        test='TestNativeXdriveCoreCloseCancelsTokenOrServiceRequestWithoutStallWait', message='request survived Core.Close')
    if any(hashlib.sha256((ordinary / name).read_bytes()).hexdigest() != expected for name, expected in report['managed_ordinary_source_sha256'].items()): raise RuntimeError('Managed positive source changed during verification')
    if any(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected for name, expected in report['managed_ordinary_copier_sha256'].items()): raise RuntimeError('Managed copier changed during verification')
    report['managed_positive_source_unchanged'] = True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-runtime', action='store_true')
    parser.add_argument('--go', default='go', help='Go 1.27+ executable; no toolchain mutation')
    arguments = parser.parse_args()
    if arguments.run_runtime and not runtime_authorized():
        parser.error('Runtime execution requires CI=true; Darwin also requires GITHUB_ACTIONS=true')
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    results = []
    report = {'capability': MANIFEST['capability'], 'published': False,
              'core_commit': MANIFEST['core_commit'], 'runtime_requested': arguments.run_runtime,
              'go_binary': str(Path(shutil.which(arguments.go) or arguments.go).resolve()),
              'results': results}
    environment = dict(os.environ, GOTOOLCHAIN='local', GOWORK='off')
    core = EVIDENCE / 'Core'
    source = None
    # Refuse to remove a pre-existing directory. Existing evidence belongs to
    # its earlier invocation and must be handled explicitly by the caller.
    if core.exists() or core.is_symlink():
        parser.error('build/native_dns_context_runtime/Core already exists; use a fresh checkout/evidence directory')
    try:
        checked('python-copier-guards', [sys.executable, str(CAPABILITY / 'test_apply.py')],
                cwd=ROOT, environment=environment, seconds=30, results=results)
        checked('python-runner-guards', [sys.executable, str(ROOT / 'tool/test_native_dns_context_runner.py')],
                cwd=ROOT, environment=environment, seconds=30, results=results)
        download = subprocess.run([arguments.go, 'mod', 'download', '-json',
                                   f"{MANIFEST['module']}@{MANIFEST['module_version']}"],
                                  cwd=ROOT / 'third_party/xray-mobile', env=environment,
                                  text=True, capture_output=True, check=True, timeout=180)
        metadata = json.loads(download.stdout)
        if metadata.get('Version') != MANIFEST['module_version'] or metadata.get('Sum') != MANIFEST['module_sum']:
            raise RuntimeError('Pinned Core version/checksum mismatch')
        source = Path(metadata['Dir']).resolve()
        report['module_sum'] = metadata['Sum']
        report['apply_sha256'] = hashlib.sha256((CAPABILITY / 'apply.py').read_bytes()).hexdigest()
        report['patch_modules_sha256'] = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(CAPABILITY.glob('*_patch.py'))}
        report['overlay_sha256'] = {
            str(path.relative_to(CAPABILITY / 'overlay')).replace(os.sep, '/'):
            hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted((CAPABILITY / 'overlay').rglob('*.go'))}
        report['fixture_sha256'] = {
            str(path.relative_to(ROOT / 'tool/fixtures/native_dns_context_runtime')).replace(os.sep, '/'):
            hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted((ROOT / 'tool/fixtures/native_dns_context_runtime').rglob('*.go'))}
        overlay = load_apply_module()
        overlay.copy_and_apply(source, core, go=arguments.go)
        report['patched_source_sha256'] = {path: hashlib.sha256((core / path).read_bytes()).hexdigest()
                                          for path in MANIFEST['upstream_sha256'] if path.endswith('.go')}
        fixture = core / 'native_dns_context_runtime'
        shutil.copytree(ROOT / 'tool/fixtures/native_dns_context_runtime', fixture)
        examples = ROOT / 'example/configs/finalmask'
        report['compatibility_examples_sha256'] = {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in sorted(examples.glob('*.json'))}
        if set(report['compatibility_examples_sha256']) != {'legacy-freedom.json', 'finalmask.json'}:
            raise RuntimeError('Documented finalmask migration examples are missing')
        shutil.copytree(examples, fixture / 'testdata/finalmask')
        for name, package in [('internet', 'transport/internet'),
                              ('internetudp', 'transport/internet/udp'),
                              ('inbound', 'app/proxyman/inbound'),
                              ('outbound', 'app/proxyman/outbound'),
                              ('freedom', 'proxy/freedom'),
                              ('socks', 'proxy/socks'),
                              ('nativeconfig', 'common/nativeconfig'),
                              ('dnsfeature', 'features/dns'),
                              ('routingfeature', 'features/routing'),
                              ('localdns', 'features/dns/localdns'),
                              ('appdns', 'app/dns'),
                              ('xdrive', 'transport/internet/xdrive'),
                              ('geodata', 'app/geodata'),
                              ('core', 'core'),
                              ('nativednsruntime', 'common/nativednsruntime'),
                              ('nativeinstance', 'common/nativeinstance'),
                              ('nativepreview', 'main/nativepreview')]:
            binary = EVIDENCE / (name + ('.test.exe' if os.name == 'nt' else '.test'))
            checked(name + '-compile', [arguments.go, 'test', '-c', '-o', str(binary), './' + package],
                    cwd=core, environment=environment, seconds=300, results=results)
            if name == 'geodata':
                continue  # Its real TLS/scheduler fixtures require --run-runtime.
            # nativeconfig contains only decode/plan/static-host value tests;
            # its package has no Core execution, resolver or socket operations.
            selection = '^TestNative'
            checked(name + '-pure-tests', [str(binary), '-test.run', selection, '-test.v', '-test.timeout=20s'],
                    cwd=core, environment=environment, seconds=35, results=results)
            if name == 'appdns':
                results[-1]['classic_lifetime_selected_tests'] = require_classic_lifetime_pass(
                    (EVIDENCE / (name + '-pure-tests.log')).read_text(encoding='utf-8'))
        binary = EVIDENCE / ('acceptance.test.exe' if os.name == 'nt' else 'acceptance.test')
        checked('runtime-compile', [arguments.go, 'test', '-c', '-o', str(binary), './native_dns_context_runtime'],
                cwd=core, environment=environment, seconds=300, results=results)
        launcher = EVIDENCE / ('native-preview.exe' if os.name == 'nt' else 'native-preview')
        checked('native-launcher-build', [arguments.go, 'build', '-trimpath', '-buildvcs=false', '-o', str(launcher), './main/nativepreview'],
                cwd=core, environment=environment, seconds=300, results=results)
        report['native_launcher_sha256'] = hashlib.sha256(launcher.read_bytes()).hexdigest()
        if arguments.run_runtime:
            runtime_environment = dict(environment, FLUTTER_VLESS_NATIVE_PREVIEW=str(launcher.resolve()))
            selected_tests = ['TestAcceptanceNativeDNSRuntime', 'TestAcceptanceNativeDNSLocalDefault', 'TestAcceptanceNativeDNSNAT64', 'TestAcceptanceNativeDNSLauncher', 'TestAcceptanceNativeDNSSystemBridge', 'TestAcceptanceNativeDNSManagedInput', 'TestAcceptanceCoreCompatibility', 'TestAcceptanceInlineECH']
            checked('runtime-loopback', [str(binary), '-test.run', '^TestAcceptance(NativeDNS(Runtime|LocalDefault|NAT64|Launcher|SystemBridge|ManagedInput)|CoreCompatibility|InlineECH)$', '-test.v', '-test.timeout=75s'],
                    cwd=core, environment=runtime_environment, seconds=90, results=results)
            for name in selected_tests:
                require_selected_test_pass((EVIDENCE / 'runtime-loopback.log').read_text(encoding='utf-8'), name)
            results[-1]['selected_test_pass'] = True
            results[-1]['selected_tests'] = selected_tests
            results[-1]['inline_ech_modes'] = require_inline_ech_pass(
                (EVIDENCE / 'runtime-loopback.log').read_text(encoding='utf-8'))
            run_managed_service_runtime(source, core, arguments.go, environment, results, report)
        report['module_cache_targeted_sources_unchanged'] = all(
            hashlib.sha256((source / path).read_bytes()).hexdigest() == expected
            for path, expected in MANIFEST['upstream_sha256'].items())
        if not report['module_cache_targeted_sources_unchanged']:
            raise RuntimeError('Source cache verification changed')
        for folder, key, copied in [(CAPABILITY / 'overlay', 'overlay_sha256', core),
                                    (ROOT / 'tool/fixtures/native_dns_context_runtime', 'fixture_sha256', fixture)]:
            current = {str(path.relative_to(folder)).replace(os.sep, '/'):
                       hashlib.sha256(path.read_bytes()).hexdigest()
                       for path in sorted(folder.rglob('*.go'))}
            if current != report[key] or any(hashlib.sha256((copied / path).read_bytes()).hexdigest() != expected
                                             for path, expected in report[key].items()):
                raise RuntimeError('Source snapshot changed during verification; repeat in a stable checkout')
        report['source_snapshot_unchanged'] = True
        for name, digest in report['compatibility_examples_sha256'].items():
            if hashlib.sha256((examples / name).read_bytes()).hexdigest() != digest or hashlib.sha256((fixture / 'testdata/finalmask' / name).read_bytes()).hexdigest() != digest:
                raise RuntimeError('Documented compatibility examples changed during verification')
        if hashlib.sha256((CAPABILITY / 'apply.py').read_bytes()).hexdigest() != report['apply_sha256']:
            raise RuntimeError('Overlay application source changed during verification')
        current_patch_modules = {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                 for path in sorted(CAPABILITY.glob('*_patch.py'))}
        if current_patch_modules != report['patch_modules_sha256']:
            raise RuntimeError('Overlay patch module changed during verification')
        if any(hashlib.sha256((core / path).read_bytes()).hexdigest() != digest
               for path, digest in report['patched_source_sha256'].items()):
            raise RuntimeError('Patched Core source changed during verification')
        report['success'] = True
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        report['success'] = False
        report['error'] = str(error)
        print(f'Native DNS capability check failed: {error}', file=sys.stderr)
    finally:
        if source is not None:
            report['module_cache_targeted_sources_unchanged'] = all(
                hashlib.sha256((source / path).read_bytes()).hexdigest() == expected
                for path, expected in MANIFEST['upstream_sha256'].items())
        (EVIDENCE / 'result.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    return 0 if report.get('success') else 1


if __name__ == '__main__':
    raise SystemExit(main())
