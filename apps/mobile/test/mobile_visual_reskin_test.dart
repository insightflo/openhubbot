import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// WCAG 2.x relative luminance.
double _relativeLuminance(Color c) {
  double lin(double channel) => channel <= 0.03928
      ? channel / 12.92
      : math.pow((channel + 0.055) / 1.055, 2.4).toDouble();
  return 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
}

double _contrastRatio(Color fg, Color bg) {
  final l1 = _relativeLuminance(fg);
  final l2 = _relativeLuminance(bg);
  final lighter = math.max(l1, l2);
  final darker = math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

Map<String, dynamic> _hubbotPayload({int needsYouCount = 0}) =>
    <String, dynamic>{
      'id': 'hubbot',
      'name': 'hubbot',
      'display_name': '허브봇',
      'kind': 'hubbot',
      'is_builtin': true,
      'status': 'online',
      'online': true,
      'room_id': 'direct:hubbot',
      'activity': 'idle',
      'summary': '내 봇·업무·설정을 안내하는 기본 내장 AI',
      'mode': 'autonomous',
      'configured': true,
      'avatar_id': 'spark',
      'avatar_color': 'teal',
      'needs_you_count': needsYouCount,
    };

class _FakeHub {
  _FakeHub({
    this.includeHubBotPeer = false,
    this.hubbotUnread = false,
    this.hubbotNeedsYouCount = 0,
  });

  final bool includeHubBotPeer;
  final bool hubbotUnread;
  final int hubbotNeedsYouCount;
  final List<StreamController<List<int>>> _sse = [];

  http.StreamedResponse _json(Object data, [int status = 200]) {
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
      if (p == '/api/stream') {
        final ctrl = StreamController<List<int>>();
        _sse.add(ctrl);
        return http.StreamedResponse(
          ctrl.stream,
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }
      if (p == '/api/snapshot') {
        return _json({
          'peers': [
            {'id': 'me1', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
            if (includeHubBotPeer)
              {
                'id': 'hubbot',
                'alias': '허브봇',
                'kind': 'hubbot',
                'role': 'assistant',
                'status': 'online',
              },
          ],
          'recent_messages': [
            {
              'id': 11,
              'from_id': 'hubbot',
              'from_alias': '허브봇',
              'to_id': 'me1',
              'room_id': 'direct:hubbot',
              'text': '무엇을 도와드릴까요?',
              'sent_at': '2026-12-08T01:00:00Z',
              'delivered': hubbotUnread ? 0 : 1,
            },
          ],
          'rooms': const [],
          'tasks': const [],
          'task_counts': const {},
          'hubbot': _hubbotPayload(needsYouCount: hubbotNeedsYouCount),
        });
      }
      if (p == '/api/messages' && req.method == 'GET') {
        return _json({'messages': const [], 'has_more': false});
      }
      if (p == '/api/messages' && req.method == 'POST') {
        return _json({'ok': true, 'id': 99});
      }
      if (p == '/api/version') {
        return _json({
          'server_version': '0.0.0-test',
          'app_version': '0.0.0-test',
          'update_available': false,
        });
      }
      if (p == '/api/voice/config') return _json({'livekit_enabled': false});
      if (p == '/api/telephony/config') return _json({'enabled': false});
      if (p == '/api/peers') return _json({'peers': const []});
      if (p == '/health') return _json({'status': 'ok'});
      return _json(const {});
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

Future<HubController> _createController(_FakeHub fake) async {
  SharedPreferences.setMockInitialValues({});
  final controller = HubController(
    enableNotifications: false,
    reconnectDelays: const [Duration(milliseconds: 20)],
    maxReconnectAttempts: 1,
    clientFactory: fake.buildClient,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Reskin Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Mobile Visual Reskin — palette tokens', () {
    test('Warm & Soft light tokens', () {
      expect(AppColors.lightBg, const Color(0xFFFAF8F5));
      expect(AppColors.chatBgLight, const Color(0xFFF5F2EC));
      expect(AppColors.chatHeaderLight, const Color(0xFFFAF8F5));
      expect(AppColors.lightCard, const Color(0xFFFFFFFF));
      expect(AppColors.lightBorder, const Color(0xFFECE8E1));
      expect(AppColors.lightText, const Color(0xFF1F1D1A));
      expect(AppColors.lightMuted, const Color(0xFF635E57));
      expect(AppColors.lightTeal, const Color(0xFF0F766E));
      expect(buildLightTheme().colorScheme.onPrimary, Colors.white);
      expect(AppColors.myBubbleLight, const Color(0xFFCCFBF1));
      expect(AppColors.peerBubbleLight, const Color(0xFFFFFFFF));
    });

    test('Warm & Soft dark tokens', () {
      expect(AppColors.darkBg, const Color(0xFF141416));
      expect(AppColors.chatBgDark, const Color(0xFF121214));
      expect(AppColors.chatHeaderDark, const Color(0xFF17171A));
      expect(AppColors.darkChrome, const Color(0xFF17171A));
      expect(AppColors.darkPanel, const Color(0xFF1B1B1F));
      expect(AppColors.darkCard, const Color(0xFF1B1B1F));
      expect(AppColors.darkBorder, const Color(0xFF2A292E));
      expect(AppColors.darkBorderSubtle, const Color(0xFF242327));
      expect(AppColors.darkText, const Color(0xFFF4F2EE));
      expect(AppColors.darkMuted, const Color(0xFFA6A29B));
      expect(AppColors.teal, const Color(0xFF2DD4BF));
      expect(AppColors.darkOnTeal, const Color(0xFF062320));
      expect(buildDarkTheme().colorScheme.onPrimary, AppColors.darkOnTeal);
      expect(AppColors.myBubbleDark, const Color(0xFF134E4A));
      expect(AppColors.myBubbleDarkBorder, const Color(0xFF1F6E68));
      expect(AppColors.peerBubbleDark, const Color(0xFF162036));
      expect(AppColors.peerBubbleDarkBorder, const Color(0xFF263554));
    });

    test('Peer B bubble surface stays distinct from the human bubble', () {
      expect(AppColors.peerBubbleDark, isNot(AppColors.myBubbleDark));
      expect(
        AppColors.peerBubbleDarkBorder,
        isNot(AppColors.myBubbleDarkBorder),
      );
    });
  });

  group('Mobile Visual Reskin — WCAG AA contrast', () {
    test(
      'primary, ink, and muted token pairs meet >= 4.5:1 in both themes',
      () {
        expect(
          _contrastRatio(Colors.white, AppColors.lightTeal),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          _contrastRatio(AppColors.darkOnTeal, AppColors.teal),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          _contrastRatio(AppColors.lightText, AppColors.lightBg),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          _contrastRatio(AppColors.lightMuted, AppColors.lightBg),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          _contrastRatio(AppColors.lightMuted, AppColors.lightCard),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          _contrastRatio(AppColors.darkText, AppColors.darkBg),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          _contrastRatio(AppColors.darkMuted, AppColors.darkBg),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          _contrastRatio(AppColors.darkMuted, AppColors.darkCard),
          greaterThanOrEqualTo(4.5),
        );
      },
    );

    test('outgoing/incoming bubbles meet >= 4.5:1 in both themes', () {
      // Concept 1 light: dark ink on soft mint-teal & white peer bubble.
      expect(
        _contrastRatio(AppColors.myBubbleText, AppColors.myBubbleLight),
        greaterThanOrEqualTo(4.5),
      );
      expect(
        _contrastRatio(const Color(0xFF111827), AppColors.peerBubbleLight),
        greaterThanOrEqualTo(4.5),
      );
      // Concept 2 dark: light ink on deep teal & slate peer bubble.
      expect(
        _contrastRatio(AppColors.myBubbleTextDark, AppColors.myBubbleDark),
        greaterThanOrEqualTo(4.5),
      );
      expect(
        _contrastRatio(const Color(0xFFEEF3FB), AppColors.peerBubbleDark),
        greaterThanOrEqualTo(4.5),
      );
    });

    test('bubble text pairs exceed the 7:1 CEO target', () {
      expect(
        _contrastRatio(AppColors.myBubbleText, AppColors.myBubbleLight),
        greaterThanOrEqualTo(7.0),
      );
      expect(
        _contrastRatio(AppColors.myBubbleTextDark, AppColors.myBubbleDark),
        greaterThanOrEqualTo(7.0),
      );
    });
  });

  group('Mobile Visual Reskin — floating pill composer', () {
    Future<HubController> setup(WidgetTester tester) async {
      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });
      return controller;
    }

    Widget wrap(Widget child, ThemeData theme) =>
        MaterialApp(theme: theme, home: child);

    testWidgets('light composer renders as a floating 26-radius pill', (
      tester,
    ) async {
      final controller = await setup(tester);
      await tester.pumpWidget(
        wrap(
          ChatRoomScreen(controller: controller, roomId: 'direct:hubbot'),
          buildLightTheme(),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));

      final pill = tester.widget<Container>(
        find.byKey(const ValueKey('chat-composer-pill')),
      );
      expect(pill.margin, const EdgeInsets.fromLTRB(12, 6, 12, 10));
      final deco = pill.decoration! as BoxDecoration;
      expect(deco.color, Colors.white);
      expect(
        (deco.borderRadius as BorderRadius).topLeft,
        const Radius.circular(26),
      );
      expect(deco.boxShadow, isNotEmpty);
      final border = deco.border as Border;
      expect(border.top.width, 1);
      expect(border.top.color, AppColors.lightBorder);

      // Send action carries the Concept A teal accent.
      final send = tester.widget<FilledButton>(
        find.byKey(const ValueKey('chat-send-btn')),
      );
      expect(
        send.style?.backgroundColor?.resolve(const {}),
        AppColors.lightTeal,
      );
      expect(tester.takeException(), isNull);
    });

    testWidgets('dark composer renders as a floating 26-radius pill', (
      tester,
    ) async {
      final controller = await setup(tester);
      await tester.pumpWidget(
        wrap(
          ChatRoomScreen(controller: controller, roomId: 'direct:hubbot'),
          buildDarkTheme(),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));

      final pill = tester.widget<Container>(
        find.byKey(const ValueKey('chat-composer-pill')),
      );
      expect(pill.margin, const EdgeInsets.fromLTRB(12, 6, 12, 10));
      final deco = pill.decoration! as BoxDecoration;
      expect(deco.color, AppColors.darkCard);
      expect(
        (deco.borderRadius as BorderRadius).topLeft,
        const Radius.circular(26),
      );
      expect(deco.boxShadow, isNotEmpty);
      final border = deco.border as Border;
      expect(border.top.width, 1);
      expect(border.top.color, AppColors.darkBorder);

      final send = tester.widget<FilledButton>(
        find.byKey(const ValueKey('chat-send-btn')),
      );
      expect(send.style?.backgroundColor?.resolve(const {}), AppColors.teal);
      expect(tester.takeException(), isNull);
    });
  });

  group('Mobile Visual Reskin — HubBot featured card', () {
    Future<HubController> setup(
      WidgetTester tester, {
      _FakeHub? fakeOverride,
    }) async {
      final fake = fakeOverride ?? _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });
      return controller;
    }

    testWidgets(
      'pinned HubBot card dedupes the direct row and carries unread/needs-you badges',
      (tester) async {
        final controller = await setup(
          tester,
          fakeOverride: _FakeHub(
            includeHubBotPeer: true,
            hubbotUnread: true,
            hubbotNeedsYouCount: 2,
          ),
        );
        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            home: ChatsTab(controller: controller),
          ),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 120));

        expect(find.byKey(const ValueKey('chats-hubbot-card')), findsOneWidget);
        expect(
          find.byKey(const ValueKey('chat-room-row-direct:hubbot')),
          findsNothing,
          reason: 'HubBot should appear once as the pinned featured card',
        );
        expect(
          find.byKey(const ValueKey('chats-hubbot-unread-badge')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('chats-hubbot-needs-you-pill')),
          findsOneWidget,
        );
        // 'all' is retired from the mobile list: history + direct:hubbot.
        expect(find.text('전체 (2)'), findsOneWidget);

        await tester.tap(find.byKey(const ValueKey('chats-hubbot-card')));
        await tester.pumpAndSettle();
        final room = find.byType(ChatRoomScreen);
        expect(room, findsOneWidget);
        expect(tester.widget<ChatRoomScreen>(room).roomId, 'direct:hubbot');
      },
    );

    testWidgets('light HubBot row is a rounded featured card', (tester) async {
      final controller = await setup(tester);
      await tester.pumpWidget(
        MaterialApp(
          theme: buildLightTheme(),
          home: ChatsTab(controller: controller),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));

      expect(find.byKey(const ValueKey('chats-hubbot-row')), findsOneWidget);
      final card = tester.widget<Container>(
        find.byKey(const ValueKey('chats-hubbot-card')),
      );
      expect(
        card.margin,
        const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
      );
      final deco = card.decoration! as BoxDecoration;
      expect(deco.color, isNull);
      expect(deco.gradient, isA<LinearGradient>());
      expect(
        (deco.borderRadius as BorderRadius).topLeft,
        const Radius.circular(22),
      );
      expect(deco.boxShadow, isNotEmpty);
      // Featured card: subtle teal-mint tint border.
      final border = deco.border as Border;
      expect(
        border.top.color,
        AppColors.chatUnreadLight.withValues(alpha: 0.16),
      );
      expect(tester.takeException(), isNull);
    });

    testWidgets('dark HubBot row is a rounded featured card', (tester) async {
      final controller = await setup(tester);
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: ChatsTab(controller: controller),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));

      final card = tester.widget<Container>(
        find.byKey(const ValueKey('chats-hubbot-card')),
      );
      expect(
        card.margin,
        const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
      );
      final deco = card.decoration! as BoxDecoration;
      expect(deco.color, isNull);
      expect(deco.gradient, isA<LinearGradient>());
      expect(
        (deco.borderRadius as BorderRadius).topLeft,
        const Radius.circular(22),
      );
      expect(deco.boxShadow, isNotEmpty);
      final border = deco.border as Border;
      expect(border.top.color, AppColors.teal.withValues(alpha: 0.24));
      expect(tester.takeException(), isNull);
    });
  });
}
