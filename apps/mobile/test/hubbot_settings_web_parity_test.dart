// Wave A web-parity contract tests for `HubBotSettingsSheet`.
//
// Covers the Gate 1 requirements that the web dashboard already satisfies and
// that the mobile sheet must match exactly:
//  1. `hubBotConnectedLlmProviders`: connected-only filtering, non-LLM ids
//     excluded, strict slots (frontier / fallback) drop CLI-only subscriptions,
//     stored / unknown provider ids preserved, `google -> gemini` display
//     mapping, and the legacy `connectionReported == false` fallback.
//  2. `'models'` save intent: strictly omits the primary `base_url` /
//     `api_key` / `auth_type`, and omits `frontier_base_url` until the user
//     actually edits or clears it.
//  3. Per-scope dirty tracking: saving one tab never clobbers unsaved edits in
//     another tab.
//  4. Saving is blocked while the initial `/api/hubbot/config` load has not
//     succeeded.
//  5. A stored / unknown provider id survives a load + save round trip
//     untouched.
//  6. The 제공자 tab renders the five web sections, filters through
//     `hubbot-provider-search`, drills down one step, returns to the list on
//     system back (`PopScope`), and the 웹 검색 / 디시전 detail saves never
//     send `provider`.
//  7. Zero overflow at 360x640 @ 1.3x in dark AND light across all three tabs.

import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/models/hubbot_provider_logic.dart';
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
  'model': 'gpt-5.2',
  'configured': true,
  'last_message': {
    'id': 7,
    'from_id': 'hubbot',
    'text': '안녕하세요! 허브봇입니다.',
    'created_at': '2026-12-08T01:00:00Z',
  },
};

/// Base `GET /api/hubbot/config` payload; each test overrides the slots it
/// cares about.
Map<String, dynamic> _configPayload({
  String provider = 'openai',
  String authType = 'api_key',
  String model = 'gpt-5.2',
  String baseUrl = '',
  String reasoningEffort = 'auto',
  String decisionMode = 'off',
  List<Map<String, dynamic>> providers = const <Map<String, dynamic>>[],
}) => <String, dynamic>{
  'configured': true,
  'mode': 'autonomous',
  'provider': provider,
  'auth_type': authType,
  'model': model,
  'base_url': baseUrl,
  'api_key_set': false,
  'api_key_hint': '',
  'reasoning_effort': reasoningEffort,
  'confirm_before_action': true,
  'auto_welcome': true,
  'stall_threshold_minutes': 15,
  'system_prompt': '',
  'user_timezone': '',
  'decision_mode': decisionMode,
  'decision_enabled': decisionMode != 'off',
  'decision_provider': decisionMode == 'off' ? 'none' : 'jev-openrouter',
  'decision_model': decisionMode == 'off' ? '' : 'typesafe/jev-1.14',
  'decision_base_url': decisionMode == 'off'
      ? ''
      : 'https://openrouter.ai/api/alpha',
  'decision_confidence_threshold': 0.70,
  'providers': providers,
};

Map<String, dynamic> _providerEntry(
  String id,
  String label, {
  String authType = 'api_key',
  bool? connected,
  String connectionStatus = 'disconnected',
  String connectionHint = '',
}) {
  final entry = <String, dynamic>{
    'id': id,
    'label': label,
    'auth_type': authType,
  };
  if (connected != null) {
    entry['connected'] = connected;
    entry['connection_status'] = connectionStatus;
  }
  if (connectionHint.isNotEmpty) {
    entry['connection_hint'] = connectionHint;
  }
  return entry;
}

class _FakeHub {
  _FakeHub({Map<String, dynamic>? configPayload})
    : configPayload = configPayload ?? _configPayload();

  Map<String, dynamic> configPayload;

  /// `true` makes `GET /hubbot/config` answer 500 so the sheet can never mark
  /// its initial load as complete.
  bool failConfigGet = false;

  /// What HubBot no longer asks about; `null` plays an older hub.
  List<Map<String, dynamic>>? askRules;

  /// When set, `GET /hubbot/config` waits for it before answering, so a test
  /// can observe the "not loaded yet" state deterministically.
  Completer<void>? configGate;

  final List<StreamController<List<int>>> _sse = [];
  final List<Map<String, dynamic>> configPuts = [];
  final List<http.Request> requests = [];
  final List<Map<String, dynamic>> credentialPuts = [];
  final List<String> credentialDeletes = [];

  void _setProviderConnected(String id, bool connected) {
    final raw = configPayload['providers'];
    if (raw is! List) return;
    configPayload['providers'] = <dynamic>[
      for (final item in raw)
        if (item is Map &&
            (item['id']?.toString() == id ||
                item['provider']?.toString() == id))
          <String, dynamic>{
            ...Map<String, dynamic>.from(item),
            'connected': connected,
            'connection_status': connected ? 'connected' : 'disconnected',
          }
        else
          item,
    ];
  }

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
      requests.add(http.Request(req.method, req.url)..body = rawBody);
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
        if (req.method == 'GET') {
          final gate = configGate;
          if (gate != null) await gate.future;
          if (failConfigGet) {
            return _json({'error': 'config unavailable'}, 500);
          }
          return _json(configPayload);
        }
        if (req.method == 'PUT') {
          configPuts.add(body);
          configPayload = <String, dynamic>{...configPayload, ...body};
          return _json(configPayload);
        }
        if (req.method == 'DELETE') {
          configPayload = _configPayload(
            provider: '',
            authType: 'none',
            model: '',
          );
          return _json(configPayload);
        }
      }

      final rules = askRules;
      if (rules != null && p.startsWith('/hubbot/rules')) {
        final id = int.tryParse(p.split('/').last);
        if (req.method == 'DELETE') rules.removeWhere((r) => r['id'] == id);
        if (req.method == 'PATCH') {
          rules.firstWhere((r) => r['id'] == id).addAll(body);
        }
        return _json({'ok': true, 'rules': rules});
      }

      if (p == '/hubbot/models' && req.method == 'GET') {
        final provider = req.url.queryParameters['provider'] ?? '';
        return _json({
          'ok': true,
          'provider': provider,
          'source': 'live',
          'models': const [
            {'id': 'gpt-5.2-live', 'label': 'GPT-5.2 Live'},
            {'id': 'gpt-5.2-mini', 'label': 'GPT-5.2 Mini'},
          ],
        });
      }

      if (p.startsWith('/hubbot/providers/') &&
          p.endsWith('/credential')) {
        final parts = p.split('/');
        final id = parts.length >= 5 ? parts[3] : '';
        if (req.method == 'PUT') {
          credentialPuts.add(<String, dynamic>{'provider': id, ...body});
          _setProviderConnected(id, true);
          return _json(<String, dynamic>{
            'ok': true,
            'config': configPayload,
            'providers': configPayload['providers'],
          });
        }
        if (req.method == 'DELETE') {
          credentialDeletes.add(id);
          _setProviderConnected(id, false);
          return _json(<String, dynamic>{
            'ok': true,
            'config': configPayload,
            'providers': configPayload['providers'],
          });
        }
      }

      if (p == '/hubbot/test' && req.method == 'POST') {
        return _json({'ok': true, 'message': '연결 테스트 성공', 'latency_ms': 9});
      }

      if (p == '/hubbot/decision/local-status' && req.method == 'GET') {
        return _json({
          'ok': true,
          'provider': req.url.queryParameters['provider'] ?? 'local-ollama',
          'runtime_installed': true,
          'runtime_running': true,
          'installed_models': const <String>[],
          'recommended_models': const <Map<String, dynamic>>[],
        });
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

      // Older hub without the optional routes: 404 keeps optional cards off.
      return _json(const {'error': 'not found'}, 404);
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
    name: 'Parity Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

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

Future<void> _openTab(WidgetTester tester, String id) async {
  final tab = find.byKey(ValueKey('hubbot-settings-tab-$id'));
  await tester.ensureVisible(tab);
  await tester.pump();
  await tester.tap(tab);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
}

Future<void> _tapVisible(WidgetTester tester, Key key) async {
  final finder = find.byKey(key);
  await tester.ensureVisible(finder);
  await tester.pump();
  await tester.tap(finder);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
}

Future<void> _openProviderDetail(WidgetTester tester, String id) async {
  await _openTab(tester, 'providers');
  await _tapVisible(tester, ValueKey('hubbot-provider-row-$id'));
}

List<String?> _dropdownValues(WidgetTester tester, String key) {
  final dropdown = tester.widget<DropdownButton<String>>(
    find.descendant(
      of: find.byKey(ValueKey(key)),
      matching: find.byType(DropdownButton<String>),
    ),
  );
  return [for (final item in dropdown.items ?? const []) item.value];
}

String? _dropdownInitialValue(WidgetTester tester, String key) =>
    tester
        .widget<DropdownButtonFormField<String>>(find.byKey(ValueKey(key)))
        .initialValue;

String _fieldText(WidgetTester tester, String key) =>
    tester.widget<TextField>(find.byKey(ValueKey(key))).controller!.text;

/// The single-control picker shows a dropdown when models are loaded; switch
/// it to 직접 입력 mode so the TextField (and its stable key) is visible.
Future<void> _switchToManualModelField(
  WidgetTester tester, {
  required String slot,
  required String fieldKey,
}) async {
  final field = find.byKey(ValueKey(fieldKey));
  if (field.evaluate().isEmpty) {
    await _tapVisible(
      tester,
      ValueKey('hubbot-model-picker-toggle-$slot'),
    );
    await tester.pump();
  }
  expect(field, findsOneWidget);
}

bool? _saveEnabled(WidgetTester tester) =>
    tester.widget<FilledButton>(find.byKey(const ValueKey('hubbot-save-btn')))
        .onPressed !=
    null;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('hubBotConnectedLlmProviders (web parity filter)', () {
    HubBotConfig config(
      List<Map<String, dynamic>> providers, {
      String provider = 'openai',
    }) => HubBotConfig.fromJson(
      _configPayload(provider: provider, providers: providers),
    );

    test('keeps only connected LLM providers and drops non-LLM ids', () {
      final cfg = config(<Map<String, dynamic>>[
        _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
        _providerEntry('anthropic', 'Anthropic', connected: false),
        _providerEntry('gemini', 'Gemini', connected: true, connectionStatus: 'connected'),
        _providerEntry('websearch', 'Web search', connected: true, connectionStatus: 'connected'),
        _providerEntry('web-search', 'Web search', connected: true, connectionStatus: 'connected'),
        _providerEntry('decision', 'Decision', connected: true, connectionStatus: 'connected'),
        _providerEntry('none', 'None', connected: true, connectionStatus: 'connected'),
      ]);

      final primary = hubBotConnectedLlmProviders(cfg, forSlot: 'primary');
      expect(primary.map((spec) => spec.id), <String>['openai', 'gemini']);
      for (final spec in primary) {
        expect(kHubBotNonLlmProviderIds, isNot(contains(spec.id)));
      }

      // An older hub that reports connection state is NOT treated as legacy:
      // the unconnected provider stays hidden in every slot.
      for (final slot in <String>['frontier', 'fallback']) {
        expect(
          hubBotConnectedLlmProviders(cfg, forSlot: slot).map((s) => s.id),
          <String>['openai', 'gemini'],
          reason: slot,
        );
      }
    });

    test('strict slots exclude CLI-only subscriptions', () {
      final cfg = config(<Map<String, dynamic>>[
        _providerEntry(
          'chatgpt-sub',
          'ChatGPT 구독',
          authType: 'subscription',
          connected: true,
          connectionStatus: 'connected',
        ),
        _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
        _providerEntry(
          'ocx-proxy',
          'OpenCodex gateway',
          authType: 'subscription',
          connected: true,
          connectionStatus: 'connected',
        ),
      ]);
      final primary = hubBotConnectedLlmProviders(cfg, forSlot: 'primary');
      expect(primary.map((spec) => spec.id), contains('chatgpt-sub'));
      expect(primary.map((spec) => spec.id), contains('ocx-proxy'));

      for (final slot in <String>['frontier', 'fallback']) {
        final ids = hubBotConnectedLlmProviders(
          cfg,
          forSlot: slot,
        ).map((spec) => spec.id).toList();
        expect(ids, isNot(contains('chatgpt-sub')), reason: slot);
        // A non-CLI subscription / gateway is still a valid fallback target.
        expect(ids, contains('ocx-proxy'), reason: slot);
        expect(ids, contains('openai'), reason: slot);
      }
    });

    test('subscription providers flagged api_style == cli are CLI-only', () {
      final cfg = config(<Map<String, dynamic>>[
        <String, dynamic>{
          'id': 'vendor-sub',
          'label': 'Vendor sub',
          'auth_type': 'subscription',
          'api_style': 'cli',
          'connected': true,
          'connection_status': 'connected',
        },
        _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
      ]);
      expect(hubBotIsCliSubscriptionProvider(cfg.providers.first), isTrue);
      expect(
        hubBotConnectedLlmProviders(cfg, forSlot: 'primary').map((s) => s.id),
        <String>['vendor-sub', 'openai'],
      );
      expect(
        hubBotConnectedLlmProviders(cfg, forSlot: 'fallback').map((s) => s.id),
        <String>['openai'],
      );
    });

    test('legacy hubs without connection reports fall back to local heuristics', () {
      // Every advertised entry leaves `connectionReported == false`, exactly
      // like an older hub.
      final legacy = config(<Map<String, dynamic>>[
        _providerEntry('openai', 'OpenAI'),
        _providerEntry('anthropic', 'Anthropic'),
        _providerEntry('chatgpt-sub', 'ChatGPT 구독', authType: 'subscription'),
      ], provider: 'anthropic');
      expect(
        legacy.providers.every((spec) => !spec.connectionReported),
        isTrue,
      );
      final legacyPrimary = hubBotConnectedLlmProviders(
        legacy,
        forSlot: 'primary',
      );
      // Nothing is hidden: the active provider, API providers and the CLI
      // subscription (its own login makes it usable) are all offered.
      expect(
        legacyPrimary.map((spec) => spec.id),
        containsAll(<String>['openai', 'anthropic', 'chatgpt-sub']),
      );
      // Strict slots still drop the CLI-only subscription.
      expect(
        hubBotConnectedLlmProviders(
          legacy,
          forSlot: 'frontier',
        ).map((spec) => spec.id),
        isNot(contains('chatgpt-sub')),
      );

      // A hub with NO catalog at all uses the built-in catalog, never an
      // empty dropdown.
      final empty = HubBotConfig.fromJson(_configPayload());
      final fallbackCatalog = hubBotConnectedLlmProviders(
        empty,
        forSlot: 'primary',
      );
      expect(fallbackCatalog, isNotEmpty);
      expect(
        fallbackCatalog.map((spec) => spec.id),
        containsAll(<String>['openai', 'anthropic', 'gemini']),
      );
    });

    test('legacy CLI subscriptions honour reported CLI logins', () {
      final cfg = HubBotConfig.fromJson(<String, dynamic>{
        ..._configPayload(providers: <Map<String, dynamic>>[
          _providerEntry('claude-sub', 'Claude 구독', authType: 'subscription'),
          _providerEntry('grok-sub', 'Grok 구독', authType: 'subscription'),
        ]),
        'cli_status': <Map<String, dynamic>>[
          {'id': 'claude', 'installed': true, 'authenticated': true},
          {'id': 'grok', 'installed': true, 'authenticated': false},
        ],
      });
      final ids = hubBotConnectedLlmProviders(
        cfg,
        forSlot: 'primary',
      ).map((spec) => spec.id);
      expect(ids, contains('claude-sub'));
      expect(ids, isNot(contains('grok-sub')));
    });

    test('google maps to gemini for display and filtering only', () {
      expect(hubBotProviderDisplayKey('google'), 'gemini');
      expect(hubBotProviderDisplayKey('openai'), 'openai');
      // The wire id is untouched: only `oauth-direct` is rewritten.
      expect(hubBotWireProviderId('google'), 'google');
      expect(hubBotWireProviderId('oauth-direct'), 'oauth-bearer');
      expect(hubBotWireProviderId('oauth-bearer'), 'oauth-bearer');

      final cfg = config(<Map<String, dynamic>>[
        _providerEntry('google', 'Google Gemini', connected: true, connectionStatus: 'connected'),
        _providerEntry('gemini', 'Gemini (duplicate key)', connected: true, connectionStatus: 'connected'),
      ]);
      final specs = hubBotConnectedLlmProviders(cfg, forSlot: 'primary');
      // Both entries collapse onto one `gemini` display key (no duplicates).
      expect(specs, hasLength(1));
      expect(hubBotProviderDisplayKey(specs.single.id), 'gemini');
      expect(hubBotProviderDisplayKey(specs.single.id), isNot('google'));
    });

    test('stored or unknown provider ids are preserved verbatim', () {
      final cfg = config(<Map<String, dynamic>>[
        _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
      ], provider: 'acme-private-llm');

      final specs = hubBotConnectedLlmProviders(
        cfg,
        forSlot: 'primary',
        includeProviderId: 'acme-private-llm',
      );
      expect(specs.map((spec) => spec.id), contains('acme-private-llm'));
      // Air-gapped deployment: the stored id is kept even inside strict slots
      // so an existing configuration never disappears from the UI.
      expect(
        hubBotConnectedLlmProviders(
          cfg,
          forSlot: 'frontier',
          includeProviderId: 'acme-private-llm',
        ).map((spec) => spec.id),
        contains('acme-private-llm'),
      );
      // Non-LLM ids are never injected back into a slot dropdown.
      expect(
        hubBotConnectedLlmProviders(
          cfg,
          forSlot: 'primary',
          includeProviderId: 'web-search',
        ).map((spec) => spec.id),
        isNot(contains('web-search')),
      );
    });
  });

  group('models save intent (Guardrail 8)', () {
    testWidgets("'models' omits all vault fields and provider-tab inputs", (
      tester,
    ) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'openai',
          baseUrl: 'https://api.openai.com/v1',
          providers: <Map<String, dynamic>>[
            _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
            _providerEntry('anthropic', 'Anthropic', connected: true, connectionStatus: 'connected'),
            _providerEntry('gemini', 'Gemini', connected: true, connectionStatus: 'connected'),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      expect(find.byKey(const ValueKey('hubbot-primary-card')), findsOneWidget);

      // Switch the frontier slot to a freshly picked provider; the base URL
      // field appears but stays untouched (Guardrail 2).
      final frontierDropdown = find.byKey(
        const ValueKey('hubbot-frontier-provider-dropdown'),
      );
      await tester.ensureVisible(frontierDropdown);
      await tester.pump();
      await tester.tap(frontierDropdown);
      await tester.pumpAndSettle();
      await tester.tap(
        find
            .descendant(
              of: find.byType(DropdownMenuItem<String>),
              matching: find.text('Anthropic'),
            )
            .last,
      );
      await tester.pumpAndSettle();

      await _switchToManualModelField(
        tester,
        slot: 'frontier',
        fieldKey: 'hubbot-frontier-model-field',
      );
      final frontierModel = find.byKey(
        const ValueKey('hubbot-frontier-model-field'),
      );
      await tester.ensureVisible(frontierModel);
      await tester.enterText(frontierModel, 'claude-sonnet-4-5');
      await tester.pump();
      await _tapVisible(
        tester,
        const ValueKey('hubbot-frontier-reasoning-chip-medium'),
      );

      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));

      expect(fake.configPuts, hasLength(1));
      var body = fake.configPuts.single;
      // Primary provider/model were not edited, so they are omitted and the
      // hub keeps its stored primary untouched.
      expect(body.containsKey('provider'), isFalse);
      expect(body.containsKey('model'), isFalse);
      expect(body['frontier_provider'], 'anthropic');
      expect(body['frontier_model'], 'claude-sonnet-4-5');
      expect(body['frontier_reasoning_effort'], 'medium');
      // Untouched endpoint: the key is omitted so the hub keeps what it has.
      expect(body.containsKey('frontier_base_url'), isFalse);
      // Guardrail 8: the primary vault never rides along.
      for (final key in <String>[
        'base_url',
        'api_key',
        'auth_type',
        'mode',
        'decision_mode',
        'decision_provider',
        'decision_model',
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

      // The frontier slot never renders credential inputs; the provider tab
      // helper is shown instead.
      expect(
        find.byKey(const ValueKey('hubbot-frontier-base-url-field')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-frontier-api-key-field')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-frontier-vault-helper')),
        findsOneWidget,
      );
      for (final key in <String>[
        'frontier_base_url',
        'frontier_api_key',
        'clear_frontier_api_key',
        'fallback_base_url',
        'fallback_api_key',
        'clear_fallback_api_key',
      ]) {
        expect(body.containsKey(key), isFalse, reason: 'models save sent $key');
      }
      expect(tester.takeException(), isNull);
    });
  });

  group('primary model dirty isolation (Gate 3 P1)', () {
    testWidgets('a providers-tab primary save survives a models-tab fallback '
        'save without sending the old primary', (tester) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'openai',
          model: 'gpt-5.2',
          providers: <Map<String, dynamic>>[
            _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
            _providerEntry('anthropic', 'Anthropic', connected: true, connectionStatus: 'connected'),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);

      // Unsaved fallback edit in the Models tab (does not touch primary).
      await _tapVisible(tester, const ValueKey('hubbot-fallback-add-opencode'));
      expect(find.byKey(const ValueKey('hubbot-fallback-row-0')), findsOneWidget);

      // Providers tab: save Anthropic as the primary.
      await _openProviderDetail(tester, 'anthropic');
      expect(find.byKey(const ValueKey('hubbot-provider-detail')), findsOneWidget);
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
      expect(fake.configPuts, hasLength(1));
      expect(fake.configPuts.single['provider'], 'anthropic');

      // Back in Models: primary refreshed from server, fallback draft kept.
      await _openTab(tester, 'models');
      expect(
        _dropdownInitialValue(tester, 'hubbot-api-provider-dropdown'),
        'anthropic',
      );
      expect(find.byKey(const ValueKey('hubbot-fallback-row-0')), findsOneWidget);

      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
      expect(fake.configPuts, hasLength(2));
      final body = fake.configPuts.last;
      expect(body.containsKey('provider'), isFalse);
      expect(body.containsKey('model'), isFalse);
      expect(body['provider'], isNot('openai'));
      expect(fake.configPayload['provider'], 'anthropic');
      expect(tester.takeException(), isNull);
    });

    testWidgets('an unconfigured hub omits provider when only fallback is '
        'edited in the Models tab', (tester) async {
      final fake = _FakeHub(
        configPayload: <String, dynamic>{
          ..._configPayload(provider: '', authType: 'none', model: ''),
          'configured': false,
          'mode': 'builtin_stage1',
        },
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      await _tapVisible(tester, const ValueKey('hubbot-fallback-add-opencode'));
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));

      expect(fake.configPuts, hasLength(1));
      final body = fake.configPuts.single;
      expect(body.containsKey('provider'), isFalse);
      expect(body.containsKey('model'), isFalse);
      expect(body['fallback_models'], isNotEmpty);
      expect(tester.takeException(), isNull);
    });
  });

  group('provider detail base URL prefill (Gate 3 P2-c)', () {
    testWidgets('active primary prefills the live config baseUrl before the '
        'catalog default', (tester) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'openai',
          model: 'gpt-5.2',
          baseUrl: 'https://custom.openai.example.test/v1',
          providers: <Map<String, dynamic>>[
            <String, dynamic>{
              ..._providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
              'default_base_url': 'https://api.openai.com/v1',
              'default_model': 'gpt-5.2',
            },
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      await _openProviderDetail(tester, 'openai');
      expect(
        _fieldText(tester, 'hubbot-base-url-field'),
        'https://custom.openai.example.test/v1',
      );
      expect(tester.takeException(), isNull);
    });
  });

  group('Opencode free defaults context isolation (Gate 3 P2-b)', () {
    testWidgets('detail view applies to the visible draft, not the hidden '
        'models tab controller', (tester) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'openai',
          model: 'gpt-5.2',
          providers: <Map<String, dynamic>>[
            _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
            _providerEntry('opencode', 'OpenCode Zen (무료)', connected: true, connectionStatus: 'connected'),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      await _openProviderDetail(tester, 'opencode');
      expect(
        find.byKey(const ValueKey('hubbot-opencode-guide-card')),
        findsOneWidget,
      );
      await _tapVisible(tester, const ValueKey('hubbot-opencode-apply-btn'));
      await _switchToManualModelField(
        tester,
        slot: 'primary',
        fieldKey: 'hubbot-model-field',
      );
      expect(
        _fieldText(tester, 'hubbot-model-field'),
        'deepseek-v4.1-flash-free',
      );

      await _openTab(tester, 'models');
      await _switchToManualModelField(
        tester,
        slot: 'primary',
        fieldKey: 'hubbot-model-field',
      );
      expect(_fieldText(tester, 'hubbot-model-field'), 'gpt-5.2');
      expect(
        _dropdownInitialValue(tester, 'hubbot-api-provider-dropdown'),
        'openai',
      );
      expect(tester.takeException(), isNull);
    });
  });

  group('header close button in provider detail (Gate 3 P2-a)', () {
    testWidgets('header close X closes the sheet instead of returning to the '
        'providers list', (tester) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'openai',
          model: 'gpt-5.2',
          providers: <Map<String, dynamic>>[
            _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(
        MaterialApp(
          theme: buildLightTheme(),
          home: Scaffold(
            body: Builder(
              builder: (context) => Center(
                child: ElevatedButton(
                  key: const ValueKey('open-sheet'),
                  onPressed: () => showModalBottomSheet<void>(
                    context: context,
                    isScrollControlled: true,
                    builder: (_) => HubBotSettingsSheet(controller: controller),
                  ),
                  child: const Text('open'),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.byKey(const ValueKey('open-sheet')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));

      await _openTab(tester, 'providers');
      await _tapVisible(tester, const ValueKey('hubbot-provider-row-openai'));
      expect(find.byKey(const ValueKey('hubbot-provider-detail')), findsOneWidget);

      await _tapVisible(tester, const ValueKey('hubbot-settings-close-btn'));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('hubbot-settings-sheet')), findsNothing);
      expect(find.byKey(const ValueKey('open-sheet')), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  });

  group('per-tab dirty isolation (Guardrail 9)', () {
    testWidgets('saving one tab preserves unsaved edits in the other tab', (
      tester,
    ) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'openai',
          providers: <Map<String, dynamic>>[
            _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);

      // Unsaved edit in the 모델 설정 scope.
      await _switchToManualModelField(
        tester,
        slot: 'primary',
        fieldKey: 'hubbot-model-field',
      );
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-model-field')),
        'gpt-unsaved-models',
      );
      await tester.pump();

      // Unsaved edit in the 운영 동작 scope.
      await _openTab(tester, 'ops');
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-system-prompt-field')),
        'ops-unsaved-one',
      );
      await tester.pump();

      // Save ONLY ops: the models draft must survive the config refresh.
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
      expect(fake.configPuts, hasLength(1));
      expect(fake.configPuts.single['system_prompt_extra'], 'ops-unsaved-one');
      expect(fake.configPuts.single.containsKey('provider'), isFalse);

      await _openTab(tester, 'models');
      await _switchToManualModelField(
        tester,
        slot: 'primary',
        fieldKey: 'hubbot-model-field',
      );
      expect(
        _fieldText(tester, 'hubbot-model-field'),
        'gpt-unsaved-models',
        reason: 'saving ops must not clobber the unsaved models draft',
      );

      // Now the other direction: an unsaved ops edit survives a models save.
      await _openTab(tester, 'ops');
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-system-prompt-field')),
        'ops-unsaved-two',
      );
      await tester.pump();
      await _openTab(tester, 'models');
      await _switchToManualModelField(
        tester,
        slot: 'primary',
        fieldKey: 'hubbot-model-field',
      );
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-model-field')),
        'gpt-second-save',
      );
      await tester.pump();
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));

      expect(fake.configPuts, hasLength(2));
      expect(fake.configPuts.last['model'], 'gpt-second-save');

      await _openTab(tester, 'ops');
      expect(
        _fieldText(tester, 'hubbot-system-prompt-field'),
        'ops-unsaved-two',
        reason: 'saving models must not clobber the unsaved ops draft',
      );
      expect(tester.takeException(), isNull);
    });

    testWidgets('a provider detail save preserves the unsaved models draft', (
      tester,
    ) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'openai',
          providers: <Map<String, dynamic>>[
            _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      await _switchToManualModelField(
        tester,
        slot: 'primary',
        fieldKey: 'hubbot-model-field',
      );
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-model-field')),
        'models-draft-keep',
      );
      await tester.pump();

      await _openProviderDetail(tester, 'openai');
      expect(
        find.byKey(const ValueKey('hubbot-provider-detail')),
        findsOneWidget,
      );
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));

      expect(fake.configPuts, hasLength(1));
      expect(fake.configPuts.single['provider'], 'openai');

      await _openTab(tester, 'models');
      await _switchToManualModelField(
        tester,
        slot: 'primary',
        fieldKey: 'hubbot-model-field',
      );
      expect(
        _fieldText(tester, 'hubbot-model-field'),
        'models-draft-keep',
        reason: 'a provider detail save must not clobber the models draft',
      );
      expect(tester.takeException(), isNull);
    });
  });

  group('load guard (Guardrail 3)', () {
    testWidgets('save stays blocked until the initial config load succeeds', (
      tester,
    ) async {
      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      // Hold the very first config GET so the sheet renders in the
      // "not loaded yet" state.
      final gate = Completer<void>();
      fake.configGate = gate;

      await _pumpSheet(tester, controller);
      expect(_saveEnabled(tester), isFalse);
      await tester.tap(
        find.byKey(const ValueKey('hubbot-save-btn')),
        warnIfMissed: false,
      );
      await tester.pump();
      expect(fake.configPuts, isEmpty);

      gate.complete();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(_saveEnabled(tester), isTrue);

      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
      expect(fake.configPuts, hasLength(1));
      expect(tester.takeException(), isNull);
    });

    for (final known in <bool>[true, false]) {
      testWidgets(
        known
            ? 'working without asking is off until chosen'
            : 'working without asking is absent on an older hub',
        (tester) async {
          const key = ValueKey('hubbot-works-alone-switch');
          final fake = _FakeHub(
            configPayload: <String, dynamic>{
              ..._configPayload(),
              if (known) 'action_autonomy': 'ask_each',
            },
          );
          final controller = await _createController(fake);
          addTearDown(() async {
            controller.dispose();
            await fake.dispose();
          });
          await _pumpSheet(tester, controller);
          await _openTab(tester, 'ops');
          if (known) {
            expect(tester.widget<SwitchListTile>(find.byKey(key)).value, isFalse);
            await _tapVisible(tester, key);
          } else {
            expect(find.byKey(key), findsNothing);
            await _tapVisible(tester, const ValueKey('hubbot-auto-welcome-switch'));
          }
          await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
          expect(
            fake.configPuts.single['action_autonomy'],
            known ? 'operator' : isNull,
          );
          expect(tester.takeException(), isNull);
        },
      );
    }

    for (final known in <bool>[true, false]) {
      testWidgets(
        known
            ? 'deploying without asking is off until chosen'
            : 'deploying without asking is absent on an older hub',
        (tester) async {
          const key = ValueKey('hubbot-deploys-alone-switch');
          final fake = _FakeHub(
            configPayload: <String, dynamic>{
              ..._configPayload(),
              if (known) 'deploy_autonomy': 'ask',
            },
          );
          final controller = await _createController(fake);
          addTearDown(() async {
            controller.dispose();
            await fake.dispose();
          });
          await _pumpSheet(tester, controller);
          await _openTab(tester, 'ops');
          if (known) {
            expect(tester.widget<SwitchListTile>(find.byKey(key)).value, isFalse);
            await _tapVisible(tester, key);
          } else {
            expect(find.byKey(key), findsNothing);
            await _tapVisible(tester, const ValueKey('hubbot-auto-welcome-switch'));
          }
          await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
          expect(
            fake.configPuts.single['deploy_autonomy'],
            known ? 'verified' : isNull,
          );
          expect(tester.takeException(), isNull);
        },
      );
    }

    testWidgets('accepted rules are listed, switched off and deleted', (
      tester,
    ) async {
      final fake = _FakeHub()
        ..askRules = [
          {
            'id': 3,
            'tool': 'send_message_to_bot',
            'kind': '봇에게 메시지 보내기',
            'words': '수정 요청을 알파에게 보내기',
            'bots': [
              {'id': 'b1', 'name': '알파'},
            ],
            'enabled': true,
            'used_count': 2,
          },
        ];
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });
      await _pumpSheet(tester, controller);
      await _openTab(tester, 'ops');
      await tester.pumpAndSettle();
      expect(find.text('수정 요청을 알파에게 보내기'), findsOneWidget);
      expect(find.text('봇에게 메시지 보내기 · 알파 · 2번 묻지 않고 함'), findsOneWidget);

      const key = ValueKey('hubbot-ask-rule-3-switch');
      await _tapVisible(tester, key);
      await tester.pumpAndSettle();
      expect(fake.askRules!.single['enabled'], isFalse);
      expect(tester.widget<SwitchListTile>(find.byKey(key)).value, isFalse);
      // It applies at once and leaves the form alone.
      expect(fake.configPuts, isEmpty);

      await _tapVisible(tester, const ValueKey('hubbot-ask-rule-3-delete'));
      await tester.pumpAndSettle();
      expect(fake.askRules, isEmpty);
      expect(find.byKey(key), findsNothing);
      expect(tester.takeException(), isNull);
    });

    testWidgets('an older hub shows no list of rules', (tester) async {
      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });
      await _pumpSheet(tester, controller);
      await _openTab(tester, 'ops');
      expect(find.byKey(const ValueKey('hubbot-ask-rules')), findsNothing);
    });

    testWidgets('a failed initial load keeps saving disabled', (tester) async {
      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      fake.failConfigGet = true;
      await _pumpSheet(tester, controller);
      expect(_saveEnabled(tester), isFalse);

      await _openTab(tester, 'ops');
      expect(_saveEnabled(tester), isFalse);
      await tester.tap(
        find.byKey(const ValueKey('hubbot-save-btn')),
        warnIfMissed: false,
      );
      await tester.pump();
      expect(fake.configPuts, isEmpty);

      // Reset is gated by the same guard.
      await _openTab(tester, 'ops');
      final reset = tester.widget<OutlinedButton>(
        find.byKey(const ValueKey('hubbot-reset-btn')),
      );
      expect(reset.onPressed, isNull);
      expect(tester.takeException(), isNull);
    });
  });

  group('stored provider preservation (Guardrail 4)', () {
    testWidgets('an unknown provider id survives load and save untouched', (
      tester,
    ) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'acme-private-llm',
          authType: 'api_key',
          model: 'acme-1',
          providers: <Map<String, dynamic>>[
            _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
            _providerEntry('anthropic', 'Anthropic', connected: true, connectionStatus: 'connected'),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);

      // The stored id stays selectable in the 모델 설정 dropdown.
      expect(
        _dropdownInitialValue(tester, 'hubbot-api-provider-dropdown'),
        'acme-private-llm',
      );
      expect(
        _dropdownValues(tester, 'hubbot-api-provider-dropdown'),
        contains('acme-private-llm'),
      );

      // The 제공자 list keeps a row for it instead of hiding the active brain.
      await _openTab(tester, 'providers');
      expect(
        find.byKey(const ValueKey('hubbot-provider-row-acme-private-llm')),
        findsOneWidget,
      );
      expect(find.text('저장된 제공자'), findsOneWidget);

      // Editing the primary model marks only the primary dirty; the stored
      // wire id still round-trips untouched.
      await _openTab(tester, 'models');
      await _switchToManualModelField(
        tester,
        slot: 'primary',
        fieldKey: 'hubbot-model-field',
      );
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-model-field')),
        'acme-2',
      );
      await tester.pump();
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
      expect(fake.configPuts, hasLength(1));
      expect(fake.configPuts.single['provider'], 'acme-private-llm');
      expect(fake.configPuts.single['model'], 'acme-2');
      expect(tester.takeException(), isNull);
    });

    testWidgets('a stored google provider keeps its wire id on save', (
      tester,
    ) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'google',
          model: 'gemini-2.5-flash',
          providers: <Map<String, dynamic>>[
            _providerEntry('google', 'Google Gemini', connected: true, connectionStatus: 'connected'),
            _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      expect(
        _dropdownInitialValue(tester, 'hubbot-api-provider-dropdown'),
        'google',
      );

      await _switchToManualModelField(
        tester,
        slot: 'primary',
        fieldKey: 'hubbot-model-field',
      );
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-model-field')),
        'gemini-2.5-flash-preview',
      );
      await tester.pump();
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
      expect(fake.configPuts, hasLength(1));
      // Display/filter key is `gemini`; the stored wire id is never rewritten.
      expect(fake.configPuts.single['provider'], 'google');
      expect(fake.configPuts.single['model'], 'gemini-2.5-flash-preview');
      expect(tester.takeException(), isNull);
    });
  });

  group('제공자 tab: sections, search, drill-down, PopScope', () {
    testWidgets('five sections, search filter and one-step drill-down', (
      tester,
    ) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'openai',
          decisionMode: 'shadow',
          providers: <Map<String, dynamic>>[
            _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
            _providerEntry('anthropic', 'Anthropic', connected: false),
            _providerEntry('chatgpt-sub', 'ChatGPT 구독', authType: 'subscription'),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      await _openTab(tester, 'providers');

      expect(find.byKey(const ValueKey('hubbot-providers-tab')), findsOneWidget);
      expect(
        find.byKey(const ValueKey('hubbot-provider-search')),
        findsOneWidget,
      );
      // Guardrail 11: no footer actions on the master list.
      for (final key in <String>[
        'hubbot-save-btn',
        'hubbot-test-btn',
        'hubbot-reset-btn',
      ]) {
        expect(find.byKey(ValueKey(key)), findsNothing, reason: key);
      }

      // The five web-parity sections, in order.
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
          reason: section,
        );
      }
      final labels = tester
          .widgetList<Text>(
            find.descendant(
              of: find.byKey(const ValueKey('hubbot-providers-tab')),
              matching: find.byType(Text),
            ),
          )
          .map((text) => text.data)
          .whereType<String>()
          .toList();
      expect(labels, contains('연결됨'));
      expect(labels, contains('구독 인증'));
      expect(labels, contains('API 제공자'));
      expect(labels, contains('웹 검색'));
      expect(labels, contains('빠른 판단(디시전) 모델'));

      // Search narrows to matching rows only.
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-provider-search')),
        'anthropic',
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(
        find.byKey(const ValueKey('hubbot-provider-row-anthropic')),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('hubbot-provider-row-openai')), findsNothing);
      expect(
        find.byKey(const ValueKey('hubbot-provider-row-web-search')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-providers-section-connected')),
        findsNothing,
      );

      // An empty result keeps a clear empty state.
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-provider-search')),
        'no-such-provider-xyz',
      );
      await tester.pump();
      expect(
        find.byKey(const ValueKey('hubbot-providers-empty')),
        findsOneWidget,
      );

      await tester.enterText(
        find.byKey(const ValueKey('hubbot-provider-search')),
        '',
      );
      await tester.pump();

      // Drill down one step, then system back returns to the list.
      await _tapVisible(tester, const ValueKey('hubbot-provider-row-anthropic'));
      expect(
        find.byKey(const ValueKey('hubbot-provider-detail')),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('hubbot-provider-back')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-api-key-field')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-save-btn')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-test-btn')), findsOneWidget);

      await tester.binding.handlePopRoute();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(find.byKey(const ValueKey('hubbot-provider-detail')), findsNothing);
      expect(find.byKey(const ValueKey('hubbot-providers-tab')), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets('웹 검색 and 디시전 detail saves never send provider', (
      tester,
    ) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'openai',
          decisionMode: 'shadow',
          providers: <Map<String, dynamic>>[
            _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);

      // 웹 검색: provider selection + keys only, never a `provider` key.
      await _openProviderDetail(tester, 'web-search');
      expect(
        find.byKey(const ValueKey('hubbot-web-search-card')),
        findsOneWidget,
      );
      await _tapVisible(
        tester,
        const ValueKey('hubbot-web-search-provider-chip-tavily'),
      );
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));

      expect(fake.configPuts, hasLength(1));
      var body = fake.configPuts.single;
      expect(body.containsKey('provider'), isFalse);
      expect(body['web_search_provider'], 'tavily');
      expect(body.containsKey('api_key'), isFalse);

      // System back returns to the master list.
      await tester.binding.handlePopRoute();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(find.byKey(const ValueKey('hubbot-providers-tab')), findsOneWidget);

      // 디시전: decision_* only, never a `provider` key.
      await _tapVisible(tester, const ValueKey('hubbot-provider-row-decision'));
      expect(find.byKey(const ValueKey('hubbot-decision-card')), findsOneWidget);
      await _tapVisible(tester, const ValueKey('hubbot-decision-mode-on'));
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));

      expect(fake.configPuts, hasLength(2));
      body = fake.configPuts.last;
      expect(body.containsKey('provider'), isFalse);
      expect(body['decision_mode'], 'on');
      expect(body['decision_enabled'], isTrue);
      expect(body['decision_provider'], 'jev-openrouter');
      expect(body['decision_confidence_threshold'], isA<num>());

      await tester.binding.handlePopRoute();
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(find.byKey(const ValueKey('hubbot-provider-detail')), findsNothing);
      expect(tester.takeException(), isNull);
    });
  });

  group('OpenBot 2-step provider credential flow', () {
    testWidgets('disconnected hides model -> saves key via credential API -> '
        'fetches models -> picker + apply/delete', (tester) async {
      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'chatgpt-sub',
          authType: 'subscription',
          model: 'gpt-5.2',
          providers: <Map<String, dynamic>>[
            _providerEntry(
              'chatgpt-sub',
              'ChatGPT 구독',
              authType: 'subscription',
              connected: true,
              connectionStatus: 'connected',
            ),
            _providerEntry('openai', 'OpenAI', connected: false),
            _providerEntry('anthropic', 'Anthropic', connected: false),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      await _openProviderDetail(tester, 'openai');

      // Step 1: disconnected provider hides the model picker.
      expect(find.byKey(const ValueKey('hubbot-api-key-field')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-base-url-field')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-model-field')), findsNothing);
      expect(find.text('키 저장 · 모델 불러오기'), findsOneWidget);

      await tester.enterText(
        find.byKey(const ValueKey('hubbot-api-key-field')),
        'sk-live-step1',
      );
      await _tapVisible(tester, const ValueKey('hubbot-provider-save-key-btn'));
      await tester.pump(const Duration(milliseconds: 80));
      await tester.pump(const Duration(milliseconds: 80));

      expect(fake.credentialPuts, hasLength(1));
      expect(fake.credentialPuts.single['provider'], 'openai');
      expect(fake.credentialPuts.single['api_key'], 'sk-live-step1');
      final modelReqs = fake.requests.where(
        (r) => r.method == 'GET' && r.url.path.endsWith('/hubbot/models'),
      ).toList();
      expect(modelReqs, isNotEmpty);
      expect(modelReqs.last.url.queryParameters['provider'], 'openai');
      expect(modelReqs.last.url.queryParameters['slot'], 'primary');

      // Step 2: models loaded -> single-control dropdown ONLY (no duplicate
      // TextField), with apply/delete.
      expect(find.byKey(const ValueKey('hubbot-model-field')), findsNothing);
      expect(
        find.byKey(const ValueKey('hubbot-model-picker-dropdown-primary')),
        findsOneWidget,
      );
      expect(find.textContaining('제공자 목록 2개'), findsOneWidget);
      expect(find.text('기본 모델로 적용'), findsOneWidget);
      expect(find.text('저장된 키 삭제'), findsOneWidget);
      expect(
        find.byTooltip('모델 목록 새로고침'),
        findsWidgets,
      );

      final picker = find.byKey(
        const ValueKey('hubbot-model-picker-dropdown-primary'),
      );
      await tester.ensureVisible(picker);
      await tester.pump();
      await tester.tap(picker);
      await tester.pumpAndSettle();
      await tester.tap(find.text('GPT-5.2 Live').last);
      await tester.pumpAndSettle();

      // 직접 입력 swaps to ONLY the TextField while preserving the pick.
      await _switchToManualModelField(
        tester,
        slot: 'primary',
        fieldKey: 'hubbot-model-field',
      );
      expect(_fieldText(tester, 'hubbot-model-field'), 'gpt-5.2-live');
      expect(
        find.byKey(const ValueKey('hubbot-model-picker-dropdown-primary')),
        findsNothing,
      );

      // 목록에서 선택 swaps back to ONLY the dropdown.
      await _tapVisible(
        tester,
        const ValueKey('hubbot-model-picker-toggle-primary'),
      );
      expect(find.byKey(const ValueKey('hubbot-model-field')), findsNothing);
      final dropdown = find.byKey(
        const ValueKey('hubbot-model-picker-dropdown-primary'),
      );
      expect(dropdown, findsOneWidget);
      expect(
        tester.widget<DropdownButtonFormField<String>>(dropdown).initialValue,
        'gpt-5.2-live',
      );

      await _tapVisible(
        tester,
        const ValueKey('hubbot-provider-delete-key-btn'),
      );
      await tester.pump(const Duration(milliseconds: 80));
      expect(fake.credentialDeletes, <String>['openai']);
      expect(find.byKey(const ValueKey('hubbot-model-field')), findsNothing);
      expect(
        find.byKey(const ValueKey('hubbot-provider-save-key-btn')),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
    });

    testWidgets('disconnected API provider never inherits the primary key '
        'hint and stays on step 1', (tester) async {
      final fake = _FakeHub(
        configPayload: <String, dynamic>{
          ..._configPayload(
            provider: 'openai',
            model: 'gpt-5.2',
            providers: <Map<String, dynamic>>[
              _providerEntry(
                'openai',
                'OpenAI',
                connected: true,
                connectionStatus: 'connected',
                connectionHint: 'sk-••••1234',
              ),
              _providerEntry(
                'anthropic',
                'Anthropic',
                connected: false,
                connectionStatus: 'disconnected',
              ),
            ],
          ),
          'api_key_set': true,
          'api_key_hint': 'sk-••••1234',
        },
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      await _openProviderDetail(tester, 'anthropic');

      // The primary OpenAI key hint must not leak into Anthropic's panel.
      expect(find.textContaining('sk-••••1234'), findsNothing);
      expect(find.textContaining('1234'), findsNothing);

      // Step 1 UI is shown: key field + save-key button, no model picker or
      // delete-key action.
      expect(find.byKey(const ValueKey('hubbot-api-key-field')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-base-url-field')), findsOneWidget);
      expect(
        find.byKey(const ValueKey('hubbot-provider-save-key-btn')),
        findsOneWidget,
      );
      expect(find.text('키 저장 · 모델 불러오기'), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-model-field')), findsNothing);
      expect(
        find.byKey(const ValueKey('hubbot-provider-delete-key-btn')),
        findsNothing,
      );
      expect(tester.takeException(), isNull);
    });
  });

  group('credential mode save contract', () {
    testWidgets('unrelated models save preserves server modes, provider '
        'switch sends inherit, new backup entry inherits', (tester) async {
      final fake = _FakeHub(
        configPayload: <String, dynamic>{
          ..._configPayload(
            provider: 'openai',
            providers: <Map<String, dynamic>>[
              _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
              _providerEntry('anthropic', 'Anthropic', connected: true, connectionStatus: 'connected'),
              _providerEntry('opencode', 'OpenCode Zen (무료)', connected: true, connectionStatus: 'connected'),
            ],
          ),
          'frontier_provider': 'openai',
          'frontier_model': 'gpt-5.2-pro',
          'frontier_reasoning_effort': 'high',
          'frontier_credential_mode': 'none',
          'fallback_provider': 'opencode',
          'fallback_model': 'deepseek-v4.1-flash-free',
          'fallback_credential_mode': 'none',
          'fallback_models': <Map<String, dynamic>>[
            {
              'provider': 'opencode',
              'model': 'deepseek-v4.1-flash-free',
              'credential_mode': 'none',
            },
          ],
        },
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));

      expect(fake.configPuts, hasLength(1));
      var body = fake.configPuts.single;
      expect(body['frontier_credential_mode'], 'none');
      expect(body['fallback_credential_mode'], 'none');
      expect(body['fallback_models'], <Map<String, dynamic>>[
        {
          'provider': 'opencode',
          'model': 'deepseek-v4.1-flash-free',
          'credential_mode': 'none',
        },
      ]);
      for (final key in <String>[
        'frontier_base_url',
        'frontier_api_key',
        'clear_frontier_api_key',
        'fallback_base_url',
        'fallback_api_key',
        'clear_fallback_api_key',
      ]) {
        expect(body.containsKey(key), isFalse, reason: key);
      }

      // Switching the frontier provider sends inherit.
      final frontierDropdown = find.byKey(
        const ValueKey('hubbot-frontier-provider-dropdown'),
      );
      await tester.ensureVisible(frontierDropdown);
      await tester.pump();
      await tester.tap(frontierDropdown);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Anthropic').last);
      await tester.pumpAndSettle();
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
      body = fake.configPuts.last;
      expect(body['frontier_provider'], 'anthropic');
      expect(body['frontier_credential_mode'], 'inherit');
      expect(body.containsKey('frontier_base_url'), isFalse);
      expect(body.containsKey('frontier_api_key'), isFalse);

      // A new backup entry inherits while the existing entry keeps its mode.
      await _tapVisible(tester, const ValueKey('hubbot-fallback-add-btn'));
      await _tapVisible(tester, const ValueKey('hubbot-fallback-chip-anthropic'));
      await _tapVisible(tester, const ValueKey('hubbot-fallback-editor-apply'));
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
      body = fake.configPuts.last;
      expect(body['fallback_credential_mode'], 'none');
      expect(body['fallback_models'], <Map<String, dynamic>>[
        {
          'provider': 'opencode',
          'model': 'deepseek-v4.1-flash-free',
          'credential_mode': 'none',
        },
        {
          'provider': 'anthropic',
          'model': 'claude-sonnet-4-5',
          'credential_mode': 'inherit',
        },
      ]);
      expect(tester.takeException(), isNull);
    });

    testWidgets('vault-mapped decision provider hides inputs, preserves mode '
        'on unrelated save and sends inherit on provider switch',
        (tester) async {
      final fake = _FakeHub(
        configPayload: <String, dynamic>{
          ..._configPayload(
            provider: 'openai',
            decisionMode: 'on',
            providers: <Map<String, dynamic>>[
              _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
              _providerEntry('anthropic', 'Anthropic', connected: true, connectionStatus: 'connected'),
            ],
          ),
          'decision_provider': 'openai-nano',
          'decision_model': 'gpt-5-nano',
          'decision_base_url': 'https://api.openai.com/v1',
          'decision_credential_mode': 'none',
        },
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      await _openProviderDetail(tester, 'decision');

      // Models loaded -> single-control dropdown ONLY (no TextField).
      expect(
        find.byKey(const ValueKey('hubbot-decision-model-field')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-model-picker-dropdown-decision')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-decision-base-url-field')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-decision-api-key-field')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-decision-vault-helper')),
        findsOneWidget,
      );

      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
      expect(fake.configPuts, hasLength(1));
      var body = fake.configPuts.single;
      expect(body['decision_provider'], 'openai-nano');
      expect(body['decision_credential_mode'], 'none');
      expect(body.containsKey('decision_base_url'), isFalse);
      expect(body.containsKey('decision_api_key'), isFalse);
      expect(body.containsKey('clear_decision_api_key'), isFalse);

      final dropdown = find.byKey(
        const ValueKey('hubbot-decision-provider-dropdown'),
      );
      await tester.ensureVisible(dropdown);
      await tester.pump();
      await tester.tap(dropdown);
      await tester.pumpAndSettle();
      await tester.tap(find.text('Anthropic Haiku').last);
      await tester.pumpAndSettle();
      await _tapVisible(tester, const ValueKey('hubbot-save-btn'));
      body = fake.configPuts.last;
      expect(body['decision_provider'], 'anthropic-haiku');
      expect(body['decision_credential_mode'], 'inherit');
      expect(body.containsKey('decision_base_url'), isFalse);
      expect(body.containsKey('decision_api_key'), isFalse);
      expect(tester.takeException(), isNull);
    });
  });

  group('360x640 zero overflow', () {
    testWidgets('all three tabs stay overflow-free at 360x640 @ 1.3x in dark '
        'and light', (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final fake = _FakeHub(
        configPayload: _configPayload(
          provider: 'openai',
          baseUrl: 'https://api.openai.com/v1',
          decisionMode: 'on',
          providers: <Map<String, dynamic>>[
            _providerEntry('openai', 'OpenAI', connected: true, connectionStatus: 'connected'),
            _providerEntry('anthropic', 'Anthropic', connected: false),
            _providerEntry('chatgpt-sub', 'ChatGPT 구독', authType: 'subscription'),
          ],
        ),
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      for (final dark in <bool>[false, true]) {
        await _pumpSheet(tester, controller, dark: dark);

        // 모델 설정.
        await _openTab(tester, 'models');
        for (final key in <String>[
          'hubbot-primary-card',
          'hubbot-frontier-card',
          'hubbot-fallback-card',
          'hubbot-reasoning-level-selector',
        ]) {
          await tester.ensureVisible(find.byKey(ValueKey(key)));
          await tester.pump();
          expect(tester.takeException(), isNull, reason: key);
        }
        expect(
          tester.getRect(find.byKey(const ValueKey('hubbot-primary-card'))).width,
          lessThanOrEqualTo(360.0),
        );

        // 제공자.
        await _openTab(tester, 'providers');
        for (final key in <String>[
          'hubbot-provider-search',
          'hubbot-providers-section-connected',
          'hubbot-providers-section-subscription',
          'hubbot-providers-section-api',
          'hubbot-providers-section-websearch',
          'hubbot-providers-section-decision',
        ]) {
          await tester.ensureVisible(find.byKey(ValueKey(key)));
          await tester.pump();
          expect(tester.takeException(), isNull, reason: key);
        }

        // Provider detail: Step 2 (connected) and Step 1 (disconnected) both
        // stay overflow-free at 360x640 @ 1.3x.
        await _openProviderDetail(tester, 'openai');
        for (final key in <String>[
          'hubbot-provider-detail',
          'hubbot-model-picker-dropdown-primary',
          'hubbot-model-picker-toggle-primary',
          'hubbot-provider-apply-btn',
          'hubbot-provider-delete-key-btn',
        ]) {
          await tester.ensureVisible(find.byKey(ValueKey(key)));
          await tester.pump();
          expect(tester.takeException(), isNull, reason: key);
        }
        await _switchToManualModelField(
          tester,
          slot: 'primary',
          fieldKey: 'hubbot-model-field',
        );
        await tester.ensureVisible(
          find.byKey(const ValueKey('hubbot-model-field')),
        );
        await tester.pump();
        expect(tester.takeException(), isNull, reason: 'hubbot-model-field');
        await _tapVisible(
          tester,
          const ValueKey('hubbot-model-picker-toggle-primary'),
        );
        await _tapVisible(tester, const ValueKey('hubbot-provider-back'));
        await _tapVisible(tester, const ValueKey('hubbot-provider-row-anthropic'));
        for (final key in <String>[
          'hubbot-provider-detail',
          'hubbot-api-key-field',
          'hubbot-base-url-field',
          'hubbot-provider-save-key-btn',
        ]) {
          await tester.ensureVisible(find.byKey(ValueKey(key)));
          await tester.pump();
          expect(tester.takeException(), isNull, reason: key);
        }
        await _tapVisible(tester, const ValueKey('hubbot-provider-back'));

        // 운영 동작.
        await _openTab(tester, 'ops');
        for (final key in <String>[
          'hubbot-open-ops-center-btn',
          'hubbot-confirm-before-action-switch',
          'hubbot-auto-welcome-switch',
          'hubbot-proactive-watchdog-switch',
          'hubbot-stall-threshold-field',
          'hubbot-user-timezone-field',
          'hubbot-system-prompt-field',
        ]) {
          await tester.ensureVisible(find.byKey(ValueKey(key)));
          await tester.pump();
          expect(tester.takeException(), isNull, reason: key);
        }

        // The decision drill-down too, since it carries the widest chips.
        await _openProviderDetail(tester, 'decision');
        for (final key in <String>[
          'hubbot-decision-mode-selector',
          'hubbot-decision-provider-dropdown',
          'hubbot-model-picker-dropdown-decision',
        ]) {
          await tester.ensureVisible(find.byKey(ValueKey(key)));
          await tester.pump();
          expect(tester.takeException(), isNull, reason: key);
        }
        await _switchToManualModelField(
          tester,
          slot: 'decision',
          fieldKey: 'hubbot-decision-model-field',
        );
        await tester.ensureVisible(
          find.byKey(const ValueKey('hubbot-decision-model-field')),
        );
        await tester.pump();
        expect(
          tester.takeException(),
          isNull,
          reason: 'hubbot-decision-model-field',
        );
        await _tapVisible(tester, const ValueKey('hubbot-provider-back'));
        expect(find.byKey(const ValueKey('hubbot-providers-tab')), findsOneWidget);
      }
    });
  });
}
