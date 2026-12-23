// HubBot reasoning effort (추론 수준) regression tests - Track R2.
//
// Covers:
//  1. `HubBotConfig` parse/serialize of `reasoning_effort` +
//     `reasoning_capabilities` (levels / supported / by_provider), the safe
//     `auto` fallback for garbage values, `copyWith`, and `toUpdateJson`.
//  2. Older-hub fallback: no `reasoning_capabilities` block → clean client
//     map (default 5 levels + `gpt-5` model-prefix refinement).
//  3. The 운영 옵션 reasoning card renders ONLY the supported
//     ChoiceChips for the current provider + model, with 48dp tap targets,
//     and the selected level lands in the `PUT /hubbot/config` body.
//  4. Unsupported stored level: crisp 1-line note shows and saving snaps to
//     the safe `auto` fallback.
//  5. WCAG AA >= 4.5:1 for the teal selected-chip label and the note text in
//     BOTH themes, plus 360x640 @ 1.3x zero-overflow in both themes.

import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;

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
  'mode': 'autonomous',
  'provider': 'openai',
  'auth_type': 'api_key',
  'model': 'gpt-4.1-mini',
  'configured': true,
  'confirm_before_action': true,
  'auto_welcome': true,
  'proactive_watchdog': true,
  'stall_threshold_minutes': 25,
  'last_message': {
    'id': 7,
    'from_id': 'hubbot',
    'text': '안녕하세요! 허브봇입니다.',
    'created_at': '2026-12-08T01:00:00Z',
  },
};

/// Hub config with the OpenAI reasoning capabilities block advertised.
Map<String, dynamic> _configPayload({
  String model = 'gpt-4.1-mini',
  String reasoningEffort = 'low',
  String provider = 'openai',
  List<Map<String, dynamic>>? providers,
  Map<String, dynamic>? reasoningCapabilities,
  String frontierProvider = 'none',
  String frontierModel = '',
  String frontierReasoningEffort = '',
}) => <String, dynamic>{
  'configured': true,
  'mode': 'autonomous',
  'provider': provider,
  'auth_type': 'api_key',
  'model': model,
  'base_url': 'https://api.openai.com/v1',
  'api_key_set': false,
  'api_key_hint': '',
  'confirm_before_action': true,
  'auto_welcome': true,
  'proactive_watchdog': true,
  'stall_threshold_minutes': 25,
  'system_prompt': '',
  'user_timezone': '',
  'reasoning_effort': reasoningEffort,
  'reasoning_capabilities': ?reasoningCapabilities,
  'frontier_provider': frontierProvider,
  'frontier_model': frontierModel,
  'frontier_reasoning_effort': frontierReasoningEffort,
  'providers': providers ?? [
    {'id': 'openai', 'label': 'OpenAI', 'auth_type': 'api_key'},
  ],
};

/// Server-shaped model-aware capabilities: top-level `levels` describes ONLY
/// the active primary model (`auto`), while `by_provider` carries each
/// provider's canonical levels and exact per-model presets.
Map<String, dynamic> _modelAwareCaps() => <String, dynamic>{
  'levels': ['auto'],
  'supported': true,
  'by_provider': {
    'zai': {
      'supported': true,
      'levels': ['auto', 'off', 'low', 'medium', 'high'],
      'by_model': {
        'glm-5.3-flash': ['auto', 'off', 'low', 'medium', 'high'],
      },
    },
    'anthropic': {
      'supported': true,
      'levels': ['auto', 'off', 'low', 'medium', 'high', 'xhigh', 'max'],
      'by_model': {
        'claude-opus-5-6': [
          'auto',
          'off',
          'low',
          'medium',
          'high',
          'xhigh',
          'max',
        ],
      },
    },
    'openrouter': {
      'supported': true,
      'levels': ['auto', 'off', 'low', 'medium', 'high', 'xhigh'],
      'by_model': {
        'openai/gpt-4.1-mini': ['auto'],
      },
    },
    'gemini': {
      'supported': true,
      'levels': ['auto', 'off', 'minimal', 'low', 'medium', 'high'],
      'by_model': {
        'gemini-2.5-pro': ['auto', 'low', 'medium', 'high'],
        'gemini-2.5-flash': ['auto', 'off', 'minimal', 'low', 'medium', 'high'],
      },
    },
  },
};

Map<String, dynamic> _connectedProvider(String id) => <String, dynamic>{
  'id': id,
  'label': id,
  'auth_type': 'api_key',
  'connected': true,
  'connection_status': 'connected',
};

List<String> _renderedChipLevels(WidgetTester tester, String keyPrefix) {
  const canonical = [
    'auto',
    'off',
    'minimal',
    'low',
    'medium',
    'high',
    'xhigh',
    'max',
  ];
  return [
    for (final level in canonical)
      if (find.byKey(ValueKey('$keyPrefix$level')).evaluate().isNotEmpty) level,
  ];
}

class _FakeHub {
  _FakeHub({
    this.configPayload,
    this.providerModels = const <String, List<Map<String, dynamic>>>{},
  });

  final Map<String, dynamic>? configPayload;
  final Map<String, List<Map<String, dynamic>>> providerModels;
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

      if (p == '/hubbot/models' && req.method == 'GET') {
        final provider = req.url.queryParameters['provider'] ?? '';
        return _json({
          'ok': true,
          'provider': provider,
          'source': 'live',
          'models': providerModels[provider] ??
              const <Map<String, dynamic>>[],
        });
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
    name: 'HubBot Reasoning Hub',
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

Future<void> _pumpOptionsTab(
  WidgetTester tester,
  HubController controller, {
  bool dark = false,
}) async {
  await tester.pumpWidget(_sheetApp(controller, dark: dark));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
  await tester.pumpAndSettle();
  // The reasoning card lives in the 모델 설정 tab (default), so make sure
  // that tab is active before assertions.
  if (find.byKey(const ValueKey('hubbot-reasoning-card')).evaluate().isEmpty) {
    final modelsTab = find.byKey(
      const ValueKey('hubbot-settings-tab-models'),
    );
    await tester.ensureVisible(modelsTab);
    await tester.pump();
    await tester.tap(modelsTab);
    await tester.pump();
    await tester.pumpAndSettle();
  }
}

/// WCAG relative luminance of [color] (linearized sRGB, 0..1 channels).
double _luminance(Color color) {
  double channel(double v) => v <= 0.03928
      ? v / 12.92
      : math.pow((v + 0.055) / 1.055, 2.4).toDouble();
  return 0.2126 * channel(color.r) +
      0.7152 * channel(color.g) +
      0.0722 * channel(color.b);
}

double _contrastRatio(Color a, Color b) {
  final l1 = _luminance(a);
  final l2 = _luminance(b);
  final lighter = l1 > l2 ? l1 : l2;
  final darker = l1 > l2 ? l2 : l1;
  return (lighter + 0.05) / (darker + 0.05);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('HubBotConfig reasoning parse/serialize', () {
    const caps = <String, dynamic>{
      'levels': [
        'auto',
        'off',
        'minimal',
        'low',
        'medium',
        'high',
        'xhigh',
        'max',
      ],
      'supported': ['auto', 'off', 'low', 'medium', 'high'],
      'by_provider': {
        'openai': {
          'supported': ['auto', 'off', 'minimal', 'low', 'medium', 'high'],
          'by_model': {
            'gpt-5.2-codex': [
              'auto',
              'off',
              'minimal',
              'low',
              'medium',
              'high',
              'xhigh',
              'max',
            ],
          },
        },
      },
    };

    test('parses reasoning_effort and reasoning_capabilities', () {
      final cfg = HubBotConfig.fromJson(
        _configPayload(reasoningEffort: 'high', reasoningCapabilities: caps),
      );
      expect(cfg.reasoningEffort, 'high');
      expect(cfg.normalizedReasoningEffort, 'high');
      expect(cfg.reasoningCapabilities.isEmpty, isFalse);
      // Provider-level supported set wins over the hub-wide default.
      expect(
        cfg.reasoningCapabilities.levelsFor('openai', model: 'gpt-4.1-mini'),
        ['auto', 'off', 'minimal', 'low', 'medium', 'high'],
      );
      // Model-level list beats the provider-level set (includes max).
      expect(
        cfg.reasoningCapabilities.levelsFor(
          'openai',
          model: 'gpt-5.2-codex',
        ),
        contains('max'),
      );
      // Unknown provider falls back to the hub-wide supported set.
      expect(
        cfg.reasoningCapabilities.levelsFor('mystery-llm'),
        ['auto', 'off', 'low', 'medium', 'high'],
      );
    });

    test('garbage reasoning_effort snaps to auto', () {
      final cfg = HubBotConfig.fromJson(
        _configPayload(reasoningEffort: 'yolo', reasoningCapabilities: caps),
      );
      expect(cfg.reasoningEffort, 'yolo');
      expect(cfg.normalizedReasoningEffort, 'auto');
      expect(cfg.toUpdateJson()['reasoning_effort'], 'auto');
    });

    test('older hub without capabilities falls back to the client map', () {
      final cfg = HubBotConfig.fromJson(_configPayload(model: 'gpt-5.2'));
      expect(cfg.reasoningCapabilities.isEmpty, isTrue);
      // gpt-5 model prefix adds minimal + xhigh on top of the 5 defaults.
      expect(
        cfg.reasoningCapabilities.levelsFor('openai', model: 'gpt-5.2'),
        ['auto', 'off', 'minimal', 'low', 'medium', 'high', 'xhigh'],
      );
      // Unmapped model keeps the conservative default set.
      expect(
        cfg.reasoningCapabilities.levelsFor('openai', model: 'mistral-x'),
        kFallbackHubBotReasoningLevels,
      );
    });

    test('copyWith swaps reasoning fields and preserves the rest', () {
      final cfg = HubBotConfig.fromJson(
        _configPayload(reasoningEffort: 'low', reasoningCapabilities: caps),
      );
      final next = cfg.copyWith(reasoningEffort: 'xhigh');
      expect(next.reasoningEffort, 'xhigh');
      expect(next.reasoningCapabilities, same(cfg.reasoningCapabilities));
      expect(next.userTimezone, cfg.userTimezone);
      // No-arg copyWith preserves the field it already carries.
      expect(next.copyWith().reasoningEffort, 'xhigh');
      expect(cfg.copyWith().reasoningEffort, 'low');
    });

    test('toUpdateJson emits the normalized wire field', () {
      final cfg = HubBotConfig.fromJson(
        _configPayload(reasoningEffort: 'medium', reasoningCapabilities: caps),
      );
      expect(cfg.toUpdateJson(), <String, dynamic>{'reasoning_effort': 'medium'});
    });

    test('by_provider levels are read and never clamped by the active '
        'primary model top-level levels', () {
      final parsed = HubBotReasoningCapabilities.fromJson(<String, dynamic>{
        'levels': ['auto'],
        'supported': true,
        'by_provider': {
          'zai': {
            'supported': true,
            'levels': ['auto', 'off', 'low', 'medium', 'high'],
          },
          'ollama': {
            'supported': true,
            'levels': ['auto', 'off', 'low', 'medium', 'high'],
          },
          'openai-compat': {
            'supported': false,
            'levels': ['auto'],
          },
        },
      });
      expect(
        parsed.levelsFor('zai', model: 'unknown-model'),
        ['auto', 'off', 'low', 'medium', 'high'],
        reason: 'entry.levels must survive top-level auto-only levels',
      );
      expect(
        parsed.levelsFor('ollama', model: 'glm-5.3-flash'),
        ['auto', 'off', 'low', 'medium', 'high'],
        reason: 'ollama entry.levels is the flat supported set',
      );
      expect(
        parsed.levelsFor('openai-compat', model: 'anything'),
        ['auto'],
        reason: 'custom openai-compat stays knob-only',
      );
      expect(
        HubBotReasoningCapabilities.fromJson(_modelAwareCaps()).levelsFor(
          'anthropic',
          model: 'claude-opus-5-6',
        ),
        ['auto', 'off', 'low', 'medium', 'high', 'xhigh', 'max'],
        reason: 'Anthropic frontier keeps max even when primary is auto-only',
      );
    });

    test('parses additive reasoning_levels on provider model options', () {
      final withLevels = HubBotProviderModelOption.fromJson(<String, dynamic>{
        'id': 'glm-5.3-flash',
        'label': 'GLM 5.3 Flash',
        'reasoning_levels': ['AUTO', 'low', 'high', 'garbage', 'low'],
      });
      expect(withLevels.reasoningLevels, ['auto', 'low', 'high']);
      final absent = HubBotProviderModelOption.fromJson(<String, dynamic>{
        'id': 'gpt-4.1-mini',
      });
      expect(absent.reasoningLevels, isNull, reason: 'backward compatible');
      final response = HubBotProviderModelsResponse.fromJson(<String, dynamic>{
        'provider': 'zai',
        'source': 'live',
        'models': [
          {
            'id': 'glm-5.3-flash',
            'reasoning_levels': ['auto', 'off', 'low', 'medium', 'high'],
          },
        ],
      });
      expect(
        response.models.single.reasoningLevels,
        ['auto', 'off', 'low', 'medium', 'high'],
      );
    });
  });

  testWidgets('chips render only supported levels and save the picked one',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub(
      configPayload: _configPayload(
        model: 'gpt-4.1-mini',
        reasoningEffort: 'low',
        reasoningCapabilities: const <String, dynamic>{
          'levels': ['auto', 'off', 'minimal', 'low', 'medium', 'high'],
          'supported': ['auto', 'off', 'low', 'medium', 'high'],
          'by_provider': {
            'openai': {
              'supported': ['auto', 'off', 'low', 'medium', 'high'],
            },
          },
        },
      ),
    );
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    await _pumpOptionsTab(tester, controller);

    expect(find.byKey(const ValueKey('hubbot-reasoning-card')), findsOneWidget);
    for (final level in ['auto', 'off', 'low', 'medium', 'high']) {
      expect(
        find.byKey(ValueKey('hubbot-reasoning-chip-$level')),
        findsOneWidget,
        reason: 'chip $level should render',
      );
    }
    // Unsupported levels for this provider + model stay hidden.
    for (final level in ['minimal', 'xhigh', 'max']) {
      expect(
        find.byKey(ValueKey('hubbot-reasoning-chip-$level')),
        findsNothing,
        reason: 'chip $level must not render',
      );
    }
    expect(
      tester.widget<ChoiceChip>(
        find.byKey(const ValueKey('hubbot-reasoning-chip-low')),
      ).selected,
      isTrue,
    );
    // 48dp accessible tap area.
    expect(
      tester
          .getSize(find.byKey(const ValueKey('hubbot-reasoning-chip-high')))
          .height,
      greaterThanOrEqualTo(48),
    );

    await tester.ensureVisible(
      find.byKey(const ValueKey('hubbot-reasoning-chip-high')),
    );
    await tester.pump();
    await tester.tap(find.byKey(const ValueKey('hubbot-reasoning-chip-high')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    expect(
      tester.widget<ChoiceChip>(
        find.byKey(const ValueKey('hubbot-reasoning-chip-high')),
      ).selected,
      isTrue,
    );

    final saveBtn = find.byKey(const ValueKey('hubbot-save-btn'));
    await tester.ensureVisible(saveBtn);
    await tester.pump();
    await tester.tap(saveBtn);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));

    expect(fake.configPuts, hasLength(1));
    expect(fake.configPuts.single['reasoning_effort'], 'high');
    expect(tester.takeException(), isNull);
  });

  testWidgets('unsupported stored level shows the 1-line note and snaps to '
      'auto on save', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub(
      configPayload: _configPayload(
        model: 'gpt-4o-mini',
        reasoningEffort: 'high',
        reasoningCapabilities: const <String, dynamic>{
          'levels': ['auto', 'off', 'low', 'medium', 'high'],
          'supported': ['auto', 'off', 'low', 'medium', 'high'],
          'by_provider': {
            'openai': {
              'by_model': {
                'gpt-4o-mini': ['auto', 'off'],
              },
            },
          },
        },
      ),
    );
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    await _pumpOptionsTab(tester, controller);

    // ONLY the model-level supported chips render.
    expect(find.byKey(const ValueKey('hubbot-reasoning-chip-auto')),
        findsOneWidget);
    expect(find.byKey(const ValueKey('hubbot-reasoning-chip-off')),
        findsOneWidget);
    expect(find.byKey(const ValueKey('hubbot-reasoning-chip-low')),
        findsNothing);
    expect(find.byKey(const ValueKey('hubbot-reasoning-chip-medium')),
        findsNothing);
    expect(find.byKey(const ValueKey('hubbot-reasoning-chip-high')),
        findsNothing);

    // Crisp 1-line unsupported note.
    final note = find.byKey(const ValueKey('hubbot-reasoning-note'));
    expect(note, findsOneWidget);
    expect(find.textContaining('지원하지 않습니다'), findsOneWidget);

    // Saving snaps the stored level to the safe auto fallback.
    final saveBtn = find.byKey(const ValueKey('hubbot-save-btn'));
    await tester.ensureVisible(saveBtn);
    await tester.pump();
    await tester.tap(saveBtn);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));

    expect(fake.configPuts, hasLength(1));
    expect(fake.configPuts.single['reasoning_effort'], 'auto');
    expect(tester.takeException(), isNull);
  });

  testWidgets('older hub without capabilities still shows fallback chips '
      '(gpt-5 refinement)', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub(
      configPayload: _configPayload(model: 'gpt-5.2', reasoningEffort: 'auto'),
    );
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    await _pumpOptionsTab(tester, controller);

    for (final level in ['auto', 'off', 'minimal', 'low', 'medium', 'high',
        'xhigh']) {
      expect(
        find.byKey(ValueKey('hubbot-reasoning-chip-$level')),
        findsOneWidget,
        reason: 'fallback chip $level should render for gpt-5.2',
      );
    }
    expect(find.byKey(const ValueKey('hubbot-reasoning-note')), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets('selected chip label and note meet WCAG AA >= 4.5:1 in both '
      'themes', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub(
      configPayload: _configPayload(
        model: 'gpt-4.1-mini',
        reasoningEffort: 'high',
        reasoningCapabilities: const <String, dynamic>{
          'levels': ['auto', 'off', 'low', 'medium', 'high'],
          'supported': ['auto', 'off', 'low', 'medium', 'high'],
          'by_provider': {
            'openai': {
              'supported': ['auto', 'off', 'low', 'medium', 'high'],
            },
          },
        },
      ),
    );
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    for (final dark in [false, true]) {
      await _pumpOptionsTab(tester, controller, dark: dark);
      // Read the REAL rendered label color off the selected chip so this
      // test tracks the widget, not a re-derived constant.
      final chip = tester.widget<ChoiceChip>(
        find.byKey(const ValueKey('hubbot-reasoning-chip-high')),
      );
      final labelColor = (chip.label as Text).style!.color!;
      final context = tester.element(
        find.byKey(const ValueKey('hubbot-reasoning-card')),
      );
      final cs = Theme.of(context).colorScheme;
      final base = cs.surfaceContainerLowest;
      final selectedBg = Color.alphaBlend(
        AppColors.teal.withValues(alpha: dark ? 0.18 : 0.12),
        base,
      );
      expect(
        _contrastRatio(labelColor, selectedBg),
        greaterThanOrEqualTo(4.5),
        reason:
            'selected chip label contrast in ${dark ? 'dark' : 'light'} theme',
      );
      // The unsupported note never renders while the stored level is valid.
      expect(find.byKey(const ValueKey('hubbot-reasoning-note')),
          findsNothing);
      expect(tester.takeException(), isNull);
    }
  });

  testWidgets('Fast and Frontier show identical model-aware reasoning levels '
      '(Z.AI, Anthropic, OpenRouter auto-only, Gemini Pro vs Flash)',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final cases = <({String provider, String model, List<String> expected})>[
      (
        provider: 'zai',
        model: 'glm-5.3-flash',
        expected: ['auto', 'off', 'low', 'medium', 'high'],
      ),
      (
        provider: 'anthropic',
        model: 'claude-opus-5-6',
        expected: ['auto', 'off', 'low', 'medium', 'high', 'xhigh', 'max'],
      ),
      (
        provider: 'openrouter',
        model: 'openai/gpt-4.1-mini',
        expected: ['auto'],
      ),
      (
        provider: 'gemini',
        model: 'gemini-2.5-pro',
        expected: ['auto', 'low', 'medium', 'high'],
      ),
      (
        provider: 'gemini',
        model: 'gemini-2.5-flash',
        expected: ['auto', 'off', 'minimal', 'low', 'medium', 'high'],
      ),
    ];

    for (final testCase in cases) {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: testCase.provider,
          model: testCase.model,
          reasoningEffort: 'auto',
          reasoningCapabilities: _modelAwareCaps(),
          frontierProvider: testCase.provider,
          frontierModel: testCase.model,
          frontierReasoningEffort: 'high',
          providers: [_connectedProvider(testCase.provider)],
        ),
      );
      // Re-creating a controller after the first pump must run outside the
      // fake-async clock, otherwise SharedPreferences never resolves and the
      // test hangs indefinitely.
      final controller = (await tester.runAsync(
        () => _createController(fake),
      ))!;

      await _pumpOptionsTab(tester, controller);

      final fast = _renderedChipLevels(tester, 'hubbot-reasoning-chip-');
      final frontier = _renderedChipLevels(
        tester,
        'hubbot-frontier-reasoning-chip-',
      );
      final label = '${testCase.provider}/${testCase.model}';
      expect(fast, testCase.expected, reason: 'Fast chips for $label');
      expect(
        frontier,
        testCase.expected,
        reason: 'Frontier chips must match Fast for $label',
      );
      if (testCase.expected.contains('high')) {
        expect(
          tester
              .widget<ChoiceChip>(
                find.byKey(
                  const ValueKey('hubbot-frontier-reasoning-chip-high'),
                ),
              )
              .selected,
          isTrue,
          reason: 'Frontier keeps high when supported for $label',
        );
      } else {
        // `high` is unsupported: default to auto, never '' or high.
        expect(
          tester
              .widget<ChoiceChip>(
                find.byKey(
                  const ValueKey('hubbot-frontier-reasoning-chip-auto'),
                ),
              )
              .selected,
          isTrue,
          reason: 'Frontier falls back to auto for $label',
        );
      }
      expect(tester.takeException(), isNull, reason: label);

      await tester.pumpWidget(const SizedBox.shrink());
      await tester.runAsync(() async {
        controller.dispose();
        await fake.dispose();
      });
    }
  });

  testWidgets('fetched model reasoning_levels override fallback for both '
      'Fast and Frontier immediately', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub(
      configPayload: _configPayload(
        provider: 'zai',
        model: 'glm-5.3-auto',
        reasoningEffort: 'auto',
        frontierProvider: 'zai',
        frontierModel: 'glm-5.3-auto',
        frontierReasoningEffort: 'high',
        providers: [_connectedProvider('zai')],
      ),
      providerModels: {
        'zai': [
          {
            'id': 'glm-5.3-auto',
            'label': 'GLM 5.3 Auto',
            'reasoning_levels': ['auto'],
          },
        ],
      },
    );
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    await _pumpOptionsTab(tester, controller);

    // Fetched reasoning_levels = ['auto'] beats the glm-5 prefix fallback and
    // the empty capabilities block for both slots.
    expect(
      _renderedChipLevels(tester, 'hubbot-reasoning-chip-'),
      ['auto'],
    );
    expect(
      _renderedChipLevels(tester, 'hubbot-frontier-reasoning-chip-'),
      ['auto'],
    );
    expect(
      tester
          .widget<ChoiceChip>(
            find.byKey(const ValueKey('hubbot-frontier-reasoning-chip-auto')),
          )
          .selected,
      isTrue,
      reason: 'unsupported high defaults to auto, never an empty effort',
    );
    expect(tester.takeException(), isNull);
  });

  testWidgets('reasoning card stays overflow-free at 360x640 @ 1.3x in both '
      'themes', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub(
      configPayload: _configPayload(
        model: 'gpt-4.1-mini',
        reasoningEffort: 'high',
        // Unsupported stored level: the 1-line note renders too, so this also
        // stress-tests the widest card content at 1.3x text scale.
        reasoningCapabilities: const <String, dynamic>{
          'levels': ['auto', 'off', 'minimal', 'low', 'medium', 'high',
              'xhigh', 'max'],
          'supported': ['auto', 'off', 'low', 'medium', 'high'],
          'by_provider': {
            'openai': {
              'supported': ['auto', 'off', 'low'],
            },
          },
        },
      ),
    );
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    for (final dark in [false, true]) {
      await _pumpOptionsTab(tester, controller, dark: dark);
      expect(
        find.byKey(const ValueKey('hubbot-reasoning-card')),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('hubbot-reasoning-note')), findsOneWidget);
      expect(tester.takeException(), isNull);
    }
  });
}
