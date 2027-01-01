import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/bot_discovery.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/peers_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Set in CI: each scene is saved there as a PNG for a person to look at.
final String _shotsDir = Platform.environment['JOB_CARD_SHOTS_DIR'] ?? '';
const _shotKey = ValueKey('shot');

const String _token = 'strong-secret-99';
const String _reply = '[봇 확인]\n제품 이름: 아무 봇\n[끝]';

const List<Map<String, String>> _yesNo = [
  {'value': 'yes', 'label': '예'},
  {'value': 'no', 'label': '아니오'},
  {'value': 'unknown', 'label': '모름'},
];

const Map<String, Object?> _ask = {
  'ok': true,
  'state': 'ask',
  'message': '이 글을 연결할 봇에게 보내고, 돌아온 답을 그대로 붙여넣어 주세요.',
  'first_text':
      'Openhubbot이 너를 어떻게 연결할지 알아보려고 해. 아직 아무것도 설치하거나 실행하지 마. '
      '아래 칸을 채워서 답해 줘. 모르면 \'모름\'이라고 쓰고, 추측하지 마.\n[봇 확인]\n제품 이름:\n'
      '사용자가 너에게 말을 거는 곳: 휴대폰 앱 / 웹사이트 / 컴퓨터 앱 / 터미널\n[끝]',
  'products': [
    {'value': 'Claude', 'label': 'Claude 앱'},
    {'value': 'OpenBot', 'label': 'OpenBot'},
    {'value': 'Hermes', 'label': 'Hermes'},
    {'value': 'Claude Code', 'label': 'Claude Code · 코딩 CLI'},
    {'value': 'Muse', 'label': 'Muse'},
    {'value': 'Pickle', 'label': '피클 · 부이'},
    {'value': '', 'label': '모름 / 기타'},
  ],
  'questions': [
    {
      'key': 'surface',
      'title': '그 봇에게는 어디서 말을 거나요?',
      'why': '',
      'options': [
        {'value': 'mobile', 'label': '휴대폰 앱'},
        {'value': 'web', 'label': '웹사이트'},
        {'value': 'terminal', 'label': '터미널'},
      ],
    },
  ],
};

const Map<String, Object?> _mcpQuestion = {
  'ok': true,
  'state': 'question',
  'message': '그 봇의 설정에서 외부 MCP 서버 주소를 추가할 수 있나요?',
  'questions': [
    {
      'key': 'mcp',
      'title': '그 봇의 설정에서 외부 MCP 서버 주소를 추가할 수 있나요?',
      'why': '할 수 있으면 설치 없이 주소 하나로 연결돼요.',
      'options': _yesNo,
    },
  ],
};

const Map<String, Object?> _unknown = {
  'ok': true,
  'state': 'unknown',
  'message': '아직 어떤 봇인지 확실하지 않아요.',
};

Map<String, Object?> _guide(Map<String, Object?> guide) => {
  'ok': true,
  'state': 'guide',
  'message': guide['headline'],
  'guide': guide,
};

final Map<String, Object?> _museGuide = _guide({
  'headline': 'Muse예요. 글 하나를 붙여넣어 연결해요.',
  'reason': '제품 이름으로 알아봤어요.',
  'alias': 'Muse-2',
  'action': 'register',
  'command': '',
  'register': {'adapter': 'mcp', 'provider': 'muse', 'role': 'muse'},
  'action_step': 0,
  'steps': [
    {'title': '아래 이름으로 봇을 등록하세요', 'code': 'Muse-2', 'note': ''},
    {
      'title': '등록하면 나오는 연결 글을 복사해 봇 대화창에 붙여넣으세요',
      'code': '',
      'note': '',
    },
    {
      'title': '봇이 토큰을 물으면 봇의 보안 입력 칸에만 넣으세요',
      'code': '',
      'note': '토큰은 대화창에 넣지 마세요.',
    },
  ],
  'limits': <String>[],
});

final Map<String, Object?> _claudeGuide = _guide({
  'headline': 'Claude 앱이에요. 설치할 것은 없어요.',
  'reason': 'Claude 앱은 로그인해서 승인하는 방법으로 연결해요.',
  'alias': 'Claude',
  'action': 'connect_in_app',
  'command': '',
  'register': null,
  'action_step': -1,
  'steps': [
    {
      'title': '아래 주소를 붙여넣고 Continue를 누르세요',
      'code': 'https://hub.example.test/mcp',
      'note': '주소만 넣어요. 허브 토큰은 넣지 마세요.',
    },
    {'title': '봇 이름을 아래 이름으로 바꾸고 승인하세요', 'code': 'Claude', 'note': ''},
  ],
  'limits': ['허브가 Claude를 먼저 깨울 수는 없어요.'],
});

Map<String, Object?> _commandGuide(String command) => _guide({
  'headline': '그 컴퓨터에서 명령 한 번으로 연결해요.',
  'reason': '컴퓨터에서 도는 봇이라 그 컴퓨터에 설치해서 연결해요.',
  'alias': 'My-Bot',
  'action': 'run_command',
  'command': command,
  'credential': command == 'cli' ? 'one_time_code' : 'hub_token',
  'register': null,
  'action_step': command == 'hermes' ? 1 : 0,
  'steps': [
    if (command == 'hermes')
      {
        'title': 'Hermes의 API 서버를 먼저 켜세요',
        'code': 'hermes gateway restart',
        'note': '',
      },
    {
      'title': '봇이 도는 컴퓨터의 터미널에서 연결 명령을 실행하세요',
      'code': '',
      'note': '터미널에만 붙여넣고 대화창에는 넣지 마세요.',
    },
    {'title': '봇 목록에 새 이름이 온라인으로 보이면 끝나요', 'code': '', 'note': ''},
  ],
  'limits': <String>[],
});

class _FakeHub {
  /// `null` stands for a hub that does not know the question yet.
  Map<String, Object?>? Function(Map<String, dynamic> body)? discover;
  final List<Map<String, dynamic>> asked = [];
  Map<String, dynamic>? created;
  int registered = 0;
  int pairings = 0;
  final List<Object?> reconnects = [];
  bool pairingFails = false;
  final List<StreamController<List<int>>> _streams = [];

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
        final stream = StreamController<List<int>>();
        _streams.add(stream);
        return http.StreamedResponse(
          stream.stream,
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }
      if (path.endsWith('/api/bot-discovery')) {
        if (discover == null) return _json({'error': 'not found'}, 404);
        final body = jsonDecode(text) as Map<String, dynamic>;
        asked.add(body);
        final answer = discover!(body);
        return answer == null ? _json({'error': 'busy'}, 500) : _json(answer);
      }
      if (path.endsWith('/api/peers') && request.method == 'POST') {
        created = jsonDecode(text) as Map<String, dynamic>;
        registered++;
        return _json({
          'id': 'created',
          'alias': created!['alias'],
          'role': created!['role'],
          'kind': 'service',
          'status': 'online',
        });
      }
      if (path.endsWith('/api/peers/created/pairing')) {
        if (pairingFails) return _json({'error': 'busy'}, 500);
        pairings++;
        reconnects.add((jsonDecode(text) as Map)['reconnect']);
        return _json({
          'ok': true,
          'peer_id': 'created',
          'expires_in_sec': 1800,
          'connect_command': '(\nset -e\nHUB=... code-$pairings\n)',
        }, 201);
      }
      if (path.endsWith('/api/snapshot')) {
        return _json({
          'peers': <Object>[],
          'rooms': <Object>[],
          'recent_messages': <Object>[],
          'tasks': <Object>[],
          'task_counts': <String, Object>{},
        });
      }
      return _json({'ok': true});
    }),
  );

  void dispose() {
    for (final stream in _streams) {
      unawaited(stream.close());
    }
  }
}

/// Answers the opening question, then [answer] to everything after it.
_FakeHub _hubThat(
  Map<String, Object?>? Function(Map<String, dynamic> body) answer,
) => _FakeHub()
  ..discover = (body) =>
      body['reply'] == '' && (body['answers'] as Map).isEmpty
      ? _ask
      : answer(body);

Future<void> _openSheet(
  WidgetTester tester,
  _FakeHub hub, {
  Size size = const Size(390, 844),
  double textScale = 1,
  bool dark = false,
  AppLanguage language = AppLanguage.ko,
  String token = _token,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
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
    token: token,
    name: 'Hub',
  );
  await tester.pumpWidget(
    RepaintBoundary(
      key: _shotKey,
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: dark ? buildDarkTheme() : buildLightTheme(),
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: Scaffold(
          body: Builder(
            builder: (context) => TextButton(
              onPressed: () =>
                  unawaited(showAddBotSheetForHubs(context, controller)),
              child: const Text('open'),
            ),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('open'));
  await tester.pumpAndSettle();
}

Finder _key(String value) => find.byKey(ValueKey(value));

Future<void> _tap(WidgetTester tester, String key) async {
  await tester.ensureVisible(_key(key));
  await tester.pumpAndSettle();
  await tester.tap(_key(key));
  await tester.pumpAndSettle();
}

Future<void> _pasteReply(WidgetTester tester, [String reply = _reply]) async {
  await tester.ensureVisible(_key('add-bot-reply-field'));
  await tester.enterText(_key('add-bot-reply-field'), reply);
  await _tap(tester, 'add-bot-find-btn');
}

List<String> _spyOnClipboard(WidgetTester tester) {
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

Future<void> _shot(WidgetTester tester, String name) async {
  if (_shotsDir.isEmpty) return;
  final boundary = tester.renderObject<RenderRepaintBoundary>(
    find.byKey(_shotKey),
  );
  await tester.runAsync(() async {
    final image = await boundary.toImage(pixelRatio: 2);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    final file = File('$_shotsDir/$name.png');
    await file.create(recursive: true);
    await file.writeAsBytes(bytes!.buffer.asUint8List());
    image.dispose();
  });
}

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    if (_shotsDir.isEmpty) return;
    final manifest = await rootBundle.loadStructuredData<List<dynamic>>(
      'FontManifest.json',
      (text) async => jsonDecode(text) as List<dynamic>,
    );
    for (final entry in manifest.cast<Map<String, dynamic>>()) {
      final loader = FontLoader(entry['family'] as String);
      for (final font in (entry['fonts'] as List).cast<Map<String, dynamic>>()) {
        loader.addFont(rootBundle.load(font['asset'] as String));
      }
      await loader.load();
    }
  });

  setUp(() => SharedPreferences.setMockInitialValues({}));

  test('an answer this app cannot finish is no guide', () {
    expect(BotDiscovery.tryParse({'ok': true}), isNull);
    expect(BotDiscovery.tryParse({'state': 'guide'}), isNull);
    expect(BotDiscovery.tryParse({'state': 'question'}), isNull);
    expect(
      BotDiscovery.tryParse(
        _guide({'headline': 'x', 'action': 'something_new'}),
      ),
      isNull,
    );
    // Registering with no role, or with no step to put the button on.
    expect(
      BotDiscovery.tryParse(_guide({'headline': 'x', 'action': 'register'})),
      isNull,
    );
    expect(
      BotDiscovery.tryParse(
        _guide({
          'headline': 'x',
          'action': 'register',
          'register': {'role': 'muse'},
          'steps': <Object>[],
          'action_step': 0,
        }),
      ),
      isNull,
    );
  });

  testWidgets('asks the bot first and registers what it turns out to be', (
    tester,
  ) async {
    final copies = _spyOnClipboard(tester);
    final hub = _hubThat((_) => _museGuide);
    await _openSheet(tester, hub);

    expect(_key('add-bot-alias-field'), findsNothing);
    await _shot(tester, 'add-bot-1-ask');
    await _tap(tester, 'add-bot-copy-first-text');
    expect(copies.single, _ask['first_text']);

    await _tap(tester, 'add-bot-find-btn');
    expect(find.text('봇이 보낸 답을 먼저 붙여넣어 주세요.'), findsOneWidget);
    expect(hub.asked, hasLength(1));

    await _pasteReply(tester);
    expect(hub.asked.last, {
      'reply': _reply,
      'answers': <String, dynamic>{},
      'lang': 'ko',
    });
    expect(find.text('Muse예요. 글 하나를 붙여넣어 연결해요.'), findsOneWidget);
    expect(hub.created, isNull);
    await _shot(tester, 'add-bot-2-register');

    await tester.enterText(_key('add-bot-guide-name-field'), '뮤즈3');
    await _tap(tester, 'add-bot-guide-register-btn');
    expect(hub.created?['alias'], '뮤즈3');
    expect(hub.created?['role'], 'muse');
    expect(hub.created?['service_config'], {
      'adapter': 'mcp',
      'provider': 'muse',
    });
    expect(_key('connect-mode-chip-cloud'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('without a reply, the person answers one question at a time', (
    tester,
  ) async {
    final hub = _hubThat(
      (body) => (body['answers'] as Map).containsKey('mcp')
          ? _claudeGuide
          : _mcpQuestion,
    );
    await _openSheet(tester, hub);

    await _tap(tester, 'add-bot-no-reply-btn');
    await _shot(tester, 'add-bot-3-product');
    await _tap(tester, 'add-bot-answer-product-');
    expect(hub.asked, hasLength(1));
    await _tap(tester, 'add-bot-answer-surface-web');
    expect(hub.asked.last['answers'], {'surface': 'web'});
    expect(find.text('할 수 있으면 설치 없이 주소 하나로 연결돼요.'), findsOneWidget);
    await _shot(tester, 'add-bot-4-question');
    await _tap(tester, 'add-bot-answer-mcp-yes');
    expect(hub.asked.last['answers'], {'surface': 'web', 'mcp': 'yes'});

    expect(find.text('Claude 앱이에요. 설치할 것은 없어요.'), findsOneWidget);
    expect(find.text('· 허브가 Claude를 먼저 깨울 수는 없어요.'), findsOneWidget);
    expect(_key('add-bot-guide-register-btn'), findsNothing);
    await _shot(tester, 'add-bot-5-connect-in-app');

    await _tap(tester, 'add-bot-restart-btn');
    expect(_key('add-bot-reply-field'), findsOneWidget);
    expect(hub.created, isNull);
  });

  testWidgets('one bot gets a command of its own, without the hub token', (
    tester,
  ) async {
    final copies = _spyOnClipboard(tester);
    final hub = _hubThat((_) => _commandGuide('cli'))..pairingFails = true;
    await _openSheet(tester, hub);
    await _pasteReply(tester);
    expect(_key('add-bot-copy-command-btn'), findsNothing);
    expect(_key('add-bot-own-computer-notice'), findsNothing);

    await tester.ensureVisible(_key('add-bot-guide-name-field'));
    await tester.enterText(_key('add-bot-guide-name-field'), '맥비서');
    await _tap(tester, 'add-bot-make-command-btn');
    expect(_key('add-bot-error'), findsOneWidget);

    // Trying again makes the command, not a second bot.
    hub.pairingFails = false;
    await _tap(tester, 'add-bot-make-command-btn');
    expect(hub.registered, 1);
    expect(hub.created?['alias'], '맥비서');
    expect(hub.created?['role'], 'cli');
    expect(find.textContaining('30분 안에'), findsOneWidget);
    await _shot(tester, 'add-bot-6-one-time-command');
    await _tap(tester, 'add-bot-copy-command-btn');
    expect(copies.single, contains('code-1'));
    expect(copies.single, isNot(contains(_token)));
    expect(find.text('복사했어요'), findsOneWidget);

    await _tap(tester, 'add-bot-remake-command-btn');
    await _tap(tester, 'add-bot-copy-command-btn');
    expect(copies.last, contains('code-2'));
    expect(hub.reconnects, [false, true]);
    expect(hub.registered, 1);
  });

  testWidgets('a host command says whose computer it is for, and hides the token', (
    tester,
  ) async {
    for (final command in ['openbot', 'hermes']) {
      final copies = _spyOnClipboard(tester);
      final hub = _hubThat((_) => _commandGuide(command));
      await _openSheet(tester, hub);
      await _pasteReply(tester);

      await tester.ensureVisible(_key('add-bot-guide-name-field'));
      await tester.enterText(_key('add-bot-guide-name-field'), '맥비서');
      await tester.pumpAndSettle();
      final shown = tester.widget<Text>(_key('add-bot-copy-text-command'));
      expect(shown.data, contains('<YOUR_HUB_TOKEN>'));
      expect(shown.data, isNot(contains(_token)));
      expect(find.textContaining('본인만 쓰는 컴퓨터에서만'), findsOneWidget);
      if (command == 'hermes') await _shot(tester, 'add-bot-8-own-computer');

      await _tap(tester, 'add-bot-copy-command-btn');
      expect(copies.single, contains(_token));
      expect(copies.single, contains('--$command'));
      expect(copies.single, contains("--name '맥비서'"));
      expect(hub.created, isNull);
      await tester.pumpWidget(const SizedBox());
    }
  });

  testWidgets('a hub without a token speaks of no hidden token', (
    tester,
  ) async {
    await _openSheet(
      tester,
      _hubThat((_) => _commandGuide('cli')),
      token: '',
    );
    await _pasteReply(tester);
    final shown = tester.widget<Text>(_key('add-bot-copy-text-command'));
    expect(shown.data, isNot(contains('CLAUDE_PEERS_BROKER_AUTH')));
    expect(_key('add-bot-own-computer-notice'), findsNothing);
  });

  testWidgets('what the hub refuses, or cannot tell, leaves a way on', (
    tester,
  ) async {
    Map<String, Object?>? answer = const {
      'ok': true,
      'state': 'secret',
      'message': '토큰처럼 보이는 글이 있어서 읽지 않았어요.',
    };
    final hub = _hubThat((_) => answer);
    await _openSheet(tester, hub);

    await _pasteReply(tester, 'token: abcdefghijk');
    expect(find.text('토큰처럼 보이는 글이 있어서 읽지 않았어요.'), findsOneWidget);
    expect(_key('add-bot-reply-field'), findsOneWidget);

    answer = null;
    await _pasteReply(tester);
    expect(_key('add-bot-error'), findsOneWidget);

    answer = _unknown;
    await _pasteReply(tester);
    expect(find.text('아직 어떤 봇인지 확실하지 않아요.'), findsOneWidget);
    expect(_key('add-bot-answer-product-Muse'), findsOneWidget);
    expect(_key('add-bot-answer-product-'), findsNothing);

    await _tap(tester, 'add-bot-manual-btn');
    expect(_key('add-bot-alias-field'), findsOneWidget);
    await _tap(tester, 'add-bot-restart-btn');
    expect(_key('add-bot-reply-field'), findsOneWidget);
  });

  testWidgets('a hub that cannot be asked gets the form as before', (
    tester,
  ) async {
    await _openSheet(tester, _FakeHub());
    expect(_key('add-bot-alias-field'), findsOneWidget);
    expect(_key('add-bot-restart-btn'), findsNothing);
    expect(_key('add-bot-manual-btn'), findsNothing);
  });

  testWidgets('every view fits a small phone with large text', (tester) async {
    for (final dark in [false, true]) {
      for (final guide in [
        _museGuide,
        _claudeGuide,
        _commandGuide('cli'),
        _commandGuide('hermes'),
        _mcpQuestion,
        _unknown,
      ]) {
        await _openSheet(
          tester,
          _hubThat((_) => guide),
          size: const Size(360, 640),
          textScale: 1.3,
          dark: dark,
        );
        expect(tester.takeException(), isNull);
        for (final key in [
          'add-bot-copy-first-text',
          'add-bot-find-btn',
          'add-bot-no-reply-btn',
          'add-bot-manual-btn',
        ]) {
          expect(tester.getSize(_key(key)).height, greaterThanOrEqualTo(48));
        }
        await _pasteReply(tester);
        expect(tester.takeException(), isNull);
        if (dark && guide == _museGuide) {
          await _shot(tester, 'add-bot-7-small-dark');
        }
        await tester.pumpWidget(const SizedBox());
      }
    }
  });
}
