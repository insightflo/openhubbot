import 'dart:convert';
import 'dart:math' as math;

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

class _GoalHarness {
  _GoalHarness({
    required this.rooms,
    required this.tasks,
    this.language = AppLanguage.en,
    this.schedules = const <Map<String, dynamic>>[],
  });

  final List<Map<String, dynamic>> rooms;
  final List<Map<String, dynamic>> tasks;
  final AppLanguage language;
  final List<Map<String, dynamic>> schedules;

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

  Future<HubController> createController({
    Map<String, Object> initialPrefs = const <String, Object>{},
  }) async {
    SharedPreferences.setMockInitialValues(<String, Object>{
      'peers_bridge.language.v1': language == AppLanguage.ko ? 'ko' : 'en',
      ...initialPrefs,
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
      if (req.method == 'GET' && path.endsWith('/api/schedules')) {
        return http.Response(
          jsonEncode(<String, dynamic>{
            'ok': true,
            'timezone': 'UTC',
            'schedules': schedules,
            'bots': <Map<String, dynamic>>[],
            'counts': <String, dynamic>{
              'total': schedules.length,
              'pending': schedules.length,
              'done': 0,
              'hold': 0,
              'deferred': 0,
            },
            'themes': <String>[],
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

Map<String, dynamic> _schedule({
  required int id,
  required int taskId,
  required DateTime scheduledAt,
}) {
  return <String, dynamic>{
    'id': id,
    'bot_id': 'bot1',
    'bot_name': 'AlphaBot',
    'bot_status': 'online',
    'bot_activity': 'idle',
    'theme': 'goal',
    'title': 'Scheduled goal work',
    'why': 'Keep the goal moving',
    'details': '',
    'scheduled_at': scheduledAt.toUtc().toIso8601String(),
    'duration_min': 60,
    'status': 'pending',
    'task_id': taskId,
    'source': 'hubbot',
    'created_by': 'hubbot',
    'updated_by': 'hubbot',
  };
}

List<Map<String, dynamic>> _serverBackedRooms() {
  return <Map<String, dynamic>>[
    _room(
      id: 'grp:goal-shipmas',
      name: 'Merry Shipmas 2026',
      childTaskIds: const <int>[101, 102],
      goalSummary: <String, dynamic>{
        'total': 2,
        'done': 1,
        'active': 1,
        'review': 0,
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
      id: 106,
      title: 'Unassigned general cleanup',
      status: 'queued',
      updatedAt: '2026-12-18T08:00:00Z',
    ),
    _task(
      id: 199,
      title: 'Stray room-id task stays general',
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

  group('BoardTab unified list topic-room grouping', () {
    testWidgets(
      'strictly two mode segments and compact list groups strict SSOT children',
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
          findsNothing,
        );
        final tasksMode = find.byKey(const ValueKey('board-mode-tasks-btn'));
        final scheduleMode = find.byKey(
          const ValueKey('board-mode-schedule-btn'),
        );
        expect(tasksMode, findsOneWidget);
        expect(scheduleMode, findsOneWidget);
        expect(tester.getSize(tasksMode).height, 40);
        expect(tester.getSize(scheduleMode).height, 40);

        expect(
          find.byKey(const ValueKey('board-compact-list')),
          findsOneWidget,
        );
        final topicGroup = find.byKey(
          const ValueKey('board-topic-group-grp:goal-shipmas'),
        );
        final generalGroup = find.byKey(
          const ValueKey('board-topic-group-general'),
        );
        expect(topicGroup, findsOneWidget);
        expect(generalGroup, findsOneWidget);
        expect(find.text('📋 Merry Shipmas 2026 · 2 tasks'), findsOneWidget);
        expect(find.text('General tasks'), findsOneWidget);

        expect(
          find.descendant(
            of: topicGroup,
            matching: find.byKey(const ValueKey('task-compact-row-101')),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: topicGroup,
            matching: find.byKey(const ValueKey('task-compact-row-102')),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: topicGroup,
            matching: find.byKey(const ValueKey('task-compact-row-199')),
          ),
          findsNothing,
        );
        expect(
          find.descendant(
            of: generalGroup,
            matching: find.byKey(const ValueKey('task-compact-row-199')),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: generalGroup,
            matching: find.byKey(const ValueKey('task-compact-row-106')),
          ),
          findsOneWidget,
        );
        expect(
          tester.getTopLeft(topicGroup).dy,
          lessThan(tester.getTopLeft(generalGroup).dy),
        );

        final openChat = find.byKey(
          const ValueKey('board-topic-open-chat-grp:goal-shipmas'),
        );
        expect(openChat, findsOneWidget);
        expect(find.text('Topic room ›'), findsOneWidget);
        final openChatSize = tester.getSize(openChat);
        expect(openChatSize.width, greaterThanOrEqualTo(48));
        expect(openChatSize.height, greaterThanOrEqualTo(48));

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
      'compact list stays flat when no sorted task belongs to a topic room',
      (tester) async {
        final harness = _GoalHarness(
          rooms: <Map<String, dynamic>>[
            _room(id: 'grp:empty-topic', name: 'Empty Topic'),
            _room(id: 'direct:bot1', name: 'AlphaBot'),
          ],
          tasks: <Map<String, dynamic>>[
            _task(
              id: 301,
              title: 'Room id alone must not group',
              roomId: 'grp:empty-topic',
            ),
            _task(id: 302, title: 'Unparented task'),
          ],
        );
        final controller = await harness.createController();
        addTearDown(controller.dispose);

        await _pumpBoard(tester, controller, theme: buildLightTheme());
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('board-compact-list')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('board-topic-group-grp:empty-topic')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('board-topic-group-general')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('task-compact-row-301')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('task-compact-row-302')),
          findsOneWidget,
        );
      },
    );

    testWidgets('default compact list preloads linked next-schedule chips', (
      tester,
    ) async {
      final harness = _GoalHarness(
        rooms: _serverBackedRooms(),
        tasks: _serverBackedTasks(),
        schedules: <Map<String, dynamic>>[
          _schedule(
            id: 901,
            taskId: 102,
            scheduledAt: DateTime.now().add(const Duration(hours: 3)),
          ),
        ],
      );
      final controller = await harness.createController();
      addTearDown(controller.dispose);

      await _pumpBoard(tester, controller, theme: buildLightTheme());
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('board-compact-list')), findsOneWidget);
      expect(
        find.byKey(const ValueKey('task-schedule-chip-102')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('task-schedule-chip-101')),
        findsNothing,
      );
    });

    testWidgets(
      '360x640 @ 1.3x KO/EN light/dark render grouped list with zero overflow',
      (tester) async {
        expect(
          _contrastRatio(AppColors.chatUnreadLight, AppColors.alertStripLight),
          greaterThanOrEqualTo(4.5),
        );
        expect(
          _contrastRatio(AppColors.teal, AppColors.alertStripDark),
          greaterThanOrEqualTo(4.5),
        );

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
        const longGeneralTitle =
            '일반 업무 very-long-general-task-title-without-spaces-abcdefghijklm';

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
                  childTaskIds: const <int>[401, 402],
                ),
              ],
              tasks: <Map<String, dynamic>>[
                _task(
                  id: 401,
                  title: longChildTitle,
                  status: 'in_progress',
                  parentRoomId: 'grp:goal-layout',
                  updatedAt: '2026-12-18T08:30:00Z',
                ),
                _task(
                  id: 402,
                  title: 'Child id only task $longChildTitle',
                  status: 'review',
                  updatedAt: '2026-12-18T08:20:00Z',
                ),
                _task(
                  id: 409,
                  title: longGeneralTitle,
                  status: 'queued',
                  updatedAt: '2026-12-18T08:10:00Z',
                ),
              ],
            );
            final controller = await harness.createController(
              initialPrefs: const <String, Object>{
                'peers_bridge.boardView': 'list',
              },
            );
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

            final state =
                '${language.name}/${themeMode.name} 360x640@1.3x grouped list';
            expect(
              find.byKey(const ValueKey('board-mode-goals-btn')),
              findsNothing,
              reason: 'goals mode must stay absent in $state',
            );
            final topicGroup = find.byKey(
              const ValueKey('board-topic-group-grp:goal-layout'),
            );
            expect(topicGroup, findsOneWidget, reason: state);
            final openChat = find.byKey(
              const ValueKey('board-topic-open-chat-grp:goal-layout'),
            );
            expect(openChat, findsOneWidget, reason: state);
            final openChatSize = tester.getSize(openChat);
            expect(openChatSize.width, greaterThanOrEqualTo(48), reason: state);
            expect(
              openChatSize.height,
              greaterThanOrEqualTo(48),
              reason: state,
            );
            expect(
              find.text(language == AppLanguage.ko ? '주제방 ›' : 'Topic room ›'),
              findsOneWidget,
              reason: state,
            );

            final compactList = find.byKey(
              const ValueKey('board-compact-list'),
            );
            await tester.scrollUntilVisible(
              find.byKey(const ValueKey('board-topic-group-general')),
              240,
              scrollable: find
                  .descendant(
                    of: compactList,
                    matching: find.byType(Scrollable),
                  )
                  .first,
            );
            await tester.pumpAndSettle();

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
