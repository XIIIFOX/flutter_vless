import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'vless_platform.dart';
import 'vless_status.dart';
import 'android_dns_policy.dart';
import 'balancer_selection.dart';
import 'vpn_routing_options.dart';
import 'vless_options.dart';
import 'vless_mode.dart';
import 'vless_preparation_report.dart';
import 'vless_core_inspection.dart';

/// Shared Flutter-channel backend with capability-gated, cancellable startup.
///
/// Federated implementations can extend this class instead of duplicating the
/// wire protocol. Startup and options retain the contracts in [VlessPlatform];
/// native exceptions are surfaced to the caller without substituting a fallback
/// runtime. Overridden methods inherit their platform contract documentation.
class VlessMethodChannelAdapter extends VlessPlatform {
  /// Creates an adapter, optionally substituting channels for a backend or test.
  VlessMethodChannelAdapter({
    this.methodChannel = const MethodChannel('flutter_vless'),
    this.eventChannel = const EventChannel('flutter_vless/status'),
  });

  /// Method channel used for native requests; injectable for adapter tests.
  @visibleForTesting
  final MethodChannel methodChannel;

  /// Broadcast channel carrying native [VlessStatus] events.
  @visibleForTesting
  final EventChannel eventChannel;

  StreamSubscription<dynamic>? _statusSubscription;
  int _startGeneration = 0;
  static final Object _reportCaptureKey = Object();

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
    options?.validate();
    if (options != null && !options.isDefault) {
      final capabilities = await getCapabilities();
      if (capabilities.optionsVersion < 1) {
        throw UnsupportedError(
            'The native backend does not support VlessOptions.');
      }
    }
    if (keychainAccessGroup != null) {
      if (keychainAccessGroup.trim().isEmpty) {
        throw ArgumentError.value(keychainAccessGroup, 'keychainAccessGroup');
      }
      await _requireSecurityCapability('iosKeychainReference');
    }
    final previous = _statusSubscription;
    // Keep the active listener until native reconfiguration succeeds. A rejected
    // option must not leave a still-running VPN without status updates.
    if (previous == null) {
      _statusSubscription = _listenToStatus(onStatusChanged);
    }

    try {
      await methodChannel.invokeMethod(
        'initializeVless',
        {
          'notificationIconResourceType': notificationIconResourceType,
          'notificationIconResourceName': notificationIconResourceName,
          'providerBundleIdentifier': providerBundleIdentifier,
          'groupIdentifier': groupIdentifier,
          if (keychainAccessGroup != null)
            'keychainAccessGroup': keychainAccessGroup,
          if (options != null && !options.isDefault) 'options': options.toMap(),
        },
      );
    } catch (_) {
      if (previous == null) {
        await _statusSubscription?.cancel();
        _statusSubscription = null;
      }
      rethrow;
    }
    // A committed native configuration replaces the owner/options that an
    // older capability-gated Start expected. Revoke it before listener awaits;
    // rejected initialization leaves both pending Start and listener intact.
    ++_startGeneration;
    if (previous != null) {
      await previous.cancel();
      _statusSubscription = _listenToStatus(onStatusChanged);
    }
  }

  StreamSubscription<dynamic> _listenToStatus(
      void Function(VlessStatus) onStatusChanged) {
    return eventChannel.receiveBroadcastStream().distinct().listen(
        (Object? event) {
      final status = VlessStatus.tryParse(event);
      if (status != null) {
        onStatusChanged(status);
      } else {
        debugPrint('Ignoring malformed VLESS status payload: $event');
      }
    }, onError: (Object error, StackTrace stackTrace) {
      debugPrint('VLESS status stream error: $error');
    });
  }

  @override
  Future<VlessCapabilities> getCapabilities() async {
    try {
      final result = await methodChannel
          .invokeMapMethod<Object?, Object?>('getCapabilities');
      return VlessCapabilities.fromMap(result ?? const {});
    } on MissingPluginException {
      return const VlessCapabilities();
    }
  }

  @override
  Future<VlessLocalProxy?> getLocalProxy() async {
    try {
      return VlessLocalProxy.fromNativeReply(
          await methodChannel.invokeMethod<Object?>('getLocalProxy'));
    } on MissingPluginException {
      return null;
    }
  }

  @override
  Future<VlessCoreCapabilities> getCoreCapabilities() async {
    try {
      final reply =
          await methodChannel.invokeMethod<Object?>('getCoreCapabilities');
      return VlessCoreCapabilities.fromNativeReply(reply);
    } on MissingPluginException {
      return const VlessCoreCapabilities();
    } on PlatformException {
      return const VlessCoreCapabilities();
    }
  }

  @override
  Future<VlessProfileValidation> validateProfile({
    required String config,
    String? geoAssetsDirectory,
    String? certificateAssetsDirectory,
  }) async {
    try {
      final reply =
          await methodChannel.invokeMethod<Object?>('validateProfile', {
        'config': config,
        if (geoAssetsDirectory != null)
          'geo_assets_directory': geoAssetsDirectory,
        if (certificateAssetsDirectory != null)
          'certificate_assets_directory': certificateAssetsDirectory,
      });
      return VlessProfileValidation.fromNativeReply(reply);
    } on MissingPluginException {
      return const VlessProfileValidation(
          VlessProfileValidationStatus.unsupported);
    } on PlatformException {
      return const VlessProfileValidation(
          VlessProfileValidationStatus.unavailable);
    }
  }

  @override
  Future<QuickTileAddResult> requestAddQuickTile() async {
    if (!(await getCapabilities()).requestAddQuickTile) {
      return QuickTileAddResult.unsupported;
    }
    final String? name;
    try {
      name = await methodChannel.invokeMethod<String>('requestAddQuickTile');
    } on MissingPluginException {
      return QuickTileAddResult.unsupported;
    }
    return QuickTileAddResult.values.firstWhere((value) => value.name == name,
        orElse: () => QuickTileAddResult.unsupported);
  }

  @override
  Future<void> clearQuickAccessProfile() async {
    if ((await getCapabilities()).optionsVersion < 1) {
      throw UnsupportedError(
          'The native backend has no quick-access profile storage.');
    }
    try {
      await methodChannel.invokeMethod<void>('clearQuickAccessProfile');
    } on MissingPluginException {
      // Older backends could advertise options v1 without a clear handler.
      // A caller clearing credentials must never get a false success.
      throw UnsupportedError(
          'This native plugin cannot clear quick-access profiles.');
    }
  }

  @override
  Future<void> startVless({
    required String remark,
    required String config,
    required String notificationDisconnectButtonName,
    List<String>? blockedApps,
    List<String>? bypassSubnets,
    VlessMode? mode,
    @Deprecated('Use mode with VlessMode.vpn, localProxy or systemProxy.')
    bool proxyOnly = false,
    String? geoAssetsDirectory,
    String? certificateAssetsDirectory,
    AndroidDnsPolicy androidDnsPolicy = AndroidDnsPolicy.config,
    String? androidDnsProxyOutboundTag,
    VpnRoutingOptions? vpnRouting,
  }) async {
    if (mode != null && proxyOnly) {
      throw ArgumentError('Choose mode or proxyOnly: true, not both.');
    }
    final isProxy = mode == null ? proxyOnly : mode != VlessMode.vpn;
    vpnRouting?.validate();
    if (vpnRouting != null && isProxy) {
      throw ArgumentError('VPN routing selections require a VPN session.');
    }
    if (androidDnsProxyOutboundTag != null &&
        (androidDnsPolicy != AndroidDnsPolicy.proxy ||
            androidDnsProxyOutboundTag.trim().isEmpty)) {
      throw ArgumentError('A non-empty DNS outbound tag requires proxy DNS.');
    }
    if (androidDnsPolicy == AndroidDnsPolicy.proxy && isProxy) {
      throw ArgumentError('System DNS policy requires an Android VPN session.');
    }
    // Capability replies may arrive after Stop or a newer Start. They may not
    // turn that older request into a new native session afterward.
    final generation = ++_startGeneration;
    if (mode != null && isProxy) {
      // Old desktops interpret proxy_only as permission to edit OS settings.
      // Never send an explicit proxy request to a backend without mode support.
      try {
        if (!(await getCapabilities()).supportedModes.contains(mode)) {
          throw UnsupportedError(
              'Native backend does not support ${mode.name}.');
        }
      } finally {
        _checkStartGeneration(generation);
      }
    }
    if (androidDnsPolicy == AndroidDnsPolicy.proxy) {
      await _requireStartupCapability('androidProxyDns', generation);
    }
    if (certificateAssetsDirectory != null) {
      await _requireStartupCapability('certificateAssetsDirectory', generation);
    }
    if (vpnRouting != null) {
      await _requireStartupCapability('vpnRouting', generation);
    }
    final arguments = <String, Object?>{
      'remark': remark,
      'config': config,
      'blocked_apps': blockedApps,
      'bypass_subnets': bypassSubnets,
      'proxy_only': isProxy,
      if (mode != null) 'mode': mode.name,
      'notificationDisconnectButtonName': notificationDisconnectButtonName,
      if (androidDnsPolicy != AndroidDnsPolicy.config)
        'android_dns_policy': androidDnsPolicy.name,
      if (androidDnsProxyOutboundTag != null)
        'android_dns_proxy_outbound_tag': androidDnsProxyOutboundTag,
      if (vpnRouting != null) 'vpn_routing': vpnRouting.toMap(),
    };
    if (geoAssetsDirectory != null) {
      arguments['geo_assets_directory'] = geoAssetsDirectory;
    }
    if (certificateAssetsDirectory != null) {
      arguments['certificate_assets_directory'] = certificateAssetsDirectory;
    }
    _checkStartGeneration(generation);
    final capture = Zone.current[_reportCaptureKey] as _StartReportCapture?;
    capture?.begin();
    final reply =
        await methodChannel.invokeMethod<Object?>('startVless', arguments);
    capture?.complete(config, VlessPreparationReport.fromNativeReply(reply));
  }

  @override
  Future<VlessPreparationReport> startVlessWithReport({
    required String remark,
    required String config,
    required String notificationDisconnectButtonName,
    List<String>? blockedApps,
    List<String>? bypassSubnets,
    VlessMode? mode,
    @Deprecated('Use mode with VlessMode.vpn, localProxy or systemProxy.')
    bool proxyOnly = false,
    String? geoAssetsDirectory,
    String? certificateAssetsDirectory,
    AndroidDnsPolicy androidDnsPolicy = AndroidDnsPolicy.config,
    String? androidDnsProxyOutboundTag,
    VpnRoutingOptions? vpnRouting,
  }) async {
    final capture = _StartReportCapture(config);
    await runZoned(
        () => startVless(
              remark: remark,
              config: config,
              notificationDisconnectButtonName:
                  notificationDisconnectButtonName,
              blockedApps: blockedApps,
              bypassSubnets: bypassSubnets,
              mode: mode,
              proxyOnly: proxyOnly,
              geoAssetsDirectory: geoAssetsDirectory,
              certificateAssetsDirectory: certificateAssetsDirectory,
              androidDnsPolicy: androidDnsPolicy,
              androidDnsProxyOutboundTag: androidDnsProxyOutboundTag,
              vpnRouting: vpnRouting,
            ),
        zoneValues: {_reportCaptureKey: capture});
    return capture.report;
  }

  Future<void> _requireSecurityCapability(String capability) async {
    try {
      final capabilities = await methodChannel
          .invokeMapMethod<String, dynamic>('getSecurityCapabilities');
      if (capabilities?[capability] == true) return;
    } on MissingPluginException {
      // Older native implementations must not silently ignore an opt-in.
    }
    throw UnsupportedError('Native backend does not support $capability.');
  }

  void _checkStartGeneration(int generation) {
    if (generation != _startGeneration) {
      throw PlatformException(
        code: 'VPN_START_CANCELLED',
        message: 'Startup was cancelled by a newer start or stop request.',
      );
    }
  }

  Future<void> _requireStartupCapability(
      String capability, int generation) async {
    try {
      await _requireSecurityCapability(capability);
    } finally {
      // Cancellation owns the old request even when its capability check fails.
      _checkStartGeneration(generation);
    }
  }

  @override
  Future<void> stopVless() async {
    ++_startGeneration;
    await methodChannel.invokeMethod('stopVless');
  }

  @override
  Future<int> getServerDelay({
    required String config,
    required String url,
    String? geoAssetsDirectory,
    String? certificateAssetsDirectory,
  }) async {
    if (certificateAssetsDirectory != null) {
      await _requireSecurityCapability('certificateAssetsDirectory');
    }
    final arguments = <String, Object?>{
      'config': config,
      'url': url,
    };
    if (geoAssetsDirectory != null) {
      arguments['geo_assets_directory'] = geoAssetsDirectory;
    }
    if (certificateAssetsDirectory != null) {
      arguments['certificate_assets_directory'] = certificateAssetsDirectory;
    }
    return await methodChannel.invokeMethod('getServerDelay', arguments);
  }

  @override
  Future<int> getConnectedServerDelay(String url) async {
    return await methodChannel.invokeMethod(
      'getConnectedServerDelay',
      {'url': url},
    );
  }

  @override
  Future<bool> requestPermission() async {
    return (await methodChannel.invokeMethod('requestPermission')) ?? false;
  }

  @override
  Future<String> getCoreVersion() async {
    return await methodChannel.invokeMethod('getCoreVersion');
  }

  @override
  Future<String> getProviderDebugSnapshot() async {
    return await methodChannel.invokeMethod<String>(
          'getProviderDebugSnapshot',
        ) ??
        '';
  }

  static final _balancerRow =
      RegExp(r'^([1-9][0-9]{0,18}),([1-9][0-9]{0,18}),([1-9][0-9]{0,18})$');

  @override
  Future<List<BalancerSelection>> getBalancerSelections() async {
    Object? reply;
    try {
      reply =
          await methodChannel.invokeMethod<Object?>('getBalancerSelections');
    } on MissingPluginException {
      return const [];
    }

    // Accept only bounded positive integers. Never surface native text or an
    // echoed provider request through this diagnostic path.
    if (reply is! String || reply.isEmpty || reply.length > 18000) {
      return const [];
    }
    final rows = reply.split('\n');
    if (rows.length > 300) return const [];
    final selections = <BalancerSelection>[];
    var lastSequence = 0;
    for (final row in rows) {
      final match = _balancerRow.firstMatch(row);
      if (match == null || match.end != row.length) return const [];
      final sequence = int.tryParse(match[1]!);
      final group = int.tryParse(match[2]!);
      final node = int.tryParse(match[3]!);
      if (sequence == null ||
          sequence <= lastSequence ||
          group == null ||
          node == null) {
        return const [];
      }
      selections.add(
        BalancerSelection(sequence: sequence, group: group, node: node),
      );
      lastSequence = sequence;
    }
    return List.unmodifiable(selections);
  }
}

// A per-invocation observer preserves virtual dispatch to older adapter
// overrides. It never stores a process-wide last report. An override which
// uses another candidate or more than one native start cannot claim a report.
class _StartReportCapture {
  _StartReportCapture(this.expectedConfiguration);
  final String expectedConfiguration;
  int invocations = 0;
  VlessPreparationReport report = const VlessPreparationReport.unavailable();
  void begin() {
    invocations++;
    report = const VlessPreparationReport.unavailable();
  }

  void complete(String configuration, VlessPreparationReport result) {
    if (invocations == 1 && configuration == expectedConfiguration) {
      report = result;
    }
  }
}
