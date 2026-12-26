import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/models/workspace_route.dart';
import 'package:peers_bridge_mobile/screens/board_tab.dart';
import 'package:peers_bridge_mobile/screens/bot_schedule_view.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/home_shell.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/services/notification_service.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

BotScheduleItem _schedule({
  int id = 7,
  String botId = 'scout',
  String botName = 'Scout',
  String theme = 'Launch readiness',
  String title = 'Prepare rollout',
  String why = 'Protect the release window',
  String details = '',
  String? scheduledAt,
  int durationMin = 60,
  String status = 'pending',
  int? taskId,
  String? roomId,
  String updatedAt = '2026-12-15T08:00:00Z',
}) {
  final start =
      scheduledAt ??
      DateTime.now().toUtc().add(const Duration(hours: 2)).toIso8601String();
  final parsed = DateTime.tryParse(start)?.toUtc() ?? DateTime.now().toUtc();
  return BotScheduleItem(
    id: id,
    botId: botId,
    botName: botName,
    botStatus: 'online',
    theme: theme,
    title: title,
    why: why,
    details: details,
    scheduledAt: parsed.toIso8601String(),
    endAt: parsed.add(Duration(minutes: durationMin)).toIso8601String(),
    durationMin: durationMin,
    status: status,
    taskId: taskId,
    roomId: roomId,
    source: 'human',
    createdBy: 'human',
    updatedBy: 'human',
    createdAt: '2026-12-15T07:00:00Z',
    updatedAt: updatedAt,
  );
}

Map<String, dynamic> _scheduleJson(BotScheduleItem item) => <String, dynamic>{
  'id': item.id,
  'bot_id': item.botId,
  'bot_name': item.botName,
  'bot_status': item.botStatus,
  'bot_activity': item.botActivity,
  'theme': item.theme,
  'title': item.title,
  'why': item.why,
  'details': item.details,
  'scheduled_at': item.scheduledAt,
  'end_at': item.endAt,
  'duration_min': item.durationMin,
  'status': item.status,
  'deferred_from': item.deferredFrom,
  'defer_reason': item.deferReason,
  'task_id': item.taskId,
  'room_id': item.roomId,
  'source': item.source,
  'created_by': item.createdBy,
  'updated_by': item.updatedBy,
  'created_at': item.createdAt,
  'updated_at': item.updatedAt,
};

TaskItem _task({
  int id = 501,
  String title = 'Unblock API migration',
  String description = 'Review the generated migration plan.',
  String status = 'review',
  String priority = 'high',
  List<String> assignees = const ['scout'],
  String? roomId = 'task:501',
  String? dueAt,
}) => TaskItem(
  id: id,
  title: title,
  description: description,
  status: status,
  priority: priority,
  assignees: assignees,
  roomId: roomId,
  createdAt: '2026-12-15T07:00:00Z',
  updatedAt: '2026-12-15T08:00:00Z',
  dueAt: dueAt,
);

HubSnapshot _snapshot({
  List<TaskItem>? tasks,
  List<HumanApproval>? approvals,
  int? eventSeq,
}) => HubSnapshot(
  peers: const [
    PeerInfo(id: 'me', alias: 'CEO', role: 'human', status: 'online'),
    PeerInfo(id: 'scout', alias: 'Scout', role: 'openbot', status: 'online'),
    PeerInfo(
      id: 'builder',
      alias: 'Builder',
      role: 'openbot',
      status: 'online',
    ),
  ],
  recentMessages: const [],
  rooms: const [
    ChatRoomInfo(id: 'room-ops', name: 'Ops War Room', members: ['scout']),
  ],
  tasks: tasks ?? const [],
  taskCounts: const {'queued': 0, 'in_progress': 0, 'review': 1, 'done': 0},
  autoTaskEnabled: false,
  approvals: approvals ?? const [],
  pendingApprovalsCount: (approvals ?? const <HumanApproval>[])
      .where((approval) => approval.isPending)
      .length,
  eventSeq: eventSeq,
);

BotSchedulesSummary _summaryFor(List<BotScheduleItem> rows) {
  var pending = 0;
  var done = 0;
  var hold = 0;
  var deferred = 0;
  for (final row in rows) {
    switch (row.status) {
      case 'done':
        done++;
      case 'hold':
        hold++;
      case 'deferred':
        deferred++;
      default:
        pending++;
    }
  }
  return BotSchedulesSummary(
    total: rows.length,
    pending: pending,
    done: done,
    hold: hold,
    deferred: deferred,
    updatedAt: '2026-12-15T08:00:00Z',
  );
}

CeoInboxSnapshot _emptyInbox() => const CeoInboxSnapshot(
  ok: true,
  generatedAt: '2026-12-15T08:00:00Z',
  counts: CeoInboxCounts(
    decide: 0,
    unblock: 0,
    respond: 0,
    activity: 0,
    totalAction: 0,
  ),
);

class _WorkspaceTestClient extends HubApiClient {
  _WorkspaceTestClient({
    HubSnapshot? snapshot,
    List<BotScheduleItem>? schedules,
  }) : snapshot = snapshot ?? _snapshot(),
       schedules = List<BotScheduleItem>.from(schedules ?? const []),
       super(
         baseUrl: 'https://workspace-test.example.test',
         token: 'tok',
         httpClient: MockClient(
           (_) async => http.Response(
             '{}',
             200,
             headers: {'content-type': 'application/json'},
           ),
         ),
       );

  HubSnapshot snapshot;
  final List<BotScheduleItem> schedules;
  final List<BotScheduleBotLane> bots = const [
    BotScheduleBotLane(id: 'scout', name: 'Scout', status: 'online'),
    BotScheduleBotLane(id: 'builder', name: 'Builder', status: 'online'),
  ];

  int snapshotCalls = 0;
  int fetchScheduleCalls = 0;
  bool manualScheduleFetches = false;
  final List<Completer<BotSchedulesResponse>> scheduleFetchCompleters =
      <Completer<BotSchedulesResponse>>[];

  bool manualCreates = false;
  final List<Completer<BotScheduleItem>> createCompleters =
      <Completer<BotScheduleItem>>[];
  bool manualUpdates = false;
  final List<Completer<BotScheduleItem>> updateCompleters =
      <Completer<BotScheduleItem>>[];
  final List<Map<String, dynamic>> updateCalls = <Map<String, dynamic>>[];
  final List<Map<String, dynamic>> createCalls = <Map<String, dynamic>>[];
  final List<int> directScheduleCalls = <int>[];
  final List<int> directTaskCalls = <int>[];
  final Map<int, BotScheduleItem> directSchedules = <int, BotScheduleItem>{};
  final Map<int, TaskItem> directTasks = <int, TaskItem>{};
  final List<int> decisionCalls = <int>[];
  bool manualApprovalFetches = false;
  final List<Completer<List<HumanApproval>>> approvalFetchCompleters =
      <Completer<List<HumanApproval>>>[];
  final List<String?> sseResumeIds = <String?>[];
  final List<StreamController<SseEvent>> sseControllers =
      <StreamController<SseEvent>>[];
  int _nextCreatedScheduleId = 900;

  BotSchedulesResponse schedulesResponse() => BotSchedulesResponse(
    ok: true,
    timezone: 'Asia/Seoul',
    schedules: List<BotScheduleItem>.unmodifiable(schedules),
    bots: bots,
    counts: _summaryFor(schedules),
    themes: schedules.map((row) => row.theme).toSet().toList(),
  );

  @override
  Future<HubSnapshot> fetchSnapshot() async {
    snapshotCalls++;
    return snapshot;
  }

  @override
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) {
    sseResumeIds.add(lastEventId);
    final controller = StreamController<SseEvent>.broadcast();
    sseControllers.add(controller);
    return controller.stream;
  }

  void emit(SseEvent event) {
    sseControllers.last.add(event);
  }

  @override
  Future<BotSchedulesResponse> fetchBotSchedules({
    String? from,
    String? to,
    String? botId,
    String? status,
    String? theme,
    String? query,
    int? limit,
  }) async {
    fetchScheduleCalls++;
    if (manualScheduleFetches) {
      final completer = Completer<BotSchedulesResponse>();
      scheduleFetchCompleters.add(completer);
      return completer.future;
    }
    return schedulesResponse();
  }

  @override
  Future<BotScheduleItem> createBotSchedule({
    int? id,
    required String botId,
    required String theme,
    required String title,
    required String why,
    required String scheduledAt,
    int durationMin = 60,
    String status = 'pending',
    String details = '',
    String? deferredFrom,
    String deferReason = '',
    int? taskId,
    String? roomId,
    String source = 'human',
    String createdBy = 'human',
    String updatedBy = 'human',
  }) async {
    createCalls.add(<String, dynamic>{
      'bot_id': botId,
      'theme': theme,
      'title': title,
      'why': why,
      'scheduled_at': scheduledAt,
      'duration_min': durationMin,
      'status': status,
      'details': details,
      'task_id': taskId,
      'room_id': roomId,
    });
    if (manualCreates) {
      final completer = Completer<BotScheduleItem>();
      createCompleters.add(completer);
      return completer.future;
    }
    final start = DateTime.parse(scheduledAt).toUtc();
    final created = BotScheduleItem(
      id: id ?? _nextCreatedScheduleId++,
      botId: botId,
      botName: bots
          .firstWhere(
            (bot) => bot.id == botId,
            orElse: () => BotScheduleBotLane(id: botId, name: botId),
          )
          .name,
      botStatus: 'online',
      theme: theme,
      title: title,
      why: why,
      details: details,
      scheduledAt: start.toIso8601String(),
      endAt: start.add(Duration(minutes: durationMin)).toIso8601String(),
      durationMin: durationMin,
      status: status,
      deferredFrom: deferredFrom,
      deferReason: deferReason,
      taskId: taskId,
      roomId: roomId,
      source: source,
      createdBy: createdBy,
      updatedBy: updatedBy,
      createdAt: '2026-12-15T08:00:00Z',
      updatedAt: '2026-12-15T08:00:00Z',
    );
    schedules.add(created);
    return created;
  }

  @override
  Future<BotScheduleItem> updateBotSchedule(
    int scheduleId, {
    String? botId,
    String? theme,
    String? title,
    String? why,
    String? details,
    String? scheduledAt,
    int? durationMin,
    String? status,
    String? deferredFrom,
    bool clearDeferredFrom = false,
    String? deferReason,
    int? taskId,
    String? roomId,
    String updatedBy = 'human',
  }) async {
    updateCalls.add(<String, dynamic>{
      'id': scheduleId,
      'scheduled_at': scheduledAt,
      'duration_min': durationMin,
      'status': status,
      'title': title,
    });
    if (manualUpdates) {
      final completer = Completer<BotScheduleItem>();
      updateCompleters.add(completer);
      return completer.future;
    }
    final idx = schedules.indexWhere((row) => row.id == scheduleId);
    if (idx < 0) throw HubApiException('schedule not found', statusCode: 404);
    final current = schedules[idx];
    final nextStart = scheduledAt ?? current.scheduledAt;
    final nextDuration = durationMin ?? current.durationMin;
    final start = DateTime.parse(nextStart).toUtc();
    final updated = current.copyWith(
      botId: botId,
      theme: theme,
      title: title,
      why: why,
      details: details,
      scheduledAt: nextStart,
      endAt: start.add(Duration(minutes: nextDuration)).toIso8601String(),
      durationMin: durationMin,
      status: status,
      deferredFrom: deferredFrom,
      clearDeferredFrom: clearDeferredFrom,
      deferReason: deferReason,
      taskId: taskId,
      roomId: roomId,
      updatedBy: updatedBy,
      updatedAt: '2026-12-15T09:00:00Z',
    );
    schedules[idx] = updated;
    return updated;
  }

  @override
  Future<BotScheduleItem> fetchBotSchedule(int scheduleId) async {
    directScheduleCalls.add(scheduleId);
    final direct = directSchedules[scheduleId];
    if (direct == null) {
      throw HubApiException('schedule not found', statusCode: 404);
    }
    return direct;
  }

  @override
  Future<TaskItem> fetchTask(int taskId) async {
    directTaskCalls.add(taskId);
    final direct = directTasks[taskId];
    if (direct == null) {
      throw HubApiException('task not found', statusCode: 404);
    }
    return direct;
  }

  @override
  Future<List<HumanApproval>> fetchApprovals({String status = 'all'}) async {
    if (manualApprovalFetches) {
      final completer = Completer<List<HumanApproval>>();
      approvalFetchCompleters.add(completer);
      return completer.future;
    }
    return snapshot.approvals;
  }

  @override
  Future<HumanApproval> decideApproval(
    int approvalId, {
    required String decision,
    String? note,
    String? decidedBy,
    String? selectedOption,
    List<String>? selectedOptions,
    String? otherText,
    Map<String, dynamic>? answers,
    String? vaultAdminToken,
    bool secretCapable = false,
  }) async {
    decisionCalls.add(approvalId);
    throw StateError('deep links must never execute approval decisions');
  }

  @override
  Future<MessagePage> fetchRoomMessages(
    String roomId, {
    int limit = 50,
    int? beforeId,
  }) async {
    return MessagePage(
      messages: [
        ChatMessage(
          id: 901,
          fromId: 'scout',
          toId: 'me',
          roomId: roomId,
          text: 'Approval context message',
          sentAt: '2026-12-15T08:00:00Z',
          delivered: true,
        ),
      ],
      hasMore: false,
    );
  }

  @override
  Future<CeoInboxSnapshot> fetchInbox({
    int limit = 50,
    String? viewerId,
  }) async => _emptyInbox();

  @override
  Future<VersionInfo> fetchVersionInfo({
    String appVersion = '0.0.0',
    bool refresh = false,
  }) async => VersionInfo(serverVersion: appVersion, appVersion: appVersion);

  @override
  Future<VoiceSttConfig> fetchVoiceConfig() async => const VoiceSttConfig();

  @override
  Future<TelephonyConfig> fetchTelephonyConfig() async =>
      const TelephonyConfig.empty();
}

Future<({HubController controller, _WorkspaceTestClient client})>
_createController({
  _WorkspaceTestClient? client,
  AppLanguage language = AppLanguage.en,
  Map<String, Object> initialPrefs = const {},
  HubApiClient Function(HubProfile profile)? clientFactory,
}) async {
  SharedPreferences.setMockInitialValues(initialPrefs);
  final effectiveClient = client ?? _WorkspaceTestClient();
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: language,
    reconnectDelays: const [Duration(milliseconds: 20)],
    clientFactory: clientFactory ?? (_) => effectiveClient,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Workspace Test Hub',
    url: 'https://workspace-test.example.test',
    token: 'tok',
  );
  await Future<void>.microtask(() {});
  return (controller: controller, client: effectiveClient);
}

Future<void> _pumpBoard(
  WidgetTester tester,
  HubController controller, {
  ThemeMode themeMode = ThemeMode.light,
  double textScale = 1.0,
  Size? size,
}) async {
  tester.view.physicalSize = size ?? const Size(390, 844);
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  await tester.pumpWidget(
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
  await tester.pumpAndSettle();
}

http.StreamedResponse _jsonStreamResponse(
  Map<String, dynamic> body, {
  int status = 200,
}) {
  return http.StreamedResponse(
    Stream.value(utf8.encode(jsonEncode(body))),
    status,
    headers: const {'content-type': 'application/json'},
  );
}

String _sseFrame({
  required String event,
  required Map<String, dynamic> data,
  String? id,
  bool includeId = false,
}) {
  final buffer = StringBuffer()
    ..writeln('event: $event')
    ..writeln('data: ${jsonEncode(data)}');
  if (includeId) buffer.writeln('id: ${id ?? ''}');
  buffer.writeln();
  return buffer.toString();
}

class _WireHarness {
  _WireHarness() {
    mockClient = MockClient.streaming((request, bodyStream) async {
      final path = request.url.path;
      if (request.method == 'GET' && path.endsWith('/api/stream')) {
        lastEventIds.add(request.headers['Last-Event-ID']);
        final controller = StreamController<List<int>>();
        streamControllers.add(controller);
        return http.StreamedResponse(
          controller.stream,
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }
      if (request.method == 'GET' && path.endsWith('/api/snapshot')) {
        snapshotCalls++;
        if (pauseSnapshots) {
          final gate = Completer<void>();
          snapshotGates.add(gate);
          await gate.future;
        }
        if (failNextSnapshots > 0) {
          failNextSnapshots--;
          return _jsonStreamResponse(const {
            'error': 'resync failed',
          }, status: 500);
        }
        return _jsonStreamResponse(snapshotBody);
      }
      return _jsonStreamResponse(const {'ok': true});
    });
  }

  late final MockClient mockClient;
  final List<StreamController<List<int>>> streamControllers =
      <StreamController<List<int>>>[];
  final List<String?> lastEventIds = <String?>[];
  final List<Completer<void>> snapshotGates = <Completer<void>>[];
  int snapshotCalls = 0;
  int failNextSnapshots = 0;
  bool pauseSnapshots = false;
  Map<String, dynamic> snapshotBody = _snapshotWire(eventSeq: 12);

  static Map<String, dynamic> _snapshotWire({
    int? eventSeq,
    String taskTitle = 'Base task',
  }) {
    final body = <String, dynamic>{
      'peers': const [
        {'id': 'me', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
        {
          'id': 'scout',
          'alias': 'Scout',
          'role': 'openbot',
          'status': 'online',
        },
      ],
      'rooms': const [],
      'recent_messages': const [],
      'tasks': [
        {
          'id': 501,
          'title': taskTitle,
          'description': '',
          'status': 'review',
          'priority': 'normal',
          'assignees': const ['scout'],
        },
      ],
      'task_counts': const {'review': 1},
      'auto_task_enabled': false,
    };
    if (eventSeq != null) body['event_seq'] = eventSeq;
    return body;
  }

  void setSnapshot({int? eventSeq, String taskTitle = 'Base task'}) {
    snapshotBody = _snapshotWire(eventSeq: eventSeq, taskTitle: taskTitle);
  }

  void emit(String frame) {
    streamControllers.last.add(utf8.encode(frame));
  }

  Future<void> closeLastStream() async {
    await streamControllers.last.close();
  }
}

Future<({HubController controller, _WireHarness wire})> _createWireController(
  _WireHarness wire,
) async {
  SharedPreferences.setMockInitialValues({});
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: AppLanguage.en,
    reconnectDelays: const [Duration(milliseconds: 20)],
    maxReconnectAttempts: 3,
    clientFactory: (profile) => HubApiClient(
      baseUrl: profile.url,
      token: profile.token,
      httpClient: wire.mockClient,
    ),
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Wire Hub',
    url: 'https://wire.example.test',
    token: 'tok',
  );
  await Future<void>.microtask(() {});
  return (controller: controller, wire: wire);
}

Map<String, dynamic> _taskDelta({
  required int cursor,
  required String title,
  bool contiguous = true,
}) => <String, dynamic>{
  'cursor': cursor,
  'contiguous': contiguous,
  'kind': 'task',
  'op': 'upsert',
  'patch': <String, dynamic>{'id': 501, 'title': title},
};

Future<void> _flushAsync([int turns = 4]) async {
  for (var i = 0; i < turns; i++) {
    await Future<void>.microtask(() {});
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('A11 WorkspaceRoute parse/serialize', () {
    test('round-trips board, schedule, room, and object routes', () {
      final cases = <String>[
        '#board?status=review&priority=high&assignee=scout&q=release%20gate&sort=priority&view=list',
        '#board',
        '#schedule?date=2026-12-20&status=pending&bot=scout&q=launch&view=timeline&id=77',
        '#schedule',
        '#room=room-ops',
        '#room=task:501',
        '#object=task:501',
        '#object=schedule:77',
        '#object=approval:42',
      ];
      for (final raw in cases) {
        final route = WorkspaceRoute.parse(raw);
        expect(route, isNotNull, reason: raw);
        final serialized = route!.serialize();
        final reparsed = WorkspaceRoute.parse(serialized);
        expect(reparsed, isNotNull, reason: serialized);
        expect(reparsed!.serialize(), serialized);
        expect(reparsed.type, route.type);
        expect(reparsed.objectType, route.objectType);
        expect(reparsed.objectId, route.objectId);
        expect(reparsed.roomId, route.roomId);
      }
    });

    test('rejects malformed links instead of treating them as rooms', () {
      final invalid = <String>[
        '',
        '#',
        'board',
        '#unknown',
        '#room=',
        '#room=bad?x=1',
        '#board?unknown=1',
        '#board?status=bogus',
        '#board?status=review&status=done',
        '#board?status',
        '#schedule?date=2026-02-31',
        '#schedule?id=0',
        '#object=task:0',
        '#object=schedule:-1',
        '#object=approval:abc',
        '#object=document:7',
        '#object=task:1:2',
        '#room=has white space',
        '#room=%',
        '#board?q=%',
        '#schedule?bot=%',
      ];
      for (final raw in invalid) {
        expect(WorkspaceRoute.parse(raw), isNull, reason: raw);
      }
    });
  });

  group('A4 timeblocking optimistic overlay and rollback', () {
    testWidgets(
      'delayed GET cannot clobber optimistic PATCH; rollback preserves newer SSE and shows SnackBar',
      (tester) async {
        final initial = _schedule(
          id: 7,
          title: 'Original rollout slot',
          status: 'pending',
          scheduledAt: '2026-12-20T09:00:00Z',
        );
        final client = _WorkspaceTestClient(
          snapshot: _snapshot(),
          schedules: [initial],
        );
        final fixture = await _createController(client: client);
        addTearDown(fixture.controller.dispose);
        await fixture.controller.loadBotSchedules();
        await _pumpBoard(tester, fixture.controller);

        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();
        await tester.ensureVisible(
          find.byKey(const ValueKey('schedule-card-7')),
        );
        await tester.tap(find.byKey(const ValueKey('schedule-card-7')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('schedule-inspector-sheet')),
          findsOneWidget,
        );

        client.manualScheduleFetches = true;
        final delayedGet = fixture.controller.loadBotSchedules(silent: true);
        await _flushAsync();
        expect(client.scheduleFetchCompleters, hasLength(1));

        client.manualUpdates = true;
        await tester.tap(find.byKey(const ValueKey('schedule-shift-plus-15')));
        await _flushAsync();
        expect(client.updateCompleters, hasLength(1));
        expect(fixture.controller.botSchedules.single.id, 7);
        expect(
          fixture.controller.botSchedules.single.scheduledAt,
          isNot(initial.scheduledAt),
          reason: 'the optimistic quick-shift overlay is visible immediately',
        );
        final optimisticStart =
            fixture.controller.botSchedules.single.scheduledAt;

        client.scheduleFetchCompleters.first.complete(
          client.schedulesResponse(),
        );
        await delayedGet;
        await _flushAsync();
        expect(
          fixture.controller.botSchedules.single.scheduledAt,
          optimisticStart,
          reason: 'delayed GET must be rebased under the optimistic overlay',
        );

        final newer = initial.copyWith(
          title: 'SSE authoritative update',
          status: 'hold',
          updatedAt: '2026-12-15T09:30:00Z',
        );
        client.emit(
          SseEvent(
            event: 'delta',
            id: 'sse-newer-1',
            data: jsonEncode(<String, dynamic>{
              'cursor': 1,
              'kind': 'schedule',
              'op': 'upsert',
              'schedule': _scheduleJson(newer),
            }),
          ),
        );
        await _flushAsync();

        client.updateCompleters.first.completeError(
          HubApiException('patch failed', statusCode: 500),
        );
        await tester.pumpAndSettle();

        final visible = fixture.controller.botSchedules.single;
        expect(visible.title, 'SSE authoritative update');
        expect(visible.status, 'hold');
        expect(
          find.textContaining('Schedule change rolled back:'),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
      },
    );

    test('hub switch discards stale in-flight PATCH completion', () async {
      final first = _WorkspaceTestClient(
        snapshot: _snapshot(),
        schedules: [_schedule(id: 7)],
      );
      final second = _WorkspaceTestClient(snapshot: _snapshot(), schedules: []);
      final clients = <String, _WorkspaceTestClient>{
        'https://one.example.test': first,
        'https://two.example.test': second,
      };
      SharedPreferences.setMockInitialValues({});
      final controller = HubController(
        enableNotifications: false,
        defaultLanguage: AppLanguage.en,
        clientFactory: (profile) => clients[profile.url] ?? second,
      );
      addTearDown(controller.dispose);
      await controller.init();
      await controller.addAndActivateHub(
        name: 'One',
        url: 'https://one.example.test',
        token: 'tok',
      );
      await controller.loadBotSchedules();
      expect(controller.botSchedules.single.id, 7);

      first.manualUpdates = true;
      final patchFuture = controller.updateBotSchedule(7, status: 'done');
      await _flushAsync();
      expect(first.updateCompleters, hasLength(1));

      final switchFuture = controller.addAndActivateHub(
        name: 'Two',
        url: 'https://two.example.test',
        token: 'tok',
      );
      await switchFuture;
      first.updateCompleters.first.complete(_schedule(id: 7, status: 'done'));
      await patchFuture;
      await _flushAsync();

      expect(
        controller.botSchedules.where((row) => row.id == 7),
        isEmpty,
        reason: 'stale completion from the previous hub must not be upserted',
      );
      expect(controller.activeHub?.url, 'https://two.example.test');
    });

    test(
      'PATCH failure after a non-silent window reload removes the rejected overlay',
      () async {
        final initial = _schedule(id: 7, status: 'pending');
        final client = _WorkspaceTestClient(
          snapshot: _snapshot(),
          schedules: [initial],
        );
        final fixture = await _createController(client: client);
        addTearDown(fixture.controller.dispose);
        await fixture.controller.loadBotSchedules();
        expect(fixture.controller.botSchedules.single.status, 'pending');

        client.manualUpdates = true;
        final patchFuture = fixture.controller.updateBotSchedule(
          7,
          status: 'done',
        );
        await _flushAsync();
        expect(client.updateCompleters, hasLength(1));
        expect(fixture.controller.botSchedules.single.status, 'done');

        await fixture.controller.loadBotSchedules();
        expect(
          fixture.controller.botSchedules.single.status,
          'done',
          reason: 'the overlay is optimistic while the PATCH is in flight',
        );

        final failureExpectation = expectLater(
          patchFuture,
          throwsA(isA<HubApiException>()),
        );
        client.updateCompleters.single.completeError(
          HubApiException('conflict', statusCode: 409),
        );
        await failureExpectation;
        await fixture.controller.loadBotSchedules();
        await _flushAsync();

        expect(fixture.controller.botSchedules.single.id, 7);
        expect(
          fixture.controller.botSchedules.single.status,
          'pending',
          reason:
              'a fresh authoritative reload must not keep the rejected overlay',
        );
      },
    );

    test(
      'PATCH success after a non-silent window reload does not shadow a later server change',
      () async {
        final initial = _schedule(id: 7, status: 'pending');
        final client = _WorkspaceTestClient(
          snapshot: _snapshot(),
          schedules: [initial],
        );
        final fixture = await _createController(client: client);
        addTearDown(fixture.controller.dispose);
        await fixture.controller.loadBotSchedules();

        client.manualUpdates = true;
        final patchFuture = fixture.controller.updateBotSchedule(
          7,
          status: 'done',
        );
        await _flushAsync();
        expect(client.updateCompleters, hasLength(1));
        await fixture.controller.loadBotSchedules();

        final updated = initial.copyWith(
          status: 'done',
          updatedAt: '2026-12-15T09:00:00Z',
        );
        client.schedules[0] = updated;
        client.updateCompleters.single.complete(updated);
        await patchFuture;
        await _flushAsync();
        expect(fixture.controller.botSchedules.single.status, 'done');

        client.schedules[0] = updated.copyWith(
          status: 'hold',
          updatedAt: '2026-12-15T09:05:00Z',
        );
        await fixture.controller.loadBotSchedules();
        await _flushAsync();

        expect(
          fixture.controller.botSchedules.single.status,
          'hold',
          reason:
              'the completed write overlay must not shadow fresher server state',
        );
      },
    );

    test(
      'create success after a non-silent window reload leaves no negative-id ghost row',
      () async {
        final client = _WorkspaceTestClient(
          snapshot: _snapshot(),
          schedules: const [],
        );
        final fixture = await _createController(client: client);
        addTearDown(fixture.controller.dispose);
        await fixture.controller.loadBotSchedules();

        client.manualCreates = true;
        final createFuture = fixture.controller.createBotSchedule(
          botId: 'scout',
          theme: 'Launch readiness',
          title: 'Ghost check',
          why: 'Cover the release window',
          scheduledAt: '2026-12-20T09:00:00Z',
        );
        await _flushAsync();
        expect(client.createCompleters, hasLength(1));
        expect(
          fixture.controller.botSchedules.single.id,
          lessThan(0),
          reason:
              'the temporary optimistic row is visible while CREATE is in flight',
        );

        await fixture.controller.loadBotSchedules();
        final created = _schedule(
          id: 900,
          title: 'Ghost check',
          scheduledAt: '2026-12-20T09:00:00Z',
        );
        client.schedules.add(created);
        client.createCompleters.single.complete(created);
        await createFuture;
        await fixture.controller.loadBotSchedules();
        await _flushAsync();

        expect(fixture.controller.botSchedules, hasLength(1));
        expect(fixture.controller.botSchedules.single.id, 900);
        expect(
          fixture.controller.botSchedules.where((row) => row.id < 0),
          isEmpty,
        );
      },
    );

    testWidgets(
      'create-from-task preserves dueAt, task id, nullable room linkage, and recomputes endAt',
      (tester) async {
        final dueAt = '2026-12-20T09:30:00Z';
        final task = _task(
          id: 501,
          title: 'Prepare the final launch checklist',
          description: 'Reserve uninterrupted focus time for launch checks.',
          // A task in review opens on its review panel, not on the form.
          status: 'in_progress',
          roomId: 'task:501',
          dueAt: dueAt,
        );
        final client = _WorkspaceTestClient(snapshot: _snapshot(tasks: [task]));
        final fixture = await _createController(client: client);
        addTearDown(fixture.controller.dispose);
        await _pumpBoard(
          tester,
          fixture.controller,
          size: const Size(390, 844),
        );

        await tester.ensureVisible(
          find.byKey(const ValueKey('task-card-tap-501')),
        );
        await tester.tap(find.byKey(const ValueKey('task-card-tap-501')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('task-detail-sheet-501')),
          findsOneWidget,
        );

        await tester.ensureVisible(
          find.byKey(const Key('task-detail-schedule-btn')),
        );
        await tester.tap(find.byKey(const Key('task-detail-schedule-btn')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('schedule-form-sheet')),
          findsOneWidget,
        );

        await tester.tap(find.byKey(const ValueKey('schedule-duration-90')));
        await tester.pumpAndSettle();
        final saveBtn = find.byKey(const ValueKey('schedule-form-save-btn'));
        await tester.ensureVisible(saveBtn);
        await tester.pumpAndSettle();
        await tester.tap(saveBtn);
        await tester.pumpAndSettle();

        expect(client.createCalls, hasLength(1));
        final call = client.createCalls.single;
        expect(call['task_id'], 501);
        expect(call['room_id'], 'task:501');
        final scheduledMs = DateTime.parse(
          call['scheduled_at'] as String,
        ).millisecondsSinceEpoch;
        expect(scheduledMs, DateTime.parse(dueAt).millisecondsSinceEpoch);
        expect(call['duration_min'], 90);

        final created = fixture.controller.botSchedules.singleWhere(
          (row) => row.taskId == 501,
        );
        expect(created.roomId, 'task:501');
        expect(
          DateTime.parse(created.endAt).millisecondsSinceEpoch -
              DateTime.parse(created.scheduledAt).millisecondsSinceEpoch,
          const Duration(minutes: 90).inMilliseconds,
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'create sheet at 360x640 textScale 1.3 has zero overflow, 48dp actions, and keyboard inset in light/dark KO/EN',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.view.resetViewInsets);

        for (final themeMode in const [ThemeMode.light, ThemeMode.dark]) {
          for (final language in const [AppLanguage.ko, AppLanguage.en]) {
            final client = _WorkspaceTestClient(snapshot: _snapshot());
            final fixture = await _createController(
              client: client,
              language: language,
            );
            tester.view.viewInsets = const FakeViewPadding(bottom: 240);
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
                home: Builder(
                  builder: (context) => Scaffold(
                    body: Center(
                      child: FilledButton(
                        key: ValueKey('open-create-sheet-$themeMode-$language'),
                        onPressed: () => unawaited(
                          showBotScheduleCreateSheet(
                            context,
                            controller: fixture.controller,
                            bots: client.bots,
                            initialTitle: language == AppLanguage.ko
                                ? '매우 긴 한국어 일정 제목 — production rollout validation checkpoint'
                                : 'An extremely long English schedule title — production rollout validation checkpoint',
                            initialTheme: language == AppLanguage.ko
                                ? '매우 긴 한국어 테마 라벨 — release readiness'
                                : 'An extremely long English theme label — release readiness',
                            initialWhy: language == AppLanguage.ko
                                ? '긴 한국어 설명입니다. 키보드가 열린 작은 화면에서도 일정 추가 시트가 오버플로우 없이 스크롤되어야 합니다.'
                                : 'A long English explanation. The create sheet must scroll without overflow on a small screen while the keyboard is open.',
                          ),
                        ),
                        child: const Text('open'),
                      ),
                    ),
                  ),
                ),
              ),
            );
            await tester.pumpAndSettle();
            await tester.tap(
              find.byKey(ValueKey('open-create-sheet-$themeMode-$language')),
            );
            await tester.pumpAndSettle();

            expect(
              find.byKey(const ValueKey('schedule-form-sheet')),
              findsOneWidget,
            );
            for (final key in const [
              ValueKey('schedule-preset-plus-30m'),
              ValueKey('schedule-preset-plus-1h'),
              ValueKey('schedule-preset-tomorrow-9am'),
              ValueKey('schedule-form-date-btn'),
              ValueKey('schedule-form-time-btn'),
              ValueKey('schedule-form-save-btn'),
            ]) {
              final target = tester.getSize(find.byKey(key));
              expect(
                target.height,
                greaterThanOrEqualTo(48),
                reason: '$key height in $themeMode/$language',
              );
              expect(
                target.width,
                greaterThanOrEqualTo(48),
                reason: '$key width in $themeMode/$language',
              );
            }
            expect(
              tester.takeException(),
              isNull,
              reason: 'overflow in $themeMode/$language',
            );

            await tester.pumpWidget(const SizedBox.shrink());
            await tester.pump();
            fixture.controller.dispose();
          }
        }
      },
    );
  });

  group('A12 incremental SSE client', () {
    test(
      'SseEvent parser handles absent, empty, spaced, and NUL id fields',
      () async {
        late StreamController<List<int>> wire;
        final client = HubApiClient(
          baseUrl: 'https://sse.example.test',
          token: 'tok',
          httpClient: MockClient.streaming((request, bodyStream) async {
            wire = StreamController<List<int>>();
            return http.StreamedResponse(
              wire.stream,
              200,
              headers: const {'content-type': 'text/event-stream'},
            );
          }),
        );
        addTearDown(client.close);

        final eventsFuture = client.connectSse().take(4).toList();
        await _flushAsync();
        wire.add(
          utf8.encode(
            'event: message\n'
            'data: {}\n'
            '\n'
            'event: message\n'
            'id: abc\n'
            'data: {}\n'
            '\n'
            'event: message\n'
            'id:\n'
            'data: {}\n'
            '\n'
            'event: message\n'
            'id: \u0000\n'
            'data: {}\n'
            '\n',
          ),
        );
        final events = await eventsFuture.timeout(const Duration(seconds: 2));
        expect(events[0].id, isNull, reason: 'absent id remains null');
        expect(events[1].id, 'abc', reason: 'one leading space is stripped');
        expect(events[2].id, '', reason: 'empty id clears the resume id');
        expect(events[3].id, isNull, reason: 'NUL id is ignored');
        await wire.close();
      },
    );

    test('Last-Event-ID is forwarded when opening a resumed stream', () async {
      String? seenLastEventId;
      final client = HubApiClient(
        baseUrl: 'https://sse.example.test',
        token: 'tok',
        httpClient: MockClient.streaming((request, bodyStream) async {
          seenLastEventId = request.headers['Last-Event-ID'];
          final wire = StreamController<List<int>>();
          unawaited(wire.close());
          return http.StreamedResponse(
            wire.stream,
            200,
            headers: const {'content-type': 'text/event-stream'},
          );
        }),
      );
      addTearDown(client.close);
      final sub = client
          .connectSse(lastEventId: 'resume-abc')
          .listen((_) {}, onError: (_) {});
      await _flushAsync();
      expect(seenLastEventId, 'resume-abc');
      await sub.cancel();
    });

    test(
      'sparse opaque IDs and interleaved message frame do not trigger gap resync',
      () async {
        final wire = _WireHarness()..setSnapshot(eventSeq: 20);
        final fixture = await _createWireController(wire);
        addTearDown(fixture.controller.dispose);
        expect(wire.snapshotCalls, 1);
        expect(wire.streamControllers, hasLength(1));

        wire.emit(
          _sseFrame(
            event: 'delta',
            id: 'opaque-sparse-21',
            includeId: true,
            data: _taskDelta(cursor: 21, title: 'Delta one'),
          ),
        );
        await _flushAsync();
        wire.emit(
          _sseFrame(
            event: 'message',
            id: 'message-random-id',
            includeId: true,
            data: <String, dynamic>{
              'id': 991,
              'from_id': 'scout',
              'to_id': 'me',
              'room_id': 'direct:scout',
              'text': 'interleaved message',
              'sent_at': '2026-12-15T08:00:00Z',
            },
          ),
        );
        await _flushAsync();
        wire.emit(
          _sseFrame(
            event: 'delta',
            id: 'opaque-sparse-22',
            includeId: true,
            data: _taskDelta(cursor: 22, title: 'Delta two'),
          ),
        );
        await _flushAsync(8);

        expect(fixture.controller.tasks.single.title, 'Delta two');
        expect(
          wire.snapshotCalls,
          1,
          reason:
              'interleaved message/sparse IDs must not false-trigger resync',
        );
      },
    );

    test(
      'REST event_seq 12 rebases buffered concurrent delta 13 exactly once',
      () async {
        final wire = _WireHarness()..setSnapshot(eventSeq: 12);
        final fixture = await _createWireController(wire);
        addTearDown(fixture.controller.dispose);
        expect(wire.snapshotCalls, 1);

        wire.pauseSnapshots = true;
        final refreshFuture = fixture.controller.refresh();
        await _flushAsync(8);
        expect(wire.snapshotCalls, 2);
        expect(wire.snapshotGates, hasLength(1));

        wire.emit(
          _sseFrame(
            event: 'delta',
            id: 'delta-13',
            includeId: true,
            data: _taskDelta(cursor: 13, title: 'Buffered delta applied'),
          ),
        );
        await _flushAsync();
        expect(
          fixture.controller.tasks.single.title,
          'Base task',
          reason:
              'delta is buffered while the REST snapshot fetch is in flight',
        );

        wire.snapshotGates.single.complete();
        await refreshFuture;
        await _flushAsync(8);
        expect(fixture.controller.tasks.single.title, 'Buffered delta applied');
        expect(
          fixture.controller.tasks.where((row) => row.id == 501),
          hasLength(1),
        );

        wire.emit(
          _sseFrame(
            event: 'delta',
            id: 'delta-13-duplicate',
            includeId: true,
            data: _taskDelta(cursor: 13, title: 'Duplicate must not win'),
          ),
        );
        await _flushAsync();
        expect(fixture.controller.tasks.single.title, 'Buffered delta applied');
        expect(
          fixture.controller.tasks.where((row) => row.id == 501),
          hasLength(1),
        );
      },
    );

    test(
      'REST snapshot without event_seq clears the stale cursor and stops gap resync loops',
      () async {
        final wire = _WireHarness()..setSnapshot(eventSeq: 10);
        final fixture = await _createWireController(wire);
        addTearDown(fixture.controller.dispose);
        expect(wire.snapshotCalls, 1);

        wire.emit(
          _sseFrame(
            event: 'delta',
            id: 'confirmed-11',
            includeId: true,
            data: _taskDelta(cursor: 11, title: 'Confirmed eleven'),
          ),
        );
        await _flushAsync();
        expect(fixture.controller.tasks.single.title, 'Confirmed eleven');

        wire.setSnapshot(
          eventSeq: null,
          taskTitle: 'Unversioned authoritative snapshot',
        );
        wire.emit(
          _sseFrame(
            event: 'delta',
            id: 'gap-13',
            includeId: true,
            data: _taskDelta(cursor: 13, title: 'Thirteen before twelve'),
          ),
        );
        await _flushAsync(10);

        expect(
          wire.snapshotCalls,
          2,
          reason:
              'the unversioned REST snapshot must clear the cursor instead of resyncing forever',
        );
        expect(
          fixture.controller.tasks.single.title,
          'Thirteen before twelve',
          reason:
              'without an authoritative event_seq no numeric gap can be proven',
        );

        wire.emit(
          _sseFrame(
            event: 'delta',
            id: 'after-rebase-14',
            includeId: true,
            data: _taskDelta(cursor: 14, title: 'Fourteen after rebase'),
          ),
        );
        await _flushAsync(8);
        expect(fixture.controller.tasks.single.title, 'Fourteen after rebase');
        expect(wire.snapshotCalls, 2);
      },
    );

    test(
      'SSE snapshot without event_seq clears the cursor before later deltas',
      () async {
        final wire = _WireHarness()..setSnapshot(eventSeq: 10);
        final fixture = await _createWireController(wire);
        addTearDown(fixture.controller.dispose);

        wire.emit(
          _sseFrame(
            event: 'delta',
            id: 'confirmed-11',
            includeId: true,
            data: _taskDelta(cursor: 11, title: 'Confirmed eleven'),
          ),
        );
        await _flushAsync();
        expect(fixture.controller.tasks.single.title, 'Confirmed eleven');

        final unversioned = _WireHarness._snapshotWire(
          eventSeq: null,
          taskTitle: 'SSE authoritative snapshot',
        );
        wire.emit(
          'event: snapshot\n'
          'data: ${jsonEncode(unversioned)}\n'
          '\n',
        );
        await _flushAsync();
        expect(
          fixture.controller.tasks.single.title,
          'SSE authoritative snapshot',
        );

        wire.emit(
          _sseFrame(
            event: 'delta',
            id: 'post-snapshot-13',
            includeId: true,
            data: _taskDelta(cursor: 13, title: 'Post-snapshot thirteen'),
          ),
        );
        await _flushAsync(8);

        expect(fixture.controller.tasks.single.title, 'Post-snapshot thirteen');
        expect(
          wire.snapshotCalls,
          1,
          reason:
              'a later delta must not use the pre-snapshot cursor to trigger a gap resync',
        );
      },
    );

    test(
      'failed gap resync does not advance cursor or SSE resume watermark',
      () async {
        final wire = _WireHarness()..setSnapshot(eventSeq: 10);
        final fixture = await _createWireController(wire);
        addTearDown(fixture.controller.dispose);
        expect(wire.streamControllers, hasLength(1));

        wire.emit(
          _sseFrame(
            event: 'delta',
            id: 'confirmed-11',
            includeId: true,
            data: _taskDelta(cursor: 11, title: 'Confirmed eleven'),
          ),
        );
        await _flushAsync();
        expect(fixture.controller.tasks.single.title, 'Confirmed eleven');

        wire.failNextSnapshots = 1;
        wire.emit(
          _sseFrame(
            event: 'delta',
            id: 'gap-13',
            includeId: true,
            data: _taskDelta(cursor: 13, title: 'Thirteen before twelve'),
          ),
        );
        await _flushAsync(10);
        expect(
          wire.snapshotCalls,
          greaterThanOrEqualTo(2),
          reason: 'gap triggers a REST resync attempt',
        );
        expect(
          fixture.controller.tasks.single.title,
          'Confirmed eleven',
          reason: 'failed resync must not apply the future buffered delta',
        );

        await wire.closeLastStream();
        await Future<void>.delayed(const Duration(milliseconds: 70));
        await _flushAsync(10);
        expect(
          wire.streamControllers.length,
          greaterThanOrEqualTo(2),
          reason: 'reconnect should open a replacement stream',
        );
        expect(
          wire.lastEventIds.last,
          'confirmed-11',
          reason:
              'failed resync must reconnect from the last confirmed opaque ID',
        );
      },
    );

    test(
      'legacy full snapshot stream without event_seq or id remains supported',
      () async {
        final wire = _WireHarness()..setSnapshot(eventSeq: null);
        final fixture = await _createWireController(wire);
        addTearDown(fixture.controller.dispose);

        final legacy = _WireHarness._snapshotWire(
          eventSeq: null,
          taskTitle: 'Legacy snapshot title',
        );
        wire.emit(
          'event: snapshot\n'
          'data: ${jsonEncode(legacy)}\n'
          '\n',
        );
        await _flushAsync();
        expect(fixture.controller.tasks.single.title, 'Legacy snapshot title');
        expect(fixture.controller.connectionState, HubConnectionState.live);
      },
    );
  });

  group('A11 filter reset deep-link hygiene', () {
    testWidgets(
      'board reset, presets, and a plain board link clear route query filters',
      (tester) async {
        tester.view.physicalSize = const Size(390, 844);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        final tasks = [
          _task(
            id: 501,
            title: 'Release gate',
            status: 'review',
            priority: 'high',
            roomId: 'task:501',
          ),
          _task(
            id: 502,
            title: 'Unrelated cleanup',
            status: 'review',
            priority: 'high',
            roomId: 'task:502',
          ),
        ];
        final client = _WorkspaceTestClient(snapshot: _snapshot(tasks: tasks));
        final fixture = await _createController(client: client);
        addTearDown(fixture.controller.dispose);
        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            home: HomeShell(controller: fixture.controller),
          ),
        );
        await tester.pumpAndSettle();

        Future<void> expectBothTasksVisible() async {
          expect(
            find.byKey(const ValueKey('task-card-tap-501')),
            findsOneWidget,
          );
          expect(
            find.byKey(const ValueKey('task-card-tap-502')),
            findsOneWidget,
          );
          expect(
            find.byKey(const ValueKey('board-query-filter-chip')),
            findsNothing,
          );
        }

        Future<void> applyHiddenQuery() async {
          NotificationService.instance.dispatchTapForTest('#board?q=no-match');
          await tester.pumpAndSettle();
          expect(
            find.byKey(const ValueKey('board-query-filter-chip')),
            findsOneWidget,
          );
          expect(find.byKey(const ValueKey('task-card-tap-501')), findsNothing);
          expect(find.byKey(const ValueKey('task-card-tap-502')), findsNothing);
        }

        await applyHiddenQuery();
        expect(
          find.byKey(const ValueKey('board-reset-filters-btn')),
          findsOneWidget,
          reason:
              'an active route query must count as a clearable board filter',
        );
        await tester.tap(find.byKey(const ValueKey('board-reset-filters-btn')));
        await tester.pumpAndSettle();
        await expectBothTasksVisible();

        await applyHiddenQuery();
        await tester.tap(find.byKey(const ValueKey('board-multifacet-btn')));
        await tester.pumpAndSettle();
        final urgentPreset = find.byKey(
          const ValueKey('board-preset-builtin-urgent'),
        );
        await tester.ensureVisible(urgentPreset);
        await tester.pumpAndSettle();
        await tester.tap(urgentPreset);
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('board-multifacet-close-btn')),
        );
        await tester.pumpAndSettle();
        await expectBothTasksVisible();

        await applyHiddenQuery();
        NotificationService.instance.dispatchTapForTest('#board');
        await tester.pumpAndSettle();
        await expectBothTasksVisible();
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets('schedule filter sheet reset clears the route bot filter', (
      tester,
    ) async {
      tester.view.physicalSize = const Size(390, 844);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final client = _WorkspaceTestClient(
        snapshot: _snapshot(),
        schedules: [
          _schedule(
            id: 7,
            botId: 'scout',
            botName: 'Scout',
            title: 'Scout slot',
          ),
          _schedule(
            id: 8,
            botId: 'builder',
            botName: 'Builder',
            title: 'Builder slot',
          ),
        ],
      );
      final fixture = await _createController(client: client);
      addTearDown(fixture.controller.dispose);
      await fixture.controller.loadBotSchedules();
      await tester.pumpWidget(
        MaterialApp(
          theme: buildLightTheme(),
          home: HomeShell(controller: fixture.controller),
        ),
      );
      await tester.pumpAndSettle();

      NotificationService.instance.dispatchTapForTest('#schedule?bot=scout');
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('schedule-card-7')), findsOneWidget);
      expect(find.byKey(const ValueKey('schedule-card-8')), findsNothing);

      await tester.tap(find.byKey(const ValueKey('schedule-filter-sheet-btn')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('schedule-filter-reset-btn')),
        findsOneWidget,
      );
      await tester.tap(find.byKey(const ValueKey('schedule-filter-reset-btn')));
      await tester.pumpAndSettle();
      await tester.tap(
        find.descendant(
          of: find.byKey(const ValueKey('schedule-filter-sheet')),
          matching: find.byTooltip('Close'),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.byKey(const ValueKey('schedule-card-7')), findsOneWidget);
      expect(find.byKey(const ValueKey('schedule-card-8')), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  });

  group('A11 HomeShell workspace routing', () {
    testWidgets(
      'in-app links are repeatable, survive late loads, resolve out-of-window schedules, and open approvals read-only',
      (tester) async {
        final approval = HumanApproval(
          id: 42,
          requesterId: 'scout',
          requesterAlias: 'Scout',
          targetHumanId: 'me',
          sourceRoomId: 'direct:scout',
          sourceMessageId: 901,
          title: 'Approve production migration',
          summary: 'Read-only approval context',
          createdAt: '2026-12-15T08:00:00Z',
        );
        final client = _WorkspaceTestClient(
          snapshot: _snapshot(tasks: [_task(id: 501)], approvals: [approval]),
        );
        client.directSchedules[77] = _schedule(
          id: 77,
          title: 'Out-of-window verification window',
          scheduledAt: '2027-01-05T09:00:00Z',
        );
        final fixture = await _createController(client: client);
        addTearDown(fixture.controller.dispose);

        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            darkTheme: buildDarkTheme(),
            home: HomeShell(controller: fixture.controller),
          ),
        );
        await tester.pumpAndSettle();

        NotificationService.instance.dispatchTapForTest(
          '#board?status=review&priority=high&q=release',
        );
        await tester.pumpAndSettle();
        NotificationService.instance.dispatchTapForTest(
          '#board?status=review&priority=high&q=release',
        );
        await tester.pumpAndSettle();
        expect(
          tester
              .widget<NavigationBar>(find.byType(NavigationBar))
              .selectedIndex,
          1,
        );
        expect(tester.takeException(), isNull);

        NotificationService.instance.dispatchTapForTest('#object=schedule:77');
        await tester.pumpAndSettle();
        NotificationService.instance.dispatchTapForTest('#object=schedule:77');
        await tester.pumpAndSettle();

        expect(
          client.directScheduleCalls,
          contains(77),
          reason: 'out-of-window object links use GET /api/schedules/:id',
        );
        expect(
          find.byKey(const ValueKey('schedule-inspector-sheet')),
          findsOneWidget,
        );
        expect(find.text('Out-of-window verification window'), findsOneWidget);
        expect(tester.takeException(), isNull);

        await tester.tap(find.byTooltip('Close'));
        await tester.pumpAndSettle();
        NotificationService.instance.dispatchTapForTest('#object=approval:42');
        await tester.pumpAndSettle();

        expect(find.byType(ChatRoomScreen), findsOneWidget);
        expect(find.text('Approval context message'), findsOneWidget);
        expect(
          client.decisionCalls,
          isEmpty,
          reason:
              'approval object links are read-only and never execute a decision',
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'persisted default tab is applied when preferences finish loading late',
      (tester) async {
        SharedPreferences.setMockInitialValues(const {
          'peers_bridge.defaultTab': 1,
        });
        final controller = HubController(
          enableNotifications: false,
          defaultLanguage: AppLanguage.en,
          clientFactory: (_) => _WorkspaceTestClient(),
        );
        addTearDown(controller.dispose);

        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            home: HomeShell(controller: controller),
          ),
        );
        expect(
          tester
              .widget<NavigationBar>(find.byType(NavigationBar))
              .selectedIndex,
          0,
        );

        await controller.init();
        await tester.pumpAndSettle();
        expect(
          tester
              .widget<NavigationBar>(find.byType(NavigationBar))
              .selectedIndex,
          1,
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'approval object link resolves late approval data without executing a decision',
      (tester) async {
        final approval = HumanApproval(
          id: 42,
          requesterId: 'scout',
          requesterAlias: 'Scout',
          targetHumanId: 'me',
          sourceRoomId: 'direct:scout',
          sourceMessageId: 901,
          title: 'Late-loaded approval',
          summary: 'Arrives after the notification tap',
          createdAt: '2026-12-15T08:00:00Z',
        );
        final client = _WorkspaceTestClient(snapshot: _snapshot());
        final fixture = await _createController(client: client);
        addTearDown(fixture.controller.dispose);
        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            home: HomeShell(controller: fixture.controller),
          ),
        );
        await tester.pumpAndSettle();

        client.manualApprovalFetches = true;
        NotificationService.instance.dispatchTapForTest('#object=approval:42');
        await tester.pump();
        expect(find.byType(ChatRoomScreen), findsNothing);
        expect(
          client.approvalFetchCompleters,
          hasLength(1),
          reason:
              'an absent approval object must be resolved instead of dropped',
        );

        client.snapshot = _snapshot(approvals: [approval]);
        client.approvalFetchCompleters.single.complete([approval]);
        await tester.pumpAndSettle();

        expect(find.byType(ChatRoomScreen), findsOneWidget);
        expect(find.text('Approval context message'), findsOneWidget);
        expect(client.decisionCalls, isEmpty);
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets('explicit navigation clears an unresolved approval object link', (
      tester,
    ) async {
      final approval = HumanApproval(
        id: 42,
        requesterId: 'scout',
        requesterAlias: 'Scout',
        targetHumanId: 'me',
        sourceRoomId: 'direct:scout',
        sourceMessageId: 901,
        title: 'Stale approval link',
        summary: 'Must not hijack later navigation',
        createdAt: '2026-12-15T08:00:00Z',
      );
      final client = _WorkspaceTestClient(snapshot: _snapshot());
      final fixture = await _createController(client: client);
      addTearDown(fixture.controller.dispose);
      await tester.pumpWidget(
        MaterialApp(
          theme: buildLightTheme(),
          home: HomeShell(controller: fixture.controller),
        ),
      );
      await tester.pumpAndSettle();

      client.manualApprovalFetches = true;
      NotificationService.instance.dispatchTapForTest('#object=approval:42');
      await tester.pump();
      expect(client.approvalFetchCompleters, hasLength(1));

      NotificationService.instance.dispatchTapForTest('#board');
      await tester.pumpAndSettle();
      expect(
        tester.widget<NavigationBar>(find.byType(NavigationBar)).selectedIndex,
        1,
      );

      client.snapshot = _snapshot(approvals: [approval]);
      client.approvalFetchCompleters.single.complete([approval]);
      await tester.pumpAndSettle();

      expect(
        find.byType(ChatRoomScreen),
        findsNothing,
        reason:
            'a stale unresolved approval link must not hijack later navigation',
      );
      expect(client.decisionCalls, isEmpty);
      expect(tester.takeException(), isNull);
    });

    testWidgets('malformed workspace fragments never open accidental rooms', (
      tester,
    ) async {
      final client = _WorkspaceTestClient(snapshot: _snapshot());
      final fixture = await _createController(client: client);
      addTearDown(fixture.controller.dispose);
      await tester.pumpWidget(
        MaterialApp(
          theme: buildLightTheme(),
          home: HomeShell(controller: fixture.controller),
        ),
      );
      await tester.pumpAndSettle();

      NotificationService.instance.dispatchTapForTest('#object=approval:abc');
      await tester.pumpAndSettle();
      expect(find.byType(ChatRoomScreen), findsNothing);
      NotificationService.instance.dispatchTapForTest('#room=');
      await tester.pumpAndSettle();
      expect(find.byType(ChatRoomScreen), findsNothing);
      expect(tester.takeException(), isNull);
    });
  });
}
