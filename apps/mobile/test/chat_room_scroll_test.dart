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

/// Fake hub with a live `/api/stream` SSE channel so tests can push realtime
/// `message` frames exactly like the real server does.
class _ScrollFakeHub {
  _ScrollFakeHub({required this.messages});

  final List<StreamController<List<int>>> _sse = [];
  final List<Map<String, dynamic>> messages;

  http.StreamedResponse _jsonResp(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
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
          headers: const {'content-type': 'text/event-stream'},
        );
      }

      if (p.endsWith('/api/snapshot')) {
        return _jsonResp({
          'peers': [
            {'id': 'me1', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
            {
              'id': 'b1',
              'alias': '운영봇',
              'display_name': '운영봇',
              'role': 'openbot',
              'status': 'online',
            },
          ],
          'recent_messages': messages,
          'rooms': const [],
          'tasks': const [],
          'task_counts': const {},
        });
      }

      if (p.endsWith('/api/messages') && req.method == 'GET') {
        final roomParam = req.url.queryParameters['room_id'];
        final filtered =
            roomParam == null ||
                roomParam.isEmpty ||
                roomParam == 'history'
            ? messages
            : messages.where((m) => m['room_id'] == roomParam).toList();
        return _jsonResp({'messages': filtered, 'has_more': false});
      }

      if (p.endsWith('/api/messages/ack') && req.method == 'POST') {
        return _jsonResp({'ok': true});
      }

      if (p.endsWith('/api/tasks') && req.method == 'GET') {
        return _jsonResp({'tasks': const [], 'counts': const {}});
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

  /// Pushes one realtime `message` SSE frame through every open stream so the
  /// HubController ingests it exactly like a server push.
  void emitMessage(Map<String, dynamic> msg) {
    messages.add(msg);
    final frame = utf8.encode('event: message\ndata: ${jsonEncode(msg)}\n\n');
    for (final ctrl in _sse) {
      if (!ctrl.isClosed) ctrl.add(frame);
    }
  }

  Future<void> dispose() async {
    for (final ctrl in _sse) {
      if (!ctrl.isClosed) await ctrl.close();
    }
  }
}

Map<String, dynamic> _msg(int id, String text) {
  final sentAt = DateTime.utc(2026, 12, 9, 1).add(Duration(minutes: id));
  return {
    'id': id,
    'from_id': 'b1',
    'from_alias': '운영봇',
    'to_id': 'me1',
    'room_id': 'direct:b1',
    'text': text,
    'sent_at': sentAt.toIso8601String(),
    'delivered': 1,
  };
}

List<Map<String, dynamic>> _longRoomMessages() =>
    List.generate(40, (i) => _msg(i + 1, '스크롤 점검 메시지 ${i + 1}번'));

Future<HubController> _createController(_ScrollFakeHub fake) async {
  SharedPreferences.setMockInitialValues({
    'peers_bridge.language.v1': 'ko',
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

/// The chat message list is the only ListView with an attached controller.
Finder get _chatListFinder => find.byWidgetPredicate(
  (w) => w is ListView && w.controller != null,
);

ScrollController _chatScrollCtrl(WidgetTester tester) =>
    tester.widget<ListView>(_chatListFinder).controller!;

Finder get _scrollBottomBtnFinder =>
    find.byKey(const ValueKey('chat-scroll-to-bottom-btn'));

Finder get _scrollBottomOpacityFinder => find.ancestor(
  of: _scrollBottomBtnFinder,
  matching: find.byType(AnimatedOpacity),
);

double _btnOpacity(WidgetTester tester) =>
    tester.widget<AnimatedOpacity>(_scrollBottomOpacityFinder).opacity;

double _offset(WidgetTester tester) => _chatScrollCtrl(tester).offset;

double _maxExtent(WidgetTester tester) =>
    _chatScrollCtrl(tester).position.maxScrollExtent;

Future<void> _pumpRoom(
  WidgetTester tester,
  HubController controller, {
  bool Function(ScrollNotification)? onNotification,
}) async {
  final app = MaterialApp(
    theme: buildLightTheme(),
    home: ChatRoomScreen(controller: controller, roomId: 'direct:b1'),
  );
  await tester.pumpWidget(
    onNotification == null
        ? app
        : NotificationListener<ScrollNotification>(
            onNotification: onNotification,
            child: app,
          ),
  );
  await tester.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('ChatRoomScreen scroll physics (AlwaysScrollableScrollPhysics)', () {
    testWidgets(
      'message ListView uses AlwaysScrollableScrollPhysics so a 2-message list still accepts drags',
      (tester) async {
        final fake = _ScrollFakeHub(
          messages: [_msg(1, '첫 번째 메시지'), _msg(2, '두 번째 메시지')],
        );
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        final dragStarts = <ScrollStartNotification>[];
        await _pumpRoom(
          tester,
          controller,
          onNotification: (n) {
            if (n is ScrollStartNotification && n.depth == 0) {
              dragStarts.add(n);
            }
            return false;
          },
        );

        final listView = tester.widget<ListView>(_chatListFinder);
        expect(listView.physics, isA<AlwaysScrollableScrollPhysics>());
        expect(
          listView.keyboardDismissBehavior,
          ScrollViewKeyboardDismissBehavior.onDrag,
        );

        // Two short messages fit the 800x600 test viewport so the content
        // itself cannot scroll, yet the drag gesture must still be accepted
        // (overscroll) instead of being ignored by the scroll physics.
        final ctrl = _chatScrollCtrl(tester);
        expect(ctrl.hasClients, isTrue);
        expect(ctrl.position.maxScrollExtent, 0.0);

        final gesture = await tester.startGesture(
          tester.getCenter(_chatListFinder),
        );
        await gesture.moveBy(const Offset(0, -90));
        await tester.pump();

        // The drag was consumed by the chat list itself: a depth-0
        // ScrollStartNotification with real drag details was dispatched.
        expect(
          dragStarts.any((n) => n.dragDetails != null),
          isTrue,
        );
        // Clamping keeps pixels at 0, but the gesture was accepted.
        expect(ctrl.position.pixels, 0.0);

        await gesture.up();
        await tester.pumpAndSettle();

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
    );
  });

  group('ChatRoomScreen SSE scroll snap-back guard', () {
    testWidgets(
      'short list: SSE message during an active drag is queued on the badge without snapping the viewport',
      (tester) async {
        final fake = _ScrollFakeHub(
          messages: [_msg(1, '첫 번째 메시지'), _msg(2, '두 번째 메시지')],
        );
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await _pumpRoom(tester, controller);
        expect(_offset(tester), 0.0);
        expect(_btnOpacity(tester), 0.0);

        // The user starts dragging up and keeps the finger down.
        final gesture = await tester.startGesture(
          tester.getCenter(_chatListFinder),
        );
        await gesture.moveBy(const Offset(0, -120));
        await tester.pump();

        // A new SSE message lands while the finger is still on the list.
        fake.emitMessage(_msg(3, '드래그 중에 도착한 실시간 메시지'));
        await tester.pump();
        await tester.pumpAndSettle();

        // No snap-back: the viewport stays exactly where the user left it.
        expect(_offset(tester), 0.0);
        // The new message is queued on the scroll-to-bottom badge instead.
        expect(_btnOpacity(tester), 1.0);
        expect(find.bySemanticsLabel(RegExp('새 메시지 1개')), findsOneWidget);
        expect(find.textContaining('드래그 중에 도착한 실시간 메시지'), findsWidgets);

        await gesture.up();
        await tester.pumpAndSettle();

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
      semanticsEnabled: true,
    );

    testWidgets(
      'long list: SSE message while scrolled away keeps the reading offset (no snap-back)',
      (tester) async {
        final fake = _ScrollFakeHub(messages: _longRoomMessages());
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await _pumpRoom(tester, controller);
        // Starts auto-followed to the newest message.
        expect(_offset(tester), _maxExtent(tester));
        expect(_btnOpacity(tester), 0.0);

        // The user scrolls up away from the bottom and lets go.
        await tester.drag(_chatListFinder, const Offset(0, 600));
        await tester.pumpAndSettle();
        final before = _offset(tester);
        expect(before, lessThan(_maxExtent(tester) - 140));
        expect(_btnOpacity(tester), 1.0);

        // A new SSE message arrives while the user reads older messages.
        fake.emitMessage(_msg(41, '위로 스크롤한 상태에서 도착한 실시간 메시지'));
        await tester.pump();
        await tester.pumpAndSettle();

        // No snap-back: the offset is untouched and still far from the bottom.
        expect(_offset(tester), closeTo(before, 0.1));
        expect(_offset(tester), lessThan(_maxExtent(tester) - 140));
        expect(_btnOpacity(tester), 1.0);
        expect(find.bySemanticsLabel(RegExp('새 메시지 1개')), findsOneWidget);

        // Manual recovery: tapping the badge returns to the newest message.
        await tester.tap(_scrollBottomBtnFinder);
        await tester.pumpAndSettle();
        expect(_offset(tester), _maxExtent(tester));
        expect(_btnOpacity(tester), 0.0);

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
      semanticsEnabled: true,
    );

    testWidgets(
      'long list: SSE message mid-drag never yanks the viewport while the finger is down',
      (tester) async {
        final fake = _ScrollFakeHub(messages: _longRoomMessages());
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await _pumpRoom(tester, controller);

        // The user drags down toward older messages and keeps the finger
        // pressed on the list.
        final gesture = await tester.startGesture(
          tester.getCenter(_chatListFinder),
        );
        // A single large move is swallowed by touch-slop arena resolution:
        // the drag recognizer accepts at the post-jump position, so the delta
        // never reaches the scroll position. Clear the slop with a short
        // first step (the way WidgetController.drag splits a drag), then
        // drag the real distance while the finger stays down.
        await gesture.moveBy(const Offset(0, 24));
        await tester.pump();
        await gesture.moveBy(const Offset(0, 330));
        await tester.pumpAndSettle();

        final duringDrag = _offset(tester);
        expect(duringDrag, lessThan(_maxExtent(tester) - 140));
        expect(_btnOpacity(tester), 1.0);

        fake.emitMessage(_msg(41, '드래그 중에 도착한 실시간 메시지'));
        await tester.pump();
        await tester.pumpAndSettle();

        // The viewport stays exactly where the user dragged it: no jump or
        // animation toward the (grown) bottom edge while the finger is down.
        expect(_offset(tester), closeTo(duringDrag, 0.1));
        expect(_offset(tester), lessThan(_maxExtent(tester) - 140));
        expect(_btnOpacity(tester), 1.0);
        expect(find.bySemanticsLabel(RegExp('새 메시지 1개')), findsOneWidget);

        await gesture.up();
        await tester.pumpAndSettle();

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
      semanticsEnabled: true,
    );

    testWidgets(
      'control: SSE message while resting at the bottom still auto-follows to the newest message',
      (tester) async {
        final fake = _ScrollFakeHub(messages: _longRoomMessages());
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await _pumpRoom(tester, controller);
        expect(_offset(tester), _maxExtent(tester));
        expect(_btnOpacity(tester), 0.0);

        fake.emitMessage(_msg(41, '바닥에서 도착한 실시간 메시지'));
        await tester.pump();
        await tester.pumpAndSettle();

        // Auto-follow still works when the user is neither dragging nor
        // scrolled away. This keeps the no-snap assertions above honest:
        // if the harness could not detect a snap-back, they would pass
        // vacuously.
        expect(_offset(tester), _maxExtent(tester));
        expect(_btnOpacity(tester), 0.0);
        expect(find.textContaining('바닥에서 도착한 실시간 메시지'), findsWidgets);

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
    );
  });
}
