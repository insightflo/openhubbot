import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart' show RenderAnimatedOpacity;
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/screens/home_shell.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Fake hub backing the CEO shell/chats polish tests: 2 done task rooms,
/// 1 in-progress task room, 1 group room, a builtin HubBot, and a CEO inbox
/// wire payload so `inboxActionCount > 0`.
class _FakePolishHub {
  _FakePolishHub({Set<String>? hiddenRoomIds})
    : hiddenRoomIds = hiddenRoomIds ?? <String>{};

  final List<StreamController<List<int>>> _sse = [];
  final Set<String> hiddenRoomIds;
  bool autoHideCompleted = false;
  int inboxTotalAction = 3;

  /// Recorded `PATCH /api/tasks/:id` requests so tests can assert exactly
  /// what the mobile client sent to the hub.
  final List<Map<String, dynamic>> taskPatches = [];

  final List<Map<String, dynamic>> tasks = [
    {
      'id': 1,
      'title': '릴리스 노트 발행',
      'status': 'done',
      'priority': 'normal',
      'assignees': ['scout'],
      'room_id': 'task:1',
    },
    {
      'id': 2,
      'title': '스테이징 로그 정리',
      'status': 'completed',
      'priority': 'normal',
      'assignees': ['builder'],
      'room_id': 'task:2',
    },
    {
      'id': 3,
      'title': '빌링 이벤트 연결',
      'status': 'in_progress',
      'priority': 'high',
      'assignees': ['scout', 'builder'],
      'room_id': 'task:3',
    },
  ];

  final List<Map<String, dynamic>> rooms = [
    {
      'id': 'task:1',
      'name': '릴리스 노트 발행',
      'members': ['scout'],
      'updated_at': '2026-12-06T00:00:00Z',
    },
    {
      'id': 'task:2',
      'name': '스테이징 로그 정리',
      'members': ['builder'],
      'updated_at': '2026-12-06T00:00:00Z',
    },
    {
      'id': 'task:3',
      'name': '빌링 이벤트 연결',
      'members': ['scout', 'builder'],
      'updated_at': '2026-12-06T00:00:00Z',
    },
    {
      'id': 'task:99',
      'name': '막힌 결제 검토',
      'members': ['scout'],
      'updated_at': '2026-12-06T00:00:00Z',
    },
    {
      'id': 'grp:launch',
      'name': '런치 준비방',
      'members': ['me1', 'scout', 'builder'],
      'updated_at': '2026-12-06T00:00:00Z',
    },
  ];

  http.StreamedResponse _jsonResp(Object data, {int statusCode = 200}) {
    final bytes = utf8.encode(jsonEncode(data));
    return http.StreamedResponse(
      Stream.value(bytes),
      statusCode,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  Map<String, dynamic> _hiddenPayload() => {
    'ok': true,
    'hidden_room_ids': hiddenRoomIds.toList()..sort(),
    'auto_hide_completed': autoHideCompleted,
  };

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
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
              'alias': 'Operator',
              'role': 'human',
              'status': 'online',
            },
            {
              'id': 'scout',
              'alias': 'Scout',
              'role': 'claude',
              'status': 'online',
            },
            {
              'id': 'builder',
              'alias': 'Builder',
              'role': 'codex',
              'status': 'online',
            },
          ],
          'rooms': rooms,
          'tasks': tasks,
          'recent_messages': const <Map<String, dynamic>>[],
          'task_counts': {'done': 2, 'in_progress': 1},
          'hubbot': {
            'id': 'hubbot',
            'name': 'hubbot',
            'display_name': '허브봇',
            'kind': 'hubbot',
            'is_builtin': true,
            'status': 'online',
            'online': true,
            'room_id': 'direct:hubbot',
            'activity': 'idle',
            'mode': 'autonomous',
            'configured': true,
          },
        });
      }
      if (p.endsWith('/api/inbox')) {
        return _jsonResp({
          'ok': true,
          'generated_at': '2026-12-15T08:31:00Z',
          'counts': {
            'decide': 1,
            'unblock': 1,
            'respond': 1,
            'activity': 0,
            'total_action': inboxTotalAction,
          },
          'decide': const <Map<String, dynamic>>[],
          'unblock': const <Map<String, dynamic>>[],
          'respond': const <Map<String, dynamic>>[],
          'activity': const <Map<String, dynamic>>[],
        });
      }
      if (p.endsWith('/rooms/hidden')) {
        if (req.method == 'GET') return _jsonResp(_hiddenPayload());
        if (req.method == 'PUT') {
          final raw = await bodyStream.bytesToString();
          Map<String, dynamic> decoded = {};
          if (raw.trim().isNotEmpty) {
            try {
              final obj = jsonDecode(raw);
              if (obj is Map<String, dynamic>) decoded = obj;
            } catch (_) {}
          }
          final hidden = decoded['hidden_room_ids'];
          if (hidden is List) {
            hiddenRoomIds
              ..clear()
              ..addAll(hidden.map((id) => id.toString()));
          }
          final auto = decoded['auto_hide_completed'];
          if (auto is bool) autoHideCompleted = auto;
          return _jsonResp(_hiddenPayload());
        }
        return _jsonResp({'error': 'not_found'}, statusCode: 404);
      }
      if (p.endsWith('/rooms/hide-completed') && req.method == 'POST') {
        for (final task in tasks) {
          final status = (task['status'] ?? '').toString().toLowerCase();
          if (status == 'done' || status == 'completed') {
            hiddenRoomIds.add('task:${task['id']}');
          }
        }
        return _jsonResp(_hiddenPayload());
      }
      if (p.endsWith('/api/messages') && req.method == 'GET') {
        return _jsonResp({'messages': const [], 'has_more': false});
      }
      if (p.contains('/api/tasks/') && req.method == 'PATCH') {
        final raw = await bodyStream.bytesToString();
        Map<String, dynamic> decoded = {};
        if (raw.trim().isNotEmpty) {
          try {
            final obj = jsonDecode(raw);
            if (obj is Map<String, dynamic>) decoded = obj;
          } catch (_) {}
        }
        taskPatches.add({'path': p, 'method': 'PATCH', 'body': decoded});
        final taskId = p.substring(p.lastIndexOf('/') + 1);
        return _jsonResp({
          'ok': true,
          'task': {'id': int.tryParse(taskId) ?? 0, 'title': 'task', 'status': 'done'},
        });
      }
      if (p.endsWith('/api/messages') && req.method == 'POST') {
        return _jsonResp({'ok': true, 'id': 99});
      }
      if (p.endsWith('/api/version')) {
        return _jsonResp({
          'server_version': kAppVersion,
          'app_version': kAppVersion,
          'update_available': false,
        });
      }
      if (p.endsWith('/api/voice/config')) {
        return _jsonResp({'livekit_enabled': false});
      }
      return _jsonResp({});
    });
    return HubApiClient(
      baseUrl: profile.url,
      token: profile.token,
      httpClient: mock,
    );
  }

  void dispose() {
    for (final c in _sse) {
      if (!c.isClosed) c.close();
    }
  }
}

Future<HubController> _connectController(_FakePolishHub hub) async {
  SharedPreferences.setMockInitialValues({});
  final controller = HubController(
    clientFactory: hub.buildClient,
    enableNotifications: false,
    defaultLanguage: AppLanguage.ko,
  );
  await controller.init();
  await controller.addAndActivateHub(
    url: 'https://hub.example.test',
    token: 'test-token',
    name: 'Test Hub',
  );
  return controller;
}

Future<HubController> _createController(_FakePolishHub hub) async {
  final controller = await _connectController(hub);
  addTearDown(() async {
    controller.dispose();
    hub.dispose();
  });
  return controller;
}

Future<void> _pumpHomeShell(
  WidgetTester tester,
  HubController controller, {
  Size physical = const Size(390, 844),
}) async {
  tester.view.physicalSize = physical;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ListenableBuilder(
      listenable: controller,
      builder: (_, _) => MaterialApp(
        theme: buildLightTheme(),
        darkTheme: buildDarkTheme(),
        home: HomeShell(controller: controller),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

Future<void> _pumpChats(
  WidgetTester tester,
  HubController controller, {
  Size physical = const Size(360, 640),
  TextScaler? textScaler,
}) async {
  tester.view.physicalSize = physical;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    ListenableBuilder(
      listenable: controller,
      builder: (_, _) => MaterialApp(
        theme: buildLightTheme(),
        home: textScaler == null
            ? ChatsTab(controller: controller)
            : MediaQuery(
                data: MediaQueryData(textScaler: textScaler),
                child: ChatsTab(controller: controller),
              ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

/// Opens the consolidated 완료된 업무방 정리 manage sheet.
Future<void> _openManageSheet(WidgetTester tester) async {
  await tester.tap(find.byKey(const ValueKey('chats-completed-manage-btn')));
  await tester.pumpAndSettle();
  expect(
    find.byKey(const ValueKey('chats-completed-task-controls')),
    findsOneWidget,
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('CEO polish 1 & 2 — HomeShell icon-only compact nav & retired inbox button', () {
    testWidgets(
      'bottom NavigationBar is icon-only, compact (>=38 <=44), and keeps tooltip/semantics labels switching tabs',
      (tester) async {
        final hub = _FakePolishHub();
        final controller = await _createController(hub);
        await _pumpHomeShell(tester, controller);

        final navBar = tester.widget<NavigationBar>(find.byType(NavigationBar));
        expect(
          navBar.labelBehavior,
          NavigationDestinationLabelBehavior.alwaysHide,
          reason: 'bottom nav must hide text labels (icon-only)',
        );
        expect(navBar.height, kCompactBottomNavHeight);
        expect(navBar.height, greaterThanOrEqualTo(38));
        expect(navBar.height, lessThanOrEqualTo(44));

        final barSize = tester.getSize(find.byType(NavigationBar));
        expect(barSize.height, allOf(greaterThanOrEqualTo(38), lessThanOrEqualTo(44)));

        // Icon-only: the label Text widgets stay mounted for layout/semantics
        // but are fully faded out (opacity 0), so nothing visible renders.
        for (final label in const ['대화방', '현황판', '봇·설정']) {
          final labelFinder = find.descendant(
            of: find.byType(NavigationBar),
            matching: find.text(label),
          );
          expect(labelFinder, findsOneWidget);
          RenderObject? node = tester.renderObject(labelFinder);
          while (node != null && node is! RenderAnimatedOpacity) {
            node = node.parent;
          }
          expect(
            node,
            isA<RenderAnimatedOpacity>(),
            reason: '$label must sit under the nav label FadeTransition',
          );
          expect(
            (node! as RenderAnimatedOpacity).opacity.value,
            0.0,
            reason: '$label must be invisible (icon-only nav)',
          );
        }

        // ...while every destination keeps its tooltip for tap/a11y.
        for (final label in const ['대화방', '현황판', '봇·설정']) {
          expect(find.byTooltip(label), findsOneWidget);
        }
        final semanticsHandle = tester.ensureSemantics();
        expect(
          find.bySemanticsLabel(RegExp('현황판')),
          findsWidgets,
          reason: 'screen readers still read the hidden label',
        );
        semanticsHandle.dispose();

        // Destinations stay tappable through the tooltip target.
        await tester.tap(find.byTooltip('현황판'));
        await tester.pumpAndSettle();
        expect(
          tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
          1,
        );
        await tester.tap(find.byTooltip('봇·설정'));
        await tester.pumpAndSettle();
        expect(
          tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
          2,
        );
        await tester.tap(find.byTooltip('대화방'));
        await tester.pumpAndSettle();
        expect(
          tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
          0,
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'top-right inbox AppBar button is absent while the search button remains (simple & advanced, inboxActionCount > 0)',
      (tester) async {
        final hub = _FakePolishHub();
        final controller = await _createController(hub);
        await controller.refreshInbox();
        expect(controller.inboxActionCount, 3);
        await _pumpHomeShell(tester, controller);

        expect(controller.uiMode, HubUiMode.simple);
        expect(find.byKey(const Key('home-ceo-inbox-btn')), findsNothing);
        expect(find.byKey(const Key('home-global-search-btn')), findsOneWidget);

        // Advanced mode must not resurrect the retired shortcut either.
        await controller.setUiMode(HubUiMode.advanced);
        await tester.pumpAndSettle();
        expect(controller.isAdvancedMode, isTrue);
        expect(find.byKey(const Key('home-ceo-inbox-btn')), findsNothing);
        expect(find.byKey(const Key('home-global-search-btn')), findsOneWidget);
        expect(tester.takeException(), isNull);
      },
    );
  });

  group("CEO polish 3 — 'all' broadcast room retired from the mobile chat list", () {
    testWidgets(
      'ChatsTab hides 전체 대화방 while 허브봇 and 전체 대화기록 stay intact',
      (tester) async {
        final hub = _FakePolishHub();
        final controller = await _createController(hub);
        await _pumpChats(tester, controller);

        expect(find.byKey(const ValueKey('chat-room-row-all')), findsNothing);
        expect(find.text('전체 대화방'), findsNothing);
        expect(find.text('All Bots'), findsNothing);

        // The pinned history row (전체 대화기록) survives.
        expect(
          find.byKey(const ValueKey('chat-room-row-history')),
          findsOneWidget,
        );

        // The builtin HubBot stays as the featured card.
        expect(find.byKey(const ValueKey('chats-hubbot-row')), findsOneWidget);
        expect(find.text('허브봇'), findsWidgets);

        // Real rooms still render, overflow-free at 360dp.
        expect(
          find.byKey(const ValueKey('chat-room-row-grp:launch')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
      },
    );
  });

  group('CEO polish 4 — 완료된 업무방 정리 sheet polish', () {
    testWidgets(
      'bulk hide row disappears at 0 unhidden done rooms and uses a non-destructive 지금 N개 일괄 숨기기 at >0',
      (tester) async {
        final hub = _FakePolishHub();
        final controller = await _createController(hub);
        await _pumpChats(tester, controller);

        await _openManageSheet(tester);
        // 2 unhidden done rooms -> clearer batch label + hide icon.
        expect(
          find.byKey(const ValueKey('chats-bulk-hide-completed-btn')),
          findsOneWidget,
        );
        expect(find.text('지금 2개 일괄 숨기기'), findsOneWidget);
        expect(
          find.byIcon(Icons.visibility_off_outlined),
          findsOneWidget,
          reason: 'batch hide must use a non-destructive icon',
        );
        expect(find.byIcon(Icons.delete_outline), findsNothing);

        await tester.tap(
          find.byKey(const ValueKey('chats-bulk-hide-completed-btn')),
        );
        await tester.pumpAndSettle();

        // Everything done is hidden now: the dead `완료 숨기기 (0)` row is
        // gone entirely and the hidden list carries the rooms instead.
        expect(
          find.byKey(const ValueKey('chats-bulk-hide-completed-btn')),
          findsNothing,
        );
        expect(find.textContaining('완료 숨기기'), findsNothing);
        expect(find.text('숨긴 완료방 (2)'), findsOneWidget);
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'tapping a hidden room row pops the sheet and opens that ChatRoomScreen(roomId)',
      (tester) async {
        final hub = _FakePolishHub(hiddenRoomIds: {'task:1'});
        final controller = await _createController(hub);
        await _pumpChats(tester, controller);

        await _openManageSheet(tester);
        expect(find.text('숨긴 완료방 (1)'), findsOneWidget);
        await tester.tap(
          find.byKey(const ValueKey('chats-hidden-completed-toggle')),
        );
        await tester.pumpAndSettle();

        final openRow = find.byKey(
          const ValueKey('hidden-task-room-open-task:1'),
        );
        expect(openRow, findsOneWidget);
        expect(
          tester.getSize(openRow).height,
          greaterThanOrEqualTo(48),
          reason: 'hidden room rows are >= 48dp touch targets',
        );
        expect(
          find.descendant(of: openRow, matching: find.byIcon(Icons.chevron_right_rounded)),
          findsOneWidget,
        );
        // The separate 복원 action stays next to the open affordance.
        expect(
          find.byKey(const ValueKey('restore-task-room-task:1')),
          findsOneWidget,
        );

        await tester.tap(openRow);
        await tester.pumpAndSettle();

        // Sheet closed, room opened directly.
        expect(
          find.byKey(const ValueKey('chats-completed-task-controls')),
          findsNothing,
        );
        final room = find.byType(ChatRoomScreen);
        expect(room, findsOneWidget);
        expect(tester.widget<ChatRoomScreen>(room).roomId, 'task:1');
        expect(tester.takeException(), isNull);
      },
    );
  });

  group('CEO polish 5 - compact top filter chip strip (screenshot #8630)', () {
    testWidgets(
      'filter pills are compact ~30dp visuals in a slimmer strip without overflow or key regressions',
      (tester) async {
        final hub = _FakePolishHub();
        final controller = await _createController(hub);
        await _pumpChats(tester, controller);

        expect(
          find.byKey(const ValueKey('chats-filter-pill-strip')),
          findsOneWidget,
        );

        // Each pill keeps its widget key, a compact >= 36dp touch target
        // (was a full 48dp row) and a tight ~30dp visual pill.
        for (final value in const ['all', 'needs_you', 'online', 'groups', 'tasks']) {
          final pill = find.byKey(ValueKey('chats-filter-$value'));
          expect(pill, findsOneWidget, reason: '$value pill key must survive');
          final targetHeight = tester.getSize(pill).height;
          expect(
            targetHeight,
            allOf(greaterThanOrEqualTo(36), lessThanOrEqualTo(38)),
            reason: '$value touch target measured $targetHeight dp',
          );
          final visual = find.descendant(
            of: pill,
            matching: find.byType(AnimatedContainer),
          );
          expect(visual, findsOneWidget);
          final visualHeight = tester.getSize(visual).height;
          expect(
            visualHeight,
            allOf(greaterThanOrEqualTo(28), lessThanOrEqualTo(33)),
            reason: '$value visual pill height measured $visualHeight dp',
          );
        }

        // The completed-manage (tune) button aligns with the slimmer strip.
        final manageBtn = find.byKey(
          const ValueKey('chats-completed-manage-btn'),
        );
        expect(manageBtn, findsOneWidget);
        expect(
          tester.getSize(manageBtn).height,
          allOf(greaterThanOrEqualTo(28), lessThanOrEqualTo(34)),
          reason: 'manage button must match the compact strip height',
        );

        // The whole strip is one compact row (36dp content + no extra
        // vertical chrome), noticeably slimmer than the old 48dp row.
        final stripHeight = tester
            .getSize(find.byKey(const ValueKey('chats-filter-pill-strip')))
            .height;
        expect(
          stripHeight,
          allOf(greaterThanOrEqualTo(34), lessThanOrEqualTo(38)),
          reason: 'strip height measured $stripHeight dp',
        );

        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'compact strip stays overflow-free with 1.3x text scale on a 360x640 viewport',
      (tester) async {
        final hub = _FakePolishHub();
        final controller = await _createController(hub);
        await _pumpChats(
          tester,
          controller,
          textScaler: TextScaler.linear(1.3),
        );

        expect(
          find.byKey(const ValueKey('chats-filter-pill-strip')),
          findsOneWidget,
        );
        // All five pill keys survive at 1.3x text scale.
        for (final value in const [
          'all',
          'needs_you',
          'online',
          'groups',
          'tasks',
        ]) {
          expect(
            find.byKey(ValueKey('chats-filter-$value')),
            findsOneWidget,
            reason: '$value pill key must survive at 1.3x text scale',
          );
        }
        expect(
          find.byKey(const ValueKey('chats-completed-manage-btn')),
          findsOneWidget,
        );

        // No layout overflow and no exceptions at 1.3x.
        expect(tester.takeException(), isNull);
      },
    );
  });

  group('CEO polish 6 - long-press 완료 확인 on uncached unpinned task rooms', () {
    testWidgets(
      'long-pressing an unpinned task:99 room that is NOT in controller.tasks still shows 완료 확인 and PATCHes status done',
      (tester) async {
        final hub = _FakePolishHub();
        final controller = await _createController(hub);
        await _pumpChats(tester, controller);

        // The room exists on the hub but task 99 is not in the snapshot
        // tasks list, so `controller.taskForRoom('task:99')` is null.
        expect(controller.taskForRoom('task:99'), isNull);
        final row = find.byKey(const ValueKey('task-topic-row-task:99'));
        expect(row, findsOneWidget);

        await tester.ensureVisible(row);
        await tester.pumpAndSettle();
        await tester.longPress(row);
        await tester.pumpAndSettle();

        // The quick-actions sheet offers the 1-tap confirm-done action.
        expect(
          find.byKey(const ValueKey('quick-confirm-done-task-room')),
          findsOneWidget,
        );
        expect(find.text('완료 확인'), findsOneWidget);

        await tester.tap(
          find.byKey(const ValueKey('quick-confirm-done-task-room')),
        );
        await tester.pumpAndSettle();

        // Exactly one PATCH hit the hub with status 'done'.
        expect(hub.taskPatches, hasLength(1));
        final patch = hub.taskPatches.single;
        expect(
          (patch['path'] as String).endsWith('/api/tasks/99'),
          isTrue,
          reason: 'must PATCH /api/tasks/99, got ${patch['path']}',
        );
        final body = patch['body'] as Map<String, dynamic>;
        expect(body['status'], 'done');
        expect(tester.takeException(), isNull);
      },
    );
  });
}
