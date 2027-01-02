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
        final peer = <String, Object?>{
          'id': 'p$registered',
          'alias': alias,
          'role': (body['role'] ?? 'cli').toString(),
          'kind': 'service',
          'status': 'offline',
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

  testWidgets(
    'AddBotSheet reuses offline pending CLI peer on case-insensitive alias match and refuses to hijack online or host peers',
    (tester) async {
      final copies = _spyClipboard(tester);
      final hub = _FakePendingPeerHub(
        initialPeers: [
          {
            'id': 'p-pending',
            'alias': 'MacBot',
            'role': 'cli',
            'kind': 'service',
            'status': 'offline',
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

      // 1) Typing an ONLINE peer's alias shows conflict notice and refuses to hijack.
      await tester.ensureVisible(_k('add-bot-guide-name-field'));
      await tester.enterText(_k('add-bot-guide-name-field'), 'livebot');
      await tester.pumpAndSettle();
      expect(_k('add-bot-alias-conflict-notice'), findsOneWidget);
      await _tapKey(tester, 'add-bot-make-command-btn');
      expect(_k('add-bot-error'), findsOneWidget);
      expect(hub.registered, 0);
      expect(hub.pairingCalls, isEmpty);

      // 2) Typing a HOST peer's alias shows conflict notice and refuses to hijack.
      await tester.ensureVisible(_k('add-bot-guide-name-field'));
      await tester.enterText(_k('add-bot-guide-name-field'), 'hostmac');
      await tester.pumpAndSettle();
      expect(_k('add-bot-alias-conflict-notice'), findsOneWidget);
      await _tapKey(tester, 'add-bot-make-command-btn');
      expect(hub.registered, 0);
      expect(hub.pairingCalls, isEmpty);

      // 3) Typing offline pending single CLI peer's alias (case-insensitive) reuses p-pending.
      await tester.ensureVisible(_k('add-bot-guide-name-field'));
      await tester.enterText(_k('add-bot-guide-name-field'), 'macbot');
      await tester.pumpAndSettle();
      expect(_k('add-bot-reuse-pending-banner'), findsOneWidget);
      await _tapKey(tester, 'add-bot-make-command-btn');

      expect(hub.registered, 0);
      expect(hub.pairingCalls, hasLength(1));
      expect(hub.pairingCalls.single.peerId, 'p-pending');
      expect(hub.pairingCalls.single.reconnect, true);

      await _tapKey(tester, 'add-bot-copy-command-btn');
      expect(copies.last, contains('PEER=p-pending'));
      expect(copies.last, isNot(contains(_hubSecretToken)));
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
            final hub = _FakePendingPeerHub(
              initialPeers: [
                {
                  'id': 'p1',
                  'alias': '맥비서',
                  'role': 'cli',
                  'kind': 'service',
                  'status': 'offline',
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
            await _tapKey(tester, 'add-bot-make-command-btn');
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
