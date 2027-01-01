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

class _CapturedActRequest {
  const _CapturedActRequest({
    required this.uri,
    required this.body,
  });

  final Uri uri;
  final Map<String, dynamic> body;
}

class _ParityHubApiClient extends HubApiClient {
  _ParityHubApiClient({
    required this.snapshot,
    required this.decisionsResponseBuilder,
    required this.detailResponseBuilder,
    this.inboxSnapshot,
    this.onAct,
  }) : super(
         baseUrl: 'https://parity-test.example.test',
         token: 'tok',
         httpClient: MockClient((request) async {
           return http.Response(
             '{}',
             200,
             headers: {'content-type': 'application/json'},
           );
         }),
       );

  HubSnapshot snapshot;
  CeoInboxSnapshot? inboxSnapshot;
  http.Response Function(Uri uri) decisionsResponseBuilder;
  http.Response Function(String decodedId) detailResponseBuilder;
  http.Response Function(String decodedId, Map<String, dynamic> body)? onAct;

  int decisionsFetchCount = 0;
  final List<_CapturedActRequest> capturedActs = <_CapturedActRequest>[];
  final StreamController<SseEvent> sseController =
      StreamController<SseEvent>.broadcast();

  HubApiClient _wireClient() {
    return HubApiClient(
      baseUrl: baseUrl,
      token: token,
      httpClient: MockClient((request) async {
        final path = request.url.path;
        if (path == '/api/executive-overview/decisions' &&
            request.method == 'GET') {
          decisionsFetchCount++;
          return decisionsResponseBuilder(request.url);
        }
        if (path.startsWith('/api/executive-overview/decisions/') &&
            path.endsWith('/act') &&
            request.method == 'POST') {
          final encoded = path.substring(
            '/api/executive-overview/decisions/'.length,
            path.length - '/act'.length,
          );
          final decodedId = Uri.decodeComponent(encoded);
          final body = Map<String, dynamic>.from(
            jsonDecode(request.body) as Map,
          );
          capturedActs.add(_CapturedActRequest(uri: request.url, body: body));
          if (onAct != null) {
            return onAct!(decodedId, body);
          }
          return http.Response(
            jsonEncode({
              'ok': true,
              'id': decodedId,
              'action': body['action'],
              'state': body['action'] == 're_brief'
                  ? 'pending_reply'
                  : 'answered',
              'outcome': body['selected_option'] ?? body['note'] ?? 'done',
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (path.startsWith('/api/executive-overview/decisions/') &&
            request.method == 'GET') {
          final encoded = path.substring(
            '/api/executive-overview/decisions/'.length,
          );
          final decodedId = Uri.decodeComponent(encoded);
          return detailResponseBuilder(decodedId);
        }
        return http.Response(
          '{}',
          200,
          headers: {'content-type': 'application/json'},
        );
      }),
    );
  }

  @override
  Future<HubSnapshot> fetchSnapshot() async => snapshot;

  @override
  Future<CeoInboxSnapshot> fetchInbox({
    int limit = 50,
    String? viewerId,
  }) async {
    return inboxSnapshot ??
        const CeoInboxSnapshot(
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
  }

  @override
  Future<CeoDecisionQueueSnapshot> fetchCeoDecisions({
    String lane = 'ceo',
    String status = 'open',
    bool dedup = true,
    int limit = 50,
    int offset = 0,
  }) {
    final wire = _wireClient();
    return wire
        .fetchCeoDecisions(
          lane: lane,
          status: status,
          dedup: dedup,
          limit: limit,
          offset: offset,
        )
        .whenComplete(wire.close);
  }

  @override
  Future<CeoDecisionDetail> fetchCeoDecisionDetail(String decisionId) {
    final wire = _wireClient();
    return wire.fetchCeoDecisionDetail(decisionId).whenComplete(wire.close);
  }

  @override
  Future<CeoDecisionActionResult> actOnCeoDecision(
    String decisionId, {
    required String action,
    required String expectedState,
    required String expectedRevision,
    required String idempotencyKey,
    String? selectedOption,
    String? note,
    int? deferHours,
  }) {
    final wire = _wireClient();
    return wire
        .actOnCeoDecision(
          decisionId,
          action: action,
          expectedState: expectedState,
          expectedRevision: expectedRevision,
          idempotencyKey: idempotencyKey,
          selectedOption: selectedOption,
          note: note,
          deferHours: deferHours,
        )
        .whenComplete(wire.close);
  }

  @override
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) {
    return sseController.stream;
  }

  @override
  void close() {
    unawaited(sseController.close());
  }
}

HubSnapshot _baseSnapshot({
  List<HumanApproval> approvals = const <HumanApproval>[],
  String? ceoDecisionsRevision,
  int? ceoDecisionsCount,
  int? ceoOpsIssuesCount,
}) {
  return HubSnapshot(
    peers: const [
      PeerInfo(id: 'me1', alias: 'CEO', role: 'human', status: 'online'),
      PeerInfo(
        id: 'bot1',
        alias: 'AlphaBot',
        role: 'openbot',
        kind: 'openbot',
        status: 'online',
      ),
    ],
    recentMessages: const [],
    rooms: const [
      ChatRoomInfo(id: 'room-ops', name: 'Ops Room', members: ['bot1']),
    ],
    tasks: const [],
    taskCounts: const {'queued': 0, 'in_progress': 0, 'review': 0, 'done': 0},
    autoTaskEnabled: false,
    approvals: approvals,
    pendingApprovalsCount: approvals.where((a) => a.isPending).length,
    ceoDecisionsCount: ceoDecisionsCount,
    ceoOpsIssuesCount: ceoOpsIssuesCount,
    ceoDecisionsRevision: ceoDecisionsRevision,
  );
}

Map<String, dynamic> _jsonQuestionItem({
  String id = 'question:12',
  String title = 'Q3 클라우드 예산 증액 여부',
  String summary = 'GPU 노드 추가 비용 월 120만원 승인 검토가 필요합니다.',
  String state = 'open',
  String revision = 'rev_q12_0001',
  String? dueAt = '2026-12-20',
  String recommend = '옵션 A (증액)',
  List<String> options = const ['옵션 A (증액)', '옵션 B (현행 유지)'],
  Map<String, dynamic>? sourceAnchor,
}) {
  return <String, dynamic>{
    'id': id,
    'source_kind': 'person_question',
    'owner_lane': 'ceo_decision',
    'title': title,
    'summary': summary,
    'status': state,
    'severity': 'high',
    'due_at': dueAt,
    'requester_id': 'bot1',
    'requester_alias': 'AlphaBot',
    'created_at': '2026-12-15T08:00:00Z',
    'revision': revision,
    'duplicate_of_id': null,
    'linked_ids': const <String>[],
    'linked_resolved': false,
    'source_anchor':
        sourceAnchor ??
        const {
          'status': 'exact',
          'room_id': 'direct:bot1',
          'message_id': 42,
          'room_label': 'AlphaBot DM',
        },
    'options': options,
    'recommend': recommend,
    'reason': '지연율이 28% 개선됩니다.',
  };
}

Map<String, dynamic> _jsonOrgCaseItem({
  String id = 'org_case:budget-q3',
  String title = '배포 승인 담당자 재지정',
  String summary = '야간 배포 검토 담당 봇 배정이 필요합니다.',
  String state = 'person',
  String revision = 'rev_oc_0002',
}) {
  return <String, dynamic>{
    'id': id,
    'source_kind': 'org_case',
    'owner_lane': 'ceo_decision',
    'title': title,
    'summary': summary,
    'status': state,
    'severity': 'high',
    'due_at': null,
    'requester_id': 'bot1',
    'requester_alias': 'AlphaBot',
    'created_at': '2026-12-15T08:05:00Z',
    'revision': revision,
    'source_anchor': const {
      'status': 'none',
      'room_id': null,
      'message_id': null,
      'room_label': null,
    },
  };
}

Map<String, dynamic> _jsonOpsIssueItem() {
  return const <String, dynamic>{
    'id': 'incident:disk-alert',
    'source_kind': 'incident',
    'owner_lane': 'ops_issue',
    'title': '디스크 사용량 경고',
    'summary': '운영 이슈이므로 대표 결정 목록에서 제외되어야 합니다.',
    'status': 'open',
    'severity': 'medium',
    'requester_id': 'hubbot',
    'requester_alias': '허브봇',
    'revision': 'rev_inc_01',
  };
}

Future<({HubController controller, _ParityHubApiClient client})>
_createParityFixture({
  required HubSnapshot snapshot,
  required http.Response Function(Uri uri) decisionsResponseBuilder,
  http.Response Function(String decodedId)? detailResponseBuilder,
  CeoInboxSnapshot? inboxSnapshot,
  http.Response Function(String decodedId, Map<String, dynamic> body)? onAct,
  AppLanguage language = AppLanguage.ko,
}) async {
  SharedPreferences.setMockInitialValues({});
  final client = _ParityHubApiClient(
    snapshot: snapshot,
    inboxSnapshot: inboxSnapshot,
    decisionsResponseBuilder: decisionsResponseBuilder,
    detailResponseBuilder:
        detailResponseBuilder ??
        (id) => http.Response(
          jsonEncode({'ok': false, 'error': 'decision_not_found'}),
          404,
          headers: {'content-type': 'application/json'},
        ),
    onAct: onAct,
  );
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: language,
    clientFactory: (_) => client,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Parity Hub',
    url: 'https://parity-test.example.test',
    token: 'tok',
  );
  for (var i = 0; i < 20; i++) {
    await Future<void>.microtask(() {});
  }
  return (controller: controller, client: client);
}

Future<void> _pumpApp(
  WidgetTester tester,
  HubController controller, {
  int initialTabIndex = 0,
}) async {
  await tester.pumpWidget(
    ListenableBuilder(
      listenable: controller,
      builder: (_, _) => MaterialApp(
        theme: buildLightTheme(),
        darkTheme: buildDarkTheme(),
        themeMode: ThemeMode.light,
        home: HomeShell(
          controller: controller,
          initialTabIndex: initialTabIndex,
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

Future<void> _openInbox(WidgetTester tester) async {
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

  group('Issue #515 Mobile CEO Decision Parity', () {
    testWidgets(
      '1) pendingApprovals == 0 with open CEO questions & org_cases shows canonical cards, excludes ops issues, and renders ManageTab strip',
      (tester) async {
        final fixture = await _createParityFixture(
          snapshot: _baseSnapshot(
            approvals: const [],
            ceoDecisionsRevision: 'rev_initial_01',
            ceoDecisionsCount: 2,
            ceoOpsIssuesCount: 3,
          ),
          decisionsResponseBuilder: (_) => http.Response(
            jsonEncode({
              'ok': true,
              'items': [
                _jsonQuestionItem(),
                _jsonOrgCaseItem(),
                _jsonOpsIssueItem(),
              ],
              'total': 2,
              'raw_total': 6,
              'canonical_ceo_total': 2,
              'canonical_ops_total': 3,
              'formal_approvals_pending': 0,
              'ceo_decision_total': 2,
              'ops_issue_total': 3,
              'duplicates_collapsed': 1,
              'linked_resolved_excluded': 0,
              'decisions_revision': 'rev_initial_01',
              'has_more': false,
            }),
            200,
            headers: {'content-type': 'application/json'},
          ),
        );
        addTearDown(fixture.controller.dispose);

        expect(fixture.controller.formalPendingApprovalsCount, 0);
        expect(fixture.controller.canonicalCeoDecisionCount, 2);
        expect(fixture.controller.canonicalOpsIssuesCount, 3);
        expect(fixture.controller.inboxActionCount, 2);
        expect(
          fixture.controller.canonicalCeoDecisions.map((e) => e.id).toList(),
          ['question:12', 'org_case:budget-q3'],
        );

        // Open ManageTab (index 2) first and verify PendingApprovalsStrip shows CEO decisions waiting.
        await _pumpApp(tester, fixture.controller, initialTabIndex: 2);
        expect(
          find.byKey(const Key('manage-ceo-decisions-strip')),
          findsOneWidget,
        );
        expect(find.text('대표 결정 대기 2건 · 공식 승인 0건'), findsOneWidget);

        // Tapping the ManageTab strip opens the Inbox sheet directly on the Decide lane.
        await tester.tap(find.byKey(const Key('manage-ceo-decisions-open')));
        await tester.pumpAndSettle();

        expect(find.byKey(const Key('ceo-inbox-sheet')), findsOneWidget);
        expect(find.text('지금 결정할 일이 없습니다.'), findsNothing);
        expect(find.text('공식 승인 0 · 대표 결정 2'), findsOneWidget);
        expect(find.text('운영 이슈 3'), findsOneWidget);
        expect(
          tester
              .widget<Text>(find.byKey(const ValueKey('ceo-inbox-count-decide')))
              .data,
          '2',
        );
        expect(
          find.byKey(const ValueKey('ceo-decision-card-question:12')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('ceo-decision-card-org_case:budget-q3')),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: find.byKey(const Key('ceo-inbox-sheet')),
            matching: find.text('Q3 클라우드 예산 증액 여부'),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: find.byKey(const Key('ceo-inbox-sheet')),
            matching: find.text('배포 승인 담당자 재지정'),
          ),
          findsOneWidget,
        );
        // Ops issues must never appear as CEO decision cards.
        expect(
          find.byKey(const ValueKey('ceo-decision-card-incident:disk-alert')),
          findsNothing,
        );
      },
    );

    testWidgets(
      '2) detail sheet renders full context, exact anchor jump + honest no-anchor label, and executes answer/defer/cancel/re_brief with CAS fence & confirm:true',
      (tester) async {
        final openIds = <String>['question:12', 'org_case:budget-q3'];
        var currentRev = 'rev_step_1';

        final fixture = await _createParityFixture(
          snapshot: _baseSnapshot(
            approvals: const [],
            ceoDecisionsRevision: currentRev,
          ),
          decisionsResponseBuilder: (_) {
            final items = <Map<String, dynamic>>[
              if (openIds.contains('question:12')) _jsonQuestionItem(),
              if (openIds.contains('org_case:budget-q3')) _jsonOrgCaseItem(),
            ];
            return http.Response(
              jsonEncode({
                'ok': true,
                'items': items,
                'total': items.length,
                'canonical_ceo_total': items.length,
                'canonical_ops_total': 0,
                'formal_approvals_pending': 0,
                'decisions_revision': currentRev,
                'has_more': false,
              }),
              200,
              headers: {'content-type': 'application/json'},
            );
          },
          detailResponseBuilder: (decodedId) {
            if (decodedId == 'question:12') {
              return http.Response(
                jsonEncode({
                  'ok': true,
                  'detail': {
                    'id': 'question:12',
                    'source_kind': 'person_question',
                    'owner_lane': 'ceo_decision',
                    'status': 'open',
                    'title': 'Q3 클라우드 예산 증액 여부',
                    'what_and_why': {
                      'summary': 'GPU 증설 여부 결정',
                      'question': '월 120만원 증액을 승인하시겠습니까?',
                      'situation': '추론 대기열이 피크 시간대에 3배 증가했습니다.',
                      'raised': 'AlphaBot 부하 모니터링 결과',
                    },
                    'facts_and_impact': {
                      'requester_alias': 'AlphaBot',
                      'due_at': '2026-12-20',
                      'severity': 'high',
                      'linked_ids': const <String>[],
                    },
                    'options_and_actions': {
                      'options': ['옵션 A (증액)', '옵션 B (현행 유지)'],
                      'recommend': '옵션 A (증액)',
                      'reason': '지연율이 28% 개선됩니다.',
                      'available_actions': [
                        'answer',
                        'defer',
                        'cancel',
                        're_brief',
                      ],
                    },
                    'source_anchor': {
                      'status': 'exact',
                      'room_id': 'direct:bot1',
                      'message_id': 42,
                      'room_label': 'AlphaBot DM',
                    },
                    'fence': {
                      'expected_state': 'open',
                      'expected_revision': 'rev_q12_0001',
                    },
                  },
                }),
                200,
                headers: {'content-type': 'application/json'},
              );
            }
            return http.Response(
              jsonEncode({
                'ok': true,
                'detail': {
                  'id': 'org_case:budget-q3',
                  'source_kind': 'org_case',
                  'owner_lane': 'ceo_decision',
                  'status': 'person',
                  'title': '배포 승인 담당자 재지정',
                  'what_and_why': {
                    'situation': '야간 배포 검토 담당 봇이 비어 있습니다.',
                    'question': '담당 봇을 지정하거나 케이스를 정리해 주세요.',
                  },
                  'options_and_actions': {
                    'options': const <String>[],
                    'available_actions': ['resolve_case', 'cancel', 're_brief'],
                  },
                  'source_anchor': {
                    'status': 'none',
                    'room_id': null,
                    'message_id': null,
                  },
                  'fence': {
                    'expected_state': 'person',
                    'expected_revision': 'rev_oc_0002',
                  },
                },
              }),
              200,
              headers: {'content-type': 'application/json'},
            );
          },
          onAct: (decodedId, body) {
            final act = body['action'];
            if (act == 'answer' || act == 'cancel' || act == 'resolve_case') {
              openIds.remove(decodedId);
              currentRev = 'rev_after_${act}_$decodedId';
            }
            return http.Response(
              jsonEncode({
                'ok': true,
                'id': decodedId,
                'action': act,
                'state': act == 're_brief' ? 'pending_reply' : 'answered',
                'outcome': body['selected_option'] ?? body['note'] ?? act,
              }),
              200,
              headers: {'content-type': 'application/json'},
            );
          },
        );
        addTearDown(fixture.controller.dispose);

        await _pumpApp(tester, fixture.controller);
        await _openInbox(tester);

        // 2a. Open org_case with status == 'none' -> verifies honest no-anchor notice and cancel action.
        await tester.tap(
          find.byKey(const ValueKey('ceo-decision-card-org_case:budget-q3')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const Key('ceo-decision-detail-no-anchor')),
          findsOneWidget,
        );
        expect(find.text('연결된 원본 대화방 없음'), findsOneWidget);
        expect(
          find.byKey(const Key('ceo-decision-detail-open-room')),
          findsNothing,
        );

        await tester.scrollUntilVisible(
          find.byKey(const Key('ceo-decision-act-cancel')),
          200,
          scrollable: find
              .descendant(
                of: find.byKey(const Key('ceo-decision-detail-sheet')),
                matching: find.byType(Scrollable),
              )
              .first,
        );
        await tester.tap(find.byKey(const Key('ceo-decision-act-cancel')));
        await tester.pumpAndSettle();

        expect(fixture.client.capturedActs, hasLength(1));
        final cancelReq = fixture.client.capturedActs.last;
        expect(cancelReq.body['action'], 'cancel');
        expect(cancelReq.body['confirm'], isTrue);
        expect(cancelReq.body['expected_state'], 'person');
        expect(cancelReq.body['expected_revision'], 'rev_oc_0002');
        expect(
          (cancelReq.body['idempotency_key'] as String?)?.isNotEmpty,
          isTrue,
        );
        // Closed org_case is immediately removed from the Inbox list.
        expect(
          find.byKey(const ValueKey('ceo-decision-card-org_case:budget-q3')),
          findsNothing,
        );

        // 2b. Open question:12 -> verifies context, recommendation, exact source_anchor, re_brief, defer, answer.
        await tester.tap(
          find.byKey(const ValueKey('ceo-decision-card-question:12')),
        );
        await tester.pumpAndSettle();
        expect(find.text('추론 대기열이 피크 시간대에 3배 증가했습니다.'), findsOneWidget);
        expect(find.text('추천안: 옵션 A (증액)'), findsOneWidget);
        expect(find.text('지연율이 28% 개선됩니다.'), findsOneWidget);
        expect(
          find.byKey(const Key('ceo-decision-detail-open-room')),
          findsOneWidget,
        );

        // Test re_brief
        final detailScroll = find
            .descendant(
              of: find.byKey(const Key('ceo-decision-detail-sheet')),
              matching: find.byType(Scrollable),
            )
            .first;
        await tester.scrollUntilVisible(
          find.byKey(const Key('ceo-decision-act-rebrief')),
          200,
          scrollable: detailScroll,
        );
        await tester.tap(find.byKey(const Key('ceo-decision-act-rebrief')));
        await tester.pumpAndSettle();
        expect(fixture.client.capturedActs.last.body['action'], 're_brief');
        expect(fixture.client.capturedActs.last.body['confirm'], isTrue);

        // Test defer (closes detail sheet, keeps item open)
        await tester.scrollUntilVisible(
          find.byKey(const Key('ceo-decision-act-defer')),
          200,
          scrollable: detailScroll,
        );
        await tester.tap(find.byKey(const Key('ceo-decision-act-defer')));
        await tester.pumpAndSettle();
        expect(fixture.client.capturedActs.last.body['action'], 'defer');
        expect(fixture.client.capturedActs.last.body['defer_hours'], 24);
        expect(fixture.client.capturedActs.last.body['confirm'], isTrue);
        expect(
          find.byKey(const ValueKey('ceo-decision-card-question:12')),
          findsOneWidget,
        );

        // Re-open question:12, verify exact room anchor jump first
        await tester.tap(
          find.byKey(const ValueKey('ceo-decision-card-question:12')),
        );
        await tester.pumpAndSettle();
        await tester.scrollUntilVisible(
          find.byKey(const Key('ceo-decision-detail-open-room')),
          200,
          scrollable: find
              .descendant(
                of: find.byKey(const Key('ceo-decision-detail-sheet')),
                matching: find.byType(Scrollable),
              )
              .first,
        );
        await tester.tap(
          find.byKey(const Key('ceo-decision-detail-open-room')),
        );
        await tester.pumpAndSettle();

        final roomScreen = tester.widget<ChatRoomScreen>(
          find.byType(ChatRoomScreen),
        );
        expect(roomScreen.roomId, 'direct:bot1');
        expect(roomScreen.initialHighlightMessageId, 42);

        // Navigate back to HomeShell and execute answer on question:12
        Navigator.of(tester.element(find.byType(ChatRoomScreen))).pop();
        await tester.pumpAndSettle();
        await _openInbox(tester);
        await tester.tap(
          find.byKey(const ValueKey('ceo-decision-card-question:12')),
        );
        await tester.pumpAndSettle();

        final answerScroll = find
            .descendant(
              of: find.byKey(const Key('ceo-decision-detail-sheet')),
              matching: find.byType(Scrollable),
            )
            .first;
        await tester.scrollUntilVisible(
          find.byKey(const Key('ceo-decision-act-primary')),
          200,
          scrollable: answerScroll,
        );
        await tester.enterText(
          find.byKey(const Key('ceo-decision-detail-note')),
          '예산 승인합니다.',
        );
        await tester.pump();
        await tester.tap(find.byKey(const Key('ceo-decision-act-primary')));
        await tester.pumpAndSettle();

        final answerReq = fixture.client.capturedActs.last;
        expect(answerReq.body['action'], 'answer');
        expect(answerReq.body['confirm'], isTrue);
        expect(answerReq.body['expected_state'], 'open');
        expect(answerReq.body['expected_revision'], 'rev_q12_0001');
        expect(answerReq.body['selected_option'], '옵션 A (증액)');
        expect(answerReq.body['note'], '예산 승인합니다.');
        // Closed decision is removed from Inbox list and empty state now appears.
        expect(
          find.byKey(const ValueKey('ceo-decision-card-question:12')),
          findsNothing,
        );
        expect(find.text('지금 결정할 일이 없습니다.'), findsOneWidget);
      },
    );

    testWidgets(
      '3) legacy broker 404/405/501 gracefully falls back to approvals-only mode with explicit label',
      (tester) async {
        for (final statusCode in [404, 405, 501]) {
          final client = HubApiClient(
            baseUrl: 'https://legacy-hub.example.test',
            token: 'tok',
            httpClient: MockClient(
              (_) async => http.Response(
                jsonEncode({'ok': false, 'error': 'not_found'}),
                statusCode,
                headers: {'content-type': 'application/json'},
              ),
            ),
          );
          final result = await client.fetchCeoDecisions();
          expect(result.legacyUnsupported, isTrue);
          expect(result.items, isEmpty);
          client.close();
        }

        const formalApproval = HumanApproval(
          id: 99,
          requesterId: 'bot1',
          requesterAlias: 'AlphaBot',
          targetHumanId: 'me1',
          title: '구버전 공식 승인 카드',
          summary: '승인만 지원되는 허브입니다.',
          createdAt: '2026-12-15T08:00:00Z',
        );
        final fixture = await _createParityFixture(
          snapshot: _baseSnapshot(approvals: const [formalApproval]),
          inboxSnapshot: const CeoInboxSnapshot(
            ok: true,
            generatedAt: '2026-12-15T08:00:00Z',
            counts: CeoInboxCounts(
              decide: 1,
              unblock: 0,
              respond: 0,
              activity: 0,
              totalAction: 1,
            ),
            decide: [
              CeoInboxDecideItem(
                key: 'decide:99',
                id: 99,
                title: '구버전 공식 승인 카드',
                summary: '승인만 지원되는 허브입니다.',
                requesterId: 'bot1',
                requesterAlias: 'AlphaBot',
                targetHumanId: 'me1',
                status: 'pending',
                createdAt: '2026-12-15T08:00:00Z',
                ageMs: 1000,
              ),
            ],
          ),
          decisionsResponseBuilder: (_) => http.Response(
            jsonEncode({'ok': false, 'error': 'not_found'}),
            404,
            headers: {'content-type': 'application/json'},
          ),
        );
        addTearDown(fixture.controller.dispose);

        expect(fixture.controller.ceoDecisionsLegacyFallback, isTrue);
        expect(fixture.controller.canonicalCeoDecisionCount, 1);
        expect(fixture.controller.formalPendingApprovalsCount, 1);

        await _pumpApp(tester, fixture.controller);
        await _openInbox(tester);

        expect(
          find.byKey(const Key('ceo-inbox-legacy-fallback-note')),
          findsOneWidget,
        );
        expect(find.text('구버전 허브: 공식 승인 카드만 표시'), findsOneWidget);
        expect(
          find.byKey(const ValueKey('ceo-inbox-decide-item-99')),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      '4) bidirectional SSE sync refreshes canonical CEO decisions when snapshot ceo_decisions_revision changes',
      (tester) async {
        var openItems = <Map<String, dynamic>>[
          _jsonQuestionItem(id: 'question:12', title: '웹에서 곧 처리될 안건'),
          _jsonQuestionItem(id: 'question:13', title: '남아 있는 대표 결정'),
        ];
        var rev = 'rev_sse_v1';

        final fixture = await _createParityFixture(
          snapshot: _baseSnapshot(
            approvals: const [],
            ceoDecisionsCount: 2,
            ceoOpsIssuesCount: 0,
            ceoDecisionsRevision: rev,
          ),
          decisionsResponseBuilder: (_) => http.Response(
            jsonEncode({
              'ok': true,
              'items': openItems,
              'total': openItems.length,
              'canonical_ceo_total': openItems.length,
              'canonical_ops_total': 0,
              'formal_approvals_pending': 0,
              'decisions_revision': rev,
              'has_more': false,
            }),
            200,
            headers: {'content-type': 'application/json'},
          ),
        );
        addTearDown(fixture.controller.dispose);

        await _pumpApp(tester, fixture.controller);
        await _openInbox(tester);

        expect(
          find.byKey(const ValueKey('ceo-decision-card-question:12')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('ceo-decision-card-question:13')),
          findsOneWidget,
        );
        final fetchCountBefore = fixture.client.decisionsFetchCount;

        // Simulate Web closing question:12 and broker pushing an SSE snapshot with new ceo_decisions_revision.
        openItems = <Map<String, dynamic>>[
          _jsonQuestionItem(id: 'question:13', title: '남아 있는 대표 결정'),
        ];
        rev = 'rev_sse_v2';
        fixture.client.sseController.add(
          SseEvent(
            event: 'snapshot',
            data: jsonEncode({
              'peers': const [
                {
                  'id': 'me1',
                  'alias': 'CEO',
                  'role': 'human',
                  'status': 'online',
                },
                {
                  'id': 'bot1',
                  'alias': 'AlphaBot',
                  'role': 'openbot',
                  'kind': 'openbot',
                  'status': 'online',
                },
              ],
              'recent_messages': const [],
              'rooms': const [],
              'tasks': const [],
              'task_counts': const {
                'queued': 0,
                'in_progress': 0,
                'review': 0,
                'done': 0,
              },
              'auto_task_enabled': false,
              'approvals': const [],
              'pending_approvals_count': 0,
              'ceo_decisions_count': 1,
              'ceo_ops_issues_count': 0,
              'ceo_decisions_revision': 'rev_sse_v2',
            }),
          ),
        );
        await tester.pumpAndSettle();

        expect(
          fixture.client.decisionsFetchCount,
          greaterThan(fetchCountBefore),
        );
        expect(fixture.controller.canonicalCeoDecisionCount, 1);
        expect(
          find.byKey(const ValueKey('ceo-decision-card-question:12')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('ceo-decision-card-question:13')),
          findsOneWidget,
        );
        expect(find.text('공식 승인 0 · 대표 결정 1'), findsOneWidget);
      },
    );
  });
}
