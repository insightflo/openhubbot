// HubBot fallback LLM model + settings sheet tests (Track F2).
//
// Covers:
//  1. `HubBotConfig` fallback fields: defaults on older hubs, nested-envelope
//     and flat payloads, `copyWith`, and the `toFallbackUpdateJson` wire
//     shape (write-only key + clear flag).
//  2. The 운영 옵션 fallback card: provider ChoiceChips, model/Base URL
//     prefill, keyless OpenCode hiding the key field, and the saved PUT
//     payload (`fallback_provider` / `fallback_model` / `fallback_base_url` /
//     `fallback_api_key`).
//  3. A saved fallback key shows the badge + clear action and wipes the key
//     on save (`clear_fallback_api_key`).
//  4. 360x640 @ 1.3x light+dark zero-overflow rendering of the options tab
//     with a fully configured fallback.

import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/hubbot_settings_sheet.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

Map<String, dynamic> _hubBotPayload() => <String, dynamic>{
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
  'mode': 'builtin_stage1',
  'provider': '',
  'auth_type': 'none',
  'model': '',
  'configured': false,
  'last_message': {
    'id': 7,
    'from_id': 'hubbot',
    'text': '안녕하세요! 허브봇입니다.',
    'created_at': '2026-12-08T01:00:00Z',
  },
};

Map<String, dynamic> _configPayload() => <String, dynamic>{
  'configured': false,
  'mode': 'builtin_stage1',
  'provider': '',
  'auth_type': 'none',
  'model': '',
  'base_url': '',
  'api_key_set': false,
  'api_key_hint': '',
  'confirm_before_action': true,
  'auto_welcome': true,
  'proactive_watchdog': true,
  'stall_threshold_minutes': 15,
  'system_prompt': '',
  'user_timezone': '',
  'decision_mode': 'off',
  'decision_enabled': false,
  'decision_provider': 'none',
  'decision_model': '',
  'decision_base_url': '',
  'decision_confidence_threshold': 0.70,
};

class _FakeHub {
  _FakeHub({this.configPayload});

  final Map<String, dynamic>? configPayload;
  final List<StreamController<List<int>>> _sse = [];
  final List<Map<String, dynamic>> configPuts = [];

  http.StreamedResponse _json(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
      final rawBody = await bodyStream.bytesToString();
      Map<String, dynamic> body = const {};
      if (rawBody.trim().isNotEmpty) {
        try {
          final decoded = jsonDecode(rawBody);
          if (decoded is Map<String, dynamic>) body = decoded;
        } catch (_) {}
      }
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
          'hubbot': _hubBotPayload(),
        });
      }

      if (p == '/api/messages' && req.method == 'GET') {
        return _json({'messages': const [], 'has_more': false});
      }

      if (p == '/hubbot/config') {
        final base = configPayload ?? _configPayload();
        if (req.method == 'GET') return _json(base);
        if (req.method == 'PUT') {
          configPuts.add(body);
          return _json(<String, dynamic>{...base, ...body});
        }
      }

      if (p == '/api/version') {
        return _json({
          'server_version': kAppVersion,
          'app_version': kAppVersion,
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
    name: 'Fallback Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

/// 360x640 viewport with 1.3x text scaling, in either theme.
Widget _sheetApp(HubController controller, {required bool dark}) =>
    MaterialApp(
      theme: dark ? buildDarkTheme() : buildLightTheme(),
      home: MediaQuery(
        data: const MediaQueryData(
          size: Size(360, 640),
          textScaler: TextScaler.linear(1.3),
        ),
        child: Scaffold(body: HubBotSettingsSheet(controller: controller)),
      ),
    );

Future<void> _pumpSheet(
  WidgetTester tester,
  HubController controller, {
  bool dark = false,
}) async {
  await tester.pumpWidget(_sheetApp(controller, dark: dark));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
}

Future<void> _openTab(WidgetTester tester, String label) async {
  await tester.tap(find.text(label).first);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
}

String _fieldText(WidgetTester tester, Key key) =>
    tester.widget<TextField>(find.byKey(key)).controller!.text;

void _expectFallbackChips(WidgetTester tester) {
  expect(
    find.byKey(const ValueKey('hubbot-fallback-card')),
    findsOneWidget,
  );
  for (final id in <String>[
    'none',
    'opencode',
    'anthropic',
    'openai',
    'google',
    'custom',
  ]) {
    expect(
      find.byKey(ValueKey('hubbot-fallback-chip-$id')),
      findsOneWidget,
      reason: 'missing fallback provider chip: $id',
    );
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('HubBotConfig fallback fields (model layer)', () {
    test('defaults safely on older hubs that omit the fields', () {
      final cfg = HubBotConfig.fromJson(<String, dynamic>{
        'configured': true,
        'mode': 'autonomous',
        'provider': 'openai',
        'model': 'gpt-4.1-mini',
      });
      expect(cfg.fallbackProvider, 'none');
      expect(cfg.fallbackModel, '');
      expect(cfg.fallbackBaseUrl, '');
      expect(cfg.hasFallbackApiKey, isFalse);
      expect(cfg.fallbackApiKeyHint, '');
    });

    test('parses the nested config envelope and flat payloads alike', () {
      final nested = HubBotConfig.fromJson(<String, dynamic>{
        'config': <String, dynamic>{
          'fallback_provider': 'opencode',
          'fallback_model': 'deepseek-v4.1-flash-free',
          'fallback_base_url': 'https://opencode.ai/zen/v1',
          'has_fallback_api_key': true,
          'fallback_api_key_hint': 'sk-a1b2',
        },
      });
      expect(nested.fallbackProvider, 'opencode');
      expect(nested.fallbackModel, 'deepseek-v4.1-flash-free');
      expect(nested.fallbackBaseUrl, 'https://opencode.ai/zen/v1');
      expect(nested.hasFallbackApiKey, isTrue);
      expect(nested.fallbackApiKeyHint, 'sk-a1b2');

      final flat = HubBotConfig.fromJson(<String, dynamic>{
        'fallback_provider': 'anthropic',
        'fallback_model': 'claude-sonnet-4-5',
        'fallback_base_url': 'https://api.anthropic.com',
      });
      expect(flat.fallbackProvider, 'anthropic');
      expect(flat.fallbackModel, 'claude-sonnet-4-5');
      expect(flat.fallbackBaseUrl, 'https://api.anthropic.com');
      expect(flat.hasFallbackApiKey, isFalse);
    });

    test('copyWith swaps only the provided fallback fields', () {
      final base = HubBotConfig.fromJson(<String, dynamic>{
        'fallback_provider': 'opencode',
        'fallback_model': 'deepseek-v4.1-flash-free',
        'has_fallback_api_key': true,
        'fallback_api_key_hint': 'sk-keep',
      });
      final swapped = base.copyWith(fallbackModel: 'claude-sonnet-4-5');
      expect(swapped.fallbackProvider, 'opencode');
      expect(swapped.fallbackModel, 'claude-sonnet-4-5');
      expect(swapped.hasFallbackApiKey, isTrue);
      expect(swapped.fallbackApiKeyHint, 'sk-keep');
      // Untouched instance keeps every field.
      expect(base.fallbackModel, 'deepseek-v4.1-flash-free');
    });

    test('toFallbackUpdateJson emits the exact wire shape', () {
      final cfg = HubBotConfig.fromJson(<String, dynamic>{
        'fallback_provider': 'opencode',
        'fallback_model': 'deepseek-v4.1-flash-free',
        'fallback_base_url': 'https://opencode.ai/zen/v1',
      });
      // Provider defaults: no key fields ever leak into the payload.
      expect(cfg.toFallbackUpdateJson(), <String, dynamic>{
        'fallback_provider': 'opencode',
        'fallback_model': 'deepseek-v4.1-flash-free',
        'fallback_base_url': 'https://opencode.ai/zen/v1',
      });
      // Live overrides + write-only key and clear flag.
      expect(
        cfg.toFallbackUpdateJson(
          provider: 'anthropic',
          model: 'claude-sonnet-4-5',
          baseUrl: 'https://api.anthropic.com',
          apiKey: ' sk-new ',
          clearApiKey: true,
        ),
        <String, dynamic>{
          'fallback_provider': 'anthropic',
          'fallback_model': 'claude-sonnet-4-5',
          'fallback_base_url': 'https://api.anthropic.com',
          'fallback_api_key': 'sk-new',
          'clear_fallback_api_key': true,
        },
      );
      // Empty provider normalizes to `none`; blank key stays write-only.
      expect(HubBotConfig.empty().toFallbackUpdateJson(), <String, dynamic>{
        'fallback_provider': 'none',
        'fallback_model': '',
        'fallback_base_url': '',
      });
    });
  });

  testWidgets('fallback chips + inputs fill the saved PUT payload',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub();
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    await _pumpSheet(tester, controller);
    await _openTab(tester, '운영 옵션');
    _expectFallbackChips(tester);

    // Keyless free default: the OpenCode chip prefills model + Base URL and
    // hides the API key field entirely.
    final opencodeChip = find.byKey(const ValueKey('hubbot-fallback-chip-opencode'));
    await tester.ensureVisible(opencodeChip);
    await tester.pump();
    await tester.tap(opencodeChip);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));

    expect(
      _fieldText(tester, const ValueKey('hubbot-fallback-model-input')),
      'deepseek-v4.1-flash-free',
    );
    expect(
      _fieldText(tester, const ValueKey('hubbot-fallback-base-url-input')),
      'https://opencode.ai/zen/v1',
    );
    expect(
      find.byKey(const ValueKey('hubbot-fallback-api-key-input')),
      findsNothing,
    );

    // Custom model id survives the provider switch and lands in the PUT.
    final modelField = find.byKey(const ValueKey('hubbot-fallback-model-input'));
    await tester.ensureVisible(modelField);
    await tester.pump();
    await tester.enterText(modelField, 'custom-fallback-model');
    await tester.pump();

    final saveBtn = find.byKey(const ValueKey('hubbot-save-btn'));
    await tester.ensureVisible(saveBtn);
    await tester.pump();
    await tester.tap(saveBtn);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));

    expect(fake.configPuts, hasLength(1));
    final body = fake.configPuts.single;
    expect(body['fallback_provider'], 'opencode');
    expect(body['fallback_model'], 'custom-fallback-model');
    expect(body['fallback_base_url'], 'https://opencode.ai/zen/v1');
    expect(body.containsKey('fallback_api_key'), isFalse);
    expect(body.containsKey('clear_fallback_api_key'), isFalse);
    expect(tester.takeException(), isNull);
  });

  testWidgets('keyed provider shows the key field and sends fallback_api_key',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub();
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    await _pumpSheet(tester, controller);
    await _openTab(tester, '운영 옵션');

    final anthropicChip = find.byKey(
      const ValueKey('hubbot-fallback-chip-anthropic'),
    );
    await tester.ensureVisible(anthropicChip);
    await tester.pump();
    await tester.tap(anthropicChip);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));

    // Not-yet-saved state: key field appears with the not-saved badge and no
    // clear action.
    expect(
      find.byKey(const ValueKey('hubbot-fallback-api-key-input')),
      findsOneWidget,
    );
    expect(
      find.byKey(const ValueKey('hubbot-fallback-api-key-status')),
      findsOneWidget,
    );
    expect(
      find.byKey(const ValueKey('hubbot-fallback-api-key-clear')),
      findsNothing,
    );

    final keyField = find.byKey(const ValueKey('hubbot-fallback-api-key-input'));
    await tester.ensureVisible(keyField);
    await tester.pump();
    await tester.enterText(keyField, 'sk-anthropic-fallback');
    await tester.pump();

    final saveBtn = find.byKey(const ValueKey('hubbot-save-btn'));
    await tester.ensureVisible(saveBtn);
    await tester.pump();
    await tester.tap(saveBtn);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));

    expect(fake.configPuts, hasLength(1));
    final body = fake.configPuts.single;
    expect(body['fallback_provider'], 'anthropic');
    expect(body['fallback_model'], 'claude-sonnet-4-5');
    expect(body['fallback_base_url'], 'https://api.anthropic.com');
    expect(body['fallback_api_key'], 'sk-anthropic-fallback');
    expect(tester.takeException(), isNull);
  });

  testWidgets('saved key shows the badge + clear action and wipes on save',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub(
      configPayload: <String, dynamic>{
        ..._configPayload(),
        'fallback_provider': 'openai',
        'fallback_model': 'gpt-4o-mini',
        'fallback_base_url': 'https://api.openai.com/v1',
        'has_fallback_api_key': true,
        'fallback_api_key_hint': 'sk-ab12',
      },
    );
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    await _pumpSheet(tester, controller);
    await _openTab(tester, '운영 옵션');
    _expectFallbackChips(tester);

    // OpenAI is selected from config, so the saved badge + clear toggle show.
    expect(
      find.textContaining('키 저장됨'),
      findsOneWidget,
    );
    expect(
      find.byKey(const ValueKey('hubbot-fallback-api-key-clear')),
      findsOneWidget,
    );

    final clearTile = find.byKey(const ValueKey('hubbot-fallback-api-key-clear'));
    await tester.ensureVisible(clearTile);
    await tester.pump();
    await tester.tap(clearTile);
    await tester.pump();

    final saveBtn = find.byKey(const ValueKey('hubbot-save-btn'));
    await tester.ensureVisible(saveBtn);
    await tester.pump();
    await tester.tap(saveBtn);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));

    expect(fake.configPuts, hasLength(1));
    final body = fake.configPuts.single;
    expect(body['fallback_provider'], 'openai');
    expect(body['clear_fallback_api_key'], isTrue);
    expect(body.containsKey('fallback_api_key'), isFalse);
    expect(tester.takeException(), isNull);
  });

  testWidgets('options tab with a configured fallback stays overflow-free '
      'at 360x640 @ 1.3x in both themes', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub(
      configPayload: <String, dynamic>{
        ..._configPayload(),
        'fallback_provider': 'anthropic',
        'fallback_model': 'claude-sonnet-4-5',
        'fallback_base_url': 'https://api.anthropic.com',
        'has_fallback_api_key': true,
        'fallback_api_key_hint': 'sk-ab12',
      },
    );
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    for (final dark in [false, true]) {
      await _pumpSheet(tester, controller, dark: dark);
      await _openTab(tester, '운영 옵션');
      _expectFallbackChips(tester);

      // The saved-key clear toggle (48dp padded) is reachable inside the
      // viewport without layout exceptions in either theme.
      final clearTile = find.byKey(
        const ValueKey('hubbot-fallback-api-key-clear'),
      );
      await tester.ensureVisible(clearTile);
      await tester.pump();

      expect(tester.takeException(), isNull);
    }
  });
}
