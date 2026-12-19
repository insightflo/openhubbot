import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/board_tab.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Fake hub for the HubBot picker contract (CEO request "업무 주제 분리에
/// 허브봇도 넣으라"). The snapshot advertises a HubBot descriptor while the
/// peers list stays HubBot-free, mirroring the real hub contract, and every
/// mutating request is recorded so tests can assert the pickers offer and
/// submit `hubbot` without polluting `controller.botPeers`.
class _HubBotPickerFakeHub {
  _HubBotPickerFakeHub({this.includeHubBot = true});

  /// When false, no HubBot descriptor is served: pickers must degrade to the
  /// plain `botPeers` list with no virtual entry.
  final bool includeHubBot;

  final List<StreamController<List<int>>> _sse = [];
  final List<Map<String, dynamic>> requests = [];

  int _nextTaskId = 90;
  int _nextMsgId = 600;

  final List<Map<String, dynamic>> peers = [
    {'id': 'me1', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
    {
      'id': 'botA',
      'alias': 'botA',
      'role': 'openbot',
      'status': 'online',
      'muted': false,
    },
    {
      'id': 'botB',
      'alias': 'botB',
      'role': 'openbot',
      'status': 'online',
      'muted': false,
    },
  ];

  Map<String, dynamic>? get hubbot => includeHubBot
      ? {
          'id': 'hubbot',
          'name': 'hubbot',
          'display_name': '허브봇',
          'kind': 'hubbot',
          'is_builtin': true,
          'status': 'online',
          'online': true,
          'room_id': 'direct:hubbot',
          'activity': 'idle',
          'activity_detail': '',
          'summary': '내 봇·업무·설정을 안내하는 기본 내장 AI',
          'mode': 'autonomous',
          'provider': 'chatgpt-sub',
          'auth_type': 'subscription',
          'model': 'gpt-5.2',
          'configured': true,
        }
      : null;

  final List<Map<String, dynamic>> rooms = [
    {
      'id': 'grp:team1',
      'name': '배포 점검 그룹방',
      'members': ['botA', 'botB'],
      'updated_at': '2026-12-12T00:00:00Z',
      'bot_relay': false,
    },
    {
      'id': 'task:42',
      'name': '📋 #42 릴리즈 검증',
      'members': ['botA'],
      'updated_at': '2026-12-12T00:00:00Z',
      'bot_relay': false,
    },
  ];

  List<Map<String, dynamic>> tasks = [
    {
      'id': 42,
      'title': '릴리즈 검증',
      'description': '릴리즈 전 검증 업무',
      'status': 'in_progress',
      'priority': 'normal',
      'assignees': ['botA'],
      'responded': <String>[],
      'room_id': 'task:42',
      'latest_update': '',
      'created_at': '2026-12-12T00:00:00Z',
      'updated_at': '2026-12-12T00:00:00Z',
      'updates': <Map<String, dynamic>>[],
    },
  ];

  List<Map<String, dynamic>> messages = [
    {
      'id': 1,
      'from_id': 'me1',
      'from_alias': 'CEO',
      'to_id': 'botA',
      'room_id': 'grp:team1',
      'text': '이번 배포 상태 공유해줘',
      'sent_at': '2026-12-12T00:01:00Z',
      'delivered': 1,
    },
    {
      'id': 2,
      'from_id': 'botA',
      'from_alias': 'botA',
      'to_id': 'me1',
      'room_id': 'grp:team1',
      'text': '빌드와 테스트 모두 통과했습니다.',
      'sent_at': '2026-12-12T00:02:00Z',
      'delivered': 1,
    },
    {
      'id': 10,
      'from_id': 'botA',
      'from_alias': 'botA',
      'to_id': 'me1',
      'room_id': 'task:42',
      'text': '검증 체크리스트 1차 완료',
      'sent_at': '2026-12-12T00:03:00Z',
      'delivered': 1,
    },
  ];

  List<Map<String, dynamic>> get splitPosts => requests
      .where((r) => r['path'] == '/tasks/split-from-room')
      .toList();
  List<Map<String, dynamic>> get roomPosts => requests
      .where((r) => r['path'] == '/api/rooms' && r['method'] == 'POST')
      .toList();
  List<Map<String, dynamic>> get taskPosts => requests
      .where((r) => r['path'] == '/api/tasks' && r['method'] == 'POST')
      .toList();
  List<Map<String, dynamic>> get taskPatches => requests
      .where((r) => r['method'] == 'PATCH')
      .toList();

  http.StreamedResponse _jsonResp(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  Map<String, dynamic> _taskJson(int id, Map<String, dynamic> body) => {
        'id': id,
        'title': body['title'] ?? '',
        'description': body['description'] ?? '',
        'status': body['status'] ?? 'queued',
        'priority': body['priority'] ?? 'normal',
        'assignees': body['assignees'] ?? <String>[],
        'responded': <String>[],
        'room_id': body['room_id'] ?? '',
        'source_message_id': body['source_message_id'],
        'latest_update': '',
        'created_at': '2026-12-12T01:00:00Z',
        'updated_at': '2026-12-12T01:00:00Z',
        'updates': <Map<String, dynamic>>[],
      };

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
      final rawBody = await bodyStream.bytesToString();
      var decoded = <String, dynamic>{};
      if (rawBody.trim().isNotEmpty) {
        try {
          final obj = jsonDecode(rawBody);
          if (obj is Map<String, dynamic>) decoded = obj;
        } catch (_) {}
      }
      final path = req.url.path;
      requests.add({...decoded, 'path': path, 'method': req.method});

      if (path.endsWith('/api/stream')) {
        final ctrl = StreamController<List<int>>();
        _sse.add(ctrl);
        return http.StreamedResponse(
          ctrl.stream,
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }

      if (path.endsWith('/api/snapshot')) {
        return _jsonResp({
          'peers': peers,
          'recent_messages': messages,
          'rooms': rooms,
          'tasks': tasks,
          'task_counts': {'in_progress': tasks.length},
          if (hubbot != null) 'hubbot': hubbot,
        });
      }

      if (path.endsWith('/api/messages') && req.method == 'GET') {
        final roomParam = req.url.queryParameters['room_id'];
        final filtered =
            roomParam == null || roomParam.isEmpty || roomParam == 'history'
            ? messages
            : messages.where((m) => m['room_id'] == roomParam).toList();
        return _jsonResp({'messages': filtered, 'has_more': false});
      }

      if (path.endsWith('/api/messages') && req.method == 'POST') {
        final id = _nextMsgId++;
        messages = [
          ...messages,
          {
            'id': id,
            'from_id': decoded['from_id'] ?? 'me1',
            'from_alias': 'CEO',
            'to_id': decoded['to_id'] ?? '',
            'room_id': decoded['room_id'] ?? '',
            'text': decoded['text'] ?? '',
            'sent_at': '2026-12-12T01:00:00Z',
            'delivered': 1,
          },
        ];
        return _jsonResp({'ok': true, 'id': id});
      }

      if (path.endsWith('/api/messages/read') && req.method == 'POST') {
        return _jsonResp({'ok': true});
      }

      if (path.endsWith('/api/rooms') && req.method == 'GET') {
        return _jsonResp({'rooms': rooms});
      }

      if (path.endsWith('/api/rooms') && req.method == 'POST') {
        final members = (decoded['members'] as List? ?? const [])
            .map((e) => e.toString())
            .toList();
        final room = {
          'id': 'grp:hubbot-crew',
          'name': decoded['name'] ?? '',
          'members': members,
          'updated_at': '2026-12-12T01:00:00Z',
          'bot_relay': decoded['bot_relay'] == true,
        };
        rooms.add(room);
        return _jsonResp(room, 201);
      }

      if (path.endsWith('/api/tasks') && req.method == 'POST') {
        final created = _taskJson(_nextTaskId++, decoded);
        tasks = [created, ...tasks];
        return _jsonResp({'task': created}, 201);
      }

      final patchMatch = RegExp(r'/api/tasks/(\d+)$').firstMatch(path);
      if (req.method == 'PATCH' && patchMatch != null) {
        final id = int.parse(patchMatch.group(1)!);
        final t = tasks.firstWhere((e) => e['id'] == id);
        for (final key in [
          'title',
          'description',
          'status',
          'priority',
          'assignees',
        ]) {
          if (decoded.containsKey(key)) {
            t[key] = decoded[key];
          }
        }
        return _jsonResp(t);
      }

      if (path == '/tasks/split-from-room' ||
          path == '/api/tasks/split-from-room') {
        if (req.method != 'POST') return _jsonResp({'ok': true});
        final taskId = _nextTaskId++;
        final topicRoomId = 'task:$taskId';
        final assignees = (decoded['assignees'] as List? ?? const [])
            .map((e) => e.toString())
            .toList();
        final title =
            (decoded['title']?.toString().trim().isNotEmpty == true)
            ? decoded['title'].toString().trim()
            : '분리된 업무 #$taskId';
        final taskJson = _taskJson(taskId, {
          ...decoded,
          'title': title,
          'status': 'in_progress',
          'room_id': topicRoomId,
        });
        final roomJson = {
          'id': topicRoomId,
          'name': '📋 #$taskId $title',
          'members': assignees,
          'updated_at': '2026-12-12T01:00:00Z',
          'bot_relay': assignees.length > 1,
        };
        final briefingId = _nextMsgId++;
        messages = [
          ...messages,
          {
            'id': briefingId,
            'from_id': 'me1',
            'from_alias': 'CEO',
            'to_id': assignees.isNotEmpty ? assignees.first : '',
            'room_id': topicRoomId,
            'text': '[대화에서 분리된 업무 #$taskId] $title',
            'sent_at': '2026-12-12T01:00:00Z',
            'delivered': 1,
          },
        ];
        tasks = [taskJson, ...tasks];
        rooms.add(roomJson);
        return _jsonResp({
          'ok': true,
          'task': taskJson,
          'room': roomJson,
          'source_room_id': decoded['source_room_id'] ?? '',
          'context_count': 2,
          'dispatched': decoded['notify_bots'] == false
              ? const <int>[]
              : <int>[briefingId],
          'briefing_message_id': briefingId,
          'source_notice_id': null,
        }, 201);
      }

      if (path.endsWith('/api/voice/config')) {
        return _jsonResp({'livekit_enabled': false});
      }

      if (path.endsWith('/api/version')) {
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
    for (final ctrl in _sse) {
      if (!ctrl.isClosed) await ctrl.close();
    }
    _sse.clear();
  }
}

String _keyValue(Widget widget) =>
    widget.key is ValueKey<String> ? (widget.key! as ValueKey<String>).value : '';

Future<HubController> _createController(_HubBotPickerFakeHub fake) async {
  final controller = HubController(
    clientFactory: fake.buildClient,
    enableNotifications: false,
    standaloneUpdateFetcher: (_) async => null,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'HubBot Picker Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  group('HubBot picker pool contract (controller)', () {
    test('virtual HubBot is exposed for pickers but never joins botPeers', () async {
      final fake = _HubBotPickerFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      final virtual = controller.virtualHubBotPeer();
      expect(virtual, isNotNull);
      expect(virtual!.id, 'hubbot');
      expect(virtual.label, '허브봇');
      expect(virtual.isOnline, isTrue);

      // The raw peer surfaces stay HubBot-free (PeersTab/HubsTab contracts).
      expect(controller.botPeers.any((p) => p.id == 'hubbot'), isFalse);
      expect(controller.botPeers.map((p) => p.id), containsAll(['botA', 'botB']));
      expect(controller.peers.any((p) => p.id == 'hubbot'), isFalse);
    });

    test('without a HubBot descriptor the pickers degrade to botPeers only', () async {
      final fake = _HubBotPickerFakeHub(includeHubBot: false);
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      expect(controller.virtualHubBotPeer(), isNull);
      expect(controller.botPeers.map((p) => p.id), ['botA', 'botB']);
    });
  });

  group('HubBot in "업무 주제로 분리" (split-to-topic) sheet', () {
    testWidgets('grp: room split sheet shows HubBot pinned first and submits hubbot assignee', (tester) async {
      final fake = _HubBotPickerFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: ChatRoomScreen(controller: controller, roomId: 'grp:team1'),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('chat-menu-split-topic')));
      await tester.pumpAndSettle();

      final sheetFinder = find.byKey(const ValueKey('split-topic-sheet'));
      expect(sheetFinder, findsOneWidget);

      // HubBot chip exists, is tappable, and is pinned before the real bots.
      final hubbotChip = find.byKey(const ValueKey('split-topic-assignee-hubbot'));
      expect(hubbotChip, findsOneWidget);
      final assigneeOrder = find
          .descendant(of: sheetFinder, matching: find.byType(FilterChip))
          .evaluate()
          .map((e) => _keyValue(e.widget))
          .toList();
      expect(assigneeOrder.first, 'split-topic-assignee-hubbot');
      expect(assigneeOrder.indexOf('split-topic-assignee-hubbot'),
          lessThan(assigneeOrder.indexOf('split-topic-assignee-botA')));

      // Room members botA/botB arrive prechecked; drop them so HubBot is the
      // sole assignee carried into the split request.
      await tester.ensureVisible(find.byKey(const ValueKey('split-topic-assignee-botA')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('split-topic-assignee-botA')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('split-topic-assignee-botB')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('split-topic-no-assignee-hint')),
        findsOneWidget,
      );

      await tester.tap(hubbotChip);
      await tester.pumpAndSettle();
      expect(
        tester.widget<FilterChip>(hubbotChip).selected,
        isTrue,
      );
      expect(
        find.byKey(const ValueKey('split-topic-no-assignee-hint')),
        findsNothing,
      );

      final submit = find.byKey(const ValueKey('split-topic-submit-btn'));
      await tester.ensureVisible(submit);
      await tester.pumpAndSettle();
      await tester.tap(submit);
      await tester.pumpAndSettle();

      final splitReq = fake.splitPosts.single;
      expect(splitReq['source_room_id'], 'grp:team1');
      expect(splitReq['assignees'], ['hubbot']);

      // Navigates into the freshly created topic room.
      final pushed = tester
          .widgetList<ChatRoomScreen>(find.byType(ChatRoomScreen))
          .toList();
      expect(pushed.last.roomId, startsWith('task:'));
      expect(pushed.last.roomId, isNot('task:42'));
      expect(tester.takeException(), isNull);

      // botPeers never grew a HubBot entry along the way.
      expect(controller.botPeers.any((p) => p.id == 'hubbot'), isFalse);
    });

    testWidgets('without HubBot the split sheet keeps the plain bot pool', (tester) async {
      final fake = _HubBotPickerFakeHub(includeHubBot: false);
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: ChatRoomScreen(controller: controller, roomId: 'grp:team1'),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('chat-menu-split-topic')));
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('split-topic-assignee-hubbot')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('split-topic-assignee-botA')),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
    });
  });

  group('HubBot in "새 그룹방" (new group room) member picker', () {
    testWidgets('member picker shows HubBot pinned first and creates a room with hubbot', (tester) async {
      final fake = _HubBotPickerFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: AnimatedBuilder(
            animation: controller,
            builder: (_, _) => ChatsTab(controller: controller),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byType(FloatingActionButton));
      await tester.pumpAndSettle();

      final sheet = find.byType(BottomSheet);
      expect(sheet, findsOneWidget);

      // HubBot renders as the first member chip (online, no offline suffix).
      final memberChips = find
          .descendant(of: sheet, matching: find.byType(FilterChip))
          .evaluate()
          .map((e) => e.widget as FilterChip)
          .toList();
      expect(memberChips, isNotEmpty);
      final firstLabel = (memberChips.first.label as Text).data;
      expect(firstLabel, '허브봇');
      final memberOrder = memberChips
          .map((c) => ((c.label as Text).data ?? '').trim())
          .toList();
      expect(memberOrder.indexOf('허브봇'), 0);
      expect(memberOrder, containsAll(['botA', 'botB']));

      // Select HubBot first, then a real bot, and create the group.
      await tester.tap(find.descendant(
        of: sheet,
        matching: find.widgetWithText(FilterChip, '허브봇'),
      ));
      await tester.pumpAndSettle();
      await tester.tap(find.descendant(
        of: sheet,
        matching: find.widgetWithText(FilterChip, 'botA'),
      ));
      await tester.pumpAndSettle();

      await tester.tap(find.descendant(
        of: sheet,
        matching: find.widgetWithText(FilledButton, '그룹방 생성'),
      ));
      await tester.pumpAndSettle();

      final roomReq = fake.roomPosts.single;
      expect(roomReq['members'], ['hubbot', 'botA']);
      expect(roomReq['bot_relay'], isFalse);

      // The created group room opens in the chat room screen.
      final pushed = tester
          .widgetList<ChatRoomScreen>(find.byType(ChatRoomScreen))
          .toList();
      expect(pushed.last.roomId, 'grp:hubbot-crew');
      expect(tester.takeException(), isNull);
      expect(controller.botPeers.any((p) => p.id == 'hubbot'), isFalse);
    });
  });

  group('HubBot in board task assignee pickers', () {
    testWidgets('task create sheet offers HubBot as lead and submits hubbot assignee', (tester) async {
      final fake = _HubBotPickerFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: AnimatedBuilder(
            animation: controller,
            builder: (_, _) => BoardTab(controller: controller),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('board-new-task-btn')));
      await tester.pumpAndSettle();

      final sheet = find.byKey(const Key('task-create-sheet'));
      expect(sheet, findsOneWidget);

      // HubBot lead chip exists and is pinned before the real bot options.
      final hubbotChip = find.byKey(const ValueKey('task-lead-hubbot'));
      expect(hubbotChip, findsOneWidget);
      final leadOrder = find
          .descendant(of: sheet, matching: find.byType(ChoiceChip))
          .evaluate()
          .map((e) => _keyValue(e.widget))
          .toList();
      expect(
        leadOrder.indexOf('task-lead-hubbot'),
        lessThan(leadOrder.indexOf('task-lead-botA')),
      );

      await tester.enterText(
        find.byKey(const Key('task-create-title-field')),
        '허브봇에게 맡긴 업무',
      );
      await tester.ensureVisible(hubbotChip);
      await tester.pumpAndSettle();
      await tester.tap(hubbotChip);
      await tester.pumpAndSettle();
      expect(tester.widget<ChoiceChip>(hubbotChip).selected, isTrue);

      await tester.tap(find.byKey(const ValueKey('task-create-submit-btn')));
      await tester.pumpAndSettle();

      final createReq = fake.taskPosts.single;
      expect(createReq['title'], '허브봇에게 맡긴 업무');
      expect(createReq['assignees'], ['hubbot']);
      expect(controller.botPeers.any((p) => p.id == 'hubbot'), isFalse);
      expect(tester.takeException(), isNull);
    });

    testWidgets('task detail sheet shows and saves HubBot as assignee', (tester) async {
      final fake = _HubBotPickerFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: AnimatedBuilder(
            animation: controller,
            builder: (_, _) => BoardTab(controller: controller),
          ),
        ),
      );
      await tester.pumpAndSettle();

      final card = find.byKey(const ValueKey('task-card-tap-42'));
      await tester.ensureVisible(card);
      await tester.pumpAndSettle();
      await tester.tap(card);
      await tester.pumpAndSettle();

      final sheet = find.byKey(const ValueKey('task-detail-sheet-42'));
      expect(sheet, findsOneWidget);

      // HubBot assignee chip exists, pinned before the real bot chips.
      final hubbotChip = find.byKey(const ValueKey('task-detail-assignee-hubbot'));
      expect(hubbotChip, findsOneWidget);
      final assigneeOrder = find
          .descendant(of: sheet, matching: find.byType(FilterChip))
          .evaluate()
          .map((e) => _keyValue(e.widget))
          .toList();
      expect(assigneeOrder.first, 'task-detail-assignee-hubbot');

      // Task #42 starts with botA; adding HubBot keeps botA and appends hubbot.
      expect(tester.widget<FilterChip>(
        find.byKey(const ValueKey('task-detail-assignee-botA')),
      ).selected, isTrue);

      await tester.ensureVisible(hubbotChip);
      await tester.pumpAndSettle();
      await tester.tap(hubbotChip);
      await tester.pumpAndSettle();
      expect(tester.widget<FilterChip>(hubbotChip).selected, isTrue);

      final save = find.byKey(const Key('task-detail-save-btn'));
      await tester.ensureVisible(save);
      await tester.pumpAndSettle();
      await tester.tap(save);
      await tester.pumpAndSettle();

      final patchReq = fake.taskPatches.single;
      expect(patchReq['path'], '/api/tasks/42');
      expect(patchReq['assignees'], ['botA', 'hubbot']);
      expect(controller.botPeers.any((p) => p.id == 'hubbot'), isFalse);
      expect(tester.takeException(), isNull);
    });
  });
}
