import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/screens/hubs_tab.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';
import 'package:shared_preferences/shared_preferences.dart';

const _inbox = Key('home-more-ceo-inbox-btn');
const _gated = <Key>[
  ValueKey('home-today-brief-btn'),
  ValueKey('home-command-sheet-btn'),
  Key('home-activity-btn'),
  ValueKey('hubs-telephony-settings-tile'),
];
const _toggle = Key('hubs-ui-mode-toggle');

Future<HubController> _controller(
  Map<String, Object> prefs, {
  bool connect = true,
}) async {
  SharedPreferences.setMockInitialValues(prefs);
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: AppLanguage.ko,
    clientFactory: (_) =>
        DemoHubApiClient(korean: true, replyDelay: Duration.zero),
  );
  await controller.init(waitForConnect: false);
  if (connect) await controller.enterDemoMode();
  return controller;
}

/// Pumps HubsTab tall enough that the lazy list builds every tile.
Future<void> _pumpHubs(WidgetTester tester, HubController controller) async {
  tester.view.devicePixelRatio = 1;
  tester.view.physicalSize = const Size(400, 6000);
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      theme: buildLightTheme(),
      home: Scaffold(
        body: ListenableBuilder(
          listenable: controller,
          builder: (_, _) => HubsTab(controller: controller),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void _expectGated(Matcher matcher) {
  expect(find.byKey(_inbox), findsOneWidget);
  for (final key in _gated) {
    expect(find.byKey(key), matcher, reason: '$key');
  }
}

Future<void> _expandAdvancedSettings(WidgetTester tester) async {
  await tester.tap(find.byKey(const ValueKey('hubs-advanced-settings-toggle')));
  await tester.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets('fresh install is simple, persisted, and hides advanced tiles', (
    tester,
  ) async {
    final controller = await _controller({});
    addTearDown(controller.dispose);
    expect(controller.uiMode, HubUiMode.simple);
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('peers_bridge.uiMode'), 'simple');

    await _pumpHubs(tester, controller);
    _expectGated(findsNothing);
  });

  test(
    'fresh install stays simple after the first hub and a restart',
    () async {
      final first = await _controller({}, connect: false);
      first.dispose();
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(
        'peers_bridge.hubs.v1',
        jsonEncode([
          {'id': 'h', 'name': 'H', 'url': 'https://hub.example', 'token': 't'},
        ]),
      );
      final second = HubController(enableNotifications: false);
      addTearDown(second.dispose);
      await second.reloadPreferences();
      expect(second.uiMode, HubUiMode.simple);
    },
  );

  for (final entry in <String, Map<String, Object>>{
    'saved hubs': {
      'peers_bridge.hubs.v1': jsonEncode([
        {'id': 'h', 'name': 'H', 'url': 'https://hub.example', 'token': 't'},
      ]),
    },
    'dismissed onboarding': {'peers_bridge.onboardingDismissed': true},
  }.entries) {
    testWidgets('existing install (${entry.key}) defaults to advanced', (
      tester,
    ) async {
      final controller = await _controller(entry.value, connect: false);
      addTearDown(controller.dispose);
      expect(controller.uiMode, HubUiMode.advanced);
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString('peers_bridge.uiMode'), 'advanced');

      await controller.enterDemoMode();
      await _pumpHubs(tester, controller);
      _expectGated(findsOneWidget);
    });
  }

  test(
    'reloadPreferences applies the same rule when the key is absent',
    () async {
      final controller = await _controller({}, connect: false);
      addTearDown(controller.dispose);
      final prefs = await SharedPreferences.getInstance();
      await prefs.remove('peers_bridge.uiMode');
      await prefs.setBool('peers_bridge.onboardingDismissed', true);
      await controller.reloadPreferences();
      expect(controller.uiMode, HubUiMode.advanced);
      expect(prefs.getString('peers_bridge.uiMode'), 'advanced');
    },
  );

  testWidgets('toggle shows and hides all four tiles, honest subtitle', (
    tester,
  ) async {
    final controller = await _controller({});
    addTearDown(controller.dispose);
    await _pumpHubs(tester, controller);
    await _expandAdvancedSettings(tester);

    expect(find.textContaining('변화 없음'), findsNothing);
    expect(find.textContaining('no visual change'), findsNothing);
    expect(find.text('오늘 요약 · 명령 팔레트 · 활동 센터 · 전화 연동을 표시합니다'), findsOneWidget);

    await tester.tap(find.byKey(_toggle));
    await tester.pumpAndSettle();
    _expectGated(findsOneWidget);

    await tester.tap(find.byKey(_toggle));
    await tester.pumpAndSettle();
    _expectGated(findsNothing);
  });
}
