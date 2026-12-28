import 'package:material_ui/material_ui.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_vless/flutter_vless.dart';
import 'package:flutter_vless_example/options.dart';

void main() {
  const forget = 'Forget quick-access profile';
  Widget page(VlessCapabilities capabilities, Future<void> Function() clear) =>
      MaterialApp(
        home: PluginOptionsPage(
          initial: const VlessOptions(),
          capabilities: capabilities,
          onClearProfile: clear,
          onAddTile: () async => QuickTileAddResult.unsupported,
          onApply: (_) async {},
        ),
      );

  testWidgets('hide quick actions without native support', (tester) async {
    await tester.pumpWidget(page(const VlessCapabilities(), () async {}));
    await tester.scrollUntilVisible(find.text('Reconnect Options'), 250,
        scrollable: find.byType(Scrollable).first);
    expect(find.text(forget), findsNothing);
    expect(find.text('Add Android Quick Tile'), findsNothing);
  });

  for (final failure in [
    MissingPluginException('clearQuickAccessProfile'),
    UnsupportedError('quick-access unavailable'),
  ]) {
    testWidgets('no false success or raw ${failure.runtimeType} on a legacy Mac',
        (tester) async {
      await tester.pumpWidget(page(
          const VlessCapabilities(
              optionsVersion: 1,
              quickAccessSurfaces: [QuickAccessSurface.menuBar]),
          () async => throw failure));
      await tester.scrollUntilVisible(find.text(forget), 250,
          scrollable: find.byType(Scrollable).first);
      await tester.pumpAndSettle();
      await tester.tap(find.text(forget));
      await tester.pumpAndSettle();
      expect(find.textContaining('Update or rebuild'), findsOneWidget);
      expect(find.textContaining('clearQuickAccessProfile'), findsNothing);
      expect(find.textContaining('permission cleared'), findsNothing);
      expect(tester.takeException(), isNull);
    });
  }

  const caps = VlessCapabilities(
      optionsVersion: 1,
      quickAccessSurfaces: [QuickAccessSurface.quickTile],
      requestAddQuickTile: true,
      alwaysOn: true);
  testWidgets(
      'example exposes all five blocks, native actions and validated apply',
      (tester) async {
    VlessOptions? applied;
    int additions = 0, clears = 0;
    await tester.pumpWidget(MaterialApp(
        home: PluginOptionsPage(
            initial: const VlessOptions(),
            capabilities: caps,
            onApply: (v) async {
              applied = v;
            },
            onAddTile: () async {
              additions++;
              return QuickTileAddResult.added;
            },
            onClearProfile: () async {
              clears++;
            })));
    expect(find.text('Notification Options'), findsOneWidget);
    Future<void> reach(String text) async {
      await tester.scrollUntilVisible(find.text(text), 300,
          scrollable: find.byType(Scrollable).first);
      await tester.pumpAndSettle();
    }

    await reach('Quick Access Options');
    await reach('Enable system control');
    await tester.tap(find.text('Enable system control'));
    await tester.pump();
    await reach('Add Android Quick Tile');
    await tester.tap(find.text('Add Android Quick Tile'));
    await tester.pumpAndSettle();
    expect(additions, 1);
    await reach('Forget quick-access profile');
    await tester.tap(find.text('Forget quick-access profile'));
    await tester.pumpAndSettle();
    expect(clears, 1);
    await reach('Reconnect Options');
    expect(find.text('Auto Reconnect'), findsOneWidget);
    await reach('Protection Options');
    expect(find.text('Kill Switch'), findsOneWidget);
    await reach('Diagnostics Options');
    expect(find.text('Record balancer selections'), findsNothing);
    await reach('Apply options');
    await tester.tap(find.text('Apply options'));
    await tester.pumpAndSettle();
    expect(applied?.quickAccess.enabled, isTrue);
    expect(applied?.protection.killSwitch, KillSwitchPolicy.required);
    expect(applied?.reconnect.enabled, isTrue);
    expect(applied?.diagnostics.enabled, isTrue);
  });
  testWidgets(
    'supported diagnostics recording is off until explicitly enabled',
    (tester) async {
      VlessOptions? applied;
      await tester.pumpWidget(
        MaterialApp(
          home: PluginOptionsPage(
            initial: const VlessOptions(),
            capabilities: const VlessCapabilities(
              optionsVersion: 1,
              balancerSelections: true,
            ),
            onApply: (value) async {
              applied = value;
            },
            onAddTile: () async => QuickTileAddResult.unsupported,
            onClearProfile: () async {},
          ),
        ),
      );

      final label = find.text('Record balancer selections');
      final toggle = find.widgetWithText(
        SwitchListTile,
        'Record balancer selections',
      );
      await tester.scrollUntilVisible(
        label,
        300,
        scrollable: find.byType(Scrollable).first,
      );
      expect(tester.widget<SwitchListTile>(toggle).value, isFalse);
      await tester.tap(label);
      await tester.pump();
      expect(tester.widget<SwitchListTile>(toggle).value, isTrue);
      await tester.tap(find.text('Apply options'));
      await tester.pumpAndSettle();
      expect(applied?.diagnostics.recordBalancerSelections, isTrue);
    },
  );
  testWidgets('example refuses invalid bounds without applying or dismissing',
      (tester) async {
    int applications = 0;
    await tester.pumpWidget(MaterialApp(
        home: PluginOptionsPage(
            initial: const VlessOptions(),
            capabilities: caps,
            onApply: (_) async {
              applications++;
            },
            onAddTile: () async => QuickTileAddResult.unsupported,
            onClearProfile: () async {})));
    final input = find.widgetWithText(TextField, 'Diagnostics lines (1–300)');
    await tester.scrollUntilVisible(input, 400,
        scrollable: find.byType(Scrollable).first);
    await tester.enterText(input, '0');
    tester.testTextInput.hide();
    await tester.scrollUntilVisible(find.text('Apply options'), 300,
        scrollable: find.byType(Scrollable).first);
    await tester.tap(find.text('Apply options'));
    await tester.pumpAndSettle();
    expect(applications, 0);
    expect(find.text('Plugin options'), findsOneWidget);
    expect(find.textContaining('Diagnostics limits'), findsOneWidget);
  });
  testWidgets(
      'a restored unavailable control can be disabled without a dropdown failure',
      (tester) async {
    VlessOptions? applied;
    await tester.pumpWidget(MaterialApp(
        home: PluginOptionsPage(
            initial: const VlessOptions(
                quickAccess: QuickAccessOptions(
                    enabled: true, surface: QuickAccessSurface.controlCenter)),
            capabilities: const VlessCapabilities(optionsVersion: 1),
            onApply: (value) async {
              applied = value;
            },
            onAddTile: () async => QuickTileAddResult.unsupported,
            onClearProfile: () async {})));
    await tester.scrollUntilVisible(find.text('Enable system control'), 300,
        scrollable: find.byType(Scrollable).first);
    await tester.tap(find.text('Enable system control'));
    await tester.pump();
    await tester.tap(find.text('Apply options'));
    await tester.pumpAndSettle();
    expect(applied?.quickAccess.enabled, isFalse);
    expect(tester.takeException(), isNull);
  });
}
