import 'package:flutter/widgets.dart';
import 'package:flutter_vless_macos/flutter_vless_macos.dart';

/// Check support in a Flutter host with the macOS plugin registered.
Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final capabilities = await FlutterVlessMacos().getCapabilities();
  final state = capabilities.controlCenterExtensionConfigured
      ? 'available'
      : 'unavailable';
  runApp(
    Center(
      child: Text(
        'Control Center extension is $state',
        textDirection: TextDirection.ltr,
      ),
    ),
  );
}
