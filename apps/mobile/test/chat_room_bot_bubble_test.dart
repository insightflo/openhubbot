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

class _BotBubbleFakeHub {
  _BotBubbleFakeHub({
    required this.messages,
    this.approvals = const <Map<String, dynamic>>[],
  });

  final List<StreamController<List<int>>> _sse = [];
  final List<Map<String, dynamic>> messages;
  final List<Map<String, dynamic>> approvals;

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
          'hubbot': {
            'online': true,
            'status': 'online',
            'display_name': '허브봇',
          },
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
          ],
          'recent_messages': messages,
          'approvals': approvals,
          'rooms': [
            {
              'id': 'grp:ops',
              'name': '운영 협업방',
              'members': ['me1', 'hubbot', 'b1'],
            },
          ],
          'tasks': const [],
          'task_counts': const {},
        });
      }
      if (p.endsWith('/api/messages') && req.method == 'GET') {
        return _jsonResp({'messages': messages, 'has_more': false});
      }
      if (p.endsWith('/api/messages/ack')) {
        return _jsonResp({'ok': true});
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

Future<HubController> _createController(_BotBubbleFakeHub fake) async {
  SharedPreferences.setMockInitialValues({'peers_bridge.language.v1': 'ko'});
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

class _OverflowCapture {
  final List<String> errors = <String>[];
  void Function(FlutterErrorDetails)? _previous;

  void install() {
    _previous = FlutterError.onError;
    FlutterError.onError = (details) {
      final msg = details.exceptionAsString();
      if (msg.contains('overflowed') || msg.contains('RenderFlex')) {
        errors.add(msg);
      }
      _previous?.call(details);
    };
  }

  void restore() {
    FlutterError.onError = _previous;
  }
}

Future<void> _pumpRoomAt360(
  WidgetTester tester, {
  required HubController controller,
  required ThemeData theme,
}) async {
  tester.view.devicePixelRatio = 1.0;
  tester.view.physicalSize = const Size(360, 640);
  addTearDown(() {
    tester.view.resetPhysicalSize();
    tester.view.resetDevicePixelRatio();
  });

  await tester.pumpWidget(
    MediaQuery(
      data: const MediaQueryData(
        size: Size(360, 640),
        devicePixelRatio: 1.0,
        textScaler: TextScaler.linear(1.3),
      ),
      child: MaterialApp(
        theme: theme,
        home: ChatRoomScreen(controller: controller, roomId: 'grp:ops'),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

Finder _verticalTimelineScrollable() => find
    .byWidgetPredicate(
      (w) =>
          w is Scrollable &&
          (w.axisDirection == AxisDirection.down ||
              w.axisDirection == AxisDirection.up),
    )
    .first;

BoxDecoration _bubbleDecoration(WidgetTester tester, int id) {
  final container = tester.widget<AnimatedContainer>(
    find.byKey(ValueKey('msg-bubble-$id')),
  );
  return container.decoration! as BoxDecoration;
}

BoxConstraints _bubbleConstraints(WidgetTester tester, int id) {
  final container = tester.widget<AnimatedContainer>(
    find.byKey(ValueKey('msg-bubble-$id')),
  );
  return container.constraints!;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Issue #521 — Left-side bot/HubBot per-message bubbles', () {
    for (final isDark in [false, true]) {
      final modeLabel = isDark ? 'Dark' : 'Light';

      testWidgets(
        '$modeLabel 360x640@1.3x: distinct rounded bubbles, grouping preserved, dividers clean, zero overflow',
        (tester) async {
          final fake = _BotBubbleFakeHub(
            messages: [
              {
                'id': 1,
                'from_id': 'me1',
                'from_alias': 'CEO',
                'to_id': 'grp:ops',
                'room_id': 'grp:ops',
                'text': '오늘 배포 상태 확인해줘',
                'sent_at': '2026-12-08T01:00:00Z',
                'delivered': 1,
              },
              {
                'id': 2,
                'from_id': 'hubbot',
                'from_alias': '허브봇',
                'to_id': 'me1',
                'room_id': 'grp:ops',
                'text': '허브봇 점검 완료: 전 서비스 정상입니다.',
                'sent_at': '2026-12-08T01:01:00Z',
                'delivered': 1,
              },
              {
                'id': 3,
                'from_id': 'b1',
                'from_alias': '운영봇',
                'to_id': 'me1',
                'room_id': 'grp:ops',
                'text': '첫 번째 연속 메시지입니다.',
                'sent_at': '2026-12-08T01:02:00Z',
                'delivered': 1,
              },
              {
                'id': 4,
                'from_id': 'b1',
                'from_alias': '운영봇',
                'to_id': 'me1',
                'room_id': 'grp:ops',
                'text': '두 번째 연속 메시지입니다.',
                'sent_at': '2026-12-08T01:03:00Z',
                'delivered': 1,
              },
              {
                'id': 5,
                'from_id': 'b1',
                'from_alias': '운영봇',
                'to_id': 'me1',
                'room_id': 'grp:ops',
                'text': '안 읽은 후속 알림입니다.',
                'sent_at': '2026-12-08T01:04:00Z',
                'delivered': 0,
              },
            ],
          );
          final controller = await _createController(fake);
          final trap = _OverflowCapture()..install();
          addTearDown(() async {
            trap.restore();
            await tester.pumpWidget(const SizedBox.shrink());
            await tester.pump();
            controller.dispose();
            await fake.dispose();
          });

          await _pumpRoomAt360(
            tester,
            controller: controller,
            theme: isDark ? buildDarkTheme() : buildLightTheme(),
          );

          final expectedPeerBg = isDark
              ? AppColors.peerBubbleDark
              : AppColors.peerBubbleLight;
          final expectedPeerBorder = isDark
              ? AppColors.peerBubbleDarkBorder
              : AppColors.lightBorder;
          final expectedMyBg = isDark
              ? AppColors.myBubbleDark
              : AppColors.myBubbleLight;

          // Unread divider renders cleanly above message 5.
          expect(find.byKey(const Key('chat-unread-divider')), findsOneWidget);

          // Scroll to verify consecutive regular bot bubbles (3 & 4) are both visible.
          await tester.scrollUntilVisible(
            find.byKey(const ValueKey('msg-bubble-3')),
            -180,
            scrollable: _verticalTimelineScrollable(),
          );
          await tester.pumpAndSettle();

          // Consecutive messages 3 & 4 from the same bot preserve 5-min grouping:
          // msg 3 has sender header + avatar; msg 4 collapses both.
          expect(find.byKey(const ValueKey('msg-sender-3')), findsOneWidget);
          expect(find.byKey(const ValueKey('msg-avatar-3')), findsOneWidget);
          expect(find.byKey(const ValueKey('msg-sender-4')), findsNothing);
          expect(find.byKey(const ValueKey('msg-avatar-4')), findsNothing);

          // Both consecutive bot messages render distinct rounded peer bubbles
          // with non-zero vertical separation.
          final deco3 = _bubbleDecoration(tester, 3);
          final deco4 = _bubbleDecoration(tester, 4);
          expect(deco3.color, expectedPeerBg);
          expect(deco4.color, expectedPeerBg);
          expect(deco3.color, isNot(Colors.transparent));
          expect(deco3.color, isNot(expectedMyBg));
          expect((deco3.border! as Border).top.color, expectedPeerBorder);
          expect((deco4.border! as Border).top.color, expectedPeerBorder);

          final radius3 = deco3.borderRadius! as BorderRadius;
          final radius4 = deco4.borderRadius! as BorderRadius;
          expect(radius3.topLeft.x, AppRadius.bubbleTail);
          expect(radius3.bottomLeft.x, AppRadius.bubble);
          expect(radius4.topLeft.x, AppRadius.bubble);
          expect(radius4.bottomLeft.x, AppRadius.bubble);

          final rect3 = tester.getRect(
            find.byKey(const ValueKey('msg-bubble-3')),
          );
          final rect4 = tester.getRect(
            find.byKey(const ValueKey('msg-bubble-4')),
          );
          expect(rect4.top, greaterThan(rect3.bottom));

          // Scroll to top to verify date divider, user right bubble (1), and HubBot bubble (2).
          await tester.scrollUntilVisible(
            find.byKey(const ValueKey('date-pill-1')),
            -240,
            scrollable: _verticalTimelineScrollable(),
          );
          await tester.pumpAndSettle();

          expect(find.byKey(const ValueKey('date-pill-1')), findsOneWidget);
          final deco1 = _bubbleDecoration(tester, 1);
          final deco2 = _bubbleDecoration(tester, 2);
          expect(deco1.color, expectedMyBg);
          expect(deco2.color, expectedPeerBg);
          expect(deco2.color, isNot(Colors.transparent));
          expect(deco2.color, isNot(deco1.color));
          expect((deco2.border! as Border).top.color, expectedPeerBorder);

          expect(trap.errors, isEmpty);
          expect(tester.takeException(), isNull);
        },
      );

      testWidgets(
        '$modeLabel 360x640@1.3x: rich content inside left bubbles preserves full width without double-card clutter or overflow',
        (tester) async {
          final fake = _BotBubbleFakeHub(
            messages: [
              {
                'id': 10,
                'from_id': 'me1',
                'from_alias': 'CEO',
                'to_id': 'grp:ops',
                'room_id': 'grp:ops',
                'text': '상세 점검 결과랑 승인 요청 보내줘',
                'sent_at': '2026-12-08T01:00:00Z',
                'delivered': 1,
              },
              {
                'id': 11,
                'from_id': 'hubbot',
                'from_alias': '허브봇',
                'to_id': 'me1',
                'room_id': 'grp:ops',
                'reply_to_id': 10,
                'reply_to_from_id': 'me1',
                'reply_to_alias': 'CEO',
                'reply_to_text': '상세 점검 결과랑 승인 요청 보내줘',
                'text':
                    '**배포 상태 보고** — 지연 없이 정상 처리되었습니다.\n\n'
                    '| 항목 | 상태 | 수치 |\n'
                    '| --- | --- | ---: |\n'
                    '| API | OK | 18ms |\n'
                    '| Worker | OK | 32ms |\n\n'
                    '```dart\nfinal healthy = true;\n```\n\n'
                    '[[report:99|배포 상세 보고서]]\n\n'
                    '[선택지]\n- 프로덕션 반영\n- 스테이징 유지',
                'trace': {
                  'duration_ms': 1150,
                  'steps': [
                    {'name': 'inspect', 'status': 'done', 'duration_ms': 500},
                    {'name': 'draft', 'status': 'done', 'duration_ms': 650},
                  ],
                },
                'attachments': [
                  {
                    'id': 'att-log-1',
                    'name': 'deploy-check.log',
                    'mime_type': 'text/plain',
                    'size': 2048,
                  },
                ],
                'sent_at': '2026-12-08T01:01:00Z',
                'delivered': 1,
              },
              {
                'id': 12,
                'from_id': 'b1',
                'from_alias': '운영봇',
                'to_id': 'me1',
                'room_id': 'grp:ops',
                'text': '운영 배포 승인을 요청합니다.',
                'sent_at': '2026-12-08T01:02:00Z',
                'delivered': 1,
              },
            ],
            approvals: [
              {
                'id': 77,
                'requester_id': 'b1',
                'requester_alias': '운영봇',
                'target_human_id': 'me1',
                'source_room_id': 'grp:ops',
                'source_message_id': 12,
                'relay_message_id': 12,
                'title': '프로덕션 배포 승인',
                'summary': '모바일 앱 및 브로커 변경사항을 반영합니다.',
                'status': 'pending',
                'created_at': '2026-12-08T01:02:00Z',
              },
            ],
          );
          final controller = await _createController(fake);
          final trap = _OverflowCapture()..install();
          addTearDown(() async {
            trap.restore();
            await tester.pumpWidget(const SizedBox.shrink());
            await tester.pump();
            controller.dispose();
            await fake.dispose();
          });

          await _pumpRoomAt360(
            tester,
            controller: controller,
            theme: isDark ? buildDarkTheme() : buildLightTheme(),
          );

          final expectedPeerBg = isDark
              ? AppColors.peerBubbleDark
              : AppColors.peerBubbleLight;

          // Approval card inside bubble 12 uses a recessed surface distinct
          // from peerBubble (no white-on-white double card).
          expect(find.byKey(const ValueKey('approval-card-77')), findsOneWidget);
          final approvalCard = tester.widget<Container>(
            find.byKey(const ValueKey('approval-card-77')),
          );
          final approvalDeco = approvalCard.decoration! as BoxDecoration;
          expect(approvalDeco.color, isNot(expectedPeerBg));
          expect(
            _bubbleConstraints(tester, 12).maxWidth,
            double.infinity,
          );

          // Scroll up to inspect rich HubBot message 11.
          await tester.scrollUntilVisible(
            find.byKey(const ValueKey('msg-trace-row-11')),
            -220,
            scrollable: _verticalTimelineScrollable(),
          );
          await tester.pumpAndSettle();

          expect(find.byKey(const ValueKey('msg-trace-row-11')), findsOneWidget);
          expect(
            find.byKey(const ValueKey('msg-quote-jump-11')),
            findsOneWidget,
          );
          expect(
            find.byKey(const ValueKey('md-table-container')),
            findsOneWidget,
          );
          expect(
            _bubbleConstraints(tester, 11).maxWidth,
            double.infinity,
          );

          // Left rich bubble stretches to the full column right of the avatar
          // (wider than the 78% right-bubble cap minus padding).
          final bubble11Rect = tester.getRect(
            find.byKey(const ValueKey('msg-bubble-11')),
          );
          expect(bubble11Rect.width, greaterThan(270));
          expect(bubble11Rect.right, lessThanOrEqualTo(360));

          // Scroll slightly down to inspect report link card, quick choices, and attachment.
          await tester.scrollUntilVisible(
            find.byKey(const ValueKey('hubbot-report-link-card')),
            180,
            scrollable: _verticalTimelineScrollable(),
          );
          await tester.pumpAndSettle();

          expect(
            find.byKey(const ValueKey('hubbot-report-link-card')),
            findsOneWidget,
          );
          final linkCardMaterial = tester.widget<Material>(
            find.ancestor(
              of: find.byKey(const ValueKey('hubbot-report-link-card')),
              matching: find.byType(Material),
            ).first,
          );
          // Inset report card surface stays distinct from peerBubble and uses
          // concentric inner radius smaller than outer AppRadius.bubble.
          expect(linkCardMaterial.color, isNot(expectedPeerBg));
          final linkRadius =
              (linkCardMaterial.borderRadius! as BorderRadius).topLeft.x;
          expect(linkRadius, lessThan(AppRadius.bubble));

          expect(find.text('프로덕션 반영'), findsOneWidget);
          expect(find.text('스테이징 유지'), findsOneWidget);
          expect(find.text('deploy-check.log'), findsOneWidget);

          expect(trap.errors, isEmpty);
          expect(tester.takeException(), isNull);
        },
      );
    }

    testWidgets(
      'Left bot bubble preserves long-press actions sheet and reply/quote flow',
      (tester) async {
        final fake = _BotBubbleFakeHub(
          messages: [
            {
              'id': 20,
              'from_id': 'me1',
              'from_alias': 'CEO',
              'to_id': 'grp:ops',
              'room_id': 'grp:ops',
              'text': '원본 질문입니다.',
              'sent_at': '2026-12-08T01:00:00Z',
              'delivered': 1,
            },
            {
              'id': 21,
              'from_id': 'b1',
              'from_alias': '운영봇',
              'to_id': 'me1',
              'room_id': 'grp:ops',
              'reply_to_id': 20,
              'reply_to_from_id': 'me1',
              'reply_to_alias': 'CEO',
              'reply_to_text': '원본 질문입니다.',
              'text': '길게 눌러 액션 시트를 열 수 있는 봇 메시지입니다.',
              'sent_at': '2026-12-08T01:01:00Z',
              'delivered': 1,
            },
          ],
        );
        final controller = await _createController(fake);
        addTearDown(() async {
          await tester.pumpWidget(const SizedBox.shrink());
          await tester.pump();
          controller.dispose();
          await fake.dispose();
        });

        await _pumpRoomAt360(
          tester,
          controller: controller,
          theme: buildLightTheme(),
        );

        // Quote jump tap works cleanly without throwing.
        final quoteJump = find.byKey(const ValueKey('msg-quote-jump-21'));
        expect(quoteJump, findsOneWidget);
        await tester.tap(quoteJump);
        await tester.pumpAndSettle();

        // Long-press opens message actions sheet with Reply / Star / Select.
        await tester.longPress(find.byKey(const ValueKey('msg-bubble-21')));
        await tester.pumpAndSettle();

        expect(find.byKey(const ValueKey('msg-action-star')), findsOneWidget);
        expect(find.byKey(const ValueKey('msg-action-select')), findsOneWidget);
        expect(find.text('인용 답장'), findsOneWidget);

        // Choosing Reply populates the composer quote banner.
        await tester.tap(find.text('인용 답장'));
        await tester.pumpAndSettle();
        expect(
          find.textContaining('길게 눌러 액션 시트를 열 수 있는 봇 메시지입니다.'),
          findsWidgets,
        );
        expect(tester.takeException(), isNull);
      },
    );
  });
}
