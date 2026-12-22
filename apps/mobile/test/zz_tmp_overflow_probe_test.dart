import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/hubbot_settings_sheet.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

Map<String, dynamic> _cfg() => <String, dynamic>{
  'configured': true,
  'mode': 'autonomous',
  'provider': 'openai',
  'auth_type': 'api_key',
  'model': 'gpt-5.2',
  'base_url': 'https://api.server.example/v1',
  'api_key_set': true,
  'api_key_hint': 'sk-…server',
  'confirm_before_action': true,
  'auto_welcome': true,
  'proactive_watchdog': true,
  'stall_threshold_minutes': 25,
  'system_prompt': 'server prompt',
  'providers': [
    {'id': 'openai', 'label': 'OpenAI', 'auth_type': 'api_key'},
  ],
  'cli_status': [
    {'id': 'claude', 'label': 'Claude Code CLI', 'installed': true},
  ],
};

class _FakeHub {
  final List<StreamController<List<int>>> _sse = [];
  http.StreamedResponse _json(Object data, [int status = 200]) =>
      http.StreamedResponse(
        Stream.value(utf8.encode(jsonEncode(data))),
        status,
        headers: const {'content-type': 'application/json; charset=utf-8'},
      );
  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
      await bodyStream.bytesToString();
      final path = req.url.path;
      if (path == '/api/stream') {
        final ctrl = StreamController<List<int>>();
        _sse.add(ctrl);
        return http.StreamedResponse(ctrl.stream, 200,
            headers: const {'content-type': 'text/event-stream'});
      }
      if (path == '/api/snapshot') {
        return _json({
          'peers': const [],
          'recent_messages': const [],
          'rooms': const [],
          'tasks': const [],
          'task_counts': const {},
        });
      }
      if (path == '/hubbot/config') return _json(_cfg());
      if (path == '/api/version') {
        return _json({
          'server_version': '0.0.0-test',
          'app_version': '0.0.0-test',
          'update_available': false,
        });
      }
      if (path == '/api/voice/config') return _json({'livekit_enabled': false});
      if (path == '/api/telephony/config') return _json({'enabled': false});
      return _json(const {});
    });
    return HubApiClient(
        baseUrl: profile.url, token: profile.token, httpClient: mock);
  }

  Future<void> dispose() async {
    for (final c in _sse) {
      if (!c.isClosed) await c.close();
    }
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  testWidgets('probe overflow', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    tester.view.padding = const FakeViewPadding(bottom: 48);
    tester.view.viewPadding = const FakeViewPadding(bottom: 48);
    tester.view.viewInsets = FakeViewPadding.zero;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);

    final fake = _FakeHub();
    SharedPreferences.setMockInitialValues({});
    final controller = HubController(
      enableNotifications: false,
      defaultLanguage: AppLanguage.en,
      reconnectDelays: const [Duration(milliseconds: 20)],
      maxReconnectAttempts: 1,
      clientFactory: fake.buildClient,
    );
    await controller.init();
    await controller.addAndActivateHub(
      name: 'HubBot Hub',
      url: 'https://hub.example.test',
      token: 'tok',
    );
    addTearDown(() async {
      controller.dispose();
      await fake.dispose();
    });

    await tester.pumpWidget(
      MaterialApp(
        theme: buildLightTheme(),
        builder: (ctx, w) => MediaQuery(
          data: MediaQuery.of(ctx).copyWith(textScaler: const TextScaler.linear(1.3)),
          child: w!,
        ),
        home: Scaffold(body: HubBotSettingsSheet(controller: controller)),
      ),
    );
    await tester.pumpAndSettle();
  });
}
