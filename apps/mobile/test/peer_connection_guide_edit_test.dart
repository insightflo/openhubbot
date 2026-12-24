import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/peers_tab.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Regression tests for #279: the connection guide row must be reachable for
/// EXISTING bots (openbot / web / api / webhook), not only bots that still
/// need MCP setup, and `_EditPeerSheet` must offer a guide hand-over button
/// because server PATCH only edits name/summary/tag/voice.
List<Map<String, dynamic>> _snapshotPeers() => [
  {'id': 'operator', 'alias': 'Operator', 'role': 'human', 'status': 'online'},
  {
    'id': 'host-herdr',
    'alias': 'Herdr-Mac',
    'role': 'peer',
    'kind': 'openbot-host',
    'status': 'online',
    'agents': [
      {'id': 'cli-host', 'name': 'Mac Runtime Lead'},
    ],
  },
  {
    'id': 'mac-openbot',
    'alias': 'Mac OpenBot',
    'role': 'openbot',
    'kind': 'openbot',
    'status': 'online',
  },
  {
    'id': 'muse-web',
    'alias': 'Muse',
    'role': 'muse',
    'kind': 'service',
    'status': 'online',
    'service_config': {
      'adapter': 'web',
      'provider': 'muse',
      'endpoint': 'https://muse.example.test/',
      'cloud_connected': true,
    },
  },
];

Future<HubController> _createController({
  AppLanguage language = AppLanguage.ko,
  List<Map<String, dynamic>>? peers,
}) async {
  SharedPreferences.setMockInitialValues({
    'peers_bridge.lang': language == AppLanguage.en ? 'en' : 'ko',
  });
  final peerList = peers ?? _snapshotPeers();
  final mock = MockClient((req) async {
    final path = req.url.path;
    if (path.endsWith('/api/snapshot')) {
      return http.Response(
        jsonEncode({
          'peers': peerList,
          'rooms': const [],
          'recent_messages': const [],
          'tasks': const [],
          'task_counts': const {},
          'approvals': const [],
        }),
        200,
        headers: {'content-type': 'application/json'},
      );
    }
    if (path.endsWith('/api/stream')) {
      return http.Response(': ok\n\n', 200);
    }
    return http.Response(
      '{}',
      200,
      headers: {'content-type': 'application/json'},
    );
  });

  final controller = HubController(
    enableNotifications: false,
    clientFactory: (profile) => HubApiClient(
      baseUrl: profile.url,
      token: profile.token,
      httpClient: mock,
    ),
    standaloneUpdateFetcher: (_) async => null,
    defaultLanguage: language,
  );
  await controller.init();
  await controller.addAndActivateHub(
    url: 'https://hub.example.test',
    token: '',
    name: 'Guide Hub',
  );
  return controller;
}

Future<void> _pumpPeersTab(
  WidgetTester tester,
  HubController controller, {
  double textScale = 1.0,
  Brightness brightness = Brightness.dark,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      theme: brightness == Brightness.dark
          ? buildDarkTheme()
          : buildLightTheme(),
      builder: textScale == 1.0
          ? null
          : (context, child) => MediaQuery(
              data: MediaQuery.of(
                context,
              ).copyWith(textScaler: TextScaler.linear(textScale)),
              child: child!,
            ),
      home: AnimatedBuilder(
        animation: controller,
        builder: (_, _) => PeersTab(controller: controller),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

Future<void> _openQuickSheet(WidgetTester tester, String peerId) async {
  final card = find.byKey(ValueKey('peer-card-$peerId'));
  await tester.ensureVisible(card);
  await tester.pumpAndSettle();
  await tester.tap(card);
  await tester.pumpAndSettle();
}

Future<void> _popSheet(WidgetTester tester, String sheetKey) async {
  Navigator.of(tester.element(find.byKey(ValueKey(sheetKey)))).pop();
  await tester.pumpAndSettle();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('PeerInfo connection-guide gate (#279)', () {
    test('gate is !isHuman && !isHost, independent of needsMcpSetup', () {
      final openbotBot = PeerInfo.fromJson({
        'id': 'mac-openbot',
        'alias': 'Mac OpenBot',
        'role': 'openbot',
        'kind': 'openbot',
        'status': 'online',
      });
      // Previously gated out by needsMcpSetup — must now expose the guide.
      expect(openbotBot.needsMcpSetup, isFalse);
      expect(!openbotBot.isHuman && !openbotBot.isHost, isTrue);

      final webBot = PeerInfo.fromJson({
        'id': 'muse',
        'alias': 'Muse',
        'role': 'muse',
        'kind': 'service',
        'status': 'online',
        'service_config': {
          'adapter': 'web',
          'provider': 'muse',
          'cloud_connected': true,
        },
      });
      expect(webBot.needsMcpSetup, isFalse);
      expect(!webBot.isHuman && !webBot.isHost, isTrue);

      final human = PeerInfo.fromJson({
        'id': 'operator',
        'alias': 'Operator',
        'role': 'human',
        'status': 'online',
      });
      expect(human.isHuman, isTrue);

      final host = PeerInfo.fromJson({
        'id': 'host-herdr',
        'alias': 'Herdr-Mac',
        'role': 'peer',
        'kind': 'openbot-host',
        'status': 'online',
      });
      expect(host.isHost, isTrue);
    });
  });

  group('PeersTab quick-action sheet guide row (#279)', () {
    testWidgets(
      'existing openbot and web bots show the guide row with updated labels; human hides it (KO)',
      (tester) async {
        final controller = await _createController();
        addTearDown(controller.dispose);
        await _pumpPeersTab(tester, controller);

        // Existing openbot bot (needsMcpSetup == false) shows the guide row.
        await _openQuickSheet(tester, 'mac-openbot');
        expect(
          find.byKey(const ValueKey('peer-mcp-mac-openbot')),
          findsOneWidget,
        );
        expect(find.text('연결 방식 · 재연결 가이드'), findsOneWidget);
        expect(find.text('앱봇 · 클라우드 · PC(OpenBot/CLI) · MCP'), findsOneWidget);
        expect(find.byTooltip('연결 방식 · 재연결 가이드'), findsOneWidget);
        await _popSheet(tester, 'peer-quick-action-sheet-mac-openbot');

        // Existing direct web-service bot also shows the guide row.
        await _openQuickSheet(tester, 'muse-web');
        expect(find.byKey(const ValueKey('peer-mcp-muse-web')), findsOneWidget);
        await _popSheet(tester, 'peer-quick-action-sheet-muse-web');

        // Human peers never enter the bot list, so the guide row stays
        // unreachable for them.
        expect(find.byKey(const ValueKey('peer-card-operator')), findsNothing);
        expect(find.byKey(const ValueKey('peer-mcp-operator')), findsNothing);

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
    );

    testWidgets('guide row labels keep EN parity', (tester) async {
      final controller = await _createController(language: AppLanguage.en);
      addTearDown(controller.dispose);
      await _pumpPeersTab(tester, controller);

      await _openQuickSheet(tester, 'mac-openbot');
      expect(
        find.byKey(const ValueKey('peer-mcp-mac-openbot')),
        findsOneWidget,
      );
      expect(find.text('Connection mode & reconnect guide'), findsOneWidget);
      expect(
        find.text('App bot · Cloud · PC (OpenBot/CLI) · MCP'),
        findsOneWidget,
      );
      expect(
        find.byTooltip('Connection mode & reconnect guide'),
        findsOneWidget,
      );
      await _popSheet(tester, 'peer-quick-action-sheet-mac-openbot');

      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
    });
  });

  group('_EditPeerSheet connection-guide hand-over (#279)', () {
    testWidgets(
      'bot edit sheet shows the guide button; tapping closes the edit sheet and opens the connection guide',
      (tester) async {
        final controller = await _createController();
        addTearDown(controller.dispose);
        await _pumpPeersTab(tester, controller);

        // Open the bot edit sheet from the quick-action sheet.
        await _openQuickSheet(tester, 'mac-openbot');
        final editRow = find.byKey(
          const ValueKey('peer-quick-edit-mac-openbot'),
        );
        await tester.ensureVisible(editRow);
        await tester.pumpAndSettle();
        await tester.tap(editRow);
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('edit-peer-alias-field')),
          findsOneWidget,
        );
        final guideBtn = find.byKey(
          const ValueKey('edit-peer-connection-guide-btn'),
        );
        expect(guideBtn, findsOneWidget);
        // 48dp minimum touch target.
        expect(tester.getSize(guideBtn).height, greaterThanOrEqualTo(48));
        // Helper note explains transport switching vs server PATCH scope.
        expect(
          find.textContaining('여기 수정(서버 PATCH)은 이름·설명·태그·목소리만 반영됩니다.'),
          findsOneWidget,
        );

        await tester.ensureVisible(guideBtn);
        await tester.pumpAndSettle();
        await tester.tap(guideBtn);
        await tester.pumpAndSettle();

        // Edit sheet closed and the connection guide sheet opened.
        expect(
          find.byKey(const ValueKey('edit-peer-alias-field')),
          findsNothing,
        );
        expect(find.textContaining('Mac OpenBot 연결하기'), findsOneWidget);

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
    );

    testWidgets('host edit sheet hides the connection-guide button', (
      tester,
    ) async {
      final controller = await _createController();
      addTearDown(controller.dispose);
      await _pumpPeersTab(tester, controller);

      // Host header edit button opens the host edit sheet (no guide button).
      final hostEditBtn = find.byKey(const ValueKey('peer-edit-host-herdr'));
      await tester.ensureVisible(hostEditBtn);
      await tester.pumpAndSettle();
      await tester.tap(hostEditBtn);
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('edit-peer-alias-field')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('edit-peer-connection-guide-btn')),
        findsNothing,
      );
      await _popSheet(tester, 'edit-peer-save-btn');

      // Humans are not listed as bots, so they never reach an edit sheet with
      // the guide button either.
      expect(find.byKey(const ValueKey('peer-card-operator')), findsNothing);

      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump();
    });

    testWidgets(
      'guide row, edit sheet, and guide sheet render without overflow at 360x640 @1.3x',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(() {
          tester.view.resetPhysicalSize();
          tester.view.resetDevicePixelRatio();
        });

        final controller = await _createController();
        addTearDown(controller.dispose);
        await _pumpPeersTab(tester, controller, textScale: 1.3);
        expect(tester.takeException(), isNull);

        // Quick-action sheet with the guide row.
        await _openQuickSheet(tester, 'mac-openbot');
        expect(tester.takeException(), isNull);
        expect(
          find.byKey(const ValueKey('peer-mcp-mac-openbot')),
          findsOneWidget,
        );

        // Edit sheet with the helper note + guide button.
        final editRow = find.byKey(
          const ValueKey('peer-quick-edit-mac-openbot'),
        );
        await tester.ensureVisible(editRow);
        await tester.pumpAndSettle();
        await tester.tap(editRow);
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
        final guideBtn = find.byKey(
          const ValueKey('edit-peer-connection-guide-btn'),
        );
        expect(guideBtn, findsOneWidget);

        // Guide sheet itself.
        await tester.ensureVisible(guideBtn);
        await tester.pumpAndSettle();
        await tester.tap(guideBtn);
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
        expect(find.textContaining('Mac OpenBot 연결하기'), findsOneWidget);

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
    );
  });
}
