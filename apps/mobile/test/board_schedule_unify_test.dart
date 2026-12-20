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

  /// Bodies captured from POST /api/schedules (inline create flow).
  final List<Map<String, dynamic>> createdScheduleBodies =
      <Map<String, dynamic>>[];

  /// Bodies captured from PATCH /api/schedules by id (inline update flow).
  final List<Map<String, dynamic>> patchedScheduleBodies =
      <Map<String, dynamic>>[];

  /// Schedule ids captured from DELETE /api/schedules by id (clear flow).
  final List<int> deletedScheduleIds = <int>[];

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

  Map<String, dynamic> _scheduleRowDefaults() => <String, dynamic>{
    'bot_id': 'bot1',
    'bot_name': 'AlphaBot',
    'bot_status': 'online',
    'bot_activity': 'idle',
    'theme': 'goal',
    'title': 'Scheduled task work',
    'why': 'Keep the unified task schedule moving',
    'details': '',
    'duration_min': 60,
    'status': 'pending',
    'source': 'hubbot',
    'created_by': 'hubbot',
    'updated_by': 'hubbot',
  };

  Future<HubController> createController({
    Map<String, Object> initialPrefs = const <String, Object>{},
  }) async {
    SharedPreferences.setMockInitialValues(<String, Object>{
      'peers_bridge.language.v1': 'ko',
      ...initialPrefs,
    });
    // Server-side schedule rows are mutable so the inline task-detail
    // write flows (create/update/clear) round-trip through GET reloads.
    final scheduleRows = <Map<String, dynamic>>[
      for (final row in schedules) Map<String, dynamic>.from(row),
    ];
    var nextScheduleId = 9001;
    final schedulePathPattern = RegExp(r'/api/schedules/(\d+)$');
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
            'schedules': scheduleRows,
            'bots': <Map<String, dynamic>>[],
            'counts': <String, dynamic>{
              'total': scheduleRows.length,
              'pending': scheduleRows.length,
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
      if (req.method == 'POST' && path.endsWith('/api/schedules')) {
        final body =
            jsonDecode(req.body) as Map<String, dynamic>;
        createdScheduleBodies.add(body);
        final row = <String, dynamic>{
          ..._scheduleRowDefaults(),
          ...body,
          'id': nextScheduleId++,
        };
        scheduleRows.add(row);
        return http.Response(
          jsonEncode(<String, dynamic>{'schedule': row}),
          200,
          headers: <String, String>{'content-type': 'application/json'},
        );
      }
      final scheduleIdMatch = schedulePathPattern.firstMatch(path);
      if (req.method == 'PATCH' && scheduleIdMatch != null) {
        final id = int.parse(scheduleIdMatch.group(1)!);
        final body =
            jsonDecode(req.body) as Map<String, dynamic>;
        patchedScheduleBodies.add(body);
        var rowIndex = scheduleRows.indexWhere((r) => r['id'] == id);
        if (rowIndex < 0) {
          scheduleRows.add(<String, dynamic>{
            ..._scheduleRowDefaults(),
            ...body,
            'id': id,
          });
          rowIndex = scheduleRows.length - 1;
        } else {
          scheduleRows[rowIndex] = <String, dynamic>{
            ...scheduleRows[rowIndex],
            ...body,
          };
        }
        return http.Response(
          jsonEncode(<String, dynamic>{
            'schedule': scheduleRows[rowIndex],
          }),
          200,
          headers: <String, String>{'content-type': 'application/json'},
        );
      }
      if (req.method == 'DELETE' && scheduleIdMatch != null) {
        final id = int.parse(scheduleIdMatch.group(1)!);
        deletedScheduleIds.add(id);
        scheduleRows.removeWhere((r) => r['id'] == id);
        return http.Response(
          jsonEncode(<String, dynamic>{'ok': true}),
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

  testWidgets(
    'task detail sheet shows the unified schedule & time section and updates the linked schedule inline',
    (tester) async {
      final harness = _BoardScheduleHarness(
        tasks: <Map<String, dynamic>>[
          _task(
            id: 280,
            title: 'Detail schedule task',
            status: 'in_progress',
            updatedAt: _daysFromToday(-1),
          ),
        ],
        schedules: <Map<String, dynamic>>[
          _schedule(
            id: 840,
            taskId: 280,
            scheduledAt: _daysFromToday(1, hour: 14),
          ),
        ],
      );
      final controller = await harness.createController(
        initialPrefs: {'peers_bridge.boardView': 'list'},
      );
      addTearDown(controller.dispose);

      await _pumpBoard(tester, controller);
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('task-compact-tap-280')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('task-detail-sheet-280')),
        findsOneWidget,
      );

      final sheetScrollable = find
          .descendant(
            of: find.byKey(const ValueKey('task-detail-sheet-280')),
            matching: find.byType(Scrollable),
          )
          .first;
      final section = find.byKey(const Key('task-detail-schedule-section'));
      await tester.scrollUntilVisible(
        section,
        200,
        scrollable: sheetScrollable,
      );
      await tester.pumpAndSettle();
      expect(section, findsOneWidget);

      final slot = _daysFromToday(1, hour: 14);
      final expectedSlot =
          '${slot.month.toString().padLeft(2, '0')}/${slot.day.toString().padLeft(2, '0')} 14:00';
      expect(
        tester
            .widget<Text>(find.byKey(const Key('task-detail-schedule-value')))
            .data,
        expectedSlot,
      );

      // UI Gate: the schedule slot text keeps WCAG AA contrast on the light
      // section surface.
      final sectionContainer = tester.widget<Container>(section);
      final sectionBg = (sectionContainer.decoration! as BoxDecoration).color!;
      final effectiveSectionBg = Color.alphaBlend(
        sectionBg,
        AppColors.lightCard,
      );
      final slotText = tester.widget<Text>(
        find.byKey(const Key('task-detail-schedule-value')),
      );
      expect(
        _contrastRatio(slotText.style!.color!, effectiveSectionBg),
        greaterThanOrEqualTo(4.5),
      );

      // 1-tap inline date+time picker: confirming both pickers keeps their
      // initial values, which writes the same slot through PATCH.
      await tester.tap(find.byKey(const Key('task-detail-schedule-edit-btn')));
      await tester.pumpAndSettle();
      expect(find.byType(DatePickerDialog), findsOneWidget);
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();
      expect(find.byType(TimePickerDialog), findsOneWidget);
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();

      expect(harness.patchedScheduleBodies, hasLength(1));
      expect(
        harness.patchedScheduleBodies.last['scheduled_at'],
        _daysFromToday(1, hour: 14).toUtc().toIso8601String(),
      );
      expect(
        tester
            .widget<Text>(find.byKey(const Key('task-detail-schedule-value')))
            .data,
        expectedSlot,
      );
    },
  );

  testWidgets(
    'task detail inline picker creates and clears a linked schedule when none exists',
    (tester) async {
      final harness = _BoardScheduleHarness(
        tasks: <Map<String, dynamic>>[
          _task(
            id: 281,
            title: 'Unscheduled detail task',
            status: 'queued',
            updatedAt: _daysFromToday(0),
          ),
        ],
      );
      final controller = await harness.createController(
        initialPrefs: {'peers_bridge.boardView': 'list'},
      );
      addTearDown(controller.dispose);

      await _pumpBoard(tester, controller);
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('task-compact-tap-281')));
      await tester.pumpAndSettle();

      final sheetScrollable = find
          .descendant(
            of: find.byKey(const ValueKey('task-detail-sheet-281')),
            matching: find.byType(Scrollable),
          )
          .first;
      final section = find.byKey(const Key('task-detail-schedule-section'));
      await tester.scrollUntilVisible(
        section,
        200,
        scrollable: sheetScrollable,
      );
      await tester.pumpAndSettle();

      expect(find.text('미지정'), findsOneWidget);
      expect(
        find.byKey(const Key('task-detail-schedule-clear-btn')),
        findsNothing,
      );

      // 1-tap inline pick: both pickers default to now+1h, so confirming
      // them creates a task-linked schedule through POST.
      await tester.tap(find.byKey(const Key('task-detail-schedule-edit-btn')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();

      expect(harness.createdScheduleBodies, hasLength(1));
      final created = harness.createdScheduleBodies.last;
      expect(created['task_id'], 281);
      expect(created['bot_id'], 'bot1');
      final scheduledAt = DateTime.parse(
        created['scheduled_at'] as String,
      ).toLocal();
      final now = DateTime.now();
      expect(
        scheduledAt.difference(now).inMinutes,
        inInclusiveRange(50, 70),
      );

      expect(
        find.byKey(const Key('task-detail-schedule-clear-btn')),
        findsOneWidget,
      );
      expect(find.text('미지정'), findsNothing);
      expect(
        tester
            .widget<Text>(find.byKey(const Key('task-detail-schedule-value')))
            .data,
        matches(RegExp(r'^\d{2}/\d{2} \d{2}:\d{2}$')),
      );

      // Clear trigger removes the linked schedule and the slot resets.
      await tester.tap(
        find.byKey(const Key('task-detail-schedule-clear-btn')),
      );
      await tester.pumpAndSettle();
      expect(harness.deletedScheduleIds, hasLength(1));
      expect(harness.deletedScheduleIds.single, 9001);
      expect(find.text('미지정'), findsOneWidget);
      expect(
        find.byKey(const Key('task-detail-schedule-clear-btn')),
        findsNothing,
      );
    },
  );

  testWidgets(
    'task detail renders the vertical progress timeline cleanly at 360x640@1.3x',
    (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.reset);

      final harness = _BoardScheduleHarness(
        tasks: <Map<String, dynamic>>[
          _task(
            id: 290,
            title: 'Timeline detail task',
            status: 'in_progress',
            updatedAt: _daysFromToday(0),
          )..['updates'] = <Map<String, dynamic>>[
            <String, dynamic>{
              'at': _daysFromToday(-2, hour: 9).toUtc().toIso8601String(),
              'by': 'AlphaBot',
              'kind': 'created',
              'text': '요청을 받아 업무 계획을 세웠습니다.',
            },
            <String, dynamic>{
              'at': _daysFromToday(-1, hour: 13).toUtc().toIso8601String(),
              'by': 'AlphaBot',
              'kind': 'progress',
              'text': '초안 문서를 작성 중입니다. 검토 포인트 두 개가 남아 있습니다.',
            },
            <String, dynamic>{
              'at': _daysFromToday(0, hour: 10).toUtc().toIso8601String(),
              'by': 'CEO',
              'kind': 'note',
              'text': '완료되면 공유해 주세요.',
            },
          ],
        ],
      );
      final controller = await harness.createController(
        initialPrefs: {'peers_bridge.boardView': 'list'},
      );
      addTearDown(controller.dispose);

      await _pumpBoard(tester, controller, textScale: 1.3);
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('task-compact-tap-290')));
      await tester.pumpAndSettle();

      final sheetScrollable = find
          .descendant(
            of: find.byKey(const ValueKey('task-detail-sheet-290')),
            matching: find.byType(Scrollable),
          )
          .first;
      final timeline = find.byKey(const Key('task-detail-vertical-timeline'));
      await tester.scrollUntilVisible(
        find.byKey(const ValueKey('task-detail-timeline-node-0')),
        200,
        scrollable: sheetScrollable,
      );
      await tester.pumpAndSettle();
      expect(timeline, findsOneWidget);

      // 14px hollow ring nodes with 1.5px rail segments between entries.
      expect(
        tester.getSize(find.byKey(const ValueKey('task-detail-timeline-node-0'))),
        const Size(14, 14),
      );
      expect(
        tester.getSize(find.byKey(const ValueKey('task-detail-timeline-rail-0'))).width,
        1.5,
      );
      final early = _daysFromToday(-2, hour: 9);
      final expectedStamp =
          '${early.month.toString().padLeft(2, '0')}/${early.day.toString().padLeft(2, '0')} 09:00';
      expect(
        find.descendant(of: timeline, matching: find.text(expectedStamp)),
        findsOneWidget,
      );
      expect(
        find.descendant(of: timeline, matching: find.text('created')),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: timeline,
          matching: find.textContaining('요청을 받아'),
        ),
        findsOneWidget,
      );

      await tester.scrollUntilVisible(
        find.byKey(const ValueKey('task-detail-timeline-node-1')),
        200,
        scrollable: sheetScrollable,
      );
      await tester.pumpAndSettle();
      expect(
        tester.getSize(find.byKey(const ValueKey('task-detail-timeline-node-1'))),
        const Size(14, 14),
      );
      expect(
        tester.getSize(find.byKey(const ValueKey('task-detail-timeline-rail-1'))).width,
        1.5,
      );
      expect(
        find.descendant(of: timeline, matching: find.text('progress')),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: timeline,
          matching: find.textContaining('초안 문서'),
        ),
        findsOneWidget,
      );

      await tester.scrollUntilVisible(
        find.byKey(const ValueKey('task-detail-timeline-node-2')),
        200,
        scrollable: sheetScrollable,
      );
      await tester.pumpAndSettle();
      expect(
        tester.getSize(find.byKey(const ValueKey('task-detail-timeline-node-2'))),
        const Size(14, 14),
      );
      // Latest entry ring uses the brand teal accent; earlier ones muted.
      final latestNode = tester.widget<Container>(
        find.byKey(const ValueKey('task-detail-timeline-node-2')),
      );
      final latestBorder =
          (latestNode.decoration! as BoxDecoration).border! as Border;
      expect(latestBorder.top.color, AppColors.chatUnreadLight);
      final olderNode = tester.widget<Container>(
        find.byKey(const ValueKey('task-detail-timeline-node-0')),
      );
      final olderBorder =
          (olderNode.decoration! as BoxDecoration).border! as Border;
      expect(olderBorder.top.color, isNot(AppColors.chatUnreadLight));
      expect(
        find.descendant(of: timeline, matching: find.text('note')),
        findsOneWidget,
      );
      expect(
        find.descendant(of: timeline, matching: find.text('CEO')),
        findsOneWidget,
      );
      expect(
        find.descendant(
          of: timeline,
          matching: find.text('완료되면 공유해 주세요.'),
        ),
        findsOneWidget,
      );

      // 360x640 @1.3x text scale: zero overflow.
      expect(tester.takeException(), isNull);
    },
  );
}
