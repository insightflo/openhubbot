import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/models/task_review_brief.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/home_shell.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Set in CI: each scene is saved there as a PNG for a person to look at.
final String _shotsDir = Platform.environment['JOB_CARD_SHOTS_DIR'] ?? '';
const _shotKey = ValueKey('shot');

const String _longReport =
    '검색 점검 중간 보고\n\n'
    '- 느린 검색어 12개 가운데 9개를 고쳤어요.\n'
    '- 남은 3개는 색인을 다시 만들어야 해서 밤에 돌립니다.\n'
    '- 화면에서 보이는 평균 시간은 1.8초에서 0.6초로 줄었어요.\n\n'
    '내일 아침에 남은 3개의 결과를 다시 알려 드리겠습니다.';

String _cut(String raw) {
  final clean = raw.replaceAll(RegExp(r'\s+'), ' ').trim();
  return '${clean.substring(0, 60).trimRight()}…';
}

String _ago(Duration d) =>
    DateTime.now().toUtc().subtract(d).toIso8601String();

Map<String, dynamic> _task(
  int id,
  String title,
  String status, {
  String priority = 'normal',
  String description = '',
  String? roomId,
  int? latestMessageId,
  List<Map<String, dynamic>> updates = const [],
}) => <String, dynamic>{
  'id': id,
  'title': title,
  'description': description,
  'status': status,
  'priority': priority,
  'assignees': ['bot1'],
  'responded': <String>[],
  'updates': updates,
  'latest_update': '',
  'room_id': roomId,
  'latest_message_id': latestMessageId,
  'created_at': _ago(const Duration(days: 1)),
  'updated_at': _ago(Duration(minutes: id)),
};

Map<String, dynamic> _update(
  String by,
  String kind,
  String text,
  Duration ago,
) => <String, dynamic>{'at': _ago(ago), 'by': by, 'kind': kind, 'text': text};

/// Keeps the live stream open and silent, so that no reconnect timer runs.
class _QuietClient extends HubApiClient {
  _QuietClient({required super.baseUrl, required super.token, super.httpClient});

  @override
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) => StreamController<SseEvent>().stream;
}

class _Hub {
  _Hub({this.approvals = 0});

  int approvals;
  final List<Map<String, dynamic>> patches = [];
  final List<Map<String, dynamic>> followups = [];
  int failWrites = 0;
  final Map<String, Object> prefs = <String, Object>{
    'peers_bridge.language.v1': 'ko',
    'peers_bridge.github_star_state.v1': 'starred',
  };

  late final List<Map<String, dynamic>> tasks = [
    // The schedules ended after the last report: work may still be going on.
    _task(
      1,
      '검색 속도 점검',
      'review',
      description: '느린 검색어를 찾아 고치고, 고친 뒤의 시간을 알려 주세요.',
      roomId: 'task:1',
      latestMessageId: 700,
      updates: [
        _update('bot1', 'reply', _cut(_longReport), const Duration(hours: 1)),
        _update(
          'schedule-sync',
          'status',
          '연결된 일정이 모두 끝나 완료 확인 대기',
          const Duration(minutes: 20),
        ),
      ],
    ),
    // The bot reported after the move.
    _task(
      2,
      '주간 소식지 초안',
      'review',
      priority: 'high',
      description: '이번 주 소식 3가지를 골라 초안을 써 주세요.',
      updates: [
        _update(
          'schedule-sync',
          'status',
          '연결된 일정이 모두 끝나 완료 확인 대기',
          const Duration(minutes: 9),
        ),
        _update(
          'bot1',
          'reply',
          '초안을 다 썼어요. 소식 3가지와 사진 2장을 넣었습니다.',
          const Duration(minutes: 8),
        ),
      ],
    ),
    _task(3, '서버 점검', 'in_progress', priority: 'high'),
    _task(4, '자료 정리', 'queued'),
    _task(5, '지난달 정산', 'done'),
  ];

  Map<String, dynamic> _snapshot() {
    int count(String status) =>
        tasks.where((task) => task['status'] == status).length;
    return <String, dynamic>{
      'peers': [
        {'id': 'me1', 'alias': '나', 'role': 'human', 'kind': 'human'},
        {'id': 'bot1', 'alias': '알파', 'role': 'assistant', 'kind': 'bot'},
      ].map((p) => {...p, 'status': 'online'}).toList(),
      'rooms': <Object>[],
      'recent_messages': <Object>[],
      'tasks': tasks,
      'task_counts': {
        for (final status in ['queued', 'in_progress', 'review', 'done'])
          status: count(status),
      },
      'approvals': _approvals(),
    };
  }

  List<Map<String, dynamic>> _approvals() => [
    for (var i = 0; i < approvals; i++)
      {
        'id': 800 + i,
        'title': ['소식지 보내기', '새 서버 쓰기', '글 올리기'][i % 3],
        'summary': '확인해 주세요',
        'requester_id': 'bot1',
        'requester_alias': '알파',
        'source_room_id': 'direct:bot1',
        'source_message_id': 700,
        'status': 'pending',
        'created_at': _ago(const Duration(hours: 1)),
      },
  ];

  Future<http.Response> _handle(http.Request req) async {
    http.Response json(Object body, [int status = 200]) => http.Response.bytes(
      utf8.encode(jsonEncode(body)),
      status,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );
    final path = req.url.path;
    if (path.endsWith('/api/snapshot')) return json(_snapshot());
    if (path.endsWith('/api/approvals')) return json({'approvals': _approvals()});
    if (path.endsWith('/api/messages')) {
      final inTaskRoom = req.url.queryParameters['room_id'] == 'task:1';
      return json({
        'messages': [
          if (inTaskRoom)
            {
              'id': 700,
              'from_id': 'bot1',
              'to_id': 'me1',
              'room_id': 'task:1',
              'text': _longReport,
              'sent_at': _ago(const Duration(hours: 1)),
            },
        ],
        'has_more': false,
      });
    }
    final match = RegExp(r'/api/tasks/(\d+)(/followup)?$').firstMatch(path);
    if (match != null && req.method != 'GET') {
      if (failWrites != 0) return json({'error': 'nope'}, failWrites);
      final task = tasks.firstWhere(
        (task) => '${task['id']}' == match.group(1),
      );
      final body = jsonDecode(req.body) as Map<String, dynamic>;
      if (match.group(2) != null) {
        followups.add({'id': task['id'], ...body});
        task['status'] = 'in_progress';
      } else {
        patches.add({'id': task['id'], ...body});
        task.addAll(body);
      }
      return json({'ok': true, 'task': task});
    }
    return json(<String, Object>{});
  }

  Future<HubController> connect() async {
    SharedPreferences.setMockInitialValues(prefs);
    final mock = MockClient(_handle);
    final controller = HubController(
      enableNotifications: false,
      defaultLanguage: AppLanguage.ko,
      clientFactory: (profile) => _QuietClient(
        baseUrl: profile.url,
        token: profile.token,
        httpClient: mock,
      ),
    );
    await controller.init();
    await controller.addAndActivateHub(
      name: '시험 허브',
      url: 'https://hub.example.test',
      token: 'tok',
    );
    return controller;
  }
}

Future<HubController> _pump(
  WidgetTester tester,
  _Hub hub, {
  bool dark = true,
  Size size = const Size(390, 844),
  double textScale = 1,
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  final controller = await hub.connect();
  addTearDown(controller.dispose);
  await tester.pumpWidget(
    RepaintBoundary(
      key: _shotKey,
      // Same as main.dart: every hub update rebuilds the app.
      child: ListenableBuilder(
        listenable: controller,
        builder: (_, _) => MaterialApp(
          debugShowCheckedModeBanner: false,
          theme: buildLightTheme(),
          darkTheme: buildDarkTheme(),
          themeMode: dark ? ThemeMode.dark : ThemeMode.light,
          builder: (context, child) => MediaQuery(
            data: MediaQuery.of(
              context,
            ).copyWith(textScaler: TextScaler.linear(textScale)),
            child: child!,
          ),
          home: HomeShell(controller: controller, initialTabIndex: 0),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return controller;
}

Future<void> _tapTab(WidgetTester tester, int index) async {
  await tester.tap(find.byType(NavigationDestination).at(index));
  await tester.pumpAndSettle();
}

Future<void> _shot(WidgetTester tester, String name) async {
  if (_shotsDir.isEmpty) return;
  await tester.pumpAndSettle();
  final boundary = tester.renderObject<RenderRepaintBoundary>(
    find.byKey(_shotKey),
  );
  await tester.runAsync(() async {
    final image = await boundary.toImage(pixelRatio: 2);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    final file = File('$_shotsDir/$name.png');
    await file.create(recursive: true);
    await file.writeAsBytes(bytes!.buffer.asUint8List());
    image.dispose();
  });
}

Finder _row(int id) => find.byKey(ValueKey('task-compact-tap-$id'));
Finder _sheet(int id) => find.byKey(ValueKey('task-detail-sheet-$id'));
const _nextBtn = Key('board-next-review-btn');

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    if (_shotsDir.isEmpty) return;
    final manifest = await rootBundle.loadStructuredData<List<dynamic>>(
      'FontManifest.json',
      (text) async => jsonDecode(text) as List<dynamic>,
    );
    for (final entry in manifest.cast<Map<String, dynamic>>()) {
      final loader = FontLoader(entry['family'] as String);
      for (final font in (entry['fonts'] as List).cast<Map<String, dynamic>>()) {
        loader.addFont(rootBundle.load(font['asset'] as String));
      }
      await loader.load();
    }
  });

  group('TaskReviewBrief', () {
    TaskItem item(List<Map<String, dynamic>> updates) =>
        TaskItem.fromJson(_task(9, 't', 'review', updates: updates));
    final move = _update(
      'schedule-sync',
      'status',
      '연결된 일정이 모두 끝나 완료 확인 대기',
      const Duration(minutes: 5),
    );
    final report = _update('bot1', 'reply', '끝났어요', const Duration(hours: 1));

    test('says when no report followed the automatic move', () {
      final brief = TaskReviewBrief.fromTask(item([report, move]));
      expect(brief.movedBySchedule, isTrue);
      expect(brief.reportIsOlderThanMove, isTrue);
      expect(brief.report!.text, '끝났어요');
    });

    test('a report after the move clears the warning', () {
      final brief = TaskReviewBrief.fromTask(item([move, report]));
      expect(brief.movedBySchedule, isTrue);
      expect(brief.reportIsOlderThanMove, isFalse);
    });

    test('a follow-up or a reopened schedule ends the automatic move', () {
      for (final later in [
        _update('me1', 'followup', '더 해 주세요', Duration.zero),
        _update('schedule-sync', 'status', '연결된 일정이 다시 열려 대기 전환', Duration.zero),
      ]) {
        final brief = TaskReviewBrief.fromTask(item([report, move, later]));
        expect(brief.movedBySchedule, isFalse);
        expect(brief.reportIsOlderThanMove, isFalse);
      }
    });

    test('keeps evidence apart and skips what people wrote', () {
      final brief = TaskReviewBrief.fromTask(
        item([
          report,
          _update('bot1', 'status', '근거: 시험 12건 통과', Duration.zero),
          _update('me1', 'note', '내 메모', Duration.zero),
        ]),
        isHuman: (id) => id == 'me1',
      );
      expect(brief.evidence, '시험 12건 통과');
      expect(brief.report!.text, '끝났어요');
    });

    test('has no report when the log has none', () {
      expect(TaskReviewBrief.fromTask(item([move])).report, isNull);
    });

    test('takes a full text only from the same bot and the same start', () {
      ChatMessage message(String from, String text) => ChatMessage.fromJson({
        'id': 1,
        'from_id': from,
        'to_id': 'me1',
        'text': text,
        'sent_at': _ago(Duration.zero),
      });
      final entry = TaskUpdateEntry(
        at: '',
        by: 'bot1',
        kind: 'reply',
        text: _cut(_longReport),
      );
      expect(isFullTextOfTaskReport(message('bot1', _longReport), entry), isTrue);
      expect(isFullTextOfTaskReport(message('me1', _longReport), entry), isFalse);
      expect(isFullTextOfTaskReport(message('bot1', '다른 글'), entry), isFalse);
    });
  });

  group('Board badge', () {
    testWidgets('a tap lists exactly what the badge counts', (tester) async {
      final hub = _Hub();
      await _pump(tester, hub);
      await _tapTab(tester, 1);
      expect(find.text('다음 확인할 업무 (2)'), findsOneWidget);
      expect(_row(1), findsOneWidget);
      expect(_row(2), findsOneWidget);
      expect(_row(3), findsNothing);
      expect(_row(4), findsNothing);
      await _shot(tester, 'badge-1-board');
    });

    testWidgets('drops other filters, and puts them back when nothing waits', (
      tester,
    ) async {
      final hub = _Hub();
      final controller = await _pump(tester, hub);
      await _tapTab(tester, 1);
      await tester.tap(find.byKey(const ValueKey('board-filter-status-all')));
      await tester.pumpAndSettle();
      final high = find.byKey(const ValueKey('board-filter-high'));
      await tester.ensureVisible(high);
      await tester.tap(high);
      await tester.pumpAndSettle();
      expect(_row(1), findsNothing);
      expect(_row(3), findsOneWidget);

      await _tapTab(tester, 0);
      await _tapTab(tester, 1);
      expect(_row(1), findsOneWidget);
      expect(_row(2), findsOneWidget);
      expect(_row(3), findsNothing);

      for (final task in hub.tasks) {
        if (task['status'] == 'review') task['status'] = 'done';
      }
      await controller.refresh();
      await tester.pumpAndSettle();
      expect(find.byKey(_nextBtn), findsNothing);
      await _tapTab(tester, 1);
      expect(_row(3), findsOneWidget, reason: 'the earlier filter is back');
      expect(_row(4), findsNothing);
    });

    testWidgets('unfolds a folded review section', (tester) async {
      final hub = _Hub()..prefs['peers_bridge.boardGroupBy'] = 'priority';
      await _pump(tester, hub);
      await _tapTab(tester, 1);
      await tester.tap(find.byKey(const ValueKey('board-swimlane-header-high')));
      await tester.pumpAndSettle();
      expect(_row(2), findsNothing);
      await _tapTab(tester, 1);
      expect(_row(2), findsOneWidget);
    });

    testWidgets('leaves the timeline for the review list', (tester) async {
      await _pump(tester, _Hub());
      await _tapTab(tester, 1);
      await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
      await tester.pumpAndSettle();
      expect(_row(1), findsNothing);
      await _tapTab(tester, 1);
      expect(_row(1), findsOneWidget);
    });

    testWidgets('the button walks through every waiting task', (tester) async {
      await _pump(tester, _Hub());
      await _tapTab(tester, 1);
      for (final id in [2, 1, 2]) {
        await tester.tap(find.byKey(_nextBtn));
        await tester.pumpAndSettle();
        expect(_sheet(id), findsOneWidget);
        Navigator.of(tester.element(_sheet(id))).pop();
        await tester.pumpAndSettle();
      }
    });
  });

  group('Review task', () {
    Future<_Hub> open(WidgetTester tester, int id) async {
      final hub = _Hub();
      await _pump(tester, hub);
      await _tapTab(tester, 1);
      await tester.tap(_row(id));
      await tester.pumpAndSettle();
      expect(_sheet(id), findsOneWidget);
      return hub;
    }

    testWidgets('shows what to check before any form', (tester) async {
      await open(tester, 1);
      expect(find.byKey(const Key('task-review-panel')), findsOneWidget);
      expect(find.textContaining('아직 진행 중일 수 있어요'), findsOneWidget);
      expect(find.textContaining('느린 검색어를 찾아'), findsOneWidget);
      expect(
        find.textContaining('남은 3개의 결과를 다시', findRichText: true),
        findsOneWidget,
        reason: 'the whole report replaces the shortened one',
      );
      expect(find.text('맡긴 일이 끝났나요?'), findsOneWidget);
      expect(find.byKey(const Key('task-detail-title-field')), findsNothing);
      await _shot(tester, 'badge-2-review-still-running');
    });

    testWidgets('has no warning when the bot reported after the move', (
      tester,
    ) async {
      await open(tester, 2);
      expect(find.textContaining('자동으로 넘어왔어요'), findsOneWidget);
      expect(find.textContaining('아직 진행 중일 수'), findsNothing);
      expect(
        find.textContaining('초안을 다 썼어요', findRichText: true),
        findsWidgets,
      );
      await _shot(tester, 'badge-3-review-reported');
    });

    testWidgets('yes marks it done and closes the sheet', (tester) async {
      final hub = await open(tester, 2);
      await tester.tap(find.byKey(const Key('task-review-done-btn')));
      await tester.pumpAndSettle();
      expect(hub.patches, [
        {'id': 2, 'status': 'done'},
      ]);
      expect(_sheet(2), findsNothing);
      expect(find.text('다음 확인할 업무 (1)'), findsOneWidget);
    });

    testWidgets('not yet sends the bot back to work', (tester) async {
      final hub = await open(tester, 2);
      await tester.tap(find.byKey(const Key('task-review-more-btn')));
      await tester.pumpAndSettle();
      final field = find.byKey(const Key('task-review-more-field'));
      await tester.ensureVisible(field);
      await tester.enterText(field, '사진을 한 장 더 넣어 주세요');
      await tester.pumpAndSettle();
      final send = find.byKey(const Key('task-review-more-send-btn'));
      await tester.ensureVisible(send);
      await tester.tap(send);
      await tester.pumpAndSettle();
      expect(hub.followups.single['text'], '사진을 한 장 더 넣어 주세요');
      expect(hub.patches, isEmpty);
      expect(_sheet(2), findsNothing);
    });

    testWidgets('a failed answer stays open and says so', (tester) async {
      final hub = await open(tester, 2);
      hub.failWrites = 500;
      await tester.tap(find.byKey(const Key('task-review-done-btn')));
      await tester.pumpAndSettle();
      expect(_sheet(2), findsOneWidget);
      expect(find.byKey(const Key('task-review-failed')), findsOneWidget);
      expect(
        tester
            .widget<FilledButton>(find.byKey(const Key('task-review-done-btn')))
            .onPressed,
        isNotNull,
      );
      expect(find.byKey(const Key('task-detail-title-field')), findsNothing);
    });

    testWidgets('the form is one tap away', (tester) async {
      await open(tester, 2);
      final edit = find.byKey(const Key('task-review-edit-btn'));
      await tester.ensureVisible(edit);
      await tester.tap(edit);
      await tester.pumpAndSettle();
      await tester.scrollUntilVisible(
        find.byKey(const Key('task-detail-title-field')),
        120,
        scrollable: find
            .descendant(of: _sheet(2), matching: find.byType(Scrollable))
            .first,
      );
      expect(find.byKey(const Key('task-detail-title-field')), findsOneWidget);
    });

    testWidgets('other tasks still open on the form', (tester) async {
      await _pump(tester, _Hub());
      await _tapTab(tester, 1);
      await tester.tap(find.byKey(const ValueKey('board-filter-status-all')));
      await tester.pumpAndSettle();
      await tester.tap(_row(3));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('task-review-panel')), findsNothing);
      expect(find.byKey(const Key('task-detail-title-field')), findsOneWidget);
    });
  });

  group('Manage badge', () {
    testWidgets('lists the approvals it counts and opens them', (tester) async {
      await _pump(tester, _Hub(approvals: 3));
      await _tapTab(tester, 2);
      expect(find.text('승인을 기다리는 일 (3)'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('manage-pending-approval-800')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('manage-pending-approval-802')),
        findsNothing,
      );
      expect(find.text('나머지 1건 모두 보기'), findsOneWidget);
      await _shot(tester, 'badge-4-manage');

      await tester.tap(
        find.byKey(const ValueKey('manage-pending-approval-801')),
      );
      // The approval card keeps animating, so the room never settles.
      await tester.pump();
      await tester.pump(const Duration(seconds: 1));
      final room = tester.widget<ChatRoomScreen>(find.byType(ChatRoomScreen));
      expect(room.initialApprovalId, 801);
      expect(room.roomId, 'direct:bot1');
      Navigator.of(
        tester.element(find.byType(ChatRoomScreen)),
      ).popUntil((route) => route.isFirst);
      await tester.pumpAndSettle();
      expect(
        tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
        2,
      );
    });

    testWidgets('the rest opens the inbox', (tester) async {
      await _pump(tester, _Hub(approvals: 3));
      await _tapTab(tester, 2);
      await tester.tap(find.byKey(const Key('manage-pending-approvals-all')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('ceo-inbox-sheet')), findsOneWidget);
    });

    testWidgets('shows nothing extra when nothing waits', (tester) async {
      await _pump(tester, _Hub());
      await _tapTab(tester, 2);
      expect(find.byKey(const Key('manage-pending-approvals')), findsNothing);
    });
  });

  testWidgets('fits 360x640 at 1.3x in both themes', (tester) async {
    for (final dark in [true, false]) {
      final name = dark ? 'dark' : 'light';
      await _pump(
        tester,
        _Hub(approvals: 3),
        dark: dark,
        size: const Size(360, 640),
        textScale: 1.3,
      );
      await _tapTab(tester, 2);
      expect(tester.takeException(), isNull, reason: 'manage $name');
      await _shot(tester, 'badge-5-small-manage-$name');
      await _tapTab(tester, 1);
      expect(tester.takeException(), isNull, reason: 'board $name');
      expect(
        tester.getSize(find.byKey(_nextBtn)).height,
        greaterThanOrEqualTo(48),
      );
      await tester.ensureVisible(_row(1));
      await tester.tap(_row(1));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull, reason: 'review $name');
      await _shot(tester, 'badge-6-small-review-$name');
      Navigator.of(tester.element(_sheet(1))).pop();
      await tester.pumpAndSettle();
      await tester.pumpWidget(const SizedBox.shrink());
    }
  });
}
