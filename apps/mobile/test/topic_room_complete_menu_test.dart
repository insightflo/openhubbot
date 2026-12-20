import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

class _RecordedReq {
  _RecordedReq(this.method, this.path, this.body);
  final String method;
  final String path;
  final Map<String, dynamic> body;
}

/// Minimal fake hub for the topic room completion action. Task #42 starts
/// with [taskStatus] and mutates whenever `PATCH /api/tasks/42` arrives.
class _TopicDoneFakeHub {
  _TopicDoneFakeHub({this.taskStatus = 'in_progress'});

  final String taskStatus;
  final List<StreamController<List<int>>> _sse = [];
  final List<_RecordedReq> requests = [];

  final List<Map<String, dynamic>> rooms = [
    {
      'id': 'task:42',
      'name': 'Deploy checklist audit',
      'members': ['scout', 'builder'],
      'updated_at': '2026-12-06T00:06:00Z',
      'bot_relay': true,
    },
  ];
  final Map<String, dynamic> task = {
    'id': 42,
    'title': 'Deploy checklist audit',
    'description': 'Review release checklist before shipping.',
    'status': 'in_progress',
    'priority': 'high',
    'assignees': ['scout', 'builder'],
    'responded': ['scout'],
    'room_id': 'task:42',
    'latest_update': 'Audit started',
    'created_at': '2026-12-06T00:00:00Z',
    'updated_at': '2026-12-06T00:05:00Z',
    'updates': [],
  };
  final List<Map<String, dynamic>> messages = [
    {
      'id': 11,
      'from_id': 'scout',
      'from_alias': 'Scout',
      'to_id': 'me',
      'room_id': 'task:42',
      'text': 'Task topic progress update',
      'sent_at': '2026-12-06T00:02:00Z',
      'delivered': 1,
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
      requests.add(_RecordedReq(req.method, p, decoded));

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
              'id': 'me',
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
          'recent_messages': messages,
          'rooms': rooms,
          'tasks': [task],
          'task_counts': const {'in_progress': 1},
        });
      }
      final taskMatch = RegExp(r'^/api/tasks/(\d+)$').firstMatch(p);
      if (taskMatch != null && req.method == 'PATCH') {
        final tid = int.parse(taskMatch.group(1)!);
        if (task['id'] != tid) {
          return _jsonResp({'error': 'not_found'}, statusCode: 404);
        }
        final next = decoded['status'];
        if (next is String && next.isNotEmpty) task['status'] = next;
        return _jsonResp({'task': task});
      }
      if (p.endsWith('/api/messages') && req.method == 'GET') {
        final qRoom = req.url.queryParameters['room_id'];
        final filtered = qRoom == null
            ? messages
            : messages.where((m) => m['room_id'] == qRoom).toList();
        return _jsonResp({'messages': filtered, 'has_more': false});
      }
      if (p.endsWith('/api/messages') && req.method == 'POST') {
        return _jsonResp({'ok': true, 'id': 99});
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

  void dispose() {
    for (final c in _sse) {
      if (!c.isClosed) c.close();
    }
  }
}

Future<HubController> _connectController(_TopicDoneFakeHub hub) async {
  SharedPreferences.setMockInitialValues({});
  final controller = HubController(
    clientFactory: hub.buildClient,
    enableNotifications: false,
  );
  await controller.init();
  await controller.addAndActivateHub(
    url: 'https://hub.example.test',
    token: 'test-token',
    name: 'Test Hub',
  );
  return controller;
}

Future<void> _pumpRoom(
  WidgetTester tester, {
  required ThemeData theme,
  required HubController controller,
  required String roomId,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      theme: theme,
      home: MediaQuery(
        data: const MediaQueryData(
          size: Size(360, 640),
          textScaler: TextScaler.linear(1.3),
        ),
        child: ChatRoomScreen(controller: controller, roomId: roomId),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  testWidgets(
    'in-progress task:42 shows AppBar + menu complete actions at 360x640 @1.3x (light and dark) with no overflow; AppBar tap PATCHes done',
    (tester) async {
      final hub = _TopicDoneFakeHub(taskStatus: 'in_progress');
      hub.task['status'] = 'in_progress';
      final controller = await _connectController(hub);
      addTearDown(() {
        controller.dispose();
        hub.dispose();
      });

      for (final theme in [buildLightTheme(), buildDarkTheme()]) {
        await _pumpRoom(tester, theme: theme, controller: controller, roomId: 'task:42');
        expect(tester.takeException(), isNull);

        final appbarBtn = find.byKey(
          const ValueKey('room-appbar-complete-task'),
        );
        expect(appbarBtn, findsOneWidget);

        await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
        expect(
          find.byKey(const ValueKey('room-menu-complete-task')),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: find.byKey(const ValueKey('room-menu-complete-task')),
            matching: find.byIcon(Icons.check_circle_outline),
          ),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('room-menu-reopen-task')),
          findsNothing,
        );

        // Close the menu without selecting, then tap the AppBar quick action.
        await tester.tapAt(const Offset(330, 300));
        await tester.pumpAndSettle();
        await tester.tap(appbarBtn);
        await tester.pumpAndSettle();

        final patches = hub.requests
            .where((r) => r.method == 'PATCH' && r.path == '/api/tasks/42')
            .toList();
        expect(patches.length, 1);
        expect(patches.first.body['status'], 'done');
        expect(controller.taskForRoom('task:42')?.status, 'done');
        expect(
          find.textContaining('#42 업무를 완료 처리했습니다.'),
          findsOneWidget,
        );

        // Reset task status and recorded requests so the second theme
        // iteration starts fresh.
        hub.requests.clear();
        hub.task['status'] = 'in_progress';
        await controller.refresh();
        await tester.pumpAndSettle();
      }

      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
    },
  );

  testWidgets(
    'in-progress task:42 menu complete_task PATCHes status=done',
    (tester) async {
      final hub = _TopicDoneFakeHub(taskStatus: 'in_progress');
      final controller = await _connectController(hub);
      addTearDown(() {
        controller.dispose();
        hub.dispose();
      });

      await _pumpRoom(
        tester,
        theme: buildLightTheme(),
        controller: controller,
        roomId: 'task:42',
      );
      await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
      await tester.pumpAndSettle();

      await tester.tap(
        find.byKey(const ValueKey('room-menu-complete-task')),
      );
      await tester.pumpAndSettle();

      final patches = hub.requests
          .where((r) => r.method == 'PATCH' && r.path == '/api/tasks/42')
          .toList();
      expect(patches.length, 1);
      expect(patches.first.body['status'], 'done');
      expect(controller.taskForRoom('task:42')?.status, 'done');

      // Once done, the complete entry is replaced by the reopen entry.
      await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('room-menu-complete-task')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('room-menu-reopen-task')),
        findsOneWidget,
      );
    },
  );

  testWidgets(
    'completed task:42 menu shows reopen + hide entries; reopen PATCHes status=in_progress',
    (tester) async {
      final hub = _TopicDoneFakeHub(taskStatus: 'done');
      hub.task['status'] = 'done';
      final controller = await _connectController(hub);
      addTearDown(() {
        controller.dispose();
        hub.dispose();
      });

      await _pumpRoom(
        tester,
        theme: buildDarkTheme(),
        controller: controller,
        roomId: 'task:42',
      );
      // Completed rooms hide the AppBar quick action.
      expect(
        find.byKey(const ValueKey('room-appbar-complete-task')),
        findsNothing,
      );

      await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      expect(
        find.byKey(const ValueKey('room-menu-reopen-task')),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('room-menu-reopen-task')),
          matching: find.byIcon(Icons.replay_outlined),
        ),
        findsOneWidget,
      );
      // The existing hide-from-list entry stays intact on completed rooms.
      expect(
        find.byKey(const ValueKey('room-menu-toggle-hide-task')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('room-menu-complete-task')),
        findsNothing,
      );

      await tester.tap(find.byKey(const ValueKey('room-menu-reopen-task')));
      await tester.pumpAndSettle();

      final patches = hub.requests
          .where((r) => r.method == 'PATCH' && r.path == '/api/tasks/42')
          .toList();
      expect(patches.length, 1);
      expect(patches.first.body['status'], 'in_progress');
      expect(controller.taskForRoom('task:42')?.status, 'in_progress');
      expect(find.textContaining('#42 업무를 다시 열었습니다.'), findsOneWidget);
    },
  );

  testWidgets(
    'non-task room direct:scout shows neither complete action',
    (tester) async {
      final hub = _TopicDoneFakeHub(taskStatus: 'in_progress');
      hub.rooms.add({
        'id': 'direct:scout',
        'name': 'Scout',
        'members': ['scout'],
        'updated_at': '2026-12-06T00:06:00Z',
      });
      final controller = await _connectController(hub);
      addTearDown(() {
        controller.dispose();
        hub.dispose();
      });

      await _pumpRoom(
        tester,
        theme: buildLightTheme(),
        controller: controller,
        roomId: 'direct:scout',
      );
      expect(
        find.byKey(const ValueKey('room-appbar-complete-task')),
        findsNothing,
      );

      await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('room-menu-complete-task')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('room-menu-reopen-task')),
        findsNothing,
      );
    },
  );
}
