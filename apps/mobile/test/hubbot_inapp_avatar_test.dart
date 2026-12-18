import 'dart:async';
import 'dart:convert';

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
import 'package:peers_bridge_mobile/widgets/bot_avatar.dart';

const String _kHubBotConceptAAsset = 'assets/images/hubbot_avatar_a.png';

/// Renders [BotAvatarWidget] on a plain material surface (no hub needed).
Widget _wrapAvatar(BotAvatarWidget avatar) => MaterialApp(
  theme: buildLightTheme(),
  home: Scaffold(body: Center(child: avatar)),
);

/// The `Image` widget inside [avatarFinder] subtree, or `null` when absent.
Image? _findImageWithin(Finder avatarFinder, WidgetTester tester) {
  final images = find
      .descendant(of: avatarFinder, matching: find.byType(Image))
      .evaluate();
  if (images.isEmpty) return null;
  return images.first.widget as Image;
}

Future<HubController> _createFakeHubController(
  _FakeHub fake, {
  required String name,
}) async {
  SharedPreferences.setMockInitialValues({});
  final controller = HubController(
    enableNotifications: false,
    reconnectDelays: const [Duration(milliseconds: 20)],
    maxReconnectAttempts: 1,
    clientFactory: fake.buildClient,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: name,
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('BotAvatarWidget HubBot Concept A character', () {
    testWidgets('HubBot renders the Concept A asset image', (tester) async {
      await tester.pumpWidget(
        _wrapAvatar(
          const BotAvatarWidget(peerId: 'hubbot', size: 40, animate: false),
        ),
      );
      await tester.pump();
      await tester.pump();

      final image = _findImageWithin(find.byType(BotAvatarWidget), tester);
      expect(image, isNotNull);
      expect(image!.image, isA<AssetImage>());
      expect((image.image as AssetImage).assetName, _kHubBotConceptAAsset);
      // Circular clip for the character portrait.
      expect(
        find.descendant(
          of: find.byType(BotAvatarWidget),
          matching: find.byType(ClipOval),
        ),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
    });

    testWidgets('HubBot also renders Concept A via characterOverride hubbot', (
      tester,
    ) async {
      await tester.pumpWidget(
        _wrapAvatar(
          const BotAvatarWidget(
            characterOverride: 'HubBot',
            size: 40,
            animate: false,
          ),
        ),
      );
      await tester.pump();
      await tester.pump();

      final image = _findImageWithin(find.byType(BotAvatarWidget), tester);
      expect(image, isNotNull);
      expect((image!.image as AssetImage).assetName, _kHubBotConceptAAsset);
    });

    testWidgets(
      'explicit custom characterOverride still renders the vector slime',
      (tester) async {
        await tester.pumpWidget(
          _wrapAvatar(
            const BotAvatarWidget(
              peerId: 'hubbot',
              characterOverride: 'muse',
              size: 40,
              animate: false,
            ),
          ),
        );
        await tester.pump();
        await tester.pump();

        expect(
          find.descendant(
            of: find.byType(BotAvatarWidget),
            matching: find.byType(Image),
          ),
          findsNothing,
        );
        expect(
          find.descendant(
            of: find.byType(BotAvatarWidget),
            matching: find.byType(CustomPaint),
          ),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
      },
    );
  });

  group('ChatsTab HubBot avatar', () {
    for (final avatarId in ['spark', 'SpArK']) {
      testWidgets(
        'chats-hubbot-avatar renders Concept A for default avatar_id $avatarId',
        (tester) async {
          final fake = _FakeHub(hubbotAvatarId: avatarId);
          final controller = await _createFakeHubController(
            fake,
            name: 'Chats avatar hub $avatarId',
          );
          addTearDown(() async {
            controller.dispose();
            await fake.dispose();
          });

          await tester.pumpWidget(
            MaterialApp(
              theme: buildLightTheme(),
              home: Scaffold(body: ChatsTab(controller: controller)),
            ),
          );
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 80));

          final avatarFinder = find.byKey(
            const ValueKey('chats-hubbot-avatar'),
          );
          expect(avatarFinder, findsOneWidget);
          final avatar = tester.widget<BotAvatarWidget>(avatarFinder);
          expect(avatar.peerId, 'hubbot');
          expect(avatar.characterOverride, isNull);

          final image = _findImageWithin(avatarFinder, tester);
          expect(image, isNotNull);
          expect(image!.image, isA<AssetImage>());
          expect((image.image as AssetImage).assetName, _kHubBotConceptAAsset);
          expect(tester.takeException(), isNull);
        },
      );
    }
  });

  group('ChatRoomScreen HubBot timeline avatar', () {
    testWidgets(
      'HubBot message renders the Concept A BotAvatarWidget, not the 허브 monogram',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        SharedPreferences.setMockInitialValues({});
        final fake = _FakeHub();
        final controller = HubController(
          enableNotifications: false,
          reconnectDelays: const [Duration(milliseconds: 20)],
          maxReconnectAttempts: 1,
          clientFactory: fake.buildClient,
        );
        await controller.init();
        await controller.addAndActivateHub(
          name: 'In-app avatar hub',
          url: 'https://hub.example.test',
          token: 'tok',
        );
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            home: ChatRoomScreen(
              controller: controller,
              roomId: 'direct:hubbot',
            ),
          ),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));

        // The HubBot message bubble avatar is a BotAvatarWidget keyed by the
        // message id — not the green "허브" initials fallback box.
        final msgAvatar = find.byKey(const ValueKey('msg-avatar-11'));
        expect(msgAvatar, findsOneWidget);
        // The keyed widget itself is a BotAvatarWidget (the Concept A branch),
        // not the green "허브" initials Container fallback.
        expect(tester.widget(msgAvatar), isA<BotAvatarWidget>());
        expect((tester.widget(msgAvatar) as BotAvatarWidget).peerId, 'hubbot');
        expect(find.text('허브'), findsNothing);

        // It renders the Concept A character image.
        final image = _findImageWithin(msgAvatar, tester);
        expect(image, isNotNull);
        expect((image!.image as AssetImage).assetName, _kHubBotConceptAAsset);
        expect(tester.takeException(), isNull);
      },
    );
  });
}

// ---------------------------------------------------------------------------
// Minimal fake hub backing the ChatRoomScreen timeline test above.
// ---------------------------------------------------------------------------

class _FakeHub {
  _FakeHub({this.hubbotAvatarId = 'spark'});

  final String hubbotAvatarId;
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
          ],
          'recent_messages': const [],
          'rooms': const [],
          'tasks': const [],
          'task_counts': const {},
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
            'avatar_id': hubbotAvatarId,
            'avatar_color': 'teal',
          },
        });
      }
      if (p == '/api/messages' && req.method == 'GET') {
        return _json({
          'messages': [
            {
              'id': 11,
              'from_id': 'hubbot',
              'to_id': 'me1',
              'from_alias': 'hubbot',
              'from_display_name': '허브봇',
              'text': '안녕하세요! 허브봇입니다.',
              'sent_at': '2026-12-18T05:00:00Z',
              'room_id': 'direct:hubbot',
            },
          ],
          'has_more': false,
        });
      }
      if (p == '/api/messages' && req.method == 'POST') {
        return _json({'ok': true, 'id': 100});
      }
      if (p == '/api/messages/read') return _json({'ok': true});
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
