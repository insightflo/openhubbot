/// Room open lands on the "여기까지 읽었습니다" divider when unread messages exist.
library;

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
class _FakeHub {
  _FakeHub({required this.messages, this.preload = true});

  /// False leaves the room uncached until `/api/messages` answers.
  final bool preload;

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
          'recent_messages': preload ? messages : const <Object>[],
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

Future<HubController> _createController(_FakeHub fake) async {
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

Map<String, dynamic> _msg(int id, String text, {bool unread = false}) {
  final sentAt = DateTime.utc(2026, 12, 9, 1).add(Duration(minutes: id));
  return {
    'id': id,
    'from_id': 'b1',
    'from_alias': '운영봇',
    'to_id': 'me1',
    'room_id': 'direct:b1',
    'text': text,
    'sent_at': sentAt.toIso8601String(),
    'delivered': unread ? 0 : 1,
  };
}

/// `read` delivered messages followed by `unread` undelivered ones.
List<Map<String, dynamic>> _room({required int read, required int unread}) =>
    List.generate(
      read + unread,
      (i) => _msg(i + 1, '점검 메시지 ${i + 1}번', unread: i >= read),
    );

final Finder _divider = find.byKey(const Key('chat-unread-divider'));

Finder _bubble(int id) => find.byKey(ValueKey('msg-bubble-$id'));

Future<HubController> _pumpUnreadRoom(
  WidgetTester tester,
  _FakeHub fake, {
  int? initialApprovalId,
  int? initialHighlightMessageId,
  int? pendingJumpMessageId,
}) async {
  final controller = await _createController(fake);
  addTearDown(() async {
    controller.dispose();
    await fake.dispose();
  });
  if (pendingJumpMessageId != null) {
    controller.setPendingJumpMessage('direct:b1', pendingJumpMessageId);
  }
  await tester.pumpWidget(
    MaterialApp(
      theme: buildLightTheme(),
      home: ChatRoomScreen(
        controller: controller,
        roomId: 'direct:b1',
        initialApprovalId: initialApprovalId,
        initialHighlightMessageId: initialHighlightMessageId,
      ),
    ),
  );
  await tester.pumpAndSettle();
  return controller;
}

Future<void> _disposeRoom(WidgetTester tester) async {
  // Flush the jump highlight timer before the tree is torn down.
  await tester.pump(const Duration(seconds: 2));
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pump();
}

/// The divider sits in the top part of the chat viewport.
void _expectLandedAtDivider(WidgetTester tester, int firstUnreadId) {
  expect(_divider, findsOneWidget);
  expect(_bubble(firstUnreadId), findsOneWidget);
  final viewport = tester.getRect(_chatListFinder);
  final dividerY = tester.getTopLeft(_divider).dy;
  expect(dividerY, greaterThanOrEqualTo(viewport.top));
  expect(dividerY, lessThan(viewport.top + viewport.height * 0.3));
  expect(tester.getTopLeft(_bubble(firstUnreadId)).dy, lessThan(viewport.bottom));
}

Future<void> _emit(WidgetTester tester, _FakeHub fake, int id) async {
  fake.emitMessage(_msg(id, '착지 후 도착한 실시간 메시지', unread: true));
  await tester.pump();
  await tester.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('ChatRoomScreen opens at the unread divider', () {
    for (final preload in [true, false]) {
      testWidgets(
        '${preload ? 'cached' : 'uncached'} room lands at the first unread and '
        'SSE does not snap to the bottom',
        (tester) async {
          final fake = _FakeHub(
            messages: _room(read: 25, unread: 25),
            preload: preload,
          );
          await _pumpUnreadRoom(tester, fake);

          _expectLandedAtDivider(tester, 26);
          expect(_offset(tester), lessThan(_maxExtent(tester) - 140));
          expect(_btnOpacity(tester), 1.0);

          final before = _offset(tester);
          await _emit(tester, fake, 51);
          expect(_offset(tester), closeTo(before, 0.1));

          await tester.tap(_scrollBottomBtnFinder);
          await tester.pumpAndSettle();
          expect(_offset(tester), _maxExtent(tester));

          // The guard is released: the next message is followed again.
          await _emit(tester, fake, 52);
          expect(_offset(tester), _maxExtent(tester));

          await _disposeRoom(tester);
        },
      );
    }

    testWidgets(
      'short unread overflow below the 140px threshold is not snapped away',
      (tester) async {
        // 4 unread rows leave about 50px below the landing spot.
        final fake = _FakeHub(messages: _room(read: 30, unread: 4));
        await _pumpUnreadRoom(tester, fake);

        _expectLandedAtDivider(tester, 31);
        final overflow = _maxExtent(tester) - _offset(tester);
        expect(overflow, greaterThan(8));
        expect(overflow, lessThan(140));
        expect(_btnOpacity(tester), 1.0);

        final before = _offset(tester);
        await _emit(tester, fake, 35);
        expect(_offset(tester), closeTo(before, 0.1));

        // Scrolling to the bottom by hand releases the guard.
        await tester.drag(_chatListFinder, const Offset(0, -600));
        await tester.pumpAndSettle();
        expect(_offset(tester), _maxExtent(tester));
        await _emit(tester, fake, 36);
        expect(_offset(tester), _maxExtent(tester));

        await _disposeRoom(tester);
      },
    );

    testWidgets(
      'unread that already rests at the bottom keeps auto-follow',
      (tester) async {
        final fake = _FakeHub(messages: _room(read: 30, unread: 1));
        await _pumpUnreadRoom(tester, fake);

        expect(_divider, findsOneWidget);
        expect(_offset(tester), _maxExtent(tester));
        expect(_btnOpacity(tester), 0.0);
        await _emit(tester, fake, 32);
        expect(_offset(tester), _maxExtent(tester));

        await _disposeRoom(tester);
      },
    );

    testWidgets(
      'first unread outside the default chat window expands it and lands there',
      (tester) async {
        final fake = _FakeHub(messages: _room(read: 20, unread: 140));
        await _pumpUnreadRoom(tester, fake);

        _expectLandedAtDivider(tester, 21);
        expect(_offset(tester), lessThan(_maxExtent(tester) - 140));

        await _disposeRoom(tester);
      },
    );

    testWidgets(
      'uncached fully-read room opens at the bottom without a divider',
      (tester) async {
        final fake = _FakeHub(
          messages: _room(read: 40, unread: 0),
          preload: false,
        );
        await _pumpUnreadRoom(tester, fake);

        expect(_divider, findsNothing);
        expect(_maxExtent(tester), greaterThan(0));
        expect(_offset(tester), _maxExtent(tester));

        await _disposeRoom(tester);
      },
    );

    testWidgets('a pending jump target wins over the unread divider', (
      tester,
    ) async {
      final fake = _FakeHub(messages: _room(read: 25, unread: 25));
      await _pumpUnreadRoom(tester, fake, pendingJumpMessageId: 5);

      expect(_bubble(5), findsOneWidget);
      expect(_bubble(26), findsNothing);

      await _disposeRoom(tester);
    });

    testWidgets('an approval target wins over the unread divider', (
      tester,
    ) async {
      final fake = _FakeHub(messages: _room(read: 25, unread: 25));
      await _pumpUnreadRoom(
        tester,
        fake,
        initialApprovalId: 77,
        initialHighlightMessageId: 5,
      );

      expect(_bubble(5), findsOneWidget);
      expect(_bubble(26), findsNothing);

      await _disposeRoom(tester);
    });
  });
}
