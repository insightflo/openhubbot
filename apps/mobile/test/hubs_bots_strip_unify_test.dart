import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/screens/home_shell.dart';
import 'package:peers_bridge_mobile/screens/hubs_tab.dart';
import 'package:peers_bridge_mobile/screens/peers_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Luminance-only grayscale matrix used by the HubsTab connected-bots strip
/// to render offline bot avatars.
const List<double> kExpectedGrayscaleMatrix = <double>[
  0.2126, 0.7152, 0.0722, 0, 0, //
  0.2126, 0.7152, 0.0722, 0, 0, //
  0.2126, 0.7152, 0.0722, 0, 0, //
  0, 0, 0, 1, 0,
];

class _StripUnifyHarness {
  _StripUnifyHarness() {
    final now = DateTime.now().toUtc();
    final recentIso = now
        .subtract(const Duration(minutes: 10))
        .toIso8601String();
    peers = <Map<String, dynamic>>[
      {'id': 'me1', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
      {
        'id': 'bot1',
        'alias': 'AlphaBot',
        'role': 'openbot',
        'kind': 'openbot',
        'status': 'online',
        'activity': 'idle',
        'summary': 'Backend agent',
      },
      {
        'id': 'bot2',
        'alias': 'BetaBot',
        'role': 'openbot',
        'kind': 'openbot',
        'status': 'offline',
        'activity': 'idle',
        'summary': 'QA agent',
      },
    ];
    rooms = <Map<String, dynamic>>[
      {
        'id': 'room-ops',
        'name': 'Ops War Room',
        'members': ['bot1', 'bot2'],
      },
    ];
    hubbot = <String, dynamic>{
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
      'configured': true,
      'avatar_id': 'spark',
      'avatar_color': 'teal',
    };
    recentMessages = <Map<String, dynamic>>[
      {
        'id': 911,
        'from_id': 'bot1',
        'from_alias': 'AlphaBot',
        'to_id': 'me1',
        'room_id': 'direct:bot1',
        'text': 'Unread update from AlphaBot',
        'sent_at': recentIso,
        'delivered': false,
      },
    ];
  }

  late List<Map<String, dynamic>> peers;
  late List<Map<String, dynamic>> rooms;
  late Map<String, dynamic> hubbot;
  late List<Map<String, dynamic>> recentMessages;

  MockClient buildMockClient() {
    return MockClient((req) async {
      final path = req.url.path;
      if (req.method == 'GET' && path.endsWith('/api/snapshot')) {
        return http.Response(
          jsonEncode({
            'peers': peers,
            'rooms': rooms,
            'recent_messages': recentMessages,
            'tasks': const <Map<String, dynamic>>[],
            'task_counts': const <String, int>{},
            'approvals': const <Map<String, dynamic>>[],
            'pending_approvals_count': 0,
            'hubbot': hubbot,
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      if (req.method == 'GET' && path.endsWith('/api/messages')) {
        final rid = req.url.queryParameters['room_id'] ?? '';
        final msgs = recentMessages
            .where((m) => m['room_id'] == rid)
            .toList();
        return http.Response(
          jsonEncode({'messages': msgs, 'has_more': false}),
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
  }

  Future<HubController> createController() async {
    SharedPreferences.setMockInitialValues(const <String, Object>{});
    final mock = buildMockClient();
    final controller = HubController(
      clientFactory: (profile) => HubApiClient(
        baseUrl: profile.url,
        token: profile.token,
        httpClient: mock,
      ),
      enableNotifications: false,
      defaultLanguage: AppLanguage.en,
      maxReconnectAttempts: 0,
      reconnectDelays: const [Duration(milliseconds: 10)],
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
}

Future<void> _pumpShell(WidgetTester tester, HubController controller) async {
  await tester.pumpWidget(
    ListenableBuilder(
      listenable: controller,
      builder: (_, _) => MaterialApp(
        theme: buildLightTheme(),
        darkTheme: buildDarkTheme(),
        themeMode: ThemeMode.dark,
        home: HomeShell(controller: controller),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

Future<void> _openManageTab(WidgetTester tester) async {
  await tester.tap(find.byIcon(Icons.smart_toy_outlined));
  await tester.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('HubsTab bot strip unification (no top Bots|Hubs switcher)', () {
    testWidgets(
      'top manage-segment-bots-btn/manage-segment-hubs-btn switcher is absent and ManageTab renders HubsTab directly',
      (tester) async {
        final harness = _StripUnifyHarness();
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await _pumpShell(tester, controller);

        // Retired segmented switcher is fully gone from the Manage tab.
        expect(find.byKey(const Key('manage-segment-bar')), findsNothing);
        expect(find.byKey(const Key('manage-segment-bots-btn')), findsNothing);
        expect(find.byKey(const Key('manage-segment-hubs-btn')), findsNothing);

        await _openManageTab(tester);

        // HubsTab renders directly; PeersTab never mounts in the shell.
        expect(find.byType(HubsTab), findsOneWidget);
        expect(find.byType(PeersTab), findsNothing);
        expect(
          find.byKey(const ValueKey('hubs-connected-services-card')),
          findsOneWidget,
        );

        // hubbot stays pinned first in the strip.
        expect(
          find.byKey(const ValueKey('hubs-connected-avatar-hubbot')),
          findsOneWidget,
        );

        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'offline bot avatar in 연결된 봇 · 서비스 renders in grayscale ColorFiltered while online avatars stay in full color',
      (tester) async {
        final harness = _StripUnifyHarness();
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await _pumpShell(tester, controller);
        await _openManageTab(tester);

        // Offline bot2 is wrapped in a luminance grayscale ColorFiltered.
        final offlineGray = find.byKey(
          const ValueKey('hubs-connected-avatar-grayscale-bot2'),
        );
        expect(offlineGray, findsOneWidget);
        final filtered = tester.widget<ColorFiltered>(offlineGray);
        expect(
          filtered.colorFilter,
          const ColorFilter.matrix(kExpectedGrayscaleMatrix),
          reason: 'Offline avatars must use the luminance grayscale matrix.',
        );

        // Online bot1 and hubbot have no grayscale wrapper at all.
        expect(
          find.byKey(const ValueKey('hubs-connected-avatar-grayscale-bot1')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('hubs-connected-avatar-grayscale-hubbot')),
          findsNothing,
        );
        // No other ColorFiltered sneaks into the strip for online bots.
        final stripColorFilters = find.descendant(
          of: find.byKey(const ValueKey('hubs-connected-services-card')),
          matching: find.byType(ColorFiltered),
        );
        expect(stripColorFilters, findsOneWidget);

        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'tapping a peer bot avatar opens the full _PeerQuickActionSheet per-bot settings',
      (tester) async {
        final harness = _StripUnifyHarness();
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await _pumpShell(tester, controller);
        await _openManageTab(tester);

        final onlineAvatar = find.byKey(
          const ValueKey('hubs-connected-avatar-bot1'),
        );
        expect(onlineAvatar, findsOneWidget);
        expect(tester.getSize(onlineAvatar).width, greaterThanOrEqualTo(48));
        expect(tester.getSize(onlineAvatar).height, greaterThanOrEqualTo(48));

        await tester.tap(onlineAvatar);
        await tester.pumpAndSettle();

        // The full quick-action sheet (chat, mute, voice, avatar, MCP,
        // pause/wake, edit, delete, diagnostics, CLI daemons) is open.
        expect(
          find.byKey(const ValueKey('peer-quick-action-sheet-bot1')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('peer-quick-chat-bot1')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('peer-diagnostics-btn-bot1')),
          findsWidgets,
        );

        // Tapping the offline bot avatar opens its own sheet as well.
        Navigator.of(
          tester.element(find.byKey(const ValueKey('peer-quick-action-sheet-bot1'))),
        ).pop();
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('hubs-connected-avatar-bot2')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('peer-quick-action-sheet-bot2')),
          findsOneWidget,
        );

        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'tapping the header + icon (hubs-add-bot-btn) opens the _AddBotSheet registration form',
      (tester) async {
        final harness = _StripUnifyHarness();
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await _pumpShell(tester, controller);
        await _openManageTab(tester);

        final addBtn = find.byKey(const Key('hubs-add-bot-btn'));
        expect(addBtn, findsOneWidget);
        expect(tester.getSize(addBtn).width, greaterThanOrEqualTo(48));
        expect(tester.getSize(addBtn).height, greaterThanOrEqualTo(48));
        expect(
          find.byTooltip('Register Bot'),
          findsOneWidget,
          reason: '48dp+ target must expose the 새 봇 등록 tooltip.',
        );

        await tester.tap(addBtn);
        await tester.pumpAndSettle();

        expect(find.byKey(const ValueKey('add-bot-alias-field')), findsOneWidget);
        expect(tester.takeException(), isNull);

        // Close the sheet, then the dashed + tile opens the same sheet.
        Navigator.of(
          tester.element(find.byKey(const ValueKey('add-bot-alias-field'))),
        ).pop();
        await tester.pumpAndSettle();
        final dashedAdd = find.byKey(const ValueKey('hubs-connected-add-btn'));
        expect(dashedAdd, findsOneWidget);
        await tester.tap(dashedAdd);
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('add-bot-alias-field')), findsOneWidget);

        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'tapping the hubbot avatar opens the HubBot settings sheet',
      (tester) async {
        final harness = _StripUnifyHarness();
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await _pumpShell(tester, controller);
        await _openManageTab(tester);

        await tester.tap(
          find.byKey(const ValueKey('hubs-connected-avatar-hubbot')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('hubbot-settings-sheet')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
      },
    );
  });
}
