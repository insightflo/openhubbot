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

/// Fake hub for Issue #222: HubBot-only topic rooms (`grp:*` whose members are
/// the human plus `hubbot`) and a multi-bot room that also lists `hubbot`.
/// Every `POST /api/messages` body is recorded so tests can assert `to_ids`.
class _HubBotTopicRoomFakeHub {
  _HubBotTopicRoomFakeHub({
    bool includeHubBotPeer = false,
    this.hubbotInfo = true,
  }) {
    if (includeHubBotPeer) {
      peers.add({
        'id': 'hubbot',
        'alias': 'hubbot',
        'role': 'hubbot',
        'kind': 'hubbot',
        'status': 'online',
        'muted': false,
      });
    }
  }

  final bool hubbotInfo;
  final List<StreamController<List<int>>> _sse = [];
  final List<Map<String, dynamic>> posts = [];

  final List<Map<String, dynamic>> peers = [
    {'id': 'c3ibh36n', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
    {
      'id': 'botA',
      'alias': 'botA',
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
    'configured': true,
  };

  final List<Map<String, dynamic>> rooms = [
    {
      'id': 'grp:mxwu9yakda2d',
      'name': '허브봇 주제방',
      'members': ['c3ibh36n', 'hubbot'],
    },
    {
      'id': 'grp:multi1',
      'name': '멀티봇 주제방',
      'members': ['c3ibh36n', 'botA', 'hubbot'],
    },
  ];

  int _nextId = 100;
  List<Map<String, dynamic>> messages = [];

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
          'tasks': const <Object>[],
          'task_counts': const <String, int>{},
          if (hubbotInfo) 'hubbot': hubbot,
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
            'from_id': decoded['from_id'] ?? 'c3ibh36n',
            'from_alias': 'CEO',
            'to_id': decoded['to_id'] ?? '',
            'room_id': decoded['room_id'] ?? '',
            'text': decoded['text'] ?? '',
            'sent_at': '2026-12-21T01:00:00Z',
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
          'tasks': const <Object>[],
          'counts': const <String, int>{},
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

Future<HubController> _createController(_HubBotTopicRoomFakeHub fake) async {
  final controller = HubController(
    clientFactory: fake.buildClient,
    enableNotifications: false,
    standaloneUpdateFetcher: (_) async => null,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'HubBot Topic Room Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

const _hubOnlyRoom = 'grp:mxwu9yakda2d';
const _multiRoom = 'grp:multi1';

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  group('HubBot-only topic room members and plain send (controller)', () {
    test('roomMembers surfaces one online virtual HubBot (1 / 1)', () async {
      final fake = _HubBotTopicRoomFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      final members = controller.roomMembers(_hubOnlyRoom);
      expect(members.map((p) => p.id).toList(), ['hubbot']);
      expect(members.where((p) => p.isOnline && !p.muted).length, 1);
      // Virtual resident contract stays intact.
      expect(controller.botPeers.any((p) => p.id == 'hubbot'), isFalse);
    });

    test('no duplicate hubbot when the peer list already has hubbot', () async {
      final fake = _HubBotTopicRoomFakeHub(includeHubBotPeer: true);
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      expect(controller.peerById('hubbot'), isNotNull);
      final ids = controller.roomMembers(_hubOnlyRoom).map((p) => p.id);
      expect(ids.where((id) => id == 'hubbot').length, 1);
      final multiIds = controller.roomMembers(_multiRoom).map((p) => p.id);
      expect(multiIds.where((id) => id == 'hubbot').length, 1);
    });

    test('plain send in a HubBot-only room posts to hubbot', () async {
      final fake = _HubBotTopicRoomFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      await controller.sendRoomMessage(
        roomId: _hubOnlyRoom,
        text: '에?',
        replyToId: null,
      );
      final body = fake.messagePosts.last;
      expect(body['room_id'], _hubOnlyRoom);
      expect(body['to_ids'], ['hubbot']);
    });

    test(
      'plain send falls back to hubbot before the HubBot descriptor loads',
      () async {
        final fake = _HubBotTopicRoomFakeHub(hubbotInfo: false);
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        await controller.sendRoomMessage(roomId: _hubOnlyRoom, text: '에?');
        final body = fake.messagePosts.last;
        expect(body['room_id'], _hubOnlyRoom);
        expect(body['to_ids'], ['hubbot']);
      },
    );

    test('multi-bot room plain send and @all target only real bots', () async {
      final fake = _HubBotTopicRoomFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      await controller.sendRoomMessage(
        roomId: _multiRoom,
        text: '다같이 확인해줘',
        replyToId: null,
      );
      expect(fake.messagePosts.last['room_id'], _multiRoom);
      expect(fake.messagePosts.last['to_ids'], ['botA']);

      expect(
        controller.resolveMentionTargets(roomId: _multiRoom, text: '@all 공지'),
        ['botA'],
      );
      // Explicit HubBot mention still routes to HubBot.
      expect(
        controller.resolveMentionTargets(roomId: _multiRoom, text: '@허브봇 요약해줘'),
        ['hubbot'],
      );
    });
  });

  group('HubBot-only topic room surfaces (widgets)', () {
    testWidgets('renders exactly one HubBot chip and one @허브봇 mention', (
      tester,
    ) async {
      final fake = _HubBotTopicRoomFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      await tester.pumpWidget(
        MaterialApp(
          home: ChatRoomScreen(controller: controller, roomId: _hubOnlyRoom),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.textContaining('1 / 1'), findsOneWidget);
      expect(find.widgetWithText(InkWell, '허브봇'), findsOneWidget);

      final composer = find.byType(TextField).last;
      await tester.enterText(composer, '@');
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('chat-mention-menu')), findsOneWidget);
      expect(find.text('@허브봇'), findsOneWidget);
    });
  });
}
