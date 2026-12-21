// HubBot settings sheet Telegram integration card tests (T4 UI).
//
// Covers the comma-t4 contract:
//  1. The Options tab renders the Telegram card cleanly at 360x640 with
//     1.3x text scaling in BOTH light and dark themes (zero overflow).
//  2. Tapping 연결 테스트 calls POST /hubbot/telegram/test and surfaces the
//     returned @bot_username in the card feedback.
//  3. Tapping 저장 submits bot_token and allowed_chat_ids via
//     PUT /hubbot/telegram/config (and the masked token is never echoed back
//     into the field afterwards).

import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart' as http_testing;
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
  'provider': 'chatgpt-sub',
  'auth_type': 'subscription',
  'model': 'gpt-5.2',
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

Map<String, dynamic> _configPayload() => <String, dynamic>{
  'configured': true,
  'mode': 'autonomous',
  'provider': 'chatgpt-sub',
  'auth_type': 'subscription',
  'model': 'gpt-5.2',
  'base_url': '',
  'api_key_set': false,
  'api_key_hint': '',
  'confirm_before_action': true,
  'auto_welcome': true,
  'proactive_watchdog': true,
  'stall_threshold_minutes': 25,
  'system_prompt': '간결하게 안내합니다.',
  'user_timezone': 'Asia/Seoul',
  'resolved_timezone': 'Asia/Seoul',
  'providers': [
    {'id': 'chatgpt-sub', 'label': 'ChatGPT 구독', 'auth_type': 'subscription'},
    {'id': 'openai', 'label': 'OpenAI', 'auth_type': 'api_key'},
  ],
  'cli_status': [
    {'id': 'claude', 'label': 'Claude Code CLI', 'installed': true},
  ],
};

/// Telegram config as an unconfigured hub reports it: enabled off, no stored
/// token, but a freshly detected chat waiting for the quick-add chip.
Map<String, dynamic> _telegramConfigPayload() => <String, dynamic>{
  'enabled': false,
  'token_hint': '',
  'allowed_chat_ids': '',
  'last_seen_chat_id': '22222222',
  'bot_username': '',
};

class _FakeHub {
  _FakeHub();
  final List<StreamController<List<int>>> _sse = [];
  final List<Map<String, dynamic>> configPuts = [];
  final List<Map<String, dynamic>> telegramPuts = [];
  final List<Map<String, dynamic>> telegramTests = [];
  int telegramDeletes = 0;

  http.StreamedResponse _json(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  HubApiClient buildClient(HubProfile profile) {
    final mock = http_testing.MockClient.streaming((req, bodyStream) async {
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
        if (req.method == 'GET') return _json(_configPayload());
        if (req.method == 'PUT') {
          configPuts.add(body);
          return _json({..._configPayload(), ...body});
        }
      }

      if (p == '/hubbot/telegram/config') {
        if (req.method == 'GET') return _json(_telegramConfigPayload());
        if (req.method == 'PUT') {
          telegramPuts.add(body);
          return _json({
            ..._telegramConfigPayload(),
            ...body,
            'bot_token': null,
            'token_hint': '••••TEST',
            'bot_username': '@comma_t4_bot',
          });
        }
        if (req.method == 'DELETE') {
          telegramDeletes += 1;
          return _json(_telegramConfigPayload());
        }
      }

      if (p == '/hubbot/telegram/test') {
        telegramTests.add(body);
        return _json({'ok': true, 'bot_username': '@comma_t4_bot'});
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
    name: 'Telegram T4 Hub',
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

Future<void> _openOptionsTab(WidgetTester tester) async {
  // 운영 옵션 is a collapsible card at the bottom of the single scroll.
  if (find.byKey(const ValueKey('hubbot-pane-options')).evaluate().isEmpty) {
    final optionsToggle = find.byKey(const ValueKey('hubbot-options-toggle'));
    await tester.ensureVisible(optionsToggle);
    await tester.pump();
    await tester.tap(optionsToggle);
  }
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
  await tester.pump(const Duration(milliseconds: 80));
}

/// Scrolls the options pane until [finder] is on screen, then settles.
Future<void> _reveal(WidgetTester tester, Finder finder) async {
  await tester.ensureVisible(finder);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('Options tab renders Telegram card with zero overflow '
      '(light + dark, 360x640, 1.3x)', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    for (final dark in [false, true]) {
      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(_sheetApp(controller, dark: dark));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      await _openOptionsTab(tester);

      expect(
        find.byKey(const ValueKey('hubbot-telegram-card')),
        findsOneWidget,
        reason: 'dark=$dark: Telegram card should be visible',
      );
      expect(
        find.byKey(const ValueKey('hubbot-telegram-enable-switch')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-telegram-token-field')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-telegram-chat-ids-field')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-telegram-allow-last-chip')),
        findsOneWidget,
        reason: 'last_seen_chat_id is present so the quick-add chip shows',
      );
      expect(find.text('미설정'), findsOneWidget);
      expect(tester.takeException(), isNull);
    }
  });

  testWidgets('연결 테스트 probes the endpoint and shows @bot_username',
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

    await tester.pumpWidget(_sheetApp(controller, dark: false));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    await _openOptionsTab(tester);

    await _reveal(
      tester,
      find.byKey(const ValueKey('hubbot-telegram-test-btn')),
    );
    await tester
        .tap(find.byKey(const ValueKey('hubbot-telegram-test-btn')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    await tester.pump(const Duration(milliseconds: 80));
    await tester.pump(const Duration(milliseconds: 80));

    expect(fake.telegramTests, hasLength(1));
    expect(fake.telegramTests.first['bot_token'], isNull,
        reason: 'no token typed yet, so the probe tests the saved one');
    expect(find.text('연결 성공: @comma_t4_bot'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('저장 submits bot_token and allowed_chat_ids', (tester) async {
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

    await tester.pumpWidget(_sheetApp(controller, dark: false));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    await _openOptionsTab(tester);

    await _reveal(
      tester,
      find.byKey(const ValueKey('hubbot-telegram-token-field')),
    );
    await tester.enterText(
      find.byKey(const ValueKey('hubbot-telegram-token-field')),
      '111111:TEST-TOKEN',
    );
    await tester.pump();
    await tester.enterText(
      find.byKey(const ValueKey('hubbot-telegram-chat-ids-field')),
      '22222222',
    );
    await tester.pump();

    await _reveal(
      tester,
      find.byKey(const ValueKey('hubbot-telegram-save-btn')),
    );
    await tester.tap(find.byKey(const ValueKey('hubbot-telegram-save-btn')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 80));
    await tester.pump(const Duration(milliseconds: 80));
    await tester.pump(const Duration(milliseconds: 80));

    expect(fake.telegramPuts, hasLength(1));
    final body = fake.telegramPuts.first;
    expect(body['bot_token'], '111111:TEST-TOKEN');
    expect(body['allowed_chat_ids'], '22222222');
    expect(body.containsKey('enabled'), isTrue);

    // The saved response never echoes the raw token back into the field.
    final tokenField = tester.widget<TextField>(
      find.byKey(const ValueKey('hubbot-telegram-token-field')),
    );
    expect(tokenField.controller!.text, isEmpty);
    expect(find.text('텔레그램 설정을 저장했습니다.'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}
