// HubBot settings sheet (운영 옵션 tab) timezone UI regression tests.
//
// Covers the two CEO screenshot bugs:
//  1. 멈춤 감지 기준 helperText colliding with the timezone field's floating
//     label at 360dp / 1.3x text scale (fixed by a 16px spacer).
//  2. Timezone preset chips never showing which preset is active (fixed by
//     ChoiceChips selected against the live field value).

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

/// Hub config where the user already saved `user_timezone: 'Asia/Seoul'`.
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

class _FakeHub {
  _FakeHub();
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
        if (req.method == 'GET') return _json(_configPayload());
        if (req.method == 'PUT') {
          configPuts.add(body);
          return _json({..._configPayload(), ...body});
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
    name: 'HubBot TZ Hub',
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
}

/// The preset [ChoiceChip] widget currently built for [preset].
ChoiceChip _chip(WidgetTester tester, String preset) => tester.widget<ChoiceChip>(
  find.byKey(ValueKey('hubbot-tz-preset-$preset')),
);

/// Live text of the 사용자 시간대 field.
String _timezoneFieldText(WidgetTester tester) =>
    tester
        .widget<TextField>(find.byKey(const Key('hubbot-user-timezone-field')))
        .controller!
        .text;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('saved user_timezone Asia/Seoul highlights only that chip', (
    tester,
  ) async {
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

    expect(_timezoneFieldText(tester), 'Asia/Seoul');
    expect(_chip(tester, 'Asia/Seoul').selected, isTrue);
    expect(_chip(tester, '자동').selected, isFalse);
    expect(_chip(tester, 'Asia/Tokyo').selected, isFalse);
    expect(_chip(tester, 'America/New_York').selected, isFalse);
    expect(_chip(tester, 'UTC').selected, isFalse);
    expect(tester.takeException(), isNull);
  });

  testWidgets('tapping UTC then 자동 moves the selection and the field '
      'value', (tester) async {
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

    // Tap UTC: field updates and the highlight follows immediately.
    final utcChip = find.byKey(const ValueKey('hubbot-tz-preset-UTC'));
    await tester.ensureVisible(utcChip);
    await tester.pump();
    await tester.tap(utcChip);
    await tester.pump();
    expect(_timezoneFieldText(tester), 'UTC');
    expect(_chip(tester, 'UTC').selected, isTrue);
    expect(_chip(tester, 'Asia/Seoul').selected, isFalse);
    expect(_chip(tester, '자동').selected, isFalse);

    // Typing a preset name also moves the highlight live.
    final tzField = find.byKey(const Key('hubbot-user-timezone-field'));
    await tester.enterText(tzField, 'Asia/Tokyo');
    await tester.pump();
    expect(_chip(tester, 'Asia/Tokyo').selected, isTrue);
    expect(_chip(tester, 'UTC').selected, isFalse);

    // Typing a non-preset value clears the highlight entirely.
    await tester.enterText(tzField, 'Europe/Paris');
    await tester.pump();
    for (final preset in [
      '자동',
      'Asia/Seoul',
      'Asia/Tokyo',
      'America/New_York',
      'America/Los_Angeles',
      'Europe/London',
      'UTC',
    ]) {
      expect(_chip(tester, preset).selected, isFalse, reason: preset);
    }

    // Tap 자동: field clears (auto) and 자동 becomes the selected chip.
    final autoChip = find.byKey(const ValueKey('hubbot-tz-preset-자동'));
    await tester.ensureVisible(autoChip);
    await tester.pump();
    await tester.tap(autoChip);
    await tester.pump();
    expect(_timezoneFieldText(tester), '');
    expect(_chip(tester, '자동').selected, isTrue);
    expect(_chip(tester, 'UTC').selected, isFalse);
    expect(tester.takeException(), isNull);
  });

  testWidgets('timezone field gap is positive and layout stays overflow-free '
      'at 360x640 @1.3x in light and dark themes', (tester) async {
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

    for (final dark in [false, true]) {
      await tester.pumpWidget(_sheetApp(controller, dark: dark));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      await _openOptionsTab(tester);

      final stallField = find.byKey(
        const ValueKey('hubbot-stall-threshold-field'),
      );
      final tzField = find.byKey(const Key('hubbot-user-timezone-field'));
      await tester.ensureVisible(tzField);
      await tester.pump();

      // No overlap: the timezone field starts strictly below the stall
      // threshold field (whose helperText lives inside its box).
      final stallRect = tester.getRect(stallField);
      final tzRect = tester.getRect(tzField);
      expect(tzRect.top - stallRect.bottom, greaterThan(0));
      expect(stallRect.bottom, lessThanOrEqualTo(tzRect.top));

      // Chip row renders with >=48dp touch targets and taps without
      // overflow in both themes.
      final utcChip = find.byKey(const ValueKey('hubbot-tz-preset-UTC'));
      await tester.ensureVisible(utcChip);
      await tester.pump();
      for (final preset in [
        '자동',
        'Asia/Seoul',
        'Asia/Tokyo',
        'America/New_York',
        'America/Los_Angeles',
        'Europe/London',
        'UTC',
      ]) {
        final chip = find.byKey(ValueKey('hubbot-tz-preset-$preset'));
        expect(tester.getSize(chip).height, greaterThanOrEqualTo(48),
            reason: preset);
        expect(tester.getSize(chip).width, greaterThanOrEqualTo(48),
            reason: preset);
      }
      await tester.tap(utcChip);
      await tester.pump();
      expect(_timezoneFieldText(tester), 'UTC');
      expect(_chip(tester, 'UTC').selected, isTrue);
      expect(tester.takeException(), isNull);
    }
  });
}
