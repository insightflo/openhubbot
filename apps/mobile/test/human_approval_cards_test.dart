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
import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';
import 'package:peers_bridge_mobile/widgets/link_safety_sheet.dart';
import 'package:peers_bridge_mobile/widgets/telephony_settings_sheet.dart';

http.Response _json(Object data, [int status = 200]) => http.Response(
  jsonEncode(data),
  status,
  headers: const {'content-type': 'application/json; charset=utf-8'},
);

Map<String, dynamic> _approvalJson({String status = 'pending'}) => {
  'id': 42,
  'requester_id': 'scout',
  'requester_alias': 'Scout',
  'target_human_id': 'me',
  'source_room_id': 'grp:launch',
  'source_room_label': 'Launch Crew',
  'source_message_id': 100,
  'relay_message_id': 200,
  'title': 'Release tag approval',
  'summary': 'Create the release tag after review.',
  'status': status,
  'decision_note': status == 'pending' ? null : 'Looks good',
  'decided_by': status == 'pending' ? null : 'me',
  'created_at': '2026-01-02T03:04:05Z',
  'decided_at': status == 'pending' ? null : '2026-01-02T04:04:05Z',
};

Map<String, dynamic> _choiceApprovalJson({
  String status = 'pending',
  String? selectedOption,
}) => {
  'id': 43,
  'requester_id': 'builder',
  'requester_alias': 'Builder',
  'target_human_id': 'me',
  'source_room_id': 'grp:launch',
  'source_room_label': 'Launch Crew',
  'source_message_id': 101,
  'relay_message_id': 201,
  'title': 'Archil 제출용 YouTube 채널 선택 (3지선다)',
  'summary': 'Archil이 최종 제출할 YouTube 채널을 3가지 후보 중에서 골라 주세요.',
  'status': status,
  'options': [
    '인플로(추천)',
    '월간 코드리뷰 — 국내외 기술 아티클을 월간 단위로 큐레이션해서 요약 뉴스레터로 제공하는 채널',
    '테크 브리핑',
  ],
  'selected_option': selectedOption,
  'decision_note': null,
  'decided_by': null,
  'created_at': '2026-01-02T03:04:05Z',
  'decided_at': null,
};

Future<HubController> _demoController({
  bool korean = true,
  DemoHubApiClient? demo,
}) async {
  SharedPreferences.setMockInitialValues({});
  final client =
      demo ?? DemoHubApiClient(korean: korean, replyDelay: Duration.zero);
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

class _FixedApprovalsDemoClient extends DemoHubApiClient {
  _FixedApprovalsDemoClient(this.fixed)
    : super(korean: true, replyDelay: Duration.zero);

  final List<HumanApproval> fixed;

  @override
  Future<List<HumanApproval>> fetchApprovals({String status = 'all'}) async =>
      fixed;

  @override
  Future<HubSnapshot> fetchSnapshot() async {
    final snap = await super.fetchSnapshot();
    return HubSnapshot(
      peers: snap.peers,
      recentMessages: snap.recentMessages,
      rooms: snap.rooms,
      tasks: snap.tasks,
      taskCounts: snap.taskCounts,
      autoTaskEnabled: snap.autoTaskEnabled,
      approvals: List<HumanApproval>.unmodifiable(fixed),
      pendingApprovalsCount: fixed.where((a) => a.isPending).length,
      hubbot: snap.hubbot,
      schedulesSummary: snap.schedulesSummary,
      eventSeq: snap.eventSeq,
    );
  }

  @override
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) {
    return super
        .connectSse(idleTimeout: idleTimeout, lastEventId: lastEventId)
        .map((event) {
          if (event.event != 'snapshot') return event;
          final data = event.jsonData;
          if (data == null) return event;
          final patched = <String, dynamic>{
            ...data,
            'approvals': fixed.map((a) => a.toJson()).toList(growable: false),
            'pending_approvals_count': fixed
                .where((a) => a.isPending)
                .length,
          };
          return SseEvent(
            event: event.event,
            data: jsonEncode(patched),
            id: event.id,
          );
        });
  }

}

Future<HubController> _fixedApprovalsController(
  List<HumanApproval> approvals,
) async {
  SharedPreferences.setMockInitialValues({});
  final client = _FixedApprovalsDemoClient(approvals);
  final controller = HubController(
    enableNotifications: false,
    defaultLanguage: AppLanguage.ko,
    clientFactory: (_) => client,
  );
  addTearDown(controller.dispose);
  await controller.init();
  await controller.enterDemoMode();
  await controller.refreshApprovals();
  return controller;
}

Future<void> _pumpRoom(
  WidgetTester tester,
  HubController controller, {
  String roomId = 'direct:scout',
  Future<bool> Function(Uri)? attachmentLauncher,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      theme: buildDarkTheme(),
      home: ChatRoomScreen(
        controller: controller,
        roomId: roomId,
        attachmentLauncher: attachmentLauncher,
      ),
    ),
  );
  await tester.pumpAndSettle();
}

class _BlockingDecisionDemoClient extends DemoHubApiClient {
  _BlockingDecisionDemoClient() : super(replyDelay: Duration.zero);

  final completer = Completer<HumanApproval>();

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
  }) => completer.future;
}

/// Captures decideApproval arguments (including selectedOption) while
/// delegating to the real demo implementation, so widget-level flows can be
/// asserted without touching the exact-map JSON tests.
class _CapturingDemoClient extends DemoHubApiClient {
  _CapturingDemoClient({required super.includeChoiceApproval})
    : super(korean: true, replyDelay: Duration.zero);

  final List<Map<String, String?>> decideCalls = <Map<String, String?>>[];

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
  }) {
    decideCalls.add({
      'decision': decision,
      'selected_option': selectedOption,
    });
    return super.decideApproval(
      approvalId,
      decision: decision,
      note: note,
      decidedBy: decidedBy,
      selectedOption: selectedOption,
      selectedOptions: selectedOptions,
      otherText: otherText,
      answers: answers,
    );
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('approval and link safety models', () {
    test('HumanApproval.fromJson parses snake-case fields', () {
      final approval = HumanApproval.fromJson(_approvalJson());
      expect(approval.id, 42);
      expect(approval.requesterId, 'scout');
      expect(approval.requesterAlias, 'Scout');
      expect(approval.targetHumanId, 'me');
      expect(approval.sourceRoomId, 'grp:launch');
      expect(approval.sourceRoomLabel, 'Launch Crew');
      expect(approval.sourceMessageId, 100);
      expect(approval.relayMessageId, 200);
      expect(approval.title, 'Release tag approval');
      expect(approval.summary, contains('release tag'));
      expect(approval.status, 'pending');
      expect(approval.isPending, isTrue);
      expect(approval.createdAt, '2026-01-02T03:04:05Z');
    });

    test('HubSnapshot parses approvals and pending count fallback', () {
      final json = _approvalJson()..remove('status');
      final fallback = HubSnapshot.fromJson({
        'peers': const [],
        'recent_messages': const [],
        'rooms': const [],
        'tasks': const [],
        'task_counts': const <String, int>{},
        'approvals': [json],
      });
      expect(fallback.approvals, hasLength(1));
      expect(fallback.pendingApprovalsCount, 1);

      final explicit = HubSnapshot.fromJson({
        'peers': const [],
        'recent_messages': const [],
        'rooms': const [],
        'tasks': const [],
        'task_counts': const <String, int>{},
        'approvals': [_approvalJson(status: 'approved')],
        'pending_approvals_count': 3,
      });
      expect(explicit.approvals.single.status, 'approved');
      expect(explicit.pendingApprovalsCount, 3);
    });

    test('HumanApproval.fromJson parses options and selected_option', () {
      final approval = HumanApproval.fromJson(_choiceApprovalJson());
      expect(approval.id, 43);
      expect(approval.options, hasLength(3));
      expect(approval.options.first, '인플로(추천)');
      expect(approval.selectedOption, isNull);
      expect(approval.isPending, isTrue);
      expect(approval.isCancelled, isFalse);

      final decided = HumanApproval.fromJson(
        _choiceApprovalJson(status: 'approved', selectedOption: '인플로(추천)'),
      );
      expect(decided.selectedOption, '인플로(추천)');
      expect(decided.isPending, isFalse);

      final cancelled = HumanApproval.fromJson(
        _choiceApprovalJson(status: 'cancelled'),
      );
      expect(cancelled.isCancelled, isTrue);
      expect(cancelled.isPending, isFalse);
    });

    test('HumanApproval.fromJson tolerates legacy payloads without options', () {
      final legacy = HumanApproval.fromJson(_approvalJson());
      expect(legacy.options, isEmpty);
      expect(legacy.selectedOption, isNull);

      final noisy = HumanApproval.fromJson({
        ..._approvalJson(),
        'options': <Object?>['', '   ', null, 'OK'],
      });
      expect(noisy.options, ['OK']);

      final updated = noisy.copyWith(
        status: 'approved',
        selectedOption: 'OK',
      );
      expect(updated.status, 'approved');
      expect(updated.options, ['OK']);
      expect(updated.selectedOption, 'OK');
    });
  });

  group('HubApiClient approval/link contracts', () {
    test('decideApproval POSTs decision, note, and decided_by', () async {
      final requests = <http.Request>[];
      final mock = MockClient((req) async {
        requests.add(req);
        return _json({'approval': _approvalJson(status: 'approved')});
      });
      final api = HubApiClient(
        baseUrl: 'https://hub.example.com',
        token: 'token',
        httpClient: mock,
      );

      final approval = await api.decideApproval(
        42,
        decision: 'approved',
        note: 'ship it',
        decidedBy: 'me',
      );

      expect(approval.status, 'approved');
      expect(requests, hasLength(1));
      final req = requests.single;
      expect(req.method, 'POST');
      expect(req.url.path, '/api/approvals/42/decide');
      expect(jsonDecode(req.body), {
        'decision': 'approved',
        'note': 'ship it',
        'decided_by': 'me',
      });
    });

    test('decideApproval includes selected_option only when non-empty', () async {
      final requests = <http.Request>[];
      final mock = MockClient((req) async {
        requests.add(req);
        return _json({
          'approval': _choiceApprovalJson(
            status: 'approved',
            selectedOption: '인플로(추천)',
          ),
        });
      });
      final api = HubApiClient(
        baseUrl: 'https://hub.example.com',
        token: 'token',
        httpClient: mock,
      );

      final approval = await api.decideApproval(
        43,
        decision: 'approved',
        selectedOption: '인플로(추천)',
        decidedBy: 'me',
      );

      expect(approval.selectedOption, '인플로(추천)');
      expect(approval.options, hasLength(3));
      expect(jsonDecode(requests[0].body), {
        'decision': 'approved',
        'selected_option': '인플로(추천)',
        'decided_by': 'me',
      });

      // Whitespace-only selected_option must not leak into the JSON body.
      await api.decideApproval(43, decision: 'approved', selectedOption: '   ');
      expect(jsonDecode(requests[1].body), {'decision': 'approved'});
      expect(requests, hasLength(2));
    });

    test('checkLinkSafety GETs encoded url and optional label', () async {
      final requests = <http.Request>[];
      final mock = MockClient((req) async {
        requests.add(req);
        return _json({
          'url': 'https://example.com/a b',
          'final_url': 'https://example.com/final',
          'host': 'example.com',
          'final_host': 'example.com',
          'scheme': 'https',
          'risk': 'caution',
          'reasons': [
            {
              'code': 'redirect',
              'severity': 'caution',
              'ko': '리다이렉션됩니다.',
              'en': 'Redirects.',
            },
          ],
          'redirect_count': 1,
          'http_status': 200,
          'content_type': 'text/html',
          'probe_status': 'ok',
        });
      });
      final api = HubApiClient(
        baseUrl: 'https://hub.example.com',
        token: 'token',
        httpClient: mock,
      );

      final result = await api.checkLinkSafety(
        'https://example.com/a b',
        label: 'example.com',
      );

      expect(result.finalUrl, 'https://example.com/final');
      expect(result.risk, 'caution');
      expect(result.reasons.single.code, 'redirect');
      final req = requests.single;
      expect(req.method, 'GET');
      expect(req.url.path, '/api/link-safety');
      expect(req.url.queryParameters['url'], 'https://example.com/a b');
      expect(req.url.queryParameters['label'], 'example.com');
    });
  });

  group('assessLinkSafetyLocally', () {
    test('classifies safe, caution, and danger cases', () {
      expect(assessLinkSafetyLocally('https://example.com/docs').risk, 'safe');
      expect(assessLinkSafetyLocally('http://example.com').risk, 'caution');
      expect(assessLinkSafetyLocally('https://1.2.3.4/a').risk, 'caution');
      expect(assessLinkSafetyLocally('https://bit.ly/abc').risk, 'caution');
      expect(
        assessLinkSafetyLocally('https://xn--80ak6aa92e.com').risk,
        'caution',
      );
      expect(assessLinkSafetyLocally('javascript:alert(1)').risk, 'danger');
      expect(assessLinkSafetyLocally('data:text/html,hi').risk, 'danger');
      expect(
        assessLinkSafetyLocally('https://user@example.com').risk,
        'danger',
      );
      expect(assessLinkSafetyLocally('https://127.0.0.1/admin').risk, 'danger');
      expect(assessLinkSafetyLocally('https://localhost:8080').risk, 'danger');
      expect(
        assessLinkSafetyLocally('https://example.com/app.apk').risk,
        'danger',
      );
      // Verify exact A1 reason-code parity and private/public host boundary cases
      expect(
        assessLinkSafetyLocally('javascript:alert(1)').reasons.map((r) => r.code),
        contains('unsafe_scheme'),
      );
      expect(
        assessLinkSafetyLocally('https://user@example.com').reasons.map((r) => r.code),
        contains('embedded_credentials'),
      );
      expect(
        assessLinkSafetyLocally('https://xn--80ak6aa92e.com').reasons.map((r) => r.code),
        contains('punycode_domain'),
      );
      expect(
        assessLinkSafetyLocally('https://1.2.3.4/a').reasons.map((r) => r.code),
        contains('raw_ip_host'),
      );
      expect(
        assessLinkSafetyLocally('https://example.com/run.jar').reasons.map((r) => r.code),
        contains('executable_download'),
      );
      expect(
        assessLinkSafetyLocally('https://metadata.google.internal/').risk,
        'danger',
      );
      expect(assessLinkSafetyLocally('https://printer.local/').risk, 'danger');
      expect(assessLinkSafetyLocally('https://100.64.1.2/').risk, 'danger');
      expect(assessLinkSafetyLocally('https://[fc00::1]/').risk, 'danger');
      expect(assessLinkSafetyLocally('https://[::ffff:127.0.0.1]/').risk, 'danger');
      // Public domains starting with fc/fd must NEVER be flagged as IPv6 private
      expect(assessLinkSafetyLocally('https://fcm.googleapis.com/fcm').risk, 'safe');
      expect(assessLinkSafetyLocally('https://fdic.gov/').risk, 'safe');
      expect(assessLinkSafetyLocally('https://fc2.com/').risk, 'safe');
    });

    test('detects masked label mismatch, ignores file/version labels, and deduplicates live merge by code', () {
      final mismatch = assessLinkSafetyLocally(
        'https://evil.example.net/login',
        linkLabel: 'https://example.com/login',
      );
      expect(mismatch.risk, 'danger');
      expect(mismatch.reasons.map((r) => r.code), contains('label_mismatch'));

      final match = assessLinkSafetyLocally(
        'https://accounts.example.com/login',
        linkLabel: 'example.com',
      );
      expect(
        match.reasons.map((r) => r.code),
        isNot(contains('label_mismatch')),
      );

      final benignReadme = assessLinkSafetyLocally(
        'https://github.com/insightflo/peers-bridge',
        linkLabel: 'README.md',
      );
      expect(benignReadme.risk, 'safe');

      final benignVersion = assessLinkSafetyLocally(
        'https://github.com/insightflo/peers-bridge/releases',
        linkLabel: 'v0.9.5 release notes',
      );
      expect(benignVersion.risk, 'safe');

      final local = assessLinkSafetyLocally('http://bit.ly/demo');
      final live = LinkSafetyResult(
        url: 'http://bit.ly/demo',
        finalUrl: 'https://dest.example.com/page',
        host: 'bit.ly',
        finalHost: 'dest.example.com',
        scheme: 'http',
        risk: 'caution',
        reasons: const [
          LinkSafetyReason(
            code: 'url_shortener',
            severity: 'caution',
            ko: '서버 단축 URL 감지',
            en: 'Server shortener detected',
          ),
          LinkSafetyReason(
            code: 'insecure_http',
            severity: 'caution',
            ko: '서버 HTTP 감지',
            en: 'Server HTTP detected',
          ),
        ],
        redirectCount: 1,
        probeStatus: 'ok',
      );
      final merged = mergeLinkSafetyResults(local, live);
      expect(merged.reasons.where((r) => r.code == 'url_shortener'), hasLength(1));
      expect(merged.reasons.where((r) => r.code == 'insecure_http'), hasLength(1));
      expect(merged.reasons.first.ko, '서버 단축 URL 감지');
    });
  });

  group('Demo approvals', () {
    test(
      'decision updates snapshot without adding messages after scout welcome',
      () async {
        final demo = DemoHubApiClient(replyDelay: Duration.zero);
        addTearDown(demo.close);
        final before = await demo.fetchRoomMessages('direct:scout');
        final beforeLast = before.messages.last.id;

        final pending = await demo.fetchApprovals(status: 'pending');
        expect(pending, isNotEmpty);
        final updated = await demo.decideApproval(
          pending.first.id,
          decision: 'approve',
        );
        expect(updated.status, 'approved');

        final snap = await demo.fetchSnapshot();
        expect(snap.approvals.any((a) => a.id == updated.id), isTrue);
        expect(snap.pendingApprovalsCount, 0);
        final after = await demo.fetchRoomMessages('direct:scout');
        expect(after.messages.last.id, beforeLast);
      },
    );
  });

  group('approval widgets', () {
    testWidgets(
      'ChatsTab shows pending approval banner and opens requester room',
      (tester) async {
        final controller = await _demoController();
        await tester.pumpWidget(
          MaterialApp(
            theme: buildDarkTheme(),
            home: Scaffold(body: ChatsTab(controller: controller)),
          ),
        );
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('chats-pending-approvals-banner')),
          findsOneWidget,
        );
        await tester.tap(
          find.byKey(const ValueKey('chats-pending-approvals-banner')),
        );
        await tester.pumpAndSettle();
        expect(find.byType(ChatRoomScreen), findsOneWidget);
        expect(find.byKey(const ValueKey('approval-card-1')), findsOneWidget);
      },
    );

    testWidgets('approve resolves card and removes action buttons', (
      tester,
    ) async {
      final controller = await _demoController();
      await _pumpRoom(tester, controller);

      expect(find.byKey(const ValueKey('approval-card-1')), findsOneWidget);
      expect(find.byKey(const ValueKey('approval-approve-1')), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('approval-approve-1')));
      await tester.pumpAndSettle();

      expect(controller.approvals.single.status, 'approved');
      expect(find.text('승인됨'), findsWidgets);
      expect(find.byKey(const ValueKey('approval-approve-1')), findsNothing);
      expect(find.byKey(const ValueKey('approval-reject-1')), findsNothing);
      expect(find.byKey(const ValueKey('approval-revise-1')), findsNothing);
    });

    testWidgets('reject resolves approval', (tester) async {
      final controller = await _demoController();
      await _pumpRoom(tester, controller);
      await tester.tap(find.byKey(const ValueKey('approval-reject-1')));
      await tester.pumpAndSettle();
      expect(controller.approvals.single.status, 'rejected');
      expect(find.text('거절됨'), findsWidgets);
    });

    testWidgets('revise opens note dialog and sends revision request', (
      tester,
    ) async {
      final controller = await _demoController();
      await _pumpRoom(tester, controller);
      await tester.tap(find.byKey(const ValueKey('approval-revise-1')));
      await tester.pumpAndSettle();

      expect(
        find.byKey(const ValueKey('approval-revise-note-1')),
        findsOneWidget,
      );
      await tester.enterText(
        find.byKey(const ValueKey('approval-revise-note-1')),
        'add rollback notes',
      );
      await tester.tap(find.byKey(const ValueKey('approval-revise-submit-1')));
      await tester.pumpAndSettle();

      expect(controller.approvals.single.status, 'revised');
      expect(controller.approvals.single.decisionNote, 'add rollback notes');
      expect(find.textContaining('add rollback notes'), findsWidgets);
    });

    testWidgets('buttons disable while a decision submission is in progress', (
      tester,
    ) async {
      final demo = _BlockingDecisionDemoClient();
      final controller = await _demoController(demo: demo);
      await _pumpRoom(tester, controller);

      await tester.tap(find.byKey(const ValueKey('approval-approve-1')));
      await tester.pump();
      final approve = tester.widget<FilledButton>(
        find.byKey(const ValueKey('approval-approve-1')),
      );
      final reject = tester.widget<OutlinedButton>(
        find.byKey(const ValueKey('approval-reject-1')),
      );
      final revise = tester.widget<OutlinedButton>(
        find.byKey(const ValueKey('approval-revise-1')),
      );
      expect(approve.onPressed, isNull);
      expect(reject.onPressed, isNull);
      expect(revise.onPressed, isNull);

      demo.completer.complete(
        controller.approvals.single.copyWith(status: 'approved'),
      );
      await tester.pumpAndSettle();
    });
  });

  group('multi-choice approval cards', () {
    testWidgets(
      '3-choice card renders options, hides approve, and submits the pick',
      (tester) async {
        final demo = _CapturingDemoClient(includeChoiceApproval: true);
        final controller = await _demoController(demo: demo);
        await _pumpRoom(tester, controller, roomId: 'direct:builder');

        final choice = controller.approvals.firstWhere(
          (a) => a.title.contains('(삼지선다)'),
        );
        final id = choice.id;

        expect(find.byKey(ValueKey('approval-card-$id')), findsOneWidget);
        expect(
          find.text('Archil 제출용 YouTube 채널 선택 (삼지선다)'),
          findsOneWidget,
        );
        for (var i = 0; i < 3; i++) {
          expect(find.byKey(ValueKey('approval-option-$id-$i')), findsOneWidget);
        }
        // Multi-choice card replaces the classic Approve button...
        expect(find.byKey(ValueKey('approval-approve-$id')), findsNothing);
        // ...but keeps reject/revise reachable as quiet secondary actions.
        expect(find.byKey(ValueKey('approval-reject-$id')), findsOneWidget);
        expect(find.byKey(ValueKey('approval-revise-$id')), findsOneWidget);

        await tester.tap(find.byKey(ValueKey('approval-option-$id-0')));
        await tester.pumpAndSettle();

        expect(demo.decideCalls, hasLength(1));
        expect(demo.decideCalls.single['decision'], 'approved');
        expect(demo.decideCalls.single['selected_option'], '인플로(추천)');

        final resolved = controller.approvals.firstWhere((a) => a.id == id);
        expect(resolved.status, 'approved');
        expect(resolved.selectedOption, '인플로(추천)');
        // Resolved card shows the selected choice cleanly and does not
        // duplicate it as a note when decisionNote == selectedOption.
        expect(
          find.textContaining('선택: 인플로(추천)'),
          findsOneWidget,
        );
        expect(find.textContaining('메모: 인플로(추천)'), findsNothing);
        expect(find.byKey(ValueKey('approval-option-$id-0')), findsNothing);
      },
    );

    testWidgets(
      'classic approval (options: []) keeps the exact legacy buttons',
      (tester) async {
        final controller = await _demoController(
          demo: DemoHubApiClient(
            korean: true,
            replyDelay: Duration.zero,
            includeChoiceApproval: true,
          ),
        );
        await _pumpRoom(tester, controller);

        final classic = controller.approvals.firstWhere(
          (a) => a.isPending && a.options.isEmpty,
        );
        expect(classic.options, isEmpty);
        expect(
          find.byKey(ValueKey('approval-approve-${classic.id}')),
          findsOneWidget,
        );
        expect(
          find.byKey(ValueKey('approval-reject-${classic.id}')),
          findsOneWidget,
        );
        expect(
          find.byKey(ValueKey('approval-revise-${classic.id}')),
          findsOneWidget,
        );
        // No option buttons leak onto the classic card.
        expect(
          find.byKey(ValueKey('approval-option-${classic.id}-0')),
          findsNothing,
        );
      },
    );

    testWidgets('cancelled approval renders Cancelled chip and no actions', (
      tester,
    ) async {
      final controller = await _demoController(
        demo: DemoHubApiClient(
          korean: true,
          replyDelay: Duration.zero,
          includeChoiceApproval: true,
        ),
      );
      await _pumpRoom(tester, controller, roomId: 'direct:reviewer');

      final cancelled = controller.approvals.firstWhere((a) => a.isCancelled);
      expect(find.text('취소됨'), findsOneWidget);
      expect(
        find.byKey(ValueKey('approval-approve-${cancelled.id}')),
        findsNothing,
      );
      expect(
        find.byKey(ValueKey('approval-reject-${cancelled.id}')),
        findsNothing,
      );
      expect(
        find.byKey(ValueKey('approval-revise-${cancelled.id}')),
        findsNothing,
      );
      // Decided (non-pending) cards still surface their memo.
      expect(
        find.text('메모: 제출 마감 후 자동 취소됨'),
        findsOneWidget,
      );
    });

    testWidgets(
      'zero overflow at 360x640 @ 1.3x in light & dark; buttons >= 48dp',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(() {
          tester.view.resetPhysicalSize();
          tester.view.resetDevicePixelRatio();
        });

        final overflowErrors = <FlutterErrorDetails>[];
        final oldOnError = FlutterError.onError;
        FlutterError.onError = (details) {
          if (details.exceptionAsString().contains('overflowed')) {
            overflowErrors.add(details);
          }
          oldOnError?.call(details);
        };
        addTearDown(() => FlutterError.onError = oldOnError);

        final controller = await _demoController(
          demo: DemoHubApiClient(
            korean: true,
            replyDelay: Duration.zero,
            includeChoiceApproval: true,
          ),
        );
        final choice = controller.approvals.firstWhere(
          (a) => a.title.contains('(삼지선다)'),
        );
        final id = choice.id;

        for (final mode in [ThemeMode.light, ThemeMode.dark]) {
          await tester.pumpWidget(
            MaterialApp(
              theme: buildLightTheme(),
              darkTheme: buildDarkTheme(),
              themeMode: mode,
              home: MediaQuery(
                data: const MediaQueryData(
                  size: Size(360, 640),
                  textScaler: TextScaler.linear(1.3),
                ),
                child: ChatRoomScreen(
                  controller: controller,
                  roomId: 'direct:builder',
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();
          expect(tester.takeException(), isNull);

          for (var i = 0; i < 3; i++) {
            expect(
              tester.getSize(find.byKey(ValueKey('approval-option-$id-$i'))).height,
              greaterThanOrEqualTo(48.0),
            );
          }
          expect(
            tester.getSize(find.byKey(ValueKey('approval-reject-$id'))).height,
            greaterThanOrEqualTo(48.0),
          );
          expect(
            tester.getSize(find.byKey(ValueKey('approval-revise-$id'))).height,
            greaterThanOrEqualTo(48.0),
          );
        }
        expect(overflowErrors, isEmpty);
      },
    );
  });

  group('chat link safety widgets', () {
    testWidgets(
      'markdown and bare links open safety sheet instead of launching',
      (tester) async {
        final controller = await _demoController();
        await controller.sendRoomMessage(
          roomId: 'direct:scout',
          text: 'markdown [example.com](https://evil-example.net/login)',
        );
        await controller.sendRoomMessage(
          roomId: 'direct:scout',
          text: 'bare https://safe-example.com/path',
        );
        final launches = <Uri>[];
        await _pumpRoom(
          tester,
          controller,
          attachmentLauncher: (uri) async {
            launches.add(uri);
            return true;
          },
        );

        final markdownText = find.textContaining(
          'example.com',
          findRichText: true,
        );
        expect(markdownText, findsWidgets);
        await tester.tap(markdownText.first);
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('link-safety-sheet')), findsOneWidget);
        expect(find.byKey(const ValueKey('link-safety-badge')), findsOneWidget);
        expect(find.text('위험'), findsWidgets);
        expect(launches, isEmpty);

        await tester.tap(find.text('취소').last);
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('link-safety-sheet')), findsNothing);

        final bareText = find.textContaining(
          'https://safe-example.com/path',
          findRichText: true,
        );
        expect(bareText, findsWidgets);
        await tester.tap(bareText.first);
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('link-safety-sheet')), findsOneWidget);
        expect(find.text('안전'), findsWidgets);
        expect(launches, isEmpty);

        await tester.tap(find.byKey(const ValueKey('link-safety-open-btn')));
        await tester.pumpAndSettle();
        expect(launches.single.toString(), 'https://safe-example.com/path');
      },
    );

    testWidgets('sheet never offers opening for javascript or data URLs', (
      tester,
    ) async {
      final controller = await _demoController();
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Builder(
            builder: (context) => Scaffold(
              body: Center(
                child: FilledButton(
                  onPressed: () => showLinkSafetySheet(
                    context,
                    controller,
                    url: 'javascript:alert(1)',
                  ),
                  child: const Text('open'),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('link-safety-sheet')), findsOneWidget);
      final open = tester.widget<FilledButton>(
        find.byKey(const ValueKey('link-safety-open-btn')),
      );
      expect(open.onPressed, isNull);
    });
  });

  group('telephony companion guide', () {
    Future<void> pumpTelephony(
      WidgetTester tester, {
      required bool korean,
    }) async {
      final controller = await _demoController(korean: korean);
      await tester.pumpWidget(
        MaterialApp(
          theme: buildDarkTheme(),
          home: Builder(
            builder: (context) => Scaffold(
              body: Center(
                child: FilledButton(
                  onPressed: () =>
                      showTelephonySettingsSheet(context, controller),
                  child: const Text('telephony'),
                ),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('telephony'));
      await tester.pumpAndSettle();
    }

    testWidgets('renders Korean companion-app guidance', (tester) async {
      await pumpTelephony(tester, korean: true);
      expect(
        find.byKey(const ValueKey('telephony-companion-guide')),
        findsOneWidget,
      );
      expect(find.textContaining('android-call-agent'), findsWidgets);
      expect(find.textContaining('별도 보조 앱'), findsWidgets);
      expect(find.textContaining('Webhook URL과 연결 키'), findsWidgets);
    });

    testWidgets('renders English companion-app guidance', (tester) async {
      await pumpTelephony(tester, korean: false);
      expect(
        find.byKey(const ValueKey('telephony-companion-guide')),
        findsOneWidget,
      );
      expect(find.textContaining('android-call-agent'), findsWidgets);
      expect(find.textContaining('separate companion app'), findsWidgets);
      expect(
        find.textContaining('Webhook URL and connection key'),
        findsWidgets,
      );
    });
  });

  group('Issue #249 pending approval direct focus', () {
    HumanApproval unreachableApproval() => const HumanApproval(
      id: 77,
      requesterId: 'scout',
      requesterAlias: 'Scout',
      targetHumanId: 'me',
      sourceRoomId: 'direct:scout',
      sourceMessageId: 1,
      title: 'Approve unreachable rollout',
      summary: 'Pending card without a relay message in the room.',
      createdAt: '2026-01-02T03:04:05Z',
    );

    testWidgets(
      'opening with initialApprovalId surfaces focused sheet and room bar',
      (tester) async {
        final controller = await _fixedApprovalsController([
          unreachableApproval(),
        ]);
        await tester.pumpWidget(
          MaterialApp(
            theme: buildDarkTheme(),
            home: ChatRoomScreen(
              controller: controller,
              roomId: 'direct:scout',
              initialApprovalId: 77,
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('focused-approval-sheet-77')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('room-pending-approvals-bar')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('chat-appbar-pending-approvals-badge')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('approval-approve-77')),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      'chat-appbar-pending-approvals-badge tap opens focused sheet when unreachable',
      (tester) async {
        final controller = await _fixedApprovalsController([
          unreachableApproval(),
        ]);
        await tester.pumpWidget(
          MaterialApp(
            theme: buildDarkTheme(),
            home: ChatRoomScreen(
              controller: controller,
              roomId: 'direct:scout',
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('focused-approval-sheet-77')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('room-pending-approvals-bar')),
          findsNothing,
        );
        final badge = find.byKey(
          const ValueKey('chat-appbar-pending-approvals-badge'),
        );
        expect(badge, findsOneWidget);
        await tester.tap(badge);
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('focused-approval-sheet-77')),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      'chat-appbar-pending-approvals-badge has zero overflow at 360x640 @ 1.3x light & dark',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(() {
          tester.view.resetPhysicalSize();
          tester.view.resetDevicePixelRatio();
        });
        final overflowErrors = <FlutterErrorDetails>[];
        final oldOnError = FlutterError.onError;
        FlutterError.onError = (details) {
          if (details.exceptionAsString().contains('overflowed')) {
            overflowErrors.add(details);
          }
          oldOnError?.call(details);
        };
        addTearDown(() => FlutterError.onError = oldOnError);

        final controller = await _fixedApprovalsController([
          unreachableApproval(),
        ]);
        for (final mode in [ThemeMode.light, ThemeMode.dark]) {
          await tester.pumpWidget(
            MaterialApp(
              theme: buildLightTheme(),
              darkTheme: buildDarkTheme(),
              themeMode: mode,
              home: MediaQuery(
                data: const MediaQueryData(
                  size: Size(360, 640),
                  textScaler: TextScaler.linear(1.3),
                ),
                child: ChatRoomScreen(
                  controller: controller,
                  roomId: 'direct:scout',
                ),
              ),
            ),
          );
          await tester.pumpAndSettle();
          expect(tester.takeException(), isNull);
          expect(
            find.byKey(const ValueKey('room-pending-approvals-bar')),
            findsNothing,
          );
          final badge = find.byKey(
            const ValueKey('chat-appbar-pending-approvals-badge'),
          );
          expect(badge, findsOneWidget);
          final size = tester.getSize(badge);
          expect(size.width, lessThanOrEqualTo(60));
          expect(size.height, greaterThanOrEqualTo(22));
        }
        expect(overflowErrors, isEmpty);
      },
    );
  });
}
