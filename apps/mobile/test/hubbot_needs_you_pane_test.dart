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
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/hubbot_ops_sheet.dart';
import 'package:peers_bridge_mobile/screens/hubbot_settings_sheet.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Set in CI: each scene is saved there as a PNG for a person to look at.
final String _shotsDir = Platform.environment['JOB_CARD_SHOTS_DIR'] ?? '';
const _shotKey = ValueKey('shot');

const _approval = ValueKey('hubbot-ops-approval-item-801');
const _watched = ValueKey('hubbot-ops-stalled-item-41');
const _scan = ValueKey('hubbot-ops-scan-btn');
const _missions = ValueKey('hubbot-ops-needs-you-missions-btn');
const _summary = ValueKey('hubbot-ops-needs-you-summary');

Map<String, dynamic> _briefing({
  bool approvals = true,
  String mode = 'autonomous',
}) => <String, dynamic>{
  'summary': approvals
      ? '지금 확인 필요 1건 — 승인 대기 1건 · 허브봇 감시 2건'
      : '지금 사람이 확인할 승인 건은 없습니다. (허브봇 자율 감시: 멈춤 의심 업무 2건)',
  'needs_you_count': approvals ? 1 : 0,
  'pending_approvals': [
    if (approvals)
      {
        'id': 801,
        'title': '이번 주 소식지를 구독자에게 보내기',
        'peer_id': 'bot1',
        'peer_name': '알파',
        'room_id': 'direct:bot1',
        'age_minutes': 25,
      },
  ],
  'stalled_tasks': [
    {
      'id': 41,
      'title': '제품 사진 정리와 설명 다시 쓰기',
      'room_id': 'task:41',
      'assignee_names': ['베타'],
      'idle_minutes': 40,
    },
    {
      'id': 42,
      'title': '지난달 방문 기록 모으기',
      'room_id': 'task:42',
      'assignee_names': ['감마'],
      'idle_minutes': 55,
    },
  ],
  'degraded_bots': ['델타 응답 느림'],
  'idle_bots': <String>[],
  'ops_watch_count': 2,
  'mode': mode,
};

class _QuietClient extends HubApiClient {
  _QuietClient({required super.baseUrl, required super.token, super.httpClient});

  @override
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) => StreamController<SseEvent>().stream;
}

class _Hub {
  _Hub(this.briefing);

  final Map<String, dynamic> briefing;
  final List<String> writes = [];

  Future<http.Response> _handle(http.Request req) async {
    http.Response json(Object body) => http.Response.bytes(
      utf8.encode(jsonEncode(body)),
      200,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );
    final path = req.url.path;
    if (req.method != 'GET') writes.add('${req.method} $path');
    final approvals = [
      for (final item in briefing['pending_approvals'] as List)
        {
          'id': (item as Map)['id'],
          'title': item['title'],
          'requester_id': 'bot1',
          'requester_alias': '알파',
          'source_room_id': 'direct:bot1',
          'status': 'pending',
          'created_at': DateTime.now().toUtc().toIso8601String(),
        },
    ];
    if (path.endsWith('/hubbot/briefing')) return json({'briefing': briefing});
    if (path.endsWith('/hubbot/config')) {
      return json({
        'configured': true,
        'mode': 'autonomous',
        'provider': 'openai',
        'auth_type': 'api_key',
        'model': 'sample',
      });
    }
    if (path.endsWith('/api/approvals')) return json({'approvals': approvals});
    if (path.endsWith('/api/messages')) {
      return json({'messages': <Object>[], 'has_more': false});
    }
    if (path.endsWith('/api/snapshot')) {
      return json({
        'peers': [
          {'id': 'me1', 'alias': '나', 'role': 'human', 'status': 'online'},
          {'id': 'bot1', 'alias': '알파', 'role': 'peer', 'status': 'online'},
        ],
        'rooms': <Object>[],
        'recent_messages': <Object>[],
        'tasks': <Object>[],
        'task_counts': <String, Object>{},
        'approvals': approvals,
      });
    }
    return json(<String, Object>{});
  }

  Future<HubController> connect() async {
    SharedPreferences.setMockInitialValues({
      'peers_bridge.language.v1': 'ko',
      'peers_bridge.github_star_state.v1': 'starred',
    });
    final controller = HubController(
      enableNotifications: false,
      defaultLanguage: AppLanguage.ko,
      clientFactory: (profile) => _QuietClient(
        baseUrl: profile.url,
        token: profile.token,
        httpClient: MockClient(_handle),
      ),
    );
    await controller.init();
    await controller.addAndActivateHub(
      name: '시험 허브',
      url: 'https://hub.example.test',
      token: 'tok',
    );
    return controller;
  }
}

/// Opens the sheet the way the app does, over a plain page.
Future<List<(String, int?)>> _open(
  WidgetTester tester,
  _Hub hub, {
  bool dark = true,
  Size size = const Size(390, 760),
  double textScale = 1,
  Future<void> Function(BuildContext, HubController)? show,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final controller = await hub.connect();
  addTearDown(controller.dispose);
  final opened = <(String, int?)>[];
  await tester.pumpWidget(
    RepaintBoundary(
      key: _shotKey,
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: buildLightTheme(),
        darkTheme: buildDarkTheme(),
        themeMode: dark ? ThemeMode.dark : ThemeMode.light,
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: Scaffold(
          body: Builder(
            builder: (context) => TextButton(
              onPressed: () => unawaited(
                show != null
                    ? show(context, controller)
                    : showHubBotOpsSheet(
                        context,
                        controller,
                        onOpenRoom: (roomId, {approvalId}) =>
                            opened.add((roomId, approvalId)),
                      ),
              ),
              child: const Text('open'),
            ),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('open'));
  await tester.pumpAndSettle();
  return opened;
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

Finder _in(Key key, Finder matching) =>
    find.descendant(of: find.byKey(key), matching: matching);

double _contrast(Color fg, Color bg) {
  final a = Color.alphaBlend(fg, bg).computeLuminance() + 0.05;
  final b = bg.computeLuminance() + 0.05;
  return a > b ? a / b : b / a;
}

Material _rowMaterial(WidgetTester tester, Key key) => tester.widget<Material>(
  find.ancestor(of: find.byKey(key), matching: find.byType(Material)).first,
);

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

  group('scenes', () {
    for (final dark in [true, false]) {
      final theme = dark ? 'dark' : 'light';
      testWidgets('one approval, two watched ($theme)', (tester) async {
        await _open(tester, _Hub(_briefing()), dark: dark);
        await _shot(tester, 'needs-you-$theme');
        expect(tester.takeException(), isNull);
      });
      testWidgets('nothing waits ($theme)', (tester) async {
        await _open(tester, _Hub(_briefing(approvals: false)), dark: dark);
        await _shot(tester, 'needs-you-empty-$theme');
        expect(tester.takeException(), isNull);
      });
    }
  });

  group('확인 필요', () {
    testWidgets('the approval comes first and holds the only filled button', (
      tester,
    ) async {
      await _open(tester, _Hub(_briefing()));
      double top(Key key) => tester.getTopLeft(find.byKey(key)).dy;
      expect(top(_summary), lessThan(top(_approval)));
      expect(top(_approval), lessThan(top(_scan)));
      expect(top(_scan), lessThan(top(_watched)));
      expect(find.byType(FilledButton), findsNothing);
      expect(tester.widget(find.byKey(_scan)), isA<OutlinedButton>());
      expect(tester.widget(find.byKey(_missions)), isA<OutlinedButton>());
      expect(find.text('열기'), findsOneWidget);
      expect(_in(_approval, find.text('열기')), findsOneWidget);
    });

    testWidgets('the summary is text: no surface, nothing said twice', (
      tester,
    ) async {
      final opened = await _open(tester, _Hub(_briefing()));
      for (final type in [Container, DecoratedBox, InkWell, Icon]) {
        expect(_in(_summary, find.byType(type)), findsNothing);
      }
      expect(find.text('지금 확인 필요 1건'), findsOneWidget);
      expect(find.text('승인 대기 1건 · 허브봇 감시 2건'), findsOneWidget);
      await tester.tap(find.byKey(_summary), warnIfMissed: false);
      await tester.pumpAndSettle();
      expect(opened, isEmpty);
      expect(find.byType(HubBotOpsSheet), findsOneWidget);
    });

    testWidgets('watched rows look unlike the approval but still open', (
      tester,
    ) async {
      final hub = _Hub(_briefing());
      final opened = await _open(tester, hub);
      expect(_rowMaterial(tester, _watched).type, MaterialType.transparency);
      expect(_rowMaterial(tester, _approval).color!.a, greaterThan(0));
      expect(_in(_watched, find.text('열기')), findsNothing);
      expect(
        _in(_watched, find.byIcon(Icons.chevron_right_rounded)),
        findsOneWidget,
      );
      expect(find.textContaining('지금 하실 일은 없습니다'), findsOneWidget);
      await tester.ensureVisible(find.byKey(_watched));
      await tester.tap(find.byKey(_watched));
      await tester.pumpAndSettle();
      expect(opened, [('task:41', null)]);
      expect(hub.writes.where((w) => w.contains('approval')), isEmpty);
    });

    testWidgets('a tap anywhere on the approval opens it and decides nothing', (
      tester,
    ) async {
      final hub = _Hub(_briefing());
      final opened = await _open(tester, hub);
      await tester.tapAt(
        tester.getTopLeft(find.byKey(_approval)) + const Offset(20, 20),
      );
      await tester.pumpAndSettle();
      expect(opened, [('direct:bot1', 801)]);
      expect(hub.writes.where((w) => w.contains('approval')), isEmpty);
    });

    testWidgets('without approvals nothing asks to be pressed', (tester) async {
      await _open(tester, _Hub(_briefing(approvals: false)));
      expect(find.text('지금 확인하실 일이 없습니다.'), findsOneWidget);
      expect(find.text('열기'), findsNothing);
      expect(find.byType(FilledButton), findsNothing);
      expect(tester.widget(find.byKey(_scan)), isA<OutlinedButton>());
    });

    testWidgets('a hub without a brain leaves stalled tasks to the user', (
      tester,
    ) async {
      final hub = _Hub(_briefing(approvals: false, mode: 'builtin_stage1'));
      await _open(tester, hub);
      expect(find.text('멈춘 작업 · 2'), findsOneWidget);
      expect(find.textContaining('허브봇 감시 중인'), findsNothing);
      expect(_in(_watched, find.text('열기')), findsOneWidget);
    });

    for (final dark in [true, false]) {
      testWidgets('meets AA contrast (${dark ? 'dark' : 'light'})', (
        tester,
      ) async {
        await _open(tester, _Hub(_briefing()), dark: dark);
        final cs = (dark ? buildDarkTheme() : buildLightTheme()).colorScheme;
        final row = _rowMaterial(tester, _approval);
        final rowBg = Color.alphaBlend(row.color!, cs.surface);
        final open = tester.widget<Text>(_in(_approval, find.text('열기')));
        final pill = tester.widget<DecoratedBox>(
          find
              .ancestor(
                of: _in(_approval, find.text('열기')),
                matching: find.byType(DecoratedBox),
              )
              .first,
        );
        final pillBg = (pill.decoration as BoxDecoration).color!;
        expect(_contrast(open.style!.color!, pillBg), greaterThan(4.5));
        // The button and the outline have to stand out from what is around.
        expect(_contrast(pillBg, rowBg), greaterThan(3));
        final side = (row.shape! as RoundedRectangleBorder).side.color;
        expect(_contrast(side, cs.surface), greaterThan(3));
        final by = tester.widget<Text>(find.text('알파 · 25분 전'));
        expect(_contrast(by.style!.color!, rowBg), greaterThan(4.5));
        final watcher = tester.widget<Text>(find.text('베타'));
        expect(_contrast(watcher.style!.color!, cs.surface), greaterThan(4.5));
        final chevron = tester.widget<Icon>(
          _in(_watched, find.byIcon(Icons.chevron_right_rounded)),
        );
        expect(_contrast(chevron.color!, cs.surface), greaterThan(3));
      });

      testWidgets('fits 360x640 at 1.3x (${dark ? 'dark' : 'light'})', (
        tester,
      ) async {
        await _open(
          tester,
          _Hub(_briefing()),
          dark: dark,
          size: const Size(360, 640),
          textScale: 1.3,
        );
        expect(tester.takeException(), isNull);
        for (final key in [_approval, _watched, _scan]) {
          await tester.ensureVisible(find.byKey(key));
          await tester.pumpAndSettle();
          expect(tester.getSize(find.byKey(key)).height, greaterThanOrEqualTo(48));
        }
        expect(tester.takeException(), isNull);
      });
    }

    testWidgets('opened from the settings, the approval leads to its room', (
      tester,
    ) async {
      final hub = _Hub(_briefing());
      await _open(tester, hub, show: showHubBotSettingsSheet);
      Future<void> tapKey(String key) async {
        await tester.ensureVisible(find.byKey(ValueKey(key)));
        await tester.pump();
        await tester.tap(find.byKey(ValueKey(key)));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
      }

      await tapKey('hubbot-settings-tab-ops');
      await tapKey('hubbot-open-ops-center-btn');
      await tapKey('hubbot-ops-approval-item-801');
      final room = tester.widget<ChatRoomScreen>(find.byType(ChatRoomScreen));
      expect(room.roomId, 'direct:bot1');
      expect(room.initialApprovalId, 801);
      expect(find.byType(HubBotOpsSheet), findsNothing);
      expect(find.byType(HubBotSettingsSheet), findsNothing);
      expect(hub.writes.where((w) => w.contains('approval')), isEmpty);
    });
  });
}
