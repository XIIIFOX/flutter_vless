import 'package:flutter/widgets.dart';
import 'package:flutter_vless_windows/flutter_vless_windows.dart';

/// Check support in a Flutter host with the Windows plugin registered.
Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  final capabilities = await FlutterVlessWindows().getCapabilities();
  final state = capabilities.balancerSelections ? 'available' : 'unavailable';
  runApp(
    Center(
      child: Text(
        'Balancer selection reporting is $state',
        textDirection: TextDirection.ltr,
      ),
    ),
  );
}
