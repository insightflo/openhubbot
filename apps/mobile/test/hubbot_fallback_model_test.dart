// HubBot fallback LLM model + unified settings sheet tests (Tracks F2, U3).
//
// Covers:
//  1. `HubBotConfig` fallback fields: defaults on older hubs, nested-envelope
//     and flat payloads, `copyWith`, the `toFallbackUpdateJson` wire shape,
//     the ordered `fallback_models` chain (multi-entry parse plus the legacy
//     single `fallback_provider` synthesis) and `toFallbackChainUpdateJson`.
//  2. Provider connection fields (`connected` / `connection_status` /
//     `connection_hint`) with safe defaults on older hubs.
//  3. The unified single-scroll sheet: no 3-tab split, 연결됨 / 연결 안 됨
//     provider groups, ordered backup rows (1, 2, ...), Move Up / Move Down /
//     Delete, the inline add / edit editor, and the saved `fallback_models`
//     payload with the flat `fallback_*` mirror of entry [0].
//  4. A saved backup key shows the badge + clear action and wipes on save.
//  5. The 주 모델 card picks a subscription provider, model and reasoning.
//  6. 360x640 @ 1.3x light+dark zero-overflow rendering.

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
Widget _sheetApp(HubController controller, {required bool dark}) => MaterialApp(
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

/// Taps [key] after scrolling it into view inside the unified scroll.
Future<void> _tapVisible(WidgetTester tester, Key key) async {
  final finder = find.byKey(key);
  await tester.ensureVisible(finder);
  await tester.pump();
  await tester.tap(finder);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
}

/// Switches to one of the three top-level tabs (`providers` / `models` / `ops`).
Future<void> _openTab(WidgetTester tester, String id) async {
  final tab = find.byKey(ValueKey('hubbot-settings-tab-$id'));
  await tester.ensureVisible(tab);
  await tester.pump();
  await tester.tap(tab);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
}

Future<void> _save(WidgetTester tester) =>
    _tapVisible(tester, const ValueKey('hubbot-save-btn'));

/// Model text of every backup row, top to bottom.
List<String> _rowModels(WidgetTester tester, int count) => [
  for (var i = 0; i < count; i++)
    tester
        .widgetList<Text>(
          find.descendant(
            of: find.byKey(ValueKey('hubbot-fallback-edit-$i')),
            matching: find.byType(Text),
          ),
        )
        .first
        .data!,
];

String _fieldText(WidgetTester tester, Key key) =>
    tester.widget<TextField>(find.byKey(key)).controller!.text;

void _expectFallbackChips(WidgetTester tester) {
  expect(find.byKey(const ValueKey('hubbot-fallback-editor')), findsOneWidget);
  // The editor offers the connected non-CLI LLM providers. `google` is
  // display-mapped to `gemini`, so the connected chip carries the `gemini`
  // id (Guardrail 4 keeps the stored string only for what is saved).
  for (final id in <String>['opencode', 'anthropic', 'openai', 'gemini']) {
    expect(
      find.byKey(ValueKey('hubbot-fallback-chip-$id')),
      findsOneWidget,
      reason: 'missing backup provider chip: $id',
    );
  }
  // The chain itself is the on/off switch now: no `none` chip.
  expect(find.byKey(const ValueKey('hubbot-fallback-chip-none')), findsNothing);
  // `custom` only appears while it is the edited value, never as a catalog
  // entry, so a stale hand-entered id can not be re-picked by accident.
  expect(
    find.byKey(const ValueKey('hubbot-fallback-chip-custom')),
    findsNothing,
  );
}

/// Three-entry ordered chain as a newer hub reports it.
List<Map<String, dynamic>> _chainPayload() => <Map<String, dynamic>>[
  {
    'provider': 'opencode',
    'model': 'deepseek-v4.1-flash-free',
    'base_url': 'https://opencode.ai/zen/v1',
    'has_api_key': false,
    'api_key_hint': '',
  },
  {
    'provider': 'anthropic',
    'model': 'claude-sonnet-4-5',
    'base_url': 'https://api.anthropic.com',
    'has_api_key': true,
    'api_key_hint': 'sk-ab12',
  },
  {
    'provider': 'openai',
    'model': 'gpt-4o-mini',
    'base_url': 'https://api.openai.com/v1',
    'has_api_key': false,
    'api_key_hint': '',
  },
];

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

  group('HubBotConfig fallback_models chain (model layer)', () {
    test('parses a multi-entry fallback_models chain in order', () {
      final cfg = HubBotConfig.fromJson(<String, dynamic>{
        'config': <String, dynamic>{
          'fallback_provider': 'opencode',
          'fallback_model': 'deepseek-v4.1-flash-free',
          'fallback_models': <dynamic>[
            ..._chainPayload(),
            'garbage',
            {'provider': 'none', 'model': 'x'},
          ],
        },
      });
      expect(cfg.fallbackModels, hasLength(3));
      expect(cfg.fallbackModels.map((e) => e.provider).toList(), <String>[
        'opencode',
        'anthropic',
        'openai',
      ]);
      expect(cfg.fallbackModels[1].model, 'claude-sonnet-4-5');
      expect(cfg.fallbackModels[1].hasApiKey, isTrue);
      expect(cfg.fallbackModels[1].apiKeyHint, 'sk-ab12');
      expect(cfg.fallbackModels[1].keySaved, isTrue);
      // Transient write-only fields are never parsed from a hub response.
      expect(cfg.fallbackModels[1].apiKey, '');
      expect(cfg.fallbackModels[1].clearApiKey, isFalse);
    });

    test('caps the chain at kHubBotMaxFallbackModels entries', () {
      final cfg = HubBotConfig.fromJson(<String, dynamic>{
        'fallback_models': <Map<String, dynamic>>[
          for (var i = 0; i < 9; i++) {'provider': 'openai', 'model': 'm$i'},
        ],
      });
      expect(cfg.fallbackModels, hasLength(kHubBotMaxFallbackModels));
      expect(cfg.fallbackModels.last.model, 'm5');
    });

    test('falls back to the legacy single fallback_provider when the chain '
        'is absent', () {
      final legacy = HubBotConfig.fromJson(<String, dynamic>{
        'fallback_provider': 'anthropic',
        'fallback_model': 'claude-sonnet-4-5',
        'fallback_base_url': 'https://api.anthropic.com',
        'has_fallback_api_key': true,
        'fallback_api_key_hint': 'sk-ab12',
      });
      expect(legacy.fallbackModels, hasLength(1));
      final only = legacy.fallbackModels.single;
      expect(only.provider, 'anthropic');
      expect(only.model, 'claude-sonnet-4-5');
      expect(only.baseUrl, 'https://api.anthropic.com');
      expect(only.hasApiKey, isTrue);
      expect(only.apiKeyHint, 'sk-ab12');

      // A disabled legacy fallback and an older hub yield an empty chain.
      expect(
        HubBotConfig.fromJson(<String, dynamic>{
          'fallback_provider': 'none',
        }).fallbackModels,
        isEmpty,
      );
      expect(
        HubBotConfig.fromJson(<String, dynamic>{}).fallbackModels,
        isEmpty,
      );

      // An explicit empty chain wins over stale flat fields.
      expect(
        HubBotConfig.fromJson(<String, dynamic>{
          'fallback_provider': 'openai',
          'fallback_model': 'gpt-4o-mini',
          'fallback_models': <dynamic>[],
        }).fallbackModels,
        isEmpty,
      );
    });

    test('toFallbackChainUpdateJson emits the chain and mirrors entry [0]', () {
      const chain = <HubBotFallbackEntry>[
        HubBotFallbackEntry(
          provider: 'anthropic',
          model: 'claude-sonnet-4-5',
          baseUrl: 'https://api.anthropic.com',
          hasApiKey: true,
          apiKeyHint: 'sk-ab12',
          apiKey: ' sk-new ',
          clearApiKey: false,
        ),
        HubBotFallbackEntry(provider: 'none', model: 'skip-me'),
        HubBotFallbackEntry(
          provider: 'opencode',
          model: 'deepseek-v4.1-flash-free',
          baseUrl: 'https://opencode.ai/zen/v1',
          clearApiKey: true,
        ),
      ];
      expect(
        const HubBotConfig.empty().toFallbackChainUpdateJson(chain),
        <String, dynamic>{
          'fallback_models': <Map<String, dynamic>>[
            {
              'provider': 'anthropic',
              'model': 'claude-sonnet-4-5',
              'base_url': 'https://api.anthropic.com',
              'api_key': 'sk-new',
            },
            {
              'provider': 'opencode',
              'model': 'deepseek-v4.1-flash-free',
              'base_url': 'https://opencode.ai/zen/v1',
              'clear_api_key': true,
            },
          ],
          'fallback_provider': 'anthropic',
          'fallback_model': 'claude-sonnet-4-5',
          'fallback_base_url': 'https://api.anthropic.com',
          'fallback_api_key': 'sk-new',
        },
      );
      // An empty chain disables the legacy single fallback as well.
      expect(
        const HubBotConfig.empty().toFallbackChainUpdateJson(
          const <HubBotFallbackEntry>[],
        ),
        <String, dynamic>{
          'fallback_models': <Map<String, dynamic>>[],
          'fallback_provider': 'none',
          'fallback_model': '',
          'fallback_base_url': '',
        },
      );
      // Without an argument the parsed chain is re-emitted (no keys leak).
      final parsed = HubBotConfig.fromJson(<String, dynamic>{
        'fallback_models': _chainPayload(),
      });
      final wire = parsed.toFallbackChainUpdateJson();
      expect((wire['fallback_models'] as List), hasLength(3));
      expect(wire.toString(), isNot(contains('api_key\'')));
      expect(wire['fallback_provider'], 'opencode');
    });
  });

  group('HubBotProviderSpec connection status', () {
    test('parses connected / connection_status / connection_hint', () {
      final spec = HubBotProviderSpec.fromJson(<String, dynamic>{
        'id': 'claude-sub',
        'auth_type': 'subscription',
        'connected': true,
        'connection_status': 'connected',
        'connection_hint': 'CLI 로그인됨',
      });
      expect(spec.connected, isTrue);
      expect(spec.connectionStatus, 'connected');
      expect(spec.connectionHint, 'CLI 로그인됨');
      expect(spec.connectionReported, isTrue);

      final installed = HubBotProviderSpec.fromJson(<String, dynamic>{
        'id': 'chatgpt-sub',
        'connected': false,
        'connection_status': 'installed',
      });
      expect(installed.connected, isFalse);
      expect(installed.connectionStatus, 'installed');
    });

    test('older hubs default safely to disconnected and unreported', () {
      final spec = HubBotProviderSpec.fromJson(<String, dynamic>{
        'id': 'openai',
        'auth_type': 'api_key',
      });
      expect(spec.connected, isFalse);
      expect(spec.connectionStatus, 'disconnected');
      expect(spec.connectionHint, '');
      expect(spec.connectionReported, isFalse);

      final garbage = HubBotProviderSpec.fromJson(<String, dynamic>{
        'id': 'openai',
        'connection_status': 'sideways',
      });
      expect(garbage.connectionStatus, 'disconnected');
      expect(garbage.connectionReported, isFalse);
    });
  });

  testWidgets('quick add + inline editor build the ordered chain and save '
      'fallback_models with the flat mirror', (tester) async {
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
    expect(find.byKey(const ValueKey('hubbot-fallback-card')), findsOneWidget);
    expect(find.byKey(const ValueKey('hubbot-fallback-empty')), findsOneWidget);
    expect(
      tester
          .widget<Text>(find.byKey(const ValueKey('hubbot-fallback-count')))
          .data,
      '자동 · 0',
    );

    // Quick add: the keyless OpenCode free preset becomes backup #1.
    await _tapVisible(tester, const ValueKey('hubbot-fallback-add-opencode'));
    expect(find.byKey(const ValueKey('hubbot-fallback-row-0')), findsOneWidget);
    expect(
      find.byKey(const ValueKey('hubbot-fallback-add-opencode')),
      findsNothing,
    );

    // 백업 모델 추가 opens the inline editor; a keyed provider shows the key
    // field with the not-saved badge and no clear action.
    await _tapVisible(tester, const ValueKey('hubbot-fallback-add-btn'));
    _expectFallbackChips(tester);
    await _tapVisible(tester, const ValueKey('hubbot-fallback-chip-anthropic'));
    expect(
      _fieldText(tester, const ValueKey('hubbot-fallback-model-input')),
      'claude-sonnet-4-5',
    );
    expect(
      _fieldText(tester, const ValueKey('hubbot-fallback-base-url-input')),
      'https://api.anthropic.com',
    );
    expect(
      find.byKey(const ValueKey('hubbot-fallback-api-key-status')),
      findsOneWidget,
    );
    expect(
      find.byKey(const ValueKey('hubbot-fallback-api-key-clear')),
      findsNothing,
    );
    final keyField = find.byKey(
      const ValueKey('hubbot-fallback-api-key-input'),
    );
    await tester.ensureVisible(keyField);
    await tester.enterText(keyField, 'sk-anthropic-fallback');
    await tester.pump();

    // Switching to the keyless OpenCode chip hides the key field.
    await _tapVisible(tester, const ValueKey('hubbot-fallback-chip-opencode'));
    expect(
      find.byKey(const ValueKey('hubbot-fallback-api-key-input')),
      findsNothing,
    );
    await _tapVisible(tester, const ValueKey('hubbot-fallback-chip-anthropic'));
    await tester.ensureVisible(keyField);
    await tester.enterText(keyField, 'sk-anthropic-fallback');
    await tester.pump();
    await _tapVisible(tester, const ValueKey('hubbot-fallback-editor-apply'));

    expect(find.byKey(const ValueKey('hubbot-fallback-editor')), findsNothing);
    expect(
      tester
          .widget<Text>(find.byKey(const ValueKey('hubbot-fallback-index-0')))
          .data,
      '1',
    );
    expect(
      tester
          .widget<Text>(find.byKey(const ValueKey('hubbot-fallback-index-1')))
          .data,
      '2',
    );
    expect(
      tester
          .widget<Text>(find.byKey(const ValueKey('hubbot-fallback-count')))
          .data,
      '자동 · 2',
    );

    await _save(tester);
    expect(fake.configPuts, hasLength(1));
    final body = fake.configPuts.single;
    expect(body['fallback_models'], <Map<String, dynamic>>[
      {
        'provider': 'opencode',
        'model': 'deepseek-v4.1-flash-free',
        'base_url': 'https://opencode.ai/zen/v1',
      },
      {
        'provider': 'anthropic',
        'model': 'claude-sonnet-4-5',
        'base_url': 'https://api.anthropic.com',
        'api_key': 'sk-anthropic-fallback',
      },
    ]);
    // Legacy flat fields mirror entry [0] for older hubs.
    expect(body['fallback_provider'], 'opencode');
    expect(body['fallback_model'], 'deepseek-v4.1-flash-free');
    expect(body['fallback_base_url'], 'https://opencode.ai/zen/v1');
    expect(body.containsKey('fallback_api_key'), isFalse);
    // Untouched primary provider/model are omitted: an unconfigured hub must
    // never be silently written with `provider: 'openai'`, and the vault
    // fields stay out of the models save intent.
    expect(body.containsKey('provider'), isFalse);
    expect(body.containsKey('model'), isFalse);
    expect(body.containsKey('base_url'), isFalse);
    expect(body.containsKey('api_key'), isFalse);
    expect(body.containsKey('auth_type'), isFalse);
    expect(tester.takeException(), isNull);
  });

  testWidgets('Move Up / Move Down / Delete reorder the chain and save the '
      'reordered fallback_models', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub(
      configPayload: <String, dynamic>{
        ..._configPayload(),
        'fallback_provider': 'opencode',
        'fallback_model': 'deepseek-v4.1-flash-free',
        'fallback_models': _chainPayload(),
      },
    );
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    await _pumpSheet(tester, controller);
    expect(_rowModels(tester, 3), <String>[
      'deepseek-v4.1-flash-free',
      'claude-sonnet-4-5',
      'gpt-4o-mini',
    ]);
    for (var i = 0; i < 3; i++) {
      expect(
        tester
            .widget<Text>(find.byKey(ValueKey('hubbot-fallback-index-$i')))
            .data,
        '${i + 1}',
      );
    }
    // Icon-only actions are Material IconButtons with tooltips, and the
    // ends of the list disable the impossible moves.
    final up0 = tester.widget<IconButton>(
      find.byKey(const ValueKey('hubbot-fallback-up-0')),
    );
    expect(up0.tooltip, '위로 이동');
    expect(up0.onPressed, isNull);
    expect(
      tester
          .widget<IconButton>(
            find.byKey(const ValueKey('hubbot-fallback-down-2')),
          )
          .onPressed,
      isNull,
    );
    expect(
      tester
          .widget<IconButton>(
            find.byKey(const ValueKey('hubbot-fallback-delete-1')),
          )
          .tooltip,
      '삭제',
    );

    await _tapVisible(tester, const ValueKey('hubbot-fallback-down-0'));
    expect(_rowModels(tester, 3), <String>[
      'claude-sonnet-4-5',
      'deepseek-v4.1-flash-free',
      'gpt-4o-mini',
    ]);
    await _tapVisible(tester, const ValueKey('hubbot-fallback-up-2'));
    expect(_rowModels(tester, 3), <String>[
      'claude-sonnet-4-5',
      'gpt-4o-mini',
      'deepseek-v4.1-flash-free',
    ]);
    await _tapVisible(tester, const ValueKey('hubbot-fallback-delete-1'));
    expect(_rowModels(tester, 2), <String>[
      'claude-sonnet-4-5',
      'deepseek-v4.1-flash-free',
    ]);
    expect(find.byKey(const ValueKey('hubbot-fallback-row-2')), findsNothing);

    await _save(tester);
    expect(fake.configPuts, hasLength(1));
    final body = fake.configPuts.single;
    expect(body['fallback_models'], <Map<String, dynamic>>[
      {
        'provider': 'anthropic',
        'model': 'claude-sonnet-4-5',
        'base_url': 'https://api.anthropic.com',
      },
      {
        'provider': 'opencode',
        'model': 'deepseek-v4.1-flash-free',
        'base_url': 'https://opencode.ai/zen/v1',
      },
    ]);
    expect(body['fallback_provider'], 'anthropic');
    expect(body['fallback_model'], 'claude-sonnet-4-5');
    // The stored anthropic key is kept server side, never echoed.
    expect(body.containsKey('fallback_api_key'), isFalse);
    expect(tester.takeException(), isNull);
  });

  testWidgets('saved key shows the badge + clear action and wipes on save', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    // Older hub: only the flat single-tier fields, synthesized into backup #1.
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
    expect(find.byKey(const ValueKey('hubbot-fallback-row-0')), findsOneWidget);
    expect(_rowModels(tester, 1), <String>['gpt-4o-mini']);

    await _tapVisible(tester, const ValueKey('hubbot-fallback-edit-0'));
    _expectFallbackChips(tester);
    expect(find.textContaining('키 저장됨 (sk-ab12)'), findsOneWidget);
    await _tapVisible(tester, const ValueKey('hubbot-fallback-api-key-clear'));
    await _tapVisible(tester, const ValueKey('hubbot-fallback-editor-apply'));

    await _save(tester);
    expect(fake.configPuts, hasLength(1));
    final body = fake.configPuts.single;
    expect(body['fallback_models'], <Map<String, dynamic>>[
      {
        'provider': 'openai',
        'model': 'gpt-4o-mini',
        'base_url': 'https://api.openai.com/v1',
        'clear_api_key': true,
      },
    ]);
    expect(body['fallback_provider'], 'openai');
    expect(body['clear_fallback_api_key'], isTrue);
    expect(body.containsKey('fallback_api_key'), isFalse);
    expect(tester.takeException(), isNull);
  });

  testWidgets('주 모델 card picks a subscription provider, model and reasoning '
      'effort and saves them', (tester) async {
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
    final dropdown = find.byKey(const ValueKey('hubbot-api-provider-dropdown'));
    final values = [
      for (final item
          in tester
              .widget<DropdownButton<String>>(
                find.descendant(
                  of: dropdown,
                  matching: find.byType(DropdownButton<String>),
                ),
              )
              .items!)
        item.value,
    ];
    // Subscription AND API-key providers share the one dropdown.
    expect(
      values,
      containsAll(<String>['chatgpt-sub', 'claude-sub', 'openai', 'opencode']),
    );

    await tester.tap(dropdown);
    await tester.pumpAndSettle();
    // The open menu scrolls to the current selection, so scroll it up until
    // the subscription item is built and hit-testable.
    final claudeItem = find.descendant(
      of: find.byType(DropdownMenuItem<String>),
      matching: find.text('Claude 구독'),
    );
    await tester.scrollUntilVisible(
      claudeItem,
      -48,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.pumpAndSettle();
    await tester.tap(claudeItem.last);
    await tester.pumpAndSettle();
    expect(
      tester.widget<DropdownButtonFormField<String>>(dropdown).initialValue,
      'claude-sub',
    );

    final modelField = find.byKey(const ValueKey('hubbot-model-field'));
    await tester.ensureVisible(modelField);
    await tester.enterText(modelField, 'claude-sonnet-4-5');
    await tester.pump();
    await _tapVisible(tester, const ValueKey('hubbot-reasoning-chip-high'));

    await _save(tester);
    expect(fake.configPuts, hasLength(1));
    final body = fake.configPuts.single;
    expect(body['provider'], 'claude-sub');
    expect(body['model'], 'claude-sonnet-4-5');
    expect(body['reasoning_effort'], 'high');
    // Guardrail 8: the models save intent omits the primary vault fields and
    // every decision / web-search / ops field.
    for (final key in <String>[
      'auth_type',
      'mode',
      'base_url',
      'api_key',
      'decision_mode',
      'decision_provider',
      'decision_model',
      'decision_base_url',
      'decision_api_key',
      'web_search_provider',
      'firecrawl_api_key',
      'tavily_api_key',
      'confirm_before_action',
      'auto_welcome',
      'proactive_watchdog',
      'stall_threshold_minutes',
      'system_prompt_extra',
      'user_timezone',
    ]) {
      expect(body.containsKey(key), isFalse, reason: 'models save sent $key');
    }
    expect(tester.takeException(), isNull);
  });

  testWidgets('tabbed sheet: 5 제공자 sections, drill-down and zero overflow '
      'at 360x640 @ 1.3x in both themes', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub(
      configPayload: <String, dynamic>{
        ..._configPayload(),
        'configured': true,
        'mode': 'autonomous',
        'provider': 'openai',
        'auth_type': 'api_key',
        'model': 'gpt-4.1-mini',
        'api_key_set': true,
        'api_key_hint': 'sk-9f2a',
        'fallback_models': _chainPayload(),
        'providers': <Map<String, dynamic>>[
          {
            'id': 'chatgpt-sub',
            'label': 'ChatGPT 구독',
            'auth_type': 'subscription',
            'connected': false,
            'connection_status': 'installed',
            'connection_hint': 'CLI 설치됨',
          },
          {
            'id': 'openai',
            'label': 'OpenAI',
            'auth_type': 'api_key',
            'connected': true,
            'connection_status': 'connected',
            'connection_hint': 'sk-9f2a',
          },
          {
            'id': 'opencode',
            'label': 'OpenCode Zen (무료)',
            'auth_type': 'api_key',
            'connected': true,
            'connection_status': 'connected',
            'connection_hint': '무료 · 키 불필요',
          },
          {
            'id': 'anthropic',
            'label': 'Anthropic',
            'auth_type': 'api_key',
            'connected': false,
            'connection_status': 'disconnected',
          },
        ],
      },
    );
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    for (final dark in [false, true]) {
      await _pumpSheet(tester, controller, dark: dark);
      await _openTab(tester, 'models');

      // Exactly the three web-parity tabs, none of the retired split strip.
      for (final id in <String>['providers', 'models', 'ops']) {
        expect(
          find.byKey(ValueKey('hubbot-settings-tab-$id')),
          findsOneWidget,
          reason: 'missing tab: $id',
        );
      }
      for (final key in <String>[
        'hubbot-tab-subscription',
        'hubbot-tab-api-key',
        'hubbot-tab-options',
        'hubbot-providers-card',
        'hubbot-providers-connected',
        'hubbot-providers-disconnected',
      ]) {
        expect(find.byKey(ValueKey(key)), findsNothing, reason: key);
      }

      // 모델 설정 is the default tab and owns the three slot cards.
      expect(find.byKey(const ValueKey('hubbot-primary-card')), findsOneWidget);
      expect(
        find.byKey(const ValueKey('hubbot-fallback-card')),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('hubbot-frontier-card')), findsOneWidget);
      expect(tester.takeException(), isNull);

      // The inline backup editor renders its saved-key badge and the row
      // actions without overflowing at 1.3x.
      await _tapVisible(tester, const ValueKey('hubbot-fallback-edit-1'));
      for (final key in <String>[
        'hubbot-fallback-delete-2',
        'hubbot-fallback-api-key-clear',
        'hubbot-fallback-editor-apply',
      ]) {
        await tester.ensureVisible(find.byKey(ValueKey(key)));
        await tester.pump();
        expect(tester.takeException(), isNull, reason: key);
      }
      final cardRect = tester.getRect(
        find.byKey(const ValueKey('hubbot-fallback-card')),
      );
      expect(cardRect.width, lessThanOrEqualTo(360.0));
      await _tapVisible(
        tester,
        const ValueKey('hubbot-fallback-editor-cancel'),
      );

      // 제공자: search field + the five web-parity sections.
      await _openTab(tester, 'providers');
      expect(
        find.byKey(const ValueKey('hubbot-provider-search')),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('hubbot-providers-tab')), findsOneWidget);
      expect(find.text('구독 인증'), findsOneWidget);
      for (final section in <String>[
        'connected',
        'subscription',
        'api',
        'websearch',
        'decision',
      ]) {
        expect(
          find.byKey(ValueKey('hubbot-providers-section-$section')),
          findsOneWidget,
          reason: 'missing section: $section',
        );
      }

      final connectedSection = find.byKey(
        const ValueKey('hubbot-providers-section-connected'),
      );
      for (final id in <String>['openai', 'opencode']) {
        expect(
          find.descendant(
            of: connectedSection,
            matching: find.byKey(ValueKey('hubbot-provider-row-$id')),
          ),
          findsOneWidget,
          reason: '$id is connected',
        );
      }
      for (final section in <String>['subscription', 'api']) {
        final group = find.byKey(ValueKey('hubbot-providers-section-$section'));
        final id = section == 'subscription' ? 'chatgpt-sub' : 'anthropic';
        expect(
          find.descendant(
            of: group,
            matching: find.byKey(ValueKey('hubbot-provider-row-$id')),
          ),
          findsOneWidget,
          reason: '$id belongs to $section',
        );
      }
      // A reported-but-not-connected provider still tells the truth: the pill
      // says 미연결 while the hint keeps the detected CLI note.
      expect(
        tester
            .widget<Text>(
              find.byKey(const ValueKey('hubbot-provider-status-chatgpt-sub')),
            )
            .data,
        '미연결',
      );
      expect(
        tester
            .widget<Text>(
              find.byKey(const ValueKey('hubbot-provider-hint-chatgpt-sub')),
            )
            .data,
        'CLI 설치됨',
      );
      expect(
        tester
            .widget<Text>(
              find.byKey(const ValueKey('hubbot-provider-hint-openai')),
            )
            .data,
        'sk-9f2a',
      );
      // Guardrail 11: the master list carries NO footer action buttons.
      for (final key in <String>[
        'hubbot-save-btn',
        'hubbot-test-btn',
        'hubbot-reset-btn',
      ]) {
        expect(find.byKey(ValueKey(key)), findsNothing, reason: key);
      }
      expect(tester.takeException(), isNull);

      // Drill-down: provider detail owns the credential form + footer.
      await _tapVisible(tester, const ValueKey('hubbot-provider-row-anthropic'));
      expect(
        find.byKey(const ValueKey('hubbot-provider-detail')),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('hubbot-api-key-field')), findsOneWidget);
      expect(
        find.byKey(const ValueKey('hubbot-base-url-field')),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('hubbot-save-btn')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-test-btn')), findsOneWidget);
      expect(tester.takeException(), isNull);

      // Guardrail 12: system back returns to the 제공자 list, not out of the
      // sheet.
      await tester.binding.handlePopRoute();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(find.byKey(const ValueKey('hubbot-provider-detail')), findsNothing);
      expect(find.byKey(const ValueKey('hubbot-providers-tab')), findsOneWidget);

      // The decision + web search detail views render their cards.
      for (final entry in <String, String>{
        'decision': 'hubbot-decision-card',
        'web-search': 'hubbot-web-search-card',
      }.entries) {
        await _tapVisible(
          tester,
          ValueKey('hubbot-provider-row-${entry.key}'),
        );
        expect(
          find.byKey(ValueKey(entry.value)),
          findsOneWidget,
          reason: entry.key,
        );
        await tester.ensureVisible(
          find.byKey(const ValueKey('hubbot-save-btn')),
        );
        await tester.pump();
        expect(tester.takeException(), isNull, reason: entry.key);
        await _tapVisible(tester, const ValueKey('hubbot-provider-back'));
      }

      // 운영 동작 tab: ops copy + the two mandatory switches survive 1.3x.
      await _openTab(tester, 'ops');
      expect(find.byKey(const ValueKey('hubbot-pane-options')), findsOneWidget);
      for (final key in <String>[
        'hubbot-system-prompt-field',
        'hubbot-confirm-before-action-switch',
        'hubbot-auto-welcome-switch',
        'hubbot-reset-btn',
      ]) {
        await tester.ensureVisible(find.byKey(ValueKey(key)));
        await tester.pump();
        expect(tester.takeException(), isNull, reason: key);
      }
    }
  });
}
