import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/peers_tab.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/widgets/voice_settings_sheet.dart';

class _ConfigurableVoiceDemoClient extends DemoHubApiClient {
  @override
  Future<VoiceSttConfig> saveVoiceConfig({
    String provider = '',
    String directApiKey = '',
    String directModel = '',
    String ttsProvider = '',
    String ttsApiKey = '',
    String ttsModel = '',
    String ttsVoice = '',
    String url = '',
    String apiKey = '',
    String apiSecret = '',
    String model = 'deepgram/nova-3',
    String language = 'ko',
  }) async {
    return VoiceSttConfig(
      provider: provider.isNotEmpty ? provider : 'none',
      directSttEnabled: directApiKey.isNotEmpty,
      directProvider: directApiKey.isNotEmpty ? provider : '',
      directModel: directModel,
      livekitEnabled: url.isNotEmpty && apiKey.isNotEmpty && apiSecret.isNotEmpty,
      workerOnline: url.isNotEmpty,
      ttsProvider: ttsProvider.isNotEmpty ? ttsProvider : 'device',
      ttsEnabled: ttsApiKey.isNotEmpty,
      model: model,
      language: language,
      source: 'test',
    );
  }
}

class _FixedVoiceDemoClient extends DemoHubApiClient {
  _FixedVoiceDemoClient(this.config);
  final VoiceSttConfig config;

  @override
  Future<VoiceSttConfig> saveVoiceConfig({
    String provider = '',
    String directApiKey = '',
    String directModel = '',
    String ttsProvider = '',
    String ttsApiKey = '',
    String ttsModel = '',
    String ttsVoice = '',
    String url = '',
    String apiKey = '',
    String apiSecret = '',
    String model = 'deepgram/nova-3',
    String language = 'ko',
  }) async => config;
}

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  test('effectiveVoiceEngine honors Direct STT even when LiveKit is enabled', () async {
    final controller = HubController(
      enableNotifications: false,
      clientFactory: (_) => _ConfigurableVoiceDemoClient(),
    );
    addTearDown(controller.dispose);
    await controller.enterDemoMode();

    await controller.saveVoiceConfig(
      provider: 'deepgram',
      directApiKey: 'dg-test-key',
      url: 'wss://demo.livekit.cloud',
      apiKey: 'lk-key',
      apiSecret: 'lk-secret',
    );
    expect(controller.voiceConfig.directSttEnabled, isTrue);
    expect(controller.voiceConfig.livekitEnabled, isTrue);
    expect(controller.effectiveVoiceEngine, 'cloud');

    await controller.saveVoiceConfig(
      provider: 'livekit',
      directApiKey: 'dg-test-key',
      url: 'wss://demo.livekit.cloud',
      apiKey: 'lk-key',
      apiSecret: 'lk-secret',
    );
    expect(controller.effectiveVoiceEngine, 'livekit');

    await controller.setVoiceEnginePref('device');
    expect(controller.effectiveVoiceEngine, 'device');
  });

  testWidgets(
    'VoiceSettingsSheet lists per-bot voices and saves selection via BotVoicePickerSheet',
    (tester) async {
      final controller = HubController(enableNotifications: false);
      addTearDown(controller.dispose);
      await controller.enterDemoMode();

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (ctx) => Center(
                child: ElevatedButton(
                  onPressed: () => showVoiceSettingsSheet(ctx, controller),
                  child: const Text('Open Voice Settings'),
                ),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('Open Voice Settings'));
      await tester.pumpAndSettle();

      final perBotSection = find.byKey(const ValueKey('voice-per-bot-section'));
      await tester.scrollUntilVisible(
        perBotSection,
        240,
        scrollable: find.byType(Scrollable).last,
      );
      await tester.pumpAndSettle();
      expect(perBotSection, findsOneWidget);

      final scoutRow = find.byKey(const ValueKey('voice-sheet-bot-scout'));
      expect(scoutRow, findsOneWidget);
      await tester.tap(scoutRow);
      await tester.pumpAndSettle();

      // Picker sheet opened; pick a voice option and save.
      final saveBtn = find.byKey(const ValueKey('bot-voice-save-btn'));
      expect(saveBtn, findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('bot-voice-opt-auto')));
      await tester.pumpAndSettle();
      await tester.tap(saveBtn);
      await tester.pumpAndSettle();
      expect(saveBtn, findsNothing);
    },
  );

  testWidgets(
    'ChatRoomScreen 1:1 menu and PeersTab card expose 1-tap bot voice picker',
    (tester) async {
      final controller = HubController(enableNotifications: false);
      addTearDown(controller.dispose);
      await controller.enterDemoMode();

      await tester.pumpWidget(
        MaterialApp(
          home: ChatRoomScreen(
            controller: controller,
            roomId: 'direct:scout',
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('chat-room-bot-voice-item')),
        findsOneWidget,
      );

      await tester.tap(find.byKey(const ValueKey('chat-room-bot-voice-item')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('bot-voice-save-btn')), findsOneWidget);
      await tester.tap(find.text('취소'));
      await tester.pumpAndSettle();

      // Also verify PeersTab card has a 1-tap voice button for scout.
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(body: PeersTab(controller: controller)),
        ),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('peer-card-scout')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('peer-quick-voice-scout')),
        findsOneWidget,
      );
    },
  );

  test('VoiceSttConfig parses Cohere Transcribe 2 direct STT config', () {
    final cfg = VoiceSttConfig.fromJson(const {
      'provider': 'cohere',
      'direct_stt_enabled': true,
      'direct_provider': 'cohere',
      'direct_model': 'cohere-transcribe-2.0',
    });
    expect(cfg.provider, 'cohere');
    expect(cfg.directProvider, 'cohere');
    expect(cfg.directModel, 'cohere-transcribe-2.0');
    expect(cfg.directSttEnabled, isTrue);
    expect(cfg.shortLabel, 'Cohere');
  });

  test('effectiveVoiceEngine resolves Cohere Direct STT to cloud', () async {
    final controller = HubController(
      enableNotifications: false,
      clientFactory: (_) => _ConfigurableVoiceDemoClient(),
    );
    addTearDown(controller.dispose);
    await controller.enterDemoMode();

    await controller.saveVoiceConfig(
      provider: 'cohere',
      directApiKey: 'co-test-key',
      directModel: 'cohere-transcribe-2.0',
    );
    expect(controller.voiceConfig.directProvider, 'cohere');
    expect(controller.effectiveVoiceEngine, 'cloud');
  });

  testWidgets(
    'VoiceSettingsSheet offers Cohere STT and defaults to cohere-transcribe-2.0',
    (tester) async {
      final controller = HubController(enableNotifications: false);
      addTearDown(controller.dispose);
      await controller.enterDemoMode();

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (ctx) => Center(
                child: ElevatedButton(
                  onPressed: () => showVoiceSettingsSheet(ctx, controller),
                  child: const Text('Open Voice Settings'),
                ),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('Open Voice Settings'));
      await tester.pumpAndSettle();

      final providerSelect = find.byKey(
        const ValueKey('voice-provider-select'),
      );
      await tester.ensureVisible(providerSelect);
      await tester.pumpAndSettle();
      await tester.tap(providerSelect);
      await tester.pumpAndSettle();

      final cohereItem = find.byWidgetPredicate(
        (w) => w is DropdownMenuItem<String> && w.value == 'cohere',
      );
      expect(cohereItem, findsWidgets);
      await tester.tap(cohereItem.last);
      await tester.pumpAndSettle();

      final modelField = tester.widget<TextField>(
        find.byKey(const ValueKey('voice-direct-model')),
      );
      expect(modelField.controller!.text, 'cohere-transcribe-2.0');
      expect(
        find.byKey(
          const ValueKey('voice-direct-preset-cohere-transcribe-2.0-nano'),
        ),
        findsOneWidget,
      );
      expect(find.byKey(const Key('local-cohere-stt-card')), findsOneWidget);
    },
  );

  test('TinyASR on the hub is a cloud engine for the app and needs no key', () {
    final ready = VoiceSttConfig.fromJson({
      'provider': 'tinyasr',
      'direct_provider': 'tinyasr',
      'direct_stt_enabled': true,
      'tinyasr': {'state': 'ready', 'percent': 100},
    });
    expect(ready.shortLabel, 'TinyASR');
    expect(ready.tinyAsrState, 'ready');
    // A hub that has never heard of it.
    expect(VoiceSttConfig.fromJson({'provider': 'device'}).tinyAsrState, '');
  });

  testWidgets('VoiceSettingsSheet shows TinyASR only when the hub has it', (
    tester,
  ) async {
    for (final hubKnowsIt in [false, true]) {
      final controller = HubController(
        enableNotifications: false,
        clientFactory: (_) => _FixedVoiceDemoClient(
          VoiceSttConfig.fromJson({
            'provider': hubKnowsIt ? 'tinyasr' : 'device',
            'direct_provider': hubKnowsIt ? 'tinyasr' : 'deepgram',
            'direct_stt_enabled': hubKnowsIt,
            if (hubKnowsIt) 'tinyasr': {'state': 'ready'},
          }),
        ),
      );
      addTearDown(controller.dispose);
      await controller.enterDemoMode();
      await controller.saveVoiceConfig(provider: 'device');
      expect(controller.effectiveVoiceEngine, hubKnowsIt ? 'cloud' : 'device');
      await tester.pumpWidget(
        MaterialApp(
          key: ValueKey(hubKnowsIt),
          home: Scaffold(
            body: Builder(
              builder: (ctx) => ElevatedButton(
                onPressed: () => showVoiceSettingsSheet(ctx, controller),
                child: const Text('open'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('voice-tinyasr-note')),
        hubKnowsIt ? findsOneWidget : findsNothing,
      );
      expect(
        find.byKey(const ValueKey('voice-direct-key')),
        hubKnowsIt ? findsNothing : findsOneWidget,
      );
      final select = find.byKey(const ValueKey('voice-provider-select'));
      await tester.ensureVisible(select);
      await tester.pumpAndSettle();
      await tester.tap(select);
      await tester.pumpAndSettle();
      expect(
        find.byWidgetPredicate(
          (w) => w is DropdownMenuItem<String> && w.value == 'tinyasr',
        ),
        hubKnowsIt ? findsWidgets : findsNothing,
      );
    }
  });

  test('splitChatTextForTts strips markdown/choices and keeps first chunk short', () {
    const longMsg =
        '네, 바로 확인했습니다! '
        '첫 번째 서버 상태는 정상이고 응답 시간도 40밀리초로 아주 빠르며 현재 연결된 모든 에이전트가 정상 작동 중입니다. '
        '두 번째로 요청하신 배포 파이프라인도 모두 통과되어 최신 버전으로 반영 완료되었고 추가 오류는 발견되지 않았습니다. '
        '```dart\nprint("hidden");\n```\n'
        '자세한 링크: https://example.com/report\n\n'
        '[선택지]\n- 다음 단계 진행\n- 종료';
    final chunks = splitChatTextForTts(longMsg);
    expect(chunks.length, greaterThanOrEqualTo(2));
    expect(chunks.first.length, lessThanOrEqualTo(110));
    expect(chunks.join(' '), contains('네, 바로 확인했습니다!'));
    expect(chunks.join(' '), isNot(contains('hidden')));
    expect(chunks.join(' '), isNot(contains('https://example.com')));
    expect(chunks.join(' '), isNot(contains('다음 단계 진행')));
  });
}
