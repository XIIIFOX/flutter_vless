import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import '../test_driver/acceptance_web_probe.dart';
import '../test_driver/live_main.dart' show handleLiveAcceptanceRequest;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  final calls = <MethodCall>[];

  tearDown(() {
    messenger.setMockMethodCallHandler(acceptanceWebChannel, null);
    messenger.setMockMethodCallHandler(SystemChannels.platform_views, null);
    debugDefaultTargetPlatformOverride = null;
    calls.clear();
  });

  testWidgets('ordinary app without native opt-in exposes no QA control', (
    tester,
  ) async {
    messenger.setMockMethodCallHandler(acceptanceWebChannel, (call) async {
      calls.add(call);
      return false;
    });
    await tester.pumpWidget(
      const MaterialApp(
        home: AcceptanceWebOverlay(child: Text('ordinary example')),
      ),
    );
    await tester.pump();
    expect(find.text('ordinary example'), findsOneWidget);
    expect(find.text('Website QA'), findsNothing);
    expect(calls.map((c) => c.method), ['available']);
  });

  test(
    'snapshot request carries no URL, script, path or configuration',
    () async {
      messenger.setMockMethodCallHandler(acceptanceWebChannel, (call) async {
        calls.add(call);
        return {'schema': 1, 'pid': 123, 'backend': 'WKWebView.takeSnapshot'};
      });
      final result =
          jsonDecode(
                await handleLiveAcceptanceRequest(
                  'acceptance-own-view-snapshot',
                ),
              )
              as Map<String, Object?>;
      expect(result['pid'], 123);
      expect(calls.single.method, 'snapshot');
      expect(calls.single.arguments, isNull);
    },
  );

  test('unsupported diagnostic requests never reach native WebKit', () async {
    messenger.setMockMethodCallHandler(acceptanceWebChannel, (call) async {
      calls.add(call);
      throw StateError('must not be called');
    });
    expect(
      await handleLiveAcceptanceRequest('snapshot:https://example.invalid'),
      'acceptance-unsupported',
    );
    expect(
      await handleLiveAcceptanceRequest('navigate:2ip'),
      'acceptance-unsupported',
    );
    expect(
      await handleLiveAcceptanceRequest('openSafari:2ip'),
      'acceptance-unsupported',
    );
    expect(calls, isEmpty);
  });

  test('native snapshot admission error stays fail closed', () async {
    messenger.setMockMethodCallHandler(acceptanceWebChannel, (call) async {
      throw PlatformException(
        code: 'ACCEPTANCE_UNAVAILABLE',
        message: 'private canary',
      );
    });
    expect(await captureAcceptanceOwnView(), 'acceptance-error');
  });

  test(
    'owned-manager observer has no caller-selected provider or data',
    () async {
      messenger.setMockMethodCallHandler(acceptanceWebChannel, (call) async {
        calls.add(call);
        return {'schema': 1, 'owned_manager_count': 1};
      });
      final value =
          jsonDecode(
                await handleLiveAcceptanceRequest(
                  'acceptance-owned-manager-safety',
                ),
              )
              as Map;
      expect(value['owned_manager_count'], 1);
      expect(calls.single.method, 'ownedManagerSafety');
      expect(calls.single.arguments, isNull);
    },
  );

  test(
    'owned-manager observer rejects failed admission and arbitrary suffixes',
    () async {
      messenger.setMockMethodCallHandler(acceptanceWebChannel, (call) async {
        calls.add(call);
        throw PlatformException(
          code: 'ACCEPTANCE_UNAVAILABLE',
          message: 'private canary',
        );
      });
      expect(await captureAcceptanceOwnedManagerSafety(), 'acceptance-error');
      expect(
        await handleLiveAcceptanceRequest(
          'acceptance-owned-manager-safety:foreign-provider',
        ),
        'acceptance-unsupported',
      );
      expect(calls.length, 1);
    },
  );

  testWidgets('owned-manager observer stops awaiting a missing native answer', (
    tester,
  ) async {
    messenger.setMockMethodCallHandler(
      acceptanceWebChannel,
      (_) => Completer<Object?>().future,
    );
    final pending = captureAcceptanceOwnedManagerSafety();
    await tester.pump(const Duration(seconds: 4));
    expect(await pending, 'acceptance-error');
  });

  testWidgets('Browser buttons pass only the two fixed target enums', (
    tester,
  ) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    messenger.setMockMethodCallHandler(
      SystemChannels.platform_views,
      (_) async => null,
    );
    messenger.setMockMethodCallHandler(acceptanceWebChannel, (call) async {
      calls.add(call);
      return true;
    });
    await tester.pumpWidget(const MaterialApp(home: AcceptanceWebProbePage()));
    await tester.pump();
    await tester.tap(find.text('Open 2ip in browser'));
    await tester.pump();
    await tester.tap(find.text('Open tfox in browser'));
    await tester.pump();
    final browserCalls = calls
        .where((call) => call.method == 'openSafari')
        .toList();
    expect(browserCalls.map((call) => call.arguments), ['2ip', 'tfox']);
    expect(calls.any((call) => call.method == 'navigate'), isFalse);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    debugDefaultTargetPlatformOverride = null;
  });

  testWidgets('plain IPv4 fallback is a fixed embedded-view action only', (
    tester,
  ) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    messenger.setMockMethodCallHandler(
      SystemChannels.platform_views,
      (_) async => null,
    );
    messenger.setMockMethodCallHandler(acceptanceWebChannel, (call) async {
      calls.add(call);
      return true;
    });
    await tester.pumpWidget(const MaterialApp(home: AcceptanceWebProbePage()));
    await tester.pump();
    await tester.tap(find.text('Open ipify'));
    await tester.pump();
    final navigation = calls.where((call) => call.method == 'navigate').single;
    expect(navigation.arguments, 'ipify');
    expect(calls.any((call) => call.method == 'openSafari'), isFalse);
    expect(find.text('Open ipify in browser'), findsNothing);
    expect(find.text('Opened ipify'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump();
    debugDefaultTargetPlatformOverride = null;
  });
}
