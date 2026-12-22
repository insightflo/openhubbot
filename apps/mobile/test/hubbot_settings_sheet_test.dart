// HubBot settings sheet OpenCode Zen free-default regression tests (T3).
//
// Covers:
//  1. `opencode` in the LLM provider options with the free
//     `deepseek-v4.1-flash-free` default (fallback catalog + 1-click apply +
//     saved PUT payload).
//  2. `opencode` in the decision provider options with the free
//     `jev-1.13-free` default and a keyless (no decision API key) flow.
//  3. The OpenCode 가입 / 로그인 guidance card + signup/login button render
//     cleanly, overflow-free, at 360x640 @ 1.3x in both themes.
//  4. The guidance stays hidden once the LLM and decision model are both
//     configured with non-OpenCode providers.

import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/hubbot_settings_sheet.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Keyless Stage 1 hubbot snapshot: nothing configured yet, so the OpenCode
/// free-start guidance is relevant everywhere.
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

/// Unconfigured hub config. No `providers` / `decision_providers` arrays are
/// advertised, so the sheet falls back to the built-in catalogs (which must
/// include the OpenCode Zen free preset).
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
    name: 'OpenCode Free Hub',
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

const _urlLauncherChannel = MethodChannel('plugins.flutter.io/url_launcher');

/// The sandbox has no browser, so url_launcher's method channel never
/// resolves on its own; answer with `false` to exercise the sheet's
/// fallback feedback path without hanging the test.
void _mockUrlLauncher(WidgetTester tester) {
  tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
    _urlLauncherChannel,
    (call) async => false,
  );
  addTearDown(() {
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
      _urlLauncherChannel,
      null,
    );
  });
}

Future<void> _pumpSheet(
  WidgetTester tester,
  HubController controller, {
  bool dark = false,
}) async {
  await tester.pumpWidget(_sheetApp(controller, dark: dark));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
}

/// Expands the collapsible 운영 옵션 card at the bottom of the unified
/// scroll. Idempotent: an already open card stays open.
/// Opens the 빠른 판단(디시전) detail inside the 제공자 tab.
Future<void> _openOptions(WidgetTester tester) async {
  if (find.byKey(const ValueKey('hubbot-decision-card')).evaluate().isNotEmpty) {
    return;
  }
  final providersTab = find.byKey(
    const ValueKey('hubbot-settings-tab-providers'),
  );
  await tester.ensureVisible(providersTab);
  await tester.pump();
  await tester.tap(providersTab);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
  final row = find.byKey(const ValueKey('hubbot-provider-row-decision'));
  await tester.ensureVisible(row);
  await tester.pump();
  await tester.tap(row);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
}

String _fieldText(WidgetTester tester, Key key) =>
    tester.widget<TextField>(find.byKey(key)).controller!.text;

/// Dropdown values currently offered by a [DropdownButtonFormField].
List<String?> _dropdownValues(WidgetTester tester, Key key) {
  final button = tester.widget<DropdownButton<String>>(
    find.descendant(
      of: find.byKey(key),
      matching: find.byType(DropdownButton<String>),
    ),
  );
  return [
    for (final item in button.items!) item.value,
  ];
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('opencode is offered for the LLM with the free '
      'deepseek-v4.1-flash-free defaults and saves via PUT', (tester) async {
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
    expect(dropdown, findsOneWidget);
    expect(
      _dropdownValues(tester, const ValueKey('hubbot-api-provider-dropdown')),
      contains('opencode'),
    );

    // Unconfigured LLM: the OpenCode guidance card with the signup/login
    // button and the 1-click free-default apply renders.
    expect(
      find.byKey(const ValueKey('hubbot-opencode-guide-card')),
      findsOneWidget,
    );
    expect(
      find.byKey(const ValueKey('hubbot-opencode-auth-btn')),
      findsOneWidget,
    );
    expect(find.textContaining('deepseek-v4.1-flash-free'), findsWidgets);
    expect(find.textContaining('jev-1.13-free'), findsWidgets);

    final applyBtn = find.byKey(const ValueKey('hubbot-opencode-apply-btn'));
    await tester.ensureVisible(applyBtn);
    await tester.pump();
    await tester.tap(applyBtn);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));

    expect(
      _fieldText(tester, const ValueKey('hubbot-model-field')),
      'deepseek-v4.1-flash-free',
    );
    expect(
      tester
          .widget<DropdownButtonFormField<String>>(dropdown)
          .initialValue,
      'opencode',
    );

    // Guardrail 8: the 모델 설정 save sends provider/model/reasoning and
    // strictly omits primary base_url / api_key / auth_type and decision fields.
    final saveBtn = find.byKey(const ValueKey('hubbot-save-btn'));
    await tester.ensureVisible(saveBtn);
    await tester.pump();
    await tester.tap(saveBtn);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));

    expect(fake.configPuts, hasLength(1));
    final body = fake.configPuts.single;
    expect(body['provider'], 'opencode');
    expect(body['model'], 'deepseek-v4.1-flash-free');
    expect(body.containsKey('base_url'), isFalse);
    expect(body.containsKey('api_key'), isFalse);
    expect(body.containsKey('auth_type'), isFalse);
    expect(body.containsKey('decision_provider'), isFalse);
    expect(body.containsKey('decision_model'), isFalse);

    // The provider detail still offers the OpenCode free base URL default.
    await tester.tap(
      find.byKey(const ValueKey('hubbot-settings-tab-providers')),
    );
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    final opencodeRow = find.byKey(
      const ValueKey('hubbot-provider-row-opencode'),
    );
    await tester.ensureVisible(opencodeRow);
    await tester.pump();
    await tester.tap(opencodeRow);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    expect(
      _fieldText(tester, const ValueKey('hubbot-base-url-field')),
      'https://opencode.ai/zen/v1',
    );
    expect(tester.takeException(), isNull);
  });

  testWidgets('opencode is offered for the decision model with the free '
      'jev-1.13-free default and no API key field', (tester) async {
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
    await _openOptions(tester);

    // Decision unconfigured: the compact OpenCode row renders in the card.
    expect(
      find.byKey(const ValueKey('hubbot-decision-card')),
      findsOneWidget,
    );
    expect(
      find.byKey(const ValueKey('hubbot-opencode-decision-row')),
      findsOneWidget,
    );

    final modeOn = find.byKey(const ValueKey('hubbot-decision-mode-on'));
    await tester.ensureVisible(modeOn);
    await tester.pump();
    await tester.tap(modeOn);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));

    final dropdown =
        find.byKey(const ValueKey('hubbot-decision-provider-dropdown'));
    expect(dropdown, findsOneWidget);
    expect(
      _dropdownValues(
        tester,
        const ValueKey('hubbot-decision-provider-dropdown'),
      ),
      contains('opencode'),
    );

    // Manually pick OpenCode from the open menu. The same label also appears
    // in the 제공자 list and guide card, so scope the finder to menu items.
    await tester.ensureVisible(dropdown);
    await tester.pump();
    await tester.tap(dropdown);
    await tester.pumpAndSettle();
    final menuItem = find
        .descendant(
          of: find.byType(DropdownMenuItem<String>),
          matching: find.text('OpenCode Zen (무료)'),
        )
        .last;
    expect(menuItem, findsOneWidget);
    await tester.ensureVisible(menuItem);
    await tester.pump();
    await tester.tap(menuItem);
    await tester.pumpAndSettle();

    expect(
      _fieldText(tester, const ValueKey('hubbot-decision-model-field')),
      'jev-1.13-free',
    );
    expect(
      _fieldText(tester, const ValueKey('hubbot-decision-base-url-field')),
      'https://opencode.ai/zen/v1',
    );
    expect(
      tester.widget<DropdownButtonFormField<String>>(dropdown).initialValue,
      'opencode',
    );
    // Keyless free preset: the decision API key field stays hidden.
    expect(
      find.byKey(const ValueKey('hubbot-decision-api-key-field')),
      findsNothing,
    );
    // The compact OpenCode row persists once OpenCode is the picked provider.
    expect(
      find.byKey(const ValueKey('hubbot-opencode-decision-row')),
      findsOneWidget,
    );
    expect(tester.takeException(), isNull);
  });

  testWidgets('OpenCode signup/login guidance renders cleanly and stays '
      'overflow-free at 360x640 @ 1.3x in both themes', (tester) async {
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
    _mockUrlLauncher(tester);

    for (final dark in [false, true]) {
      await _pumpSheet(tester, controller, dark: dark);
      if (find
          .byKey(const ValueKey('hubbot-opencode-guide-card'))
          .evaluate()
          .isEmpty) {
        final modelsTab = find.byKey(
          const ValueKey('hubbot-settings-tab-models'),
        );
        await tester.ensureVisible(modelsTab);
        await tester.pump();
        await tester.tap(modelsTab);
        await tester.pump();
        await tester.pumpAndSettle();
      }

      expect(
        find.byKey(const ValueKey('hubbot-opencode-guide-card')),
        findsOneWidget,
      );
      final authBtn = find.byKey(const ValueKey('hubbot-opencode-auth-btn'));
      expect(authBtn, findsOneWidget);
      expect(
        tester.getSize(authBtn).height,
        greaterThanOrEqualTo(48),
      );

      // Tapping the signup/login link never throws; in the test sandbox the
      // browser cannot open, so the sheet surfaces the fallback feedback.
      await tester.ensureVisible(authBtn);
      await tester.pump();
      await tester.tap(authBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(tester.takeException(), isNull);
      expect(
        find.textContaining('브라우저를 열 수 없습니다'),
        findsOneWidget,
      );

      await _openOptions(tester);
      expect(
        find.byKey(const ValueKey('hubbot-opencode-decision-row')),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
    }
  });

  testWidgets('guidance stays hidden once the LLM and decision model are '
      'configured with non-OpenCode providers', (tester) async {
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
        'base_url': 'https://api.openai.com/v1',
        'decision_mode': 'shadow',
        'decision_enabled': true,
        'decision_provider': 'jev-openrouter',
        'decision_model': 'typesafe/jev-1.14',
        'decision_base_url': 'https://openrouter.ai/api/alpha',
      },
    );
    final controller = await _createController(fake);
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    await _pumpSheet(tester, controller);
    expect(
      find.byKey(const ValueKey('hubbot-opencode-guide-card')),
      findsNothing,
    );

    await _openOptions(tester);
    expect(
      find.byKey(const ValueKey('hubbot-opencode-decision-row')),
      findsNothing,
    );
    expect(tester.takeException(), isNull);
  });
}
