import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_vless/flutter_vless.dart';

import 'main.dart' as example;

final macCpuStatusCard = GlobalKey();
final macCpuAnimationMode = Platform.environment['FV_CPU_ANIMATION']!;
int macCpuAnimationTicks = 0;

void _report(String message) {
  final file = Platform.environment['FV_CPU_FRAMES'];
  if (file == null) {
    print(message);
  } else {
    File(file).writeAsStringSync('$message\n', mode: FileMode.append);
  }
}

class _ConnectedBackend extends VlessPlatform {
  late final void Function(VlessStatus) _onStatus;

  @override
  Future<void> initializeVless({
    required void Function(VlessStatus status) onStatusChanged,
    required String notificationIconResourceType,
    required String notificationIconResourceName,
    required String providerBundleIdentifier,
    required String groupIdentifier,
    String? keychainAccessGroup,
    VlessOptions? options,
  }) async {
    _onStatus = onStatusChanged;
  }

  @override
  Future<String> getCoreVersion() async => '26.11.9';

  void reportConnected(int seconds) {
    _onStatus(VlessStatus(state: 'CONNECTED', duration: seconds));
  }
}

Future<void> main() async {
  _report('FV_MAC_UI_MAIN=$macCpuAnimationMode');
  final binding = WidgetsFlutterBinding.ensureInitialized();
  final backend = _ConnectedBackend();
  VlessPlatform.instance = backend;
  var frames = 0;
  binding.addTimingsCallback((batch) => frames += batch.length);
  await example.runExample();
  await binding.endOfFrame;
  backend.reportConnected(0);
  await binding.endOfFrame;
  final cardContext = macCpuStatusCard.currentContext!;
  await Scrollable.ensureVisible(cardContext, alignment: 0.65);
  await binding.endOfFrame;
  _report('FV_MAC_UI_READY=$macCpuAnimationMode');
  Timer.periodic(const Duration(seconds: 1), (timer) {
    backend.reportConnected(timer.tick);
    if (timer.tick % 5 == 0) {
      final ticks = Platform.isWindows ? ',$macCpuAnimationTicks' : '';
      _report(
        'FV_MAC_UI_FRAMES=${timer.tick},$frames,${binding.lifecycleState?.name}$ticks',
      );
    }
  });
}
