import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/voice_call_screen.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';
import 'package:peers_bridge_mobile/widgets/voice_settings_sheet.dart';

/// Minimal mock hub whose `/api/voice/config` toggles LiveKit enablement so
/// the voice-t2 call gate can be exercised end to end in widget tests.
class _VoiceGateFakeHub {
  _VoiceGateFakeHub({this.livekitEnabled = false});

  final bool livekitEnabled;
  final List<StreamController<List<int>>> _sse = [];

  http.StreamedResponse _jsonResp(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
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
            {'id': 'me1', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
            {
              'id': 'b1',
              'alias': '운영봇',
              'display_name': '운영봇',
              'role': 'openbot',
              'status': 'online',
            },
          ],
          'recent_messages': [
            {
              'id': 1,
              'from_id': 'b1',
              'from_alias': '운영봇',
              'to_id': 'me1',
              'room_id': 'direct:b1',
              'text': '안녕하세요! 무엇을 도와드릴까요?',
              'sent_at': '2026-12-08T01:00:00Z',
              'delivered': 1,
            },
          ],
          'rooms': const [],
          'tasks': const [],
          'task_counts': const {},
        });
      }

      if (p.endsWith('/api/messages') && req.method == 'GET') {
        return _jsonResp({'messages': const [], 'has_more': false});
      }

      if (p.endsWith('/api/messages') && req.method == 'POST') {
        return _jsonResp({'ok': true, 'id': 100}, 201);
      }

      if (p.endsWith('/api/messages/ack') && req.method == 'POST') {
        return _jsonResp({'ok': true});
      }

      if (p.endsWith('/api/voice/config')) {
        return _jsonResp({
          'provider': livekitEnabled ? 'livekit' : 'none',
          'livekit_enabled': livekitEnabled,
          'worker_online': livekitEnabled,
          'tts_provider': 'device',
        });
      }

      if (p.endsWith('/api/voice/call/token')) {
        return _jsonResp({
          'mode': livekitEnabled ? 'livekit' : 'turn',
          'livekit_enabled': livekitEnabled,
          'worker_online': false,
          'tts_enabled': false,
          'peer_id': 'b1',
          'peer_label': '운영봇',
          'chat_room_id': 'direct:b1',
        });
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

class _VoiceConfigDemoClient extends DemoHubApiClient {
  _VoiceConfigDemoClient(this.livekitEnabled);

  final bool livekitEnabled;

  @override
  Future<VoiceSttConfig> fetchVoiceConfig() async => VoiceSttConfig(
    provider: livekitEnabled ? 'livekit' : 'none',
    livekitEnabled: livekitEnabled,
    workerOnline: livekitEnabled,
    ttsProvider: 'device',
    source: 'test',
  );
}

Future<HubController> _createController(_VoiceGateFakeHub fake) async {
  SharedPreferences.setMockInitialValues({});
  final controller = HubController(
    enableNotifications: false,
    reconnectDelays: const [Duration(milliseconds: 20)],
    maxReconnectAttempts: 1,
    clientFactory: fake.buildClient,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Voice Gate Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('VoiceSttConfig device defaults and call_enabled parsing', () {
    setUp(() {
      SharedPreferences.setMockInitialValues({});
    });

    test(
      'fresh HubController and VoiceSttConfig default to device STT/TTS with calls disabled',
      () {
        final controller = HubController(enableNotifications: false);
        addTearDown(controller.dispose);
        expect(controller.effectiveVoiceEngine, 'device');
        expect(controller.voiceConfig.ttsProvider, 'device');
        expect(controller.voiceSttConfig.ttsProvider, 'device');
        expect(controller.isVoiceCallEnabled, isFalse);

        const unconfigured = VoiceSttConfig();
        expect(unconfigured.callEnabled, isFalse);
        const livekitOn = VoiceSttConfig(livekitEnabled: true);
        expect(livekitOn.callEnabled, isTrue);

        expect(
          VoiceSttConfig.fromJson({'livekit_enabled': true}).callEnabled,
          isTrue,
        );
        expect(
          VoiceSttConfig.fromJson({'call_enabled': true}).callEnabled,
          isTrue,
        );
        expect(
          VoiceSttConfig.fromJson({
            'call_enabled': false,
            'livekit_enabled': true,
          }).callEnabled,
          isFalse,
        );
      },
    );

    test('isVoiceCallEnabled follows livekitEnabled from the hub config', () async {
      for (final livekitEnabled in [false, true]) {
        SharedPreferences.setMockInitialValues({});
        final controller = HubController(
          enableNotifications: false,
          clientFactory: (_) => _VoiceConfigDemoClient(livekitEnabled),
        );
        addTearDown(controller.dispose);
        await controller.enterDemoMode();
        await controller.refreshVoiceConfig();
        expect(controller.voiceSttConfig.livekitEnabled, livekitEnabled);
        expect(controller.isVoiceCallEnabled, livekitEnabled);
      }
    });
  });

  group('ChatRoomScreen LiveKit call gate', () {
    testWidgets(
      'bot DM call button is disabled while LiveKit is unconfigured',
      (tester) async {
        final fake = _VoiceGateFakeHub(livekitEnabled: false);
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            home: ChatRoomScreen(controller: controller, roomId: 'direct:b1'),
          ),
        );
        await tester.pumpAndSettle();

        expect(controller.isVoiceCallEnabled, isFalse);
        final button = tester.widget<IconButton>(
          find.byKey(const ValueKey('chat-voice-call-btn')),
        );
        expect(button.onPressed, isNull);
        expect(button.tooltip, 'LiveKit 설정 필요 (통화 비활성화)');
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'bot DM call button is enabled and launches VoiceCallScreen when LiveKit is configured',
      (tester) async {
        final fake = _VoiceGateFakeHub(livekitEnabled: true);
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            home: ChatRoomScreen(controller: controller, roomId: 'direct:b1'),
          ),
        );
        await tester.pumpAndSettle();

        expect(controller.isVoiceCallEnabled, isTrue);
        final button = tester.widget<IconButton>(
          find.byKey(const ValueKey('chat-voice-call-btn')),
        );
        expect(button.onPressed, isNotNull);
        expect(button.tooltip, '음성 통화');

        await tester.tap(find.byKey(const ValueKey('chat-voice-call-btn')));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 200));

        expect(find.byType(VoiceCallScreen), findsOneWidget);
        expect(tester.takeException(), isNull);
      },
    );
  });

  group('VoiceSettingsSheet device defaults at 360x640 with 1.3x text', () {
    for (final themeEntry in {
      'light': buildLightTheme,
      'dark': buildDarkTheme,
    }.entries) {
      testWidgets(
        'renders device default options and the LiveKit unset banner without overflow (${themeEntry.key})',
        (tester) async {
          await tester.binding.setSurfaceSize(const Size(360, 640));
          addTearDown(() => tester.binding.setSurfaceSize(null));

          SharedPreferences.setMockInitialValues({});
          final controller = HubController(enableNotifications: false);
          addTearDown(controller.dispose);
          await controller.enterDemoMode();

          await tester.pumpWidget(
            MaterialApp(
              theme: themeEntry.value(),
              home: MediaQuery(
                data: const MediaQueryData(textScaler: TextScaler.linear(1.3)),
                child: Scaffold(
                  body: Builder(
                    builder: (ctx) => Center(
                      child: ElevatedButton(
                        onPressed: () =>
                            showVoiceSettingsSheet(ctx, controller),
                        child: const Text('Open Voice Settings'),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();

          await tester.tap(find.text('Open Voice Settings'));
          await tester.pumpAndSettle();

          // STT device default card and the TTS device dropdown option (the
          // selected default) both carry the zero-key default label.
          expect(
            find.byKey(const Key('voice-stt-device-default-card')),
            findsOneWidget,
          );
          expect(
            find.text('디바이스 내장 (기본 · 키 불필요)'),
            findsNWidgets(2),
          );
          expect(controller.effectiveVoiceEngine, 'device');

          // LiveKit status section clearly reports the unset, calls-disabled
          // state instead of implying turn-mode calling is active.
          expect(
            find.text('LiveKit 미설정 (통화 비활성화)'),
            findsOneWidget,
          );
          expect(find.text('턴제'), findsNothing);

          expect(tester.takeException(), isNull);
        },
      );
    }
  });
}
