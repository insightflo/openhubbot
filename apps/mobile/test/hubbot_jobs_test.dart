import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/hubbot_ops_sheet.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';
import 'package:peers_bridge_mobile/widgets/app_sheet.dart';

// ---------------------------------------------------------------------------
// Fixtures
// ---------------------------------------------------------------------------

Map<String, dynamic> _runtimePayload({
  String runtime = 'rust',
  bool rustHealthy = true,
  int activeJobs = 2,
  int queuedJobs = 1,
  int runningJobs = 1,
  int totalJobs = 5,
}) => <String, dynamic>{
  'ok': true,
  'runtime': runtime,
  'rust_url': 'http://127.0.0.1:7898',
  'rust_healthy': rustHealthy,
  if (rustHealthy)
    'rust_health': <String, dynamic>{
      'ok': true,
      'runtime': 'rust-rig',
      'active_jobs': activeJobs,
      'queued_jobs': queuedJobs,
      'running_jobs': runningJobs,
      'total_jobs': totalJobs,
    },
};

Map<String, dynamic> _jobPayload({
  int id = 11,
  String kind = 'background',
  String status = 'running',
  String title = '배포 체크리스트 작성',
  String prompt = 'PR 변경 사항을 정리해 줘.',
  String roomId = 'direct:hubbot',
  String batchId = 'batch-42',
  String progressDetail = '커밋 3건 분석 중…',
  String resultSummary = '',
  String error = '',
  dynamic steeringNotesJson = '["보안 점검 먼저 확인해 줘"]',
  dynamic createdAt = '2026-12-12T09:00:00Z',
  dynamic startedAt = '2026-12-12T09:00:05Z',
  dynamic finishedAt,
}) => <String, dynamic>{
  'id': id,
  'kind': kind,
  'status': status,
  'title': title,
  'prompt': prompt,
  'source_room_id': roomId,
  'batch_id': batchId,
  'progress_detail': progressDetail,
  'result_summary': resultSummary,
  'error': error,
  'steering_notes_json': steeringNotesJson,
  'created_at': createdAt,
  'started_at': startedAt,
  'finished_at': finishedAt,
};

HubApiClient _mockClient(
  Future<http.Response> Function(http.Request request) handler,
) => HubApiClient(
  baseUrl: 'https://hub.example.test',
  token: 'tok',
  httpClient: MockClient(handler),
);

http.Response _json(Object body, [int status = 200]) => http.Response(
  jsonEncode(body),
  status,
  headers: const {'content-type': 'application/json; charset=utf-8'},
);

Future<HubController> _createController({
  AppLanguage language = AppLanguage.ko,
  String url = kDemoHubUrl,
  String token = kDemoHubToken,
  HubApiClient Function(HubProfile profile)? factory,
}) async {
  SharedPreferences.setMockInitialValues({});
  final controller = HubController(
    defaultLanguage: language,
    enableNotifications: false,
    reconnectDelays: const [Duration(milliseconds: 20)],
    maxReconnectAttempts: 1,
    clientFactory: factory,
  );
  await controller.init();
  await controller.addAndActivateHub(
    url: url,
    token: token,
    name: 'HubBot Jobs Demo',
  );
  return controller;
}

class _CustomJobsHub {
  _CustomJobsHub({
    required this.runtimePayload,
    required this.jobs,
    this.messageStatusCode = 200,
    this.jobsStatusCode = 200,
  });

  final Map<String, dynamic> runtimePayload;
  final List<Map<String, dynamic>> jobs;
  final int messageStatusCode;
  final int jobsStatusCode;
  final List<StreamController<List<int>>> _sse = [];
  final List<String> calls = [];

  http.StreamedResponse _streamJson(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
      final raw = await bodyStream.bytesToString();
      calls.add('${req.method} ${req.url.path}');
      final p = req.url.path;

      if (p == '/api/stream') {
        final ctrl = StreamController<List<int>>();
        _sse.add(ctrl);
        return http.StreamedResponse(
          ctrl.stream,
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }
      if (p == '/api/snapshot') {
        return _streamJson({
          'peers': const [],
          'recent_messages': const [],
          'rooms': const [],
          'tasks': const [],
          'task_counts': const {},
        });
      }
      if (p == '/hubbot/runtime' && req.method == 'GET') {
        return _streamJson(runtimePayload);
      }
      if (p == '/hubbot/jobs' && req.method == 'GET') {
        if (jobsStatusCode != 200) {
          return _streamJson({
            'ok': false,
            'error': 'rust_runtime_unavailable',
          }, jobsStatusCode);
        }
        return _streamJson({
          'ok': true,
          'jobs': jobs,
          'runtime': runtimePayload['runtime'] ?? 'bun',
        });
      }
      if (p.startsWith('/hubbot/jobs/') &&
          p.endsWith('/message') &&
          req.method == 'POST') {
        if (messageStatusCode != 200) {
          return _streamJson({
            'ok': false,
            'error': 'rust_runtime_unavailable',
          }, messageStatusCode);
        }
        final decoded = jsonDecode(raw) as Map<String, dynamic>;
        final msg = (decoded['message'] ?? '').toString().trim();
        final id = int.tryParse(p.split('/')[3]) ?? 0;
        final idx = jobs.indexWhere((j) => j['id'] == id);
        if (idx < 0) return _streamJson({'error': 'job_not_found'}, 404);
        final currentNotes = (jsonDecode(
          (jobs[idx]['steering_notes_json'] ?? '[]').toString(),
        ) as List).cast<String>();
        final updated = Map<String, dynamic>.from(jobs[idx])
          ..['steering_notes_json'] = jsonEncode([...currentNotes, msg]);
        jobs[idx] = updated;
        return _streamJson({'ok': true, 'job': updated});
      }
      if (p.startsWith('/hubbot/jobs/') &&
          p.endsWith('/cancel') &&
          req.method == 'POST') {
        final id = int.tryParse(p.split('/')[3]) ?? 0;
        final idx = jobs.indexWhere((j) => j['id'] == id);
        if (idx < 0) return _streamJson({'error': 'job_not_found'}, 404);
        final updated = Map<String, dynamic>.from(jobs[idx])
          ..['status'] = 'cancelled'
          ..['error'] = 'cancelled by operator';
        jobs[idx] = updated;
        return _streamJson({'ok': true, 'job': updated});
      }
      if (p == '/api/version') {
        return _streamJson({
          'server_version': '0.0.0-test',
          'app_version': '0.0.0-test',
          'update_available': false,
        });
      }
      if (p == '/api/voice/config') return _streamJson({'livekit_enabled': false});
      if (p == '/api/telephony/config') return _streamJson({'enabled': false});
      return _streamJson(const {});
    });

    return HubApiClient(
      baseUrl: profile.url,
      token: profile.token,
      httpClient: mock,
    );
  }

  Future<void> dispose() async {
    for (final c in _sse) {
      if (!c.isClosed) await c.close();
    }
  }
}

const _phoneSize = Size(360, 640);
const _tallSize = Size(430, 1000);

Widget _sheetApp({
  required HubController controller,
  bool dark = false,
  Size size = _tallSize,
  TextScaler textScaler = const TextScaler.linear(1.3),
}) => MaterialApp(
  theme: dark ? buildDarkTheme() : buildLightTheme(),
  home: MediaQuery(
    data: MediaQueryData(size: size, textScaler: textScaler),
    child: Scaffold(body: HubBotOpsSheet(controller: controller)),
  ),
);

void _setViewport(WidgetTester tester, Size size) {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1.0;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
}

Future<void> _settle(WidgetTester tester) async {
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 80));
  await tester.pump(const Duration(milliseconds: 80));
}

Future<void> _openJobsTab(WidgetTester tester) async {
  final tab = find.byKey(const ValueKey('hubbot-ops-tab-jobs'));
  await tester.ensureVisible(tab);
  await _settle(tester);
  await tester.tap(tab);
  await _settle(tester);
}

Future<void> _tapKey(WidgetTester tester, String key) async {
  final finder = find.byKey(ValueKey(key));
  await tester.ensureVisible(finder);
  await _settle(tester);
  await tester.tap(finder);
  await _settle(tester);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  // -------------------------------------------------------------------------
  // 1. Model parsing
  // -------------------------------------------------------------------------

  group('HubBotRuntimeStatus & HubBotJob models', () {
    test('parses HubBotRuntimeStatus with nested rust_health in KO and EN', () {
      final active = HubBotRuntimeStatus.fromJson(_runtimePayload());
      expect(active.runtime, 'rust');
      expect(active.rustHealthy, isTrue);
      expect(active.isRustConfigured, isTrue);
      expect(active.isRustActive, isTrue);
      expect(active.activeJobs, 2);
      expect(active.queuedJobs, 1);
      expect(active.runningJobs, 1);
      expect(active.totalJobs, 5);
      expect(active.statusLabel(), 'Rust 활성');
      expect(active.statusLabel(en: true), 'Rust active');

      final offline = HubBotRuntimeStatus.fromJson(
        _runtimePayload(runtime: 'rust', rustHealthy: false),
      );
      expect(offline.isRustConfigured, isTrue);
      expect(offline.isRustActive, isFalse);
      expect(offline.statusLabel(), contains('폴백'));
      expect(offline.statusLabel(en: true), contains('fallback'));

      final bun = HubBotRuntimeStatus.fromJson(const {'runtime': 'bun'});
      expect(bun.isRustConfigured, isFalse);
      expect(bun.isRustActive, isFalse);
      expect(bun.statusLabel(), 'Bun 모드');
      expect(bun.statusLabel(en: true), 'Bun mode');

      final empty = HubBotRuntimeStatus.fromJson(const {});
      expect(empty.runtime, 'bun');
      expect(empty.activeJobs, 0);
      expect(empty.totalJobs, 0);
    });

    test('parses HubBotJob including steering_notes_json string, list, and ISO timestamps', () {
      final job = HubBotJob.fromJson(_jobPayload());
      expect(job.id, 11);
      expect(job.kind, 'background');
      expect(job.status, 'running');
      expect(job.title, '배포 체크리스트 작성');
      expect(job.roomId, 'direct:hubbot');
      expect(job.batchId, 'batch-42');
      expect(job.hasBatch, isTrue);
      expect(job.progressDetail, contains('커밋 3건'));
      expect(job.steeringNotes, <String>['보안 점검 먼저 확인해 줘']);
      expect(job.createdAt, greaterThan(0));
      expect(job.startedAt, greaterThan(0));
      expect(job.finishedAt, 0);
      expect(job.isActive, isTrue);
      expect(job.isTerminal, isFalse);
      expect(job.statusLabel(), '진행 중');
      expect(job.statusLabel(en: true), 'Running');
      expect(job.kindLabel(), '백그라운드');
      expect(job.kindLabel(en: true), 'Background');

      // Direct list & room_id & subagent kind & epoch millis
      final fromList = HubBotJob.fromJson(<String, dynamic>{
        'id': '22',
        'kind': 'subagent',
        'status': 'completed',
        'room_id': 'room:ops',
        'steering_notes': <dynamic>[
          '첫 지시',
          <String, dynamic>{'message': '둘째 지시'},
          '',
        ],
        'result_summary': '완료 보고',
        'created_at': 1765000000000,
        'finished_at': 1765000060000,
      });
      expect(fromList.id, 22);
      expect(fromList.roomId, 'room:ops');
      expect(fromList.steeringNotes, <String>['첫 지시', '둘째 지시']);
      expect(fromList.isActive, isFalse);
      expect(fromList.isTerminal, isTrue);
      expect(fromList.statusLabel(), '완료');
      expect(fromList.statusLabel(en: true), 'Completed');
      expect(fromList.kindLabel(), '서브에이전트');
      expect(fromList.kindLabel(en: true), 'Subagent');
      expect(fromList.labelFor(), '작업 #22');
      expect(fromList.labelFor(en: true), 'Job #22');

      // Malformed steering_notes_json & other statuses/kinds
      final malformed = HubBotJob.fromJson(<String, dynamic>{
        'id': 33,
        'kind': 'detached_turn',
        'status': 'failed',
        'steering_notes_json': '[broken-json',
        'error': 'timeout',
      });
      expect(malformed.steeringNotes, isEmpty);
      expect(malformed.isTerminal, isTrue);
      expect(malformed.statusLabel(), '실패');
      expect(malformed.statusLabel(en: true), 'Failed');
      expect(malformed.kindLabel(), '백그라운드 전환');
      expect(malformed.kindLabel(en: true), 'Detached turn');

      final queued = HubBotJob.fromJson(<String, dynamic>{
        'kind': 'routine',
        'status': 'queued',
      });
      expect(queued.isActive, isTrue);
      expect(queued.statusLabel(), '대기 중');
      expect(queued.statusLabel(en: true), 'Queued');
      expect(queued.kindLabel(), '루틴');
      expect(queued.kindLabel(en: true), 'Routine');

      final cancelled = HubBotJob.fromJson(<String, dynamic>{
        'status': 'cancelled',
      });
      expect(cancelled.isTerminal, isTrue);
      expect(cancelled.statusLabel(), '취소됨');
      expect(cancelled.statusLabel(en: true), 'Cancelled');

      expect(HubBotJob.parseAll(null), isEmpty);
      expect(HubBotJob.parseAll('bad'), isEmpty);
      expect(HubBotJob.parseAll(<dynamic>['bad', 42, _jobPayload()]), hasLength(1));
    });
  });

  // -------------------------------------------------------------------------
  // 2. HubApiClient endpoints
  // -------------------------------------------------------------------------

  group('HubApiClient runtime & jobs', () {
    test('fetchHubBotRuntime parses response, retries /api on 404, degrades on missing route', () async {
      final paths = <String>[];
      final fallbackClient = _mockClient((req) async {
        paths.add('${req.method} ${req.url.path}');
        if (req.url.path == '/api/hubbot/runtime') {
          return _json(_runtimePayload());
        }
        return _json({'error': 'not_found'}, 404);
      });
      addTearDown(fallbackClient.close);

      final rt = await fallbackClient.fetchHubBotRuntime();
      expect(paths, ['GET /hubbot/runtime', 'GET /api/hubbot/runtime']);
      expect(rt, isNotNull);
      expect(rt!.isRustActive, isTrue);
      expect(rt.totalJobs, 5);

      // Legacy hub (both 404 -> null)
      final legacy = _mockClient((_) async => _json({'error': 'nope'}, 404));
      addTearDown(legacy.close);
      expect(await legacy.fetchHubBotRuntime(), isNull);
    });

    test('fetchHubBotJobs passes query params, handles 404 -> bun empty, surfaces 503', () async {
      Uri? capturedUri;
      final client = _mockClient((req) async {
        capturedUri = req.url;
        return _json({
          'ok': true,
          'jobs': [_jobPayload()],
          'runtime': 'rust-rig',
        });
      });
      addTearDown(client.close);

      final res = await client.fetchHubBotJobs(status: 'running', limit: 25);
      expect(capturedUri!.path, '/hubbot/jobs');
      expect(capturedUri!.queryParameters['status'], 'running');
      expect(capturedUri!.queryParameters['limit'], '25');
      expect(res.jobs, hasLength(1));
      expect(res.runtime, 'rust-rig');

      // Legacy hub 404 -> empty list + runtime 'bun'
      final legacy = _mockClient((_) async => _json({'error': 'not_found'}, 404));
      addTearDown(legacy.close);
      final emptyRes = await legacy.fetchHubBotJobs();
      expect(emptyRes.jobs, isEmpty);
      expect(emptyRes.runtime, 'bun');

      // 503 rust_runtime_unavailable surfaces without /api retry
      final calls503 = <String>[];
      final unavailable = _mockClient((req) async {
        calls503.add(req.url.path);
        return _json({'ok': false, 'error': 'rust_runtime_unavailable'}, 503);
      });
      addTearDown(unavailable.close);
      await expectLater(
        unavailable.fetchHubBotJobs(),
        throwsA(
          isA<HubApiException>().having((e) => e.statusCode, 'statusCode', 503),
        ),
      );
      expect(calls503, ['/hubbot/jobs']);
    });

    test('messageHubBotJob POSTs trimmed message JSON body', () async {
      String? method;
      String? path;
      Map<String, dynamic>? body;
      final client = _mockClient((req) async {
        method = req.method;
        path = req.url.path;
        body = jsonDecode(req.body) as Map<String, dynamic>;
        return _json({
          'ok': true,
          'job': _jobPayload(
            id: 7,
            steeringNotesJson: jsonEncode(['보안 점검 먼저 확인해 줘', '테스트 결과 포함']),
          ),
        });
      });
      addTearDown(client.close);

      final updated = await client.messageHubBotJob(7, '  테스트 결과 포함  ');
      expect(method, 'POST');
      expect(path, '/hubbot/jobs/7/message');
      expect(body, <String, dynamic>{'message': '테스트 결과 포함'});
      expect(updated.steeringNotes, contains('테스트 결과 포함'));
    });

    test('cancelHubBotJob ALWAYS sends explicit non-empty JSON body (Cloudflare safe)', () async {
      final recordedBodies = <String>[];
      final recordedTypes = <String?>[];
      final client = _mockClient((req) async {
        expect(req.method, 'POST');
        expect(req.url.path, '/hubbot/jobs/11/cancel');
        recordedBodies.add(req.body);
        recordedTypes.add(req.headers['Content-Type']);
        return _json({
          'ok': true,
          'job': _jobPayload(id: 11, status: 'cancelled', error: 'cancelled by operator'),
        });
      });
      addTearDown(client.close);

      // Without reason -> must still send `{}` with application/json!
      final withoutReason = await client.cancelHubBotJob(11);
      expect(withoutReason.isCancelled, isTrue);
      expect(recordedBodies.last, isNotEmpty);
      expect(jsonDecode(recordedBodies.last) as Map<String, dynamic>, isEmpty);
      expect(recordedTypes.last, contains('application/json'));

      // With reason -> sends {'reason': ...}
      await client.cancelHubBotJob(11, reason: '  우선순위 변경  ');
      expect(
        jsonDecode(recordedBodies.last) as Map<String, dynamic>,
        <String, dynamic>{'reason': '우선순위 변경'},
      );
    });
  });

  // -------------------------------------------------------------------------
  // 3. DemoHubApiClient parity
  // -------------------------------------------------------------------------

  group('DemoHubApiClient jobs parity', () {
    test('seeds jobs, appends steering note, and cancels with live runtime counts', () async {
      final demo = DemoHubApiClient(replyDelay: const Duration(milliseconds: 1));
      addTearDown(demo.close);

      final rt0 = await demo.fetchHubBotRuntime();
      expect(rt0, isNotNull);
      expect(rt0!.isRustActive, isTrue);
      expect(rt0.activeJobs, 1);
      expect(rt0.totalJobs, 2);

      final all = await demo.fetchHubBotJobs();
      expect(all.jobs, hasLength(2));
      final running = all.jobs.firstWhere((j) => j.isActive);
      final runningOnly = await demo.fetchHubBotJobs(status: 'running');
      expect(runningOnly.jobs, hasLength(1));

      final steered = await demo.messageHubBotJob(running.id, '로그 링크도 첨부해 줘');
      expect(steered.steeringNotes, contains('로그 링크도 첨부해 줘'));

      final cancelled = await demo.cancelHubBotJob(running.id, reason: '불필요');
      expect(cancelled.isCancelled, isTrue);
      expect(cancelled.error, '불필요');

      final rt1 = await demo.fetchHubBotRuntime();
      expect(rt1!.activeJobs, 0);
      expect(rt1.totalJobs, 2);
    });
  });

  // -------------------------------------------------------------------------
  // 4. HubController state & resets
  // -------------------------------------------------------------------------

  group('HubController jobs state & reset hooks', () {
    test('loads, steers, cancels in place and resets on disconnect & hub switch', () async {
      final controller = await _createController(
        factory: (_) => DemoHubApiClient(replyDelay: const Duration(milliseconds: 1)),
      );
      addTearDown(controller.dispose);

      await controller.fetchHubBotRuntime();
      await controller.fetchHubBotJobs();
      expect(controller.hubBotRuntime?.isRustActive, isTrue);
      expect(controller.hubBotJobs, hasLength(2));
      expect(controller.activeHubBotJobsCount, 1);

      final activeJob = controller.hubBotJobs.firstWhere((j) => j.isActive);
      await controller.messageHubBotJob(activeJob.id, '긴급 수정 우선');
      expect(
        controller.hubBotJobs.firstWhere((j) => j.id == activeJob.id).steeringNotes,
        contains('긴급 수정 우선'),
      );

      await controller.cancelHubBotJob(activeJob.id);
      expect(
        controller.hubBotJobs.firstWhere((j) => j.id == activeJob.id).isCancelled,
        isTrue,
      );
      expect(controller.activeHubBotJobsCount, 0);
      expect(controller.hubBotRuntime?.activeJobs, 0);

      // Reset hook 1: disconnect()
      controller.disconnect();
      expect(controller.hubBotRuntime, isNull);
      expect(controller.hubBotJobs, isEmpty);
      expect(controller.hubBotJobsLoading, isFalse);
      expect(controller.hubBotJobsError, isNull);

      // Re-populate and verify Reset hook 2: connectActiveHub() via hub switch
      await controller.addAndActivateHub(
        url: 'https://hub2.example.test',
        token: 'tok2',
        name: 'Second Hub',
      );
      await controller.fetchHubBotJobs();
      expect(controller.hubBotJobs, isNotEmpty);

      await controller.addAndActivateHub(
        url: 'https://hub3.example.test',
        token: 'tok3',
        name: 'Third Hub',
      );
      // After switching hubs without fetching jobs on the new hub, stale jobs
      // must have been cleared.
      expect(controller.hubBotRuntime, isNull);
      expect(controller.hubBotJobs, isEmpty);
    });

    test('legacy hub 404 keeps runtime null and jobs empty without error', () async {
      final controller = await _createController(
        factory: (_) => _mockClient(
          (req) async => _json({'error': 'not_found'}, 404),
        ),
      );
      addTearDown(controller.dispose);

      expect(await controller.fetchHubBotRuntime(), isNull);
      expect(await controller.fetchHubBotJobs(), isEmpty);
      expect(controller.hubBotRuntime, isNull);
      expect(controller.hubBotJobs, isEmpty);
      expect(controller.hubBotJobsError, isNull);
    });
  });

  // -------------------------------------------------------------------------
  // 5. HubBotOpsSheet Jobs tab UI, dialogs, accessibility & zero-overflow
  // -------------------------------------------------------------------------

  group('HubBotOpsSheet jobs tab', () {
    testWidgets('switches to 작업 tab, filters, steers with validation, and confirm-cancels', (
      tester,
    ) async {
      _setViewport(tester, _tallSize);
      final controller = await _createController(
        factory: (_) => DemoHubApiClient(replyDelay: const Duration(milliseconds: 1)),
      );
      addTearDown(controller.dispose);

      await tester.pumpWidget(_sheetApp(controller: controller));
      await _settle(tester);

      // 5th tab chip + active count badge visible.
      expect(find.byKey(const ValueKey('hubbot-ops-tab-jobs')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-ops-tab-jobs-badge')), findsOneWidget);
      expect(find.text('작업'), findsOneWidget);

      await _openJobsTab(tester);
      expect(find.byKey(const ValueKey('hubbot-ops-pane-jobs')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-jobs-runtime-card')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-jobs-runtime-pill')), findsOneWidget);
      expect(find.text('Rust 활성'), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-job-card-1')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-job-card-2')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-job-batch-1')), findsOneWidget);

      // >= 48dp touch targets on refresh, steer, cancel buttons.
      for (final key in [
        'hubbot-jobs-refresh-btn',
        'hubbot-job-steer-1',
        'hubbot-job-cancel-1',
      ]) {
        final size = tester.getSize(find.byKey(ValueKey(key)));
        expect(size.width, greaterThanOrEqualTo(48.0), reason: '$key width >= 48dp');
        expect(size.height, greaterThanOrEqualTo(48.0), reason: '$key height >= 48dp');
      }

      // Filter: 완료 shows only completed job #2.
      await _tapKey(tester, 'hubbot-jobs-filter-completed');
      expect(find.byKey(const ValueKey('hubbot-job-card-1')), findsNothing);
      expect(find.byKey(const ValueKey('hubbot-job-card-2')), findsOneWidget);

      // Filter: 실패/취소 shows calm empty state with single refresh CTA.
      await _tapKey(tester, 'hubbot-jobs-filter-failed');
      expect(find.byKey(const ValueKey('hubbot-jobs-empty')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-jobs-empty-refresh')), findsOneWidget);
      final emptyCtaSize = tester.getSize(
        find.byKey(const ValueKey('hubbot-jobs-empty-refresh')),
      );
      expect(emptyCtaSize.height, greaterThanOrEqualTo(48.0));

      // Back to 전체.
      await _tapKey(tester, 'hubbot-jobs-filter-all');
      expect(find.byKey(const ValueKey('hubbot-job-card-1')), findsOneWidget);

      // Steer dialog: empty submission shows inline validation error.
      await _tapKey(tester, 'hubbot-job-steer-1');
      expect(find.byKey(const ValueKey('hubbot-job-steer-input')), findsOneWidget);
      await _tapKey(tester, 'hubbot-job-steer-submit');
      expect(find.text('중간 지시 내용을 입력해 주세요.'), findsOneWidget);

      // Enter valid steering message and submit.
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-job-steer-input')),
        '성능 벤치마크도 포함해 줘',
      );
      await tester.pump();
      await _tapKey(tester, 'hubbot-job-steer-submit');
      expect(find.byKey(const ValueKey('hubbot-job-steer-input')), findsNothing);
      expect(find.textContaining('성능 벤치마크도 포함해 줘'), findsOneWidget);

      // Destructive cancel is gated by AlertDialog: dismiss keeps job running!
      await _tapKey(tester, 'hubbot-job-cancel-1');
      expect(find.byKey(const ValueKey('hubbot-job-cancel-confirm')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-job-cancel-dismiss')), findsOneWidget);
      await _tapKey(tester, 'hubbot-job-cancel-dismiss');
      expect(controller.hubBotJobs.firstWhere((j) => j.id == 1).isActive, isTrue);

      // Confirm cancel actually cancels job #1.
      await _tapKey(tester, 'hubbot-job-cancel-1');
      await _tapKey(tester, 'hubbot-job-cancel-confirm');
      expect(controller.hubBotJobs.firstWhere((j) => j.id == 1).isCancelled, isTrue);
      expect(find.byKey(const ValueKey('hubbot-job-steer-1')), findsNothing);
      expect(find.byKey(const ValueKey('hubbot-job-cancel-1')), findsNothing);
      expect(find.byKey(const ValueKey('hubbot-ops-tab-jobs-badge')), findsNothing);
      expect(tester.takeException(), isNull);
    });

    testWidgets('shows inline error in steer dialog when backend returns 503', (
      tester,
    ) async {
      _setViewport(tester, _tallSize);
      final fake = _CustomJobsHub(
        runtimePayload: _runtimePayload(),
        jobs: [_jobPayload(id: 11)],
        messageStatusCode: 503,
      );
      final controller = await _createController(
        url: 'https://hub.example.test',
        token: 'tok',
        factory: fake.buildClient,
      );
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(_sheetApp(controller: controller));
      await _settle(tester);
      await _openJobsTab(tester);

      await _tapKey(tester, 'hubbot-job-steer-11');
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-job-steer-input')),
        '우선순위 상향',
      );
      await tester.pump();
      await _tapKey(tester, 'hubbot-job-steer-submit');

      // Dialog stays open and displays inline error text.
      expect(find.byKey(const ValueKey('hubbot-job-steer-input')), findsOneWidget);
      expect(find.textContaining('503'), findsWidgets);

      // Closing dialog cleanly disposes controller without exception.
      await _tapKey(tester, 'hubbot-job-steer-dismiss');
      expect(find.byKey(const ValueKey('hubbot-job-steer-input')), findsNothing);
      expect(tester.takeException(), isNull);
    });

    testWidgets('renders calm empty state with single refresh CTA in Bun mode', (
      tester,
    ) async {
      _setViewport(tester, _tallSize);
      final fake = _CustomJobsHub(
        runtimePayload: _runtimePayload(runtime: 'bun', rustHealthy: false),
        jobs: const [],
      );
      final controller = await _createController(
        url: 'https://hub.example.test',
        token: 'tok',
        factory: fake.buildClient,
      );
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(_sheetApp(controller: controller));
      await _settle(tester);
      await _openJobsTab(tester);

      expect(find.text('Bun 모드'), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-jobs-empty')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-jobs-empty-refresh')), findsOneWidget);

      await _tapKey(tester, 'hubbot-jobs-empty-refresh');
      expect(
        fake.calls.where((c) => c == 'GET /hubbot/jobs').length,
        greaterThanOrEqualTo(2),
      );
      expect(tester.takeException(), isNull);
    });

    testWidgets('displays inline jobs error when GET /hubbot/jobs returns 503', (
      tester,
    ) async {
      _setViewport(tester, _tallSize);
      final fake = _CustomJobsHub(
        runtimePayload: _runtimePayload(runtime: 'rust', rustHealthy: false),
        jobs: const [],
        jobsStatusCode: 503,
      );
      final controller = await _createController(
        url: 'https://hub.example.test',
        token: 'tok',
        factory: fake.buildClient,
      );
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(_sheetApp(controller: controller));
      await _settle(tester);
      await _openJobsTab(tester);

      expect(find.byKey(const ValueKey('hubbot-jobs-error')), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-jobs-empty')), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    for (final dark in <bool>[false, true]) {
      for (final language in <AppLanguage>[AppLanguage.ko, AppLanguage.en]) {
        testWidgets(
          '0 RenderFlex overflow at 360x640 @ 1.3x on 작업 tab '
          '(${dark ? 'dark' : 'light'} / ${language.name})',
          (tester) async {
            _setViewport(tester, _phoneSize);
            final controller = await _createController(
              language: language,
              factory: (_) => DemoHubApiClient(
                korean: language != AppLanguage.en,
                replyDelay: const Duration(milliseconds: 1),
              ),
            );
            addTearDown(controller.dispose);

            await tester.pumpWidget(
              _sheetApp(
                controller: controller,
                dark: dark,
                size: _phoneSize,
              ),
            );
            await _settle(tester);
            await _openJobsTab(tester);

            expect(
              find.byKey(const ValueKey('hubbot-ops-pane-jobs')),
              findsOneWidget,
            );
            expect(tester.takeException(), isNull);

            // Scroll down to verify lower cards & actions never overflow.
            await tester.drag(
              find.byKey(const ValueKey('hubbot-ops-scroll')),
              const Offset(0, -400),
            );
            await _settle(tester);
            expect(tester.takeException(), isNull);
          },
        );
      }
    }

    testWidgets(
      '0 RenderFlex overflow at 360x640 @ 1.3x with 280dp IME open in sheet and steer dialog',
      (tester) async {
        tester.view.physicalSize = _phoneSize;
        tester.view.devicePixelRatio = 1.0;
        tester.view.padding = const FakeViewPadding(bottom: 48);
        tester.view.viewPadding = const FakeViewPadding(bottom: 48);
        tester.view.viewInsets = FakeViewPadding.zero;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        addTearDown(tester.view.resetPadding);
        addTearDown(tester.view.resetViewPadding);
        addTearDown(tester.view.resetViewInsets);

        final controller = await _createController(
          factory: (_) => DemoHubApiClient(replyDelay: const Duration(milliseconds: 1)),
        );
        addTearDown(controller.dispose);

        await tester.pumpWidget(
          MaterialApp(
            theme: buildLightTheme(),
            builder: (ctx, child) => MediaQuery(
              data: MediaQuery.of(ctx).copyWith(
                textScaler: const TextScaler.linear(1.3),
              ),
              child: child!,
            ),
            home: Scaffold(
              body: Builder(
                builder: (ctx) => Center(
                  child: ElevatedButton(
                    key: const ValueKey('open-ops-sheet'),
                    onPressed: () => showAppModalBottomSheet<void>(
                      context: ctx,
                      builder: (_) => HubBotOpsSheet(controller: controller),
                    ),
                    child: const Text('open'),
                  ),
                ),
              ),
            ),
          ),
        );

        await tester.tap(find.byKey(const ValueKey('open-ops-sheet')));
        await tester.pumpAndSettle();
        await _openJobsTab(tester);

        // Open 280dp IME keyboard while on the 5-chip wrapped Jobs tab.
        tester.view.viewInsets = const FakeViewPadding(bottom: 280);
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 120));
        expect(tester.takeException(), isNull);

        final scrollRect = tester.getRect(
          find.byKey(const ValueKey('hubbot-ops-scroll')),
        );
        expect(scrollRect.height, greaterThanOrEqualTo(120.0));

        // Open steer dialog while 280dp IME stays open.
        await _tapKey(tester, 'hubbot-job-steer-1');
        expect(
          find.byKey(const ValueKey('hubbot-job-steer-input')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);

        await _tapKey(tester, 'hubbot-job-steer-dismiss');
        expect(tester.takeException(), isNull);
      },
    );
  });
}
