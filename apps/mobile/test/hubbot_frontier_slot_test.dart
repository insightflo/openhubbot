// HubBot optional frontier (심화) model slot tests (Track R3).
//
// Covers:
//  1. `HubBotConfig` frontier fields: defaults on older hubs, nested-envelope
//     and flat payloads, `copyWith`, and the `toFrontierUpdateJson` wire
//     shape (write-only key fields, `none` reset, effort normalization).
//  2. The 심화 모델 card sits between the 주 모델 and 백업 모델 cards, starts
//     as `비활성`, and picking a provider reveals model + reasoning controls
//     that save `frontier_provider` / `frontier_model` /
//     `frontier_reasoning_effort`.
//  3. A saved frontier key shows the masked hint + clear toggle, and
//     `사용 안 함` resets the slot.
//  4. 360x640 @ 1.3x light+dark zero-overflow rendering.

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

/// Config with a saved OpenAI frontier slot and a stored, masked key.
Map<String, dynamic> _savedFrontierPayload() => <String, dynamic>{
  ..._configPayload(),
  'decision_mode': 'on',
  'decision_enabled': true,
  'frontier_provider': 'openai',
  'frontier_model': 'gpt-5.2-pro',
  'frontier_base_url': '',
  'has_frontier_api_key': true,
  'frontier_api_key_hint': 'sk-…7c1d',
  'frontier_reasoning_effort': 'medium',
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
    name: 'Frontier Hub',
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

void _useSmallPhone(WidgetTester tester) {
  tester.view.physicalSize = const Size(360, 640);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
}

Future<void> _tapVisible(WidgetTester tester, Key key) async {
  final finder = find.byKey(key);
  await tester.ensureVisible(finder);
  await tester.pump();
  await tester.tap(finder);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
}

Future<void> _save(WidgetTester tester) =>
    _tapVisible(tester, const ValueKey('hubbot-save-btn'));

const _frontierDropdown = ValueKey('hubbot-frontier-provider-dropdown');

/// Opens the 심화 모델 dropdown and picks the menu item labelled [label],
/// scrolling the open menu by [scrollDelta] until it is hit-testable.
Future<void> _pickFrontier(
  WidgetTester tester,
  String label, {
  double scrollDelta = 48,
}) async {
  await tester.ensureVisible(find.byKey(_frontierDropdown));
  await tester.pump();
  await tester.tap(find.byKey(_frontierDropdown));
  await tester.pumpAndSettle();
  for (var attempt = 0; attempt < 24; attempt++) {
    final hit = find.text(label).hitTestable();
    if (hit.evaluate().isNotEmpty) {
      await tester.tap(hit.last);
      await tester.pumpAndSettle();
      return;
    }
    final popupScrollable = find.byType(Scrollable).last;
    await tester.drag(
      popupScrollable,
      Offset(0, -scrollDelta),
    );
    await tester.pumpAndSettle();
  }
  fail('Dropdown item $label was not found');
}

List<String?> _frontierValues(WidgetTester tester) {
  final button = tester.widget<DropdownButton<String>>(
    find.descendant(
      of: find.byKey(_frontierDropdown),
      matching: find.byType(DropdownButton<String>),
    ),
  );
  return [for (final item in button.items!) item.value];
}

String? _selectedFrontier(WidgetTester tester) => tester
    .widget<DropdownButtonFormField<String>>(find.byKey(_frontierDropdown))
    .initialValue;

String _badge(WidgetTester tester) => tester
    .widget<Text>(find.byKey(const ValueKey('hubbot-frontier-badge-text')))
    .data!;

bool _chipSelected(WidgetTester tester, String level) => tester
    .widget<ChoiceChip>(
      find.byKey(ValueKey('hubbot-frontier-reasoning-chip-$level')),
    )
    .selected;

void main() {
  group('HubBotConfig frontier slot', () {
    test('defaults when an older hub omits the frontier fields', () {
      final cfg = HubBotConfig.fromJson(_configPayload());
      expect(cfg.frontierProvider, 'none');
      expect(cfg.frontierModel, '');
      expect(cfg.frontierBaseUrl, '');
      expect(cfg.hasFrontierApiKey, isFalse);
      expect(cfg.frontierApiKeyHint, '');
      expect(cfg.frontierReasoningEffort, '');
      expect(cfg.isFrontierActive, isFalse);
      const empty = HubBotConfig.empty();
      expect(empty.frontierProvider, 'none');
      expect(empty.frontierReasoningEffort, '');
    });

    test('parses flat and nested-envelope frontier fields', () {
      final flat = HubBotConfig.fromJson(_savedFrontierPayload());
      final nested = HubBotConfig.fromJson(<String, dynamic>{
        'config': _savedFrontierPayload(),
      });
      for (final cfg in [flat, nested]) {
        expect(cfg.frontierProvider, 'openai');
        expect(cfg.frontierModel, 'gpt-5.2-pro');
        expect(cfg.frontierBaseUrl, '');
        expect(cfg.hasFrontierApiKey, isTrue);
        expect(cfg.frontierApiKeyHint, 'sk-…7c1d');
        expect(cfg.frontierReasoningEffort, 'medium');
        expect(cfg.isFrontierActive, isTrue);
      }
    });

    test('copyWith swaps frontier fields and copyWithDecision keeps them', () {
      final cfg = HubBotConfig.fromJson(_savedFrontierPayload());
      final next = cfg.copyWith(
        frontierProvider: 'anthropic',
        frontierModel: 'claude-opus-4-1',
        frontierBaseUrl: 'https://proxy.example.test/v1',
        hasFrontierApiKey: false,
        frontierApiKeyHint: '',
        frontierReasoningEffort: 'high',
      );
      expect(next.frontierProvider, 'anthropic');
      expect(next.frontierModel, 'claude-opus-4-1');
      expect(next.frontierBaseUrl, 'https://proxy.example.test/v1');
      expect(next.hasFrontierApiKey, isFalse);
      expect(next.frontierApiKeyHint, '');
      expect(next.frontierReasoningEffort, 'high');
      // Untouched copies keep every frontier field.
      final same = cfg.copyWith(userTimezone: 'Asia/Seoul');
      expect(same.frontierProvider, 'openai');
      expect(same.frontierApiKeyHint, 'sk-…7c1d');
      final decision = cfg.copyWithDecision(decisionMode: 'shadow');
      expect(decision.frontierProvider, 'openai');
      expect(decision.frontierModel, 'gpt-5.2-pro');
      expect(decision.hasFrontierApiKey, isTrue);
      expect(decision.frontierReasoningEffort, 'medium');
    });

    test('toFrontierUpdateJson emits the R1 wire shape', () {
      const cfg = HubBotConfig.empty();
      expect(
        cfg.toFrontierUpdateJson(
          provider: ' openai ',
          model: ' gpt-5.2-pro ',
          baseUrl: ' https://api.openai.com/v1 ',
          apiKey: ' sk-new ',
          reasoningEffort: 'HIGH',
        ),
        <String, dynamic>{
          'frontier_provider': 'openai',
          'frontier_model': 'gpt-5.2-pro',
          'frontier_base_url': 'https://api.openai.com/v1',
          'frontier_reasoning_effort': 'high',
          'frontier_api_key': 'sk-new',
        },
      );
      // Write-only key fields are omitted unless set; garbage effort -> ''.
      expect(
        cfg.toFrontierUpdateJson(
          provider: 'claude-sub',
          model: 'claude-opus-4-1',
          reasoningEffort: 'xhigh',
        ),
        <String, dynamic>{
          'frontier_provider': 'claude-sub',
          'frontier_model': 'claude-opus-4-1',
          'frontier_base_url': '',
          'frontier_reasoning_effort': '',
        },
      );
      expect(
        cfg.toFrontierUpdateJson(
          provider: 'openai',
          model: 'gpt-5.2-pro',
          apiKey: '   ',
          clearApiKey: true,
          reasoningEffort: 'low',
        ),
        <String, dynamic>{
          'frontier_provider': 'openai',
          'frontier_model': 'gpt-5.2-pro',
          'frontier_base_url': '',
          'frontier_reasoning_effort': 'low',
          'clear_frontier_api_key': true,
        },
      );
      // `none` / empty resets the whole slot.
      const reset = <String, dynamic>{
        'frontier_provider': 'none',
        'frontier_model': '',
        'frontier_base_url': '',
        'frontier_reasoning_effort': '',
      };
      for (final provider in ['none', '', '  ']) {
        expect(
          cfg.toFrontierUpdateJson(
            provider: provider,
            model: 'leftover',
            baseUrl: 'https://x.test',
            apiKey: 'sk-x',
            reasoningEffort: 'high',
          ),
          reset,
        );
      }
    });
  });

  group('HubBotSettingsSheet 심화 모델 card', () {
    testWidgets('sits between 주 모델 and 백업 모델, then picking a provider '
        'reveals model + reasoning and saves the frontier fields', (
      tester,
    ) async {
      _useSmallPhone(tester);
      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      final primary = tester.getRect(
        find.byKey(const ValueKey('hubbot-primary-card')),
      );
      final frontier = tester.getRect(
        find.byKey(const ValueKey('hubbot-frontier-card')),
      );
      final fallback = tester.getRect(
        find.byKey(const ValueKey('hubbot-fallback-card')),
      );
      expect(frontier.top, greaterThan(primary.bottom));
      expect(fallback.top, greaterThan(frontier.bottom));
      expect(frontier.top - primary.bottom, closeTo(12, 0.01));
      expect(fallback.top - frontier.bottom, closeTo(12, 0.01));

      // Off by default: one dropdown, no slot controls.
      expect(_selectedFrontier(tester), 'none');
      expect(_badge(tester), '비활성');
      expect(find.text('심화 모델 (자동 승격)'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('hubbot-frontier-model-field')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-frontier-reasoning-selector')),
        findsNothing,
      );

      // Guardrail: frontier/fallback slots strictly exclude CLI-only
      // subscriptions; connected API providers remain available.
      expect(
        _frontierValues(tester),
        isNot(containsAll(<String>['claude-sub', 'chatgpt-sub', 'gemini-sub'])),
      );
      expect(_frontierValues(tester), contains('openai'));
      expect(
        find.byKey(const ValueKey('hubbot-frontier-api-key-field')),
        findsNothing,
        reason: 'inactive slot hides key fields',
      );

      await _pickFrontier(tester, 'OpenAI');
      expect(_selectedFrontier(tester), 'openai');
      expect(
        find.byKey(const ValueKey('hubbot-frontier-model-field')),
        findsOneWidget,
      );
      for (final level in ['low', 'medium', 'high']) {
        expect(
          find.byKey(ValueKey('hubbot-frontier-reasoning-chip-$level')),
          findsOneWidget,
        );
      }
      expect(_chipSelected(tester, 'high'), isTrue, reason: 'defaults high');
      expect(
        find.byKey(const ValueKey('hubbot-frontier-api-key-field')),
        findsOneWidget,
      );

      final modelField = find.byKey(
        const ValueKey('hubbot-frontier-model-field'),
      );
      await tester.ensureVisible(modelField);
      await tester.enterText(modelField, 'gpt-5.2-pro');
      await tester.pump();
      expect(_badge(tester), 'OpenAI · gpt-5.2-pro');
      await _tapVisible(
        tester,
        const ValueKey('hubbot-frontier-reasoning-chip-medium'),
      );
      expect(_chipSelected(tester, 'medium'), isTrue);

      await _save(tester);
      expect(fake.configPuts, hasLength(1));
      final body = fake.configPuts.single;
      expect(body['frontier_provider'], 'openai');
      expect(body['frontier_model'], 'gpt-5.2-pro');
      expect(body['frontier_reasoning_effort'], 'medium');
      // Untouched base URL on a provider switch is omitted from the wire.
      expect(body.containsKey('frontier_base_url'), isFalse);
      expect(body.containsKey('frontier_api_key'), isFalse);
      expect(body.containsKey('clear_frontier_api_key'), isFalse);
      expect(tester.takeException(), isNull);
    });

    testWidgets('saved key shows the masked hint + clear toggle, a new key '
        'ships write-only, and 사용 안 함 resets the slot', (tester) async {
      _useSmallPhone(tester);
      final fake = _FakeHub(configPayload: _savedFrontierPayload());
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await _pumpSheet(tester, controller);
      expect(_selectedFrontier(tester), 'openai');
      expect(_badge(tester), 'OpenAI · gpt-5.2-pro');
      expect(_chipSelected(tester, 'medium'), isTrue);
      expect(
        find.byKey(const ValueKey('hubbot-frontier-base-url-field')),
        findsOneWidget,
      );
      final status = tester.widget<Text>(
        find.byKey(const ValueKey('hubbot-frontier-api-key-status')),
      );
      expect(status.data, contains('sk-…7c1d'));
      final keyField = tester.widget<TextField>(
        find.byKey(const ValueKey('hubbot-frontier-api-key-field')),
      );
      expect(keyField.obscureText, isTrue);
      expect(keyField.controller!.text, isEmpty);

      await _tapVisible(
        tester,
        const ValueKey('hubbot-frontier-api-key-clear'),
      );
      await _save(tester);
      var body = fake.configPuts.last;
      expect(body['frontier_provider'], 'openai');
      expect(body['frontier_model'], 'gpt-5.2-pro');
      expect(body['frontier_reasoning_effort'], 'medium');
      expect(body.containsKey('frontier_base_url'), isFalse);
      expect(body['clear_frontier_api_key'], isTrue);
      expect(body.containsKey('frontier_api_key'), isFalse);

      final keyFinder = find.byKey(
        const ValueKey('hubbot-frontier-api-key-field'),
      );
      await tester.ensureVisible(keyFinder);
      await tester.enterText(keyFinder, 'sk-fresh');
      await tester.pump();
      await _save(tester);
      body = fake.configPuts.last;
      expect(body['frontier_api_key'], 'sk-fresh');
      expect(body.containsKey('clear_frontier_api_key'), isFalse);

      await _pickFrontier(tester, '사용 안 함', scrollDelta: -48);
      expect(_selectedFrontier(tester), 'none');
      expect(_badge(tester), '비활성');
      expect(
        find.byKey(const ValueKey('hubbot-frontier-model-field')),
        findsNothing,
      );
      await _save(tester);
      body = fake.configPuts.last;
      expect(body['frontier_provider'], 'none');
      expect(body['frontier_model'], '');
      expect(body['frontier_base_url'], '');
      expect(body['frontier_reasoning_effort'], '');
      expect(body.containsKey('frontier_api_key'), isFalse);
      expect(tester.takeException(), isNull);
    });

    testWidgets('zero overflow at 360x640 @ 1.3x in light and dark themes', (
      tester,
    ) async {
      _useSmallPhone(tester);
      final fake = _FakeHub(
        configPayload: <String, dynamic>{
          ..._savedFrontierPayload(),
          'frontier_model': 'gpt-5.2-pro-2026-12-01-extended-reasoning-preview',
        },
      );
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      for (final dark in [false, true]) {
        await _pumpSheet(tester, controller, dark: dark);
        for (final key in [
          'hubbot-primary-card',
          'hubbot-frontier-card',
          'hubbot-frontier-badge',
          'hubbot-frontier-helper',
          'hubbot-frontier-provider-dropdown',
          'hubbot-frontier-model-field',
          'hubbot-frontier-reasoning-chip-high',
          'hubbot-frontier-base-url-field',
          'hubbot-frontier-api-key-field',
          'hubbot-frontier-api-key-status',
          'hubbot-frontier-api-key-clear',
          'hubbot-fallback-card',
        ]) {
          await tester.ensureVisible(find.byKey(ValueKey(key)));
          await tester.pump();
          expect(tester.takeException(), isNull, reason: '$key dark=$dark');
        }
        final card = tester.getRect(
          find.byKey(const ValueKey('hubbot-frontier-card')),
        );
        expect(card.width, lessThanOrEqualTo(360.0));
        final badge = tester.getRect(
          find.byKey(const ValueKey('hubbot-frontier-badge')),
        );
        expect(badge.right, lessThanOrEqualTo(card.right));
      }
    });
  });
}
