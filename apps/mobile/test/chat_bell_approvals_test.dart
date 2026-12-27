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
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Set in CI: each scene is saved there as a PNG for a person to look at.
final String _shotsDir = Platform.environment['JOB_CARD_SHOTS_DIR'] ?? '';
const _shotKey = ValueKey('shot');

const _popover = ValueKey('chat-quick-tools-popover');
const _box = ValueKey('chat-quick-tools-needs-you');
const _first = ValueKey('chat-quick-tools-approval-801');
const _scan = ValueKey('chat-quick-tools-scan-btn');
const _ops = ValueKey('chat-quick-tools-ops-btn');
const _titles = ['이번 주 소식지를 구독자에게 보내기', '제품 사진 새로 올리기', '지난달 방문 기록 지우기'];

String _ago(int minutes) => DateTime.now()
    .toUtc()
    .subtract(Duration(minutes: minutes))
    .toIso8601String();

class _QuietClient extends HubApiClient {
  _QuietClient({required super.baseUrl, required super.token, super.httpClient});

  @override
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) => StreamController<SseEvent>().stream;
}

class _Hub {
  _Hub({this.approvals = 0, int? needsYou, this.room = 'direct:hubbot'})
    : needsYou = needsYou ?? approvals;

  final int approvals;
  final int needsYou;

  /// Room that carries the approval cards.
  final String room;
  final List<String> writes = [];

  late final List<Map<String, dynamic>> _rows = [
    for (var i = 0; i < approvals; i++)
      {
        'id': 801 + i,
        'title': _titles[i],
        'summary': '확인해 주세요',
        'requester_id': 'bot1',
        'requester_alias': '알파',
        'relay_room_id': room,
        'relay_message_id': 700 + i,
        'status': 'pending',
        'created_at': _ago(25),
      },
  ];

  Future<http.Response> _handle(http.Request req) async {
    http.Response json(Object body) => http.Response.bytes(
      utf8.encode(jsonEncode(body)),
      200,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );
    final path = req.url.path;
    if (req.method != 'GET') writes.add('${req.method} $path');
    if (path.endsWith('/api/approvals')) return json({'approvals': _rows});
    if (path.endsWith('/hubbot/briefing')) {
      return json({
        'briefing': {
          'needs_you_count': needsYou,
          'pending_approvals': _rows,
          'mode': 'autonomous',
        },
      });
    }
    if (path.endsWith('/api/messages')) {
      final here = req.url.queryParameters['room_id'] == room;
      return json({
        'messages': [
          if (here)
            for (var i = 0; i < approvals; i++)
              {
                'id': 700 + i,
                'from_id': 'bot1',
                'to_id': 'me1',
                'room_id': room,
                'text': '[승인요청 #${801 + i}] ${_titles[i]}',
                'sent_at': _ago(25 - i),
              },
        ],
        'has_more': false,
      });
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
        'approvals': _rows,
        'hubbot': {
          'id': 'hubbot',
          'name': 'hubbot',
          'display_name': '허브봇',
          'kind': 'hubbot',
          'is_builtin': true,
          'status': 'online',
          'online': true,
          'room_id': 'direct:hubbot',
          'mode': 'autonomous',
          'configured': true,
          'needs_you_count': needsYou,
        },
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

/// Opens HubBot's room and rings the bell.
Future<void> _ring(
  WidgetTester tester,
  _Hub hub, {
  bool dark = true,
  Size size = const Size(390, 760),
  double textScale = 1,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final controller = await hub.connect();
  addTearDown(controller.dispose);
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
        home: ChatRoomScreen(controller: controller, roomId: 'direct:hubbot'),
      ),
    ),
  );
  await _settle(tester);
  await tester.tap(find.byKey(const ValueKey('chat-quick-tools-bell-btn')));
  await _settle(tester);
}

/// The room may keep a small animation running, so no pumpAndSettle.
Future<void> _settle(WidgetTester tester) async {
  for (var i = 0; i < 12; i++) {
    await tester.pump(const Duration(milliseconds: 100));
  }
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
      for (final (name, count) in [('one', 1), ('three', 3), ('empty', 0)]) {
        testWidgets('$name ($theme)', (tester) async {
          await _ring(tester, _Hub(approvals: count), dark: dark);
          await _shot(tester, 'bell-$name-$theme');
          expect(tester.takeException(), isNull);
        });
      }
    }
  });

  group('bell window', () {
    testWidgets('the approval comes first, with the only filled button', (
      tester,
    ) async {
      await _ring(tester, _Hub(approvals: 1));
      double top(Key key) => tester.getTopLeft(find.byKey(key)).dy;
      expect(find.text('확인 필요 1건'), findsWidgets);
      expect(_in(_first, find.text(_titles[0])), findsOneWidget);
      expect(top(_first), lessThan(top(_scan)));
      expect(top(_scan), top(_ops));
      expect(_in(_popover, find.text('열기')), findsOneWidget);
      expect(find.text('승인·멈춤 작업이 기다리고 있습니다.'), findsNothing);
      expect(tester.getSize(find.byKey(_first)).height, greaterThanOrEqualTo(48));
    });

    testWidgets('in the same room it closes the window and stays there', (
      tester,
    ) async {
      final hub = _Hub(approvals: 1);
      await _ring(tester, hub);
      await tester.tap(find.byKey(_first));
      await _settle(tester);
      expect(find.byKey(_popover), findsNothing);
      expect(find.byType(ChatRoomScreen), findsOneWidget);
      expect(hub.writes.where((w) => w.contains('approval')), isEmpty);
    });

    testWidgets('in another room it opens that room on the approval', (
      tester,
    ) async {
      final hub = _Hub(approvals: 1, room: 'direct:bot1');
      await _ring(tester, hub);
      await tester.tap(find.byKey(_first));
      await _settle(tester);
      final room = tester.widget<ChatRoomScreen>(
        find.byType(ChatRoomScreen).last,
      );
      expect(room.roomId, 'direct:bot1');
      expect(room.initialApprovalId, 801);
      expect(hub.writes.where((w) => w.contains('approval')), isEmpty);
    });

    testWidgets('shows two, and the ops sheet has the rest', (tester) async {
      await _ring(tester, _Hub(approvals: 3));
      expect(_in(_popover, find.text('열기')), findsNWidgets(2));
      final more = find.text('승인 1건 더 보기');
      await tester.ensureVisible(more);
      await tester.tap(more);
      await _settle(tester);
      expect(find.byType(HubBotOpsSheet), findsOneWidget);
      for (final id in [801, 802, 803]) {
        expect(
          find.byKey(ValueKey('hubbot-ops-approval-item-$id')),
          findsOneWidget,
        );
      }
    });

    testWidgets('is calm and says so when nothing waits', (tester) async {
      await _ring(tester, _Hub());
      expect(_in(_box, find.text('확인 필요 없음')), findsOneWidget);
      expect(_in(_popover, find.text('열기')), findsNothing);
      expect(find.text('승인·멈춤 작업이 기다리고 있습니다.'), findsNothing);
      final box = tester.widget<Container>(_in(_box, find.byType(Container)).first);
      expect(box.decoration, isNull);
    });

    testWidgets('other things to look at keep their own line', (tester) async {
      await _ring(tester, _Hub(needsYou: 2));
      expect(_in(_box, find.text('확인 필요 2건')), findsOneWidget);
      expect(find.text('승인·멈춤 작업이 기다리고 있습니다.'), findsOneWidget);
      expect(_in(_popover, find.text('열기')), findsNothing);
    });

    for (final dark in [true, false]) {
      testWidgets('meets AA contrast (${dark ? 'dark' : 'light'})', (
        tester,
      ) async {
        await _ring(tester, _Hub(approvals: 1), dark: dark);
        final row = tester.widget<Material>(
          find
              .ancestor(of: find.byKey(_first), matching: find.byType(Material))
              .first,
        );
        final rowBg = row.color!;
        expect(rowBg.a, 1.0);
        final open = _in(_first, find.text('열기'));
        final pill = tester.widget<DecoratedBox>(
          find.ancestor(of: open, matching: find.byType(DecoratedBox)).first,
        );
        final pillBg = (pill.decoration as BoxDecoration).color!;
        expect(
          _contrast(tester.widget<Text>(open).style!.color!, pillBg),
          greaterThan(4.5),
        );
        expect(_contrast(pillBg, rowBg), greaterThan(3));
        final by = tester.widget<Text>(_in(_first, find.text('알파')));
        expect(_contrast(by.style!.color!, rowBg), greaterThan(4.5));
      });

      testWidgets('fits 360x640 at 1.3x (${dark ? 'dark' : 'light'})', (
        tester,
      ) async {
        await _ring(
          tester,
          _Hub(approvals: 3),
          dark: dark,
          size: const Size(360, 640),
          textScale: 1.3,
        );
        expect(tester.takeException(), isNull);
        expect(tester.getRect(find.byKey(_popover)).bottom, lessThanOrEqualTo(640));
        const footer = ValueKey('chat-quick-tools-settings-btn');
        await tester.ensureVisible(find.byKey(footer));
        await tester.pump();
        expect(tester.getRect(find.byKey(footer)).bottom, lessThanOrEqualTo(640));
        expect(tester.takeException(), isNull);
      });
    }
  });
}
