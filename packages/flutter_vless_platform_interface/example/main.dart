import 'package:flutter_vless_platform_interface/flutter_vless_platform_interface.dart';

/// Decode the native reply before enabling routing in a profile editor.
bool canOfferRouting(Object? reply) {
  return VlessCoreCapabilities.fromNativeReply(reply).vpnRouting;
}

void main() {
  const reply = {'vpnRouting': true};
  assert(canOfferRouting(reply));

  // Older backends may omit the field or return no capability snapshot.
  assert(!canOfferRouting(null));
  assert(!canOfferRouting(const <String, Object>{}));
}
