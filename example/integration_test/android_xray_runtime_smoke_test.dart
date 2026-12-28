import 'dart:async';
import 'dart:convert';
import 'dart:io' show Platform, Socket, SocketException;

import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_vless/flutter_vless.dart';
import 'package:integration_test/integration_test.dart';
import 'package:flutter_vless_example/options_storage.dart';
import 'package:shared_preferences/shared_preferences.dart';

Future<Socket> _connectToProxy(VlessLocalProxy proxy) async {
  // The proxy process can still be binding its socket at the first event.
  final elapsed = Stopwatch()..start();
  while (true) {
    try {
      return await Socket.connect(
        proxy.host,
        proxy.port,
        timeout: const Duration(seconds: 2),
      );
    } on SocketException {
      if (elapsed.elapsed >= const Duration(seconds: 2)) rethrow;
      await Future<void>.delayed(const Duration(milliseconds: 50));
    }
  }
}

void main() {
  // ignore: avoid_print
  print('ANDROID_XRAY_SMOKE_TEST_ENTRY');
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('Android Xray runtime reports v26.12.22', (tester) async {
    if (!Platform.isAndroid) {
      return;
    }

    final vless = FlutterVless(onStatusChanged: (_) {});
    await vless.initializeVless();

    final version = await vless.getCoreVersion();
    // ignore: avoid_print
    print('ANDROID_XRAY_CORE_VERSION=$version');

    expect(version, startsWith('Xray 26.12.22 '));
    expect(version.toLowerCase(), isNot(contains('not found')));
    expect(version.toLowerCase(), isNot(startsWith('error:')));
  });

  testWidgets('Example options survive a native preferences reload',
      (tester) async {
    if (!Platform.isAndroid) return;
    final original = await ExampleOptionsStorage.load();
    const saved = VlessOptions(
        quickAccess:
            QuickAccessOptions(enabled: true, label: 'Storage fixture'),
        notification: NotificationOptions(
            buttonLabel: 'Open app', action: VlessNotificationAction.openApp),
        reconnect: ReconnectOptions(maxAttempts: 3),
        protection: ProtectionOptions(onDemand: OnDemandMode.disabled),
        diagnostics: DiagnosticsOptions(maxBytes: 4096, maxLines: 7));
    try {
      await ExampleOptionsStorage.save(saved);
      await (await SharedPreferences.getInstance()).reload();
      expect((await ExampleOptionsStorage.load()).toMap(), saved.toMap());
    } finally {
      await ExampleOptionsStorage.save(original);
    }
  });

  testWidgets('Android Xray starts with packaged geo assets', (tester) async {
    if (!Platform.isAndroid) {
      return;
    }

    final connected = Completer<void>();
    final vless = FlutterVless(
      onStatusChanged: (status) {
        if (status.connectionState == VlessConnectionState.connected &&
            !connected.isCompleted) {
          connected.complete();
        }
      },
    );
    await vless.initializeVless();

    final config = jsonEncode({
      'log': {'loglevel': 'warning'},
      'routing': {
        'domainStrategy': 'IPIfNonMatch',
        'rules': [
          {
            'type': 'field',
            'domain': ['geosite:category-ads-all'],
            'outboundTag': 'blocked',
          },
          {
            'type': 'field',
            'ip': ['geoip:private'],
            'outboundTag': 'direct',
          },
        ],
      },
      'outbounds': [
        {
          'protocol': 'freedom',
          'tag': 'direct',
          'settings': {},
        },
        {
          'protocol': 'blackhole',
          'tag': 'blocked',
          'settings': {},
        },
      ],
    });

    try {
      await vless.startVless(
        remark: 'Android geo asset smoke',
        config: config,
        mode: VlessMode.localProxy,
      );

      await connected.future.timeout(const Duration(seconds: 8));
      expect((await vless.getCapabilities()).supportedModes,
          [VlessMode.vpn, VlessMode.localProxy]);
      final proxy = await vless.getLocalProxy();
      expect(proxy?.host, '127.0.0.1');
      expect(proxy?.protocol, 'socks');
      expect(proxy?.port, inInclusiveRange(1, 65535));
      final socket = await _connectToProxy(proxy!);
      try {
        // Ask the generated SOCKS5 listener to negotiate without authentication.
        socket.add([5, 1, 0]);
        await socket.flush();
        final response = await socket
            .expand<int>((bytes) => bytes)
            .take(2)
            .toList()
            .timeout(const Duration(seconds: 2));
        expect(response, [5, 0]);
      } finally {
        socket.destroy();
      }
    } finally {
      await vless.stopVless();
    }
    expect(await vless.getLocalProxy(), isNull);
  });
}
