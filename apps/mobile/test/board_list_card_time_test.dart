import 'dart:convert';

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

Map<String, dynamic> _task({
  required int id,
  required String title,
  required String status,
  required DateTime updatedAt,
  DateTime? dueAt,
}) {
  final updatedIso = updatedAt.toUtc().toIso8601String();
  final dueIso = dueAt?.toUtc().toIso8601String();
  return <String, dynamic>{
    'id': id,
    'title': title,
    'description': '',
    'status': status,
    'priority': 'normal',
    'assignees': const <String>[],
    'responded': const <String>[],
    'updates': <Map<String, dynamic>>[],
    'room_id': '',
    'latest_update': '',
    'created_at': updatedIso,
    'updated_at': updatedIso,
    'due_at': ?dueIso,
  };
}

DateTime _daysFromToday(int days, {int hour = 12}) {
  final now = DateTime.now();
  return DateTime(now.year, now.month, now.day).add(
    Duration(days: days, hours: hour),
  );
}

Future<HubController> _createController(
  List<Map<String, dynamic>> tasks,
) async {
  SharedPreferences.setMockInitialValues(<String, Object>{
    'peers_bridge.language.v1': 'ko',
    'peers_bridge.boardView': 'list',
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
          ],
          'rooms': <Map<String, dynamic>>[],
          'recent_messages': <Map<String, dynamic>>[],
          'tasks': tasks,
          'task_counts': <String, int>{'queued': 1, 'done': 1},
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
          'schedules': <Map<String, dynamic>>[],
          'bots': <Map<String, dynamic>>[],
          'counts': <String, dynamic>{
            'total': 0,
            'pending': 0,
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
    name: 'Board List Time Test Hub',
  );
  return controller;
}

Future<void> _pumpBoard(
  WidgetTester tester,
  HubController controller, {
  double textScale = 1.0,
  ThemeMode themeMode = ThemeMode.light,
}) {
  return tester.pumpWidget(
    MaterialApp(
      theme: buildLightTheme(),
      darkTheme: buildDarkTheme(),
      themeMode: themeMode,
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

  testWidgets('list rows without schedule show fallback time chips', (
    tester,
  ) async {
    final controller = await _createController(<Map<String, dynamic>>[
      _task(
        id: 310,
        title: '대기 폴백 업무',
        status: 'queued',
        updatedAt: _daysFromToday(0, hour: 14),
      ),
      _task(
        id: 320,
        title: '검토 폴백 업무',
        status: 'review',
        updatedAt: _daysFromToday(0, hour: 15),
      ),
      _task(
        id: 330,
        title: '완료 폴백 업무',
        status: 'done',
        updatedAt: _daysFromToday(-1, hour: 9),
      ),
    ]);
    addTearDown(controller.dispose);

    await _pumpBoard(tester, controller);
    await tester.pumpAndSettle();

    for (final id in const <int>[310, 320, 330]) {
      expect(
        find.byKey(ValueKey('task-time-chip-$id')),
        findsOneWidget,
        reason: 'task $id should render the fallback time chip',
      );
    }
    for (final hm in const <String>['14:00', '15:00']) {
      expect(find.textContaining('오늘 $hm'), findsOneWidget);
    }
    expect(find.textContaining('09:00'), findsOneWidget);
  });

  testWidgets('scheduled tasks keep schedule chip and skip fallback', (
    tester,
  ) async {
    final controller = await _createController(<Map<String, dynamic>>[
      _task(
        id: 340,
        title: '기한 있는 업무',
        status: 'in_progress',
        dueAt: _daysFromToday(1, hour: 10),
        updatedAt: _daysFromToday(-3, hour: 8),
      ),
    ]);
    addTearDown(controller.dispose);

    await _pumpBoard(tester, controller);
    await tester.pumpAndSettle();

    expect(
      find.byKey(const ValueKey('task-schedule-chip-340')),
      findsOneWidget,
    );
    expect(find.byKey(const ValueKey('task-time-chip-340')), findsNothing);
    expect(find.textContaining('내일 10:00'), findsOneWidget);
  });

  testWidgets('no overflow at 360x640 with 1.3x text scale both themes', (
    tester,
  ) async {
    final controller = await _createController(<Map<String, dynamic>>[
      _task(
        id: 350,
        title: '오버플로 점검용 긴 업무 제목 목록 줄',
        status: 'queued',
        updatedAt: _daysFromToday(0, hour: 23),
      ),
      _task(
        id: 360,
        title: 'Overflow check task with a long title',
        status: 'done',
        dueAt: _daysFromToday(2, hour: 11),
        updatedAt: _daysFromToday(-2, hour: 7),
      ),
    ]);
    addTearDown(controller.dispose);

    final errors = <FlutterErrorDetails>[];
    final originalOnError = FlutterError.onError;
    FlutterError.onError = errors.add;
    addTearDown(() => FlutterError.onError = originalOnError);

    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(tester.view.reset);

    for (final mode in const <ThemeMode>[ThemeMode.light, ThemeMode.dark]) {
      await _pumpBoard(
        tester,
        controller,
        textScale: 1.3,
        themeMode: mode,
      );
      await tester.pumpAndSettle();
    }

    expect(tester.takeException(), isNull);
    expect(
      errors.where((e) => e.toString().contains('overflowed')),
      isEmpty,
      reason: 'no RenderFlex overflow at 360x640 with 1.3x text scaling',
    );
  });
}
