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
import 'package:peers_bridge_mobile/widgets/bot_avatar.dart';

/// H2 fake hub: one group room, one direct bot room and one task topic room
/// whose names mirror the real phone-viewport repro cases.
class _AppBarTitleFakeHub {
  _AppBarTitleFakeHub({this.hubbotAvatarId = 'spark'});

  final String hubbotAvatarId;

  final List<StreamController<List<int>>> _sse = [];

  final List<Map<String, dynamic>> messages = [
    {
      'id': 1,
      'from_id': 'b1',
      'from_alias': 'Archil',
      'to_id': 'me1',
      'room_id': 'grp:hackathon',
      'text': 'Hackathon kickoff — Archil here.',
      'sent_at': '2026-12-24T01:00:00Z',
      'delivered': 1,
    },
    {
      'id': 2,
      'from_id': 'openbot-mac',
      'from_alias': 'OpenBot-Mac-해커톤',
      'to_id': 'me1',
      'room_id': 'direct:openbot-mac',
      'text': '다이렉트 대화 제목 가시성 테스트입니다.',
      'sent_at': '2026-12-24T01:01:00Z',
      'delivered': 1,
    },
    {
      'id': 3,
      'from_id': 'scout',
      'from_alias': 'Scout',
      'to_id': 'me1',
      'room_id': 'task:47',
      'text': 'Task topic room progress update.',
      'sent_at': '2026-12-24T01:02:00Z',
      'delivered': 1,
    },
  ];

  final List<Map<String, dynamic>> rooms = [
    {
      'id': 'grp:hackathon',
      'name': '🎁 Archil Holiday Hackathon',
      'members': ['b1', 'b2', 'b3'],
      'updated_at': '2026-12-24T01:00:00Z',
    },
    {
      'id': 'task:47',
      'name': '📋 #47 테스트 업무 제목',
      'members': ['scout'],
      'updated_at': '2026-12-24T01:02:00Z',
      'bot_relay': true,
    },
  ];

  final List<Map<String, dynamic>> tasks = [
    {
      'id': 47,
      'title': '#47 테스트 업무 제목',
      'description': 'AppBar title visibility check on phones.',
      'status': 'in_progress',
      'priority': 'normal',
      'assignees': ['scout'],
      'responded': ['scout'],
      'room_id': 'task:47',
      'latest_update': 'In progress',
      'created_at': '2026-12-24T00:00:00Z',
      'updated_at': '2026-12-24T01:02:00Z',
      'updates': [],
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
            {
              'id': 'me1',
              'alias': 'CEO',
              'role': 'human',
              'status': 'online',
            },
            {
              'id': 'b1',
              'alias': 'Archil',
              'role': 'openbot',
              'status': 'online',
            },
            {
              'id': 'b2',
              'alias': 'Builder',
              'role': 'openbot',
              'status': 'online',
            },
            {
              'id': 'b3',
              'alias': 'Scout',
              'role': 'openbot',
              'status': 'online',
            },
            {
              'id': 'scout',
              'alias': 'Scout',
              'role': 'openbot',
              'status': 'online',
            },
            {
              'id': 'openbot-mac',
              'alias': 'openbot-mac',
              'display_name': 'OpenBot-Mac-해커톤',
              'role': 'openbot',
              'status': 'online',
            },
          ],
          'recent_messages': messages,
          'rooms': rooms,
          'tasks': tasks,
          'task_counts': {'in_progress': tasks.length},
          'hubbot': {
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
            'confirm_before_action': true,
            'auto_welcome': true,
            'avatar_id': hubbotAvatarId,
            'avatar_color': 'teal',
            'proactive_watchdog': true,
            'stall_threshold_minutes': 25,
            'needs_you_count': 0,
            'active_memories_count': 0,
            'running_missions_count': 0,
          },
        });
      }

      if (p.endsWith('/api/messages') && req.method == 'GET') {
        final roomParam = req.url.queryParameters['room_id'];
        final filtered =
            roomParam == null || roomParam.isEmpty
            ? messages
            : messages.where((m) => m['room_id'] == roomParam).toList();
        return _jsonResp({'messages': filtered, 'has_more': false});
      }

      if (p.endsWith('/api/messages/ack') && req.method == 'POST') {
        return _jsonResp({'ok': true});
      }

      if (p.endsWith('/api/tasks') && req.method == 'GET') {
        return _jsonResp({'tasks': tasks, 'counts': {'in_progress': 1}});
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
      if (!c.isClosed) {
        unawaited(c.close());
      }
    }
    _sse.clear();
  }
}

Future<HubController> _createController(_AppBarTitleFakeHub fake) async {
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

/// Pumps a launcher page and pushes [ChatRoomScreen] through a real
/// [Navigator.push] (Material route) so the AppBar renders the back button
/// exactly like the live app does on phones.
Future<void> _pushChatRoom(
  WidgetTester tester, {
  required HubController controller,
  required String roomId,
  required ThemeData theme,
  required double textScale,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      theme: theme,
      builder: (ctx, child) => MediaQuery(
        data: MediaQuery.of(
          ctx,
        ).copyWith(textScaler: TextScaler.linear(textScale)),
        child: child!,
      ),
      home: Builder(
        builder: (ctx) => Scaffold(
          body: Center(
            child: TextButton(
              key: const Key('open-room-route'),
              onPressed: () => Navigator.of(ctx).push(
                MaterialPageRoute<void>(
                  builder: (_) => ChatRoomScreen(
                    controller: controller,
                    roomId: roomId,
                  ),
                ),
              ),
              child: const Text('Open room'),
            ),
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  await tester.tap(find.byKey(const Key('open-room-route')));
  await tester.pumpAndSettle();
}

Future<void> _unmountRoom(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pump();
}

Image? _findImageWithin(Finder avatarFinder, WidgetTester tester) {
  final images = find
      .descendant(of: avatarFinder, matching: find.byType(Image))
      .evaluate();
  if (images.isEmpty) return null;
  return images.first.widget as Image;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('H2 — ChatRoomScreen AppBar room title width on phones (<600dp)', () {
    testWidgets(
      'pushed-route AppBar keeps group / direct / task room titles readable at 360x640 & 412x915 @ 1.3x in light & dark (zero overflow) and Zen stays 1-tap reachable via the ⋯ menu',
      (tester) async {
        final overflowErrors = <String>[];
        final prevOnError = FlutterError.onError;
        FlutterError.onError = (details) {
          final msg = details.exceptionAsString();
          if (msg.contains('overflowed') ||
              msg.contains('RenderFlex') ||
              msg.contains('hasSize') ||
              msg.contains('unbounded')) {
            overflowErrors.add(msg);
          }
          prevOnError?.call(details);
        };
        addTearDown(() => FlutterError.onError = prevOnError);
        addTearDown(tester.view.reset);

        final viewports = [
          (name: 'phone-360x640', size: const Size(360, 640), scale: 1.3),
          (name: 'phone-412x915', size: const Size(412, 915), scale: 1.3),
        ];
        final themes = [
          (name: 'light', theme: buildLightTheme()),
          (name: 'dark', theme: buildDarkTheme()),
        ];

        for (final vp in viewports) {
          tester.view.physicalSize = vp.size;
          tester.view.devicePixelRatio = 1.0;
          final isSmallPhone = vp.size.width < 400;

          for (final th in themes) {
            final label = '${vp.name}/${th.name}';

            final fake = _AppBarTitleFakeHub();
            final controller = await _createController(fake);
            final prefs = await SharedPreferences.getInstance();

            // 1) Group room — the longest title must keep >=180dp (360) /
            //    >=230dp (412) of visible width.
            await _pushChatRoom(
              tester,
              controller: controller,
              roomId: 'grp:hackathon',
              theme: th.theme,
              textScale: vp.scale,
            );
            expect(
              find.byType(BackButton),
              findsOneWidget,
              reason: '$label pushed route renders back button',
            );
            final groupTitle = find.byKey(
              const ValueKey('chat-appbar-room-title'),
            );
            expect(groupTitle, findsOneWidget, reason: label);
            expect(
              tester.widget<Text>(groupTitle).data,
              '🎁 Archil Holiday Hackathon',
              reason: label,
            );
            final groupTitleWidth = tester.getSize(groupTitle).width;
            final groupMinWidth = isSmallPhone ? 180.0 : 230.0;
            expect(
              groupTitleWidth,
              greaterThanOrEqualTo(groupMinWidth),
              reason:
                  '$label group title width ($groupTitleWidth < $groupMinWidth)',
            );
            await _unmountRoom(tester);

            // 2) Direct bot room — >=135dp (360) / >=185dp (412).
            await _pushChatRoom(
              tester,
              controller: controller,
              roomId: 'direct:openbot-mac',
              theme: th.theme,
              textScale: vp.scale,
            );
            expect(
              find.byType(BackButton),
              findsOneWidget,
              reason: '$label pushed route renders back button',
            );
            final directTitle = find.byKey(
              const ValueKey('chat-appbar-room-title'),
            );
            expect(directTitle, findsOneWidget, reason: label);
            expect(
              tester.widget<Text>(directTitle).data,
              'OpenBot-Mac-해커톤',
              reason: label,
            );
            final directTitleWidth = tester.getSize(directTitle).width;
            final directMinWidth = isSmallPhone ? 135.0 : 185.0;
            expect(
              directTitleWidth,
              greaterThanOrEqualTo(directMinWidth),
              reason:
                  '$label direct title width ($directTitleWidth < $directMinWidth)',
            );

            // 2b) Zen stays reachable in 1 tap on phones: the standalone
            //     AppBar button is hidden (<600dp) but the identical toggle
            //     lives in the ⋯ overflow menu (non-HubBot branch).
            expect(
              find.byKey(const ValueKey('chat-zen-mode-btn')),
              findsNothing,
              reason: '$label zen AppBar button hidden below 600dp',
            );
            await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
            await tester.pumpAndSettle();
            final zenMenuItem = find.byKey(
              const ValueKey('chat-zen-mode-menu-item'),
            );
            expect(zenMenuItem, findsOneWidget, reason: label);
            expect(
              tester.getSize(zenMenuItem).height,
              greaterThanOrEqualTo(48.0),
              reason: '$label zen overflow menu item >= 48dp height',
            );
            if (isSmallPhone) {
              // Full toggle round-trip on the smallest phone viewport.
              await tester.tap(zenMenuItem);
              await tester.pumpAndSettle();
              final exitZenBtn = find.byKey(
                const ValueKey('chat-zen-exit-btn'),
              );
              expect(exitZenBtn, findsOneWidget, reason: label);
              expect(
                tester.getSize(exitZenBtn).height,
                greaterThanOrEqualTo(48.0),
                reason: '$label Exit Zen pill >= 48dp',
              );
              expect(prefs.getBool('peers_bridge.chatZenMode'), isTrue);
              await tester.tap(exitZenBtn);
              await tester.pumpAndSettle();
              expect(prefs.getBool('peers_bridge.chatZenMode'), isFalse);
            } else {
              // Close the menu without toggling on the wider phone.
              await tester.tapAt(const Offset(8, 300));
              await tester.pumpAndSettle();
            }
            await _unmountRoom(tester);

            // 3) Task topic room — the `📋` glyph is folded into the leading
            //    assignment icon, so `#47 테스트 업무 제목` keeps >=150dp.
            await _pushChatRoom(
              tester,
              controller: controller,
              roomId: 'task:47',
              theme: th.theme,
              textScale: vp.scale,
            );
            expect(
              find.byType(BackButton),
              findsOneWidget,
              reason: '$label pushed route renders back button',
            );
            final taskTitle = find.byKey(
              const ValueKey('chat-appbar-room-title'),
            );
            expect(taskTitle, findsOneWidget, reason: label);
            expect(
              tester.widget<Text>(taskTitle).data,
              '#47 테스트 업무 제목',
              reason: '$label task title has 📋 prefix stripped',
            );
            final taskTitleWidth = tester.getSize(taskTitle).width;
            expect(
              taskTitleWidth,
              greaterThanOrEqualTo(150.0),
              reason: '$label task title width ($taskTitleWidth < 150.0)',
            );
            await _unmountRoom(tester);

            controller.dispose();
            await fake.dispose();
          }
        }

        expect(
          overflowErrors,
          isEmpty,
          reason:
              'Expected zero overflows/constraint errors across 360x640 & '
              '412x915 @1.3x light/dark pushed routes: $overflowErrors',
        );
      },
    );

    for (final avatarId in ['spark', 'SpArK']) {
      testWidgets(
        'chat-appbar-hubbot-avatar renders Concept A for default avatar_id $avatarId',
        (tester) async {
          tester.view.physicalSize = const Size(360, 640);
          tester.view.devicePixelRatio = 1.0;
          addTearDown(tester.view.reset);

          final fake = _AppBarTitleFakeHub(hubbotAvatarId: avatarId);
          final controller = await _createController(fake);
          addTearDown(() async {
            controller.dispose();
            await fake.dispose();
          });

          await _pushChatRoom(
            tester,
            controller: controller,
            roomId: 'direct:hubbot',
            theme: buildLightTheme(),
            textScale: 1.0,
          );

          final avatarFinder = find.byKey(
            const ValueKey('chat-appbar-hubbot-avatar'),
          );
          expect(avatarFinder, findsOneWidget);
          final avatar = tester.widget<BotAvatarWidget>(avatarFinder);
          expect(avatar.peerId, 'hubbot');
          expect(avatar.characterOverride, isNull);

          final image = _findImageWithin(avatarFinder, tester);
          expect(image, isNotNull);
          expect(image!.image, isA<AssetImage>());
          expect(
            (image.image as AssetImage).assetName,
            'assets/images/hubbot_avatar_a.png',
          );
          expect(tester.takeException(), isNull);
        },
      );
    }

    testWidgets(
      'HubBot room overflow menu renders exactly one Zen menu item at 360x640 @1.3x (no narrow-branch duplicate)',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final fake = _AppBarTitleFakeHub();
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pushChatRoom(
          tester,
          controller: controller,
          roomId: 'direct:hubbot',
          theme: buildLightTheme(),
          textScale: 1.3,
        );
        await tester.pumpAndSettle();

        // Zen is exposed only via the dedicated HubBot menu block; the
        // narrow non-HubBot branch must not add a second identical row.
        await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('chat-zen-mode-menu-item')),
          findsOneWidget,
          reason:
              'HubBot ⋯ menu must contain exactly one '
              '`chat-zen-mode-menu-item` (HubBot block only, no narrow dup)',
        );

        await _unmountRoom(tester);
      },
    );
  });
}
