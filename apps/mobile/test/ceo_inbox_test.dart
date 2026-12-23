import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/home_shell.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

class _DecisionCall {
  const _DecisionCall({
    required this.approvalId,
    required this.decision,
    this.note,
    this.decidedBy,
    this.selectedOption,
  });

  final int approvalId;
  final String decision;
  final String? note;
  final String? decidedBy;
  final String? selectedOption;
}

class _TestInboxClient extends HubApiClient {
  _TestInboxClient({
    required this.snapshot,
    CeoInboxSnapshot? inboxSnapshot,
    this.inboxError,
    this.manualInboxResponses = false,
  }) : inboxSnapshot = inboxSnapshot ?? _emptyInbox(),
       super(
         baseUrl: 'https://inbox-test.example.test',
         token: 'tok',
         httpClient: MockClient(
           (request) async => http.Response(
             '{}',
             200,
             headers: {'content-type': 'application/json'},
           ),
         ),
       );

  HubSnapshot snapshot;
  CeoInboxSnapshot inboxSnapshot;
  Object? inboxError;
  Object? snapshotError;
  bool manualInboxResponses;

  final List<Completer<CeoInboxSnapshot>> inboxCompleters =
      <Completer<CeoInboxSnapshot>>[];
  final List<String?> inboxViewerIds = <String?>[];
  final List<int> inboxLimits = <int>[];
  final List<_DecisionCall> decisionCalls = <_DecisionCall>[];
  final StreamController<SseEvent> _sseEvents =
      StreamController<SseEvent>.broadcast();

  @override
  Future<HubSnapshot> fetchSnapshot() async {
    final error = snapshotError;
    if (error != null) throw error;
    return snapshot;
  }

  @override
  Future<CeoInboxSnapshot> fetchInbox({
    int limit = 50,
    String? viewerId,
  }) async {
    inboxLimits.add(limit);
    inboxViewerIds.add(viewerId);
    if (manualInboxResponses) {
      final completer = Completer<CeoInboxSnapshot>();
      inboxCompleters.add(completer);
      return completer.future;
    }
    final error = inboxError;
    if (error != null) throw error;
    return inboxSnapshot;
  }

  @override
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) {
    return _sseEvents.stream;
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
    decisionCalls.add(
      _DecisionCall(
        approvalId: approvalId,
        decision: decision,
        note: note,
        decidedBy: decidedBy,
        selectedOption: selectedOption,
      ),
    );
    HumanApproval? updated;
    final approvals = <HumanApproval>[];
    for (final approval in snapshot.approvals) {
      if (approval.id == approvalId) {
        updated = approval.copyWith(
          status: decision,
          selectedOption: selectedOption,
          decisionNote: note,
          decidedBy: decidedBy,
          decidedAt: '2026-12-15T09:00:00Z',
        );
        approvals.add(updated);
      } else {
        approvals.add(approval);
      }
    }
    if (updated == null) {
      throw HubApiException('approval not found', statusCode: 404);
    }
    snapshot = HubSnapshot(
      peers: snapshot.peers,
      recentMessages: snapshot.recentMessages,
      rooms: snapshot.rooms,
      tasks: snapshot.tasks,
      taskCounts: snapshot.taskCounts,
      autoTaskEnabled: snapshot.autoTaskEnabled,
      approvals: approvals,
      pendingApprovalsCount: approvals.where((a) => a.isPending).length,
      hubbot: snapshot.hubbot,
      schedulesSummary: snapshot.schedulesSummary,
    );
    return updated;
  }

  @override
  void close() {}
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

HubSnapshot _hubSnapshot({
  List<PeerInfo>? peers,
  List<ChatRoomInfo>? rooms,
  List<TaskItem>? tasks,
  List<HumanApproval>? approvals,
  List<ChatMessage>? recentMessages,
}) {
  return HubSnapshot(
    peers:
        peers ??
        const [
          PeerInfo(id: 'me1', alias: 'CEO', role: 'human', status: 'online'),
          PeerInfo(
            id: 'bot1',
            alias: 'AlphaBot',
            role: 'openbot',
            kind: 'openbot',
            status: 'online',
          ),
        ],
    recentMessages: recentMessages ?? const [],
    rooms:
        rooms ??
        const [
          ChatRoomInfo(id: 'room-ops', name: 'Ops War Room', members: ['bot1']),
        ],
    tasks: tasks ?? const [],
    taskCounts: const {'queued': 0, 'in_progress': 0, 'review': 0, 'done': 0},
    autoTaskEnabled: false,
    approvals: approvals ?? const [],
    pendingApprovalsCount: (approvals ?? const <HumanApproval>[])
        .where((approval) => approval.isPending)
        .length,
  );
}

Future<({HubController controller, _TestInboxClient client})>
_createController({
  required HubSnapshot snapshot,
  CeoInboxSnapshot? inboxSnapshot,
  Object? inboxError,
  AppLanguage language = AppLanguage.en,
  bool manualInboxResponses = false,
}) async {
  SharedPreferences.setMockInitialValues({});
  final client = _TestInboxClient(
    snapshot: snapshot,
    inboxSnapshot: inboxSnapshot,
    inboxError: inboxError,
    manualInboxResponses: manualInboxResponses,
  );
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: language,
    clientFactory: (_) => client,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Inbox Test Hub',
    url: 'https://inbox-test.example.test',
    token: 'tok',
  );
  await Future<void>.microtask(() {});
  return (controller: controller, client: client);
}

CeoInboxSnapshot _widgetInbox() => const CeoInboxSnapshot(
  ok: true,
  generatedAt: '2026-12-15T08:30:00Z',
  counts: CeoInboxCounts(
    decide: 1,
    unblock: 2,
    respond: 1,
    activity: 1,
    totalAction: 4,
  ),
  decide: [
    CeoInboxDecideItem(
      key: 'decide:42',
      id: 42,
      title: 'Approve production migration',
      summary:
          'Run the audited schema migration during the low-traffic window.',
      requesterId: 'bot1',
      requesterAlias: 'AlphaBot',
      targetHumanId: 'me1',
      roomId: 'direct:bot1',
      sourceRoomId: 'direct:bot1',
      sourceMessageId: 901,
      relayMessageId: 902,
      options: ['A', 'B'],
      allowOther: true,
      status: 'pending',
      sourceRoomLabel: 'Alpha DM',
      createdAt: '2026-12-15T08:00:00Z',
      ageMs: 1800000,
    ),
  ],
  unblock: [
    CeoInboxUnblockItem(
      key: 'task:501',
      kind: 'task',
      id: 501,
      title: 'Unblock API migration',
      ownerId: 'bot1',
      ownerAlias: 'AlphaBot',
      roomId: 'direct:bot1',
      reason: 'review',
      dueAt: '2026-12-16T09:00:00Z',
      updatedAt: '2026-12-15T08:10:00Z',
    ),
    CeoInboxUnblockItem(
      key: 'schedule:77',
      kind: 'schedule',
      id: 77,
      title: 'Stalled nightly verification',
      ownerId: 'bot1',
      ownerAlias: 'AlphaBot',
      roomId: 'room-ops',
      reason: 'wakeup_max_reached',
      dueAt: '2026-12-15T07:00:00Z',
      updatedAt: '2026-12-15T08:05:00Z',
    ),
  ],
  respond: [
    CeoInboxRespondItem(
      key: 'respond:bot1',
      peerId: 'bot1',
      peerAlias: 'AlphaBot',
      roomId: '',
      count: 2,
      oldestMessageId: 901,
      oldestSentAt: '2026-12-15T08:01:00Z',
      preview: 'The migration plan is ready.',
    ),
  ],
  activity: [
    CeoInboxActivityItem(
      key: 'activity:approval:41',
      kind: 'approval',
      id: 41,
      title: 'Approved cache rollout',
      status: 'approved',
      actorId: 'me1',
      actorAlias: 'CEO',
      roomId: null,
      at: '2026-12-15T07:55:00Z',
    ),
  ],
);

HubSnapshot _widgetHubSnapshot() => _hubSnapshot(
  tasks: const [
    TaskItem(
      id: 501,
      title: 'Unblock API migration',
      description: 'Review the generated migration plan.',
      status: 'review',
      priority: 'high',
      assignees: ['bot1'],
      roomId: 'direct:bot1',
      createdAt: '2026-12-15T07:00:00Z',
      updatedAt: '2026-12-15T08:10:00Z',
    ),
  ],
  approvals: const [
    HumanApproval(
      id: 42,
      requesterId: 'bot1',
      requesterAlias: 'AlphaBot',
      targetHumanId: 'me1',
      sourceRoomId: 'direct:bot1',
      sourceRoomLabel: 'Alpha DM',
      sourceMessageId: 901,
      relayMessageId: 902,
      title: 'Approve production migration',
      summary:
          'Run the audited schema migration during the low-traffic window.',
      options: ['A', 'B'],
      createdAt: '2026-12-15T08:00:00Z',
    ),
  ],
);

Future<void> _pumpHomeShell(
  WidgetTester tester,
  HubController controller, {
  ThemeMode themeMode = ThemeMode.light,
  bool narrowTextMatrix = false,
}) async {
  await tester.pumpWidget(
    ListenableBuilder(
      listenable: controller,
      builder: (_, _) => MaterialApp(
        theme: buildLightTheme(),
        darkTheme: buildDarkTheme(),
        themeMode: themeMode,
        builder: (context, child) => MediaQuery(
          data: MediaQuery.of(context).copyWith(
            textScaler: narrowTextMatrix
                ? const TextScaler.linear(1.3)
                : TextScaler.noScaling,
          ),
          child: child!,
        ),
        home: HomeShell(controller: controller),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

Future<void> _openCeoInbox(WidgetTester tester) async {
  // The AppBar inbox shortcut was retired (CEO polish); the sheet itself is
  // intact and opens through the same public helper every remaining entry
  // point (Hubs workspace row, nested sheet actions) uses. The helper's
  // future resolves when the sheet closes, so it is kicked off un-awaited.
  final shellFinder = find.byType(HomeShell);
  final shell = tester.widget<HomeShell>(shellFinder);
  unawaited(
    openHomeCeoInboxSheet(tester.element(shellFinder), shell.controller),
  );
  await tester.pumpAndSettle();
  expect(find.byKey(const Key('ceo-inbox-sheet')), findsOneWidget);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('S5 wire parsing', () {
    test('parses literal wire JSON and badge count uses totalAction', () async {
      const wireJson = r'''
{
  "ok": true,
  "generated_at": "2026-12-15T08:31:00Z",
  "counts": {
    "decide": 2,
    "unblock": 1,
    "respond": 1,
    "activity": 1,
    "total_action": 7
  },
  "decide": [
    {
      "key": "decide:42",
      "id": 42,
      "title": "Approve production migration",
      "summary": "Run the schema migration.",
      "requester_id": "bot1",
      "requester_alias": "AlphaBot",
      "target_human_id": "me1",
      "room_id": null,
      "source_room_id": "direct:bot1",
      "source_message_id": 901,
      "relay_message_id": 902,
      "options": ["A", "B"],
      "status": "pending",
      "source_room_label": "Alpha DM",
      "created_at": "2026-12-15T08:00:00Z",
      "age_ms": 1860000
    }
  ],
  "unblock": [
    {
      "key": "task:501",
      "kind": "task",
      "id": 501,
      "title": "Unblock API migration",
      "owner_id": "bot1",
      "owner_alias": "AlphaBot",
      "room_id": null,
      "reason": "overdue",
      "due_at": null,
      "updated_at": "2026-12-15T08:10:00Z"
    }
  ],
  "respond": [
    {
      "key": "respond:bot1",
      "peer_id": "bot1",
      "peer_alias": "AlphaBot",
      "room_id": "",
      "count": 2,
      "oldest_message_id": 901,
      "oldest_sent_at": "2026-12-15T08:01:00Z",
      "preview": "Ready when you are."
    }
  ],
  "activity": [
    {
      "key": "activity:approval:41",
      "kind": "approval",
      "id": 41,
      "title": "Approved cache rollout",
      "status": "approved",
      "actor_id": "me1",
      "actor_alias": "CEO",
      "room_id": null,
      "at": "2026-12-15T07:55:00Z"
    }
  ]
}
''';
      final decoded = jsonDecode(wireJson) as Map<String, dynamic>;
      final inbox = CeoInboxSnapshot.fromJson(decoded);

      expect(inbox.ok, isTrue);
      expect(inbox.generatedAt, '2026-12-15T08:31:00Z');
      expect(inbox.isFallback, isFalse);
      expect(inbox.counts.decide, 2);
      expect(inbox.counts.totalAction, 7);
      expect(inbox.decide, hasLength(1), reason: 'limit=1 wire fixture');

      final decide = inbox.decide.single;
      expect(decide.key, 'decide:42');
      expect(decide.id, 42);
      expect(decide.title, 'Approve production migration');
      expect(decide.summary, 'Run the schema migration.');
      expect(decide.requesterId, 'bot1');
      expect(decide.requesterAlias, 'AlphaBot');
      expect(decide.targetHumanId, 'me1');
      expect(decide.roomId, isNull);
      expect(decide.sourceRoomId, 'direct:bot1');
      expect(decide.sourceMessageId, 901);
      expect(decide.relayMessageId, 902);
      expect(decide.options, ['A', 'B']);
      expect(decide.status, 'pending');
      expect(decide.sourceRoomLabel, 'Alpha DM');
      expect(decide.createdAt, '2026-12-15T08:00:00Z');
      expect(decide.ageMs, 1860000);

      final unblock = inbox.unblock.single;
      expect(unblock.kind, 'task');
      expect(unblock.id, 501);
      expect(unblock.ownerId, 'bot1');
      expect(unblock.ownerAlias, 'AlphaBot');
      expect(unblock.roomId, isNull);
      expect(unblock.reason, 'overdue');
      expect(unblock.dueAt, isNull);
      expect(unblock.updatedAt, '2026-12-15T08:10:00Z');

      final respond = inbox.respond.single;
      expect(respond.peerId, 'bot1');
      expect(respond.peerAlias, 'AlphaBot');
      expect(respond.roomId, isEmpty);
      expect(respond.count, 2);
      expect(respond.oldestMessageId, 901);
      expect(respond.oldestSentAt, '2026-12-15T08:01:00Z');
      expect(respond.preview, 'Ready when you are.');

      final activity = inbox.activity.single;
      expect(activity.kind, 'approval');
      expect(activity.id, 41);
      expect(activity.status, 'approved');
      expect(activity.actorId, 'me1');
      expect(activity.actorAlias, 'CEO');
      expect(activity.roomId, isNull);
      expect(activity.at, '2026-12-15T07:55:00Z');

      final fixture = await _createController(
        snapshot: _hubSnapshot(),
        inboxSnapshot: inbox,
      );
      addTearDown(fixture.controller.dispose);
      fixture.client.inboxViewerIds.clear();
      await fixture.controller.refreshInbox();
      expect(fixture.controller.inbox?.counts.decide, 2);
      expect(fixture.controller.inbox?.decide, hasLength(1));
      expect(
        fixture.controller.inboxActionCount,
        7,
        reason:
            'the AppBar badge must trust counts.totalAction, not decide.length',
      );
    });
  });

  group('viewer_id query capture', () {
    test(
      'HubApiClient sends trimmed viewer_id and omits null or empty values',
      () async {
        final seenUris = <Uri>[];
        const inboxResponse = '''
{
  "ok": true,
  "generated_at": "2026-12-15T08:31:00Z",
  "counts": {"decide": 0, "unblock": 0, "respond": 0, "activity": 0, "total_action": 0},
  "decide": [],
  "unblock": [],
  "respond": [],
  "activity": []
}
''';
        final client = HubApiClient(
          baseUrl: 'https://inbox-test.example.test',
          token: 'tok',
          httpClient: MockClient((request) async {
            seenUris.add(request.url);
            return http.Response(
              inboxResponse,
              200,
              headers: {'content-type': 'application/json'},
            );
          }),
        );
        addTearDown(client.close);

        await client.fetchInbox(limit: 1, viewerId: '  me1  ');
        expect(seenUris.single.path, '/api/inbox');
        expect(seenUris.single.queryParameters['limit'], '1');
        expect(seenUris.single.queryParameters['viewer_id'], 'me1');

        seenUris.clear();
        await client.fetchInbox(viewerId: null);
        expect(
          seenUris.single.queryParameters.containsKey('viewer_id'),
          isFalse,
        );

        seenUris.clear();
        await client.fetchInbox(viewerId: '   ');
        expect(
          seenUris.single.queryParameters.containsKey('viewer_id'),
          isFalse,
        );
      },
    );

    test(
      'controller passes mePeer id and omits it when no human peer exists',
      () async {
        final withHuman = await _createController(snapshot: _hubSnapshot());
        addTearDown(withHuman.controller.dispose);
        withHuman.client.inboxViewerIds.clear();
        await withHuman.controller.refreshInbox();
        expect(withHuman.client.inboxViewerIds, ['me1']);

        final noHuman = await _createController(
          snapshot: _hubSnapshot(
            peers: const [
              PeerInfo(
                id: 'bot1',
                alias: 'AlphaBot',
                role: 'openbot',
                kind: 'openbot',
                status: 'online',
              ),
            ],
          ),
        );
        addTearDown(noHuman.controller.dispose);
        noHuman.client.inboxViewerIds.clear();
        await noHuman.controller.refreshInbox();
        expect(noHuman.client.inboxViewerIds, [null]);

        final blankHuman = await _createController(
          snapshot: _hubSnapshot(
            peers: const [
              PeerInfo(
                id: '   ',
                alias: 'CEO',
                role: 'human',
                status: 'online',
              ),
            ],
          ),
        );
        addTearDown(blankHuman.controller.dispose);
        blankHuman.client.inboxViewerIds.clear();
        await blankHuman.controller.refreshInbox();
        expect(blankHuman.client.inboxViewerIds, [null]);
      },
    );
  });

  group('local fallback matrix', () {
    HubSnapshot fallbackSourceSnapshot() {
      final now = DateTime.now().toUtc();
      final past = now.subtract(const Duration(days: 1)).toIso8601String();
      final future = now.add(const Duration(days: 1)).toIso8601String();
      final oldUpdate = now
          .subtract(const Duration(days: 30))
          .toIso8601String();
      return _hubSnapshot(
        approvals: const [
          HumanApproval(
            id: 42,
            requesterId: 'bot1',
            requesterAlias: 'AlphaBot',
            targetHumanId: 'me1',
            title: 'Pending decision',
            createdAt: '2026-12-15T08:00:00Z',
          ),
        ],
        tasks: [
          TaskItem(
            id: 501,
            title: 'Review lane item',
            status: 'review',
            assignees: const ['bot1'],
            updatedAt: oldUpdate,
          ),
          TaskItem(
            id: 502,
            title: 'Queued overdue item',
            status: 'queued',
            assignees: const ['bot1'],
            updatedAt: now.toIso8601String(),
            dueAt: past,
          ),
          TaskItem(
            id: 503,
            title: 'In-progress overdue item',
            status: 'in_progress',
            assignees: const ['bot1'],
            updatedAt: now.toIso8601String(),
            dueAt: past,
          ),
          TaskItem(
            id: 504,
            title: 'Old update is not overdue',
            status: 'queued',
            assignees: const ['bot1'],
            updatedAt: oldUpdate,
          ),
          TaskItem(
            id: 505,
            title: 'Future due item',
            status: 'queued',
            assignees: const ['bot1'],
            updatedAt: oldUpdate,
            dueAt: future,
          ),
          TaskItem(
            id: 506,
            title: 'Done items are never unblocked',
            status: 'done',
            assignees: const ['bot1'],
            updatedAt: oldUpdate,
            dueAt: past,
          ),
        ],
      );
    }

    for (final statusCode in [404, 405, 501]) {
      test(
        'HTTP $statusCode synthesizes local fallback with dueAt-only overdue filtering',
        () async {
          final fixture = await _createController(
            snapshot: fallbackSourceSnapshot(),
            inboxError: HubApiException('missing', statusCode: statusCode),
          );
          addTearDown(fixture.controller.dispose);

          await fixture.controller.refreshInbox();
          final inbox = fixture.controller.inbox;
          expect(inbox, isNotNull);
          expect(inbox!.isFallback, isTrue);
          expect(inbox.decide.map((item) => item.id), [42]);
          expect(inbox.unblock.map((item) => item.id), [501, 502, 503]);
          expect(inbox.unblock.map((item) => item.reason), [
            'review',
            'overdue',
            'overdue',
          ]);
          expect(
            inbox.unblock.any((item) => item.id == 504),
            isFalse,
            reason: 'updatedAt age alone must never imply overdue',
          );
          expect(
            inbox.unblock.any((item) => item.id == 505),
            isFalse,
            reason: 'future due_at is not overdue',
          );
          expect(
            inbox.unblock.any((item) => item.id == 506),
            isFalse,
            reason: 'done tasks must never enter the unblock lane',
          );
        },
      );
    }

    test(
      'unknown task statuses with past due_at never enter overdue Unblock',
      () async {
        final now = DateTime.now().toUtc();
        final past = now.subtract(const Duration(days: 1)).toIso8601String();
        final snapshot = _hubSnapshot(
          tasks: [
            TaskItem(
              id: 601,
              title: 'Archived task stays out',
              status: 'archived',
              assignees: const ['bot1'],
              updatedAt: now.toIso8601String(),
              dueAt: past,
            ),
            TaskItem(
              id: 602,
              title: 'Unknown status stays out',
              status: 'unknown_status',
              assignees: const ['bot1'],
              updatedAt: now.toIso8601String(),
              dueAt: past,
            ),
            TaskItem(
              id: 603,
              title: 'Explicit queued overdue control',
              status: 'queued',
              assignees: const ['bot1'],
              updatedAt: now.toIso8601String(),
              dueAt: past,
            ),
          ],
        );
        final fixture = await _createController(
          snapshot: snapshot,
          inboxError: HubApiException('missing', statusCode: 404),
        );
        addTearDown(fixture.controller.dispose);

        await fixture.controller.refreshInbox();
        final unblock = fixture.controller.inbox?.unblock ?? const [];
        expect(unblock.map((item) => item.id), [603]);
        expect(
          unblock.any((item) => item.id == 601 || item.id == 602),
          isFalse,
          reason:
              'fallback-to-queued coercion must never admit unrecognized statuses',
        );
      },
    );

    test(
      'auth, server, and network failures do not synthesize fallback',
      () async {
        final errors = <Object>[
          HubApiException('unauthorized', statusCode: 401, isAuthGate: true),
          HubApiException('forbidden', statusCode: 403, isAuthGate: true),
          HubApiException('server exploded', statusCode: 500),
          HubApiException(
            'auth-wrapped missing route',
            statusCode: 404,
            isAuthGate: true,
          ),
          Exception('socket disconnected'),
        ];
        for (final error in errors) {
          final fixture = await _createController(
            snapshot: fallbackSourceSnapshot(),
            inboxError: error,
          );
          await fixture.controller.refreshInbox();
          expect(
            fixture.controller.inbox?.isFallback,
            isNot(isTrue),
            reason: '$error must not be converted into an old-hub fallback',
          );
          fixture.controller.dispose();
        }
      },
    );
  });

  group('overlapping inbox refresh ordering', () {
    Future<void> flushInboxMicrotasks() async {
      await Future<void>.microtask(() {});
      await Future<void>.microtask(() {});
    }

    Future<({HubController controller, _TestInboxClient client})>
    createManualFixture() async {
      final fixture = await _createController(
        snapshot: _widgetHubSnapshot(),
        inboxSnapshot: _widgetInbox(),
        manualInboxResponses: true,
      );
      addTearDown(fixture.controller.dispose);
      expect(
        fixture.client.inboxCompleters,
        hasLength(1),
        reason: 'connectActiveHub starts the pre-decision inbox request',
      );
      return fixture;
    }

    void trackInboxLoadingClears(
      HubController controller,
      List<int> badgeNotifications,
    ) {
      var wasInboxLoading = controller.inboxLoading;
      controller.addListener(() {
        final loading = controller.inboxLoading;
        if (wasInboxLoading && !loading) {
          badgeNotifications.add(controller.inboxActionCount);
        }
        wasInboxLoading = loading;
      });
    }

    Future<void> decideAndExpectPostRequests(
      _TestInboxClient client,
      HubController controller,
    ) async {
      await controller.decideApproval(42, decision: 'approved');
      expect(
        client.inboxCompleters,
        hasLength(3),
        reason:
            'refresh() and the successful decision both start post-decision inbox requests',
      );
    }

    test(
      'slow pre-decision response cannot overwrite fast post-decision inbox',
      () async {
        final fixture = await createManualFixture();
        await decideAndExpectPostRequests(fixture.client, fixture.controller);

        final badgeNotifications = <int>[];
        trackInboxLoadingClears(fixture.controller, badgeNotifications);

        fixture.client.inboxCompleters[2].complete(_emptyInbox());
        await flushInboxMicrotasks();
        fixture.client.inboxCompleters[0].complete(_widgetInbox());
        fixture.client.inboxCompleters[1].complete(_emptyInbox());
        await flushInboxMicrotasks();

        expect(fixture.controller.inbox?.decide, isEmpty);
        expect(fixture.controller.inbox?.counts.totalAction, 0);
        expect(
          fixture.controller.inboxActionCount,
          0,
          reason: 'the decided card must stay removed',
        );
        expect(badgeNotifications, [0]);
      },
    );

    test(
      'latest post-decision response still notifies when first response finishes first',
      () async {
        final fixture = await createManualFixture();
        await decideAndExpectPostRequests(fixture.client, fixture.controller);

        final badgeNotifications = <int>[];
        trackInboxLoadingClears(fixture.controller, badgeNotifications);

        fixture.client.inboxCompleters[0].complete(_widgetInbox());
        await flushInboxMicrotasks();
        fixture.client.inboxCompleters[2].complete(_emptyInbox());
        fixture.client.inboxCompleters[1].complete(_emptyInbox());
        await flushInboxMicrotasks();

        expect(fixture.controller.inbox?.decide, isEmpty);
        expect(fixture.controller.inbox?.counts.totalAction, 0);
        expect(fixture.controller.inboxActionCount, 0);
        expect(
          badgeNotifications,
          [0],
          reason:
              'the newest completion must clear loading and notify even when an older response finished first',
        );
      },
    );
  });

  group('CEO inbox widget behavior', () {
    testWidgets(
      'renders all four lanes and records inline option, approve, reject, and revise decisions',
      (tester) async {
        final fixture = await _createController(
          snapshot: _widgetHubSnapshot(),
          inboxSnapshot: _widgetInbox(),
        );
        addTearDown(fixture.controller.dispose);
        await _pumpHomeShell(tester, fixture.controller);
        await _openCeoInbox(tester);

        for (final lane in ['decide', 'unblock', 'respond', 'activity']) {
          expect(
            find.byKey(ValueKey('ceo-inbox-tab-$lane')),
            findsOneWidget,
            reason: '$lane tab is present',
          );
        }
        expect(
          tester
              .widget<Text>(
                find.byKey(const ValueKey('ceo-inbox-count-decide')),
              )
              .data,
          '1',
        );
        expect(
          tester
              .widget<Text>(
                find.byKey(const ValueKey('ceo-inbox-count-unblock')),
              )
              .data,
          '2',
        );
        expect(
          tester
              .widget<Text>(
                find.byKey(const ValueKey('ceo-inbox-count-respond')),
              )
              .data,
          '1',
        );
        expect(
          tester
              .widget<Text>(
                find.byKey(const ValueKey('ceo-inbox-count-activity')),
              )
              .data,
          '1',
        );

        await tester.tap(find.byKey(const ValueKey('ceo-inbox-tab-unblock')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('ceo-inbox-unblock-task-501')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('ceo-inbox-unblock-schedule-77')),
          findsOneWidget,
        );

        await tester.tap(find.byKey(const ValueKey('ceo-inbox-tab-respond')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('ceo-inbox-respond-respond:bot1')),
          findsOneWidget,
        );

        await tester.tap(find.byKey(const ValueKey('ceo-inbox-tab-activity')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('ceo-inbox-activity-activity:approval:41')),
          findsOneWidget,
        );

        await tester.tap(find.byKey(const ValueKey('ceo-inbox-tab-decide')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('ceo-inbox-decide-item-42')),
          findsOneWidget,
        );

        // Interactive cards (allowOther/multiSelect/fields) require opening
        // the approval form instead of exposing a blind quick approve.
        expect(
          find.byKey(const ValueKey('ceo-inbox-approve-42')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('ceo-inbox-option-42-A')),
          findsNothing,
        );
        await tester.tap(find.byKey(const ValueKey('ceo-inbox-open-42')));
        await tester.pumpAndSettle();

        await tester.tap(find.byKey(const ValueKey('approval-form-42-chip-0')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('approval-form-42-approve')));
        await tester.pumpAndSettle();
        expect(fixture.client.decisionCalls, hasLength(1));
        expect(fixture.client.decisionCalls.last.decision, 'approved');
        expect(fixture.client.decisionCalls.last.selectedOption, 'A');
        expect(fixture.client.decisionCalls.last.decidedBy, 'me1');

        await tester.tap(find.byKey(const ValueKey('approval-form-42-chip-1')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('approval-form-42-approve')));
        await tester.pumpAndSettle();
        expect(fixture.client.decisionCalls, hasLength(2));
        expect(fixture.client.decisionCalls.last.decision, 'approved');
        expect(fixture.client.decisionCalls.last.selectedOption, 'B');

        await tester.tap(find.byKey(const ValueKey('approval-form-42-reject')));
        await tester.pumpAndSettle();
        expect(fixture.client.decisionCalls, hasLength(3));
        expect(fixture.client.decisionCalls.last.decision, 'rejected');

        await tester.tap(find.byKey(const ValueKey('approval-form-42-revise')));
        await tester.pumpAndSettle();
        expect(find.byKey(const Key('ceo-inbox-revise-note')), findsOneWidget);
        expect(
          tester
              .widget<FilledButton>(
                find.byKey(const Key('ceo-inbox-revise-submit')),
              )
              .onPressed,
          isNull,
          reason: 'a blank revision note must not submit',
        );
        await tester.enterText(
          find.byKey(const Key('ceo-inbox-revise-note')),
          'Add a rollback step first.',
        );
        await tester.pump();
        await tester.tap(find.byKey(const Key('ceo-inbox-revise-submit')));
        await tester.pumpAndSettle();
        expect(fixture.client.decisionCalls, hasLength(4));
        expect(fixture.client.decisionCalls.last.decision, 'revised');
        expect(
          fixture.client.decisionCalls.last.note,
          'Add a rollback step first.',
        );
      },
    );

    testWidgets('dismissing the sheet leaves approvals untouched', (
      tester,
    ) async {
      final fixture = await _createController(
        snapshot: _widgetHubSnapshot(),
        inboxSnapshot: _widgetInbox(),
      );
      addTearDown(fixture.controller.dispose);
      await _pumpHomeShell(tester, fixture.controller);
      await _openCeoInbox(tester);

      await tester.tap(find.byKey(const Key('ceo-inbox-close-btn')));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('ceo-inbox-sheet')), findsNothing);
      expect(fixture.client.decisionCalls, isEmpty);
      expect(fixture.controller.pendingApprovals.map((a) => a.id), [42]);
    });

    testWidgets(
      'unblock task deep link selects Board tab and opens the task detail sheet',
      (tester) async {
        final fixture = await _createController(
          snapshot: _widgetHubSnapshot(),
          inboxSnapshot: _widgetInbox(),
        );
        addTearDown(fixture.controller.dispose);
        await _pumpHomeShell(tester, fixture.controller);
        await _openCeoInbox(tester);

        await tester.tap(find.byKey(const ValueKey('ceo-inbox-tab-unblock')));
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('ceo-inbox-unblock-task-501')),
        );
        await tester.pumpAndSettle();
        await tester.pump();
        await tester.pumpAndSettle();

        expect(find.byKey(const Key('ceo-inbox-sheet')), findsNothing);
        expect(
          find.byKey(const ValueKey('task-detail-sheet-501')),
          findsOneWidget,
        );
      },
    );

    testWidgets('unblock schedule deep link selects Board tab schedule mode', (
      tester,
    ) async {
      final fixture = await _createController(
        snapshot: _widgetHubSnapshot(),
        inboxSnapshot: _widgetInbox(),
      );
      addTearDown(fixture.controller.dispose);
      await _pumpHomeShell(tester, fixture.controller);
      await _openCeoInbox(tester);

      await tester.tap(find.byKey(const ValueKey('ceo-inbox-tab-unblock')));
      await tester.pumpAndSettle();
      await tester.tap(
        find.byKey(const ValueKey('ceo-inbox-unblock-schedule-77')),
      );
      await tester.pumpAndSettle();
      await tester.pump();
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('ceo-inbox-sheet')), findsNothing);
      expect(find.byKey(const ValueKey('bot-schedule-view')), findsOneWidget);
    });

    testWidgets(
      'respond deep link falls back to direct peer room when roomId is empty',
      (tester) async {
        final fixture = await _createController(
          snapshot: _widgetHubSnapshot(),
          inboxSnapshot: _widgetInbox(),
        );
        addTearDown(fixture.controller.dispose);
        await _pumpHomeShell(tester, fixture.controller);
        await _openCeoInbox(tester);

        await tester.tap(find.byKey(const ValueKey('ceo-inbox-tab-respond')));
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('ceo-inbox-respond-respond:bot1')),
        );
        await tester.pumpAndSettle();
        await tester.pump();
        await tester.pumpAndSettle();

        expect(find.byKey(const Key('ceo-inbox-sheet')), findsNothing);
        final roomScreen = tester.widget<ChatRoomScreen>(
          find.byType(ChatRoomScreen),
        );
        expect(roomScreen.roomId, 'direct:bot1');
      },
    );

    testWidgets(
      '360x640 1.3x AppBar keeps search and error-only Reconnect visible without overflow',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final searchInAppBar = find.descendant(
          of: find.byType(AppBar),
          matching: find.byKey(const Key('home-global-search-btn')),
        );
        final reconnectInAppBar = find.descendant(
          of: find.byType(AppBar),
          matching: find.byKey(const Key('home-reconnect-btn')),
        );

        for (final mode in [ThemeMode.light, ThemeMode.dark]) {
          for (final errorState in [false, true]) {
            final fixture = await _createController(
              snapshot: _widgetHubSnapshot(),
              inboxSnapshot: _widgetInbox(),
            );
            await _pumpHomeShell(
              tester,
              fixture.controller,
              themeMode: mode,
              narrowTextMatrix: true,
            );
            expect(
              tester.takeException(),
              isNull,
              reason: 'normal AppBar overflow in $mode',
            );
            // The retired inbox shortcut stays gone; search remains.
            expect(
              find.descendant(
                of: find.byType(AppBar),
                matching: find.byKey(const Key('home-ceo-inbox-btn')),
              ),
              findsNothing,
            );
            expect(searchInAppBar, findsOneWidget);
            expect(reconnectInAppBar, findsNothing);

            if (errorState) {
              fixture.client.snapshotError = HubApiException(
                'expired',
                statusCode: 401,
                isAuthGate: true,
              );
              await fixture.controller.refresh();
              await tester.pumpAndSettle();
              expect(
                fixture.controller.connectionState,
                HubConnectionState.error,
              );
              expect(searchInAppBar, findsOneWidget);
              expect(reconnectInAppBar, findsOneWidget);
              expect(
                tester.widget<IconButton>(reconnectInAppBar).onPressed,
                isNotNull,
                reason: 'Reconnect must remain tappable at 360px',
              );
              await tester.tap(reconnectInAppBar);
              await tester.pump();
            }
            expect(
              tester.takeException(),
              isNull,
              reason:
                  '${errorState ? 'error' : 'normal'} AppBar overflow in $mode',
            );
            fixture.controller.dispose();
          }
        }
      },
    );
  });
}
