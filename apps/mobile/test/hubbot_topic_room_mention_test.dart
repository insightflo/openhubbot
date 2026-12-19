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

/// Fake hub for calling HubBot inside topic/group rooms (`@허브봇` / `@hubbot`
/// in `grp:*` and `task:*`). The snapshot advertises a HubBot descriptor while
/// the peers list stays HubBot-free, mirroring the real hub contract, and every
/// `POST /api/messages` body is recorded so tests can assert `to_ids` keeps
/// `hubbot` with the original room id.
class _TopicHubBotFakeHub {
  final List<StreamController<List<int>>> _sse = [];
  final List<Map<String, dynamic>> posts = [];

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

  final Map<String, dynamic> hubbot = {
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
  };

  final List<Map<String, dynamic>> rooms = [
    {
      'id': 'grp:team1',
      'name': '배포 점검 그룹방',
      'members': ['botA', 'botB'],
    },
    {'id': 'task:42', 'name': '업무 #42', 'members': ['botA', 'botB']},
  ];

  final List<Map<String, dynamic>> tasks = [
    {
      'id': 42,
      'title': '릴리즈 검증',
      'status': 'in_progress',
      'assignees': ['botA', 'botB'],
    },
  ];

  int _nextId = 100;
  List<Map<String, dynamic>> messages = [
    {
      'id': 1,
      'from_id': 'me1',
      'from_alias': 'CEO',
      'to_id': 'botA',
      'room_id': 'grp:team1',
      'text': '이번 배포 상태 공유해줘',
      'sent_at': '2026-12-12T00:00:00Z',
      'delivered': 1,
    },
    {
      'id': 2,
      'from_id': 'botA',
      'from_alias': 'botA',
      'to_id': 'me1',
      'room_id': 'grp:team1',
      'text': '빌드와 테스트 모두 통과했습니다.',
      'sent_at': '2026-12-12T00:01:00Z',
      'delivered': 1,
    },
    {
      'id': 10,
      'from_id': 'botA',
      'from_alias': 'botA',
      'to_id': 'me1',
      'room_id': 'task:42',
      'text': '태스크 체크리스트 1차 완료',
      'sent_at': '2026-12-12T00:02:00Z',
      'delivered': 1,
    },
    {
      'id': 11,
      'from_id': 'hubbot',
      'from_alias': '허브봇',
      'to_id': 'me1',
      'room_id': 'task:42',
      'text': '분할 업무 리포트 도착했습니다.',
      'sent_at': '2026-12-12T00:03:00Z',
      'delivered': 1,
    },
  ];

  List<Map<String, dynamic>> get messagePosts =>
      posts.where((p) => p['path'] == '/api/messages').toList();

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
      var decoded = <String, dynamic>{};
      if (rawBody.trim().isNotEmpty) {
        try {
          final obj = jsonDecode(rawBody);
          if (obj is Map<String, dynamic>) decoded = obj;
        } catch (_) {}
      }
      final path = req.url.path;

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
          'task_counts': {'in_progress': 1},
          'hubbot': hubbot,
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
        posts.add({...decoded, 'path': path});
        final id = _nextId++;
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

      if (path.endsWith('/api/tasks')) {
        return _jsonResp({
          'tasks': tasks,
          'counts': {'in_progress': 1},
          'auto_task_enabled': false,
        });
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

Future<HubController> _createController(_TopicHubBotFakeHub fake) async {
  final controller = HubController(
    clientFactory: fake.buildClient,
    enableNotifications: false,
    standaloneUpdateFetcher: (_) async => null,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Topic HubBot Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  group('HubBot topic/group room mention resolution (controller)', () {
    test(
      'resolveMentionTargets resolves @허브봇 and @hubbot in grp: and task: rooms',
      () async {
        final fake = _TopicHubBotFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        expect(
          controller.resolveMentionTargets(
            roomId: 'grp:team1',
            text: '@허브봇 그룹 대화 요약해줘',
          ),
          ['hubbot'],
        );
        expect(
          controller.resolveMentionTargets(
            roomId: 'grp:team1',
            text: '@hubbot summarize this thread',
          ),
          ['hubbot'],
        );
        expect(
          controller.resolveMentionTargets(
            roomId: 'task:42',
            text: '@허브봇 업무 흐름 정리해줘',
          ),
          ['hubbot'],
        );
        expect(
          controller.resolveMentionTargets(
            roomId: 'task:42',
            text: '@hubbot check the checklist',
          ),
          ['hubbot'],
        );
      },
    );

    test('multi-mention keeps hubbot alongside real room bots', () async {
      final fake = _TopicHubBotFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      final grp = controller.resolveMentionTargets(
        roomId: 'grp:team1',
        text: '@허브봇 @botA 확인해줘',
      );
      expect(grp, containsAll(<String>['hubbot', 'botA']));
      expect(grp.length, 2);

      final task = controller.resolveMentionTargets(
        roomId: 'task:42',
        text: '@hubbot @botB 상태 보고',
      );
      expect(task, containsAll(<String>['hubbot', 'botB']));
      expect(task.length, 2);
    });

    test(
      'HubBot stays a virtual resident: broadcast targets and peer lists untouched',
      () async {
        final fake = _TopicHubBotFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        // Plain text and @all still broadcast to the real members only.
        expect(
          controller.resolveMentionTargets(
            roomId: 'grp:team1',
            text: '다같이 확인해줘',
          ),
          ['botA', 'botB'],
        );
        expect(
          controller.resolveMentionTargets(
            roomId: 'grp:team1',
            text: '@all 공지',
          ),
          ['botA', 'botB'],
        );
        // The all-room pool never grows a HubBot entry.
        expect(
          controller.resolveMentionTargets(
            roomId: 'all',
            text: '@허브봇 요약해줘',
          ),
          isNot(contains('hubbot')),
        );

        // Virtual resident contract: no HubBot in the raw peer surfaces.
        expect(controller.botPeers.any((p) => p.id == 'hubbot'), isFalse);
        expect(controller.peerById('hubbot'), isNull);

        final virtual = controller.virtualHubBotPeer();
        expect(virtual, isNotNull);
        expect(virtual!.id, 'hubbot');
        expect(virtual.label, '허브봇');
        expect(virtual.alias, 'hubbot');
        expect(virtual.isOnline, isTrue);
      },
    );

    test(
      'sending @허브봇 in a grp: room posts hubbot in to_ids with room id intact',
      () async {
        final fake = _TopicHubBotFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '@허브봇 그룹 대화 요약해줘',
        );

        final body = fake.messagePosts.last;
        expect(body['room_id'], 'grp:team1');
        expect(body['to_id'], isNull);
        expect(body['to_ids'], ['hubbot']);
      },
    );

    test(
      'chip-selected hubbot target posts to_ids with hubbot in grp: and task: rooms',
      () async {
        final fake = _TopicHubBotFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '그룹 대화 요약 부탁해',
          mentionPeerIds: ['hubbot'],
        );
        expect(fake.messagePosts.last['room_id'], 'grp:team1');
        expect(fake.messagePosts.last['to_ids'], ['hubbot']);

        await controller.sendRoomMessage(
          roomId: 'task:42',
          text: '진행 상태 정리해줘',
          mentionPeerIds: ['hubbot'],
        );
        expect(fake.messagePosts.last['room_id'], 'task:42');
        expect(fake.messagePosts.last['to_ids'], ['hubbot']);
      },
    );

    test(
      'replying with a typed hubbot mention is not hijacked by auto-reply',
      () async {
        final fake = _TopicHubBotFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '@허브봇 요약해줘',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        final body = fake.messagePosts.last;
        expect(body['room_id'], 'grp:team1');
        expect(body['to_ids'], ['hubbot']);
        expect(body['reply_to_id'], 2);

        // Replying to a HubBot message routes back to HubBot, not the room.
        await controller.sendRoomMessage(
          roomId: 'task:42',
          text: '고마워',
          replyToId: 11,
          replyToSenderId: 'hubbot',
        );
        expect(fake.messagePosts.last['room_id'], 'task:42');
        expect(fake.messagePosts.last['to_ids'], ['hubbot']);
      },
    );

    test(
      'plain group send keeps real members only (regression guard)',
      () async {
        final fake = _TopicHubBotFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '다같이 확인해줘',
        );
        final body = fake.messagePosts.last;
        expect(body['room_id'], 'grp:team1');
        expect(body['to_ids'], ['botA', 'botB']);
      },
    );
  });

  group('HubBot topic/group room mention surfaces (widgets)', () {
    testWidgets(
      'grp: room mention autocomplete offers HubBot by label and alias',
      (tester) async {
        final fake = _TopicHubBotFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        await tester.pumpWidget(
          MaterialApp(
            home: ChatRoomScreen(controller: controller, roomId: 'grp:team1'),
          ),
        );
        await tester.pumpAndSettle();

        final composer = find.byType(TextField).last;

        // Typing '@' lists the virtual HubBot alongside room bots.
        await tester.enterText(composer, '@');
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('chat-mention-menu')), findsOneWidget);
        expect(find.text('@허브봇'), findsOneWidget);

        // '@hub' filters through the `hubbot` alias, not the Korean label.
        await tester.enterText(composer, '@hub');
        await tester.pumpAndSettle();
        expect(find.text('@허브봇'), findsOneWidget);

        // Picking the HubBot row inserts the mention into the composer.
        await tester.tap(find.text('@허브봇'));
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('chat-mention-menu')), findsNothing);
        expect(
          tester.widget<TextField>(composer).controller?.text,
          '@허브봇 ',
        );
      },
    );

    testWidgets('task: room mention autocomplete offers HubBot', (
      tester,
    ) async {
      final fake = _TopicHubBotFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      await tester.pumpWidget(
        MaterialApp(
          home: ChatRoomScreen(controller: controller, roomId: 'task:42'),
        ),
      );
      await tester.pumpAndSettle();

      final composer = find.byType(TextField).last;
      await tester.enterText(composer, '@허');
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('chat-mention-menu')), findsOneWidget);
      expect(find.text('@허브봇'), findsOneWidget);

      await tester.enterText(composer, '@hubbot');
      await tester.pumpAndSettle();
      expect(find.text('@허브봇'), findsOneWidget);
    });

    testWidgets(
      'grp: room bottom target chips include a tappable HubBot chip',
      (tester) async {
        final fake = _TopicHubBotFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        await tester.pumpWidget(
          MaterialApp(
            home: ChatRoomScreen(controller: controller, roomId: 'grp:team1'),
          ),
        );
        await tester.pumpAndSettle();

        // The virtual HubBot renders as a member chip without joining members.
        final hubbotChip = find.widgetWithText(InkWell, '허브봇');
        expect(hubbotChip, findsOneWidget);

        // Selecting the chip marks it with '@' and retargets the composer hint.
        await tester.tap(hubbotChip);
        await tester.pumpAndSettle();
        expect(find.widgetWithText(InkWell, '@허브봇'), findsOneWidget);
        expect(find.text('허브봇에게 전송…'), findsOneWidget);
      },
    );

    testWidgets(
      'sending from the grp: room UI with HubBot selected posts hubbot in to_ids',
      (tester) async {
        final fake = _TopicHubBotFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        await tester.pumpWidget(
          MaterialApp(
            home: ChatRoomScreen(controller: controller, roomId: 'grp:team1'),
          ),
        );
        await tester.pumpAndSettle();

        // Pick HubBot from the mention autocomplete, type the ask, send.
        final composer = find.byType(TextField).last;
        await tester.enterText(composer, '@허');
        await tester.pumpAndSettle();
        await tester.tap(find.text('@허브봇'));
        await tester.pumpAndSettle();
        await tester.enterText(composer, '@허브봇 그룹 대화 요약해줘');
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('chat-send-btn')));
        await tester.pumpAndSettle();

        final body = fake.messagePosts.last;
        expect(body['room_id'], 'grp:team1');
        expect(body['to_id'], isNull);
        expect((body['to_ids'] as List).contains('hubbot'), isTrue);
      },
    );
  });
}
