import 'dart:convert';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/screens/board_tab.dart';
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

class _BoardScheduleHarness {
  _BoardScheduleHarness({
    required this.tasks,
    this.schedules = const <Map<String, dynamic>>[],
  });

  final List<Map<String, dynamic>> tasks;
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
      'peers_bridge.language.v1': 'ko',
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
              <String, dynamic>{
                'id': 'bot2',
                'alias': 'BetaBot',
                'role': 'openbot',
                'status': 'online',
              },
            ],
            'rooms': <Map<String, dynamic>>[],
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
      defaultLanguage: AppLanguage.ko,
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
      name: 'Schedule Unify Test Hub',
    );
    return controller;
  }
}

Map<String, dynamic> _task({
  required int id,
  required String title,
  required String status,
  List<String> assignees = const <String>['bot1'],
  DateTime? dueAt,
  required DateTime updatedAt,
}) {
  final updatedIso = updatedAt.toUtc().toIso8601String();
  final dueIso = dueAt?.toUtc().toIso8601String();
  return <String, dynamic>{
    'id': id,
    'title': title,
    'description': '',
    'status': status,
    'priority': 'normal',
    'assignees': assignees,
    'responded': <String>[],
    'updates': <Map<String, dynamic>>[],
    'room_id': assignees.isEmpty ? '' : 'direct:${assignees.first}',
    'latest_update': '',
    'created_at': updatedIso,
    'updated_at': updatedIso,
    'due_at': ?dueIso,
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
    'title': 'Scheduled task work',
    'why': 'Keep the unified task schedule moving',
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

DateTime _daysFromToday(int days, {int hour = 12}) {
  final now = DateTime.now();
  return DateTime(now.year, now.month, now.day).add(
    Duration(days: days, hours: hour),
  );
}

Future<void> _pumpBoard(
  WidgetTester tester,
  HubController controller, {
  double textScale = 1.0,
}) {
  return tester.pumpWidget(
    MaterialApp(
      theme: buildLightTheme(),
      darkTheme: buildDarkTheme(),
      themeMode: ThemeMode.light,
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

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  testWidgets(
    'kanban task card shows the unified schedule time chip',
    (tester) async {
      final harness = _BoardScheduleHarness(
        tasks: <Map<String, dynamic>>[
          _task(
            id: 210,
            title: 'Kanban chip task',
            status: 'in_progress',
            updatedAt: _daysFromToday(-4),
          ),
        ],
        schedules: <Map<String, dynamic>>[
          _schedule(
            id: 810,
            taskId: 210,
            scheduledAt: _daysFromToday(1, hour: 14),
          ),
        ],
      );
      final controller = await harness.createController(
        initialPrefs: {'peers_bridge.boardView': 'board'},
      );
      addTearDown(controller.dispose);

      await _pumpBoard(tester, controller);
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('task-card-210')), findsOneWidget);
      final chip = find.descendant(
        of: find.byKey(const ValueKey('task-card-210')),
        matching: find.byKey(const ValueKey('task-schedule-chip-210')),
      );
      expect(chip, findsOneWidget);
      // KO label for a schedule one day out: '내일 HH:MM'.
      expect(
        find.descendant(of: chip, matching: find.textContaining('내일 ')),
        findsOneWidget,
      );
      expect(
        tester.getSize(
          find.byKey(const ValueKey('task-cycle-status-btn-210')),
        ).height,
        greaterThanOrEqualTo(48),
      );
    },
  );

  testWidgets(
    'timeline task card shows the schedule chip and buckets by scheduled time, not updatedAt',
    (tester) async {
      final harness = _BoardScheduleHarness(
        tasks: <Map<String, dynamic>>[
          // Updated 4 days ago (this_week by updatedAt) but scheduled for
          // tomorrow via a linked bot schedule -> must land in the today
          // bucket and show the schedule chip.
          _task(
            id: 220,
            title: 'Schedule bucket task',
            status: 'queued',
            updatedAt: _daysFromToday(-4),
          ),
          // Updated today (today by updatedAt) but due yesterday -> must
          // land in the yesterday bucket and show the overdue chip.
          _task(
            id: 230,
            title: 'Overdue due task',
            status: 'in_progress',
            assignees: const <String>['bot2'],
            dueAt: _daysFromToday(-1),
            updatedAt: _daysFromToday(0, hour: 9),
          ),
        ],
        schedules: <Map<String, dynamic>>[
          _schedule(
            id: 820,
            taskId: 220,
            scheduledAt: _daysFromToday(1, hour: 14),
          ),
        ],
      );
      final controller = await harness.createController(
        initialPrefs: {'peers_bridge.boardView': 'timeline'},
      );
      addTearDown(controller.dispose);

      await _pumpBoard(tester, controller);
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('board-view-timeline')), findsOneWidget);

      // Bucketing follows the scheduled/due timestamps: task 220 (schedule
      // tomorrow) sits in the today bucket.
      expect(
        find.byKey(const ValueKey('board-timeline-header-today')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('board-timeline-item-220')),
        findsOneWidget,
      );
      final upcomingChip = find.descendant(
        of: find.byKey(const ValueKey('board-timeline-item-220')),
        matching: find.byKey(const ValueKey('task-schedule-chip-220')),
      );
      expect(upcomingChip, findsOneWidget);
      expect(
        find.descendant(of: upcomingChip, matching: find.textContaining('내일 ')),
        findsOneWidget,
      );

      // Task 230 (due yesterday) sits in the yesterday bucket with the
      // overdue chip, even though its updatedAt is today.
      final yesterdayHeader = find.byKey(
        const ValueKey('board-timeline-header-yesterday'),
      );
      await tester.scrollUntilVisible(
        yesterdayHeader,
        160,
        scrollable: find
            .descendant(
              of: find.byKey(const ValueKey('board-view-timeline')),
              matching: find.byType(Scrollable),
            )
            .first,
      );
      await tester.pumpAndSettle();
      expect(yesterdayHeader, findsOneWidget);
      final overdueItem = find.byKey(const ValueKey('board-timeline-item-230'));
      await tester.scrollUntilVisible(
        overdueItem,
        160,
        scrollable: find
            .descendant(
              of: find.byKey(const ValueKey('board-view-timeline')),
              matching: find.byType(Scrollable),
            )
            .first,
      );
      await tester.pumpAndSettle();
      expect(overdueItem, findsOneWidget);
      final overdueChip = find.descendant(
        of: overdueItem,
        matching: find.byKey(const ValueKey('task-schedule-chip-230')),
      );
      expect(overdueChip, findsOneWidget);
      expect(
        find.descendant(of: overdueChip, matching: find.text('기한 지남')),
        findsOneWidget,
      );

      // Neither task falls into this_week/older, proving bucketing uses the
      // scheduled time instead of the updatedAt fallback.
      expect(
        find.byKey(const ValueKey('board-timeline-header-this_week')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('board-timeline-header-older')),
        findsNothing,
      );

      // UI Gate: the overdue chip keeps WCAG AA contrast on the light card.
      final chipContainer = tester.widget<Container>(overdueChip);
      final chipBgRaw = (chipContainer.decoration! as BoxDecoration).color!;
      final effectiveBg = Color.alphaBlend(chipBgRaw, AppColors.lightCard);
      final chipText = tester.widget<Text>(
        find.descendant(of: overdueChip, matching: find.byType(Text)),
      );
      expect(
        _contrastRatio(chipText.style!.color!, effectiveBg),
        greaterThanOrEqualTo(4.5),
      );
    },
  );

  testWidgets(
    'list view renders tasks in ascending scheduled date/time order',
    (tester) async {
      final harness = _BoardScheduleHarness(
        tasks: <Map<String, dynamic>>[
          // Linked schedule tomorrow 14:00 (recent updatedAt must not win).
          _task(
            id: 310,
            title: 'Afternoon task',
            status: 'in_progress',
            updatedAt: _daysFromToday(0, hour: 9),
          ),
          // Linked schedule tomorrow 10:00.
          _task(
            id: 311,
            title: 'Morning task',
            status: 'queued',
            updatedAt: _daysFromToday(0, hour: 8),
          ),
          // Linked schedule the day after tomorrow 09:00.
          _task(
            id: 312,
            title: 'Next morning task',
            status: 'queued',
            updatedAt: _daysFromToday(0, hour: 7),
          ),
          // No schedule and no due_at: fallback timestamp bucket, stays last.
          _task(
            id: 313,
            title: 'Unscheduled fallback task',
            status: 'review',
            updatedAt: _daysFromToday(-3),
          ),
          // Overdue due_at (yesterday) sorts before every upcoming item even
          // though its updatedAt is the most recent one.
          _task(
            id: 314,
            title: 'Overdue due task',
            status: 'in_progress',
            dueAt: _daysFromToday(-1),
            updatedAt: _daysFromToday(0, hour: 10),
          ),
        ],
        schedules: <Map<String, dynamic>>[
          _schedule(
            id: 830,
            taskId: 310,
            scheduledAt: _daysFromToday(1, hour: 14),
          ),
          _schedule(
            id: 831,
            taskId: 311,
            scheduledAt: _daysFromToday(1, hour: 10),
          ),
          _schedule(
            id: 832,
            taskId: 312,
            scheduledAt: _daysFromToday(2, hour: 9),
          ),
        ],
      );
      final controller = await harness.createController(
        initialPrefs: {'peers_bridge.boardView': 'list'},
      );
      addTearDown(controller.dispose);

      await _pumpBoard(tester, controller);
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('board-compact-list')), findsOneWidget);

      // Default (일정시간순) ordering: the overdue due_at task first, then the
      // linked schedule starts ascending (10:00 before 14:00 before the
      // next-day 09:00), and the timestamp-only fallback task stays last.
      double rowTop(int id) =>
          tester.getTopLeft(find.byKey(ValueKey('task-compact-row-$id'))).dy;
      expect(rowTop(314), lessThan(rowTop(311)));
      expect(rowTop(311), lessThan(rowTop(310)));
      expect(rowTop(310), lessThan(rowTop(312)));
      expect(rowTop(312), lessThan(rowTop(313)));

      // The scheduled rows surface their schedule chips (오늘/내일 labels are
      // date-shifted but every scheduled row keeps a time chip).
      for (final id in [310, 311, 312, 314]) {
        expect(
          find.byKey(ValueKey('task-schedule-chip-$id')),
          findsOneWidget,
        );
      }
    },
  );

  testWidgets(
    'board filter bar renders no unassigned (미지정/미배정) facet chip',
    (tester) async {
      final harness = _BoardScheduleHarness(
        tasks: <Map<String, dynamic>>[
          _task(
            id: 240,
            title: 'Alpha task',
            status: 'in_progress',
            updatedAt: _daysFromToday(0),
          ),
          _task(
            id: 250,
            title: 'Beta task',
            status: 'queued',
            assignees: const <String>['bot2'],
            updatedAt: _daysFromToday(0),
          ),
        ],
      );
      final controller = await harness.createController();
      addTearDown(controller.dispose);

      await _pumpBoard(tester, controller);
      await tester.pumpAndSettle();

      // Closed board: no unassigned label anywhere in the filter strip.
      expect(find.text('미지정'), findsNothing);
      expect(find.text('미배정'), findsNothing);

      // Open the multi-facet filter sheet: the assignee facet renders real
      // owner chips only, without the legacy unassigned chip.
      await tester.tap(find.byKey(const ValueKey('board-multifacet-btn')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('multifacet-assignee-all')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('multifacet-assignee-bot1')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('multifacet-assignee-unassigned')),
        findsNothing,
      );
      expect(find.text('미지정'), findsNothing);
      expect(find.text('미배정'), findsNothing);

      await tester.tap(
        find.byKey(const ValueKey('board-multifacet-close-btn')),
      );
      await tester.pumpAndSettle();
    },
  );

  testWidgets(
    'legacy no-assignee task routes into the default hubbot swimlane',
    (tester) async {
      final harness = _BoardScheduleHarness(
        tasks: <Map<String, dynamic>>[
          _task(
            id: 260,
            title: 'Legacy no-assignee task',
            status: 'queued',
            assignees: const <String>[],
            updatedAt: _daysFromToday(0),
          ),
          _task(
            id: 261,
            title: 'Assigned task',
            status: 'in_progress',
            updatedAt: _daysFromToday(0),
          ),
        ],
      );
      final controller = await harness.createController(
        initialPrefs: {
          'peers_bridge.boardView': 'board',
          'peers_bridge.boardGroupBy': 'assignee',
        },
      );
      addTearDown(controller.dispose);

      await _pumpBoard(tester, controller);
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('board-swimlane-header-bot1')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('board-swimlane-header-hubbot')),
        findsOneWidget,
      );
      expect(find.text('@허브봇'), findsOneWidget);
      // No unassigned lane: the legacy task card lives in the hubbot lane.
      expect(find.text('미지정'), findsNothing);
      expect(find.text('미배정'), findsNothing);
      expect(find.byKey(const ValueKey('task-card-260')), findsOneWidget);
    },
  );

  testWidgets(
    '360dp timeline renders schedule chips with zero horizontal overflow',
    (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final harness = _BoardScheduleHarness(
        tasks: <Map<String, dynamic>>[
          _task(
            id: 270,
            title: 'Compact timeline schedule task',
            status: 'in_progress',
            dueAt: _daysFromToday(-2),
            updatedAt: _daysFromToday(0),
          ),
        ],
      );
      final controller = await harness.createController(
        initialPrefs: {'peers_bridge.boardView': 'timeline'},
      );
      addTearDown(controller.dispose);

      await _pumpBoard(tester, controller, textScale: 1.3);
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('board-view-timeline')), findsOneWidget);
      expect(
        find.byKey(const ValueKey('board-timeline-item-270')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('task-schedule-chip-270')),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: find.byKey(const ValueKey('task-schedule-chip-270')),
          matching: find.text('기한 지남'),
        ),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
    },
  );
}
