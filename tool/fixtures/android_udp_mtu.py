"""Stage an API 35-only MTU test build. Neither checkout is modified."""
import os
from pathlib import Path
import shutil

from android_mtu_ab import ROOT, SERVICE, require, variant


def stage(root):
    original = (root / SERVICE).read_text()
    require(original == (root / 'build/consumer' / SERVICE).read_text(), 'unexpected Android service overlay')
    modified = variant(original, 4000)
    # Copy the already verified consumer pins with the test sources. The
    # standard APK verifier still compares the result to build/consumer.
    host = root / 'build/android-udp-mtu-host'
    shutil.copytree(root, host, symlinks=True,
                    ignore=shutil.ignore_patterns('.git', 'build', '.gradle', '.dart_tool', '__pycache__'))
    target = host / SERVICE
    require(target.resolve().is_relative_to(host.resolve()) and target.read_text() == original,
            'invalid scratch service')
    target.write_text(modified)


if __name__ == '__main__':
    expected = dict(GITHUB_ACTIONS='true', RUNNER_ENVIRONMENT='github-hosted', RUNNER_OS='Linux',
                    GITHUB_REF='refs/heads/fr/macos-connected-progress-cpu', ANDROID_SERIAL='emulator-5554',
                    FIXTURE_TRANSPORT='udp-mtu', ANDROID_VLESS_TUN_DIAGNOSTICS='false')
    require(all(os.environ.get(k) == v for k, v in expected.items()), 'hosted UDP MTU test only')
    stage(ROOT)
