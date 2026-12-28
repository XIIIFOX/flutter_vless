// Copyright (c) 2024-2026 13FOX Studio / tfox.dev.
// SPDX-License-Identifier: MIT

/// Federated backend contracts, typed native options and runtime status models.
///
/// Applications normally use `package:flutter_vless/flutter_vless.dart`.
/// Backend authors extend [VlessPlatform] or [VlessMethodChannelAdapter].
library;

export 'src/vless_platform.dart';
export 'src/vless_mode.dart';
export 'src/android_dns_policy.dart';
export 'src/balancer_selection.dart';
export 'src/vless_core_inspection.dart';
export 'src/vpn_routing_options.dart';
export 'src/vless_preparation_report.dart';
export 'src/vless_options.dart';
export 'src/vless_status.dart';
export 'src/vless_method_channel_adapter.dart';
export 'src/method_channel_vless_platform.dart';
