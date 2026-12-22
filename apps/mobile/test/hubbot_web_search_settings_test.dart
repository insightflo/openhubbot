// HubBot web search settings tests (Track F3).
//
// Covers:
//  1. `HubBotConfig` web search fields: `firecrawl` default on older hubs,
//     flat and nested-envelope parsing of the masked key hints, `copyWith` /
//     `copyWithDecision` preservation, and the `toWebSearchUpdateJson` wire
//     shape (write-only keys, clear flags, provider normalization).
//  2. Opening 운영 옵션 renders the 웹 검색 card; switching to Tavily and
//     entering both keys saves the exact payload.
//  3. Saved keys show the masked hint + `저장된 키 삭제` toggle, and the
//     clear flag ships only for the toggled key.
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

/// Config with both web search keys saved and Tavily as the default.
Map<String, dynamic> _savedWebSearchPayload() => <String, dynamic>{
  ..._configPayload(),
  'web_search_provider': 'tavily',
  'has_firecrawl_api_key': true,
  'firecrawl_api_key_hint': 'fc-…9a2b',
  'has_tavily_api_key': true,
  'tavily_api_key_hint': 'tvly-…41de',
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
    name: 'Web Search Hub',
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

Future<void> _openOptions(WidgetTester tester) async {
  await _tapVisible(tester, const ValueKey('hubbot-settings-tab-providers'));
  await tester.pumpAndSettle();
  await _tapVisible(tester, const ValueKey('hubbot-provider-row-web-search'));
  await tester.pumpAndSettle();
}

bool _chipSelected(WidgetTester tester, String provider) => tester
    .widget<ChoiceChip>(
      find.byKey(ValueKey('hubbot-web-search-provider-chip-$provider')),
    )
    .selected;

Future<void> _enterKey(WidgetTester tester, String id, String value) async {
  final finder = find.byKey(ValueKey('hubbot-web-search-$id-key-field'));
  await tester.ensureVisible(finder);
  await tester.pump();
  await tester.enterText(finder, value);
  await tester.pump();
}

Future<(HubController, _FakeHub)> _setUp(
  WidgetTester tester, {
  Map<String, dynamic>? payload,
}) async {
  _useSmallPhone(tester);
  final fake = _FakeHub(configPayload: payload);
  final controller = await _createController(fake);
  addTearDown(() async {
    controller.dispose();
    await fake.dispose();
  });
  return (controller, fake);
}

void main() {
  group('HubBotConfig web search fields', () {
    test('defaults to firecrawl with no keys on older hubs', () {
      for (final cfg in [
        HubBotConfig.fromJson(_configPayload()),
        const HubBotConfig.empty(),
      ]) {
        expect(cfg.webSearchProvider, 'firecrawl');
        expect(cfg.hasFirecrawlApiKey, isFalse);
        expect(cfg.firecrawlApiKeyHint, '');
        expect(cfg.hasTavilyApiKey, isFalse);
        expect(cfg.tavilyApiKeyHint, '');
      }
      final garbage = HubBotConfig.fromJson(<String, dynamic>{
        ..._configPayload(),
        'web_search_provider': 'bing',
      });
      expect(garbage.webSearchProvider, 'firecrawl');
    });

    test('parses flat and nested-envelope provider and key hints', () {
      final flat = HubBotConfig.fromJson(_savedWebSearchPayload());
      final nested = HubBotConfig.fromJson(<String, dynamic>{
        'config': <String, dynamic>{
          ..._savedWebSearchPayload(),
          'web_search_provider': ' TAVILY ',
        },
      });
      for (final cfg in [flat, nested]) {
        expect(cfg.webSearchProvider, 'tavily');
        expect(cfg.hasFirecrawlApiKey, isTrue);
        expect(cfg.firecrawlApiKeyHint, 'fc-…9a2b');
        expect(cfg.hasTavilyApiKey, isTrue);
        expect(cfg.tavilyApiKeyHint, 'tvly-…41de');
      }
    });

    test('copyWith swaps and copyWithDecision keeps web search fields', () {
      final cfg = HubBotConfig.fromJson(_savedWebSearchPayload());
      final next = cfg.copyWith(
        webSearchProvider: 'firecrawl',
        hasFirecrawlApiKey: false,
        firecrawlApiKeyHint: '',
        hasTavilyApiKey: false,
        tavilyApiKeyHint: '',
      );
      expect(next.webSearchProvider, 'firecrawl');
      expect(next.hasFirecrawlApiKey, isFalse);
      expect(next.firecrawlApiKeyHint, '');
      expect(next.hasTavilyApiKey, isFalse);
      expect(next.tavilyApiKeyHint, '');
      for (final same in [
        cfg.copyWith(userTimezone: 'Asia/Seoul'),
        cfg.copyWithDecision(decisionMode: 'shadow'),
      ]) {
        expect(same.webSearchProvider, 'tavily');
        expect(same.hasFirecrawlApiKey, isTrue);
        expect(same.firecrawlApiKeyHint, 'fc-…9a2b');
        expect(same.hasTavilyApiKey, isTrue);
        expect(same.tavilyApiKeyHint, 'tvly-…41de');
      }
    });

    test('toWebSearchUpdateJson emits the F1 wire shape', () {
      const cfg = HubBotConfig.empty();
      expect(cfg.toWebSearchUpdateJson(), <String, dynamic>{
        'web_search_provider': 'firecrawl',
      });
      expect(
        cfg.toWebSearchUpdateJson(
          provider: 'Tavily',
          firecrawlApiKey: ' fc-new ',
          tavilyApiKey: ' tvly-new ',
        ),
        <String, dynamic>{
          'web_search_provider': 'tavily',
          'firecrawl_api_key': 'fc-new',
          'tavily_api_key': 'tvly-new',
        },
      );
      expect(
        cfg.toWebSearchUpdateJson(
          provider: 'unknown',
          firecrawlApiKey: '   ',
          clearFirecrawlApiKey: true,
          clearTavilyApiKey: true,
        ),
        <String, dynamic>{
          'web_search_provider': 'firecrawl',
          'clear_firecrawl_api_key': true,
          'clear_tavily_api_key': true,
        },
      );
    });
  });

  group('HubBotSettingsSheet 웹 검색 card', () {
    testWidgets('opens 운영 옵션, switches to Tavily and saves both keys', (
      tester,
    ) async {
      final (controller, fake) = await _setUp(tester);
      await _pumpSheet(tester, controller);

      expect(
        find.byKey(const ValueKey('hubbot-web-search-card')),
        findsNothing,
        reason: '운영 옵션 starts collapsed',
      );
      await _openOptions(tester);
      final card = find.byKey(const ValueKey('hubbot-web-search-card'));
      expect(card, findsOneWidget);
      expect(
        find.descendant(
          of: card,
          matching: find.text('웹 검색 (Firecrawl / Tavily)'),
        ),
        findsOneWidget,
      );
      expect(
        find.text('두 키를 모두 등록하면 기본 검색 실패 시 자동으로 다른 검색으로 전환됩니다.'),
        findsOneWidget,
      );
      expect(find.text('Firecrawl (기본)'), findsOneWidget);
      expect(_chipSelected(tester, 'firecrawl'), isTrue);
      expect(_chipSelected(tester, 'tavily'), isFalse);
      for (final id in ['firecrawl', 'tavily']) {
        final field = tester.widget<TextField>(
          find.byKey(ValueKey('hubbot-web-search-$id-key-field')),
        );
        expect(field.obscureText, isTrue);
        expect(
          find.byKey(ValueKey('hubbot-web-search-$id-key-clear')),
          findsNothing,
          reason: 'no saved $id key',
        );
      }

      await _tapVisible(
        tester,
        const ValueKey('hubbot-web-search-provider-chip-tavily'),
      );
      expect(_chipSelected(tester, 'tavily'), isTrue);
      expect(_chipSelected(tester, 'firecrawl'), isFalse);
      await _enterKey(tester, 'firecrawl', 'fc-secret-1');
      await _enterKey(tester, 'tavily', 'tvly-secret-2');

      await _save(tester);
      expect(fake.configPuts, hasLength(1));
      final body = fake.configPuts.single;
      expect(body['web_search_provider'], 'tavily');
      expect(body['firecrawl_api_key'], 'fc-secret-1');
      expect(body['tavily_api_key'], 'tvly-secret-2');
      expect(body.containsKey('clear_firecrawl_api_key'), isFalse);
      expect(body.containsKey('clear_tavily_api_key'), isFalse);
      expect(tester.takeException(), isNull);
    });

    testWidgets('saved keys show masked hints and clear only the toggled key', (
      tester,
    ) async {
      final (controller, fake) = await _setUp(
        tester,
        payload: _savedWebSearchPayload(),
      );
      await _pumpSheet(tester, controller);
      await _openOptions(tester);

      expect(_chipSelected(tester, 'tavily'), isTrue);
      final firecrawlStatus = tester.widget<Text>(
        find.byKey(const ValueKey('hubbot-web-search-firecrawl-key-status')),
      );
      expect(firecrawlStatus.data, contains('fc-…9a2b'));
      final tavilyStatus = tester.widget<Text>(
        find.byKey(const ValueKey('hubbot-web-search-tavily-key-status')),
      );
      expect(tavilyStatus.data, contains('tvly-…41de'));
      expect(find.text('저장된 키 삭제'), findsNWidgets(2));
      final firecrawlField = tester.widget<TextField>(
        find.byKey(const ValueKey('hubbot-web-search-firecrawl-key-field')),
      );
      expect(firecrawlField.controller!.text, isEmpty);
      expect(firecrawlField.decoration!.hintText, contains('fc-…9a2b'));

      await _tapVisible(
        tester,
        const ValueKey('hubbot-web-search-firecrawl-key-clear'),
      );
      await _tapVisible(
        tester,
        const ValueKey('hubbot-web-search-provider-chip-firecrawl'),
      );
      await _save(tester);
      var body = fake.configPuts.last;
      expect(body['web_search_provider'], 'firecrawl');
      expect(body['clear_firecrawl_api_key'], isTrue);
      expect(body.containsKey('clear_tavily_api_key'), isFalse);
      expect(body.containsKey('firecrawl_api_key'), isFalse);
      expect(body.containsKey('tavily_api_key'), isFalse);

      // Saving resets the toggles; a fresh Tavily key ships write-only.
      await _enterKey(tester, 'tavily', 'tvly-fresh');
      await _save(tester);
      body = fake.configPuts.last;
      expect(body['tavily_api_key'], 'tvly-fresh');
      expect(body.containsKey('clear_firecrawl_api_key'), isFalse);
      expect(body.containsKey('clear_tavily_api_key'), isFalse);
      expect(tester.takeException(), isNull);
    });

    testWidgets('zero overflow at 360x640 @ 1.3x in light and dark themes', (
      tester,
    ) async {
      final (controller, _) = await _setUp(
        tester,
        payload: _savedWebSearchPayload(),
      );
      for (final dark in [false, true]) {
        await _pumpSheet(tester, controller, dark: dark);
        if (find
            .byKey(const ValueKey('hubbot-web-search-card'))
            .evaluate()
            .isEmpty) {
          await _openOptions(tester);
        }
        for (final key in [
          'hubbot-web-search-card',
          'hubbot-web-search-helper',
          'hubbot-web-search-provider-chip-firecrawl',
          'hubbot-web-search-provider-chip-tavily',
          'hubbot-web-search-firecrawl-key-field',
          'hubbot-web-search-firecrawl-key-status',
          'hubbot-web-search-firecrawl-key-clear',
          'hubbot-web-search-tavily-key-field',
          'hubbot-web-search-tavily-key-status',
          'hubbot-web-search-tavily-key-clear',
        ]) {
          await tester.ensureVisible(find.byKey(ValueKey(key)));
          await tester.pump();
          expect(tester.takeException(), isNull, reason: '$key dark=$dark');
        }
        final card = tester.getRect(
          find.byKey(const ValueKey('hubbot-web-search-card')),
        );
        expect(card.width, lessThanOrEqualTo(360.0));
      }
    });
  });
}
