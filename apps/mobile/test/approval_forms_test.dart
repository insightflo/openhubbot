import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';
import 'package:peers_bridge_mobile/widgets/approval_form_widget.dart';

class _FormCall {
  _FormCall(
    this.decision, {
    this.note,
    this.selectedOption,
    this.selectedOptions,
    this.otherText,
    this.answers,
  });

  final String decision;
  final String? note;
  final String? selectedOption;
  final List<String>? selectedOptions;
  final String? otherText;
  final Map<String, dynamic>? answers;
}

Future<List<_FormCall>> _pumpForm(
  WidgetTester tester,
  HumanApproval approval, {
  ApprovalFormDraft? draft,
  ThemeData? theme,
  AppStrings strings = const AppStrings.ko(),
  double textScale = 1.0,
  Size size = const Size(390, 844),
}) async {
  final calls = <_FormCall>[];
  await tester.pumpWidget(
    MaterialApp(
      theme: theme ?? buildDarkTheme(),
      home: MediaQuery(
        data: MediaQueryData(
          size: size,
          textScaler: TextScaler.linear(textScale),
        ),
        child: Scaffold(
          body: SingleChildScrollView(
            padding: const EdgeInsets.all(10),
            child: ApprovalFormWidget(
              approval: approval,
              draft: draft ?? ApprovalFormDraft(),
              strings: strings,
              onDecide:
                  ({
                    required String decision,
                    String? note,
                    String? selectedOption,
                    List<String>? selectedOptions,
                    String? otherText,
                    Map<String, dynamic>? answers,
                  }) async {
                    calls.add(
                      _FormCall(
                        decision,
                        note: note,
                        selectedOption: selectedOption,
                        selectedOptions: selectedOptions,
                        otherText: otherText,
                        answers: answers,
                      ),
                    );
                  },
              onRevise: () => calls.add(_FormCall('revised')),
            ),
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
  return calls;
}

Map<String, dynamic> _approvalJson({
  required int id,
  String status = 'pending',
  List<String> options = const [],
  bool multiSelect = false,
  bool allowOther = false,
  List<Map<String, dynamic>> fields = const [],
  Map<String, dynamic>? answers,
  String title = 'Approval request',
  String? selectedOption,
}) => <String, dynamic>{
  'id': id,
  'requester_id': 'scout',
  'requester_alias': 'Scout',
  'target_human_id': 'me',
  'source_room_id': 'direct:scout',
  'source_room_label': 'Scout',
  'title': title,
  'summary': 'Review the submitted details.',
  'status': status,
  'options': options,
  'multi_select': multiSelect,
  'allow_other': allowOther,
  'fields': fields,
  'answers': answers,
  'selected_option': selectedOption,
  'created_at': '2026-01-02T03:04:05Z',
};

class _ApprovalFixture {
  _ApprovalFixture({required this.approvals});

  final List<Map<String, dynamic>> approvals;
  final List<Map<String, dynamic>> decisionBodies = <Map<String, dynamic>>[];

  Future<HubController> createController() async {
    SharedPreferences.setMockInitialValues({});
    final mock = MockClient((req) async {
      final path = req.url.path;
      if (path.endsWith('/api/snapshot')) {
        final pending = approvals
            .where((a) => (a['status'] ?? 'pending') == 'pending')
            .length;
        return http.Response(
          jsonEncode({
            'peers': [
              {'id': 'me', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
              {
                'id': 'scout',
                'alias': 'Scout',
                'role': 'openbot',
                'status': 'online',
              },
            ],
            'rooms': <Map<String, dynamic>>[],
            'recent_messages': <Map<String, dynamic>>[],
            'tasks': <Map<String, dynamic>>[],
            'task_counts': <String, int>{},
            'approvals': approvals,
            'pending_approvals_count': pending,
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      if (path.endsWith('/api/approvals')) {
        return http.Response(
          jsonEncode({'approvals': approvals}),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      if (path.endsWith('/api/inbox')) {
        return http.Response(
          jsonEncode({
            'ok': true,
            'generated_at': '2026-01-02T03:04:05Z',
            'counts': {
              'decide': 0,
              'unblock': 0,
              'respond': 0,
              'activity': 0,
              'total_action': 0,
            },
            'decide': <Map<String, dynamic>>[],
            'unblock': <Map<String, dynamic>>[],
            'respond': <Map<String, dynamic>>[],
            'activity': <Map<String, dynamic>>[],
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      final decideMatch = RegExp(
        r'/api/approvals/(\d+)/decide$',
      ).firstMatch(path);
      if (req.method == 'POST' && decideMatch != null) {
        final id = int.parse(decideMatch.group(1)!);
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        decisionBodies.add({'id': id, ...body});
        final item = approvals.firstWhere((a) => a['id'] == id);
        final decision = (body['decision'] ?? '').toString();
        item['status'] = decision == 'approved'
            ? 'approved'
            : decision == 'rejected'
            ? 'rejected'
            : 'revised';
        if (body['selected_options'] != null) {
          item['selected_option'] =
              (body['selected_options'] as List).join(', ');
        } else if (body['other_text'] != null) {
          item['selected_option'] = body['other_text'];
        } else if (body['selected_option'] != null) {
          item['selected_option'] = body['selected_option'];
        }
        if (body['answers'] != null) item['answers'] = body['answers'];
        return http.Response(
          jsonEncode({'approval': item}),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      if (path.endsWith('/api/messages')) {
        return http.Response(
          jsonEncode({
            'messages': <Map<String, dynamic>>[],
            'has_more': false,
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      return http.Response(
        '{}',
        200,
        headers: {'content-type': 'application/json'},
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
      name: 'Approval Forms Hub',
    );
    return controller;
  }
}

List<Map<String, dynamic>> _allFieldTypesJson() => <Map<String, dynamic>>[
  {
    'id': 'f_single',
    'label': '단일 선택',
    'type': 'single_select',
    'required': true,
    'options': ['하나', '둘'],
  },
  {
    'id': 'f_multi',
    'label': '복수 선택',
    'type': 'multi_select',
    'required': true,
    'options': ['x', 'y'],
    'allow_other': true,
  },
  {
    'id': 'f_text',
    'label': '한 줄 텍스트',
    'type': 'text',
    'required': true,
    'placeholder': '내용을 입력하세요',
  },
  {
    'id': 'f_area',
    'label': '여러 줄 텍스트',
    'type': 'textarea',
    'required': true,
    'description': '설명을 함께 적어 주세요.',
  },
  {
    'id': 'f_num',
    'label': '숫자',
    'type': 'number',
    'required': true,
    'min': 0,
    'max': 10,
  },
  {
    'id': 'f_toggle',
    'label': '토글',
    'type': 'toggle',
    'required': true,
  },
  {
    'id': 'f_date',
    'label': '날짜',
    'type': 'date',
    'required': true,
  },
  {
    'id': 'f_time',
    'label': '시간',
    'type': 'time',
    'required': true,
  },
];

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Approval models & API contracts', () {
    test('parses ApprovalField, ApprovalFormDraft, and interactive HumanApproval', () {
      final approval = HumanApproval.fromJson({
        ..._approvalJson(
          id: 7,
          multiSelect: true,
          allowOther: true,
          options: ['A', 'B'],
          fields: [
            {
              'id': 'qty',
              'label': 'Quantity',
              'type': 'number',
              'required': true,
              'placeholder': '0',
              'description': 'Between 0 and 10',
              'min': 0,
              'max': 10,
              'default_value': 0,
            },
            {
              'id': 'choice',
              'label': 'Choice',
              'type': 'single_select',
              'options': ['x', 'y'],
              'allow_other': true,
            },
          ],
          answers: {'qty': 0},
        ),
      });

      expect(approval.multiSelect, isTrue);
      expect(approval.allowOther, isTrue);
      expect(approval.requiresInput, isTrue);
      expect(approval.answers, {'qty': 0});
      expect(approval.fields, hasLength(2));
      expect(approval.fields.first.id, 'qty');
      expect(approval.fields.first.required, isTrue);
      expect(approval.fields.first.placeholder, '0');
      expect(approval.fields.first.description, 'Between 0 and 10');
      expect(approval.fields.first.min, 0);
      expect(approval.fields.first.max, 10);
      expect(approval.fields.first.defaultValue, 0);
      expect(approval.fields.last.allowOther, isTrue);
      expect(approval.fields.last.options, ['x', 'y']);
      expect(approval.toJson()['multi_select'], isTrue);

      final legacy = HumanApproval.fromJson(_approvalJson(id: 8));
      expect(legacy.multiSelect, isFalse);
      expect(legacy.allowOther, isFalse);
      expect(legacy.fields, isEmpty);
      expect(legacy.requiresInput, isFalse);

      final draft = ApprovalFormDraft();
      expect(draft.selectedOption, isNull);
      expect(draft.selectedOptions, isEmpty);
      expect(draft.otherEnabled, isFalse);
      expect(draft.otherText, isEmpty);
      expect(draft.answers, isEmpty);
      expect(draft.fieldOtherEnabled, isEmpty);
      expect(draft.fieldOtherText, isEmpty);
    });

    test('HubApiClient decideApproval POSTs extended interactive payload', () async {
      final requests = <http.Request>[];
      final mock = MockClient((req) async {
        requests.add(req);
        return http.Response(
          jsonEncode({
            'approval': _approvalJson(
              id: 43,
              status: 'approved',
              answers: {'n': 0, 'toggle': false},
            ),
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      });
      final api = HubApiClient(
        baseUrl: 'https://hub.example.com',
        token: 'token',
        httpClient: mock,
      );

      final approval = await api.decideApproval(
        43,
        decision: 'approved',
        note: 'looks good',
        decidedBy: 'me',
        selectedOption: 'Option A',
        selectedOptions: ['Option A', '  ', 'Option B'],
        otherText: '  extra detail  ',
        answers: {'n': 0, 'b': false, 'tags': ['x']},
      );

      expect(approval.status, 'approved');
      final body = jsonDecode(requests.single.body) as Map<String, dynamic>;
      expect(body, {
        'decision': 'approved',
        'note': 'looks good',
        'decided_by': 'me',
        'selected_option': 'Option A',
        'selected_options': ['Option A', 'Option B'],
        'other_text': 'extra detail',
        'answers': {'n': 0, 'b': false, 'tags': ['x']},
      });

      await api.decideApproval(
        43,
        decision: 'approved',
        selectedOptions: ['   ', ''],
        otherText: '   ',
      );
      expect(jsonDecode(requests[1].body), {'decision': 'approved'});
      expect(requests[0].url.path, '/api/approvals/43/decide');
    });

    test('DemoHubClient decideApproval supports selectedOptions, otherText, and answers', () async {
      final demo = DemoHubApiClient(
        korean: true,
        replyDelay: Duration.zero,
        includeChoiceApproval: true,
      );
      final approvals = await demo.fetchApprovals();
      final choice = approvals.firstWhere((a) => a.options.isNotEmpty);
      final updatedChoice = await demo.decideApproval(
        choice.id,
        decision: 'approved',
        selectedOptions: [choice.options.first, choice.options.last],
        otherText: 'extra note',
      );
      expect(updatedChoice.status, 'approved');
      expect(
        updatedChoice.selectedOption,
        '${choice.options.first}, ${choice.options.last}',
      );

      final basicApprovals = await demo.fetchApprovals();
      final basic = basicApprovals.firstWhere(
        (a) => a.options.isEmpty && a.id != choice.id,
      );
      final updatedBasic = await demo.decideApproval(
        basic.id,
        decision: 'approved',
        answers: {'count': 0, 'agree': false},
      );
      expect(updatedBasic.answers, {'count': 0, 'agree': false});
    });
  });

  group('ApprovalFormWidget Mode B options', () {
    testWidgets('multi-select sends selectedOptions and other_text, gated until valid', (tester) async {
      const approval = HumanApproval(
        id: 501,
        requesterId: 'scout',
        title: 'Select many',
        options: ['Alpha', 'Beta'],
        multiSelect: true,
        allowOther: true,
      );
      final draft = ApprovalFormDraft();
      final calls = await _pumpForm(tester, approval, draft: draft);

      FilledButton approveButton() => tester.widget<FilledButton>(
        find.byKey(const ValueKey('approval-form-501-approve')),
      );

      expect(approveButton().onPressed, isNull);
      expect(
        find.byKey(const ValueKey('approval-form-501-other-input')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('approval-form-501-chip-0')),
        findsOneWidget,
      );

      await tester.tap(find.byKey(const ValueKey('approval-form-501-other-chip')));
      await tester.pump();
      expect(approveButton().onPressed, isNull);
      expect(
        tester
            .widget<TextField>(
              find.byKey(const ValueKey('approval-form-501-other-input')),
            )
            .maxLength,
        400,
      );

      await tester.enterText(
        find.byKey(const ValueKey('approval-form-501-other-input')),
        '직접 입력한 내용',
      );
      await tester.pump();
      expect(approveButton().onPressed, isNotNull);

      await tester.tap(find.byKey(const ValueKey('approval-form-501-chip-0')));
      await tester.tap(find.byKey(const ValueKey('approval-form-501-chip-1')));
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('approval-form-501-approve')));
      await tester.pumpAndSettle();

      expect(calls, hasLength(1));
      expect(calls.single.decision, 'approved');
      expect(calls.single.selectedOptions, ['Alpha', 'Beta']);
      expect(calls.single.otherText, '직접 입력한 내용');
      expect(draft.selectedOptions, {'Alpha', 'Beta'});
      expect(draft.otherText, '직접 입력한 내용');
    });

    testWidgets('single-select allow_other keeps option and other text mutually exclusive', (tester) async {
      const approval = HumanApproval(
        id: 502,
        requesterId: 'scout',
        title: 'Pick one or write other',
        options: ['Option A', 'Option B'],
        allowOther: true,
      );
      final calls = await _pumpForm(tester, approval);

      await tester.tap(find.byKey(const ValueKey('approval-form-502-chip-0')));
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('approval-form-502-approve')));
      await tester.pumpAndSettle();
      expect(calls.last.selectedOption, 'Option A');
      expect(calls.last.otherText, isNull);

      await tester.tap(find.byKey(const ValueKey('approval-form-502-other-chip')));
      await tester.pump();
      await tester.enterText(
        find.byKey(const ValueKey('approval-form-502-other-input')),
        '기타 직접 입력',
      );
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('approval-form-502-approve')));
      await tester.pumpAndSettle();
      expect(calls.last.selectedOption, isNull);
      expect(calls.last.otherText, '기타 직접 입력');

      // Choosing a preset again disables the other field so both are never sent.
      await tester.tap(find.byKey(const ValueKey('approval-form-502-chip-1')));
      await tester.pump();
      expect(
        find.byKey(const ValueKey('approval-form-502-other-input')),
        findsNothing,
      );
      await tester.tap(find.byKey(const ValueKey('approval-form-502-approve')));
      await tester.pumpAndSettle();
      expect(calls.last.selectedOption, 'Option B');
      expect(calls.last.otherText, isNull);
    });
  });

  group('ApprovalFormWidget Mode C fields', () {
    testWidgets('blocks missing required answers, then submits all 8 field types (0/false valid)', (tester) async {
      tester.view.physicalSize = const Size(800, 1400);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });
      final approval = HumanApproval.fromJson(
        _approvalJson(id: 601, fields: _allFieldTypesJson()),
      );
      final calls = await _pumpForm(tester, approval);

      await tester.tap(find.byKey(const ValueKey('approval-form-601-approve')));
      await tester.pump();
      expect(calls, isEmpty);
      for (final fieldId in const [
        'f_single',
        'f_multi',
        'f_text',
        'f_area',
        'f_num',
        'f_date',
        'f_time',
      ]) {
        expect(
          find.byKey(ValueKey('approval-form-601-field-$fieldId-error')),
          findsOneWidget,
          reason: '$fieldId must report required validation',
        );
      }
      expect(
        find.byKey(const ValueKey('approval-form-601-field-f_toggle-error')),
        findsNothing,
      );

      await tester.tap(
        find.byKey(const ValueKey('approval-form-601-field-f_single-option-0')),
      );
      await tester.tap(
        find.byKey(const ValueKey('approval-form-601-field-f_multi-option-0')),
      );
      await tester.tap(
        find.byKey(const ValueKey('approval-form-601-field-f_multi-option-1')),
      );
      await tester.tap(
        find.byKey(const ValueKey('approval-form-601-field-f_multi-other-chip')),
      );
      await tester.pump();
      await tester.enterText(
        find.byKey(
          const ValueKey('approval-form-601-field-f_multi-other-input'),
        ),
        '추가',
      );
      await tester.enterText(
        find.byKey(const ValueKey('approval-form-601-field-f_text-input')),
        'hello',
      );
      await tester.enterText(
        find.byKey(const ValueKey('approval-form-601-field-f_area-input')),
        'line1\nline2',
      );
      await tester.enterText(
        find.byKey(const ValueKey('approval-form-601-field-f_num-input')),
        '0',
      );

      // Date picker: accept the default date then verify YYYY-MM-DD.
      await tester.tap(
        find.byKey(const ValueKey('approval-form-601-field-f_date-date-btn')),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();

      // Time picker: accept the default time then verify 24h HH:MM.
      await tester.tap(
        find.byKey(const ValueKey('approval-form-601-field-f_time-time-btn')),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const ValueKey('approval-form-601-approve')));
      await tester.pumpAndSettle();

      expect(calls, hasLength(1));
      expect(calls.single.decision, 'approved');
      final answers = calls.single.answers!;
      expect(answers['f_single'], '하나');
      expect(answers['f_multi'], ['x', 'y', '추가']);
      expect(answers['f_text'], 'hello');
      expect(answers['f_area'], 'line1\nline2');
      expect(answers.containsKey('f_num'), isTrue);
      expect(answers['f_num'], 0);
      expect(answers.containsKey('f_toggle'), isTrue);
      expect(answers['f_toggle'], false);
      expect(
        answers['f_date'],
        matches(RegExp(r'^\d{4}-\d{2}-\d{2}$')),
      );
      expect(answers['f_time'], matches(RegExp(r'^\d{2}:\d{2}$')));
      expect(answers, hasLength(8));
    });

    testWidgets('number field validates finite values and [min, max] with 0 valid', (tester) async {
      tester.view.physicalSize = const Size(800, 1200);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });
      final approval = HumanApproval.fromJson(
        _approvalJson(
          id: 602,
          fields: [
            {
              'id': 'num',
              'label': 'Number',
              'type': 'number',
              'required': true,
              'min': 0,
              'max': 10,
            },
          ],
        ),
      );
      final calls = await _pumpForm(tester, approval);

      await tester.enterText(
        find.byKey(const ValueKey('approval-form-602-field-num-input')),
        '-1',
      );
      await tester.tap(find.byKey(const ValueKey('approval-form-602-approve')));
      await tester.pump();
      expect(calls, isEmpty);
      expect(
        find.byKey(const ValueKey('approval-form-602-field-num-error')),
        findsOneWidget,
      );

      await tester.enterText(
        find.byKey(const ValueKey('approval-form-602-field-num-input')),
        'abc',
      );
      await tester.tap(find.byKey(const ValueKey('approval-form-602-approve')));
      await tester.pump();
      expect(calls, isEmpty);

      await tester.enterText(
        find.byKey(const ValueKey('approval-form-602-field-num-input')),
        '11',
      );
      await tester.tap(find.byKey(const ValueKey('approval-form-602-approve')));
      await tester.pump();
      expect(calls, isEmpty);

      await tester.enterText(
        find.byKey(const ValueKey('approval-form-602-field-num-input')),
        '0',
      );
      await tester.tap(find.byKey(const ValueKey('approval-form-602-approve')));
      await tester.pumpAndSettle();
      expect(calls, hasLength(1));
      expect(calls.single.answers, {'num': 0});
    });
  });

  group('ApprovalFormWidget draft survival & summary', () {
    testWidgets('HubController preserves draft typing and toggles across simulated SSE snapshot rebuilds', (tester) async {
      final fixture = _ApprovalFixture(
        approvals: [
          _approvalJson(
            id: 901,
            title: 'Draft approval v1',
            fields: [
              {
                'id': 'tags',
                'label': 'Tags',
                'type': 'multi_select',
                'required': false,
                'options': ['urgent', 'design'],
              },
              {
                'id': 'note',
                'label': 'Note',
                'type': 'text',
                'required': false,
              },
            ],
          ),
        ],
      );
      final controller = await fixture.createController();
      addTearDown(controller.dispose);

      Future<void> pumpHost() async {
        await tester.pumpWidget(
          MaterialApp(
            theme: buildDarkTheme(),
            home: Scaffold(
              body: AnimatedBuilder(
                animation: controller,
                builder: (context, _) {
                  final approval = controller.approvals.firstWhere(
                    (a) => a.id == 901,
                  );
                  return SingleChildScrollView(
                    padding: const EdgeInsets.all(10),
                    child: ApprovalFormWidget(
                      // Key changes when the refreshed snapshot changes the
                      // title, forcing a fresh widget tree from controller draft.
                      key: ValueKey('draft-form-${approval.title}'),
                      approval: approval,
                      draft: controller.draftForApproval(901),
                      strings: const AppStrings.ko(),
                      onDecide:
                          ({
                            required String decision,
                            String? note,
                            String? selectedOption,
                            List<String>? selectedOptions,
                            String? otherText,
                            Map<String, dynamic>? answers,
                          }) async {},
                    ),
                  );
                },
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
      }

      await pumpHost();
      await tester.tap(
        find.byKey(
          const ValueKey('approval-form-901-field-tags-option-0'),
        ),
      );
      await tester.enterText(
        find.byKey(const ValueKey('approval-form-901-field-note-input')),
        'keep me',
      );
      await tester.pump();

      // Simulate a live SSE/snapshot refresh replacing the approval object.
      fixture.approvals[0]['title'] = 'Draft approval v2 (SSE refresh)';
      await controller.refresh();
      await tester.pumpAndSettle();

      expect(
        controller.approvals.firstWhere((a) => a.id == 901).title,
        contains('SSE refresh'),
      );
      final draft = controller.draftForApproval(901);
      expect(draft.answers['tags'], ['urgent']);
      expect(draft.answers['note'], 'keep me');

      final chip = tester.widget<FilterChip>(
        find.byKey(
          const ValueKey('approval-form-901-field-tags-option-0'),
        ),
      );
      expect(chip.selected, isTrue);
      final textField = tester.widget<TextField>(
        find.byKey(const ValueKey('approval-form-901-field-note-input')),
      );
      expect(textField.controller?.text, 'keep me');
    });

    testWidgets('approved approval with answers renders a read-only summary card', (tester) async {
      final approval = HumanApproval.fromJson(
        _approvalJson(
          id: 902,
          status: 'approved',
          selectedOption: 'Option A',
          fields: [
            {
              'id': 'count',
              'label': 'Count',
              'type': 'number',
            },
            {
              'id': 'agree',
              'label': 'Agree',
              'type': 'toggle',
            },
            {
              'id': 'tags',
              'label': 'Tags',
              'type': 'multi_select',
            },
          ],
          answers: {
            'count': 0,
            'agree': false,
            'tags': ['alpha', 'beta'],
          },
        ),
      );
      await _pumpForm(tester, approval);

      expect(
        find.byKey(const ValueKey('approval-form-902-summary')),
        findsOneWidget,
      );
      expect(find.text('제출된 답변'), findsOneWidget);
      expect(find.text('Option A'), findsOneWidget);
      expect(find.text('Count'), findsOneWidget);
      expect(find.text('0'), findsOneWidget);
      expect(find.text('아니오'), findsOneWidget);
      expect(find.text('alpha, beta'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('approval-form-902-approve')),
        findsNothing,
      );
    });

    testWidgets(
      'approved Mode C summary keeps field labels for Mode B-reserved field ids',
      (tester) async {
        final approval = HumanApproval.fromJson(
          _approvalJson(
            id: 905,
            status: 'approved',
            fields: [
              {
                'id': 'selected_option',
                'label': '단일 선택 필드',
                'type': 'text',
              },
              {
                'id': 'selected_options',
                'label': '복수 선택 필드',
                'type': 'text',
              },
              {
                'id': 'other_text',
                'label': '기타 입력 필드',
                'type': 'text',
              },
            ],
            answers: {
              'selected_option': 'A',
              'selected_options': 'B',
              'other_text': 'C',
            },
          ),
        );
        await _pumpForm(tester, approval);

        expect(
          find.byKey(const ValueKey('approval-form-905-summary')),
          findsOneWidget,
        );
        expect(find.text('단일 선택 필드'), findsOneWidget);
        expect(find.text('복수 선택 필드'), findsOneWidget);
        expect(find.text('기타 입력 필드'), findsOneWidget);
        expect(find.text('A'), findsOneWidget);
        expect(find.text('B'), findsOneWidget);
        expect(find.text('C'), findsOneWidget);
        expect(find.text('선택 항목'), findsNothing);
        expect(find.text('직접 입력'), findsNothing);
      },
    );

    testWidgets(
      'approved multi-select other_text-only summary skips empty selected_options and duplicate header',
      (tester) async {
        final approval = HumanApproval.fromJson(
          _approvalJson(
            id: 903,
            status: 'approved',
            multiSelect: true,
            allowOther: true,
            options: ['alpha', 'beta'],
            selectedOption: '추가 메모',
            answers: {
              'selected_options': <String>[],
              'other_text': '추가 메모',
            },
          ),
        );
        await _pumpForm(tester, approval);

        expect(
          find.byKey(const ValueKey('approval-form-903-summary')),
          findsOneWidget,
        );
        expect(find.text('선택 항목'), findsNothing);
        expect(find.text('직접 입력'), findsOneWidget);
        expect(find.text('추가 메모'), findsOneWidget);
        expect(find.text('-'), findsNothing);
      },
    );

    testWidgets(
      'approved multi-select options plus other_text summary renders each row once',
      (tester) async {
        final approval = HumanApproval.fromJson(
          _approvalJson(
            id: 904,
            status: 'approved',
            multiSelect: true,
            allowOther: true,
            options: ['alpha', 'beta'],
            selectedOption: 'alpha',
            answers: {
              'selected_options': ['alpha', 'beta'],
              'other_text': '추가 메모',
            },
          ),
        );
        await _pumpForm(tester, approval);

        expect(
          find.byKey(const ValueKey('approval-form-904-summary')),
          findsOneWidget,
        );
        expect(find.text('선택 항목'), findsOneWidget);
        expect(find.text('alpha, beta'), findsOneWidget);
        expect(find.text('직접 입력'), findsOneWidget);
        expect(find.text('추가 메모'), findsOneWidget);
      },
    );
  });

  group('Batch approval quick-approve skip', () {
    testWidgets('batch sheet hides approve for requiresInput cards and opens full form', (tester) async {
      tester.view.physicalSize = const Size(800, 1400);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });
      final fixture = _ApprovalFixture(
        approvals: [
          _approvalJson(id: 201, title: 'Plain approval'),
          _approvalJson(
            id: 202,
            title: 'Needs input approval',
            options: ['A', 'B'],
            multiSelect: true,
          ),
        ],
      );
      final controller = await fixture.createController();
      addTearDown(controller.dispose);

      await tester.pumpWidget(
        MaterialApp(
          theme: buildLightTheme(),
          home: AnimatedBuilder(
            animation: controller,
            builder: (_, _) => ChatsTab(controller: controller),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(
        find.byKey(const ValueKey('chats-pending-approvals-banner')),
      );
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('batch-approval-card-201')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('batch-approval-card-202')),
        findsOneWidget,
      );

      // Plain card keeps quick approve; requiresInput card replaces it with Open.
      expect(
        find.byKey(const ValueKey('batch-approval-approve-201')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('batch-approval-approve-202')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('batch-approval-open-202')),
        findsOneWidget,
      );

      await tester.tap(
        find.byKey(const ValueKey('batch-approval-open-202')),
      );
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('batch-approval-form-202')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('approval-form-202-chip-0')),
        findsOneWidget,
      );

      await tester.tap(find.byKey(const ValueKey('approval-form-202-chip-0')));
      await tester.pump();
      await tester.tap(find.byKey(const ValueKey('approval-form-202-approve')));
      await tester.pumpAndSettle();

      expect(fixture.decisionBodies, hasLength(1));
      expect(fixture.decisionBodies.single['id'], 202);
      expect(fixture.decisionBodies.single['decision'], 'approved');
      expect(fixture.decisionBodies.single['selected_options'], ['A']);
    });
  });

  group('360x640 @ 1.3x layout gate', () {
    testWidgets('Mode B and Mode C render with zero overflow in light & dark themes', (tester) async {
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

      final modeB = HumanApproval.fromJson(
        _approvalJson(
          id: 701,
          title: 'Long option approval',
          options: [
            '인플로(추천) — 국내외 기술 아티클을 매월 정리하는 아주 긴 선택지 레이블입니다',
            '두 번째 선택지도 꽤 길어서 360px 화면에서 줄바꿈되어야 합니다',
          ],
          multiSelect: true,
          allowOther: true,
        ),
      );
      final modeC = HumanApproval.fromJson(
        _approvalJson(
          id: 702,
          title: 'Long field approval',
          fields: [
            ..._allFieldTypesJson(),
            {
              'id': 'f_long',
              'label': '아주 긴 라벨을 가진 입력 필드 — 360px 1.3x 텍스트 스케일에서도 줄바꿈되어야 합니다',
              'type': 'text',
              'required': false,
              'description':
                  '이 설명은 좁은 화면에서 여러 줄로 자연스럽게 줄바꿈되어야 하며 어떤 RenderFlex overflow도 만들면 안 됩니다.',
              'placeholder': '아주 긴 플레이스홀더 텍스트도 잘라서 표시됩니다',
            },
          ],
        ),
      );

      for (final themeMode in [ThemeMode.light, ThemeMode.dark]) {
        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            darkTheme: buildDarkTheme(),
            themeMode: themeMode,
            home: MediaQuery(
              data: const MediaQueryData(
                size: Size(360, 640),
                textScaler: TextScaler.linear(1.3),
              ),
              child: Scaffold(
                body: ListView(
                  padding: const EdgeInsets.all(10),
                  children: [
                    ApprovalFormWidget(
                      key: const ValueKey('overflow-mode-b'),
                      approval: modeB,
                      draft: ApprovalFormDraft(otherEnabled: true),
                      strings: const AppStrings.ko(),
                      onDecide:
                          ({
                            required String decision,
                            String? note,
                            String? selectedOption,
                            List<String>? selectedOptions,
                            String? otherText,
                            Map<String, dynamic>? answers,
                          }) async {},
                    ),
                    const SizedBox(height: 12),
                    ApprovalFormWidget(
                      key: const ValueKey('overflow-mode-c'),
                      approval: modeC,
                      draft: ApprovalFormDraft(),
                      strings: const AppStrings.ko(),
                      onDecide:
                          ({
                            required String decision,
                            String? note,
                            String? selectedOption,
                            List<String>? selectedOptions,
                            String? otherText,
                            Map<String, dynamic>? answers,
                          }) async {},
                    ),
                  ],
                ),
              ),
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
      }
      expect(overflowErrors, isEmpty);
    });
  });
}
