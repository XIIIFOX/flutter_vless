import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_vless/flutter_vless.dart';

typedef ProxySession = ({
  Future<void> Function() stop,
  Future<({double cpuSeconds, int memoryBytes})?> Function()? samples,
});
typedef StartFixtureProxy = Future<ProxySession> Function(XrayProfile, int);

/// Exercises an explicit HTTP proxy. Every origin and listener is on loopback.
Future<void> runProxyRoutingSoak({
  required StartFixtureProxy start,
  required Duration duration,
  required void Function(Map<String, Object?>) report,
  String? strategyFilter,
}) async {
  final fast = await _Peer.start('fast', const Duration(milliseconds: 5));
  final slow = await _Peer.start('slow', const Duration(milliseconds: 160));
  final direct = await _Peer.start('direct', Duration.zero);
  final healthUri = Uri.http('health.proxy-fixture.invalid', '/probe');
  final groupUri = Uri.http('group.proxy-fixture.invalid', '/route');
  final directUri = Uri.http('direct.proxy-fixture.invalid', '/route');
  final payloadUri = groupUri.replace(path: '/bulk');
  final policies = [
    ('random', const BalanceStrategy.random(), null),
    ('roundRobin', const BalanceStrategy.roundRobin(), null),
    (
      'leastPing',
      const BalanceStrategy.leastPing(),
      HealthProbe.http(
        healthUri,
        interval: const Duration(milliseconds: 400),
        enableConcurrency: true,
      )
    ),
    (
      'leastLoad',
      BalanceStrategy.leastLoad(expected: 1),
      HealthProbe.burst(
        healthUri,
        interval: const Duration(seconds: 10),
        sampling: 1,
      )
    ),
  ];
  try {
    if (strategyFilter != null &&
        !policies.any((policy) => policy.$1 == strategyFilter)) {
      throw ArgumentError.value(
          strategyFilter, 'strategyFilter', 'Unknown strategy');
    }
    for (final (name, policy, probe) in policies) {
      if (strategyFilter != null && name != strategyFilter) continue;
      fast.available = slow.available = true;
      final socket = await ServerSocket.bind(InternetAddress.loopbackIPv4, 0);
      final port = socket.port;
      await socket.close();
      final profile = XrayProfile.build((draft) {
        final primary = draft.addNode(fast.outbound());
        final secondary = draft.addNode(slow.outbound());
        final directNode = draft.addNode(direct.outbound());
        final group = draft.addGroup(
          nodes: [primary, secondary],
          strategy: policy,
          fallback: probe == null ? null : const GroupFallback.block(),
        );
        if (probe != null) draft.setHealthProbe(probe);
        draft.addRule(RouteRule.domains(
          ['full:${directUri.host}'],
          to: RouteTarget.node(directNode),
        ));
        draft.setDefaultRoute(RouteTarget.group(group));
        draft.setRaw(CorePath.root.key('inbounds'), [
          {'listen': '127.0.0.1', 'port': port, 'protocol': 'http'},
        ]);
      });

      final startup = Stopwatch()..start();
      final session = await start(profile, port);
      final readyMs = startup.elapsedMilliseconds;
      final clients = List.generate(
          2,
          (_) => HttpClient()
            ..connectionTimeout = const Duration(seconds: 2)
            ..findProxy = (_) => 'PROXY 127.0.0.1:$port');
      try {
        final client = clients.first;
        _require(await _route(client, directUri) == 'direct',
            '$name exact direct route');
        report({
          'strategy': name,
          'phase': 'startup',
          'ready_ms': readyMs,
          'first_verified_ms': startup.elapsedMilliseconds,
        });
        if (probe == null) {
          final labels = [
            for (var index = 0;
                index < (name == 'roundRobin' ? 8 : 32);
                index++)
              await _route(client, groupUri),
          ];
          _require(
              labels.toSet().length == 2 &&
                  labels.every((label) => label == 'fast' || label == 'slow'),
              '$name uses both group members exclusively, observed $labels');
          if (name == 'roundRobin') {
            for (var index = 1; index < labels.length; index++) {
              _require(
                  labels[index - 1] != labels[index], '$name must alternate');
            }
          }
        } else {
          await _waitRoute(client, groupUri, 'fast');
        }

        final bytes = await _sustain(
            name, clients, payloadUri, session, duration, report);
        _require(await _route(client, directUri) == 'direct',
            '$name direct route after load');
        if (probe == null) {
          fast.available = false;
          final routes = <String?>{};
          for (var index = 0; index < 32; index++) {
            routes.add(await _route(client, groupUri));
          }
          _require(
              routes.length == 2 &&
                  routes.contains(null) &&
                  routes.contains('slow'),
              '$name without observatory uses the available and unavailable members');
          fast.available = true;
          await _waitRoute(client, groupUri, 'fast');
        } else {
          final failover = Stopwatch()..start();
          fast.available = false;
          await _waitRoute(client, groupUri, 'slow');
          final failoverMs = failover.elapsedMilliseconds;
          slow.available = false;
          await _waitRoute(client, groupUri, null);
          _require(await _route(client, directUri) == 'direct',
              '$name direct works with group down');
          final recovery = Stopwatch()..start();
          fast.available = true;
          await _waitRoute(client, groupUri, 'fast');
          report({
            'strategy': name,
            'phase': 'recovery',
            'failover_ms': failoverMs,
            'recovery_ms': recovery.elapsedMilliseconds,
          });
        }
        report({'strategy': name, 'phase': 'pass', 'verified_bytes': bytes});
      } finally {
        for (final client in clients) {
          client.close(force: true);
        }
        final stop = Stopwatch()..start();
        await session.stop();
        report({
          'strategy': name,
          'phase': 'stop',
          'stop_ms': stop.elapsedMilliseconds
        });
      }
    }
  } finally {
    await Future.wait(
        [fast, slow, direct].map((peer) => peer.server.close(force: true)));
  }
}

Future<int> _sustain(
  String name,
  List<HttpClient> clients,
  Uri uri,
  ProxySession session,
  Duration duration,
  void Function(Map<String, Object?>) report,
) async {
  final samples = session.samples;
  var previousMetrics = await samples?.call();
  final load = Stopwatch()..start();
  var previousTime = Duration.zero;
  var previousBytes = 0;
  var verified = 0;
  var completed = 0;
  while (load.elapsed < duration) {
    final transfers =
        await Future.wait(clients.map((client) => _bulk(client, uri)));
    verified += transfers.reduce((left, right) => left + right);
    completed += transfers.length;
    final now = load.elapsed;
    if (now - previousTime >= const Duration(seconds: 10) || now >= duration) {
      final metrics = await samples?.call();
      final cpu = metrics != null && previousMetrics != null
          ? (metrics.cpuSeconds - previousMetrics.cpuSeconds) /
              ((now - previousTime).inMicroseconds / 1e6)
          : null;
      report({
        'strategy': name,
        'phase': 'load',
        'start_s': previousTime.inMicroseconds / 1e6,
        'end_s': now.inMicroseconds / 1e6,
        'verified_bytes': verified - previousBytes,
        'completed_total': completed,
        'cpu_one_core': cpu,
        'memory_bytes': metrics?.memoryBytes,
      });
      previousMetrics = metrics;
      previousTime = now;
      previousBytes = verified;
    }
  }
  final averageMbps = verified * 8 / load.elapsed.inMicroseconds;
  _require(averageMbps >= 12, '$name traffic averaged $averageMbps Mbit/s');
  return verified;
}

void _require(bool condition, String reason) {
  if (!condition) throw StateError(reason);
}

Future<HttpClientResponse> _request(HttpClient client, Uri uri) async {
  final request = await client.getUrl(uri).timeout(const Duration(seconds: 3));
  request.persistentConnection = false;
  return request.close().timeout(const Duration(seconds: 3));
}

Future<String?> _route(HttpClient client, Uri uri) async {
  try {
    final response = await _request(client, uri);
    final text = await utf8.decoder
        .bind(response)
        .join()
        .timeout(const Duration(seconds: 3));
    return response.statusCode == 200 ? text : null;
  } on SocketException {
    return null;
  } on HttpException {
    return null;
  } on TimeoutException {
    return null;
  }
}

Future<void> _waitRoute(HttpClient client, Uri uri, String? expected) async {
  final watch = Stopwatch()..start();
  String? latest;
  do {
    latest = await _route(client, uri);
    if (latest == expected) return;
    _require(
        latest != 'direct', 'Group traffic unexpectedly used the direct rule');
    await Future<void>.delayed(const Duration(milliseconds: 120));
  } while (watch.elapsed < const Duration(seconds: 35));
  throw StateError('Expected route $expected, last route $latest');
}

Future<int> _bulk(HttpClient client, Uri uri) async {
  final response = await _request(client, uri);
  final label = response.headers.value('x-route-fixture');
  _require(response.statusCode == 200 && (label == 'fast' || label == 'slow'),
      'Bulk response has no group route marker');
  final byte = label == 'fast' ? 0x5a : 0xa5;
  var total = 0;
  await for (final chunk in response.timeout(const Duration(seconds: 4))) {
    _require(chunk.every((value) => value == byte),
        'Bulk response failed byte verification');
    total += chunk.length;
  }
  _require(
      total == _Peer.payloadLength, 'Bulk response length differs: $total');
  return total;
}

final class _Peer {
  _Peer(this.server, this.label, this.probeLatency);

  static const payloadLength = 1024 * 1024;
  static const blockSize = 64 * 1024;
  final HttpServer server;
  final String label;
  final Duration probeLatency;
  bool available = true;
  late final Uint8List payload = Uint8List(blockSize)
    ..fillRange(0, blockSize, label == 'fast' ? 0x5a : 0xa5);

  static Future<_Peer> start(String label, Duration latency) async {
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    final peer = _Peer(server, label, latency);
    server.listen(peer.respond);
    return peer;
  }

  ProxyNode outbound() {
    final port = server.port;
    return ProxyNode.fromMap({
      'protocol': 'freedom',
      'settings': {
        'redirect': '127.0.0.1:$port',
        'finalRules': [
          {
            'action': 'allow',
            'network': 'tcp',
            'ip': ['127.0.0.1/32'],
            'port': '$port'
          },
          {'action': 'block', 'delay': 0},
        ],
      },
    });
  }

  Future<void> respond(HttpRequest request) async {
    final response = request.response;
    if (!available) {
      (await response.detachSocket(writeHeaders: false)).destroy();
      return;
    }
    switch (request.uri.path) {
      case '/probe':
        await Future<void>.delayed(probeLatency);
        response.statusCode = HttpStatus.noContent;
      case '/bulk':
        response.headers.set('x-route-fixture', label);
        response.contentLength = payloadLength;
        for (var offset = 0; offset < payloadLength; offset += blockSize) {
          response.add(payload);
          await response.flush();
          await Future<void>.delayed(const Duration(milliseconds: 60));
        }
      default:
        response.write(label);
    }
    await response.close();
  }
}
