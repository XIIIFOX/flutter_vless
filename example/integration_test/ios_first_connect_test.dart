import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_vless_example/main.dart' show MyApp;
import 'package:integration_test/integration_test.dart';

/// Exercise the real app, status stream and published Core on an isolated iOS
/// simulator. Proxy only. The simulator cannot certify Packet Tunnel consent.
void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();
  const enabled = bool.fromEnvironment('IOS_SIMULATOR_FIRST_CONNECT');
  testWidgets('one tap starts a live local proxy on first and second launch', (
    tester,
  ) async {
    expect(
      Directory.systemTemp.path.contains('/CoreSimulator/Devices/'),
      isTrue,
      reason: 'Only run this on a dedicated iOS simulator',
    );
    final loopback = InternetAddress.loopbackIPv4;
    final portReservation = await ServerSocket.bind(loopback, 0);
    final port = portReservation.port;
    await portReservation.close();
    final server = await HttpServer.bind(loopback, 0);
    server.listen((request) {
      request.response.write('first-connect-${request.uri.path}');
      unawaited(request.response.close());
    });
    addTearDown(() => server.close(force: true));

    Future<void> waitFor(String label) async {
      final elapsed = Stopwatch()..start();
      while (find.text(label).evaluate().isEmpty &&
          elapsed.elapsed < const Duration(seconds: 15)) {
        await tester.pump(const Duration(milliseconds: 50));
      }
      expect(find.text(label), findsOneWidget);
    }

    await tester.pumpWidget(const MyApp());
    await tester.enterText(
      find.byType(EditableText).first,
      jsonEncode({
        'inbounds': [
          {
            'tag': 'http',
            'listen': loopback.address,
            'port': port,
            'protocol': 'http',
            'settings': <String, dynamic>{},
          },
        ],
        'outbounds': [
          {'protocol': 'freedom'},
        ],
      }),
    );
    FocusManager.instance.primaryFocus?.unfocus();
    await tester.pumpAndSettle();
    // With no NE service the same app must refuse VPN, remain idle and
    // never silently downgrade to proxy. Start proxy explicitly afterwards.
    await tester.tap(find.text('Connect'));
    await waitFor('Permission denied');
    await waitFor('Connect');
    expect(find.text('DISCONNECTED'), findsOneWidget);
    await expectLater(
      Socket.connect(loopback, port, timeout: const Duration(seconds: 1)),
      throwsA(isA<SocketException>()),
    );
    final mode = find.text('VPN Mode');
    await Scrollable.ensureVisible(tester.element(mode), alignment: 0.35);
    await tester.pumpAndSettle();
    await tester.tap(mode);
    await tester.pumpAndSettle();
    expect(find.text('System Proxy'), findsNothing);
    await tester.tap(find.text('Local Proxy'));
    await tester.pumpAndSettle();
    for (var attempt = 1; attempt <= 2; attempt++) {
      final elapsed = Stopwatch()..start();
      await tester.tap(find.text('Connect'));
      await waitFor('CONNECTED');
      final connected = elapsed.elapsedMilliseconds;
      await waitFor('HTTP  127.0.0.1:$port');
      final client = HttpClient()..findProxy = (_) => 'PROXY 127.0.0.1:$port';
      try {
        final request = await client
            .getUrl(Uri.http('127.0.0.1:${server.port}', '/$attempt'))
            .timeout(const Duration(seconds: 3));
        final response = await request.close().timeout(
          const Duration(seconds: 3),
        );
        final body = await response
            .transform(utf8.decoder)
            .join()
            .timeout(const Duration(seconds: 3));
        expect(body, 'first-connect-/$attempt');
        debugPrint(
          'IOS_PROXY attempt=$attempt connectedMs=$connected '
          'responseMs=${elapsed.elapsedMilliseconds}',
        );
      } finally {
        client.close(force: true);
        await tester.tap(find.text('Disconnect'));
        await waitFor('DISCONNECTED');
        expect(find.text('HTTP  127.0.0.1:$port'), findsNothing);
        await waitFor('Connect');
      }
    }
  }, skip: !enabled || !Platform.isIOS);
}
