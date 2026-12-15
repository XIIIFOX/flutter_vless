"""Stage an API 35-only MTU test build. Neither checkout is modified."""
import json
import os
import shutil
import subprocess
import sys

if __package__:
    from .android_mtu_ab import ROOT, SERVICE, require, variant
else:
    from android_mtu_ab import ROOT, SERVICE, require, variant


TRIALS = ('01-1500', '02-4000')


def stage(root, trial):
    require(trial in TRIALS, 'unexpected UDP MTU trial')
    original = (root / SERVICE).read_text()
    require(original == (root / 'build/consumer' / SERVICE).read_text(), 'unexpected Android service overlay')
    modified = variant(original, int(trial[-4:]))
    # Copy the already verified consumer pins with the test sources. The
    # standard APK verifier still compares the result to build/consumer.
    host = root / f'build/android-udp-mtu-host-{trial}'
    shutil.copytree(root, host, symlinks=True,
                    ignore=shutil.ignore_patterns('.git', 'build', '.gradle', '.dart_tool', '__pycache__'))
    target = host / SERVICE
    require(target.resolve().is_relative_to(host.resolve()) and target.read_text() == original,
            'invalid scratch service')
    target.write_text(modified)


def check_cleanup(folder, status):
    summary = json.loads((folder / 'summary.json').read_text())
    require(summary['emulator'] == 'emulator-5554' and summary['exit_code'] == status and
            (folder / 'cleanup-verified.log').read_text().strip() == 'verified',
            'UDP fixture cleanup not verified')
    if status:
        # Do not continue after a timeout, missing receipt, changed TUN or
        # setup failure. A complete receipt with delivery loss is comparable.
        data = json.loads((folder / 'udp-spike.json').read_text())
        proof = data['mtu_probe']
        require(status == 1 and not summary['passed'] and summary['last_phase'] == 'owned-udp-spike'
                and proof['delivery_check_failed'] is True and proof['before'] == proof['after']
                and data['sent'] == 60 * 4096 and not data['sender_failed']
                and (data['lost'] > 0 or data['bad'] > 0 or data['duplicates'] > 0),
                'unexpected failure in UDP MTU fixture')
    else:
        require(summary['passed'] and summary['last_phase'] == 'complete', 'incomplete UDP trial')


def run():
    output = ROOT / 'build/android-udp-mtu'
    output.mkdir()
    failed = False
    for trial in TRIALS:
        print('Starting UDP MTU trial', trial, flush=True)
        status = subprocess.run(['bash', 'tool/test_android_security_emulator.sh', '--owned-udp-mtu'],
                                cwd=ROOT, env=dict(os.environ, ANDROID_UDP_MTU_TRIAL=trial)).returncode
        check_cleanup(output / trial, status)
        failed |= status != 0
    return int(failed)


if __name__ == '__main__':
    expected = dict(GITHUB_ACTIONS='true', RUNNER_ENVIRONMENT='github-hosted', RUNNER_OS='Linux',
                    GITHUB_REF='refs/heads/fr/macos-connected-progress-cpu', ANDROID_SERIAL='emulator-5554',
                    FIXTURE_TRANSPORT='udp-mtu', ANDROID_VLESS_TUN_DIAGNOSTICS='false')
    require(all(os.environ.get(k) == v for k, v in expected.items()), 'hosted UDP MTU test only')
    if sys.argv[1:] == ['run']:
        sys.exit(run())
    require(not sys.argv[1:], 'unexpected UDP MTU command')
    stage(ROOT, os.environ['ANDROID_UDP_MTU_TRIAL'])
