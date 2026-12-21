import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Fake hub backing the HubBot room mute tests: a builtin HubBot snapshot, the
/// `direct:hubbot` room, and one hubbot message so the room renders normally.
/// `PATCH /api/peers/hubbot` bodies are recorded for contract assertions.
class _FakeHubBotMuteHub {
  final List<StreamController<List<int>>> _sse = [];
  bool hubBotNotifyMuted = false;

  /// When true, the snapshot's peers array carries a real `hubbot` peer row
  /// (registered-peer variant) whose notify_muted mirrors [hubBotNotifyMuted].
  bool hubbotPeerInSnapshot = false;

  /// Recorded `PATCH /api/peers/:id` requests (path + decoded body).
  final List<Map<String, dynamic>> peerPatches = [];

  http.StreamedResponse _jsonResp(Object data, {int statusCode = 200}) {
    final bytes = utf8.encode(jsonEncode(data));
    return http.StreamedResponse(
      Stream.value(bytes),
      statusCode,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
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
            {'id': 'me1', 'alias': 'Operator', 'role': 'human', 'status': 'online'},
            if (hubbotPeerInSnapshot)
              {
                'id': 'hubbot',
                'alias': '허브봇',
                'kind': 'hubbot',
                'role': 'hubbot',
                'status': 'online',
                'notify_muted': hubBotNotifyMuted,
              },
          ],
          'rooms': [
            {
              'id': 'direct:hubbot',
              'name': '허브봇',
              'members': ['me1', 'hubbot'],
              'updated_at': '2026-12-06T00:00:00Z',
            },
          ],
          'recent_messages': [
            {
              'id': 1,
              'from_id': 'hubbot',
              'from_alias': '허브봇',
              'to_id': 'me1',
              'room_id': 'direct:hubbot',
              'text': '안녕하세요, 허브봇입니다.',
              'sent_at': '2026-12-08T01:00:00Z',
              'delivered': 1,
            },
          ],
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
            'mode': 'autonomous',
            'configured': true,
          },
        });
      }
      if (p.contains('/api/peers/') && req.method == 'PATCH') {
        final raw = await bodyStream.bytesToString();
        Map<String, dynamic> decoded = {};
        if (raw.trim().isNotEmpty) {
          try {
            final obj = jsonDecode(raw);
            if (obj is Map<String, dynamic>) decoded = obj;
          } catch (_) {}
        }
        final peerId = p.substring(p.lastIndexOf('/') + 1);
        peerPatches.add({'path': p, 'peer_id': peerId, 'body': decoded});
        if (peerId == 'hubbot' && decoded['notify_muted'] is bool) {
          hubBotNotifyMuted = decoded['notify_muted'] as bool;
        }
        return _jsonResp({
          'ok': true,
          'id': peerId,
          'notify_muted': hubBotNotifyMuted,
        });
      }
      if (p.endsWith('/api/messages') && req.method == 'GET') {
        return _jsonResp({'messages': [], 'has_more': false});
      }
      if (p.endsWith('/api/version')) {
        return _jsonResp({
          'server_version': kAppVersion,
          'app_version': kAppVersion,
          'update_available': false,
        });
      }
      if (p.endsWith('/api/voice/config')) {
        return _jsonResp({'livekit_enabled': false});
      }
      return _jsonResp({});
    });
    return HubApiClient(
      baseUrl: profile.url,
      token: profile.token,
      httpClient: mock,
    );
  }

  void dispose() {
    for (final c in _sse) {
      if (!c.isClosed) c.close();
    }
  }
}

Future<HubController> _createController(_FakeHubBotMuteHub hub) async {
  SharedPreferences.setMockInitialValues({});
  final controller = HubController(
    clientFactory: hub.buildClient,
    enableNotifications: false,
    defaultLanguage: AppLanguage.ko,
  );
  await controller.init();
  await controller.addAndActivateHub(
    url: 'https://hub.example.test',
    token: 'test-token',
    name: 'Test Hub',
  );
  addTearDown(() async {
    controller.dispose();
    hub.dispose();
  });
  return controller;
}

/// Captures RenderFlex overflow errors for the duration of [body] so the
/// narrow-viewport tests can assert zero overflow (light + dark, 1.3x scale).
Future<void> _expectZeroOverflow(
  WidgetTester tester,
  Future<void> Function() body,
) async {
  final overflowErrors = <FlutterErrorDetails>[];
  final originalOnError = FlutterError.onError;
  FlutterError.onError = (details) {
    if (details.library == 'rendering' &&
        details.toString().contains('RenderFlex')) {
      overflowErrors.add(details);
    } else {
      originalOnError?.call(details);
    }
  };
  addTearDown(() => FlutterError.onError = originalOnError);
  try {
    await body();
  } finally {
    expect(
      overflowErrors,
      isEmpty,
      reason: 'Expected zero RenderFlex overflows at 360x640 with 1.3x scale',
    );
  }
}

Future<void> _pumpHubBotRoom(
  WidgetTester tester,
  HubController controller, {
  required Size size,
  double textScale = 1.0,
  required ThemeData theme,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      theme: theme,
      home: MediaQuery(
        data: MediaQueryData(
          size: size,
          textScaler: TextScaler.linear(textScale),
        ),
        child: ChatRoomScreen(controller: controller, roomId: 'direct:hubbot'),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('HubBot room notify mute · controller contract', () {
    test(
      'setPeerNotifyMuted(hubbot) PATCHes /api/peers/hubbot and keeps isPeerNotifyMuted consistent',
      () async {
        final hub = _FakeHubBotMuteHub();
        final controller = await _createController(hub);

        expect(controller.hubbot, isNotNull);
        expect(controller.isPeerNotifyMuted('hubbot'), isFalse);

        expect(await controller.setPeerNotifyMuted('hubbot', true), isTrue);
        expect(controller.isPeerNotifyMuted('hubbot'), isTrue);
        expect(hub.hubBotNotifyMuted, isTrue);
        expect(hub.peerPatches, hasLength(1));
        expect(hub.peerPatches.single['peer_id'], 'hubbot');
        expect(hub.peerPatches.single['body'], {'notify_muted': true});

        expect(await controller.setPeerNotifyMuted('hubbot', false), isTrue);
        expect(controller.isPeerNotifyMuted('hubbot'), isFalse);
        expect(hub.hubBotNotifyMuted, isFalse);
        expect(hub.peerPatches, hasLength(2));
        expect(hub.peerPatches.last['body'], {'notify_muted': false});
      },
    );

    test(
      'hydrates HubBot notify_muted from a real hubbot peer in the snapshot',
      () async {
        final hub = _FakeHubBotMuteHub()
          ..hubbotPeerInSnapshot = true
          ..hubBotNotifyMuted = true;
        final controller = await _createController(hub);

        // Cold start with a broker-side hubbot peer row: the flag hydrates
        // without any toggle first (no false default leak).
        expect(controller.isPeerNotifyMuted('hubbot'), isTrue);
        expect(controller.virtualHubBotPeer()?.notifyMuted, isTrue);

        // The toggle still PATCHes /api/peers/hubbot and stays consistent.
        expect(await controller.setPeerNotifyMuted('hubbot', false), isTrue);
        expect(controller.isPeerNotifyMuted('hubbot'), isFalse);
        expect(hub.peerPatches.last['peer_id'], 'hubbot');
        expect(hub.peerPatches.last['body'], {'notify_muted': false});
      },
    );
  });

  group('HubBot room notify mute · chat room UI', () {
    testWidgets(
      'narrow 360x640 @1.3x shows 알림 끄기/켜기 in the ⋯ overflow menu (zero overflow, light + dark) and toggles the mute',
      (tester) async {
        for (final entry in [
          (name: 'light', theme: buildLightTheme()),
          (name: 'dark', theme: buildDarkTheme()),
        ]) {
          final hub = _FakeHubBotMuteHub();
          final controller = await _createController(hub);

          await _expectZeroOverflow(tester, () async {
            await _pumpHubBotRoom(
              tester,
              controller,
              size: const Size(360, 640),
              textScale: 1.3,
              theme: entry.theme,
            );

            // Narrow viewport: no standalone AppBar bell; the toggle lives in
            // the `⋯` overflow menu like other bot rooms.
            expect(
              find.byKey(const ValueKey('chat-notify-mute-btn')),
              findsNothing,
            );
            expect(
              find.byKey(const ValueKey('chat-room-menu-btn')),
              findsOneWidget,
            );

            await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
            await tester.pumpAndSettle();

            final muteItem = find.byKey(
              const ValueKey('chat-notify-mute-menu-item'),
            );
            expect(muteItem, findsOneWidget);
            expect(find.text('알림 끄기'), findsOneWidget);

            await tester.tap(muteItem);
            await tester.pumpAndSettle();

            expect(controller.isPeerNotifyMuted('hubbot'), isTrue);
            expect(hub.hubBotNotifyMuted, isTrue);
            expect(hub.peerPatches.last['peer_id'], 'hubbot');
            expect(hub.peerPatches.last['body'], {'notify_muted': true});

            // Reopen the menu: the same item now offers 알림 켜기.
            await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
            await tester.pumpAndSettle();
            expect(
              find.byKey(const ValueKey('chat-notify-mute-menu-item')),
              findsOneWidget,
            );
            expect(find.text('알림 켜기'), findsOneWidget);

            await tester.tap(
              find.byKey(const ValueKey('chat-notify-mute-menu-item')),
            );
            await tester.pumpAndSettle();
            expect(controller.isPeerNotifyMuted('hubbot'), isFalse);
            expect(hub.peerPatches.last['body'], {'notify_muted': false});
          });
        }
      },
    );

    testWidgets(
      'wide viewport shows the AppBar 알림 끄기 bell on direct:hubbot and tapping it invokes setPeerNotifyMuted(hubbot)',
      (tester) async {
        final hub = _FakeHubBotMuteHub();
        final controller = await _createController(hub);

        await _pumpHubBotRoom(
          tester,
          controller,
          size: const Size(900, 1200),
          theme: buildLightTheme(),
        );

        final bell = find.byKey(const ValueKey('chat-notify-mute-btn'));
        expect(bell, findsOneWidget);
        expect(find.byTooltip('알림 끄기'), findsOneWidget);

        await tester.tap(bell);
        await tester.pumpAndSettle();

        expect(controller.isPeerNotifyMuted('hubbot'), isTrue);
        expect(hub.peerPatches.single['peer_id'], 'hubbot');
        expect(hub.peerPatches.single['body'], {'notify_muted': true});
        expect(find.byTooltip('알림 켜기'), findsOneWidget);
      },
    );
  });

  group('HubBot room notify mute · chats list quick actions', () {
    testWidgets(
      'long-pressing the HubBot row opens the sheet with room-action-mute-direct:hubbot and toggles the mute',
      (tester) async {
        final hub = _FakeHubBotMuteHub();
        final controller = await _createController(hub);

        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);
        await tester.pumpWidget(
          ListenableBuilder(
            listenable: controller,
            builder: (_, _) => MaterialApp(
              theme: buildLightTheme(),
              home: ChatsTab(controller: controller),
            ),
          ),
        );
        await tester.pumpAndSettle();

        await tester.longPress(
          find.byKey(const ValueKey('chats-hubbot-row')),
        );
        await tester.pumpAndSettle();

        final muteRow = find.byKey(
          const ValueKey('room-action-mute-direct:hubbot'),
        );
        expect(muteRow, findsOneWidget);
        expect(find.text('알림 끄기'), findsOneWidget);

        await tester.tap(muteRow);
        await tester.pumpAndSettle();

        expect(controller.isPeerNotifyMuted('hubbot'), isTrue);
        expect(hub.peerPatches.single['peer_id'], 'hubbot');
        expect(hub.peerPatches.single['body'], {'notify_muted': true});

        await tester.longPress(
          find.byKey(const ValueKey('chats-hubbot-row')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('room-action-mute-direct:hubbot')),
          findsOneWidget,
        );
        expect(find.text('알림 켜기'), findsOneWidget);
      },
    );
  });
}
