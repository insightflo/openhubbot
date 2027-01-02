import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/peers_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

const String _hubSecretToken = 'hub-secret-never-leak-537';
const String _botReply = '[봇 확인]\n제품 이름: Claude Code\n[끝]';

const Map<String, Object?> _askPayload = {
  'ok': true,
  'state': 'ask',
  'message': '이 글을 연결할 봇에게 보내고, 돌아온 답을 그대로 붙여넣어 주세요.',
  'first_text':
      'Openhubbot이 너를 어떻게 연결할지 알아보려고 해.\n[봇 확인]\n제품 이름:\n[끝]',
  'products': [
    {'value': 'Claude Code', 'label': 'Claude Code · 코딩 CLI'},
  ],
  'questions': <Object>[],
};

Map<String, Object?> _cliOneTimeGuide(String suggestedAlias) => {
  'ok': true,
  'state': 'guide',
  'message': '그 컴퓨터에서 명령 한 번으로 연결해요.',
  'guide': {
    'headline': '그 컴퓨터에서 명령 한 번으로 연결해요.',
    'reason': '컴퓨터에서 도는 봇이라 그 컴퓨터에 설치해서 연결해요.',
    'alias': suggestedAlias,
    'action': 'run_command',
    'command': 'cli',
    'credential': 'one_time_code',
    'register': null,
    'action_step': 0,
    'steps': [
      {
        'title': '봇이 도는 컴퓨터의 터미널에서 연결 명령을 실행하세요',
        'code': '',
        'note': '터미널에만 붙여넣고 대화창에는 넣지 마세요.',
      },
      {'title': '봇 목록에 새 이름이 온라인으로 보이면 끝나요', 'code': '', 'note': ''},
    ],
    'limits': <String>[],
  },
};

class _PairingCall {
  const _PairingCall({
    required this.peerId,
    required this.adapterKind,
    required this.reconnect,
    required this.lang,
  });

  final String peerId;
  final String adapterKind;
  final Object? reconnect;
  final Object? lang;
}

class _FakePendingPeerHub {
  _FakePendingPeerHub({List<Map<String, Object?>>? initialPeers})
    : peers = [
        {
          'id': 'operator',
          'alias': 'Operator',
          'role': 'human',
          'status': 'online',
        },
        ...?initialPeers,
      ];

  final List<Map<String, Object?>> peers;
  final List<_PairingCall> pairingCalls = [];
  final List<StreamController<List<int>>> _streams = [];
  int registered = 0;
  int pairings = 0;

  String _uniqueSuggestedAlias() {
    final taken = peers
        .map((p) => (p['alias'] ?? '').toString().trim().toLowerCase())
        .toSet();
    if (!taken.contains('맥비서')) return '맥비서';
    var n = 2;
    while (taken.contains('맥비서-$n')) {
      n++;
    }
    return '맥비서-$n';
  }

  http.StreamedResponse _json(Object data, [int status = 200]) =>
      http.StreamedResponse(
        Stream.value(utf8.encode(jsonEncode(data))),
        status,
        headers: const {'content-type': 'application/json; charset=utf-8'},
      );

  HubApiClient client(HubProfile profile) => HubApiClient(
    baseUrl: profile.url,
    token: profile.token,
    httpClient: MockClient.streaming((request, bodyStream) async {
      final text = await utf8.decodeStream(bodyStream);
      final path = request.url.path;

      if (path.endsWith('/api/stream')) {
        final ctrl = StreamController<List<int>>();
        _streams.add(ctrl);
        return http.StreamedResponse(
          ctrl.stream,
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }

      if (path.endsWith('/api/bot-discovery')) {
        final body = jsonDecode(text) as Map<String, dynamic>;
        final isStart =
            (body['reply'] ?? '').toString().isEmpty &&
            (body['answers'] as Map).isEmpty;
        return _json(
          isStart ? _askPayload : _cliOneTimeGuide(_uniqueSuggestedAlias()),
        );
      }

      if (path.endsWith('/api/peers') && request.method == 'POST') {
        final body = jsonDecode(text) as Map<String, dynamic>;
        final alias = (body['alias'] ?? '').toString().trim();
        final conflict = peers.any(
          (p) =>
              (p['alias'] ?? '').toString().trim().toLowerCase() ==
              alias.toLowerCase(),
        );
        if (conflict) {
          return _json({
            'ok': false,
            'error': 'alias_conflict',
            'message': 'alias already exists',
          }, 409);
        }
        registered++;
        final nowIso = '2027-01-02T06:00:00.000Z';
        final peer = <String, Object?>{
          'id': 'p$registered',
          'alias': alias,
          'role': (body['role'] ?? 'cli').toString(),
          'kind': 'peer',
          'status': 'offline',
          'registered_at': nowIso,
          'last_seen': nowIso,
          'service_config': {
            'adapter': 'mcp',
            'provider': (body['role'] ?? 'cli').toString(),
            'cloud_connected': false,
          },
        };
        peers.add(peer);
        return _json(peer);
      }

      final pairingMatch = RegExp(r'/api/peers/([^/]+)/pairing$').firstMatch(
        path,
      );
      if (pairingMatch != null && request.method == 'POST') {
        final peerId = Uri.decodeComponent(pairingMatch.group(1)!);
        final body = jsonDecode(text) as Map<String, dynamic>;
        pairings++;
        pairingCalls.add(
          _PairingCall(
            peerId: peerId,
            adapterKind: (body['adapter_kind'] ?? '').toString(),
            reconnect: body['reconnect'],
            lang: body['lang'],
          ),
        );
        return _json({
          'ok': true,
          'peer_id': peerId,
          'expires_in_sec': 1800,
          'connect_command':
              '(\nset -e\nHUB=https://hub.example.test PEER=$peerId code-$pairings\n)',
        }, 201);
      }

      if (path.endsWith('/api/snapshot')) {
        return _json({
          'peers': peers,
          'rooms': const <Object>[],
          'recent_messages': const <Object>[],
          'tasks': const <Object>[],
          'task_counts': const <String, Object>{},
        });
      }

      return _json({'ok': true});
    }),
  );

  void dispose() {
    for (final s in _streams) {
      unawaited(s.close());
    }
  }
}

List<String> _spyClipboard(WidgetTester tester) {
  final copies = <String>[];
  final messenger = tester.binding.defaultBinaryMessenger;
  messenger.setMockMethodCallHandler(SystemChannels.platform, (call) async {
    if (call.method == 'Clipboard.setData') {
      copies.add((call.arguments as Map)['text'].toString());
    }
    return null;
  });
  addTearDown(
    () => messenger.setMockMethodCallHandler(SystemChannels.platform, null),
  );
  return copies;
}

Finder _k(String key) => find.byKey(ValueKey(key));

Future<void> _tapKey(WidgetTester tester, String key) async {
  final target = _k(key);
  await tester.ensureVisible(target);
  await tester.pumpAndSettle();
  await tester.tap(target);
  await tester.pumpAndSettle();
}

Future<HubController> _pumpPeersTabWithHub(
  WidgetTester tester,
  _FakePendingPeerHub hub, {
  Size size = const Size(390, 844),
  double textScale = 1.0,
  bool dark = false,
  AppLanguage language = AppLanguage.ko,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  addTearDown(hub.dispose);

  final controller = HubController(
    enableNotifications: false,
    clientFactory: hub.client,
    standaloneUpdateFetcher: (_) async => null,
    defaultLanguage: language,
  );
  addTearDown(controller.dispose);
  await controller.init();
  await controller.addAndActivateHub(
    url: 'https://hub.example.test',
    token: _hubSecretToken,
    name: 'Test Hub',
  );

  await tester.pumpWidget(
    MaterialApp(
      debugShowCheckedModeBanner: false,
      theme: dark ? buildDarkTheme() : buildLightTheme(),
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(
          context,
        ).copyWith(textScaler: TextScaler.linear(textScale)),
        child: child!,
      ),
      home: AnimatedBuilder(
        animation: controller,
        builder: (_, _) => Scaffold(body: PeersTab(controller: controller)),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return controller;
}

Future<void> _openAddBotAndReachCliGuide(WidgetTester tester) async {
  final addBtn = find.text('새 봇 등록').evaluate().isNotEmpty
      ? find.text('새 봇 등록')
      : find.text('Register Bot');
  await tester.ensureVisible(addBtn);
  await tester.pumpAndSettle();
  await tester.tap(addBtn);
  await tester.pumpAndSettle();

  await tester.ensureVisible(_k('add-bot-reply-field'));
  await tester.enterText(_k('add-bot-reply-field'), _botReply);
  await _tapKey(tester, 'add-bot-find-btn');
  expect(_k('add-bot-guide-headline'), findsOneWidget);
}

void main() {
  setUp(() => SharedPreferences.setMockInitialValues({}));

  testWidgets(
    'close-sheet-and-return flow: creates p1, reissues via PeersTab reconnect sheet (code-2), and reuses p1 on reopened AddBotSheet (code-3) with zero HUB_TOKEN and zero duplicates',
    (tester) async {
      final copies = _spyClipboard(tester);
      final hub = _FakePendingPeerHub();
      await _pumpPeersTabWithHub(tester, hub);

      // (a) Open AddBotSheet -> generate 1-time CLI command (code-1, p1, registered == 1).
      await _openAddBotAndReachCliGuide(tester);
      await tester.ensureVisible(_k('add-bot-guide-name-field'));
      await tester.enterText(_k('add-bot-guide-name-field'), '맥비서');
      await _tapKey(tester, 'add-bot-make-command-btn');

      expect(hub.registered, 1);
      expect(hub.pairingCalls, hasLength(1));
      expect(hub.pairingCalls.last.peerId, 'p1');
      expect(hub.pairingCalls.last.adapterKind, 'cli_sse');
      expect(hub.pairingCalls.last.reconnect, false);

      await _tapKey(tester, 'add-bot-copy-command-btn');
      expect(copies.last, contains('code-1'));
      expect(copies.last, contains('PEER=p1'));
      expect(copies.last, isNot(contains(_hubSecretToken)));
      expect(find.textContaining(_hubSecretToken), findsNothing);

      // (b) Close AddBotSheet completely (pop route / unmount sheet).
      Navigator.of(tester.element(_k('add-bot-copy-command-btn'))).pop();
      await tester.pumpAndSettle();
      expect(_k('add-bot-copy-command-btn'), findsNothing);
      expect(_k('add-bot-guide-name-field'), findsNothing);

      // (c) Return via PeersTab reconnect sheet for pending peer p1.
      await _tapKey(tester, 'peer-card-p1');
      await _tapKey(tester, 'peer-mcp-p1');

      // Primary default is 1-time reissue; legacy HUB_TOKEN launcher is hidden.
      expect(_k('connect-pc-onetime-card'), findsOneWidget);
      expect(_k('reissue-onetime-command-btn'), findsOneWidget);
      expect(_k('connect-pc-legacy-host-tile'), findsOneWidget);
      expect(_k('connect-cli-bot-command'), findsNothing);
      expect(find.textContaining(_hubSecretToken), findsNothing);
      expect(find.textContaining('본인만 쓰는 컴퓨터에서만'), findsOneWidget);

      await _tapKey(tester, 'reissue-onetime-command-btn');
      expect(hub.registered, 1);
      expect(hub.pairingCalls, hasLength(2));
      expect(hub.pairingCalls.last.peerId, 'p1');
      expect(hub.pairingCalls.last.adapterKind, 'cli_sse');
      expect(hub.pairingCalls.last.reconnect, true);

      await _tapKey(tester, 'copy-onetime-command-btn');
      expect(copies.last, contains('code-2'));
      expect(copies.last, contains('PEER=p1'));
      expect(copies.last, isNot(contains(_hubSecretToken)));
      expect(find.text('복사했어요'), findsWidgets);

      // Close PeersTab reconnect sheet completely.
      Navigator.of(tester.element(_k('copy-onetime-command-btn'))).pop();
      await tester.pumpAndSettle();
      expect(_k('connect-pc-onetime-card'), findsNothing);

      // (d) Reopen AddBotSheet fresh while p1 ('맥비서', offline) exists -> reuse p1 (code-3).
      await _openAddBotAndReachCliGuide(tester);
      // Even though server suggested '맥비서-2', inline pending card offers direct reuse of p1.
      expect(_k('add-bot-pending-peers-card'), findsOneWidget);
      expect(_k('add-bot-reuse-peer-p1'), findsOneWidget);

      await _tapKey(tester, 'add-bot-reuse-peer-p1');
      expect(hub.registered, 1);
      expect(hub.pairingCalls, hasLength(3));
      expect(hub.pairingCalls.last.peerId, 'p1');
      expect(hub.pairingCalls.last.adapterKind, 'cli_sse');
      expect(hub.pairingCalls.last.reconnect, true);

      await _tapKey(tester, 'add-bot-copy-command-btn');
      expect(copies.last, contains('code-3'));
      expect(copies.last, contains('PEER=p1'));
      expect(copies.last, isNot(contains(_hubSecretToken)));
      expect(find.textContaining(_hubSecretToken), findsNothing);
    },
  );

  test(
    'isSingleCliCompatiblePeer & isNeverConnectedPendingCliPeer enforce adapter compatibility and never-connected evidence',
    () {
      const createdAt = '2027-01-02T06:00:00.000Z';

      final freshPendingCli = PeerInfo.fromJson({
        'id': 'p-fresh',
        'alias': 'MacBot',
        'role': 'cli',
        'kind': 'peer',
        'status': 'offline',
        'registered_at': createdAt,
        'last_seen': createdAt,
        'service_config': {
          'adapter': 'mcp',
          'provider': 'cli',
          'cloud_connected': false,
        },
      });
      expect(isSingleCliCompatiblePeer(freshPendingCli), isTrue);
      expect(isNeverConnectedPendingCliPeer(freshPendingCli), isTrue);

      // Previously connected offline CLI peer (adapter + version recorded).
      final usedOfflineCli = PeerInfo.fromJson({
        'id': 'p-used',
        'alias': 'UsedMac',
        'role': 'cli',
        'kind': 'peer',
        'status': 'offline',
        'client_adapter': 'peers',
        'client_version': '0.8.91',
        'registered_at': createdAt,
        'last_seen': '2027-01-02T06:15:00.000Z',
      });
      expect(isSingleCliCompatiblePeer(usedOfflineCli), isTrue);
      expect(isNeverConnectedPendingCliPeer(usedOfflineCli), isFalse);

      // Previously connected offline CLI peer with last_seen after registered_at.
      final seenLaterOfflineCli = PeerInfo.fromJson({
        'id': 'p-seen-later',
        'alias': 'SeenLater',
        'role': 'cli',
        'kind': 'peer',
        'status': 'offline',
        'registered_at': createdAt,
        'last_seen': '2027-01-02T06:10:00.000Z',
      });
      expect(isSingleCliCompatiblePeer(seenLaterOfflineCli), isTrue);
      expect(isNeverConnectedPendingCliPeer(seenLaterOfflineCli), isFalse);

      // Missing/empty registered_at or last_seen: insufficient never-connected
      // evidence for AddBotSheet pending reuse, while still valid for explicit
      // PeersTab reconnect (isSingleCliCompatiblePeer == true).
      final missingTimestampCases = <Map<String, dynamic>>[
        {
          'id': 'p-no-last-seen',
          'alias': 'NoLastSeen',
          'role': 'cli',
          'kind': 'peer',
          'status': 'offline',
          'registered_at': createdAt,
          'last_seen': '',
        },
        {
          'id': 'p-no-registered-at',
          'alias': 'NoRegisteredAt',
          'role': 'cli',
          'kind': 'peer',
          'status': 'offline',
          'registered_at': '',
          'last_seen': createdAt,
        },
        {
          'id': 'p-both-empty',
          'alias': 'BothEmpty',
          'role': 'cli',
          'kind': 'peer',
          'status': 'offline',
        },
        {
          'id': 'p-whitespace-timestamps',
          'alias': 'WhitespaceTs',
          'role': 'cli',
          'kind': 'peer',
          'status': 'offline',
          'registered_at': '   ',
          'last_seen': '   ',
        },
      ];
      for (final raw in missingTimestampCases) {
        final peer = PeerInfo.fromJson(raw);
        expect(
          isSingleCliCompatiblePeer(peer),
          isTrue,
          reason: '${raw['id']} must remain single-CLI compatible',
        );
        expect(
          isNeverConnectedPendingCliPeer(peer),
          isFalse,
          reason:
              '${raw['id']} lacks non-empty matching registeredAt/lastSeen evidence',
        );
      }

      // Non-CLI & host peer types must be excluded from BOTH helpers.
      final nonCliPeers = <Map<String, dynamic>>[
        {'id': 'mcp-1', 'role': 'mcp', 'kind': 'mcp', 'status': 'offline'},
        {
          'id': 'mcp-2',
          'role': 'mcp',
          'kind': 'peer',
          'status': 'offline',
          'service_config': {'adapter': 'mcp', 'provider': 'mcp'},
        },
        {
          'id': 'web-1',
          'role': 'web',
          'kind': 'service',
          'status': 'offline',
          'service_config': {'adapter': 'web', 'provider': 'web'},
        },
        {
          'id': 'claude-1',
          'role': 'claude',
          'kind': 'peer',
          'status': 'offline',
          'service_config': {'adapter': 'mcp', 'provider': 'claude'},
        },
        {
          'id': 'openbot-1',
          'role': 'openbot',
          'kind': 'openbot',
          'status': 'offline',
        },
        {
          'id': 'openbot-host-1',
          'role': 'openbot',
          'kind': 'openbot-host',
          'status': 'offline',
        },
        {
          'id': 'hermes-host-1',
          'role': 'hermes',
          'kind': 'hermes-host',
          'status': 'offline',
        },
        {
          'id': 'hermes-plugin',
          'role': 'cli',
          'kind': 'peer',
          'status': 'offline',
          'client_adapter': 'claude_peers_bridge',
        },
        {
          'id': 'pickle-1',
          'role': 'pickle',
          'kind': 'service',
          'status': 'offline',
        },
        {
          'id': 'grok-1',
          'role': 'grokbot',
          'kind': 'service',
          'status': 'offline',
        },
        {
          'id': 'child-cli',
          'role': 'cli',
          'kind': 'peer',
          'host_id': 'host-1',
          'status': 'offline',
        },
      ];
      for (final raw in nonCliPeers) {
        final peer = PeerInfo.fromJson(raw);
        expect(
          isSingleCliCompatiblePeer(peer),
          isFalse,
          reason: '${raw['id']} must not be single-CLI compatible',
        );
        expect(
          isNeverConnectedPendingCliPeer(peer),
          isFalse,
          reason: '${raw['id']} must not be never-connected pending CLI',
        );
      }
    },
  );

  testWidgets(
    'previously-used offline CLI peer is excluded from pending card and refuses implicit alias reconnection',
    (tester) async {
      final hub = _FakePendingPeerHub(
        initialPeers: [
          {
            'id': 'p-used-offline',
            'alias': 'OldMac',
            'role': 'cli',
            'kind': 'peer',
            'status': 'offline',
            'client_adapter': 'peers',
            'client_version': '0.8.91',
            'registered_at': '2027-01-01T00:00:00.000Z',
            'last_seen': '2027-01-02T01:00:00.000Z',
          },
        ],
      );
      await _pumpPeersTabWithHub(tester, hub);
      await _openAddBotAndReachCliGuide(tester);

      // Previously-used offline CLI peer MUST NOT appear in pending card.
      expect(_k('add-bot-pending-peers-card'), findsNothing);
      expect(_k('add-bot-reuse-peer-p-used-offline'), findsNothing);

      // Typing its alias shows conflict notice (NOT pending-reuse banner).
      await tester.ensureVisible(_k('add-bot-guide-name-field'));
      await tester.enterText(_k('add-bot-guide-name-field'), 'oldmac');
      await tester.pumpAndSettle();
      expect(_k('add-bot-alias-conflict-notice'), findsOneWidget);
      expect(_k('add-bot-reuse-pending-banner'), findsNothing);
      expect(_k('add-bot-confirm-reuse-pending-btn'), findsNothing);

      // Tapping normal create button refuses without createMcpBot / pairing.
      await _tapKey(tester, 'add-bot-make-command-btn');
      expect(_k('add-bot-error'), findsOneWidget);
      expect(hub.registered, 0);
      expect(hub.pairingCalls, isEmpty);
    },
  );

  testWidgets(
    'offline CLI peers with empty/missing registeredAt or lastSeen are excluded from AddBotSheet pending list while PeersTab explicit reconnect still works',
    (tester) async {
      final copies = _spyClipboard(tester);
      const createdAt = '2027-01-02T00:00:00.000Z';
      final hub = _FakePendingPeerHub(
        initialPeers: [
          {
            'id': 'p-empty-last-seen',
            'alias': 'EmptyLastSeen',
            'role': 'cli',
            'kind': 'peer',
            'status': 'offline',
            'registered_at': createdAt,
            'last_seen': '',
          },
          {
            'id': 'p-empty-registered',
            'alias': 'EmptyRegistered',
            'role': 'cli',
            'kind': 'peer',
            'status': 'offline',
            'registered_at': '',
            'last_seen': createdAt,
          },
          {
            'id': 'p-empty-both',
            'alias': 'EmptyBoth',
            'role': 'cli',
            'kind': 'peer',
            'status': 'offline',
          },
        ],
      );
      await _pumpPeersTabWithHub(tester, hub);

      // 1) AddBotSheet excludes all three from pending list and treats aliases
      //    as normal conflicts (no pending-reuse card or banner).
      await _openAddBotAndReachCliGuide(tester);
      expect(_k('add-bot-pending-peers-card'), findsNothing);
      expect(_k('add-bot-reuse-peer-p-empty-last-seen'), findsNothing);
      expect(_k('add-bot-reuse-peer-p-empty-registered'), findsNothing);
      expect(_k('add-bot-reuse-peer-p-empty-both'), findsNothing);

      for (final alias in ['EmptyLastSeen', 'EmptyRegistered', 'EmptyBoth']) {
        await tester.ensureVisible(_k('add-bot-guide-name-field'));
        await tester.enterText(_k('add-bot-guide-name-field'), alias);
        await tester.pumpAndSettle();
        expect(_k('add-bot-alias-conflict-notice'), findsOneWidget);
        expect(_k('add-bot-reuse-pending-banner'), findsNothing);
      }
      expect(hub.registered, 0);
      expect(hub.pairingCalls, isEmpty);

      // Close AddBotSheet cleanly.
      Navigator.of(tester.element(_k('add-bot-guide-name-field'))).pop();
      await tester.pumpAndSettle();

      // 2) PeersTab explicit reconnect STILL works for each CLI peer.
      for (final peerId in [
        'p-empty-last-seen',
        'p-empty-registered',
        'p-empty-both',
      ]) {
        await _tapKey(tester, 'peer-card-$peerId');
        await _tapKey(tester, 'peer-mcp-$peerId');

        expect(
          _k('connect-pc-onetime-card'),
          findsOneWidget,
          reason: '$peerId must still support PeersTab explicit reconnect',
        );
        expect(_k('reissue-onetime-command-btn'), findsOneWidget);

        await _tapKey(tester, 'reissue-onetime-command-btn');
        expect(hub.pairingCalls.last.peerId, peerId);
        expect(hub.pairingCalls.last.adapterKind, 'cli_sse');
        expect(hub.pairingCalls.last.reconnect, true);

        await _tapKey(tester, 'copy-onetime-command-btn');
        expect(copies.last, contains('PEER=$peerId'));
        expect(copies.last, isNot(contains(_hubSecretToken)));

        Navigator.of(tester.element(_k('copy-onetime-command-btn'))).pop();
        await tester.pumpAndSettle();
      }
      expect(hub.registered, 0);
      expect(hub.pairingCalls, hasLength(3));
    },
  );

  testWidgets(
    'verified never-connected pending CLI peer blocks implicit alias reconnection and requires explicit reuse tap',
    (tester) async {
      final copies = _spyClipboard(tester);
      const createdAt = '2027-01-02T06:00:00.000Z';
      final hub = _FakePendingPeerHub(
        initialPeers: [
          {
            'id': 'p-pending',
            'alias': 'MacBot',
            'role': 'cli',
            'kind': 'peer',
            'status': 'offline',
            'client_adapter': '',
            'client_version': '',
            'registered_at': createdAt,
            'last_seen': createdAt,
            'service_config': {
              'adapter': 'mcp',
              'provider': 'cli',
              'cloud_connected': false,
            },
          },
          {
            'id': 'p-online',
            'alias': 'LiveBot',
            'role': 'cli',
            'kind': 'service',
            'status': 'online',
          },
          {
            'id': 'p-host',
            'alias': 'HostMac',
            'role': 'openbot',
            'kind': 'openbot-host',
            'status': 'offline',
          },
        ],
      );
      await _pumpPeersTabWithHub(tester, hub);
      await _openAddBotAndReachCliGuide(tester);

      // 1) Typing an ONLINE peer's alias shows conflict notice and refuses.
      await tester.ensureVisible(_k('add-bot-guide-name-field'));
      await tester.enterText(_k('add-bot-guide-name-field'), 'livebot');
      await tester.pumpAndSettle();
      expect(_k('add-bot-alias-conflict-notice'), findsOneWidget);
      await _tapKey(tester, 'add-bot-make-command-btn');
      expect(_k('add-bot-error'), findsOneWidget);
      expect(hub.registered, 0);
      expect(hub.pairingCalls, isEmpty);

      // 2) Typing a HOST peer's alias shows conflict notice and refuses.
      await tester.ensureVisible(_k('add-bot-guide-name-field'));
      await tester.enterText(_k('add-bot-guide-name-field'), 'hostmac');
      await tester.pumpAndSettle();
      expect(_k('add-bot-alias-conflict-notice'), findsOneWidget);
      await _tapKey(tester, 'add-bot-make-command-btn');
      expect(hub.registered, 0);
      expect(hub.pairingCalls, isEmpty);

      // 3) Typing verified never-connected pending CLI peer's alias MUST NOT
      //    implicitly reconnect when tapping normal "연결 명령 만들기".
      await tester.ensureVisible(_k('add-bot-guide-name-field'));
      await tester.enterText(_k('add-bot-guide-name-field'), 'macbot');
      await tester.pumpAndSettle();
      expect(_k('add-bot-reuse-pending-banner'), findsOneWidget);
      expect(_k('add-bot-confirm-reuse-pending-btn'), findsOneWidget);

      await _tapKey(tester, 'add-bot-make-command-btn');
      expect(_k('add-bot-error'), findsOneWidget);
      expect(hub.registered, 0);
      expect(hub.pairingCalls, isEmpty);

      // 4) Explicitly tapping the dedicated pending-reuse button reuses p-pending.
      await _tapKey(tester, 'add-bot-confirm-reuse-pending-btn');
      expect(hub.registered, 0);
      expect(hub.pairingCalls, hasLength(1));
      expect(hub.pairingCalls.single.peerId, 'p-pending');
      expect(hub.pairingCalls.single.adapterKind, 'cli_sse');
      expect(hub.pairingCalls.single.reconnect, true);

      await _tapKey(tester, 'add-bot-copy-command-btn');
      expect(copies.last, contains('PEER=p-pending'));
      expect(copies.last, isNot(contains(_hubSecretToken)));
    },
  );

  testWidgets(
    '_PcConnectModeBody never shows cli_sse one-time pairing reissue card for non-CLI non-host peer types (MCP, web, Claude, OpenBot)',
    (tester) async {
      final hub = _FakePendingPeerHub(
        initialPeers: [
          {
            'id': 'peer-mcp',
            'alias': 'McpBot',
            'role': 'mcp',
            'kind': 'mcp',
            'status': 'offline',
          },
          {
            'id': 'peer-web',
            'alias': 'WebBot',
            'role': 'web',
            'kind': 'service',
            'status': 'offline',
            'service_config': {'adapter': 'web', 'provider': 'web'},
          },
          {
            'id': 'peer-claude',
            'alias': 'ClaudeApp',
            'role': 'claude',
            'kind': 'peer',
            'status': 'offline',
            'service_config': {'adapter': 'mcp', 'provider': 'claude'},
          },
          {
            'id': 'peer-openbot',
            'alias': 'OpenBotAgent',
            'role': 'openbot',
            'kind': 'openbot',
            'status': 'offline',
          },
        ],
      );
      await _pumpPeersTabWithHub(tester, hub);

      for (final peerId in [
        'peer-mcp',
        'peer-web',
        'peer-claude',
        'peer-openbot',
      ]) {
        await _tapKey(tester, 'peer-card-$peerId');
        await _tapKey(tester, 'peer-mcp-$peerId');

        // Even after switching to the PC/Server mode chip, non-CLI peers MUST
        // NOT receive the cli_sse one-time pairing reissue card.
        final pcChip = _k('connect-mode-chip-pc');
        if (pcChip.evaluate().isNotEmpty) {
          await _tapKey(tester, 'connect-mode-chip-pc');
        }
        expect(
          _k('connect-pc-onetime-card'),
          findsNothing,
          reason: '$peerId must not show connect-pc-onetime-card',
        );
        expect(
          _k('reissue-onetime-command-btn'),
          findsNothing,
          reason: '$peerId must not show reissue-onetime-command-btn',
        );
        expect(hub.pairingCalls, isEmpty);

        // Close sheet cleanly before checking next peer type.
        Navigator.of(tester.element(_k('connect-mode-chip-pc'))).pop();
        await tester.pumpAndSettle();
      }
    },
  );

  testWidgets(
    '360x640 @ 1.3x text scale zero RenderFlex overflow across PeersTab reissue sheet and AddBotSheet pending-reuse states (light & dark, KO & EN)',
    (tester) async {
      final flutterErrors = <FlutterErrorDetails>[];
      final prevOnError = FlutterError.onError;
      FlutterError.onError = flutterErrors.add;

      try {
        for (final dark in [false, true]) {
          for (final lang in [AppLanguage.ko, AppLanguage.en]) {
            const createdAt = '2027-01-02T00:00:00.000Z';
            final hub = _FakePendingPeerHub(
              initialPeers: [
                {
                  'id': 'p1',
                  'alias': '맥비서',
                  'role': 'cli',
                  'kind': 'service',
                  'status': 'offline',
                  'registered_at': createdAt,
                  'last_seen': createdAt,
                },
                {
                  'id': 'p-online',
                  'alias': 'LiveBot',
                  'role': 'cli',
                  'kind': 'service',
                  'status': 'online',
                },
              ],
            );
            await _pumpPeersTabWithHub(
              tester,
              hub,
              size: const Size(360, 640),
              textScale: 1.3,
              dark: dark,
              language: lang,
            );

            // A) PeersTab reconnect sheet at 360x640 @ 1.3x
            await _tapKey(tester, 'peer-card-p1');
            await _tapKey(tester, 'peer-mcp-p1');
            expect(
              tester.getSize(_k('reissue-onetime-command-btn')).height,
              greaterThanOrEqualTo(48),
            );
            await _tapKey(tester, 'reissue-onetime-command-btn');
            expect(
              tester.getSize(_k('copy-onetime-command-btn')).height,
              greaterThanOrEqualTo(48),
            );
            await _tapKey(tester, 'copy-onetime-command-btn');
            Navigator.of(tester.element(_k('copy-onetime-command-btn'))).pop();
            await tester.pumpAndSettle();

            // B) AddBotSheet pending reuse & conflict states at 360x640 @ 1.3x
            await _openAddBotAndReachCliGuide(tester);
            expect(_k('add-bot-pending-peers-card'), findsOneWidget);
            expect(
              tester.getSize(_k('add-bot-reuse-peer-p1')).height,
              greaterThanOrEqualTo(48),
            );
            await tester.ensureVisible(_k('add-bot-guide-name-field'));
            await tester.enterText(_k('add-bot-guide-name-field'), 'LiveBot');
            await tester.pumpAndSettle();
            expect(_k('add-bot-alias-conflict-notice'), findsOneWidget);

            await tester.ensureVisible(_k('add-bot-guide-name-field'));
            await tester.enterText(_k('add-bot-guide-name-field'), '맥비서');
            await tester.pumpAndSettle();
            expect(_k('add-bot-reuse-pending-banner'), findsOneWidget);
            expect(
              tester.getSize(_k('add-bot-confirm-reuse-pending-btn')).height,
              greaterThanOrEqualTo(48),
            );
            await _tapKey(tester, 'add-bot-confirm-reuse-pending-btn');
            expect(_k('add-bot-copy-command-btn'), findsOneWidget);

            Navigator.of(tester.element(_k('add-bot-copy-command-btn'))).pop();
            await tester.pumpAndSettle();
            await tester.pumpWidget(const SizedBox());
          }
        }
      } finally {
        FlutterError.onError = prevOnError;
      }

      final overflows = flutterErrors
          .where((e) => e.toString().toLowerCase().contains('overflow'))
          .toList();
      expect(
        overflows,
        isEmpty,
        reason: 'Unexpected RenderFlex overflows at 360x640 @ 1.3x: $overflows',
      );
    },
  );
}
