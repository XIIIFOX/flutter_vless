"""Check the production Dart wire names against all four native dispatchers."""
from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]
PACKAGES = ROOT / 'packages'
ADAPTER = PACKAGES / 'flutter_vless_platform_interface/lib/src/vless_method_channel_adapter.dart'
APPLE = {
    'iOS': ROOT / 'ios/flutter_vless/Sources/flutter_vless/FlutterVlessPlugin.swift',
    'macOS': PACKAGES / 'flutter_vless_macos/macos/flutter_vless_macos/Sources/flutter_vless_macos/FlutterVlessPlugin.swift',
}
ANDROID = PACKAGES / 'flutter_vless_android/android/src/main/kotlin/com/github/tfox/flutter_vless/FlutterVlessPlugin.kt'
WINDOWS = PACKAGES / 'flutter_vless_windows/windows/flutter_vless_plugin.cpp'


class MethodChannelContract(unittest.TestCase):
    def test_registered_channels(self):
        dart = ADAPTER.read_text()
        for channel in ('flutter_vless', 'flutter_vless/status'):
            self.assertIn(f"Channel('{channel}')", dart)
            for platform, path in {**APPLE, 'Android': ANDROID, 'Windows': WINDOWS}.items():
                with self.subTest(platform=platform, channel=channel):
                    # Check actual registration, not a string in a diagnostic.
                    prefix = (r'Channel\(name:\s*' if platform in APPLE else
                              r'Channel\(binding\.binaryMessenger,\s*' if platform == 'Android' else
                              r'registrar->messenger\(\),\s*')
                    self.assertRegex(path.read_text(), prefix + f'"{channel}"')

    def test_example_reembeds_updated_pods(self):
        # A rebuilt framework binary can leave the directory timestamp unchanged.
        # Xcode previously skipped embedding and kept the old dispatcher.
        for platform in ('ios', 'macos'):
            with self.subTest(platform=platform):
                project = (ROOT / 'example' / platform / 'Runner.xcodeproj/project.pbxproj').read_text()
                phase = project.split('/* [CP] Embed Pods Frameworks */ = {', 1)[1].split('};', 1)[0]
                self.assertIn('alwaysOutOfDate = 1;', phase)

    def test_native_dispatchers_cover_dart(self):
        dart = ADAPTER.read_text()
        calls = re.findall(r'\.invoke(?:List|Map)?Method(?:<[^>]+>)?\s*\(\s*', dart)
        names = re.findall(r"""\.invoke(?:List|Map)?Method(?:<[^>]+>)?\s*\(\s*['"](\w+)['"]""", dart)
        self.assertEqual(len(names), len(calls), 'Inspect new nonliteral channel calls')
        expected = set(names)
        self.assertTrue({'clearQuickAccessProfile', 'requestAddQuickTile'} <= expected)
        handlers = {}
        for platform, path in APPLE.items():
            switch = path.read_text().split('switch call.method {', 1)[1].split('default:', 1)[0]
            handlers[platform] = re.findall(r'^\s*case "(\w+)":', switch, re.M)
        kotlin = ANDROID.read_text().split('when (call.method) {', 1)[1]
        handlers['Android'] = re.findall(r'^\s*"(\w+)"\s*->', kotlin, re.M)
        handlers['Windows'] = re.findall(
            r'method_call\.method_name\(\)(?:\s*==\s*|\.compare\()"(\w+)"', WINDOWS.read_text())
        for platform, methods in handlers.items():
            with self.subTest(platform=platform):
                self.assertEqual(expected - set(methods), set(), 'Missing native handlers')


if __name__ == '__main__':
    unittest.main()
