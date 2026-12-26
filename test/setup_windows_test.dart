import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:archive/archive.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_vless/src/setup/common.dart';
import 'package:flutter_vless/src/setup/windows.dart';
import 'package:flutter_vless/src/setup/wintun_stage.dart';
import 'package:path/path.dart' as p;

const _cmake = r'''
cmake_minimum_required(VERSION 3.14)
project(runner LANGUAGES CXX)
install(TARGETS runner RUNTIME DESTINATION "${CMAKE_INSTALL_PREFIX}" COMPONENT Runtime)
''';
const _fragment = 'windows/flutter_vless_runtime.cmake';
const _stage = 'windows/.flutter_vless/runtime/x64';

void main() {
  late Directory root;
  late int calls;

  File projectFile(String path) => File.fromUri(root.uri.resolve(path));

  void write(String path, List<int> bytes) => projectFile(path)
    ..parent.createSync(recursive: true)
    ..writeAsBytesSync(bytes);

  SetupPlan inspect(
    SetupMode mode, {
    String? source,
    String? arch,
    WindowsRuntimeDownload? download,
    File? Function()? findBundledWorker,
  }) {
    final request = SetupRequest(
      root: root,
      platform: SetupPlatform.windows,
      mode: mode,
      runtimeDirectory: source,
      architecture: arch ?? 'x64',
    );
    final plan = SetupPlan(request);
    planWindows(
      request,
      plan,
      findBundledWorker: findBundledWorker ?? () => null,
      download: download ??
          (uri, limit) async {
            calls++;
            return Uint8List.fromList([42]);
          },
    );
    return plan;
  }

  setUp(() {
    root = Directory.systemTemp.createTempSync('vless-windows-setup-');
    calls = 0;
    write('windows/CMakeLists.txt', _cmake.codeUnits);
    write('windows/.gitignore', 'flutter/ephemeral/\n'.codeUnits);
  });

  tearDown(() => root.deleteSync(recursive: true));

  test('read-only planning selects downloads by requested mode', () {
    final proxy = inspect(SetupMode.proxy);
    expect(proxy.pendingActions, hasLength(1));
    final vpn = inspect(SetupMode.vpn);
    expect(vpn.pendingActions, hasLength(4));
    expect(vpn.changedPaths, contains(p.normalize(_fragment)));
    expect(calls, 0);
    expect(projectFile('windows/CMakeLists.txt').readAsStringSync(), _cmake);
    expect(projectFile(_fragment).existsSync(), isFalse);
  });

  test('the source CLI selects the pinned helper from the dependency',
      () async {
    // The standalone Dart VM resolves package URIs. The Flutter test engine
    // does not support that API. Run the same command as the Example build.
    write('pubspec.yaml',
        'name: windows_test\ndependencies:\n  flutter_vless: any\n'.codeUnits);
    final result = await Process.run(
      'dart',
      [
        '--packages=${p.absolute('.dart_tool/package_config.json')}',
        p.absolute('bin/setup.dart'),
        '--platform',
        'windows',
        '--vpn',
        '--arch',
        'x64',
        '--non-interactive',
        '--dry-run',
      ],
      runInShell: Platform.isWindows,
      workingDirectory: root.path,
    );
    expect(result.exitCode, 0, reason: result.stderr.toString());
    expect(result.stdout, contains('Verify bundled tun2socks '));
    expect(result.stdout, isNot(contains('Download and verify tun2socks')));
    expect(projectFile(_fragment).existsSync(), isFalse);
  });

  test('a missing planned bundle fails closed without a worker download',
      () async {
    final urls = <String>[];
    final plan = inspect(
      SetupMode.vpn,
      findBundledWorker: () => projectFile('gone.zip'),
      download: (uri, limit) async {
        urls.add(uri.pathSegments.last);
        return Uint8List(0);
      },
    );
    await expectLater(
      plan.apply(),
      throwsA(isA<SetupException>().having(
        (e) => e.message,
        'message',
        contains('Invalid bundled tun2socks'),
      )),
    );
    expect(urls, ['Xray-windows-managed-64.zip', 'wintun-0.14.1.zip']);
    expect(projectFile('windows/CMakeLists.txt').readAsStringSync(), _cmake);
    expect(projectFile(_fragment).existsSync(), isFalse);
  });

  test('proxy and supplied VPN runtimes never look up the bundle', () {
    File? unexpected() => throw StateError('unexpected helper lookup');
    final proxy = inspect(SetupMode.proxy, findBundledWorker: unexpected);
    expect(proxy.pendingActions.single, startsWith('Download and verify Xray'));
    write('vendor/xray.exe', _pe());
    write('vendor/tun2socks.exe', _pe());
    write('vendor/wintun.dll', _pe(dll: true));
    final custom =
        inspect(SetupMode.vpn, source: 'vendor', findBundledWorker: unexpected);
    expect(custom.pendingActions, isEmpty);
    expect(calls, 0);
  });

  test('a modified worker is never replaced during a bundled upgrade', () {
    write('$_stage/tun2socks.exe', _pe());
    expect(
      () => inspect(SetupMode.vpn,
          findBundledWorker: () => projectFile('bundle.zip')),
      throwsA(isA<SetupException>().having(
        (e) => e.message,
        'message',
        contains('differs from the pinned runtime'),
      )),
    );
    expect(projectFile('$_stage/tun2socks.exe').readAsBytesSync(), _pe());
    expect(calls, 0);
  });

  test('only the known managed helpers can migrate to the bundle', () {
    expect(windowsTun2socksUpgradeHashes, {
      'a1f8ac84852ed9a9c7a50949cd0290b6f1594e118bf053416b9b55b7cd7ae414',
      '46f876e9914ff6abb0d732a408ac11fa55e1206717ada04a34c0d86e4dfaeeda',
      '964c3899315147ee3cd653f426c898bf9beefce7888fbb328abb6d5a8c5d8330',
    });
    final bundle = File('lib/src/setup/windows/tun2socks-windows-amd64.zip');
    final archive = ZipDecoder().decodeBytes(bundle.readAsBytesSync());
    final current = archive.findFile('tun2socks.exe')!.content;
    final previous =
        File('example/windows/xray/tun2socks.exe').readAsBytesSync();
    const worker = '$_stage/tun2socks.exe';
    // Keep the license current so only a worker upgrade can queue the ZIP.
    write('$_stage/LICENSE.tun2socks',
        archive.findFile('LICENSE.tun2socks')!.content);
    SetupPlan planned() =>
        inspect(SetupMode.vpn, findBundledWorker: () => bundle);
    final upgrade = contains(startsWith('Verify bundled tun2socks'));
    write(worker, previous);
    expect(planned().pendingActions, upgrade);
    expect(projectFile(worker).readAsBytesSync(), previous);

    write(worker, current);
    expect(planned().pendingActions, isNot(upgrade));
    final modified = Uint8List.fromList(current);
    modified[modified.length - 1] ^= 1;
    write(worker, modified);
    expect(planned, throwsA(isA<SetupException>()));
    expect(projectFile(worker).readAsBytesSync(), modified);
    expect(calls, 0);
  });

  test('Wintun inspection and opt-in apply use the pinned runtime path',
      () async {
    final request = SetupRequest(
      root: root,
      platform: SetupPlatform.windows,
      mode: SetupMode.vpn,
      architecture: 'x64',
    );
    final actions = <String>[];
    var present = false;
    Future<WindowsWintunResult> run(String action, File dll) async {
      actions.add(action);
      expect(dll.path, projectFile('$_stage/wintun.dll').path);
      if (present) return WindowsWintunResult.present;
      if (action == 'inspect') return WindowsWintunResult.absent;
      present = true;
      return WindowsWintunResult.staged;
    }

    final pending = await inspectWindowsWintun(request, run: run);
    expect(pending.present, isFalse);
    expect(actions, ['inspect']);
    expect(projectFile(_fragment).existsSync(), isFalse);
    expect(await pending.stage(), isTrue);
    final repeated = await inspectWindowsWintun(request, run: run);
    expect(repeated.present, isTrue);
    expect(await repeated.stage(), isFalse);
    expect(actions, ['inspect', 'stage', 'inspect']);
  },
      skip: Platform.isWindows &&
          (Platform.environment['PROCESSOR_ARCHITEW6432'] ??
                      Platform.environment['PROCESSOR_ARCHITECTURE'])
                  ?.toLowerCase() ==
              'arm64');

  test('Wintun staging rejects other architectures and custom runtimes', () {
    Future<WindowsWintunResult> unexpectedCommand(String action, File dll) {
      throw StateError('Must reject the request before querying Windows.');
    }

    for (final (architecture, runtimeDirectory) in [
      ('arm64', null),
      ('x64', 'vendor'),
    ]) {
      final request = SetupRequest(
        root: root,
        platform: SetupPlatform.windows,
        mode: SetupMode.vpn,
        architecture: architecture,
        runtimeDirectory: runtimeDirectory,
      );
      expect(
        inspectWindowsWintun(request, run: unexpectedCommand),
        throwsA(isA<SetupException>()),
      );
    }
  });

  test('independent VPN downloads overlap and digest failure leaves no edits',
      () async {
    final pending = <Uri, Completer<Uint8List>>{};
    final plan = inspect(SetupMode.vpn, download: (uri, limit) {
      final bytes = Completer<Uint8List>();
      pending[uri] = bytes;
      return bytes.future;
    });
    final failure = expectLater(
      plan.apply(),
      throwsA(isA<SetupException>().having(
        (exception) => exception.message,
        'message',
        contains('SHA-256'),
      )),
    );
    expect(pending.keys.map((uri) => uri.pathSegments.last), [
      'Xray-windows-managed-64.zip',
      'tun2socks-windows-amd64.zip',
      'wintun-0.14.1.zip',
      'LICENSE',
    ]);
    for (final bytes in pending.values.toList().reversed) {
      bytes.complete(Uint8List.fromList([42]));
    }
    await failure;
    expect(projectFile('windows/CMakeLists.txt').readAsStringSync(), _cmake);
    expect(projectFile('windows/.gitignore').readAsStringSync(),
        'flutter/ephemeral/\n');
    expect(projectFile(_fragment).existsSync(), isFalse);
    expect(
        Directory.fromUri(root.uri.resolve('$_stage/')).existsSync(), isFalse);
  });

  test('a supplied VPN runtime is staged and repeatable without downloads',
      () async {
    write('vendor/xray.exe', _pe());
    write('vendor/tun2socks.exe', _pe());
    write('vendor/wintun.dll', _pe(dll: true));
    write('vendor/geosite.dat', [1, 2, 3]);
    await inspect(SetupMode.vpn, source: 'vendor').apply();

    expect(projectFile('$_stage/geosite.dat').readAsBytesSync(), [1, 2, 3]);
    expect(projectFile('vendor/xray.exe').readAsBytesSync(), _pe());
    final fragment = projectFile(_fragment).readAsStringSync();
    expect(
        fragment,
        contains(
            r'DESTINATION "${CMAKE_INSTALL_PREFIX}/xray" COMPONENT Runtime'));
    expect(fragment, contains(r'${CMAKE_CURRENT_LIST_DIR}'));
    expect(fragment, contains('tun2socks.exe'));
    expect(fragment, contains('FLUTTER_TARGET_PLATFORM'));
    final repeat = inspect(SetupMode.vpn);
    expect(repeat.pendingActions, isEmpty);
    expect(repeat.changedPaths, isEmpty);
    expect(calls, 0);
  });

  test('proxy setup can reuse a local Core without VPN files', () async {
    write('windows/xray/xray.exe', _pe());
    await inspect(SetupMode.proxy).apply();
    expect(projectFile('$_stage/xray.exe').existsSync(), isTrue);
    expect(projectFile('$_stage/wintun.dll').existsSync(), isFalse);
    expect(
        projectFile(_fragment).readAsStringSync(), isNot(contains('wintun')));
    expect(inspect(SetupMode.proxy).changedPaths, isEmpty);
    expect(
      () => inspect(SetupMode.vpn),
      throwsA(isA<SetupException>().having(
        (exception) => exception.message,
        'message',
        contains('tun2socks.exe'),
      )),
    );
    expect(calls, 0);
  });

  test('does not replace a different staged custom Core', () async {
    write('vendor/xray.exe', _pe());
    await inspect(SetupMode.proxy, source: 'vendor').apply();
    final replacement = _pe()..[13] = 9;
    write('other/xray.exe', replacement);
    expect(
      () => inspect(SetupMode.proxy, source: 'other'),
      throwsA(isA<SetupException>()),
    );
    expect(projectFile('$_stage/xray.exe').readAsBytesSync(), _pe());
    expect(projectFile('other/xray.exe').readAsBytesSync(), replacement);
  });

  test('preserves a preexisting custom runtime marker', () async {
    write('$_stage/xray.exe', _pe());
    write('$_stage/.custom-runtime', 'managed by this app'.codeUnits);
    await inspect(SetupMode.proxy).apply();
    expect(projectFile('$_stage/.custom-runtime').readAsStringSync(),
        'managed by this app');
    expect(calls, 0);
  });

  test('reports invalid architecture before staging files', () {
    write('vendor/xray.exe', _pe());
    expect(
      () => inspect(SetupMode.proxy, source: 'vendor', arch: 'arm64'),
      throwsA(isA<SetupException>().having(
        (exception) => exception.message,
        'message',
        contains('arm64 PE'),
      )),
    );
    expect(projectFile(_fragment).existsSync(), isFalse);
  });

  test('preserves existing user runtime integration', () {
    const custom = _cmake +
        r'install(DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}/xray" DESTINATION ".")' +
        '\n';
    write('windows/CMakeLists.txt', custom.codeUnits);
    expect(() => inspect(SetupMode.proxy), throwsA(isA<SetupException>()));
    expect(projectFile('windows/CMakeLists.txt').readAsStringSync(), custom);
    expect(projectFile(_fragment).existsSync(), isFalse);
  });

  test('reports a modified managed file without overwriting it', () {
    write('$_stage/xray.exe', _pe());
    expect(
      () => inspect(SetupMode.proxy),
      throwsA(isA<SetupException>().having(
        (exception) => exception.message,
        'message',
        contains('differs from the pinned runtime'),
      )),
    );
    expect(projectFile('$_stage/xray.exe').readAsBytesSync(), _pe());
    expect(calls, 0);
  });
}

Uint8List _pe({bool dll = false}) {
  final bytes = Uint8List(96);
  bytes[0] = 0x4d;
  bytes[1] = 0x5a;
  final data = ByteData.sublistView(bytes);
  data.setUint32(0x3c, 64, Endian.little);
  data.setUint32(64, 0x4550, Endian.little);
  data.setUint16(68, 0x8664, Endian.little);
  if (dll) data.setUint16(86, 0x2000, Endian.little);
  return bytes;
}
