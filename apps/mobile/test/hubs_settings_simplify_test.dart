// Settings hierarchy simplification: essential cards on top, infrequent
// cards grouped behind the collapsed 1-depth hubs-advanced-settings-toggle.
import 'dart:async';
import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/screens/hubs_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

http.StreamedResponse _jsonStreamResp(Object data, [int status = 200]) {
  final bytes = utf8.encode(jsonEncode(data));
  return http.StreamedResponse(
    Stream.value(bytes),
    status,
    headers: const {'content-type': 'application/json; charset=utf-8'},
  );
}

http.Client _fakeHubClient() {
  return MockClient.streaming((request, bodyStream) async {
    await bodyStream.toBytes();
    final path = request.url.path;
    if (path == '/health') {
      return _jsonStreamResp({'status': 'ok', 'peers': 2});
    }
    if (path == '/api/snapshot') {
      return _jsonStreamResp({
        'peers': [
          {
            'id': 'op01',
            'alias': 'Operator',
            'role': 'human',
            'status': 'online',
          },
          {
            'id': 'bot01',
            'alias': 'Researcher',
            'display_name': '리서처',
            'role': 'openbot',
            'status': 'online',
          },
        ],
        'recent_messages': const [],
        'rooms': const [],
        'tasks': const [],
        'task_counts': const {
          'queued': 0,
          'in_progress': 0,
          'review': 0,
          'done': 0,
        },
        'auto_task_enabled': false,
      });
    }
    if (path == '/api/messages' && request.method == 'GET') {
      return _jsonStreamResp({
        'messages': const [],
        'has_more': false,
        'next_before_id': null,
      });
    }
    if (path == '/api/stream') {
      final streamController = StreamController<List<int>>();
      return http.StreamedResponse(streamController.stream, 200);
    }
    return _jsonStreamResp({'ok': true});
  });
}

Future<HubController> _controller() async {
  SharedPreferences.setMockInitialValues({'peers_bridge.uiMode': 'advanced'});
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: AppLanguage.ko,
    clientFactory: (profile) => HubApiClient(
      baseUrl: profile.url,
      token: profile.token,
      httpClient: _fakeHubClient(),
    ),
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Primary Hub',
    url: 'https://primary.example.test',
    token: 'tok-primary',
  );
  await controller.refresh();
  return controller;
}

Finder _hubsScrollable() => find
    .descendant(of: find.byType(HubsTab), matching: find.byType(Scrollable))
    .first;

/// Progressive downward drags until [target] is built by the lazy ListView.
/// Returns the number of drags it took, so tests can assert document order
/// via first-appearance steps.
Future<int> _revealByDragging(
  WidgetTester tester,
  Finder target, {
  int maxDrags = 80,
}) async {
  var steps = 0;
  while (target.evaluate().isEmpty && steps < maxDrags) {
    await tester.drag(_hubsScrollable(), const Offset(0, -240));
    await tester.pump(const Duration(milliseconds: 60));
    expect(
      tester.takeException(),
      isNull,
      reason: 'overflow while scrolling to $target (step $steps)',
    );
    steps++;
  }
  expect(target, findsOneWidget);
  await tester.ensureVisible(target);
  await tester.pumpAndSettle();
  return steps;
}

Future<void> _dragToBottom(WidgetTester tester, {int maxDrags = 60}) async {
  for (var i = 0; i < maxDrags; i++) {
    await tester.drag(_hubsScrollable(), const Offset(0, -600));
    await tester.pump(const Duration(milliseconds: 40));
    expect(tester.takeException(), isNull, reason: 'overflow at step $i');
  }
  await tester.pumpAndSettle();
}

Future<void> _dragToTop(WidgetTester tester, {int maxDrags = 60}) async {
  for (var i = 0; i < maxDrags; i++) {
    await tester.drag(_hubsScrollable(), const Offset(0, 600));
    await tester.pump(const Duration(milliseconds: 40));
    expect(tester.takeException(), isNull, reason: 'overflow at step $i');
  }
  await tester.pumpAndSettle();
}

Future<void> _pumpHubs(
  WidgetTester tester, {
  ThemeMode mode = ThemeMode.dark,
  Size? physicalSize,
  double devicePixelRatio = 1.0,
  double textScale = 1.0,
}) async {
  final controller = await _controller();
  addTearDown(controller.dispose);
  _pumpSeq++;
  final pumpKey = ValueKey('hubs-simplify-pump-$_pumpSeq');
  if (physicalSize != null) {
    tester.view.physicalSize = physicalSize;
    tester.view.devicePixelRatio = devicePixelRatio;
    addTearDown(tester.view.reset);
  }
  await tester.pumpWidget(
    ListenableBuilder(
      listenable: controller,
      builder: (_, _) => MaterialApp(
        // Unique root key per pump: a fresh element tree keeps
        // _HubsTabState disclosure state from leaking across pumps.
        key: pumpKey,
        theme: buildLightTheme(),
        darkTheme: buildDarkTheme(),
        themeMode: mode,
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(
            context,
          ).copyWith(textScaler: TextScaler.linear(textScale)),
          child: child!,
        ),
        home: Scaffold(body: HubsTab(controller: controller)),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

int _pumpSeq = 0;

double _linearChannel(double channel) {
  return channel <= 0.03928
      ? channel / 12.92
      : math.pow((channel + 0.055) / 1.055, 2.4).toDouble();
}

double _relativeLuminance(Color c) {
  final r = _linearChannel(c.r);
  final g = _linearChannel(c.g);
  final b = _linearChannel(c.b);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

double _contrastRatio(Color fg, Color bg) {
  final blendedFg = fg.a < 1.0 ? Color.alphaBlend(fg, bg) : fg;
  final l1 = _relativeLuminance(blendedFg);
  final l2 = _relativeLuminance(bg);
  final lighter = math.max(l1, l2);
  final darker = math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

Finder get advancedToggle =>
    find.byKey(const ValueKey('hubs-advanced-settings-toggle'));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('HubsTab settings simplification', () {
    testWidgets(
      'collapsed by default: essential cards appear before the advanced toggle and tucked cards stay hidden',
      (tester) async {
        // Tall viewport: the whole essential stack is built at scroll 0,
        // so document order can be asserted from widget positions.
        await _pumpHubs(
          tester,
          physicalSize: const Size(800, 2000),
        );
        expect(tester.takeException(), isNull);

        final brief = find.byKey(const ValueKey('home-today-brief-btn'));
        final notif = find.byKey(
          const ValueKey('hubs-notifications-section-card'),
        );
        final voice = find.byKey(const ValueKey('hubs-voice-hubbot-card'));

        // Document order: quick tiles -> notifications -> voice -> toggle.
        expect(brief, findsOneWidget);
        expect(notif, findsOneWidget);
        expect(voice, findsOneWidget);
        expect(advancedToggle, findsOneWidget);
        expect(
          tester.getTopLeft(brief).dy,
          lessThan(tester.getTopLeft(notif).dy),
        );
        expect(
          tester.getTopLeft(notif).dy,
          lessThan(tester.getTopLeft(voice).dy),
        );
        expect(
          tester.getTopLeft(voice).dy,
          lessThan(tester.getTopLeft(advancedToggle).dy),
        );

        // Collapsed by default: infrequent cards are not in the tree.
        expect(
          find.byKey(const ValueKey('hubs-workspace-prefs-card')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('hubs-appearance-language-card')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('hubs-prefs-backup-card')),
          findsNothing,
        );
        expect(find.text('버전 및 업데이트 동기화'), findsNothing);
        expect(
          find.byKey(const ValueKey('hubs-github-star-card')),
          findsNothing,
        );

        // Toggle row: concise title + subtitle, 48dp minimum touch target.
        expect(find.text('고급 설정 · 기타'), findsOneWidget);
        expect(find.text('화면·언어 · 방해금지 · 백업 · 버전'), findsOneWidget);
        expect(tester.getSize(advancedToggle).height, greaterThanOrEqualTo(48));
        final chevron = tester.widget<AnimatedRotation>(
          find.descendant(of: advancedToggle, matching: find.byType(AnimatedRotation)),
        );
        expect(chevron.turns, 0);
        expect(chevron.duration.inMilliseconds, lessThanOrEqualTo(150));

        // Privacy policy stays accessible without expanding anything.
        await _dragToBottom(tester);
        expect(
          find.byKey(const ValueKey('hubs-privacy-policy-tile')),
          findsOneWidget,
        );
        expect(
          tester
              .getSize(find.byKey(const ValueKey('hubs-privacy-policy-tile')))
              .height,
          greaterThanOrEqualTo(48),
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'tapping hubs-advanced-settings-toggle reveals all infrequent cards with keys intact, collapses back',
      (tester) async {
        await _pumpHubs(tester);
        await _revealByDragging(tester, advancedToggle);

        await tester.tap(advancedToggle);
        await tester.pumpAndSettle();

        // Chevron rotates 180deg on expand within the 150ms budget.
        final chevron = tester.widget<AnimatedRotation>(
          find.descendant(of: advancedToggle, matching: find.byType(AnimatedRotation)),
        );
        expect(chevron.turns, 0.5);
        expect(chevron.duration.inMilliseconds, lessThanOrEqualTo(150));

        final workspaceCard = find.byKey(
          const ValueKey('hubs-workspace-prefs-card'),
        );
        final appearanceCard = find.byKey(
          const ValueKey('hubs-appearance-language-card'),
        );
        final backupCard = find.byKey(
          const ValueKey('hubs-prefs-backup-card'),
        );

        await _revealByDragging(tester, workspaceCard);
        expect(workspaceCard, findsOneWidget);
        expect(
          find.descendant(
            of: workspaceCard,
            matching: find.byKey(const ValueKey('hubs-haptics-switch')),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: workspaceCard,
            matching: find.byKey(const ValueKey('hubs-default-tab-selector')),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: workspaceCard,
            matching: find.byKey(const Key('hubs-ui-mode-toggle')),
          ),
          findsOneWidget,
        );

        await _revealByDragging(tester, appearanceCard);
        expect(appearanceCard, findsOneWidget);
        expect(
          find.descendant(
            of: appearanceCard,
            matching: find.byKey(const ValueKey('hubs-language-selector')),
          ),
          findsOneWidget,
        );

        await _revealByDragging(tester, backupCard);
        expect(backupCard, findsOneWidget);
        expect(
          find.descendant(
            of: backupCard,
            matching: find.byKey(const ValueKey('hubs-prefs-export-btn')),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: backupCard,
            matching: find.byKey(const ValueKey('hubs-prefs-import-btn')),
          ),
          findsOneWidget,
        );

        await _revealByDragging(tester, find.text('버전 및 업데이트 동기화'));
        expect(find.text('버전 및 업데이트 동기화'), findsOneWidget);

        await _dragToBottom(tester);
        expect(
          find.byKey(const ValueKey('hubs-github-star-card')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('hubs-privacy-policy-tile')),
          findsOneWidget,
        );

        // Collapsing again hides every tucked card.
        await _dragToTop(tester);
        await _revealByDragging(tester, advancedToggle);
        await tester.tap(advancedToggle);
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('hubs-workspace-prefs-card')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('hubs-appearance-language-card')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('hubs-prefs-backup-card')),
          findsNothing,
        );
      },
    );

    testWidgets(
      'single teal accent and WCAG AA subtitle contrast in light and dark themes',
      (tester) async {
        for (final mode in [ThemeMode.light, ThemeMode.dark]) {
          final isDark = mode == ThemeMode.dark;
          await _pumpHubs(tester, mode: mode);
          await _revealByDragging(tester, advancedToggle);

          final chevron = tester.widget<Icon>(
            find.descendant(
              of: advancedToggle,
              matching: find.byIcon(Icons.keyboard_arrow_down_rounded),
            ),
          );
          expect(
            chevron.color,
            isDark ? AppColors.teal : AppColors.chatUnreadLight,
            reason: 'single brand teal accent in $mode',
          );

          final subtitle = tester.widget<Text>(
            find.descendant(
              of: advancedToggle,
              matching: find.text('화면·언어 · 방해금지 · 백업 · 버전'),
            ),
          );
          final bg = isDark ? AppColors.darkCard : AppColors.lightCard;
          final ratio = _contrastRatio(subtitle.style!.color!, bg);
          expect(ratio, greaterThanOrEqualTo(4.5), reason: 'AA in $mode');
        }
      },
    );

    testWidgets(
      'zero overflow at 360x640 with 1.3x text scaler in light and dark themes with advanced expanded',
      (tester) async {
        for (final mode in [ThemeMode.light, ThemeMode.dark]) {
          await _pumpHubs(
            tester,
            mode: mode,
            physicalSize: const Size(360, 640),
            devicePixelRatio: 1.0,
            textScale: 1.3,
          );
          expect(
            tester.takeException(),
            isNull,
            reason: 'HubsTab initial $mode',
          );

          await _revealByDragging(tester, advancedToggle);
          await tester.tap(advancedToggle);
          await tester.pumpAndSettle();
          expect(
            tester.takeException(),
            isNull,
            reason: 'HubsTab after expand $mode',
          );

          await _revealByDragging(
            tester,
            find.byKey(const ValueKey('hubs-workspace-prefs-card')),
          );
          await _revealByDragging(
            tester,
            find.byKey(const ValueKey('hubs-appearance-language-card')),
          );
          await _revealByDragging(
            tester,
            find.byKey(const ValueKey('hubs-prefs-backup-card')),
          );
          await _dragToBottom(tester);
          await _dragToTop(tester);
          expect(
            tester.takeException(),
            isNull,
            reason: 'HubsTab full scroll $mode',
          );
        }
      },
    );
  });
}
