import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_vless/flutter_vless.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const channel = MethodChannel('flutter_vless');
  const config = '{"outbounds":[{"protocol":"freedom"}]}';
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  late VlessPlatform previous;
  late FlutterVless api;
  late List<MethodCall> calls;
  Object? endpoint;
  Object? modes;

  setUp(() {
    previous = VlessPlatform.instance;
    VlessPlatform.instance = VlessMethodChannelAdapter();
    api = FlutterVless(onStatusChanged: (_) {});
    calls = [];
    modes = ['vpn', 'localProxy', 'systemProxy'];
    endpoint = null;
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      return switch (call.method) {
        'getCapabilities' => {'supportedModes': modes},
        'getLocalProxy' => endpoint,
        'startVless' => {
          'preparationReport': {
            'version': 1,
            'scope': 'host',
            'coreCheck': 'passed',
            'changes': <String>[],
          },
        },
        _ => null,
      };
    });
  });
  tearDown(() {
    messenger.setMockMethodCallHandler(channel, null);
    VlessPlatform.instance = previous;
  });

  test(
    'modes come from the backend, ignoring duplicates and unknown values',
    () async {
      modes = ['localProxy', null, 1, 'future', 'vpn', 'vpn'];
      final capabilities = await api.getCapabilities();
      expect(capabilities.supportedModes, [
        VlessMode.vpn,
        VlessMode.localProxy,
      ]);
      expect(() => capabilities.supportedModes.clear(), throwsUnsupportedError);
      expect(VlessCapabilities.fromMap({}).supportedModes, isEmpty);
    },
  );

  test(
    'default and deprecated proxyOnly preserve the old channel contract',
    () async {
      await api.startVless(remark: 'default', config: config);
      await api.startVlessWithReport(
        remark: 'legacy',
        config: config,
        // ignore: deprecated_member_use_from_same_package
        proxyOnly: true,
      );
      expect(calls.map((call) => call.method), ['startVless', 'startVless']);
      expect(calls.first.arguments['proxy_only'], isFalse);
      expect(calls.last.arguments['proxy_only'], isTrue);
      for (final call in calls) {
        expect(call.arguments, isNot(contains('mode')));
      }
    },
  );

  for (final mode in VlessMode.values) {
    test(
      'both start paths forward ${mode.name} and preserve the report',
      () async {
        await api.startVless(remark: 'first', config: config, mode: mode);
        final report = await api.startVlessWithReport(
          remark: 'second',
          config: config,
          mode: mode,
        );
        expect(report.coreCheck, VlessCoreCheck.passed);
        final starts = calls.where((call) => call.method == 'startVless');
        expect(starts, hasLength(2));
        for (final call in starts) {
          expect(call.arguments['mode'], mode.name);
          expect(call.arguments['proxy_only'], mode != VlessMode.vpn);
        }
      },
    );
  }

  test('missing or unsupported modes cannot start a different proxy', () async {
    modes = ['vpn', 'localProxy'];
    await expectLater(
      api.startVless(
        remark: 'mobile',
        config: config,
        mode: VlessMode.systemProxy,
      ),
      throwsUnsupportedError,
    );
    modes = null;
    await expectLater(
      api.startVlessWithReport(
        remark: 'old desktop',
        config: config,
        mode: VlessMode.localProxy,
      ),
      throwsUnsupportedError,
    );
    expect(calls.every((call) => call.method == 'getCapabilities'), isTrue);
    messenger.setMockMethodCallHandler(channel, null);
    expect((await api.getCapabilities()).supportedModes, isEmpty);
    expect(await api.getLocalProxy(), isNull);
  });

  test(
    'conflicting mode or VPN-only options are rejected before startup',
    () async {
      await expectLater(
        api.startVless(
          remark: 'mixed',
          config: config,
          mode: VlessMode.vpn,
          // ignore: deprecated_member_use_from_same_package
          proxyOnly: true,
        ),
        throwsArgumentError,
      );
      for (final mode in [VlessMode.localProxy, VlessMode.systemProxy]) {
        await expectLater(
          api.startVless(
            remark: 'route',
            config: config,
            mode: mode,
            vpnRouting: const VpnRoutingOptions(defaultOutboundTag: 'proxy'),
          ),
          throwsArgumentError,
        );
        await expectLater(
          api.startVless(
            remark: 'dns',
            config: config,
            mode: mode,
            androidDnsPolicy: AndroidDnsPolicy.proxy,
          ),
          throwsArgumentError,
        );
      }
      expect(calls, isEmpty);
    },
  );

  test('Stop cancels a proxy start waiting for supportedModes', () async {
    final pending = Completer<Object?>();
    messenger.setMockMethodCallHandler(channel, (call) async {
      calls.add(call);
      if (call.method == 'getCapabilities') return pending.future;
      return null;
    });
    final start = api.startVless(
      remark: 'old',
      config: config,
      mode: VlessMode.localProxy,
    );
    await api.stopVless();
    pending.complete({
      'supportedModes': ['localProxy'],
    });
    await expectLater(
      start,
      throwsA(
        isA<PlatformException>().having(
          (error) => error.code,
          'code',
          'VPN_START_CANCELLED',
        ),
      ),
    );
    expect(calls.map((call) => call.method), ['getCapabilities', 'stopVless']);
  });

  test(
    'the native endpoint is queried afresh and restricted to a local proxy',
    () async {
      expect(await api.getLocalProxy(), isNull);
      for (final protocol in ['socks', 'http']) {
        endpoint = {'host': '::1', 'port': 17890, 'protocol': protocol};
        final proxy = await api.getLocalProxy();
        expect(proxy?.host, '::1');
        expect(proxy?.port, 17890);
        expect(proxy?.protocol, protocol);
      }
      await api.stopVless();
      for (final bad in [
        null,
        1,
        {},
        {'host': 'elsewhere', 'protocol': 'http', 'port': 80},
        {'host': 'localhost', 'port': 80, 'protocol': 'api'},
        for (final port in [0, -1, 65536, '80'])
          {'host': '127.0.0.1', 'protocol': 'socks', 'port': port},
      ]) {
        endpoint = bad;
        expect(await api.getLocalProxy(), isNull);
      }
    },
  );
}
