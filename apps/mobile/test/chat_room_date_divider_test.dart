import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:intl/intl.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

class _DateFakeHub {
  _DateFakeHub({
    List<Map<String, dynamic>>? messages,
    List<Map<String, dynamic>>? rooms,
  }) : messages =
           messages ??
           [
             {
               'id': 1,
               'from_id': 'b1',
               'from_alias': '운영봇',
               'to_id': 'me1',
               'room_id': 'direct:b1',
               'text': '첫 번째 메시지입니다.',
               'sent_at': '2026-12-09T01:00:00Z',
               'delivered': 1,
             },
           ],
       rooms =
           rooms ??
           [
             {
               'id': 'grp:ops',
               'name': '운영 점검 그룹방',
               'members': ['b1', 'b2'],
             },
           ];

  final List<StreamController<List<int>>> _sse = [];
  final List<Map<String, dynamic>> messages;
  final List<Map<String, dynamic>> rooms;
  final List<Map<String, dynamic>> createdTasks = [];
  int nextMsgId = 900;
  int nextTaskId = 100;

  http.StreamedResponse _jsonResp(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
      final rawBody = await bodyStream.bytesToString();
      Map<String, dynamic> decoded = {};
      if (rawBody.trim().isNotEmpty) {
        try {
          final obj = jsonDecode(rawBody);
          if (obj is Map<String, dynamic>) decoded = obj;
        } catch (_) {}
      }
      final p = req.url.path;

      if (p.endsWith('/api/stream')) {
        final ctrl = StreamController<List<int>>();
        _sse.add(ctrl);
        return http.StreamedResponse(
          ctrl.stream,
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }

      if (p.endsWith('/api/snapshot')) {
        return _jsonResp({
          'peers': [
            {
              'id': 'me1',
              'alias': 'CEO',
              'role': 'human',
              'status': 'online',
            },
            {
              'id': 'b1',
              'alias': '운영봇',
              'display_name': '운영봇',
              'role': 'openbot',
              'status': 'online',
            },
            {
              'id': 'b2',
              'alias': '리서치봇',
              'display_name': '리서치봇',
              'role': 'openbot',
              'status': 'online',
            },
          ],
          'recent_messages': messages,
          'rooms': rooms,
          'tasks': const [],
          'task_counts': const {},
        });
      }

      if (p.endsWith('/api/messages') && req.method == 'GET') {
        final roomParam = req.url.queryParameters['room_id'];
        final filtered =
            roomParam == null || roomParam.isEmpty || roomParam == 'history'
            ? messages
            : messages.where((m) => m['room_id'] == roomParam).toList();
        return _jsonResp({'messages': filtered, 'has_more': false});
      }

      if (p.endsWith('/api/messages') && req.method == 'POST') {
        final id = nextMsgId++;
        messages.add({
          'id': id,
          'from_id': decoded['from_id'] ?? 'me1',
          'from_alias': 'CEO',
          'to_id': decoded['to_id'] ?? 'b1',
          'room_id': decoded['room_id'] ?? 'direct:b1',
          'text': decoded['text'] ?? '',
          'reply_to_id': decoded['reply_to_id'],
          'sent_at': '2026-12-09T03:00:00Z',
          'delivered': 1,
        });
        return _jsonResp({'ok': true, 'id': id});
      }

      if (p.endsWith('/api/messages/ack') && req.method == 'POST') {
        return _jsonResp({'ok': true});
      }

      if (p.endsWith('/api/tasks') && req.method == 'GET') {
        return _jsonResp({'tasks': createdTasks, 'counts': const {}});
      }

      if (p.endsWith('/api/tasks') && req.method == 'POST') {
        final taskId = nextTaskId++;
        final task = {
          'id': taskId,
          'title': decoded['title'] ?? '',
          'description': decoded['description'] ?? '',
          'status': 'todo',
          'priority': decoded['priority'] ?? 'normal',
          'assignees': decoded['assignees'] ?? const [],
          'room_id': decoded['room_id'],
          'source_message_id': decoded['source_message_id'],
          'created_at': '2026-12-09T03:05:00Z',
          'updated_at': '2026-12-09T03:05:00Z',
        };
        createdTasks.add(task);
        return _jsonResp({'ok': true, 'task': task});
      }

      if (p.endsWith('/api/voice/config')) {
        return _jsonResp({'livekit_enabled': false});
      }

      if (p.endsWith('/api/version')) {
        return _jsonResp({
          'server_version': kAppVersion,
          'app_version': kAppVersion,
          'update_available': false,
        });
      }

      return _jsonResp({});
    });

    return HubApiClient(
      baseUrl: profile.url,
      token: profile.token,
      httpClient: mock,
    );
  }

  Future<void> dispose() async {
    for (final c in _sse) {
      if (!c.isClosed) await c.close();
    }
  }
}

Future<HubController> _createDateController(
  _DateFakeHub fake, {
  AppLanguage language = AppLanguage.ko,
  Map<String, Object> initialPrefs = const {},
}) async {
  SharedPreferences.setMockInitialValues({
    'peers_bridge.language.v1': language == AppLanguage.en ? 'en' : 'ko',
    ...initialPrefs,
  });
  final controller = HubController(
    enableNotifications: false,
    reconnectDelays: const [Duration(milliseconds: 20)],
    maxReconnectAttempts: 1,
    clientFactory: fake.buildClient,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Test Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}
double _relativeLuminance(Color c) {
  double lin(double channel) => channel <= 0.03928
      ? channel / 12.92
      : math.pow((channel + 0.055) / 1.055, 2.4).toDouble();
  return 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.7222 * lin(c.b);
}

double _contrastRatio(Color fg, Color bg) {
  final blendedFg = Color.alphaBlend(fg, bg);
  final l1 = _relativeLuminance(blendedFg);
  final l2 = _relativeLuminance(bg);
  final lighter = math.max(l1, l2);
  final darker = math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

String _koLabel(DateTime dt, DateTime now) {
  const weekdays = ['월', '화', '수', '목', '금', '토', '일'];
  final wd = weekdays[(dt.weekday - 1).clamp(0, 6)];
  bool same(DateTime a, DateTime b) =>
      a.year == b.year && a.month == b.month && a.day == b.day;
  final yest = DateTime(now.year, now.month, now.day - 1);
  if (same(dt, now)) return '오늘 · ${dt.month}월 ${dt.day}일 ($wd)';
  if (same(dt, yest)) return '어제 · ${dt.month}월 ${dt.day}일 ($wd)';
  return '${dt.year}년 ${dt.month}월 ${dt.day}일 ($wd)';
}

String _enLabel(DateTime dt, DateTime now) {
  bool same(DateTime a, DateTime b) =>
      a.year == b.year && a.month == b.month && a.day == b.day;
  final yest = DateTime(now.year, now.month, now.day - 1);
  if (same(dt, now)) {
    return 'Today · ${DateFormat('EEE, MMM d').format(dt)}';
  }
  if (same(dt, yest)) {
    return 'Yesterday · ${DateFormat('EEE, MMM d').format(dt)}';
  }
  return DateFormat('EEE, MMM d, y').format(dt);
}

List<Map<String, dynamic>> _dayMessages({
  required int startId,
  required DateTime day,
  required int count,
  required String tag,
}) {
  final out = <Map<String, dynamic>>[];
  for (var i = 0; i < count; i++) {
    out.add({
      'id': startId + i,
      'from_id': i.isEven ? 'b1' : 'me1',
      'from_alias': i.isEven ? '운영봇' : 'CEO',
      'to_id': i.isEven ? 'me1' : 'b1',
      'room_id': 'direct:b1',
      'text': '$tag 메시지 #${i + 1}',
      'sent_at': day.add(Duration(minutes: i * 2)).toIso8601String(),
      'delivered': 1,
    });
  }
  return out;
}

Future<void> _pumpChat(
  WidgetTester tester,
  HubController controller, {
  required ThemeData theme,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      theme: theme,
      home: ChatRoomScreen(controller: controller, roomId: 'direct:b1'),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Relative day labels (web chatDayLabel parity)', () {
    testWidgets('Korean today / yesterday / older labels', (tester) async {
      final now = DateTime.now();
      final today = DateTime(now.year, now.month, now.day, 9);
      final yesterday = DateTime(now.year, now.month, now.day - 1, 9);
      final older = DateTime(now.year - 1, 12, 9, 9);
      final fake = _DateFakeHub(
        messages: [
          ..._dayMessages(startId: 1, day: older, count: 1, tag: '작년'),
          ..._dayMessages(startId: 2, day: yesterday, count: 1, tag: '어제'),
          ..._dayMessages(startId: 3, day: today, count: 1, tag: '오늘'),
        ],
      );
      final controller = await _createDateController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });
      await _pumpChat(tester, controller, theme: buildLightTheme());

      expect(
        find.descendant(
          of: find.byKey(const ValueKey('date-pill-chip-3')),
          matching: find.text(_koLabel(today, now)),
        ),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('date-pill-chip-2')),
          matching: find.text(_koLabel(yesterday, now)),
        ),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('date-pill-chip-1')),
          matching: find.text(_koLabel(older, now)),
        ),
        findsOneWidget,
      );
    });

    testWidgets('English Today / Yesterday / older labels', (tester) async {
      final now = DateTime.now();
      final today = DateTime(now.year, now.month, now.day, 9);
      final yesterday = DateTime(now.year, now.month, now.day - 1, 9);
      final older = DateTime(now.year - 1, 12, 9, 9);
      final fake = _DateFakeHub(
        messages: [
          ..._dayMessages(startId: 1, day: older, count: 1, tag: 'older'),
          ..._dayMessages(startId: 2, day: yesterday, count: 1, tag: 'yest'),
          ..._dayMessages(startId: 3, day: today, count: 1, tag: 'today'),
        ],
      );
      final controller = await _createDateController(
        fake,
        language: AppLanguage.en,
      );
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });
      await _pumpChat(tester, controller, theme: buildLightTheme());

      expect(
        find.descendant(
          of: find.byKey(const ValueKey('date-pill-chip-3')),
          matching: find.text(_enLabel(today, now)),
        ),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('date-pill-chip-2')),
          matching: find.text(_enLabel(yesterday, now)),
        ),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('date-pill-chip-1')),
          matching: find.text(_enLabel(older, now)),
        ),
        findsOneWidget,
      );
    });
  });

  group('Sticky top date pill', () {
    testWidgets(
      'multi-day room scrolling updates sticky label and tap opens jump-to-date sheet',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(() {
          tester.view.resetPhysicalSize();
          tester.view.resetDevicePixelRatio();
        });
        final now = DateTime.now();
        final day1 = DateTime(now.year, now.month, now.day - 3, 9);
        final day2 = DateTime(now.year, now.month, now.day - 2, 9);
        final day3 = DateTime(now.year, now.month, now.day - 1, 9);
        final fake = _DateFakeHub(
          messages: [
            ..._dayMessages(startId: 1, day: day1, count: 18, tag: 'D1'),
            ..._dayMessages(startId: 100, day: day2, count: 18, tag: 'D2'),
            ..._dayMessages(startId: 200, day: day3, count: 18, tag: 'D3'),
          ],
        );
        final controller = await _createDateController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });
        await _pumpChat(tester, controller, theme: buildLightTheme());

        final sticky = find.byKey(const ValueKey('sticky-date-pill'));
        final chip = find.byKey(const ValueKey('sticky-date-pill-chip'));
        // At bottom, the last day's inline pill is off-screen -> sticky visible.
        expect(sticky.hitTestable(), findsOneWidget);
        expect(
          find.descendant(of: chip, matching: find.text(_koLabel(day3, now))),
          findsOneWidget,
        );

        // Scroll up into day 2: sticky follows the topmost visible message's day.
        final listFinder = find.byType(ListView).first;
        var foundDay2 = false;
        for (var i = 0; i < 12 && !foundDay2; i++) {
          await tester.drag(listFinder, const Offset(0, 260));
          await tester.pumpAndSettle();
          foundDay2 = find
              .descendant(of: chip, matching: find.text(_koLabel(day2, now)))
              .evaluate()
              .isNotEmpty;
        }
        expect(foundDay2, isTrue, reason: 'sticky pill should show day 2');
        expect(sticky.hitTestable(), findsOneWidget);

        // Scroll further up into day 1.
        var foundDay1 = false;
        for (var i = 0; i < 12 && !foundDay1; i++) {
          await tester.drag(listFinder, const Offset(0, 260));
          await tester.pumpAndSettle();
          foundDay1 = find
              .descendant(of: chip, matching: find.text(_koLabel(day1, now)))
              .evaluate()
              .isNotEmpty;
        }
        expect(foundDay1, isTrue, reason: 'sticky pill should show day 1');

        // Tap sticky pill opens the same jump-to-date sheet; 3 dates newest-first.
        expect(tester.getSize(sticky).height, greaterThanOrEqualTo(48.0));
        expect(tester.getSize(chip).height, greaterThanOrEqualTo(32.0));
        await tester.tap(sticky.hitTestable());
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('jump-to-date-sheet')), findsOneWidget);
        expect(find.byKey(const ValueKey('jump-date-item-200')), findsOneWidget);
        expect(find.byKey(const ValueKey('jump-date-item-100')), findsOneWidget);
        expect(find.byKey(const ValueKey('jump-date-item-1')), findsOneWidget);
      },
    );

    testWidgets(
      'docked slot sits above the list, waits 64dp, never shifts or flickers',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        tester.platformDispatcher.textScaleFactorTestValue = 1.3;
        addTearDown(() {
          tester.view.resetPhysicalSize();
          tester.view.resetDevicePixelRatio();
          tester.platformDispatcher.clearTextScaleFactorTestValue();
        });
        final now = DateTime.now();
        final day1 = DateTime(now.year, now.month, now.day - 2, 9);
        final day2 = DateTime(now.year, now.month, now.day - 1, 9);
        final fake = _DateFakeHub(
          messages: [
            ..._dayMessages(startId: 1, day: day1, count: 16, tag: 'A'),
            ..._dayMessages(startId: 100, day: day2, count: 16, tag: 'B'),
          ],
        );
        final controller = await _createDateController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });
        await _pumpChat(tester, controller, theme: buildLightTheme());

        final sticky = find.byKey(const ValueKey('sticky-date-pill'));
        final slot = find.byKey(const ValueKey('sticky-date-slot'));
        final list = find.byType(ListView).first;
        final position = tester.widget<ListView>(list).controller!.position;

        // Opened at the bottom: floating centered pill at the top of the list,
        // transparent on left/right sides (narrower than viewport), still pinned to bottom.
        expect(sticky.hitTestable(), findsOneWidget);
        final listRect = tester.getRect(list);
        final slotRect = tester.getRect(slot);
        expect(slotRect.top, closeTo(listRect.top, 0.5));
        expect(slotRect.width, lessThan(listRect.width));
        // Transparent left/right margins must NOT intercept taps or block messages.
        expect(slotRect.left, greaterThan(listRect.left));
        expect(slotRect.right, lessThan(listRect.right));
        expect(position.pixels, closeTo(position.maxScrollExtent, 0.5));

        // At the very top the inline pill is visible: no slot.
        position.jumpTo(0);
        await tester.pumpAndSettle();
        expect(sticky, findsNothing);
        expect(slot, findsNothing);
        final collapsedTop = tester.getRect(list).top;

        // Partially scrolled past (< 64dp): still hidden.
        position.jumpTo(60);
        await tester.pumpAndSettle();
        expect(sticky, findsNothing);

        // Fully past: floating pill appears WITHOUT resizing/shifting the list.
        final probe = find.byKey(const ValueKey('date-pill-1'));
        final before = tester.getTopLeft(probe).dy - (80 - 60);
        position.jumpTo(80);
        await tester.pumpAndSettle();
        expect(sticky.hitTestable(), findsOneWidget);
        expect(tester.getRect(list).top, collapsedTop);
        expect(tester.getTopLeft(probe).dy, closeTo(before, 0.5));

        // Sweep across the day boundary: every frame settles (no show/hide
        // loop) and list top never jumps.
        position.jumpTo(0);
        await tester.pumpAndSettle();
        for (var i = 0; i < 200; i++) {
          if (position.pixels >= position.maxScrollExtent) break;
          await tester.drag(list, const Offset(0, -24));
          await tester.pumpAndSettle();
          if (slot.evaluate().isNotEmpty) {
            expect(tester.getRect(slot).top, closeTo(collapsedTop, 0.5));
            expect(tester.getRect(list).top, collapsedTop);
          }
        }
        expect(sticky.hitTestable(), findsOneWidget);
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      '360x640 light & dark render without overflow and meet AA contrast',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(() {
          tester.view.resetPhysicalSize();
          tester.view.resetDevicePixelRatio();
        });
        final now = DateTime.now();
        final day1 = DateTime(now.year, now.month, now.day - 2, 9);
        final day2 = DateTime(now.year, now.month, now.day - 1, 9);
        final fake = _DateFakeHub(
          messages: [
            ..._dayMessages(startId: 1, day: day1, count: 16, tag: 'A'),
            ..._dayMessages(startId: 100, day: day2, count: 16, tag: 'B'),
          ],
        );
        final controller = await _createDateController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        for (final entry in [
          (name: 'light', theme: buildLightTheme()),
          (name: 'dark', theme: buildDarkTheme()),
        ]) {
          await _pumpChat(tester, controller, theme: entry.theme);
          expect(tester.takeException(), isNull);
          final sticky = find.byKey(const ValueKey('sticky-date-pill'));
          expect(sticky.hitTestable(), findsOneWidget);
          final chip = find.byKey(const ValueKey('sticky-date-pill-chip'));
          final chipBg =
              (tester.widget<Container>(chip).decoration! as BoxDecoration)
                  .color!;
          final chipText = tester.widget<Text>(
            find.descendant(of: chip, matching: find.byType(Text)),
          );
          expect(
            _contrastRatio(chipText.style!.color!, chipBg),
            greaterThanOrEqualTo(4.5),
            reason: '${entry.name} sticky date pill contrast',
          );
          expect(
            chipText.data,
            _koLabel(day2, now),
            reason: '${entry.name} sticky label',
          );
          // Tear down between theme passes so the controller can re-init.
          await tester.pumpWidget(const SizedBox.shrink());
          await tester.pumpAndSettle();
        }
      },
    );
  });
}
