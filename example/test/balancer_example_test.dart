import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:flutter_vless/flutter_vless.dart';
import 'package:flutter_vless_example/balancer_example.dart';
import 'package:flutter_vless_example/profile_import.dart';
import 'package:flutter_vless_example/routing_config.dart';

const _links = 'socks://127.0.0.1:12081\r\n\r\nsocks://127.0.0.1:12082';

void main() {
  for (final strategy in ExampleBalanceStrategy.values) {
    test('clipboard share links produce a ${strategy.name} balancer', () {
      final imported = importBalancerProfile(
        _links,
        strategy: strategy,
        probeUrl: Uri.parse('https://example.org/204'),
      );
      final config = jsonDecode(imported.config) as Map<String, dynamic>;
      final outbounds = config['outbounds'] as List<dynamic>;
      final group = config['routing']['balancers'].single;
      final expectedTags = outbounds
          .take(2)
          .map((node) => node['tag'])
          .toList();
      expect(group['selector'], expectedTags);
      expect(group['strategy']['type'], strategy.name);
      expect(config['routing']['rules'].last['balancerTag'], group['tag']);
      expect(outbounds.last, {'tag': 'direct', 'protocol': 'freedom'});
      expect(imported.remark, contains('2 nodes'));

      if (strategy == ExampleBalanceStrategy.leastPing ||
          strategy == ExampleBalanceStrategy.leastLoad) {
        final observer = strategy == ExampleBalanceStrategy.leastPing
            ? 'observatory'
            : 'burstObservatory';
        expect(config[observer]['subjectSelector'], expectedTags);
        expect(
          outbounds.singleWhere(
            (node) => node['tag'] == group['fallbackTag'],
          )['protocol'],
          'blackhole',
        );
        expect(config['dns'], {
          'queryStrategy': 'UseIP',
          'hosts': {'cloudflare-dns.com': '1.1.1.1'},
          'servers': [
            {
              'address': 'https://cloudflare-dns.com/dns-query',
              'tag': exampleBalancedDnsTag,
            },
          ],
        });
        expect(config['routing']['rules'].first, {
          'type': 'field',
          'inboundTag': [exampleBalancedDnsTag],
          'port': '443',
          'network': 'tcp',
          'balancerTag': group['tag'],
        });
      } else {
        expect(group, isNot(contains('fallbackTag')));
        expect(config, isNot(contains('observatory')));
        expect(config, isNot(contains('burstObservatory')));
        expect(config, isNot(contains('dns')));
      }

      final routed = jsonDecode(
        routingConfig(config: imported.config, selectedSites: ['example.org']),
      );
      final rules = routed['routing']['rules'] as List;
      expect(
        rules.singleWhere(
          (rule) => rule['ruleTag'] == exampleBypassRuleTag,
        )['outboundTag'],
        'direct',
      );
      expect(routed['routing']['rules'].last['balancerTag'], group['tag']);
    });
  }

  test('single links and raw JSON retain ordinary import', () {
    for (final input in [
      'socks://127.0.0.1:12081',
      '{\n // comment\n "outbounds":[{"protocol":"freedom"}],"future":null\n}',
      '{"outbounds":[{"protocol":"freedom"}],'
          '"dns":{"servers":["https://resolver.example/dns-query"]}}',
    ]) {
      expect(
        importBalancerProfile(
          input,
          strategy: ExampleBalanceStrategy.leastPing,
        ),
        importProfile(input),
      );
    }
  });

  test('a domain bypass cannot redirect the measured group’s DNS', () {
    final profile = importBalancerProfile(
      _links,
      strategy: ExampleBalanceStrategy.leastPing,
      probeUrl: Uri.parse('https://example.org/204'),
    );
    final routed = routingConfig(
      config: profile.config,
      selectedSites: ['cloudflare-dns.com', 'tfox.dev'],
    );
    final edited = jsonDecode(routed);
    final rules = edited['routing']['rules'] as List;
    expect(rules[0]['inboundTag'], [exampleBalancedDnsTag]);
    expect(rules[0]['balancerTag'], rules.last['balancerTag']);
    expect(rules[1]['domain'], [
      'domain:cloudflare-dns.com',
      'domain:tfox.dev',
    ]);
    expect(rules[1]['outboundTag'], 'direct');
    final reset = jsonDecode(routingConfig(config: routed));
    final original = jsonDecode(profile.config);
    expect(reset['routing'], original['routing']);
    expect(reset['dns'], original['dns']);
  });

  test('a base64 subscription balances all supported share links', () {
    final payload = base64UrlEncode(
      utf8.encode('# Provider\n$_links'),
    ).replaceAll('=', '');
    expect(importBalancerProfile(payload), importBalancerProfile(_links));
  });

  test(
    'a pasted subscription URL is fetched once and imports all nodes',
    () async {
      final url = Uri.parse('https://example.org/subscription?token=fixture');
      final requests = <Uri>[];
      final profile = await importBalancerInput(
        '$url',
        fetch: (uri) async {
          requests.add(uri);
          return FlutterVless.parseMany(_links);
        },
      );
      expect(requests, [url]);
      expect(profile, importBalancerProfile(_links));
    },
  );

  test(
    'separate full JSON profiles keep their routing as separate profiles',
    () {
      const input =
          '[{"outbounds":[{"protocol":"freedom"}]},'
          '{"outbounds":[{"protocol":"blackhole"}]}]';
      expect(FlutterVless.parseMany(input), hasLength(2));
      expect(() => importBalancerProfile(input), throwsFormatException);
    },
  );

  test('identical proxy endpoints with different titles are deduplicated', () {
    final imported = importBalancerProfile(
      '$_links\nsocks://127.0.0.1:12081#copy',
    );
    expect(imported.remark, contains('2 nodes'));
  });

  test(
    'measured strategies require a probe and invalid links redact secrets',
    () {
      expect(
        () => importBalancerProfile(
          _links,
          strategy: ExampleBalanceStrategy.leastPing,
        ),
        throwsFormatException,
      );
      expect(
        () =>
            importBalancerProfile('socks://127.0.0.1:12081\nvmess://!private'),
        throwsA(
          isA<FormatException>().having(
            (error) => error.toString(),
            'message',
            isNot(contains('private')),
          ),
        ),
      );
    },
  );
}
