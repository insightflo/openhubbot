import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/board_tab.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

class _GoalHarness {
  _GoalHarness({
    required this.rooms,
    required this.tasks,
    this.language = AppLanguage.en,
  });

  final List<Map<String, dynamic>> rooms;
  final List<Map<String, dynamic>> tasks;
  final AppLanguage language;

  Map<String, int> _counts() {
    final counts = <String, int>{
      'queued': 0,
      'in_progress': 0,
      'review': 0,
      'done': 0,
    };
    for (final task in tasks) {
      final status = (task['status'] ?? 'queued').toString();
      final normalized = status == 'todo' ? 'queued' : status;
      counts[normalized] = (counts[normalized] ?? 0) + 1;
    }
    return counts;
  }

  Future<HubController> createController() async {
    SharedPreferences.setMockInitialValues(<String, Object>{
      'peers_bridge.language.v1': language == AppLanguage.ko ? 'ko' : 'en',
    });
    final mock = MockClient((req) async {
      final path = req.url.path;
      if (path.endsWith('/api/snapshot')) {
        return http.Response(
          jsonEncode(<String, dynamic>{
            'peers': <Map<String, dynamic>>[
              <String, dynamic>{
                'id': 'me1',
                'alias': 'CEO',
                'role': 'human',
                'status': 'online',
              },
              <String, dynamic>{
                'id': 'bot1',
                'alias': 'AlphaBot',
                'role': 'openbot',
                'status': 'online',
              },
            ],
            'rooms': rooms,
            'recent_messages': <Map<String, dynamic>>[],
            'tasks': tasks,
            'task_counts': _counts(),
          }),
          200,
          headers: <String, String>{'content-type': 'application/json'},
        );
      }
      if (req.method == 'GET' && path.endsWith('/api/messages')) {
        return http.Response(
          jsonEncode(<String, dynamic>{
            'messages': <Map<String, dynamic>>[],
            'has_more': false,
          }),
          200,
          headers: <String, String>{'content-type': 'application/json'},
        );
      }
      return http.Response(
        '{}',
        200,
        headers: <String, String>{'content-type': 'application/json'},
      );
    });

    final controller = HubController(
      enableNotifications: false,
      defaultLanguage: language,
      clientFactory: (profile) => HubApiClient(
        baseUrl: profile.url,
        token: profile.token,
        httpClient: mock,
      ),
    );
    await controller.init();
    await controller.addAndActivateHub(
      url: 'https://hub.example.test',
      token: 'tok',
      name: 'Goal Test Hub',
    );
    return controller;
  }
}

Map<String, dynamic> _room({
  required String id,
  required String name,
  List<int> childTaskIds = const <int>[],
  Map<String, dynamic>? goalSummary,
}) {
  return <String, dynamic>{
    'id': id,
    'name': name,
    'members': <String>['bot1'],
    'updated_at': '2026-12-18T09:00:00Z',
    'bot_relay': false,
    'child_task_ids': childTaskIds,
    'goal_summary': ?goalSummary,
  };
}

Map<String, dynamic> _task({
  required int id,
  required String title,
  String status = 'in_progress',
  String? roomId,
  String? parentRoomId,
  String latestUpdate = '',
  String updatedAt = '2026-12-18T09:00:00Z',
}) {
  return <String, dynamic>{
    'id': id,
    'title': title,
    'description': '',
    'status': status,
    'priority': 'normal',
    'assignees': <String>['bot1'],
    'responded': <String>[],
    'updates': <Map<String, dynamic>>[],
    'room_id': ?roomId,
    'parent_room_id': ?parentRoomId,
    'latest_update': latestUpdate,
    'created_at': '2026-12-18T08:00:00Z',
    'updated_at': updatedAt,
  };
}

List<Map<String, dynamic>> _serverBackedRooms() {
  return <Map<String, dynamic>>[
    _room(
      id: 'grp:goal-shipmas',
      name: 'Merry Shipmas 2026',
      childTaskIds: const <int>[101, 102, 103, 104, 105],
      goalSummary: <String, dynamic>{
        'total': 5,
        'done': 2,
        'active': 2,
        'review': 1,
        'latest_summary': 'Stabilize the mobile goal view',
      },
    ),
  ];
}

List<Map<String, dynamic>> _serverBackedTasks() {
  return <Map<String, dynamic>>[
    _task(
      id: 101,
      title: 'Paint the goal mural',
      status: 'done',
      parentRoomId: 'grp:goal-shipmas',
      updatedAt: '2026-12-18T08:10:00Z',
    ),
    _task(
      id: 102,
      title: 'Prepare the launch checklist',
      status: 'in_progress',
      updatedAt: '2026-12-18T08:20:00Z',
    ),
    _task(
      id: 199,
      title: 'Stray room-id task must not appear',
      status: 'in_progress',
      roomId: 'grp:goal-shipmas',
      updatedAt: '2026-12-18T08:30:00Z',
    ),
  ];
}

Future<void> _pumpBoard(
  WidgetTester tester,
  HubController controller, {
  required ThemeData theme,
  double textScale = 1.0,
}) {
  return tester.pumpWidget(
    MaterialApp(
      theme: theme,
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(
          context,
        ).copyWith(textScaler: TextScaler.linear(textScale)),
        child: child!,
      ),
      home: AnimatedBuilder(
        animation: controller,
        builder: (_, _) =>
            BoardTab(controller: controller, enableScheduleLiveTimer: false),
      ),
    ),
  );
}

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
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Goal model parsing', () {
    test('TaskItem parses trimmed parent_room_id or null', () {
      final withParent = TaskItem.fromJson(<String, dynamic>{
        'id': 1,
        'title': 'Child task',
        'status': 'queued',
        'parent_room_id': '  grp:goal-1  ',
      });
      expect(withParent.parentRoomId, 'grp:goal-1');

      final blankParent = TaskItem.fromJson(<String, dynamic>{
        'id': 2,
        'title': 'Blank parent',
        'status': 'queued',
        'parent_room_id': '   ',
      });
      expect(blankParent.parentRoomId, isNull);

      final missingParent = TaskItem.fromJson(<String, dynamic>{
        'id': 3,
        'title': 'Missing parent',
        'status': 'queued',
      });
      expect(missingParent.parentRoomId, isNull);
    });

    test('ChatRoomInfo parses child_task_ids and goal_summary', () {
      final room = ChatRoomInfo.fromJson(<String, dynamic>{
        'id': 'grp:goal-1',
        'name': 'Goal Room',
        'members': <String>['bot1'],
        'child_task_ids': <dynamic>[1, '2', 3.0],
        'goal_summary': <String, dynamic>{
          'total': 3,
          'done': 1,
          'active': 1,
          'review': 1,
          'latest_summary': 'Latest child update',
        },
      });

      expect(room.childTaskIds, <int>[1, 2, 3]);
      expect(room.goalSummary, isNotNull);
      expect(room.goalSummary!.total, 3);
      expect(room.goalSummary!.done, 1);
      expect(room.goalSummary!.active, 1);
      expect(room.goalSummary!.review, 1);
      expect(room.goalSummary!.latestSummary, 'Latest child update');

      final legacy = ChatRoomInfo.fromJson(<String, dynamic>{
        'id': 'grp:legacy',
        'name': 'Legacy Room',
        'members': <String>[],
      });
      expect(legacy.childTaskIds, isEmpty);
      expect(legacy.goalSummary, isNull);
    });
  });

  group('BoardTab goal list view', () {
    testWidgets(
      'goals mode renders server goal_summary counts and two-line latest summary',
      (tester) async {
        final harness = _GoalHarness(
          rooms: _serverBackedRooms(),
          tasks: _serverBackedTasks(),
        );
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await _pumpBoard(tester, controller, theme: buildLightTheme());
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('board-mode-goals-btn')),
          findsOneWidget,
        );
        await tester.tap(find.byKey(const ValueKey('board-mode-goals-btn')));
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('goal-room-row-grp:goal-shipmas')),
          findsOneWidget,
        );
        expect(find.text('Merry Shipmas 2026'), findsOneWidget);
        expect(find.text('Done 2/5'), findsOneWidget);
        expect(find.text('Active 2'), findsOneWidget);
        expect(find.text('Review 1'), findsOneWidget);
        expect(find.text('Stabilize the mobile goal view'), findsOneWidget);

        final summary = tester.widget<Text>(
          find.text('Stabilize the mobile goal view'),
        );
        expect(summary.maxLines, 2);
      },
    );

    testWidgets(
      'row tap strictly expands SSOT children, never room_id inference, and opens chat in one tap',
      (tester) async {
        final harness = _GoalHarness(
          rooms: _serverBackedRooms(),
          tasks: _serverBackedTasks(),
        );
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await _pumpBoard(tester, controller, theme: buildLightTheme());
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('board-mode-goals-btn')));
        await tester.pumpAndSettle();

        final row = find.byKey(
          const ValueKey('goal-room-row-grp:goal-shipmas'),
        );
        expect(row, findsOneWidget);
        final rowSize = tester.getSize(row);
        expect(rowSize.height, greaterThanOrEqualTo(48));
        expect(find.text('Paint the goal mural'), findsNothing);

        await tester.tap(row);
        await tester.pumpAndSettle();

        expect(find.text('Paint the goal mural'), findsOneWidget);
        expect(find.text('Prepare the launch checklist'), findsOneWidget);
        expect(find.text('Stray room-id task must not appear'), findsNothing);
        expect(find.text('+3 more'), findsOneWidget);

        final openChat = find.byKey(
          const ValueKey('goal-room-open-chat-grp:goal-shipmas'),
        );
        expect(openChat, findsOneWidget);
        await tester.tap(openChat);
        await tester.pumpAndSettle();

        expect(find.byType(ChatRoomScreen), findsOneWidget);
        final screen = tester.widget<ChatRoomScreen>(
          find.byType(ChatRoomScreen),
        );
        expect(screen.roomId, 'grp:goal-shipmas');
      },
    );

    testWidgets(
      'legacy rooms without goal_summary fall back to loaded strict children only',
      (tester) async {
        final harness = _GoalHarness(
          rooms: <Map<String, dynamic>>[
            _room(
              id: 'grp:legacy-goal',
              name: 'Legacy Goal',
              childTaskIds: const <int>[201, 202, 203],
            ),
          ],
          tasks: <Map<String, dynamic>>[
            _task(
              id: 201,
              title: 'Finished legacy child',
              status: 'done',
              parentRoomId: 'grp:legacy-goal',
              updatedAt: '2026-12-18T08:00:00Z',
            ),
            _task(
              id: 202,
              title: 'Active legacy child',
              status: 'in_progress',
              latestUpdate: 'Legacy progress note',
              updatedAt: '2026-12-18T08:30:00Z',
            ),
            _task(
              id: 299,
              title: 'Legacy stray room-id child',
              status: 'in_progress',
              roomId: 'grp:legacy-goal',
              updatedAt: '2026-12-18T08:40:00Z',
            ),
          ],
        );
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await _pumpBoard(tester, controller, theme: buildLightTheme());
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('board-mode-goals-btn')));
        await tester.pumpAndSettle();

        expect(find.text('Done 1/2'), findsOneWidget);
        expect(find.text('Active 1'), findsOneWidget);
        expect(find.text('Active legacy child'), findsOneWidget);
        expect(find.text('Finished legacy child'), findsNothing);

        await tester.tap(
          find.byKey(const ValueKey('goal-room-row-grp:legacy-goal')),
        );
        await tester.pumpAndSettle();

        expect(find.text('Finished legacy child'), findsOneWidget);
        expect(find.text('Active legacy child'), findsNWidgets(2));
        expect(find.text('Legacy stray room-id child'), findsNothing);
        expect(find.text('+1 more'), findsOneWidget);
      },
    );

    testWidgets('empty state renders when no goal rooms exist', (tester) async {
      final harness = _GoalHarness(
        rooms: <Map<String, dynamic>>[
          _room(id: 'direct:bot1', name: 'AlphaBot'),
        ],
        tasks: <Map<String, dynamic>>[_task(id: 301, title: 'Unparented task')],
      );
      final controller = await harness.createController();
      addTearDown(controller.dispose);

      await _pumpBoard(tester, controller, theme: buildLightTheme());
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('board-mode-goals-btn')));
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('goals-empty-state')), findsOneWidget);
      expect(find.text('No goal rooms yet'), findsOneWidget);
    });

    testWidgets(
      '360x640 @ 1.3x KO/EN light/dark render goal view with zero overflow',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final trap = _FlutterErrorTrap()..install();
        addTearDown(trap.restore);

        const longGoalName =
            'Merry Shipmas 2026 목표방 very-long-goal-room-name-without-spaces-0123456789';
        const longChildTitle =
            '목표 하위 업무 very-long-child-task-title-without-spaces-abcdefghijklm';

        for (final language in AppLanguage.values) {
          for (final themeMode in ThemeMode.values.where(
            (mode) => mode != ThemeMode.system,
          )) {
            final harness = _GoalHarness(
              language: language,
              rooms: <Map<String, dynamic>>[
                _room(
                  id: 'grp:goal-layout',
                  name: longGoalName,
                  childTaskIds: const <int>[401, 402, 403],
                  goalSummary: <String, dynamic>{
                    'total': 3,
                    'done': 1,
                    'active': 1,
                    'review': 1,
                    'latest_summary':
                        '최신 목표 진행 상황 very-long-latest-summary-without-spaces-0123456789\nsecond line remains inside the row',
                  },
                ),
              ],
              tasks: <Map<String, dynamic>>[
                _task(
                  id: 401,
                  title: longChildTitle,
                  status: 'in_progress',
                  parentRoomId: 'grp:goal-layout',
                ),
              ],
            );
            final controller = await harness.createController();
            addTearDown(controller.dispose);

            await tester.pumpWidget(
              MaterialApp(
                theme: buildLightTheme(),
                darkTheme: buildDarkTheme(),
                themeMode: themeMode,
                builder: (context, child) => MediaQuery(
                  data: MediaQuery.of(
                    context,
                  ).copyWith(textScaler: const TextScaler.linear(1.3)),
                  child: child!,
                ),
                home: AnimatedBuilder(
                  animation: controller,
                  builder: (_, _) => BoardTab(
                    controller: controller,
                    enableScheduleLiveTimer: false,
                  ),
                ),
              ),
            );
            await tester.pumpAndSettle();
            await tester.tap(
              find.byKey(const ValueKey('board-mode-goals-btn')),
            );
            await tester.pumpAndSettle();
            await tester.tap(
              find.byKey(const ValueKey('goal-room-row-grp:goal-layout')),
            );
            await tester.pumpAndSettle();

            final state =
                '${language.name}/${themeMode.name} 360x640@1.3x goal view';
            expect(
              trap.errors,
              isEmpty,
              reason: 'FlutterError in $state: ${trap.errors.join('\n')}',
            );
            expect(
              tester.takeException(),
              isNull,
              reason: 'uncaught tester exception in $state',
            );
            trap.errors.clear();

            await tester.pumpWidget(const SizedBox.shrink());
            await tester.pump();
          }
        }
      },
    );
  });
}
