// Copyright (c) 2024-2026 13FOX Studio / tfox.dev.
// SPDX-License-Identifier: MIT

/// How applications send traffic to the native Xray session.
enum VlessMode {
  /// Capture traffic with the platform VPN tunnel and configured routing.
  vpn,

  /// Start local listeners without changing the OS proxy settings.
  /// Clients must explicitly use the proxy.
  localProxy,

  /// Also configure the OS proxy for applications that honor it (macOS, Windows).
  systemProxy,
}

/// The primary loopback listener selected by an active proxy session.
///
/// The profile controls authentication. This snapshot never includes accounts,
/// a VPN adapter, or internal management ports. Query again after reconnecting.
final class VlessLocalProxy {
  const VlessLocalProxy._(this.host, this.port, this.protocol);

  /// Local address for the client to connect to.
  final String host;

  /// Actual TCP port after native configuration preparation.
  final int port;

  /// Xray inbound protocol, either `socks` (SOCKS5) or `http`.
  final String protocol;

  /// Decodes a native snapshot, ignoring unsupported or malformed endpoints.
  static VlessLocalProxy? fromNativeReply(Object? reply) {
    if (reply
        case {
          'host': final String host,
          'port': final int port,
          'protocol': final String protocol,
        }) {
      if (const {'127.0.0.1', '::1', 'localhost'}.contains(host) &&
          port >= 1 &&
          port <= 65535 &&
          (protocol == 'socks' || protocol == 'http')) {
        return VlessLocalProxy._(host, port, protocol);
      }
    }
    return null;
  }
}
