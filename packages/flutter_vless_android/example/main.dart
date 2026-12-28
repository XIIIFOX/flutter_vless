import 'package:flutter/widgets.dart';
import 'package:flutter_vless_android/flutter_vless_android.dart';

/// Check support in a Flutter host with the Android plugin registered.
Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final capabilities = await FlutterVlessAndroid().getCapabilities();
  final state = capabilities.requestAddQuickTile ? 'available' : 'unavailable';
  runApp(
    Center(
      child: Text(
        'Quick Settings tile dialog is $state',
        textDirection: TextDirection.ltr,
      ),
    ),
  );
}
