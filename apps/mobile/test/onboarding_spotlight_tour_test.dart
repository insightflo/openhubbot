import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/home_shell.dart';
import 'package:peers_bridge_mobile/screens/hubs_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';
import 'package:peers_bridge_mobile/widgets/kubai_icon.dart';
import 'package:peers_bridge_mobile/widgets/onboarding_spotlight_tour.dart';

/// Minimal live hub with a human operator and no bots, so both the empty-bot
/// banner and the setup checklist are visible.
HubApiClient _fakeClient(
  HubProfile profile,
  List<StreamController<List<int>>> sse,
) {
  http.StreamedResponse json(Object data) => http.StreamedResponse(
    Stream.value(utf8.encode(jsonEncode(data))),
    200,
    headers: const {'content-type': 'application/json; charset=utf-8'},
  );
  final mock = MockClient.streaming((req, body) async {
    await body.drain<void>();
    final path = req.url.path;
    if (path.endsWith('/api/stream')) {
      final ctrl = StreamController<List<int>>();
      sse.add(ctrl);
      return http.StreamedResponse(
        ctrl.stream,
        200,
        headers: const {'content-type': 'text/event-stream'},
      );
    }
    if (path.endsWith('/api/snapshot')) {
      return json({
        'peers': [
          {'id': 'me1', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
        ],
        'rooms': const [],
        'recent_messages': const [],
        'tasks': const [],
        'task_counts': const {},
      });
    }
    if (path.endsWith('/api/voice/config')) {
      return json({'livekit_enabled': false});
    }
    return json({'ok': true, 'status': 'ok', 'peers': const []});
  });
  return HubApiClient(
    baseUrl: profile.url,
    token: profile.token,
    extraHeaders: profile.serviceAuthHeaders,
    httpClient: mock,
  );
}

Future<HubController> _liveController(WidgetTester tester) async {
  final sse = <StreamController<List<int>>>[];
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: AppLanguage.ko,
    clientFactory: (profile) => _fakeClient(profile, sse),
    standaloneUpdateFetcher: (_) async => null,
  );
  addTearDown(() {
    controller.dispose();
    for (final ctrl in sse) {
      if (!ctrl.isClosed) ctrl.close();
    }
  });
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  await controller.refresh();
  return controller;
}

void _useSmallPhone(WidgetTester tester) {
  tester.view.physicalSize = const Size(360, 640);
  tester.view.devicePixelRatio = 1.0;
  tester.platformDispatcher.textScaleFactorTestValue = 1.3;
  addTearDown(tester.view.reset);
  addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
}

/// Pumps a button that opens the tour through the public entry point.
Future<void> _pumpLauncher(
  WidgetTester tester, {
  bool isKo = true,
  bool force = false,
  ThemeData? theme,
  VoidCallback? onComplete,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      theme: theme ?? buildLightTheme(),
      home: Scaffold(
        body: Builder(
          builder: (context) => TextButton(
            onPressed: () => showOnboardingSpotlightTour(
              context,
              isKo: isKo,
              force: force,
              onComplete: onComplete,
            ),
            child: const Text('open'),
          ),
        ),
      ),
    ),
  );
  await tester.tap(find.text('open'));
  await tester.pumpAndSettle();
}

const _dialog = ValueKey('onboarding-tour-dialog');
const _next = ValueKey('onboarding-tour-next-btn');
const _prev = ValueKey('onboarding-tour-prev-btn');
const _skip = ValueKey('onboarding-tour-skip-btn');

Future<void> _tap(WidgetTester tester, Key key) async {
  await tester.ensureVisible(find.byKey(key));
  await tester.pumpAndSettle();
  await tester.tap(find.byKey(key));
  await tester.pumpAndSettle();
}

// From Web `09-onboarding-tour.js` HBT_TOUR_STEPS; stop 3 is mobile-specific.
const _koStops = [
  ('현황판에서 업무를 한눈에', '보드·리스트·일정으로 모든 업무 상태를 확인합니다.'),
  ('대화방에서 봇과 협업', '허브봇과 1:1 또는 주제방에서 바로 지시하고 결과를 받습니다.'),
  ('인박스에서 결정할 일 모아보기', '봇·설정 탭의 빠른 동작 > 인박스에서 결정·막힘·회신·활동을 확인합니다.'),
  ('첫 봇 추가하기', '봇 추가 마법사로 PC·클라우드·앱봇을 연결하세요. 연결 전에 허브봇이 로컬 환경을 먼저 확인합니다.'),
];
const _enStops = [
  (
    'Track tasks on the Board',
    'View all tasks across Board, List, and Schedule.',
  ),
  ('Work with bots in Chat', 'Message HubBot directly or inside topic rooms.'),
  (
    'Handle decisions in Inbox',
    'Open Manage > Quick Actions > Inbox to check Decide, Unblock, Respond, and Activity.',
  ),
  (
    'Add your first bot',
    'Connect a PC, cloud, or app bot. HubBot checks your hub & local setup first.',
  ),
];

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  setUp(() => SharedPreferences.setMockInitialValues({}));

  for (final (isKo, stops) in [(true, _koStops), (false, _enStops)]) {
    testWidgets('shows 4 stops in Web order (${isKo ? 'KO' : 'EN'})', (
      tester,
    ) async {
      await _pumpLauncher(tester, isKo: isKo);
      for (var i = 0; i < stops.length; i++) {
        expect(find.text('${i + 1} / 4'), findsOneWidget);
        expect(find.text(stops[i].$1), findsOneWidget);
        expect(find.text(stops[i].$2), findsOneWidget);
        expect(find.text(isKo ? '건너뛰기' : 'Skip'), findsOneWidget);
        expect(find.text(isKo ? '이전' : 'Back'), findsOneWidget);
        final last = i == stops.length - 1;
        expect(
          find.text(isKo ? (last ? '완료' : '다음') : (last ? 'Done' : 'Next')),
          findsOneWidget,
        );
        if (!last) await _tap(tester, _next);
      }
    });
  }

  testWidgets('next advances and back reverses, back disabled on stop 1', (
    tester,
  ) async {
    await _pumpLauncher(tester);
    expect(tester.widget<TextButton>(find.byKey(_prev)).onPressed, isNull);
    for (var n = 2; n <= 4; n++) {
      await _tap(tester, _next);
      expect(find.text('$n / 4'), findsOneWidget);
    }
    for (var n = 3; n >= 1; n--) {
      await _tap(tester, _prev);
      expect(find.text('$n / 4'), findsOneWidget);
    }
  });

  testWidgets('skip persists, blocks unforced reopen, force replays stop 1', (
    tester,
  ) async {
    await _pumpLauncher(tester);
    await _tap(tester, _next);
    await _tap(tester, _skip);
    expect(find.byKey(_dialog), findsNothing);
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getBool('peers_bridge.tourDismissed'), isTrue);
    expect(prefs.containsKey('peers_bridge.onboardingDismissed'), isFalse);

    await tester.tap(find.text('open'));
    await tester.pumpAndSettle();
    expect(find.byKey(_dialog), findsNothing);

    await _pumpLauncher(tester, force: true);
    expect(find.byKey(_dialog), findsOneWidget);
    expect(find.text('1 / 4'), findsOneWidget);
  });

  testWidgets('done closes, calls onComplete once, does not persist skip', (
    tester,
  ) async {
    var completed = 0;
    await _pumpLauncher(tester, onComplete: () => completed++);
    for (var i = 0; i < 3; i++) {
      await _tap(tester, _next);
    }
    expect(completed, 0);
    await _tap(tester, _next);
    expect(find.byKey(_dialog), findsNothing);
    expect(completed, 1);
    expect(await isOnboardingTourDismissed(), isFalse);
  });

  testWidgets('barrier tap closes without persisting or completing', (
    tester,
  ) async {
    var completed = 0;
    await _pumpLauncher(tester, onComplete: () => completed++);
    await tester.tapAt(const Offset(4, 4));
    await tester.pumpAndSettle();
    expect(find.byKey(_dialog), findsNothing);
    expect(completed, 0);
    expect(await isOnboardingTourDismissed(), isFalse);
  });

  for (final (name, theme) in [
    ('light', buildLightTheme),
    ('dark', buildDarkTheme),
  ]) {
    for (final isKo in [true, false]) {
      testWidgets(
        'no overflow at 360x640@1.3x, buttons >= 48dp ($name, ${isKo ? 'KO' : 'EN'})',
        (tester) async {
          _useSmallPhone(tester);
          await _pumpLauncher(tester, isKo: isKo, theme: theme());
          for (var i = 0; i < 4; i++) {
            expect(tester.takeException(), isNull);
            for (final key in [_skip, _prev, _next]) {
              final size = tester.getSize(find.byKey(key));
              expect(size.height, greaterThanOrEqualTo(48));
              expect(size.width, greaterThanOrEqualTo(48));
            }
            if (i < 3) await _tap(tester, _next);
          }
        },
      );
    }
  }

  testWidgets('empty-bot banner tour hands off to Get Started, replay works', (
    tester,
  ) async {
    _useSmallPhone(tester);
    final controller = await _liveController(tester);
    await tester.pumpWidget(
      ListenableBuilder(
        listenable: controller,
        builder: (_, _) => MaterialApp(
          theme: buildLightTheme(),
          home: HomeShell(controller: controller),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    // Never auto-pops on launch.
    expect(find.byKey(_dialog), findsNothing);

    const tourBtn = ValueKey('home-empty-bot-tour-btn');
    expect(
      tester.getSize(find.byKey(tourBtn)).height,
      greaterThanOrEqualTo(48),
    );
    await _tap(tester, tourBtn);
    for (var i = 0; i < 4; i++) {
      await _tap(tester, _next);
    }
    expect(
      find.byKey(const ValueKey('get-started-checklist-section')),
      findsOneWidget,
    );

    const replay = ValueKey('get-started-replay-tour-btn');
    expect(tester.getSize(find.byKey(replay)).height, greaterThanOrEqualTo(48));
    await _tap(tester, replay);
    expect(find.text('1 / 4'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('checklist card replays a skipped tour and opens Get Started', (
    tester,
  ) async {
    SharedPreferences.setMockInitialValues({kTourDismissedPrefKey: true});
    _useSmallPhone(tester);
    final controller = await _liveController(tester);
    await tester.pumpWidget(
      MaterialApp(
        theme: buildDarkTheme(),
        home: Scaffold(body: HubsTab(controller: controller)),
      ),
    );
    await tester.pumpAndSettle();

    const tourBtn = ValueKey('hubs-onboarding-tour-btn');
    await tester.scrollUntilVisible(
      find.byKey(tourBtn),
      200,
      scrollable: find.byType(Scrollable).first,
    );
    expect(
      tester.getSize(find.byKey(tourBtn)).height,
      greaterThanOrEqualTo(48),
    );
    await _tap(tester, tourBtn);
    for (var i = 0; i < 4; i++) {
      await _tap(tester, _next);
    }
    expect(
      find.byKey(const ValueKey('get-started-checklist-section')),
      findsOneWidget,
    );
    expect(tester.takeException(), isNull);
  });

  const spotlight = ValueKey('onboarding-tour-spotlight');

  Rect cutout(WidgetTester tester) =>
      (tester.widget<CustomPaint>(find.byKey(spotlight)).painter!
              as OnboardingSpotlightPainter)
          .targetRect;

  Future<void> pumpShell(
    WidgetTester tester,
    HubController controller,
    ThemeData theme,
  ) async {
    await tester.pumpWidget(
      ListenableBuilder(
        listenable: controller,
        builder: (_, _) => MaterialApp(
          theme: theme,
          home: HomeShell(controller: controller),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  // Stop order: board, chats, inbox (inside manage), first bot (manage).
  const stopIcons = [
    KubaiIconName.board,
    KubaiIconName.chat,
    KubaiIconName.tune,
    KubaiIconName.tune,
  ];

  Finder navIcon(Type nav, KubaiIconName name) => find.descendant(
    of: find.byType(nav),
    matching: find.byWidgetPredicate(
      (w) => w is KubaiDuoIcon && w.name == name,
    ),
  );

  for (final (name, theme) in [
    ('light', buildLightTheme),
    ('dark', buildDarkTheme),
  ]) {
    testWidgets('spotlights real bottom tabs at 360x640@1.3x ($name)', (
      tester,
    ) async {
      _useSmallPhone(tester);
      final controller = await _liveController(tester);
      await pumpShell(tester, controller, theme());
      await _tap(tester, const ValueKey('home-empty-bot-tour-btn'));

      const viewport = Rect.fromLTWH(0, 0, 360, 640);
      for (var i = 0; i < 4; i++) {
        expect(tester.takeException(), isNull);
        final target = cutout(tester);
        final icon = tester.getRect(navIcon(NavigationBar, stopIcons[i]));
        final callout = tester.getRect(find.byKey(_dialog));
        // ignore: avoid_print
        print(
          '[$name] stop ${i + 1}: icon=$icon cutout=$target '
          'callout=$callout',
        );
        expect((target.center - icon.center).distance, lessThan(0.5));
        expect(target.contains(icon.topLeft), isTrue);
        expect(callout.bottom, lessThanOrEqualTo(target.top - 12));
        expect(callout.left, greaterThanOrEqualTo(viewport.left + 12));
        expect(callout.top, greaterThanOrEqualTo(viewport.top + 12));
        expect(callout.right, lessThanOrEqualTo(viewport.right - 12));
        for (final key in [_skip, _prev, _next]) {
          expect(
            tester.getSize(find.byKey(key)).height,
            greaterThanOrEqualTo(48),
          );
        }
        if (i < 3) await _tap(tester, _next);
      }

      // Tapping the backdrop closes without persisting.
      await tester.tapAt(const Offset(4, 4));
      await tester.pumpAndSettle();
      expect(find.byKey(_dialog), findsNothing);
      expect(await isOnboardingTourDismissed(), isFalse);
    });
  }

  testWidgets('spotlight sits beside the rail and follows a resize', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1000, 700);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);
    final controller = await _liveController(tester);
    await pumpShell(tester, controller, buildLightTheme());
    await _tap(tester, const ValueKey('home-empty-bot-tour-btn'));

    for (var i = 0; i < 4; i++) {
      final target = cutout(tester);
      final icon = tester.getRect(navIcon(NavigationRail, stopIcons[i]));
      final callout = tester.getRect(find.byKey(_dialog));
      // ignore: avoid_print
      print('[rail] stop ${i + 1}: cutout=$target callout=$callout');
      expect((target.center - icon.center).distance, lessThan(0.5));
      expect(callout.left, greaterThanOrEqualTo(target.right + 12));
      expect(callout.bottom, lessThanOrEqualTo(700 - 12));
      if (i < 3) await _tap(tester, _next);
    }

    tester.view.physicalSize = const Size(400, 800);
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    final icon = tester.getRect(navIcon(NavigationBar, KubaiIconName.tune));
    expect((cutout(tester).center - icon.center).distance, lessThan(0.5));
  });

  testWidgets('replay button under HomeShell anchors to the tabs', (
    tester,
  ) async {
    _useSmallPhone(tester);
    final controller = await _liveController(tester);
    await pumpShell(tester, controller, buildDarkTheme());
    await tester.tap(find.byTooltip('봇·설정'));
    await tester.pumpAndSettle();

    const tourBtn = ValueKey('hubs-onboarding-tour-btn');
    await tester.scrollUntilVisible(
      find.byKey(tourBtn),
      200,
      scrollable: find
          .descendant(
            of: find.byType(HubsTab),
            matching: find.byType(Scrollable),
          )
          .first,
    );
    await _tap(tester, tourBtn);
    expect(find.byKey(spotlight), findsOneWidget);
    final icon = tester.getRect(navIcon(NavigationBar, KubaiIconName.board));
    expect((cutout(tester).center - icon.center).distance, lessThan(0.5));
    expect(tester.takeException(), isNull);
  });

  testWidgets('inbox path named in stop 3 copy exists', (tester) async {
    _useSmallPhone(tester);
    final controller = await _liveController(tester);
    await pumpShell(tester, controller, buildLightTheme());
    await tester.tap(find.byTooltip('봇·설정'));
    await tester.pumpAndSettle();

    const row = ValueKey('home-more-ceo-inbox-btn');
    await tester.scrollUntilVisible(
      find.byKey(row),
      200,
      scrollable: find
          .descendant(
            of: find.byType(HubsTab),
            matching: find.byType(Scrollable),
          )
          .first,
    );
    expect(find.text('빠른 동작'), findsOneWidget);
    expect(
      find.descendant(of: find.byKey(row), matching: find.text('인박스')),
      findsOneWidget,
    );
    await _tap(tester, row);
    final sheet = find.byKey(const ValueKey('ceo-inbox-sheet'));
    for (final label in ['인박스', '결정', '막힘', '회신', '활동']) {
      expect(
        find.descendant(of: sheet, matching: find.text(label)),
        findsOneWidget,
      );
    }
    expect(tester.takeException(), isNull);
  });

  test('skip flag is part of the UI preference backup', () {
    expect(kBackupAllowlistedPrefKeys, contains(kTourDismissedPrefKey));
  });
}
