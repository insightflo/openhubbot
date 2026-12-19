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

/// Raw room-id arrow suffix fix: inside a group room, a message addressed to
/// the room itself (`to_id: 'grp:infra'`) must NOT leak the raw id into the
/// timeline (`Kubai → grp:infra` sender row, `→ grp:infra` fan-out route),
/// while a message targeting a specific peer keeps its `→ <PeerName>` label.
class _GroupTargetFakeHub {
  final List<StreamController<List<int>>> _sse = [];

  final List<Map<String, dynamic>> peers = [
    {'id': 'me1', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
    {
      'id': 'bot_kubai',
      'alias': 'Kubai',
      'role': 'openbot',
      'status': 'online',
    },
    {
      'id': 'bot_hermes',
      'alias': 'Hermes',
      'role': 'openbot',
      'status': 'online',
    },
  ];

  final List<Map<String, dynamic>> rooms = [
    {
      'id': 'grp:infra',
      'name': '인프라 점검',
      'members': ['bot_kubai', 'bot_hermes'],
    },
  ];

  // Messages are 10 minutes apart (beyond the 5 minute sender-group window)
  // so each timeline item renders its own sender row and route label.
  final List<Map<String, dynamic>> messages = [
    {
      'id': 1,
      'from_id': 'bot_kubai',
      'from_alias': 'Kubai',
      'to_id': 'grp:infra', // room itself: must NOT render `→ grp:infra`
      'room_id': 'grp:infra',
      'text': '인프라 점검 시작합니다.',
      'sent_at': '2026-12-15T09:00:00Z',
      'delivered': 1,
    },
    {
      'id': 2,
      'from_id': 'bot_kubai',
      'from_alias': 'Kubai',
      'to_id': 'bot_hermes', // real peer target: keeps `→ Hermes`
      'room_id': 'grp:infra',
      'text': 'Hermes, 로그 확인 부탁드려요.',
      'sent_at': '2026-12-15T09:10:00Z',
      'delivered': 1,
    },
    {
      'id': 3,
      'from_id': 'me1',
      'from_alias': 'CEO',
      'to_id': 'bot_hermes', // my single-target fan-out: keeps `→ Hermes`
      'room_id': 'grp:infra',
      'text': 'Hermes, 상태 보고해줘.',
      'sent_at': '2026-12-15T09:20:00Z',
      'delivered': 1,
    },
    {
      'id': 4,
      'from_id': 'me1',
      'from_alias': 'CEO',
      'to_id': 'grp:infra', // my fan-out to the room: no raw route label
      'room_id': 'grp:infra',
      'text': '다같이 확인해줘.',
      'sent_at': '2026-12-15T09:30:00Z',
      'delivered': 1,
    },
    {
      'id': 5,
      'from_id': 'bot_kubai',
      'from_alias': 'Kubai',
      'to_id': 'all', // broadcast target: must NOT render `→ all`
      'room_id': 'grp:infra',
      'text': '전체 공지 공유합니다.',
      'sent_at': '2026-12-15T09:40:00Z',
      'delivered': 1,
    },
  ];

  http.StreamedResponse _jsonResp(Object data) {
    final bytes = utf8.encode(jsonEncode(data));
    return http.StreamedResponse(
      Stream.value(bytes),
      200,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
      await bodyStream.bytesToString();
      final p = req.url.path;

      if (p.endsWith('/api/stream')) {
        final ctrl = StreamController<List<int>>();
        _sse.add(ctrl);
        return http.StreamedResponse(
          ctrl.stream,
          200,
          headers: {'content-type': 'text/event-stream'},
        );
      }
      if (p.endsWith('/api/snapshot')) {
        return _jsonResp({
          'peers': peers,
          'recent_messages': messages,
          'rooms': rooms,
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
        return _jsonResp({'ok': true, 'id': 99});
      }
      if (p.endsWith('/api/messages/read') && req.method == 'POST') {
        return _jsonResp({'ok': true});
      }
      if (p.endsWith('/api/rooms') && req.method == 'GET') {
        return _jsonResp({'rooms': rooms});
      }
      if (p.endsWith('/api/tasks')) {
        return _jsonResp({
          'tasks': const [],
          'counts': const {},
          'auto_task_enabled': false,
        });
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
      return _jsonResp(const {});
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

Future<HubController> _createController(_GroupTargetFakeHub fake) async {
  final controller = HubController(
    clientFactory: fake.buildClient,
    enableNotifications: false,
    standaloneUpdateFetcher: (_) async => null,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Group Target Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  testWidgets(
    'group room hides raw room-id arrow suffix but keeps peer target labels',
    (tester) async {
      // Tall viewport so the lazy timeline ListView builds every message.
      tester.view.physicalSize = const Size(400, 1800);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final fake = _GroupTargetFakeHub();
      addTearDown(fake.dispose);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);

      await tester.pumpWidget(
        MaterialApp(
          home: ChatRoomScreen(controller: controller, roomId: 'grp:infra'),
        ),
      );
      await tester.pumpAndSettle();

      // 1) Room-id targets never leak the raw id behind an arrow, neither on
      //    bot sender rows (botToBotSuffix) nor on my fan-out routes.
      expect(find.textContaining('→ grp:infra'), findsNothing);
      expect(find.textContaining('→ all'), findsNothing);

      // 2) The room-targeted bot message renders a plain sender row.
      final senderRow1 = find.byKey(const ValueKey('msg-sender-1'));
      expect(senderRow1, findsOneWidget);
      expect(tester.widget<Text>(senderRow1).data, 'Kubai');

      // 3) A bot message targeting a specific peer keeps `→ <PeerName>`.
      final senderRow2 = find.byKey(const ValueKey('msg-sender-2'));
      expect(senderRow2, findsOneWidget);
      expect(tester.widget<Text>(senderRow2).data, 'Kubai → Hermes');

      // 4) My own single-target fan-out still shows the `→ Hermes` route.
      expect(find.text('→ Hermes'), findsOneWidget);
    },
  );
}
