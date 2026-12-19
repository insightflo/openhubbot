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

/// Issue #208 regression hub: an external system (`teamd-hub`) posts a
/// proactive notice without ever registering a peers row. The CEO opens
/// `direct:teamd-hub` from the inbox respond lane; the room must render as a
/// read-only notice thread and replies must fail with the explicit Korean
/// reason, never the opaque `전송 실패` fallback or the `온라인 0 / 0명`
/// ghost counter.
class _UnregisteredSenderFakeHub {
  _UnregisteredSenderFakeHub({this.emptyPeers = false});

  /// When true the snapshot carries no peers at all, so the client-side
  /// fail-fast guard is skipped and the hub's structured 404 drives the error
  /// snackbar instead (older-hub / pre-roster path).
  final bool emptyPeers;

  final List<StreamController<List<int>>> _sse = [];
  final List<Map<String, dynamic>> messagePosts = [];

  final List<Map<String, dynamic>> messages = [
    {
      'id': 8304,
      'from_id': 'teamd-hub',
      'from_alias': 'teamd-hub',
      'to_id': 'me1',
      'room_id': 'direct:teamd-hub',
      'text': '⚠️ 외부 시스템 알림: 배포 게이트가 열려 있습니다',
      'sent_at': '2026-12-24T01:00:00Z',
      'delivered': 1,
      'from_kind': 'system',
    },
  ];

  /// The broker keeps ghost direct rooms listed for history but flags them so
  /// clients never present them as normal registered 1:1 DM rooms.
  final List<Map<String, dynamic>> rooms = [
    {
      'id': 'direct:teamd-hub',
      'name': 'teamd-hub',
      'members': ['teamd-hub'],
      'bot_relay': false,
      'updated_at': '2026-12-24T01:00:00Z',
      'peer_registered': false,
      'unregistered': true,
    },
  ];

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
          'peers': emptyPeers
              ? const <Map<String, dynamic>>[]
              : [
                  {
                    'id': 'me1',
                    'alias': 'CEO',
                    'role': 'human',
                    'status': 'online',
                  },
                  {
                    'id': 'bot-7wpqhws6',
                    'alias': 'peers-team 리드',
                    'display_name': 'peers-team 리드',
                    'role': 'openbot',
                    'status': 'online',
                  },
                ],
          'recent_messages': messages,
          'rooms': rooms,
          'tasks': const <Map<String, dynamic>>[],
          'task_counts': const {'in_progress': 0},
        });
      }

      if (path.endsWith('/api/messages') && req.method == 'GET') {
        final roomParam = req.url.queryParameters['room_id'];
        final filtered =
            roomParam == null || roomParam.isEmpty
            ? messages
            : messages.where((m) => m['room_id'] == roomParam).toList();
        return _jsonResp({
          'messages': filtered,
          'has_more': false,
          'peer_registered': false,
          'unregistered': true,
        });
      }

      if (path.endsWith('/api/messages') && req.method == 'POST') {
        messagePosts.add(decoded);
        // Structured 404 the live broker returns for replies aimed at an
        // unregistered proactive sender (peer_not_found backward compat).
        return _jsonResp(
          {
            'error': 'peer_not_found',
            'reason': 'unregistered_sender',
            'message': '등록되지 않은 발신자(teamd-hub)라 직접 답장할 수 없습니다.',
          },
          404,
        );
      }

      if (path.endsWith('/api/messages/ack') && req.method == 'POST') {
        return _jsonResp({'ok': true});
      }

      if (path.endsWith('/api/messages/read') && req.method == 'POST') {
        return _jsonResp({'ok': true});
      }

      if (path.endsWith('/api/rooms') && req.method == 'GET') {
        return _jsonResp({'rooms': rooms});
      }

      if (path.endsWith('/api/tasks') && req.method == 'GET') {
        return _jsonResp({
          'tasks': const <Map<String, dynamic>>[],
          'counts': const {'in_progress': 0},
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

Future<HubController> _createController(_UnregisteredSenderFakeHub fake) async {
  SharedPreferences.setMockInitialValues({});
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

Future<void> _pushChatRoom(
  WidgetTester tester, {
  required HubController controller,
  required String roomId,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      theme: buildLightTheme(),
      home: ChatRoomScreen(controller: controller, roomId: roomId),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Issue #208 - unregistered proactive sender direct room', () {
    testWidgets(
      'direct:teamd-hub without a peers row renders the unregistered-sender subtitle, never 온라인 0 / 0명',
      (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final fake = _UnregisteredSenderFakeHub();
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        // The roster is loaded and teamd-hub is genuinely absent from peers.
        expect(controller.peerById('teamd-hub'), isNull);
        expect(controller.peers, isNotEmpty);

        await _pushChatRoom(tester, controller: controller, roomId: 'direct:teamd-hub');

        final subtitle = find.byKey(const ValueKey('chat-appbar-room-subtitle'));
        expect(subtitle, findsOneWidget);
        final subtitleText = tester.widget<Text>(subtitle).data;
        expect(subtitleText, contains('미등록 발신자'));
        expect(subtitleText, isNot(contains('온라인 0 / 0명')));

        // The external notice itself stays visible (persisted, not dropped).
        expect(find.textContaining('외부 시스템 알림'), findsOneWidget);

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
    );

    testWidgets(
      'replying in the unregistered direct room shows the explicit Korean reason snackbar without leaving the client',
      (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final fake = _UnregisteredSenderFakeHub();
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pushChatRoom(tester, controller: controller, roomId: 'direct:teamd-hub');

        await tester.enterText(find.byType(TextField), '답장 시도');
        await tester.pump();
        await tester.tap(find.byKey(const ValueKey('chat-send-btn')));
        await tester.pump(const Duration(milliseconds: 300));

        // Fail-fast: the clear Korean reason, not the opaque 전송 실패 fallback.
        expect(
          find.text('등록되지 않은 발신자라 직접 답장할 수 없습니다'),
          findsOneWidget,
        );
        expect(find.textContaining('전송 실패'), findsNothing);
        // No doomed request ever left the client for the unregistered target.
        expect(fake.messagePosts, isEmpty);

        await tester.pumpAndSettle();
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
    );

    testWidgets(
      'when the roster is not loaded yet, the hub structured 404 still surfaces the same clear reason',
      (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final fake = _UnregisteredSenderFakeHub(emptyPeers: true);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pushChatRoom(tester, controller: controller, roomId: 'direct:teamd-hub');

        await tester.enterText(find.byType(TextField), '답장 시도');
        await tester.pump();
        await tester.tap(find.byKey(const ValueKey('chat-send-btn')));
        await tester.pump(const Duration(milliseconds: 300));

        // The request reached the hub and came back with the structured 404.
        expect(fake.messagePosts, hasLength(1));
        expect(fake.messagePosts.first['to_id'], 'teamd-hub');
        expect(
          find.text('등록되지 않은 발신자라 직접 답장할 수 없습니다'),
          findsOneWidget,
        );
        // No opaque `전송 실패: <raw error>` snackbar (the failed optimistic
        // bubble keeps its fixed `전송 실패` marker label, which is expected).
        expect(find.textContaining('전송 실패: HTTP'), findsNothing);

        await tester.pumpAndSettle();
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
    );
  });
}
