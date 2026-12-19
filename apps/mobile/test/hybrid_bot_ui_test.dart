import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/screens/home_shell.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

import 'home_shell_sheet_nav.dart';

/// Gate 2 — Hybrid Bot-First UI: the face-only live bots presence rail was
/// removed per CEO feedback (the name-labeled chat list is enough); the
/// compact `확인 필요` 1-tap approval card and the cute/clean menu polish on
/// HomeShell + ManageTab remain. Every scenario runs at the 360x640 gateway
/// viewport with 1.3x text scale.

const double _kViewportWidth = 360;
const double _kViewportHeight = 640;

class _FlutterErrorTrap {
  final List<FlutterErrorDetails> errors = <FlutterErrorDetails>[];
  FlutterExceptionHandler? _previous;

  void install() {
    _previous = FlutterError.onError;
    FlutterError.onError = errors.add;
  }

  void restore() {
    FlutterError.onError = _previous;
  }

  void expectClean(String state) {
    expect(
      errors,
      isEmpty,
      reason: 'FlutterError in $state: ${errors.join('\n')}',
    );
  }
}

void _setViewport(WidgetTester tester) {
  tester.view.physicalSize = const Size(_kViewportWidth, _kViewportHeight);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.reset);
}

Widget _wrapScaled(Widget child, ThemeMode themeMode) {
  return MaterialApp(
    theme: buildLightTheme(),
    darkTheme: buildDarkTheme(),
    themeMode: themeMode,
    builder: (context, child) => MediaQuery(
      data: MediaQuery.of(
        context,
      ).copyWith(textScaler: const TextScaler.linear(1.3)),
      child: child!,
    ),
    home: child,
  );
}

Future<HubController> _demoController({required bool korean}) async {
  SharedPreferences.setMockInitialValues({});
  final client = DemoHubApiClient(korean: korean, replyDelay: Duration.zero);
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: korean ? AppLanguage.ko : AppLanguage.en,
    clientFactory: (_) => client,
  );
  addTearDown(controller.dispose);
  await controller.init();
  await controller.enterDemoMode();
  return controller;
}

/// Minimal live hub with a single human peer, no HubBot, no bots, no tasks,
/// and no approvals — the "nothing needs attention" baseline.
class _EmptyHubFake {
  final List<StreamController<List<int>>> _sse = [];

  http.StreamedResponse _json(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
      await bodyStream.bytesToString();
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
        });
      }
      if (p == '/api/messages' && req.method == 'GET') {
        return _json({'messages': const [], 'has_more': false});
      }
      if (p == '/api/version') {
        return _json({
          'server_version': '0.0.0-test',
          'app_version': '0.0.0-test',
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

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Hybrid bot-first — face-only live bots rail removed', () {
    testWidgets(
      'ChatsTab no longer renders the face-only live bots rail (CEO feedback)',
      (tester) async {
        final controller = await _demoController(korean: true);
        _setViewport(tester);
        final trap = _FlutterErrorTrap()..install();
        try {
          await tester.pumpWidget(
            _wrapScaled(ChatsTab(controller: controller), ThemeMode.light),
          );
          await tester.pumpAndSettle();

          expect(
            find.byKey(const ValueKey('chats-live-bots-rail')),
            findsNothing,
            reason: 'face-only live bots rail should be removed',
          );
          for (final id in const ['hubbot', 'scout', 'builder', 'reviewer']) {
            expect(
              find.byKey(ValueKey('chats-live-bot-$id')),
              findsNothing,
              reason: 'rail item $id should be removed',
            );
          }
          trap.expectClean('chats live bots rail removed');
          expect(tester.takeException(), isNull);
        } finally {
          trap.restore();
        }
      },
    );
  });

  group('Hybrid bot-first — KakaoTalk-style per-room 확인 필요 badges', () {
    testWidgets(
      'removes the bulky quick card and badges the mapped approval/review room',
      (tester) async {
        final controller = await _demoController(korean: true);
        _setViewport(tester);
        final trap = _FlutterErrorTrap()..install();
        try {
          await tester.pumpWidget(
            _wrapScaled(ChatsTab(controller: controller), ThemeMode.light),
          );
          await tester.pumpAndSettle();

          expect(
            find.byKey(const ValueKey('chats-quick-approval-card')),
            findsNothing,
            reason: 'the top yellow quick-attention card should be removed',
          );
          expect(
            find.byKey(const ValueKey('chats-quick-approval-action-btn')),
            findsNothing,
          );

          final launchRow = find.byKey(
            const ValueKey('chat-room-row-grp:launch'),
          );
          final scoutRow = find.byKey(
            const ValueKey('chat-room-row-direct:scout'),
          );
          expect(launchRow, findsOneWidget);
          expect(scoutRow, findsOneWidget);
          expect(
            find.byKey(const ValueKey('chat-needs-you-badge-grp:launch')),
            findsOneWidget,
          );
          expect(
            find.descendant(of: launchRow, matching: find.text('확인 필요')),
            findsOneWidget,
          );

          // The demo approval's source room and review task both map to
          // grp:launch, so that room outranks direct:scout's unread-only row.
          expect(
            tester.getTopLeft(launchRow).dy,
            lessThan(tester.getTopLeft(scoutRow).dy),
          );
          trap.expectClean('chats per-room attention badges initial');

          await tester.tap(launchRow);
          await tester.pumpAndSettle();
          final room = find.byType(ChatRoomScreen);
          expect(room, findsOneWidget);
          expect(tester.widget<ChatRoomScreen>(room).roomId, 'grp:launch');
          trap.expectClean('chats per-room attention badge tap-through');
          expect(tester.takeException(), isNull);
        } finally {
          trap.restore();
        }
      },
    );

    testWidgets('hides cleanly when nothing needs attention', (tester) async {
      final fake = _EmptyHubFake();
      SharedPreferences.setMockInitialValues({});
      final controller = HubController(
        enableNotifications: false,
        reconnectDelays: const [Duration(milliseconds: 20)],
        maxReconnectAttempts: 1,
        clientFactory: fake.buildClient,
      );
      addTearDown(controller.dispose);
      addTearDown(fake.dispose);
      await controller.init();
      await controller.addAndActivateHub(
        name: 'Empty Hub',
        url: 'http://localhost',
        token: 'tok',
      );

      _setViewport(tester);
      final trap = _FlutterErrorTrap()..install();
      try {
        await tester.pumpWidget(
          _wrapScaled(ChatsTab(controller: controller), ThemeMode.dark),
        );
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('chats-quick-approval-card')),
          findsNothing,
        );
        trap.expectClean('chats quick approval card hidden');
        expect(tester.takeException(), isNull);
      } finally {
        trap.restore();
      }
    });
  });

  group('Hybrid bot-first — 360px clean render (light+dark, KO+EN)', () {
    testWidgets('ChatsTab renders overflow-free in every combo', (
      tester,
    ) async {
      _setViewport(tester);
      final trap = _FlutterErrorTrap()..install();
      try {
        for (final korean in const [true, false]) {
          for (final themeMode in const [
            ThemeMode.light,
            ThemeMode.dark,
          ]) {
            final controller = await _demoController(korean: korean);
            await tester.pumpWidget(
              _wrapScaled(ChatsTab(controller: controller), themeMode),
            );
            await tester.pumpAndSettle();
            expect(
              find.byKey(const ValueKey('chats-live-bots-rail')),
              findsNothing,
            );
            expect(
              find.byKey(const ValueKey('chats-quick-approval-card')),
              findsNothing,
            );
            expect(
              find.byKey(const ValueKey('chat-needs-you-badge-grp:launch')),
              findsOneWidget,
            );
            trap.expectClean(
              'ChatsTab ${korean ? 'ko' : 'en'} ${themeMode.name}',
            );
            expect(tester.takeException(), isNull);
          }
        }
      } finally {
        trap.restore();
      }
    });

    testWidgets(
      'HomeShell + Manage tabs + More sheet tiles render overflow-free in every combo',
      (tester) async {
        _setViewport(tester);
        final trap = _FlutterErrorTrap()..install();
        try {
          for (final korean in const [true, false]) {
            for (final themeMode in const [
              ThemeMode.light,
              ThemeMode.dark,
            ]) {
              final controller = await _demoController(korean: korean);
              await tester.pumpWidget(
                _wrapScaled(
                  HomeShell(
                    key: ValueKey(
                      'hybrid-shell-${korean ? 'ko' : 'en'}-${themeMode.name}',
                    ),
                    controller: controller,
                    isPlayStoreBuild: false,
                  ),
                  themeMode,
                ),
              );
              await tester.pumpAndSettle();
              trap.expectClean(
                'HomeShell chats ${korean ? 'ko' : 'en'} ${themeMode.name}',
              );

              // Manage tab: pill segment bar + character-forward bot cards.
              await tester.tap(find.byIcon(Icons.smart_toy_outlined));
              await tester.pumpAndSettle();
              expect(
                find.byKey(const Key('manage-segment-bar')),
                findsOneWidget,
              );
              trap.expectClean(
                'HomeShell manage ${korean ? 'ko' : 'en'} ${themeMode.name}',
              );

              await tester.tap(
                find.byKey(const Key('manage-segment-hubs-btn')),
              );
              await tester.pumpAndSettle();
              trap.expectClean(
                'HomeShell hubs ${korean ? 'ko' : 'en'} ${themeMode.name}',
              );

              // Hubs workspace: soft rounded sheet-action tiles keep >=48dp targets.
              await openManageHubsTab(tester);
              for (final tileKey in const <Key>[
                Key('home-more-ceo-inbox-btn'),
                ValueKey('home-today-brief-btn'),
                ValueKey('home-command-sheet-btn'),
                Key('home-activity-btn'),
              ]) {
                await revealHubsWorkspaceKey(tester, tileKey);
                final tile = find.byKey(tileKey);
                expect(tile, findsOneWidget);
                final size = tester.getSize(tile);
                expect(
                  size.width,
                  greaterThanOrEqualTo(48),
                  reason: '$tileKey width=${size.width}',
                );
                expect(
                  size.height,
                  greaterThanOrEqualTo(48),
                  reason: '$tileKey height=${size.height}',
                );
              }
              trap.expectClean(
                'HomeShell workspace actions ${korean ? 'ko' : 'en'} ${themeMode.name}',
              );

              expect(tester.takeException(), isNull);
            }
          }
        } finally {
          trap.restore();
        }
      },
    );
  });
}
