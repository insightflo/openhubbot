import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

/// Muse-style Bot Inspector + message trace bar coverage (Track 4).
///
/// Fake hub shape: one human operator (`me1`), a second human (`me2`) and one
/// online bot (`muse`). The direct room `direct:muse` carries three messages
/// — own human, foreign-human-with-trace (must NOT render the strip) and the
/// bot reply with a full trace payload (must render it). The hub also serves
/// `GET /api/peers/muse/inspector` with a scheduled/today/yesterday/approvals/
/// ledger snapshot; setting [inspectorStatus] to 404 simulates an older hub
/// so the fail-soft cached path is exercised too.
class _InspectorTraceFakeHub {
  _InspectorTraceFakeHub({
    this.inspectorStatus = 200,
    this.legacyLedger = false,
  });

  /// HTTP status the fake answers for `/api/peers/muse/inspector`.
  /// 404 simulates an older hub without the inspector endpoint.
  final int inspectorStatus;

  /// When true, `shared_states` use the legacy demo schema (`key`, `value`,
  /// `room_id`, `updated_by`, `updated_at`). Defaults to the live broker
  /// schema (`topic_key`, `topic`, `status`, `summary`, `next_action`,
  /// `needs_ceo_decision`, `bot_alias`, `schedule_id`, `task_id`,
  /// `created_at`, `updated_at`) so both ledger formats stay covered.
  final bool legacyLedger;

  final List<StreamController<List<int>>> _sse = [];
  final List<String> inspectorRequestPaths = [];

  /// Trace payload shared by the traced bot message and the inspector work
  /// item: 4 steps, 5 spans totalling exactly 9000ms (9s / 9.0s labels are
  /// binary-exact so duration assertions never hit float rounding).
  static Map<String, dynamic> get tracePayload => <String, dynamic>{
    'duration_ms': 9000,
    'cost': 0.0427,
    'tokens': 12840,
    'cached_tokens': 5120,
    'llm_calls': 3,
    'tool_calls': 5,
    'errors': 0,
    'steps': <Map<String, dynamic>>[
      {'name': '계획 수립', 'status': 'done'},
      {'name': '자료 수집', 'status': 'done'},
      {'name': '릴리스 노트 작성', 'status': 'done'},
      {'name': '결과 정리', 'status': 'done'},
    ],
    'spans': <Map<String, dynamic>>[
      {
        'id': 's1',
        'kind': 'tool',
        'name': 'list_tasks',
        'start_ms': 0,
        'duration_ms': 600,
        'detail': '작업 범위와 선행 조건을 정리했습니다.',
      },
      {
        'id': 's2',
        'kind': 'tool',
        'label': '일정 확인',
        'start_ms': 600,
        'duration_ms': 2000,
        'detail': '대화 맥락과 파일 3건을 읽었습니다.',
      },
      {
        'id': 's3',
        'kind': 'llm',
        'start_ms': 2600,
        'duration_ms': 5000,
        'detail': '3회 호출 · 7.7k 입력 / 1.1k 출력 토큰',
      },
      {
        'id': 's4',
        'kind': 'tool',
        'title': '봇 메시지 전송',
        'start_ms': 7600,
        'duration_ms': 1000,
        'detail': '5건 실행 · 전부 성공',
      },
      {
        'id': 's5',
        'kind': 'wait',
        'summary': '결과 정리',
        'start_ms': 8600,
        'duration_ms': 400,
        'detail': '요약 메시지를 작성해 전송했습니다.',
      },
    ],
  };

  final List<Map<String, dynamic>> messages = [
    {
      'id': 1,
      'from_id': 'me1',
      'from_alias': 'CEO',
      'to_id': 'muse',
      'room_id': 'direct:muse',
      'text': '릴리스 노트 초안 정리해 줘',
      'sent_at': '2026-12-24T01:00:00Z',
      'delivered': 1,
    },
    {
      // Foreign HUMAN message that (buggy-hub style) carries a trace: the
      // strip must stay gated to non-human senders, so NO trace strip here.
      'id': 2,
      'from_id': 'me2',
      'from_alias': 'Dana',
      'to_id': 'me1',
      'room_id': 'direct:muse',
      'text': '참고로 이전 초안 링크 공유합니다.',
      'sent_at': '2026-12-24T01:01:00Z',
      'delivered': 1,
      'trace': <String, dynamic>{'duration_ms': 1000, 'steps': []},
    },
    {
      'id': 3,
      'from_id': 'muse',
      'from_alias': 'Muse',
      'to_id': 'me1',
      'room_id': 'direct:muse',
      'text': '릴리스 노트 초안을 정리해 공유했습니다.',
      'sent_at': '2026-12-24T01:02:00Z',
      'delivered': 1,
      'trace': tracePayload,
    },
  ];

  Map<String, dynamic> get _inspectorPayload => <String, dynamic>{
    'ok': true,
    'source': 'hub',
    'peer': <String, dynamic>{
      'id': 'muse',
      'alias': 'Muse',
      'display_name': 'Muse',
      'role': 'openbot',
      'kind': 'openbot',
      'status': 'online',
      'activity': 'working',
      'activity_detail': '릴리스 노트 초안 작성 중',
      'summary': '문서·요약 전문 봇',
      'last_seen': '2026-12-24T01:02:00Z',
      'avatar_character': 'm',
      'avatar_shape': 'circle',
      'avatar_color': 'teal',
    },
    'scheduled_count': 2,
    'schedules': <Map<String, dynamic>>[
      {
        'id': 21,
        'bot_id': 'muse',
        'bot_name': 'Muse',
        'theme': 'docs',
        'title': '주간 보고서 초안 작성',
        'why': '매주 금요일 회의 전 공유용',
        'scheduled_at': '2026-12-26T09:00:00Z',
        'status': 'pending',
        'room_id': 'direct:muse',
        'created_at': '2026-12-23T09:00:00Z',
        'updated_at': '2026-12-23T09:00:00Z',
      },
      {
        'id': 22,
        'bot_id': 'muse',
        'bot_name': 'Muse',
        'theme': 'ops',
        'title': '로그 아카이브 정리',
        'why': '스토리지 절약',
        'scheduled_at': '2026-12-24T23:00:00Z',
        'status': 'done',
        'room_id': 'direct:muse',
        'created_at': '2026-12-22T23:00:00Z',
        'updated_at': '2026-12-24T23:30:00Z',
      },
    ],
    'work_groups': <String, dynamic>{
      'today': <Map<String, dynamic>>[
        {
          'id': 'today-release-notes',
          'kind': 'task',
          'title': '릴리스 노트 v0.9.4 초안',
          'status': 'in_progress',
          'summary': '변경 이력 12건을 정리해 초안을 작성 중입니다.',
          'room_id': 'direct:muse',
          'created_at': '2026-12-24T00:30:00Z',
          'updated_at': '2026-12-24T01:02:00Z',
          'steps': <Map<String, dynamic>>[
            {
              'name': '요청 접수',
              'status': 'done',
              'at': '2026-12-24T00:30:00Z',
              'detail': '채팅 요청으로 작업이 등록되었습니다.',
            },
            {'name': '자료 수집', 'status': 'done', 'at': '2026-12-24T00:40:00Z'},
            {
              'name': '초안 작성',
              'status': 'active',
              'at': '2026-12-24T01:02:00Z',
              'detail': '초안 3단락 중 2단락 작성 완료.',
            },
            {'name': '결과 정리 및 보고', 'status': 'pending'},
          ],
          'trace': tracePayload,
        },
      ],
      'yesterday': <Map<String, dynamic>>[
        {
          'id': 'yesterday-changelog',
          'kind': 'task',
          'title': '체인지로그 정합성 검토',
          'status': 'done',
          'summary': '이전 릴리스의 체인지로그 오탈자를 수정했습니다.',
          'room_id': 'direct:muse',
          'created_at': '2026-12-23T10:00:00Z',
          'updated_at': '2026-12-23T18:00:00Z',
          'steps': <Map<String, dynamic>>[
            {'name': '요청 접수', 'status': 'done', 'at': '2026-12-23T10:00:00Z'},
            {'name': '검토', 'status': 'done', 'at': '2026-12-23T16:00:00Z'},
            {'name': '수정 전달', 'status': 'done', 'at': '2026-12-23T18:00:00Z'},
          ],
        },
      ],
      'earlier': const <Map<String, dynamic>>[],
    },
    'approvals': <Map<String, dynamic>>[
      {
        'id': 901,
        'requester_id': 'muse',
        'requester_alias': 'Muse',
        'title': '릴리스 노트 공개 범위',
        'summary': '전체 공개로 발행할지 승인이 필요합니다.',
        'status': 'pending',
        'options': const ['전체 공개', '팀 공개'],
        'created_at': '2026-12-24T00:45:00Z',
      },
    ],
    'shared_states': legacyLedger
        ? <Map<String, dynamic>>[
            {
              'key': 'release_mode',
              'value': '카나리 (10%)',
              'room_id': 'grp:launch',
              'updated_by': 'muse',
              'updated_at': '2026-12-24T00:40:00Z',
            },
            {
              'key': 'pending_decision',
              'value': '스토어 스크린샷 = 다크 테마',
              'room_id': 'direct:muse',
              'updated_by': 'me1',
              'updated_at': '2026-12-24T00:50:00Z',
            },
          ]
        : <Map<String, dynamic>>[
            {
              'id': 11,
              'topic_key': 'release_mode',
              'topic': '릴리스 공개 모드',
              'bot_id': 'muse',
              'bot_alias': 'Muse',
              'status': 'in_progress',
              'summary': '카나리 10% 트래픽으로 v0.9.4 배포가 진행 중입니다.',
              'next_action': '2시간 뒤 지표를 확인해 50%로 확대합니다.',
              'needs_ceo_decision': false,
              'schedule_id': null,
              'task_id': 301,
              'created_at': '2026-12-24T00:30:00Z',
              'updated_at': '2026-12-24T00:40:00Z',
            },
            {
              'id': 12,
              'topic_key': 'store_screenshots',
              'topic': '스토어 스크린샷 테마',
              'bot_id': 'muse',
              'bot_alias': 'Muse',
              'status': 'needs_decision',
              'summary': '다크 테마 기준 스크린샷 5장을 준비했습니다.',
              'next_action': '라이트 테마 세트 추가 촬영 여부를 결정해야 합니다.',
              'needs_ceo_decision': true,
              'schedule_id': null,
              'task_id': null,
              'created_at': '2026-12-24T00:50:00Z',
              'updated_at': '2026-12-24T00:55:00Z',
            },
            {
              'id': 13,
              'topic_key': 'weekly_report_draft',
              'topic': '주간 보고 초안',
              'bot_id': 'muse',
              'bot_alias': 'Muse',
              'status': 'done',
              'summary': '12월 4주차 주간 보고 초안을 완성했습니다.',
              'next_action': '',
              'needs_ceo_decision': 0,
              'schedule_id': 22,
              'task_id': null,
              'created_at': '2026-12-23T09:00:00Z',
              'updated_at': '2026-12-23T18:00:00Z',
            },
          ],
  };

  http.StreamedResponse _jsonResp(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
      await bodyStream.bytesToString();
      final p = req.url.path;

      if (p.endsWith('/api/stream')) {
        final ctrl = StreamController<List<int>>();
        _sse.add(ctrl);
        return http.StreamedResponse(
          ctrl.stream,
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }

      if (p.endsWith('/api/snapshot')) {
        // The 404 fallback buckets cached tasks against the local calendar
        // day, so the snapshot task must be stamped relative to now.
        final now = DateTime.now().toUtc();
        return _jsonResp({
          'peers': [
            {
              'id': 'me1',
              'alias': 'CEO',
              'role': 'human',
              'status': 'online',
            },
            {
              'id': 'me2',
              'alias': 'Dana',
              'role': 'human',
              'status': 'online',
            },
            {
              'id': 'muse',
              'alias': 'Muse',
              'display_name': 'Muse',
              'role': 'openbot',
              'kind': 'openbot',
              'status': 'online',
              // NOTE: activity stays 'idle' — a 'working' slime state makes
              // the timeline BotAvatarWidget pulse forever, which would keep
              // pumpAndSettle from ever settling in widget tests.
              'activity': 'idle',
              'activity_detail': '릴리스 노트 초안 작성 중',
            },
          ],
          'recent_messages': messages,
          'rooms': const <Map<String, dynamic>>[],
          'tasks': <Map<String, dynamic>>[
            {
              'id': 301,
              'title': '릴리스 노트 v0.9.4 초안',
              'description': '변경 이력 12건을 정리해 초안 작성',
              'status': 'in_progress',
              'priority': 'normal',
              'assignees': const ['muse'],
              'responded': const ['muse'],
              'room_id': 'direct:muse',
              'latest_update': '초안 3단락 중 2단락 작성 완료',
              'created_at': now
                  .subtract(const Duration(minutes: 32))
                  .toIso8601String(),
              'updated_at': now.toIso8601String(),
              'updates': const <Map<String, dynamic>>[],
            },
          ],
          'task_counts': {'in_progress': 1},
          'approvals': <Map<String, dynamic>>[
            {
              'id': 901,
              'requester_id': 'muse',
              'requester_alias': 'Muse',
              'title': '릴리스 노트 공개 범위',
              'summary': '전체 공개로 발행할지 승인이 필요합니다.',
              'status': 'pending',
              'options': const ['전체 공개', '팀 공개'],
            },
          ],
        });
      }

      if (p.endsWith('/api/messages') && req.method == 'GET') {
        final roomParam = req.url.queryParameters['room_id'];
        final filtered =
            roomParam == null || roomParam.isEmpty
            ? messages
            : messages.where((m) => m['room_id'] == roomParam).toList();
        return _jsonResp({'messages': filtered, 'has_more': false});
      }

      if (p.endsWith('/api/messages/ack') && req.method == 'POST') {
        return _jsonResp({'ok': true});
      }

      if (p.contains('/api/peers/') && p.endsWith('/inspector')) {
        inspectorRequestPaths.add('$p (${req.method})');
        if (inspectorStatus != 200) {
          return _jsonResp({'error': 'not found'}, inspectorStatus);
        }
        return _jsonResp(_inspectorPayload);
      }

      if (p.endsWith('/api/voice/config')) {
        return _jsonResp({'livekit_enabled': false});
      }

      if (p.endsWith('/api/version')) {
        return _jsonResp({
          'server_version': kAppVersion,
          'app_version': kAppVersion,
          'update_available': false,
        });
      }

      return _jsonResp({});
    });

    return HubApiClient(
      baseUrl: profile.url,
      token: profile.token,
      httpClient: mock,
    );
  }

  Future<void> dispose() async {
    for (final c in _sse) {
      if (!c.isClosed) {
        unawaited(c.close());
      }
    }
    _sse.clear();
  }
}

Future<HubController> _createController(
  _InspectorTraceFakeHub fake, {
  AppLanguage language = AppLanguage.ko,
}) async {
  SharedPreferences.setMockInitialValues({
    'peers_bridge.language.v1': language == AppLanguage.en ? 'en' : 'ko',
  });
  final controller = HubController(
    enableNotifications: false,
    reconnectDelays: const [Duration(milliseconds: 20)],
    maxReconnectAttempts: 1,
    clientFactory: fake.buildClient,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'Test Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

/// Traps FlutterError overflow/constraint noise so layout regressions fail
/// loudly instead of hiding behind a passing interaction assertion.
class _OverflowTrap {
  final List<String> errors = <String>[];
  void Function(FlutterErrorDetails)? _prev;

  void install() {
    _prev = FlutterError.onError;
    FlutterError.onError = (details) {
      final msg = details.exceptionAsString();
      if (msg.contains('overflowed') ||
          msg.contains('RenderFlex') ||
          msg.contains('hasSize') ||
          msg.contains('unbounded')) {
        errors.add(msg);
      }
      _prev?.call(details);
    };
  }

  void restore() {
    FlutterError.onError = _prev;
  }
}

Future<void> _pumpRoom(
  WidgetTester tester, {
  required HubController controller,
  required ThemeData theme,
}) async {
  await tester.pumpWidget(
    MaterialApp(
      theme: theme,
      home: ChatRoomScreen(controller: controller, roomId: 'direct:muse'),
    ),
  );
  await tester.pumpAndSettle();
}

/// Scrolls [target] into view inside the Bot Inspector sheet's drag scroll
/// controller (the sheet resizes while the list scrolls, so plain
/// ensureVisible can fight the sheet extent).
Future<void> _scrollSheetUntilVisible(
  WidgetTester tester,
  Finder sheet,
  Finder target,
) async {
  final scrollable = find.descendant(of: sheet, matching: find.byType(Scrollable));
  expect(scrollable, findsWidgets, reason: 'inspector sheet must be scrollable');
  await tester.scrollUntilVisible(
    target,
    220,
    scrollable: scrollable.first,
    maxScrolls: 30,
  );
  await tester.pumpAndSettle();
}

/// In-memory clipboard backing for widget tests: flutter_test has no real
/// platform clipboard, so `Clipboard.setData`/`getData` round-trip through
/// a mock `flutter/platform` method-call handler.
String? _mockClipboardText;

void _installMockClipboard(WidgetTester tester) {
  _mockClipboardText = null;
  tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
    SystemChannels.platform,
    (MethodCall call) async {
      switch (call.method) {
        case 'Clipboard.setData':
          _mockClipboardText = (call.arguments as Map?)?['text'] as String?;
          return null;
        case 'Clipboard.getData':
          return _mockClipboardText == null
              ? null
              : <String, String>{'text': _mockClipboardText!};
      }
      return null;
    },
  );
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('ChatMessage.trace parsing (backwards compatible)', () {
    test('parses a trace map (KPI totals + steps + spans) and copyWith keeps it', () {
      final msg = ChatMessage.fromJson(<String, dynamic>{
        'id': 3,
        'from_id': 'muse',
        'to_id': 'me1',
        'room_id': 'direct:muse',
        'text': 'done',
        'sent_at': '2026-12-24T01:02:00Z',
        'trace': _InspectorTraceFakeHub.tracePayload,
      });
      expect(msg.trace, isNotNull);
      expect(msg.trace!['duration_ms'], 9000);
      expect(msg.trace!['cost'], 0.0427);
      expect(
        (msg.trace!['steps'] as List).length,
        4,
        reason: 'trace steps must survive parsing',
      );
      expect((msg.trace!['spans'] as List).length, 5);

      // The parsed map must be a plain mutable Map<String, dynamic> copy so
      // callers can never alias the decoded literal.
      expect(msg.trace, isA<Map<String, dynamic>>());

      final copied = msg.copyWith(delivered: true);
      expect(copied.trace, same(msg.trace));
      expect(copied.delivered, isTrue);
    });

    test('absent / non-map trace parses to null (older hubs)', () {
      final base = <String, dynamic>{
        'id': 1,
        'from_id': 'me1',
        'to_id': 'muse',
        'room_id': 'direct:muse',
        'text': 'hi',
        'sent_at': '2026-12-24T01:00:00Z',
      };
      expect(ChatMessage.fromJson(base).trace, isNull);
      expect(
        ChatMessage.fromJson({...base, 'trace': null}).trace,
        isNull,
      );
      // Defensive: junk payloads (string/list/num) must not crash parsing.
      expect(
        ChatMessage.fromJson({...base, 'trace': 'oops'}).trace,
        isNull,
      );
      expect(
        ChatMessage.fromJson({...base, 'trace': <int>[1, 2]}).trace,
        isNull,
      );
      expect(
        ChatMessage.fromJson({...base, 'trace': 42}).trace,
        isNull,
      );
    });
  });

  group('fetchBotInspector (API + fail-soft)', () {
    test('HubApiClient calls GET /api/peers/<botId>/inspector and decodes payload', () async {
      final fake = _InspectorTraceFakeHub();
      final controller = await _createController(fake);
      addTearDown(controller.dispose);
      addTearDown(fake.dispose);

      final data = await controller.fetchBotInspector('muse');
      expect(fake.inspectorRequestPaths, contains('/api/peers/muse/inspector (GET)'));
      expect(data['source'], 'hub');
      expect(data['scheduled_count'], 2);
      expect((data['work_groups'] as Map)['today'], isA<List>());
      expect((data['approvals'] as List), isNotEmpty);
      expect((data['shared_states'] as List), isNotEmpty);
    });

    test('HubController fails soft to the cached snapshot when the hub 404s', () async {
      final fake = _InspectorTraceFakeHub(inspectorStatus: 404);
      final controller = await _createController(fake);
      addTearDown(controller.dispose);
      addTearDown(fake.dispose);

      final data = await controller.fetchBotInspector('muse');
      // Fail-soft contract: no throw, cache-built payload keeps the sheet
      // usable against older hubs.
      expect(data['source'], 'cache');
      expect((data['peer'] as Map)['id'], 'muse');
      final groups = data['work_groups'] as Map;
      final today = (groups['today'] as List)
          .whereType<Map>()
          .map((m) => m['id'])
          .toList();
      expect(today, contains('task-301'),
          reason: 'cached snapshot task must surface as a today work item');
      // Approvals come from the snapshot cache too.
      expect((data['approvals'] as List), isNotEmpty);
    });
  });

  group('Bot Inspector bottom sheet (phone AppBar title trigger)', () {
    testWidgets(
      'title trigger >=48dp tall opens the sheet: 3 KO tabs, 예약된 작업 N개, 오늘/어제 groups, work item → step checklist + selected step detail, schedule row → step sheet',
      (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);
        final trap = _OverflowTrap()..install();
        addTearDown(trap.restore);

        final fake = _InspectorTraceFakeHub();
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pumpRoom(tester, controller: controller, theme: buildLightTheme());

        // 1) Tappable bot title block on the AppBar (>=48dp tall tap target).
        final trigger = find.byKey(
          const ValueKey('chat-appbar-bot-inspector-trigger'),
        );
        expect(trigger, findsOneWidget);
        expect(
          tester.getSize(trigger).height,
          greaterThanOrEqualTo(48.0),
          reason: 'bot inspector title trigger must stay a >=48dp tap target',
        );

        await tester.tap(trigger);
        await tester.pumpAndSettle();

        // 2) Sheet + header (avatar, live status, close) + 3 KO tabs.
        final sheet = find.byKey(const ValueKey('chat-bot-inspector-sheet'));
        expect(sheet, findsOneWidget);
        expect(find.byKey(const ValueKey('chat-inspector-avatar-muse')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-inspector-close-btn')), findsOneWidget);
        expect(find.text('Muse'), findsWidgets);
        expect(find.textContaining('온라인'), findsWidgets,
            reason: 'sheet header must show the bot live status');
        expect(find.byKey(const ValueKey('chat-inspector-tab-tasks')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-inspector-tab-approvals')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-inspector-tab-ledger')), findsOneWidget);
        expect(find.text('작업·예약'), findsOneWidget);
        expect(find.text('승인'), findsOneWidget);
        expect(find.text('원장'), findsOneWidget);

        // 3) Tab 1: 예약된 작업 N개 + schedule rows + 오늘/어제 groups.
        expect(find.byKey(const ValueKey('chat-inspector-schedules-toggle')), findsOneWidget);
        expect(find.text('예약된 작업 2개'), findsOneWidget);
        expect(
          find.byKey(const ValueKey('chat-inspector-schedule-21')),
          findsOneWidget,
        );
        expect(find.byKey(const ValueKey('chat-inspector-group-today')), findsOneWidget);

        final yesterdayRow = find.byKey(
          const ValueKey('chat-inspector-work-yesterday-changelog'),
        );
        await _scrollSheetUntilVisible(tester, sheet, yesterdayRow);
        expect(find.byKey(const ValueKey('chat-inspector-group-yesterday')), findsOneWidget);
        expect(yesterdayRow, findsOneWidget);
        expect(trap.errors, isEmpty);

        // 4) Tap a work item → step detail sheet with the vertical step
        //    checklist; tapping a step reveals the selected step detail.
        final todayRow = find.byKey(
          const ValueKey('chat-inspector-work-today-release-notes'),
        );
        await tester.ensureVisible(todayRow);
        await tester.pumpAndSettle();
        await tester.tap(todayRow);
        await tester.pumpAndSettle();

        expect(find.byKey(const ValueKey('chat-work-step-sheet')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-work-status-pill')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-work-step-0')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-work-step-1')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-work-step-2')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-work-step-3')), findsOneWidget);
        expect(find.text('결과 정리 및 보고'), findsOneWidget);
        // Work item carries a trace → the 트레이스 보기 entry must exist.
        expect(find.byKey(const ValueKey('chat-work-trace-btn')), findsOneWidget);

        await tester.tap(find.byKey(const ValueKey('chat-work-step-2')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('chat-work-step-detail-2')),
          findsOneWidget,
          reason: 'tapping a step must reveal the selected step detail card',
        );
        expect(find.textContaining('초안 3단락'), findsOneWidget);
        expect(trap.errors, isEmpty);

        // 5) Close the step sheet, then tap a schedule row → the schedule
        //    converts into the same step-sheet contract.
        await tester.tap(find.byKey(const ValueKey('chat-work-close-btn')));
        await tester.pumpAndSettle();
        final scheduleRow = find.byKey(
          const ValueKey('chat-inspector-schedule-21'),
        );
        await tester.ensureVisible(scheduleRow);
        await tester.pumpAndSettle();
        await tester.tap(scheduleRow);
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('chat-work-step-sheet')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-work-step-0')), findsOneWidget);
        await tester.tap(find.byKey(const ValueKey('chat-work-close-btn')));
        await tester.pumpAndSettle();

        // 6) Close the inspector sheet itself.
        await tester.tap(find.byKey(const ValueKey('chat-inspector-close-btn')));
        await tester.pumpAndSettle();
        expect(sheet, findsNothing);
        expect(trap.errors, isEmpty);
      },
    );

    testWidgets(
      '승인 tab lists pending approvals and 원장 tab lists legacy-demo shared states (KO)',
      (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final fake = _InspectorTraceFakeHub(legacyLedger: true);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pumpRoom(tester, controller: controller, theme: buildLightTheme());
        await tester.tap(
          find.byKey(const ValueKey('chat-appbar-bot-inspector-trigger')),
        );
        await tester.pumpAndSettle();

        // Approvals tab.
        await tester.tap(find.byKey(const ValueKey('chat-inspector-tab-approvals')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('chat-inspector-approval-901')),
          findsOneWidget,
        );
        expect(
          tester
              .getSize(find.byKey(const ValueKey('chat-inspector-approval-901')))
              .height,
          greaterThanOrEqualTo(48.0),
          reason: 'approval cards must stay >=48dp tap targets',
        );
        expect(find.text('릴리스 노트 공개 범위'), findsOneWidget);
        expect(find.text('승인 대기'), findsOneWidget,
            reason: 'raw pending status must render humanized');
        expect(find.textContaining('Muse'), findsWidgets,
            reason: 'requester line must render');
        expect(find.textContaining('승인 요청'), findsNothing,
            reason: 'non-empty approvals tab must not render the empty state');

        // Ledger tab (legacy demo schema: key/value/updated_by/updated_at).
        await tester.tap(find.byKey(const ValueKey('chat-inspector-tab-ledger')));
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('chat-inspector-state-0')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-inspector-state-1')), findsOneWidget);
        expect(find.text('release_mode'), findsOneWidget);
        expect(find.text('pending_decision'), findsOneWidget);
        expect(find.text('카나리 (10%)'), findsOneWidget);
        expect(find.text('스토어 스크린샷 = 다크 테마'), findsOneWidget);
        expect(find.textContaining('갱신:'), findsWidgets);
        // Legacy rows carry no status flag: no status/CEO pills render.
        expect(
          find.byKey(const ValueKey('chat-inspector-state-status-0')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('chat-inspector-state-ceo-0')),
          findsNothing,
        );
        expect(find.textContaining('공유 상태가 없습니다'), findsNothing,
            reason: 'legacy rows must render populated cards, never blank');

        await tester.tap(find.byKey(const ValueKey('chat-inspector-close-btn')));
        await tester.pumpAndSettle();
      },
    );

    testWidgets(
      '원장 tab renders the LIVE hub shared_states schema (topic/status/summary/next_action, never blank) at 360dp',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);
        final trap = _OverflowTrap()..install();
        addTearDown(trap.restore);

        final fake = _InspectorTraceFakeHub();
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pumpRoom(tester, controller: controller, theme: buildLightTheme());
        await tester.tap(
          find.byKey(const ValueKey('chat-appbar-bot-inspector-trigger')),
        );
        await tester.pumpAndSettle();

        await tester.tap(find.byKey(const ValueKey('chat-inspector-tab-ledger')));
        await tester.pumpAndSettle();

        // Live-schema cards: title=topic, topic_key chip subtitle, status
        // pill, summary body and next_action line all render (never blank).
        expect(find.byKey(const ValueKey('chat-inspector-state-0')), findsOneWidget);
        expect(find.text('릴리스 공개 모드'), findsOneWidget,
            reason: 'topic must be the card title');
        expect(find.text('release_mode'), findsOneWidget,
            reason: 'topic_key must render as a subtle chip subtitle');
        expect(
          find.byKey(const ValueKey('chat-inspector-state-status-0')),
          findsOneWidget,
        );
        expect(find.text('진행 중'), findsOneWidget,
            reason: 'status badge must render for in_progress');
        expect(find.textContaining('카나리 10% 트래픽'), findsOneWidget,
            reason: 'summary must render as the card body');
        expect(
          find.textContaining('다음: 2시간 뒤 지표를 확인해 50%로 확대'),
          findsOneWidget,
          reason: 'next_action must render as a 다음: line',
        );
        expect(find.textContaining('갱신:'), findsWidgets);

        // needs_ceo_decision row: status pill + 확인 필요 CEO badge.
        expect(find.byKey(const ValueKey('chat-inspector-state-1')), findsOneWidget);
        expect(
          find.byKey(const ValueKey('chat-inspector-state-status-1')),
          findsOneWidget,
        );
        expect(find.text('결정 필요'), findsOneWidget);
        expect(
          find.byKey(const ValueKey('chat-inspector-state-ceo-1')),
          findsOneWidget,
        );
        expect(find.text('확인 필요'), findsOneWidget);

        // Empty state must never render when rows exist; tap target >=48dp.
        expect(find.textContaining('공유 상태가 없습니다'), findsNothing);
        expect(
          tester
              .getSize(find.byKey(const ValueKey('chat-inspector-state-0')))
              .height,
          greaterThanOrEqualTo(48.0),
        );

        // The done row (schedule-linked) scrolls into view at 360dp with
        // zero overflow noise.
        final sheet = find.byKey(const ValueKey('chat-bot-inspector-sheet'));
        await _scrollSheetUntilVisible(
          tester,
          sheet,
          find.byKey(const ValueKey('chat-inspector-state-2')),
        );
        expect(find.byKey(const ValueKey('chat-inspector-state-2')), findsOneWidget);
        expect(find.text('완료'), findsOneWidget);
        expect(find.text('주간 보고 초안'), findsOneWidget);
        expect(trap.errors, isEmpty);

        await tester.tap(find.byKey(const ValueKey('chat-inspector-close-btn')));
        await tester.pumpAndSettle();
      },
    );

    testWidgets(
      'tapping a 승인 card opens the full untruncated detail sheet with copy',
      (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);
        final trap = _OverflowTrap()..install();
        addTearDown(trap.restore);
        _installMockClipboard(tester);

        final fake = _InspectorTraceFakeHub();
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pumpRoom(tester, controller: controller, theme: buildLightTheme());
        await tester.tap(
          find.byKey(const ValueKey('chat-appbar-bot-inspector-trigger')),
        );
        await tester.pumpAndSettle();

        await tester.tap(find.byKey(const ValueKey('chat-inspector-tab-approvals')));
        await tester.pumpAndSettle();
        final card = find.byKey(const ValueKey('chat-inspector-approval-901'));
        expect(card, findsOneWidget);
        await tester.tap(card);
        await tester.pumpAndSettle();

        final detail = find.byKey(const ValueKey('chat-record-detail-sheet'));
        expect(detail, findsOneWidget);
        expect(
          find.descendant(
            of: detail,
            matching: find.byKey(const ValueKey('chat-record-detail-title')),
          ),
          findsOneWidget,
        );
        // Full untruncated title + status pill + requester + body.
        expect(
          find.descendant(
            of: detail,
            matching: find.text('릴리스 노트 공개 범위'),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: detail,
            matching: find.byKey(const ValueKey('chat-record-detail-pill-0')),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(of: detail, matching: find.text('승인 대기')),
          findsOneWidget,
        );
        // Fields: 0=요청자, 1=내용(full summary), 2=요청 시각.
        expect(
          find.descendant(
            of: detail,
            matching: find.byKey(const ValueKey('chat-record-detail-field-0')),
          ),
          findsOneWidget,
        );
        final summaryField = find.descendant(
          of: find.byKey(const ValueKey('chat-record-detail-field-1')),
          matching: find.text('전체 공개로 발행할지 승인이 필요합니다.'),
        );
        expect(
          summaryField,
          findsOneWidget,
          reason: 'full summary must render untruncated as SelectableText',
        );
        expect(
          find.descendant(
            of: find.byKey(const ValueKey('chat-record-detail-field-2')),
            matching: find.textContaining('2026-12-24T00:45:00Z'),
          ),
          findsOneWidget,
          reason: 'created_at must render as a full timestamp',
        );
        expect(trap.errors, isEmpty);

        // 전체 복사 copies the full record (title + every field).
        await tester.tap(find.byKey(const ValueKey('chat-record-detail-copy-btn')));
        await tester.pump();
        expect(find.text('복사됨'), findsOneWidget);
        final clip = await Clipboard.getData(Clipboard.kTextPlain);
        expect(clip?.text, isNotNull);
        expect(clip!.text!, contains('릴리스 노트 공개 범위'));
        expect(clip.text!, contains('전체 공개로 발행할지 승인이 필요합니다.'));
        expect(clip.text!, contains('Muse (muse)'));

        await tester.tap(find.byKey(const ValueKey('chat-record-detail-close-btn')));
        await tester.pumpAndSettle();
        expect(detail, findsNothing);
        expect(trap.errors, isEmpty);
      },
    );

    testWidgets(
      'tapping a 원장 card opens the full untruncated detail sheet with copy',
      (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);
        final trap = _OverflowTrap()..install();
        addTearDown(trap.restore);
        _installMockClipboard(tester);

        final fake = _InspectorTraceFakeHub();
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pumpRoom(tester, controller: controller, theme: buildLightTheme());
        await tester.tap(
          find.byKey(const ValueKey('chat-appbar-bot-inspector-trigger')),
        );
        await tester.pumpAndSettle();

        await tester.tap(find.byKey(const ValueKey('chat-inspector-tab-ledger')));
        await tester.pumpAndSettle();
        final card = find.byKey(const ValueKey('chat-inspector-state-0'));
        expect(card, findsOneWidget);
        await tester.tap(card);
        await tester.pumpAndSettle();

        final detail = find.byKey(const ValueKey('chat-record-detail-sheet'));
        expect(detail, findsOneWidget);
        // Full untruncated topic title + topic_key subtitle + status pill.
        expect(
          find.descendant(
            of: detail,
            matching: find.text('릴리스 공개 모드'),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: detail,
            matching: find.text('release_mode'),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: detail,
            matching: find.byKey(const ValueKey('chat-record-detail-pill-0')),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(of: detail, matching: find.text('진행 중')),
          findsOneWidget,
        );

        // Fields: 0=요약, 1=다음 조치, 2=담당 봇, 3=연결 업무, 4=생성 시각,
        // 5=갱신 시각 (topic_key lives in the header subtitle). Full text,
        // never truncated.
        expect(
          find.descendant(
            of: find.byKey(const ValueKey('chat-record-detail-field-0')),
            matching: find.text('카나리 10% 트래픽으로 v0.9.4 배포가 진행 중입니다.'),
          ),
          findsOneWidget,
          reason: 'full summary must render untruncated',
        );
        expect(
          find.descendant(
            of: find.byKey(const ValueKey('chat-record-detail-field-1')),
            matching: find.text('2시간 뒤 지표를 확인해 50%로 확대합니다.'),
          ),
          findsOneWidget,
          reason: 'full next_action must render untruncated',
        );
        expect(
          find.descendant(
            of: find.byKey(const ValueKey('chat-record-detail-field-2')),
            matching: find.text('Muse'),
          ),
          findsOneWidget,
          reason: 'bot_alias must render',
        );
        expect(
          find.descendant(
            of: find.byKey(const ValueKey('chat-record-detail-field-3')),
            matching: find.text('301'),
          ),
          findsOneWidget,
          reason: 'task_id must render',
        );
        expect(
          find.descendant(
            of: find.byKey(const ValueKey('chat-record-detail-field-5')),
            matching: find.textContaining('2026-12-24T00:40:00Z'),
          ),
          findsOneWidget,
          reason: 'updated_at must render as a full timestamp',
        );
        expect(trap.errors, isEmpty);

        // 전체 복사 copies the full record including summary + next_action.
        await tester.tap(find.byKey(const ValueKey('chat-record-detail-copy-btn')));
        await tester.pump();
        expect(find.text('복사됨'), findsOneWidget);
        final clip = await Clipboard.getData(Clipboard.kTextPlain);
        expect(clip?.text, isNotNull);
        expect(clip!.text!, contains('릴리스 공개 모드'));
        expect(clip.text!, contains('카나리 10% 트래픽으로 v0.9.4 배포가 진행 중입니다.'));
        expect(clip.text!, contains('2시간 뒤 지표를 확인해 50%로 확대합니다.'));

        await tester.tap(find.byKey(const ValueKey('chat-record-detail-close-btn')));
        await tester.pumpAndSettle();
        expect(detail, findsNothing);

        // needs_ceo_decision row: detail shows both pills (결정 필요 + 확인 필요).
        await tester.tap(find.byKey(const ValueKey('chat-inspector-state-1')));
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('chat-record-detail-sheet')), findsOneWidget);
        expect(
          find.byKey(const ValueKey('chat-record-detail-pill-0')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('chat-record-detail-pill-1')),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: find.byKey(const ValueKey('chat-record-detail-sheet')),
            matching: find.text('확인 필요'),
          ),
          findsOneWidget,
        );
        expect(trap.errors, isEmpty);

        await tester.tap(find.byKey(const ValueKey('chat-record-detail-close-btn')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('chat-inspector-close-btn')));
        await tester.pumpAndSettle();
      },
    );

    testWidgets(
      'older hub (inspector 404) still opens the sheet with cached snapshot data',
      (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final fake = _InspectorTraceFakeHub(inspectorStatus: 404);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pumpRoom(tester, controller: controller, theme: buildLightTheme());
        await tester.tap(
          find.byKey(const ValueKey('chat-appbar-bot-inspector-trigger')),
        );
        await tester.pumpAndSettle();

        // Fail-soft: the sheet opens and renders cache-built content (task
        // 301 from the snapshot appears as a today work item).
        expect(find.byKey(const ValueKey('chat-bot-inspector-sheet')), findsOneWidget);
        expect(find.text('예약된 작업 0개'), findsOneWidget);
        final cachedRow = find.byKey(
          const ValueKey('chat-inspector-work-task-301'),
        );
        expect(cachedRow, findsOneWidget);
        expect(find.byKey(const ValueKey('chat-inspector-group-today')), findsOneWidget);

        // Cached approvals from the snapshot still fill the 승인 tab.
        await tester.tap(find.byKey(const ValueKey('chat-inspector-tab-approvals')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('chat-inspector-approval-901')),
          findsOneWidget,
        );

        await tester.tap(find.byKey(const ValueKey('chat-inspector-close-btn')));
        await tester.pumpAndSettle();
      },
    );

    testWidgets(
      'EN parity: tabs read Tasks & Schedules / Approvals / Ledger and sheet strings switch',
      (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final fake = _InspectorTraceFakeHub();
        final controller = await _createController(fake, language: AppLanguage.en);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pumpRoom(tester, controller: controller, theme: buildDarkTheme());
        await tester.tap(
          find.byKey(const ValueKey('chat-appbar-bot-inspector-trigger')),
        );
        await tester.pumpAndSettle();

        expect(find.byKey(const ValueKey('chat-bot-inspector-sheet')), findsOneWidget);
        expect(find.text('Tasks & Schedules'), findsOneWidget);
        expect(find.text('Approvals'), findsOneWidget);
        expect(find.text('Ledger'), findsOneWidget);
        expect(find.text('Scheduled Tasks (2)'), findsOneWidget);
        expect(find.text('Today'), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-inspector-schedule-21')), findsOneWidget);

        final yesterdayRow = find.byKey(
          const ValueKey('chat-inspector-work-yesterday-changelog'),
        );
        await _scrollSheetUntilVisible(
          tester,
          find.byKey(const ValueKey('chat-bot-inspector-sheet')),
          yesterdayRow,
        );
        expect(find.text('Yesterday'), findsOneWidget);

        // Step sheet strings flip to EN too.
        final todayRow = find.byKey(
          const ValueKey('chat-inspector-work-today-release-notes'),
        );
        await tester.ensureVisible(todayRow);
        await tester.pumpAndSettle();
        await tester.tap(todayRow);
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('chat-work-step-sheet')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-work-trace-btn')), findsOneWidget);
        expect(find.text('View trace'), findsOneWidget);

        await tester.tap(find.byKey(const ValueKey('chat-work-close-btn')));
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('chat-inspector-close-btn')));
        await tester.pumpAndSettle();
      },
    );
  });

  group('Bot Inspector wide-viewport icon button + ⋯ menu entry', () {
    testWidgets(
      '>=48x48 chat-bot-inspector-btn opens the sheet on wide viewports (>=600dp)',
      (tester) async {
        // Default test surface is 800x600 logical → wide (non-narrow) branch.
        final fake = _InspectorTraceFakeHub();
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pumpRoom(tester, controller: controller, theme: buildLightTheme());

        final btn = find.byKey(const ValueKey('chat-bot-inspector-btn'));
        expect(btn, findsOneWidget);
        final size = tester.getSize(btn);
        expect(size.width, greaterThanOrEqualTo(48.0));
        expect(size.height, greaterThanOrEqualTo(48.0));

        await tester.tap(btn);
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('chat-bot-inspector-sheet')), findsOneWidget);
        await tester.tap(find.byKey(const ValueKey('chat-inspector-close-btn')));
        await tester.pumpAndSettle();
      },
    );

    testWidgets(
      'phone ⋯ overflow menu exposes the Bot Inspector item and it opens the sheet',
      (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final fake = _InspectorTraceFakeHub();
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pumpRoom(tester, controller: controller, theme: buildLightTheme());

        await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
        await tester.pumpAndSettle();
        final item = find.byKey(const ValueKey('chat-room-bot-inspector-item'));
        expect(item, findsOneWidget);
        expect(
          tester.getSize(item).height,
          greaterThanOrEqualTo(48.0),
          reason: 'overflow menu rows are 48dp Material targets',
        );

        await tester.tap(item);
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('chat-bot-inspector-sheet')), findsOneWidget);
        await tester.tap(find.byKey(const ValueKey('chat-inspector-close-btn')));
        await tester.pumpAndSettle();
      },
    );
  });

  group('Message trace strip + trace waterfall sheet', () {
    testWidgets(
      'bot message with trace renders the strip: N단계 · X초 toggle expands steps, 트레이스 opens the waterfall (KPI + span bars + 가장 느림 badge), human/own messages show no strip',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);
        final trap = _OverflowTrap()..install();
        addTearDown(trap.restore);

        final fake = _InspectorTraceFakeHub();
        final controller = await _createController(fake);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pumpRoom(tester, controller: controller, theme: buildLightTheme());

        // Strip exists ONLY on the traced bot message (id 3) — not on the
        // own message (id 1) nor the foreign human message carrying a trace
        // payload (id 2: strip is gated to non-human senders).
        expect(find.byKey(const ValueKey('msg-trace-toggle-3')), findsOneWidget);
        expect(find.byKey(const ValueKey('msg-trace-toggle-1')), findsNothing);
        expect(find.byKey(const ValueKey('msg-trace-toggle-2')), findsNothing);
        expect(
          find.byKey(const ValueKey('msg-trace-open-3')),
          findsOneWidget,
          reason: '트레이스 button must sit next to the toggle',
        );

        // Compact KO summary: 4단계 · 9초 ⌄ (9000ms payload) in one quiet
        // shrink-wrapped inline row. The chips are intentionally 28-32dp
        // visual chips, not the obsolete full-width 48dp stacked pills.
        final rowFinder = find.byKey(const ValueKey('msg-trace-row-3'));
        expect(
          rowFinder,
          findsOneWidget,
          reason: 'compact trace row must exist',
        );
        final traceRow = tester.widget<Row>(rowFinder);
        expect(traceRow.mainAxisSize, MainAxisSize.min);
        final rowSize = tester.getSize(rowFinder);
        expect(
          rowSize.width,
          lessThan(260.0),
          reason:
              'trace row must stay a compact inline cluster, never full-width',
        );
        expect(rowSize.height, lessThanOrEqualTo(32.0));
        final toggleFinder = find.byKey(const ValueKey('msg-trace-toggle-3'));
        final openFinder = find.byKey(const ValueKey('msg-trace-open-3'));
        final toggleSize = tester.getSize(toggleFinder);
        final openSize = tester.getSize(openFinder);
        for (final size in [toggleSize, openSize]) {
          expect(size.height, greaterThanOrEqualTo(28.0));
          expect(size.height, lessThanOrEqualTo(32.0));
          expect(size.width, lessThan(180.0));
        }
        expect(
          (tester.getTopLeft(toggleFinder).dy -
                  tester.getTopLeft(openFinder).dy)
              .abs(),
          lessThan(1.0),
          reason: 'toggle and 트레이스 chips must stay on the same inline row',
        );

        final toggleText = tester.widget<Text>(
          find.descendant(of: toggleFinder, matching: find.byType(Text)).first,
        );
        final openText = tester.widget<Text>(
          find.descendant(of: openFinder, matching: find.byType(Text)).first,
        );
        expect(toggleText.data, contains('4단계'));
        expect(toggleText.data, contains('9초'));
        expect(toggleText.style?.color, const Color(0xFF0F766E));
        expect(openText.style?.color, const Color(0xFF0F766E));
        expect(trap.errors, isEmpty);

        // 1) Collapse → expand: the vertical step checklist appears.
        expect(find.byKey(const ValueKey('msg-trace-step-3-0')), findsNothing);
        await tester.tap(find.byKey(const ValueKey('msg-trace-toggle-3')));
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('msg-trace-step-3-0')), findsOneWidget);
        expect(find.byKey(const ValueKey('msg-trace-step-3-3')), findsOneWidget);
        expect(find.text('계획 수립'), findsOneWidget);
        expect(trap.errors, isEmpty);

        // Collapse again → steps disappear.
        await tester.tap(find.byKey(const ValueKey('msg-trace-toggle-3')));
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('msg-trace-step-3-0')), findsNothing);

        // 2) 트레이스 button → waterfall sheet with KPI summary chips.
        await tester.tap(find.byKey(const ValueKey('msg-trace-open-3')));
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('chat-trace-sheet')), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-trace-close-btn')), findsOneWidget);
        for (final k in const [
          'chat-trace-kpi-duration',
          'chat-trace-kpi-cost',
          'chat-trace-kpi-tokens',
          'chat-trace-kpi-cache',
          'chat-trace-kpi-llm',
          'chat-trace-kpi-tools',
          'chat-trace-kpi-errors',
        ]) {
          expect(find.byKey(ValueKey(k)), findsOneWidget, reason: 'KPI chip $k');
        }
        expect(find.text('12,840'), findsOneWidget, reason: 'token KPI total');

        // Humanized web-parity span labels: machine/span IDs never surface.
        for (final label in const [
          '업무 목록 확인',
          '일정 확인',
          'LLM 추론',
          '봇 메시지 전송',
          '결과 정리',
        ]) {
          expect(
            find.text(label),
            findsOneWidget,
            reason: 'humanized label $label',
          );
        }
        for (final rawId in const [
          's1',
          's2',
          's3',
          's4',
          's5',
          'list_tasks',
        ]) {
          expect(
            find.text(rawId),
            findsNothing,
            reason:
                'raw trace ID/tool name $rawId must never be a visible label',
          );
        }

        // 3) Span waterfall: 5 rows, slowest badge pinned to the LLM span.
        final span0 = find.byKey(const ValueKey('chat-trace-span-0'));
        expect(span0, findsOneWidget);
        final span0Containers = tester.widgetList<Container>(
          find.descendant(of: span0, matching: find.byType(Container)),
        );
        expect(
          span0Containers.any(
            (container) => container.color == const Color(0xFF0F766E),
          ),
          isTrue,
          reason:
              'non-slowest waterfall bars must use brand teal in light mode',
        );
        expect(
          span0Containers.any(
            (container) =>
                container.color == const Color(0xFF1D4ED8) ||
                container.color == const Color(0xFF1B73E8),
          ),
          isFalse,
          reason: 'legacy doc blue is forbidden on trace waterfall bars',
        );
        final span2 = find.byKey(const ValueKey('chat-trace-span-2'));
        expect(span2, findsOneWidget);
        expect(
          find.descendant(
            of: span2,
            matching: find.byKey(const ValueKey('chat-trace-slowest-badge')),
          ),
          findsOneWidget,
          reason: '가장 느림 badge must sit on the slowest (5s LLM) span',
        );
        expect(find.text('5초'), findsOneWidget);
        expect(find.byKey(const ValueKey('chat-trace-span-4')), findsOneWidget);

        // 4) Tap a span → expand the span detail (start offset + duration).
        expect(find.byKey(const ValueKey('chat-trace-span-detail-0')), findsNothing);
        await tester.tap(find.byKey(const ValueKey('chat-trace-span-0')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('chat-trace-span-detail-0')),
          findsOneWidget,
          reason: 'tapping a span must expand its detail',
        );
        expect(find.textContaining('작업 범위와 선행 조건'), findsOneWidget);
        expect(trap.errors, isEmpty);

        await tester.tap(find.byKey(const ValueKey('chat-trace-close-btn')));
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('chat-trace-sheet')), findsNothing);
      },
    );

    testWidgets(
      'EN parity: strip reads N steps · Xs + Trace and the waterfall sheet flips to EN',
      (tester) async {
        tester.view.physicalSize = const Size(412, 915);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final fake = _InspectorTraceFakeHub();
        final controller = await _createController(fake, language: AppLanguage.en);
        addTearDown(controller.dispose);
        addTearDown(fake.dispose);

        await _pumpRoom(tester, controller: controller, theme: buildDarkTheme());

        final toggleText = tester.widget<Text>(
          find.descendant(
            of: find.byKey(const ValueKey('msg-trace-toggle-3')),
            matching: find.byType(Text),
          ).first,
        );
        expect(toggleText.data, contains('4 steps'));
        expect(toggleText.data, contains('9s'));
        expect(toggleText.style?.color, const Color(0xFF2DD4BF));

        final openText = tester.widget<Text>(
          find.descendant(
            of: find.byKey(const ValueKey('msg-trace-open-3')),
            matching: find.byType(Text),
          ).first,
        );
        expect(openText.data, 'Trace');
        expect(openText.style?.color, const Color(0xFF2DD4BF));

        await tester.tap(find.byKey(const ValueKey('msg-trace-open-3')));
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('chat-trace-sheet')), findsOneWidget);
        expect(find.text('Run Trace'), findsOneWidget);
        expect(find.text('Duration'), findsOneWidget);
        expect(find.text('Slowest'), findsOneWidget);
        expect(find.text('5s'), findsOneWidget);
        expect(find.text('List tasks'), findsOneWidget);
        expect(find.text('LLM inference'), findsOneWidget);
        for (final rawId in const ['s1', 's2', 's3', 's4', 's5', 'list_tasks']) {
          expect(find.text(rawId), findsNothing);
        }
        final span0 = find.byKey(const ValueKey('chat-trace-span-0'));
        final span0Containers = tester.widgetList<Container>(
          find.descendant(of: span0, matching: find.byType(Container)),
        );
        expect(
          span0Containers.any(
            (container) => container.color == const Color(0xFF2DD4BF),
          ),
          isTrue,
          reason: 'non-slowest waterfall bars must use brand teal in dark mode',
        );
        expect(find.textContaining('No spans'), findsNothing);

        await tester.tap(find.byKey(const ValueKey('chat-trace-close-btn')));
        await tester.pumpAndSettle();
      },
    );
  });
}
