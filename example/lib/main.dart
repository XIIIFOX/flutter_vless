import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:material_ui/material_ui.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_vless/flutter_vless.dart';
import 'package:flutter_vless_example/routing.dart';
import 'package:url_launcher/url_launcher.dart';
import 'options.dart';
import 'options_storage.dart';
import 'profile_import.dart';
import 'preparation_report.dart';
import 'vpn_routing.dart';

const _pubDevUrl = 'https://pub.dev/packages/flutter_vless';
const _pubDevMask = '''⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⣀⡈⢯⡉⠓⠦⣄⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠻⣉⠹⠷⠀⠀⠀⠙⢷⡀⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⣠⠞⠀⠀⠀⠀⠀⠀⠀⢿⡇⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⡇⠀⠀⠀⠀⠀⠀⠀⠀⢈⡇⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⡇⠀⠹⠝⠀⠀⠀⠀⠀⣼⠃⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⣠⠞⠀⣀⣠⣤⣤⠄⠀⠀⢠⡏⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠚⠢⠼⠿⠟⢛⣾⠃⠀⠀⠀⢸⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⢀⡴⣻⠃⠀⠀⠀⠀⢸⡉⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⣰⢻⡷⠁⠀⠀⠀⠀⠀⢸⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⢰⢽⡟⠁⠀⠀⠀⠀⠀⠀⠀⣇⠀⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⢾⣿⠀⠀⠀⠀⠀⠀⠀⠀⠀⣸⡆⠀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⢸⣿⡄⠀⠀⠀⠀⠀⠀⠀⠀⠀⣿⡀⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠘⢧⣳⡀⠀⠀⠀⠀⠀⠀⠀⠀⠘⣷⠀⠀⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠈⣷⣱⡀⠀⠀⠀⠀⣸⠀⠀⠀⠈⢻⣦⠀⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⢸⣷⡙⣆⠀⠀⣾⠃⠀⠀⠀⠀⠈⢽⡆⠀⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⠸⡇⢷⡏⠃⢠⠇⠀⠀⣀⠄⠀⠀⠀⣿⡖⠀⠀⠀
⠀⠀⠀⠀⠀⠀⠀⢀⡇⢨⠇⠀⡼⢀⠔⠊⠀⠀⠀⠀⠀⠘⣯⣄⢀⠀
⠀⠀⠀⠀⠀⠀⠀⢰⡇⣼⡀⣰⣷⠁⠀⠀⠀⠀⠀⠀⠀⠀⣇⢻⣧⡄
⠀⠀⠀⠀⣀⣮⣿⣿⣿⣯⡭⢉⠟⠛⠳⢤⣄⣀⣀⣀⣀⡴⢠⠨⢻⣿
⠀⠀⢀⣾⣿⣿⣿⣿⢏⠓⠁⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢀⢨⣿
⠀⣰⣿⣿⣿⣿⣿⣿⡱⠌⠁⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢀⢭⣾⠏
⣰⡿⠟⠋⠛⢿⣿⣿⣊⠡⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⢀⣠⣼⡿⠋⠀
⠋⠁⠀⠀⠀⠀⠈⠑⠿⢶⣄⣀⣀⣀⣀⣀⣄⣤⡶⠿⠟⠋⠁⠀⠀⠀''';

Future<void> main() => runExample();

Future<void> runExample({
  ProfileImporter profileImporter = importClipboardProfile,
  String title = 'Flutter Vless — Example',
}) async {
  WidgetsFlutterBinding.ensureInitialized();
  final options = await ExampleOptionsStorage.load();
  runApp(MyApp(options: options, profileImporter: profileImporter, title: title));
}

class MyApp extends StatelessWidget {
  const MyApp({
    super.key,
    this.options = const VlessOptions(),
    this.profileImporter = importClipboardProfile,
    this.title = 'Flutter Vless — Example',
  });
  final VlessOptions options;
  final ProfileImporter profileImporter;
  final String title;

  @override
  Widget build(BuildContext context) {
    final base = ThemeData.dark();
    return MaterialApp(
      debugShowCheckedModeBanner: false,
      title: 'Flutter VLESS',
      theme: base.copyWith(
        colorScheme: base.colorScheme.copyWith(
          primary: Colors.orangeAccent,
          secondary: Colors.orangeAccent.shade200,
        ),
        inputDecorationTheme: const InputDecorationTheme(
          border: OutlineInputBorder(),
        ),
      ),
      home: HomePage(
        options: options,
        profileImporter: profileImporter,
        title: title,
      ),
    );
  }
}

class HomePage extends StatefulWidget {
  const HomePage({
    super.key,
    this.options = const VlessOptions(),
    this.profileImporter = importClipboardProfile,
    this.title = 'Flutter Vless — Example',
  });
  final VlessOptions options;
  final ProfileImporter profileImporter;
  final String title;

  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> {
  final ValueNotifier<VlessStatus> vlessStatus =
      ValueNotifier<VlessStatus>(VlessStatus());
  final ValueNotifier<int> _balancerSession = ValueNotifier(0);

  late VlessOptions pluginOptions = widget.options;
  int preparationRequest = 0;
  int _importRequest = 0;
  int? _importedBalancerNodes;
  bool _hasConnected = false;
  int? pendingConnectionRequest;
  Future<void>? _initialization;
  late String reportEditorText;
  late FlutterVless flutterVless = FlutterVless(
    options: pluginOptions,
    onStatusChanged: _onStatusChanged,
  );

  final TextEditingController config = TextEditingController(text: '{}');
  final TextEditingController certificateDirectory = TextEditingController();
  VlessMode mode = VlessMode.vpn;
  Future<VlessLocalProxy?>? _localProxy;
  VpnRoutingOptions? vpnRouting;
  List<String> bypassSubnets = [];
  List<String> blockedApps = [];

  /// Domains routed directly, bypassing the VPN.
  /// Use https://tfox.dev/ip/ to check the IP address of the direct connection.
  List<String> blockedDomains = ['tfox.dev'];
  String? coreVersion;
  String remark = 'Example Remark';

  @override
  void initState() {
    super.initState();
    reportEditorText = config.text;
    config.addListener(_configurationEdited);
    certificateDirectory.addListener(_invalidatePreparation);

    unawaited(_loadVersion(flutterVless));
  }

  void _invalidatePreparation() {
    preparationRequest++;
  }

  bool get _isConnected =>
      vlessStatus.value.connectionState == VlessConnectionState.connected;

  void _onStatusChanged(VlessStatus status) {
    if (!mounted) return;
    if (_isConnected &&
        status.connectionState != VlessConnectionState.connected) {
      _balancerSession.value++;
    }
    if (!_hasConnected &&
        status.connectionState == VlessConnectionState.connected) {
      _hasConnected = true;
      if (kDebugMode) {
        debugPrint(
          '$_pubDevMask\n\n'
          'Enjoying flutter_vless? Give it a like on pub.dev.\n'
          '$_pubDevUrl',
        );
      }
    }
    if (status.connectionState != VlessConnectionState.connected) {
      _localProxy = null;
    } else if (!_isConnected && mode != VlessMode.vpn) {
      // Read once per connection, independent of the traffic refresh interval.
      _localProxy = flutterVless.getLocalProxy();
    }
    vlessStatus.value = status;
  }

  Future<void> _openPubDev() async {
    bool opened;
    try {
      opened = await launchUrl(
        Uri.parse(_pubDevUrl),
        mode: LaunchMode.externalApplication,
      );
    } on PlatformException {
      opened = false;
    }
    if (opened || !mounted) return;
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(const SnackBar(content: Text('Could not open pub.dev.')));
  }

  void _configurationEdited() {
    if (reportEditorText == config.text) return;
    reportEditorText = config.text;
    _invalidatePreparation();
    if (_importedBalancerNodes != null) {
      setState(() => _importedBalancerNodes = null);
    }
  }

  Future<void> _initialize(FlutterVless plugin) => plugin.initializeVless(
        providerBundleIdentifier: 'dev.tfox.flutterXrayExample',
        groupIdentifier: 'group.dev.tfox.flutterXray',
      );

  // A cold tap joins the in-flight initialization. Only a subsequent explicit
  // action may retry a failed initialization. Version lookup never gates Start.
  Future<void> _ensureReady() async {
    final ready = _initialization ??= _initialize(flutterVless);
    try {
      await ready;
    } catch (_) {
      if (identical(ready, _initialization)) _initialization = null;
      rethrow;
    }
  }

  Future<void> _loadVersion(FlutterVless plugin) async {
    String version;
    try {
      await _ensureReady();
      version = await plugin.getCoreVersion();
    } on MissingPluginException {
      version = missingPluginMessage;
    } catch (_) {
      version = 'Unavailable';
    }
    if (mounted && identical(plugin, flutterVless)) {
      setState(() => coreVersion = version);
    }
  }

  Future<void> _showOptions() async {
    try {
      final capabilities = await flutterVless.getCapabilities();
      if (!mounted) return;
      await Navigator.of(context).push(MaterialPageRoute<void>(
          builder: (_) => PluginOptionsPage(
                initial: pluginOptions,
                capabilities: capabilities,
                onAddTile: () => flutterVless.requestAddQuickTile(),
                onClearProfile: () => flutterVless.clearQuickAccessProfile(),
                onApply: (options) async {
                  _invalidatePreparation();
                  final replacement = FlutterVless(
                      options: options,
                      onStatusChanged: _onStatusChanged);
                  final ready = _initialize(replacement);
                  await ready;
                  if (!mounted) return;
                  _initialization = ready;
                  flutterVless = replacement;
                  pluginOptions = options;
                  await ExampleOptionsStorage.save(options);
                },
              )));
    } on MissingPluginException {
      _showMissingPlugin();
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('Options unavailable.')));
      }
    }
  }

  @override
  void dispose() {
    config.removeListener(_configurationEdited);
    config.dispose();
    certificateDirectory.removeListener(_invalidatePreparation);
    certificateDirectory.dispose();
    vlessStatus.dispose();
    _balancerSession.dispose();
    super.dispose();
  }

  void _showMissingPlugin() {
    if (!mounted) return;
    ScaffoldMessenger.of(context)
        .showSnackBar(const SnackBar(content: Text(missingPluginMessage)));
  }

  String get _permissionDenied =>
      defaultTargetPlatform == TargetPlatform.windows
          ? 'VPN needs administrator access. Open flutter_vless_example_vpn.exe '
              'and approve the Windows prompt.'
          : 'Permission denied';

  Future<void> _requestPermission() async {
    final bool ok;
    try {
      await _ensureReady();
      if (!mounted) return;
      ok = await flutterVless.requestPermission();
    } on MissingPluginException {
      _showMissingPlugin();
      return;
    } catch (error) {
      if (error is! PlatformException &&
          error is! UnsupportedError &&
          error is! ArgumentError) {
        rethrow;
      }
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Unable to request VPN permission.')),
        );
      }
      return;
    }
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(
      content: Text(ok ? 'Permission granted' : _permissionDenied),
    ));
  }

  static const _modeLabels = {
    VlessMode.vpn: 'VPN Mode',
    VlessMode.localProxy: 'Local Proxy',
    VlessMode.systemProxy: 'System Proxy',
  };

  Future<void> _selectMode() async {
    final List<VlessMode> modes;
    try {
      modes = (await flutterVless.getCapabilities()).supportedModes;
    } on PlatformException {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Could not load connection modes.')),
        );
      }
      return;
    }
    if (!mounted || _canStop(vlessStatus.value)) return;
    if (modes.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Update the native plugin to select a mode.'),
        ),
      );
      return;
    }
    final selected = await showDialog<VlessMode>(
      context: context,
      builder: (context) => SimpleDialog(
        title: const Text('Connection mode'),
        children: [
          for (final option in modes)
            ListTile(
              title: Text(_modeLabels[option]!),
              subtitle: Text(switch (option) {
                VlessMode.vpn => 'Route device traffic through the VPN tunnel.',
                VlessMode.localProxy => 'Configure a client to use the local address.',
                VlessMode.systemProxy => 'Set the OS proxy for apps that use it.',
              }),
              trailing: option == mode ? const Icon(Icons.check) : null,
              onTap: () => Navigator.pop(context, option),
            ),
        ],
      ),
    );
    if (!mounted ||
        selected == null ||
        selected == mode ||
        _canStop(vlessStatus.value)) {
      return;
    }
    _invalidatePreparation();
    setState(() => mode = selected);
  }

  Future<void> _connect() async {
    if (pendingConnectionRequest != null) return;
    _invalidatePreparation();
    final request = preparationRequest;
    setState(() => pendingConnectionRequest = request);
    try {
      await _ensureReady();
      if (!mounted || request != preparationRequest) return;
      if (mode == VlessMode.vpn && !await flutterVless.requestPermission()) {
        if (!mounted || request != preparationRequest) return;
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text(_permissionDenied)),
        );
        return;
      }

      if (!mounted || request != preparationRequest) return;
      await flutterVless.startVless(
        remark: remark,
        config: config.text,
        mode: mode,
        vpnRouting: mode == VlessMode.vpn ? vpnRouting : null,
        bypassSubnets: mode == VlessMode.vpn ? bypassSubnets : null,
        blockedApps: mode == VlessMode.vpn ? blockedApps : null,
        certificateAssetsDirectory: certificateDirectory.text.isEmpty
            ? null
            : certificateDirectory.text,
      );
    } finally {
      if (mounted && pendingConnectionRequest == request) {
        setState(() => pendingConnectionRequest = null);
      }
    }
  }

  Future<void> _disconnect() async {
    _invalidatePreparation();
    final request = preparationRequest;
    // An older Start cannot clear this Stop while its native reply is pending.
    setState(() => pendingConnectionRequest = request);
    try {
      await flutterVless.stopVless();
    } finally {
      if (mounted && pendingConnectionRequest == request) {
        setState(() => pendingConnectionRequest = null);
      }
    }
  }

  Future<void> _measureDelay({bool isolatedProfile = false}) async {
    try {
      final connected = vlessStatus.value.state.toUpperCase() == 'CONNECTED';
      final delay = connected && !isolatedProfile
          ? await flutterVless.getConnectedServerDelay()
          : await flutterVless.getServerDelay(
              config: config.text,
              certificateAssetsDirectory: certificateDirectory.text.isEmpty
                  ? null
                  : certificateDirectory.text);
      if (!mounted) return;
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('$delay ms')));
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text(
            'Unable to measure delay. Check the profile and connection.',
          ),
        ),
      );
    }
  }

  Future<void> _showProviderDiagnostics() async {
    try {
      final controller = flutterVless;
      final showSelections =
          pluginOptions.diagnostics.enabled &&
          pluginOptions.diagnostics.recordBalancerSelections;

      Future<List<BalancerSelection>> readSelections() async {
        try {
          return await controller.getBalancerSelections();
        } on PlatformException {
          return const [];
        }
      }

      var selectionSession = _balancerSession.value;
      final pendingSelections = showSelections && _isConnected
          ? readSelections()
          : null;
      final snapshot = await controller.getProviderDebugSnapshot();
      var selections = await pendingSelections ?? const <BalancerSelection>[];
      if (!mounted || !identical(controller, flutterVless)) return;

      final content = snapshot.trim().isEmpty
          ? !pluginOptions.diagnostics.enabled
                ? 'Diagnostics are disabled in Plugin options.'
                : 'No provider diagnostics have been recorded yet.'
          : snapshot;
      var refreshingSelections = false;
      await showDialog<void>(
        context: context,
        builder: (dialogContext) => StatefulBuilder(
          builder: (dialogBodyContext, updateDialog) => AlertDialog(
            title: const Text('VPN diagnostics'),
            content: SizedBox(
              width: double.maxFinite,
              height: 420,
              child: Scrollbar(
                thumbVisibility: true,
                child: SingleChildScrollView(
                  padding: const EdgeInsets.only(right: 12),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      if (showSelections) ...[
                        const Text('Recent balancer selections'),
                        ValueListenableBuilder<int>(
                          valueListenable: _balancerSession,
                          builder: (_, session, child) => Text(
                            selectionSession != session || selections.isEmpty
                                ? 'No selections recorded in the active VPN session.'
                                : selections.reversed
                                      .map(
                                        (choice) =>
                                            '#${choice.sequence} · Group ${choice.group} · Node ${choice.node}',
                                      )
                                      .join('\n'),
                          ),
                        ),
                        const Divider(),
                      ],
                      SelectableText(
                        content,
                        style: const TextStyle(
                          fontFamily: 'monospace',
                          fontSize: 12,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
            actions: [
              if (showSelections)
                TextButton(
                  onPressed: refreshingSelections
                      ? null
                      : () async {
                          if (!_isConnected) return;
                          final requestedSession = _balancerSession.value;
                          updateDialog(() => refreshingSelections = true);
                          final latest = await readSelections();
                          if (!dialogBodyContext.mounted) return;
                          updateDialog(() {
                            selectionSession = requestedSession;
                            selections = latest;
                            refreshingSelections = false;
                          });
                        },
                  child: const Text('Refresh selections'),
                ),
              TextButton(
                onPressed: () => Navigator.of(dialogContext).pop(),
                child: const Text('Close'),
              ),
              ElevatedButton.icon(
                onPressed: snapshot.trim().isEmpty
                    ? null
                    : () async {
                        await Clipboard.setData(ClipboardData(text: snapshot));
                        if (!dialogContext.mounted || !mounted) return;
                        Navigator.of(dialogContext).pop();
                        ScaffoldMessenger.of(context).showSnackBar(
                          const SnackBar(
                            content: Text('VPN diagnostics copied'),
                          ),
                        );
                      },
                icon: const Icon(Icons.copy),
                label: const Text('Copy'),
              ),
            ],
          ),
        ),
      );
    } on MissingPluginException {
      _showMissingPlugin();
    } on PlatformException {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Diagnostics unavailable.')),
      );
    }
  }

  Future<void> _importFromClipboard() async {
    final request = ++_importRequest;
    final preparation = preparationRequest;
    bool isCurrent() =>
        request == _importRequest && preparation == preparationRequest;
    try {
      if (!await Clipboard.hasStrings() || !mounted || !isCurrent()) return;
      final text = (await Clipboard.getData('text/plain'))?.text?.trim() ?? '';
      if (!mounted || !isCurrent()) return;
      final imported = await widget.profileImporter(text);
      if (!mounted || !isCurrent()) return;
      remark = imported.remark ?? 'Imported profile';
      config.text = imported.config;
      setState(() => _importedBalancerNodes = imported.balancedNodeCount);
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(const SnackBar(content: Text('Imported')));
    } on FormatException catch (error) {
      if (!mounted || !isCurrent()) return;
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('Import error: ${error.message}')));
    } catch (_) {
      if (!mounted || !isCurrent()) return;
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('Unable to import the clipboard profile.'),
        ),
      );
    }
  }

  bool _canStop(VlessStatus status) {
    if (pendingConnectionRequest != null) return true;
    return switch (status.connectionState) {
      VlessConnectionState.connected ||
      VlessConnectionState.connecting ||
      VlessConnectionState.disconnecting =>
        true,
      VlessConnectionState.disconnected ||
      VlessConnectionState.unknown =>
        false,
    };
  }

  Future<void> _showBypassEditor() async {
    final controller = TextEditingController(text: bypassSubnets.join('\n'));
    await showDialog<void>(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: Colors.grey[900],
        title: const Text('Bypass subnets'),
        content: TextField(
          controller: controller,
          maxLines: 6,
          decoration: const InputDecoration(
            hintText: 'one subnet per line, e.g. 192.168.0.0/13',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(),
            child: const Text('Cancel'),
          ),
          ElevatedButton(
            onPressed: () {
              final list = controller.text
                  .split('\n')
                  .map((s) => s.trim())
                  .where((s) => s.isNotEmpty)
                  .toList();
              _invalidatePreparation();
              setState(() {
                bypassSubnets = list;
              });
              Navigator.of(context).pop();
            },
            child: const Text('Save'),
          ),
        ],
      ),
    );
  }

  String _formatBytes(int? bytes) {
    if (bytes == null) return '-';
    const units = ['B', 'KB', 'MB', 'GB'];
    double b = bytes.toDouble();
    int i = 0;
    while (b >= 1024 && i < units.length - 1) {
      b /= 1024;
      i++;
    }
    return '${b.toStringAsFixed(b >= 10 ? 0 : 1)} ${units[i]}';
  }

  String _formatDuration(int? seconds) {
    if (seconds == null) return '- s';
    return '$seconds s';
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(
        title: Text(widget.title),
        actions: [
          IconButton(
              icon: const Icon(Icons.tune),
              onPressed: _showOptions,
              tooltip: 'Plugin options'),
          IconButton(
            icon: const Icon(Icons.settings),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(
                  builder: (_) => Routing(
                      config: config.text,
                      blockedApps: blockedApps,
                      blockedDomains: blockedDomains,
                      onApplyConfig: (String c) => config.text = c,
                      onApplyApps: (List<String> apps) {
                        _invalidatePreparation();
                        blockedApps = apps;
                      },
                      onApplyDomains: (List<String> domains) {
                        _invalidatePreparation();
                        blockedDomains = domains;
                      })),
            ),
            tooltip: 'Routing / Rules',
          ),
        ],
      ),
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(16.0),
          child: Column(
            children: [
              Expanded(
                child: SingleChildScrollView(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      _buildConfigCard(),
                      const SizedBox(height: 12),
                      _buildStatusCard(),
                      const SizedBox(height: 12),
                      _buildControls(),
                      const SizedBox(height: 52),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
      floatingActionButton: FloatingActionButton.extended(
        onPressed: () async {
          try {
            if (_canStop(vlessStatus.value)) {
              await _disconnect();
            } else {
              FocusScope.of(context).unfocus();
              await _connect();
            }
          } on MissingPluginException {
            _showMissingPlugin();
          } on PlatformException catch (error) {
            if (error.code == 'VPN_START_CANCELLED') return;
            if (!context.mounted) return;
            ScaffoldMessenger.of(context).showSnackBar(SnackBar(
              content: Text(configurationFailureMessage(error)),
            ));
          } on ArgumentError {
            if (!context.mounted) return;
            ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
              content: Text('Check the configuration and VPN routing choices.'),
            ));
          } on UnsupportedError {
            if (!context.mounted) return;
            ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
              content: Text(
                'The installed backend does not support this mode or configuration.',
              ),
            ));
          }
        },
        backgroundColor: Theme.of(context).colorScheme.primary,
        icon: const Icon(
          Icons.power_settings_new,
          color: Colors.black87,
        ),
        label: ValueListenableBuilder<VlessStatus>(
          valueListenable: vlessStatus,
          builder: (context, status, child) {
            return Text(
              _canStop(status) ? 'Disconnect' : 'Connect',
              style: const TextStyle(color: Colors.black87),
            );
          },
        ),
      ),
    );
  }

  Widget _buildConfigCard() {
    final nodeCount = _importedBalancerNodes;
    return Card(
      color: Colors.grey[900],
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              nodeCount == null
                  ? 'Configuration (JSON)'
                  : 'Configuration (JSON) · $nodeCount balancer nodes',
              style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
            ),
            const SizedBox(height: 8),
            SizedBox(
              height: 140,
              child: TextField(
                controller: config,
                maxLines: null,
                expands: true,
                style: const TextStyle(fontFamily: 'monospace', fontSize: 13),
                decoration: const InputDecoration(
                  isDense: true,
                  contentPadding: EdgeInsets.all(12),
                ),
              ),
            ),
            const SizedBox(height: 8),
            ValueListenableBuilder<TextEditingValue>(
              valueListenable: config,
              builder: (context, draft, child) => VpnRoutingPanel(
                config: draft.text,
                mode: mode,
                value: vpnRouting,
                onChanged: (value) {
                  _invalidatePreparation();
                  setState(() => vpnRouting = value);
                },
              ),
            ),
            ExpansionTile(
              title: const Text('Certificate files'),
              children: [
                TextField(
                  controller: certificateDirectory,
                  autocorrect: false,
                  enableSuggestions: false,
                  decoration: const InputDecoration(
                    labelText: 'Certificate directory (optional)',
                    helperText: 'Absolute path; Apple VPN needs App Group access.',
                  ),
                ),
              ],
            ),
            Wrap(
              spacing: 8,
              children: [
                ElevatedButton.icon(
                  onPressed: mode == VlessMode.vpn ? _requestPermission : null,
                  icon: const Icon(Icons.shield),
                  label: const Text('Request Permission'),
                ),
                ElevatedButton.icon(
                  onPressed: _importFromClipboard,
                  icon: const Icon(Icons.paste),
                  label: const Text('Import (clipboard)'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildStatusCard() {
    return Card(
      color: Colors.grey[900],
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: ValueListenableBuilder<VlessStatus>(
          valueListenable: vlessStatus,
          builder: (context, st, child) {
            final state = st.state;
            final durationSeconds = st.duration;
            final upSpeed = st.uploadSpeed;
            final downSpeed = st.downloadSpeed;
            final upTraffic = st.upload;
            final downTraffic = st.download;

            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Text(state,
                        style: const TextStyle(
                            fontSize: 18, fontWeight: FontWeight.bold)),
                    Chip(
                      backgroundColor:
                          Colors.orangeAccent.shade100.withValues(alpha: 0.15),
                      label: Text(_formatDuration(durationSeconds)),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                Row(
                  children: [
                    Expanded(
                        child: _smallInfo(
                            'Up', _formatBytes(upTraffic), '$upSpeed B/s')),
                    const SizedBox(width: 12),
                    Expanded(
                        child: _smallInfo('Down', _formatBytes(downTraffic),
                            '$downSpeed B/s')),
                  ],
                ),
                const SizedBox(height: 12),
                if (st.connectionState == VlessConnectionState.connecting ||
                    st.connectionState == VlessConnectionState.disconnecting)
                  const LinearProgressIndicator()
                else if (st.connectionState == VlessConnectionState.connected)
                  _ConnectedProgressIndicator(),
                const SizedBox(height: 8),
                if (_localProxy != null)
                  FutureBuilder<VlessLocalProxy?>(
                    future: _localProxy,
                    builder: (context, snapshot) {
                      final proxy = snapshot.data;
                      if (proxy == null) return const SizedBox.shrink();
                      final host = proxy.host.contains(':')
                          ? '[${proxy.host}]'
                          : proxy.host;
                      final protocol =
                          proxy.protocol == 'socks' ? 'SOCKS5' : 'HTTP';
                      return SelectableText('$protocol  $host:${proxy.port}');
                    },
                  ),
                Text('Core: ${coreVersion ?? '-'}',
                    style: const TextStyle(fontSize: 12)),
                if (_hasConnected) ...[
                  const SizedBox(height: 4),
                  TextButton.icon(
                    onPressed: _openPubDev,
                    icon: const Icon(Icons.thumb_up_outlined),
                    label: const Text('Like on pub.dev'),
                  ),
                ],
              ],
            );
          },
        ),
      ),
    );
  }

  Widget _buildControls() {
    return Card(
      color: Colors.grey[900],
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Wrap(
          spacing: 8,
          children: [
            ElevatedButton.icon(
              onPressed: mode == VlessMode.vpn ? _showBypassEditor : null,
              icon: const Icon(Icons.wifi_off),
              label: const Text('Bypass Subnets'),
            ),
            ValueListenableBuilder<VlessStatus>(
              valueListenable: vlessStatus,
              builder: (context, status, _) => ElevatedButton.icon(
                key: ValueKey(_canStop(status)),
                onPressed: _canStop(status) ? null : _selectMode,
                icon: const Icon(Icons.swap_horiz),
                label: Text(_modeLabels[mode]!),
              ),
            ),
            ElevatedButton.icon(
              onPressed: _measureDelay,
              icon: const Icon(Icons.timer),
              label: const Text('Delay'),
            ),
            ElevatedButton.icon(
              onPressed: () => _measureDelay(isolatedProfile: true),
              icon: const Icon(Icons.timer_outlined),
              label: const Text('Profile delay'),
            ),
            ElevatedButton.icon(
              onPressed: _showProviderDiagnostics,
              icon: const Icon(Icons.bug_report_outlined),
              label: const Text('VPN Diagnostics'),
            ),
          ],
        ),
      ),
    );
  }

  Widget _smallInfo(String title, String traffic, String speed) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(title,
            style: const TextStyle(fontSize: 12, color: Colors.white70)),
        const SizedBox(height: 6),
        Text(traffic,
            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w600)),
        const SizedBox(height: 4),
        Text(speed,
            style: const TextStyle(fontSize: 12, color: Colors.white60)),
      ],
    );
  }
}

class _ConnectedProgressIndicator extends StatefulWidget {
  @override
  State<_ConnectedProgressIndicator> createState() =>
      _ConnectedProgressIndicatorState();
}

class _ConnectedProgressIndicatorState extends State<_ConnectedProgressIndicator>
    with WidgetsBindingObserver {
  // Paint at most about 16 times a second, independent of display refresh rate.
  static const _frameInterval = Duration(milliseconds: 64);
  static const _framesPerSweep = 32;
  final _phase = ValueNotifier<double>(0);
  ScrollPosition? _scrollPosition;
  Timer? _timer;
  bool _motionAllowed = false;
  bool _checkScheduled = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    final position = Scrollable.maybeOf(context)?.position;
    if (_scrollPosition != position) {
      _scrollPosition?.removeListener(_checkAfterLayout);
      _scrollPosition = position;
      position?.addListener(_checkAfterLayout);
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) => _updateTimer();

  @override
  void didChangeMetrics() => _checkAfterLayout();

  void _checkAfterLayout() {
    if (_checkScheduled) return;
    _checkScheduled = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _checkScheduled = false;
      if (mounted) _updateTimer();
    });
  }

  bool get _inViewport {
    final box = context.findRenderObject();
    if (box is! RenderBox || !box.attached || !box.hasSize) return false;
    final viewport = RenderAbstractViewport.maybeOf(box);
    if (viewport == null) return true;
    final bounds = MatrixUtils.transformRect(
      box.getTransformTo(viewport),
      box.paintBounds,
    );
    return viewport.paintBounds.overlaps(bounds);
  }

  void _updateTimer() {
    final lifecycle = WidgetsBinding.instance.lifecycleState;
    if (!_motionAllowed ||
        (lifecycle != null && lifecycle != AppLifecycleState.resumed) ||
        !_inViewport) {
      _timer?.cancel();
      _timer = null;
      return;
    }
    final start = _phase.value;
    _timer ??= Timer.periodic(_frameInterval, (timer) {
      _phase.value = (start + timer.tick / _framesPerSweep) % 1;
    });
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _scrollPosition?.removeListener(_checkAfterLayout);
    _timer?.cancel();
    _phase.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final reduceMotion = MediaQuery.disableAnimationsOf(context);
    _motionAllowed = TickerMode.valuesOf(context).enabled && !reduceMotion;
    _checkAfterLayout();
    final colors = Theme.of(context).colorScheme;
    return ExcludeSemantics(
      child: RepaintBoundary(
        key: const ValueKey('connected-progress'),
        child: reduceMotion
            ? const LinearProgressIndicator(value: 1)
            : SizedBox(
                width: double.infinity,
                height: 4,
                child: CustomPaint(
                  painter: _ConnectedProgressPainter(_phase, colors.primary),
                ),
              ),
      ),
    );
  }
}

class _ConnectedProgressPainter extends CustomPainter {
  _ConnectedProgressPainter(this.phase, Color color)
      : _highlight = (Paint()..color = color),
        _track = (Paint()..color = color.withValues(alpha: 0.22)),
        super(repaint: phase);

  final ValueListenable<double> phase;
  final Paint _highlight;
  final Paint _track;

  @override
  void paint(Canvas canvas, Size size) {
    final radius = Radius.circular(size.height / 2);
    canvas.drawRRect(RRect.fromRectAndRadius(Offset.zero & size, radius), _track);
    final width = size.width * 0.28;
    final left = (size.width + width) * phase.value - width;
    final start = left.clamp(0.0, size.width);
    final end = (left + width).clamp(0.0, size.width);
    if (end > start) {
      canvas.drawRRect(
        RRect.fromLTRBR(start, 0, end, size.height, radius),
        _highlight,
      );
    }
  }

  @override
  bool shouldRepaint(_ConnectedProgressPainter oldDelegate) =>
      oldDelegate.phase != phase ||
      oldDelegate._highlight.color != _highlight.color;
}
