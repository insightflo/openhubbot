import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/screens/home_shell.dart';
import 'package:peers_bridge_mobile/screens/hubs_tab.dart';
import 'package:peers_bridge_mobile/screens/manage_tab.dart';
import 'package:peers_bridge_mobile/screens/peers_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

import 'home_shell_sheet_nav.dart';

double _contrastRatio(Color fg, Color bg) {
  final l1 = fg.computeLuminance();
  final l2 = bg.computeLuminance();
  final lighter = math.max(l1, l2);
  final darker = math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

class _ProgressiveHarness {
  _ProgressiveHarness({
    this.pendingApprovalsCount = 0,
    this.inboxTotalAction = 0,
    this.snapshotError = false,
    this.outdatedApp = false,
  });

  final int pendingApprovalsCount;
  final int inboxTotalAction;
  final bool snapshotError;
  final bool outdatedApp;

  Future<HubController> createController({
    AppLanguage language = AppLanguage.ko,
    Map<String, Object> initialPrefs = const {},
  }) async {
    SharedPreferences.setMockInitialValues(initialPrefs);

    final approvals = List<Map<String, dynamic>>.generate(
      pendingApprovalsCount,
      (i) => {
        'id': 800 + i,
        'title': 'Approval #${i + 1}',
        'summary': 'Need sign-off',
        'requester_id': 'bot1',
        'requester_alias': 'AlphaBot',
        'source_room_id': 'direct:bot1',
        'source_message_id': 901,
        'status': 'pending',
        'created_at': '2026-12-17T01:00:00Z',
      },
    );

    final mock = MockClient((req) async {
      final path = req.url.path;
      if (req.method == 'GET' && path.endsWith('/api/version')) {
        return http.Response(
          jsonEncode({
            'server_version': '0.2.0',
            'app_version': '0.1.9',
            'latest_release': {
              'tag': 'v0.2.0',
              'version': '0.2.0',
              'download_url': 'https://example.invalid/release',
            },
            'app_update_available': outdatedApp,
            'server_update_available': outdatedApp,
            'self_update_enabled': false,
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      if (req.method == 'GET' && path.endsWith('/api/inbox')) {
        return http.Response(
          jsonEncode({
            'ok': true,
            'generated_at': '2026-12-17T02:00:00Z',
            'counts': {
              'decide': inboxTotalAction,
              'unblock': 0,
              'respond': 0,
              'activity': 0,
              'total_action': inboxTotalAction,
            },
            'decide': inboxTotalAction > 0
                ? [
                    {
                      'key': 'decide:800',
                      'id': 800,
                      'title': 'Approve rollout',
                      'summary': 'Production rollout',
                      'requester_id': 'bot1',
                      'requester_alias': 'AlphaBot',
                      'target_human_id': 'me1',
                      'room_id': 'direct:bot1',
                      'source_room_id': 'direct:bot1',
                      'options': ['Yes', 'No'],
                      'status': 'pending',
                      'source_room_label': 'AlphaBot',
                      'created_at': '2026-12-17T02:00:00Z',
                      'age_ms': 30000,
                    },
                  ]
                : <Map<String, dynamic>>[],
            'unblock': <Map<String, dynamic>>[],
            'respond': <Map<String, dynamic>>[],
            'activity': <Map<String, dynamic>>[],
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      if (req.method == 'GET' && path.endsWith('/api/approvals')) {
        return http.Response(
          jsonEncode({'approvals': approvals}),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      if (req.method == 'GET' && path.endsWith('/api/snapshot')) {
        if (snapshotError) {
          return http.Response('Unauthorized', 401);
        }
        return http.Response(
          jsonEncode({
            'peers': [
              {
                'id': 'me1',
                'alias': 'CEO',
                'role': 'human',
                'kind': 'human',
                'status': 'online',
              },
              {
                'id': 'bot1',
                'alias': 'AlphaBot',
                'role': 'assistant',
                'kind': 'bot',
                'status': 'online',
              },
              {
                'id': 'bot2',
                'alias': 'BetaBot',
                'role': 'assistant',
                'kind': 'bot',
                'status': 'offline',
              },
            ],
            'rooms': [
              {
                'id': 'room-ops',
                'name': 'Ops Room',
                'members': ['bot1', 'bot2'],
              },
            ],
            'recent_messages': [
              {
                'id': 901,
                'from_id': 'bot1',
                'from_alias': 'AlphaBot',
                'to_id': 'me1',
                'room_id': 'direct:bot1',
                'text': 'Ready for 3-tab check',
                'sent_at': '2026-12-17T01:00:00Z',
                'delivered': true,
              },
            ],
            'tasks': <Map<String, dynamic>>[],
            'task_counts': {
              'queued': 0,
              'in_progress': 0,
              'review': 0,
              'done': 0,
            },
            'approvals': approvals,
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      return http.Response(
        '{}',
        200,
        headers: {'content-type': 'application/json'},
      );
    });

    final controller = HubController(
      enableNotifications: false,
      defaultLanguage: language,
      appVersion: outdatedApp ? '0.1.9' : '0.2.0',
      clientFactory: (profile) => HubApiClient(
        baseUrl: profile.url,
        token: profile.token,
        httpClient: mock,
      ),
    );
    await controller.init();
    await controller.addAndActivateHub(
      name: 'Primary Hub',
      url: 'https://hub.example.test',
      token: 'tok',
    );
    if (outdatedApp) {
      await controller.checkForUpdates(refresh: true);
    }
    if (!snapshotError) {
      await controller.refreshInbox(silent: true);
    }
    return controller;
  }
}

Widget _wrapApp(
  HubController controller, {
  ThemeMode themeMode = ThemeMode.dark,
  double textScale = 1.0,
  int? initialTabIndex,
}) {
  return ListenableBuilder(
    listenable: controller,
    builder: (_, _) => MaterialApp(
      theme: buildLightTheme(),
      darkTheme: buildDarkTheme(),
      themeMode: themeMode,
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(
          context,
        ).copyWith(textScaler: TextScaler.linear(textScale)),
        child: child!,
      ),
      home: HomeShell(
        controller: controller,
        initialTabIndex: initialTabIndex,
      ),
    ),
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('HubController uiMode & defaultTabIndex 0..2 migration', () {
    test(
      'uiMode defaults to simple, persists across init & reloadPreferences, and is allowlisted for backup',
      () async {
        expect(kBackupAllowlistedPrefKeys, contains('peers_bridge.uiMode'));

        SharedPreferences.setMockInitialValues({});
        final c1 = HubController(enableNotifications: false);
        await c1.init();
        expect(c1.uiMode, HubUiMode.simple);
        expect(c1.isAdvancedMode, isFalse);

        await c1.setUiMode(HubUiMode.advanced);
        expect(c1.uiMode, HubUiMode.advanced);
        expect(c1.isAdvancedMode, isTrue);

        final prefs = await SharedPreferences.getInstance();
        expect(prefs.getString('peers_bridge.uiMode'), 'advanced');
        c1.dispose();

        final c2 = HubController(enableNotifications: false);
        await c2.init();
        expect(c2.uiMode, HubUiMode.advanced);
        expect(c2.isAdvancedMode, isTrue);

        // reloadPreferences picks up restored pref value.
        await prefs.setString('peers_bridge.uiMode', 'simple');
        await c2.reloadPreferences();
        expect(c2.uiMode, HubUiMode.simple);
        expect(c2.isAdvancedMode, isFalse);
        c2.dispose();
      },
    );

    test(
      'legacy persisted defaultTabIndex 3 and out-of-range 99 clamp safely to 2 across init, setter, and reloadPreferences',
      () async {
        SharedPreferences.setMockInitialValues({'peers_bridge.defaultTab': 3});
        final c = HubController(enableNotifications: false);
        await c.init();
        expect(c.defaultTabIndex, 2);

        await c.setDefaultTabIndex(99);
        expect(c.defaultTabIndex, 2);
        await c.setDefaultTabIndex(3);
        expect(c.defaultTabIndex, 2);

        final prefs = await SharedPreferences.getInstance();
        await prefs.setInt('peers_bridge.defaultTab', 3);
        await c.reloadPreferences();
        expect(c.defaultTabIndex, 2);
        c.dispose();
      },
    );
  });

  group('3-tab NavigationBar, unified ManageTab & >= 48dp targets', () {
    testWidgets(
      'NavigationBar has 3 destinations, ManageTab renders HubsTab directly with no segment switcher, >= 48dp bot strip targets, offline grayscale and zero overflow at 360x640@1.3x',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        for (final lang in [AppLanguage.ko, AppLanguage.en]) {
          for (final mode in [ThemeMode.dark, ThemeMode.light]) {
            final harness = _ProgressiveHarness(pendingApprovalsCount: 2);
            final controller = await harness.createController(language: lang);

            await tester.pumpWidget(
              _wrapApp(
                controller,
                themeMode: mode,
                textScale: 1.3,
                initialTabIndex: 3, // legacy index clamps safely to 2
              ),
            );
            await tester.pumpAndSettle();

            final navBar = tester.widget<NavigationBar>(
              find.byType(NavigationBar),
            );
            expect(navBar.destinations.length, 3);
            expect(navBar.selectedIndex, 2);
            expect(find.byType(ManageTab), findsOneWidget);

            // Manage tab badge shows pending approvals count with WCAG AA contrast.
            final navBadges = tester.widgetList<Badge>(
              find.descendant(
                of: find.byType(NavigationBar),
                matching: find.byType(Badge),
              ),
            );
            expect(navBadges.length, 3);
            for (final badge in navBadges) {
              expect(badge.backgroundColor, isNotNull);
              expect(badge.textColor, isNotNull);
              expect(
                _contrastRatio(badge.textColor!, badge.backgroundColor!),
                greaterThanOrEqualTo(4.5),
              );
            }

            // Retired top segment switcher is gone; Manage renders HubsTab
            // directly and never mounts PeersTab in the shell.
            expect(find.byKey(const Key('manage-segment-bar')), findsNothing);
            expect(
              find.byKey(const Key('manage-segment-bots-btn')),
              findsNothing,
            );
            expect(
              find.byKey(const Key('manage-segment-hubs-btn')),
              findsNothing,
            );
            expect(find.byType(HubsTab), findsOneWidget);
            expect(find.byType(PeersTab), findsNothing);

            // Unified bot strip entry points are strictly >= 48x48dp.
            final addBotBtn = find.byKey(const Key('hubs-add-bot-btn'));
            expect(addBotBtn, findsOneWidget);
            expect(
              tester.getSize(addBotBtn).width,
              greaterThanOrEqualTo(48),
            );
            expect(
              tester.getSize(addBotBtn).height,
              greaterThanOrEqualTo(48),
            );
            for (final key in const <Key>[
              ValueKey('hubs-connected-avatar-bot1'),
              ValueKey('hubs-connected-avatar-bot2'),
            ]) {
              final avatar = find.byKey(key);
              expect(avatar, findsOneWidget);
              expect(tester.getSize(avatar).width, greaterThanOrEqualTo(48));
              expect(tester.getSize(avatar).height, greaterThanOrEqualTo(48));
            }

            // Offline bot avatar renders in grayscale; online bot stays full color.
            expect(
              find.byKey(const ValueKey('hubs-connected-avatar-grayscale-bot2')),
              findsOneWidget,
            );
            expect(
              find.byKey(const ValueKey('hubs-connected-avatar-grayscale-bot1')),
              findsNothing,
            );

            expect(
              tester.takeException(),
              isNull,
              reason: 'ManageTab renders HubsTab directly ($lang, $mode)',
            );

            await tester.pumpWidget(const SizedBox.shrink());
            await tester.pumpAndSettle();
            controller.dispose();
          }
        }
      },
    );

    testWidgets(
      'NavigationBar & NavigationRail badges keep explicit WCAG AA colors even when hidden (pendingApprovals == 0)',
      (tester) async {
        for (final size in const [Size(390, 844), Size(1024, 768)]) {
          tester.view.physicalSize = size;
          tester.view.devicePixelRatio = 1.0;

          final harness = _ProgressiveHarness(pendingApprovalsCount: 0);
          final controller = await harness.createController();

          await tester.pumpWidget(_wrapApp(controller, themeMode: ThemeMode.dark));
          await tester.pumpAndSettle();

          final isWide = size.width >= kTabletRailBreakpoint;
          final navFinder = isWide
              ? find.byType(NavigationRail)
              : find.byType(NavigationBar);
          expect(navFinder, findsOneWidget);

          final badges = tester.widgetList<Badge>(
            find.descendant(of: navFinder, matching: find.byType(Badge)),
          );
          expect(badges.length, 3);
          for (final b in badges) {
            expect(b.backgroundColor, isNotNull);
            expect(b.textColor, isNotNull);
            expect(
              _contrastRatio(b.textColor!, b.backgroundColor!),
              greaterThanOrEqualTo(4.5),
            );
          }

          await tester.pumpWidget(const SizedBox.shrink());
          await tester.pumpAndSettle();
          controller.dispose();
        }
        addTearDown(tester.view.reset);
      },
    );
  });

  group('Deep-links route to ManageTab / HubsTab', () {
    testWidgets(
      'hub-switcher-manage-btn opens tab 2 rendering HubsTab directly',
      (tester) async {
        final harness = _ProgressiveHarness();
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await tester.pumpWidget(_wrapApp(controller));
        await tester.pumpAndSettle();

        expect(
          tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
          0,
        );

        await tester.tap(find.byKey(const ValueKey('home-hub-switcher-btn')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('hub-switcher-manage-btn')));
        await tester.pumpAndSettle();

        expect(
          tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
          2,
        );
        expect(find.byType(HubsTab), findsOneWidget);
        expect(find.byType(PeersTab), findsNothing);
      },
    );

    testWidgets(
      '_UpdateBanner.onOpenHubTab opens tab 2 rendering HubsTab directly',
      (tester) async {
        final harness = _ProgressiveHarness(outdatedApp: true);
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await tester.pumpWidget(_wrapApp(controller));
        await tester.pumpAndSettle();

        expect(find.text('허브 탭'), findsOneWidget);
        await tester.tap(find.text('허브 탭'));
        await tester.pumpAndSettle();

        expect(
          tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
          2,
        );
        expect(find.byType(HubsTab), findsOneWidget);
        expect(find.byType(PeersTab), findsNothing);
      },
    );

    testWidgets(
      '_ConnectionErrorBanner.onOpenHubSettings opens tab 2 rendering HubsTab directly',
      (tester) async {
        final harness = _ProgressiveHarness(snapshotError: true);
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await tester.pumpWidget(_wrapApp(controller));
        await tester.pumpAndSettle();

        expect(find.text('허브 설정'), findsOneWidget);
        await tester.tap(find.text('허브 설정'));
        await tester.pumpAndSettle();

        expect(
          tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
          2,
        );
        expect(find.byType(HubsTab), findsOneWidget);
        expect(find.byType(PeersTab), findsNothing);
      },
    );
  });

  group('Contextual Zero-State CEO Inbox & uiMode toggles', () {
    testWidgets(
      'AppBar inbox shortcut is retired while the Hubs workspace CEO inbox row stays 1-tap in both ui modes',
      (tester) async {
        final harness = _ProgressiveHarness(inboxTotalAction: 0);
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await tester.pumpWidget(_wrapApp(controller));
        await tester.pumpAndSettle();

        expect(controller.uiMode, HubUiMode.simple);
        expect(controller.inboxActionCount, 0);

        // AppBar omits the retired inbox shortcut and overflow menu, leaving search.
        expect(find.byKey(const Key('home-ceo-inbox-btn')), findsNothing);
        expect(find.byKey(const Key('home-global-search-btn')), findsOneWidget);
        expect(
          find.byKey(const ValueKey('home-more-menu-btn')),
          findsNothing,
        );

        // Hubs workspace -> Decision Inbox row opens CEO Inbox sheet directly.
        await openManageHubsTab(tester);
        final moreInboxRow = find.byKey(const Key('home-more-ceo-inbox-btn'));
        await revealHubsWorkspaceKey(
          tester,
          const Key('home-more-ceo-inbox-btn'),
        );
        expect(moreInboxRow, findsOneWidget);
        expect(tester.getSize(moreInboxRow).height, greaterThanOrEqualTo(48));

        await tester.tap(moreInboxRow);
        await tester.pumpAndSettle();
        expect(find.byKey(const Key('ceo-inbox-sheet')), findsOneWidget);
        await tester.tap(find.byKey(const Key('ceo-inbox-close-btn')));
        await tester.pumpAndSettle();

        // Toggle Advanced Tools ON from Hubs workspace: the mode flips but the
        // retired AppBar inbox shortcut must NOT come back.
        final hubsToggle = find.byKey(const Key('hubs-ui-mode-toggle'));
        await revealHubsWorkspaceKey(
          tester,
          const Key('hubs-ui-mode-toggle'),
        );
        expect(hubsToggle, findsOneWidget);
        expect(tester.getSize(hubsToggle).height, greaterThanOrEqualTo(48));
        await tester.tap(hubsToggle);
        await tester.pumpAndSettle();
        expect(controller.isAdvancedMode, isTrue);
        expect(find.byKey(const Key('home-ceo-inbox-btn')), findsNothing);
        expect(find.byKey(const Key('home-global-search-btn')), findsOneWidget);

        // Toggle Advanced Tools OFF from the same Hubs workspace control.
        await revealHubsWorkspaceKey(
          tester,
          const Key('hubs-ui-mode-toggle'),
        );
        await tester.tap(hubsToggle);
        await tester.pumpAndSettle();

        expect(controller.isAdvancedMode, isFalse);
        expect(find.byKey(const Key('home-ceo-inbox-btn')), findsNothing);
      },
    );

    testWidgets(
      'AppBar stays free of the inbox shortcut even when inboxActionCount > 0',
      (tester) async {
        final harness = _ProgressiveHarness(inboxTotalAction: 3);
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await tester.pumpWidget(_wrapApp(controller));
        await tester.pumpAndSettle();

        expect(controller.uiMode, HubUiMode.simple);
        expect(controller.inboxActionCount, 3);
        // The top-right inbox button is removed for good; search remains.
        expect(find.byKey(const Key('home-ceo-inbox-btn')), findsNothing);
        expect(find.byKey(const Key('home-global-search-btn')), findsOneWidget);
      },
    );
  });
}
