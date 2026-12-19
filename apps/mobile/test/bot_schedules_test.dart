import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/l10n/app_strings.dart';
import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/board_tab.dart';
import 'package:peers_bridge_mobile/screens/bot_schedule_view.dart';
import 'package:peers_bridge_mobile/services/demo_hub_client.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

Map<String, dynamic> _schedulePayload({
  int id = 1,
  String botId = 'scout',
  String botName = 'Scout',
  String botStatus = 'online',
  String botActivity = 'idle',
  String theme = 'Shipmas 해커톤',
  String title = 'API Key 수령',
  String why = '오후 통합 테스트 전에 파트너 키가 확정되어야 합니다.',
  String details = '스테이징 200 응답까지 확인',
  String? scheduledAt,
  String? endAt,
  int durationMin = 60,
  String status = 'pending',
  String? deferredFrom,
  String deferReason = '',
  int? taskId,
  String? roomId,
  String updatedAt = '2026-12-14T09:00:00Z',
  String? lastWakeupAt,
  int? wakeupCount,
}) {
  final start =
      scheduledAt ??
      DateTime.now().toUtc().add(const Duration(hours: 1)).toIso8601String();
  final computedEnd =
      endAt ??
      (DateTime.tryParse(start) ?? DateTime.now().toUtc())
          .add(Duration(minutes: durationMin))
          .toIso8601String();
  return <String, dynamic>{
    'id': id,
    'bot_id': botId,
    'bot_name': botName,
    'bot_status': botStatus,
    'bot_activity': botActivity,
    'theme': theme,
    'title': title,
    'why': why,
    'details': details,
    'scheduled_at': start,
    'end_at': computedEnd,
    'duration_min': durationMin,
    'status': status,
    'deferred_from': deferredFrom,
    'defer_reason': deferReason,
    'task_id': taskId,
    'room_id': roomId,
    'source': 'hubbot',
    'created_by': 'hubbot',
    'updated_by': 'hubbot',
    'created_at': '2026-12-14T08:00:00Z',
    'updated_at': updatedAt,
    'last_wakeup_at': ?lastWakeupAt,
    'wakeup_count': ?wakeupCount,
  };
}

class _FakeScheduleHubClient extends HubApiClient {
  _FakeScheduleHubClient({required this.schedules, required this.bots})
    : super(baseUrl: 'https://hub.example.test', token: 'tok');

  final List<BotScheduleItem> schedules;
  final List<BotScheduleBotLane> bots;
  final List<Map<String, dynamic>> patchLog = <Map<String, dynamic>>[];
  final List<Map<String, dynamic>> postLog = <Map<String, dynamic>>[];
  final List<int> deleteLog = <int>[];
  int fetchScheduleCalls = 0;
  int _nextId = 100;
  String? summaryUpdatedAt = '2026-12-14T09:00:00Z';
  StreamController<SseEvent>? sseController;

  BotSchedulesSummary _summary() {
    var pending = 0;
    var done = 0;
    var hold = 0;
    var deferred = 0;
    for (final s in schedules) {
      switch (s.status) {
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
      total: schedules.length,
      pending: pending,
      done: done,
      hold: hold,
      deferred: deferred,
      updatedAt: summaryUpdatedAt,
    );
  }

  @override
  Future<HubSnapshot> fetchSnapshot() async {
    return HubSnapshot(
      peers: const [
        PeerInfo(id: 'me', alias: 'CEO', role: 'human', status: 'online'),
        PeerInfo(
          id: 'scout',
          alias: 'Scout',
          role: 'openbot',
          status: 'online',
        ),
        PeerInfo(
          id: 'builder',
          alias: 'Builder',
          role: 'openbot',
          status: 'online',
        ),
      ],
      recentMessages: const [],
      rooms: const [],
      tasks: const [],
      taskCounts: const {'queued': 0, 'in_progress': 0, 'review': 0, 'done': 0},
      autoTaskEnabled: false,
      schedulesSummary: _summary(),
    );
  }

  @override
  Stream<SseEvent> connectSse({
    Duration idleTimeout = const Duration(seconds: 45),
    String? lastEventId,
  }) {
    sseController?.close();
    sseController = StreamController<SseEvent>.broadcast();
    return sseController!.stream;
  }

  void emitSnapshotWithSummaryUpdatedAt(String newUpdatedAt) {
    summaryUpdatedAt = newUpdatedAt;
    sseController?.add(
      SseEvent(
        event: 'snapshot',
        data: jsonEncode(<String, dynamic>{
          'peers': const [
            {'id': 'me', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
            {
              'id': 'scout',
              'alias': 'Scout',
              'role': 'openbot',
              'status': 'online',
            },
          ],
          'recent_messages': const [],
          'rooms': const [],
          'tasks': const [],
          'task_counts': const {},
          'auto_task_enabled': false,
          'schedules_summary': _summary().toJson(),
        }),
      ),
    );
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
    final themes = schedules.map((s) => s.theme).toSet().toList()..sort();
    return BotSchedulesResponse(
      ok: true,
      timezone: 'Asia/Seoul',
      schedules: List<BotScheduleItem>.unmodifiable(schedules),
      bots: List<BotScheduleBotLane>.unmodifiable(bots),
      counts: _summary(),
      themes: List<String>.unmodifiable(themes),
    );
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
    postLog.add(<String, dynamic>{
      'bot_id': botId,
      'theme': theme,
      'title': title,
      'why': why,
      'scheduled_at': scheduledAt,
      'duration_min': durationMin,
      'status': status,
      'defer_reason': deferReason,
      'details': details,
    });
    final start =
        DateTime.tryParse(scheduledAt)?.toUtc() ?? DateTime.now().toUtc();
    final item = BotScheduleItem(
      id: _nextId++,
      botId: botId,
      botName: bots
          .firstWhere(
            (b) => b.id == botId,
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
      updatedAt: DateTime.now().toUtc().toIso8601String(),
    );
    schedules.add(item);
    return item;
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
    patchLog.add(<String, dynamic>{
      'id': scheduleId,
      'status': status,
      'scheduled_at': scheduledAt,
      'defer_reason': deferReason,
      'title': title,
      'why': why,
    });
    final idx = schedules.indexWhere((s) => s.id == scheduleId);
    final existing = schedules[idx];
    final next = existing.copyWith(
      botId: botId ?? existing.botId,
      theme: theme ?? existing.theme,
      title: title ?? existing.title,
      why: why ?? existing.why,
      details: details ?? existing.details,
      scheduledAt: scheduledAt ?? existing.scheduledAt,
      durationMin: durationMin ?? existing.durationMin,
      status: status ?? existing.status,
      deferredFrom: (status == 'deferred' && scheduledAt != null)
          ? existing.scheduledAt
          : existing.deferredFrom,
      deferReason: deferReason ?? existing.deferReason,
      updatedAt: DateTime.now().toUtc().toIso8601String(),
    );
    schedules[idx] = next;
    return next;
  }

  @override
  Future<void> deleteBotSchedule(int scheduleId) async {
    deleteLog.add(scheduleId);
    schedules.removeWhere((s) => s.id == scheduleId);
  }

  @override
  Future<VersionInfo> fetchVersionInfo({
    String appVersion = '0.0.0',
    bool refresh = false,
  }) async {
    return VersionInfo(
      serverVersion: appVersion,
      appVersion: appVersion,
      repo: 'insightflo/peers-bridge',
      serverUpdateAvailable: false,
      appUpdateAvailable: false,
      versionMismatch: false,
      updateAvailable: false,
    );
  }

  @override
  Future<VoiceSttConfig> fetchVoiceConfig() async => const VoiceSttConfig();

  @override
  void close() {
    sseController?.close();
    super.close();
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('Bot schedule models', () {
    test(
      'parses BotScheduleItem, BotSchedulesSummary, BotSchedulesResponse',
      () {
        final resp = BotSchedulesResponse.fromJson(<String, dynamic>{
          'ok': true,
          'timezone': 'Asia/Seoul',
          'schedules': [
            _schedulePayload(
              id: 7,
              botId: 'scout',
              botName: 'Scout',
              theme: 'Shipmas 해커톤',
              title: 'API Key 수령',
              why: '통합 테스트 선행 조건',
              status: 'deferred',
              deferredFrom: '2026-12-14T06:00:00Z',
              deferReason: '발급 지연',
              taskId: 42,
              roomId: 'direct:scout',
            ),
          ],
          'bots': [
            {
              'id': 'scout',
              'name': 'Scout',
              'status': 'online',
              'activity': 'working',
              'role': 'openbot',
              'host_id': 'mac-1',
            },
          ],
          'counts': {
            'total': 1,
            'pending': 0,
            'done': 0,
            'hold': 0,
            'deferred': 1,
            'updated_at': '2026-12-14T09:00:00Z',
          },
          'themes': ['Shipmas 해커톤'],
        });

        expect(resp.ok, isTrue);
        expect(resp.timezone, 'Asia/Seoul');
        expect(resp.schedules.length, 1);
        final item = resp.schedules.first;
        expect(item.id, 7);
        expect(item.botId, 'scout');
        expect(item.botName, 'Scout');
        expect(item.theme, 'Shipmas 해커톤');
        expect(item.title, 'API Key 수령');
        expect(item.why, '통합 테스트 선행 조건');
        expect(item.isDeferred, isTrue);
        expect(item.deferredFrom, '2026-12-14T06:00:00Z');
        expect(item.deferReason, '발급 지연');
        expect(item.taskId, 42);
        expect(item.roomId, 'direct:scout');

        expect(resp.bots.single.isOnline, isTrue);
        expect(resp.bots.single.hostId, 'mac-1');
        expect(resp.counts.total, 1);
        expect(resp.counts.deferred, 1);
        expect(resp.counts.updatedAt, '2026-12-14T09:00:00Z');
        expect(resp.themes, ['Shipmas 해커톤']);
      },
    );

    test(
      'HubSnapshot handles present and missing schedules_summary gracefully',
      () {
        final withSummary = HubSnapshot.fromJson(<String, dynamic>{
          'peers': const [],
          'recent_messages': const [],
          'rooms': const [],
          'tasks': const [],
          'task_counts': const {},
          'schedules_summary': {
            'total': 5,
            'pending': 2,
            'done': 1,
            'hold': 1,
            'deferred': 1,
            'updated_at': '2026-12-14T10:00:00Z',
          },
        });
        expect(withSummary.schedulesSummary, isNotNull);
        expect(withSummary.schedulesSummary!.total, 5);
        expect(withSummary.schedulesSummary!.pending, 2);
        expect(withSummary.schedulesSummary!.updatedAt, '2026-12-14T10:00:00Z');

        final withoutSummary = HubSnapshot.fromJson(const <String, dynamic>{
          'peers': [],
          'recent_messages': [],
          'rooms': [],
          'tasks': [],
          'task_counts': {},
        });
        expect(withoutSummary.schedulesSummary, isNull);
      },
    );

    test(
      'BotScheduleItem parses wakeup fields safely when present, absent, or malformed, and preserves in copyWith',
      () {
        // 1) Present wakeup fields
        final woken = BotScheduleItem.fromJson(
          _schedulePayload(
            id: 21,
            lastWakeupAt: '2026-12-14T08:30:00Z',
            wakeupCount: 2,
          ),
        );
        expect(woken.lastWakeupAt, '2026-12-14T08:30:00Z');
        expect(woken.lastWakeupAtLocal, isNotNull);
        expect(woken.wakeupCount, 2);
        expect(woken.toJson()['last_wakeup_at'], '2026-12-14T08:30:00Z');
        expect(woken.toJson()['wakeup_count'], 2);

        // copyWith preserves by default, updates explicitly, and clears lastWakeupAt
        final unchanged = woken.copyWith(title: 'Renamed');
        expect(unchanged.lastWakeupAt, '2026-12-14T08:30:00Z');
        expect(unchanged.wakeupCount, 2);

        final incremented = woken.copyWith(
          lastWakeupAt: '2026-12-14T09:00:00Z',
          wakeupCount: 3,
        );
        expect(incremented.lastWakeupAt, '2026-12-14T09:00:00Z');
        expect(incremented.wakeupCount, 3);

        final cleared = woken.copyWith(clearLastWakeupAt: true, wakeupCount: 0);
        expect(cleared.lastWakeupAt, isNull);
        expect(cleared.wakeupCount, 0);

        // 2) Missing wakeup fields (older server compatibility)
        final legacyJson = _schedulePayload(id: 22);
        expect(legacyJson.containsKey('last_wakeup_at'), isFalse);
        expect(legacyJson.containsKey('wakeup_count'), isFalse);
        final legacy = BotScheduleItem.fromJson(legacyJson);
        expect(legacy.lastWakeupAt, isNull);
        expect(legacy.lastWakeupAtLocal, isNull);
        expect(legacy.wakeupCount, 0);

        // 3) Empty / negative edge values clamped cleanly
        final edge = BotScheduleItem.fromJson(<String, dynamic>{
          ..._schedulePayload(id: 23),
          'last_wakeup_at': '   ',
          'wakeup_count': -4,
        });
        expect(edge.lastWakeupAt, isNull);
        expect(edge.wakeupCount, 0);
      },
    );
  });

  group('HubApiClient /api/schedules CRUD', () {
    test('GET, POST, PATCH, DELETE hit exact endpoints and payloads', () async {
      final captured =
          <({String method, Uri url, Map<String, dynamic>? body})>[];
      final mock = MockClient((req) async {
        final body = req.body.isNotEmpty
            ? jsonDecode(req.body) as Map<String, dynamic>
            : null;
        captured.add((method: req.method, url: req.url, body: body));

        if (req.method == 'GET' && req.url.path == '/api/schedules') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'timezone': 'Asia/Seoul',
              'schedules': [_schedulePayload(id: 11)],
              'bots': [
                {'id': 'scout', 'name': 'Scout', 'status': 'online'},
              ],
              'counts': {
                'total': 1,
                'pending': 1,
                'done': 0,
                'hold': 0,
                'deferred': 0,
              },
              'themes': ['Shipmas 해커톤'],
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (req.method == 'POST' && req.url.path == '/api/schedules') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'schedule': _schedulePayload(
                id: 12,
                title: body!['title'] as String,
                why: body['why'] as String,
              ),
            }),
            201,
            headers: {'content-type': 'application/json'},
          );
        }
        if (req.method == 'PATCH' && req.url.path == '/api/schedules/12') {
          return http.Response(
            jsonEncode({
              'ok': true,
              'schedule': _schedulePayload(
                id: 12,
                status: body!['status'] as String,
                deferReason: (body['defer_reason'] ?? '').toString(),
              ),
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (req.method == 'DELETE' && req.url.path == '/api/schedules/12') {
          return http.Response(
            jsonEncode({'ok': true, 'deleted_id': 12}),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('{}', 404);
      });

      final client = HubApiClient(
        baseUrl: 'https://hub.example.test',
        token: 'secret',
        httpClient: mock,
      );
      addTearDown(client.close);

      final listResp = await client.fetchBotSchedules(
        from: '2026-12-14T00:00:00Z',
        to: '2026-12-15T00:00:00Z',
        botId: 'scout',
        status: 'pending',
        theme: 'Shipmas',
      );
      expect(listResp.schedules.single.id, 11);
      expect(captured.last.url.queryParameters['bot_id'], 'scout');
      expect(captured.last.url.queryParameters['status'], 'pending');
      expect(captured.last.url.queryParameters['theme'], 'Shipmas');

      final created = await client.createBotSchedule(
        botId: 'scout',
        theme: 'Shipmas 해커톤',
        title: '데모 리허설',
        why: '발표 흐름 점검',
        scheduledAt: '2026-12-14T11:00:00Z',
        durationMin: 45,
      );
      expect(created.id, 12);
      expect(captured.last.method, 'POST');
      expect(captured.last.body!['updated_by'], 'human');
      expect(captured.last.body!['duration_min'], 45);

      final updated = await client.updateBotSchedule(
        12,
        status: 'deferred',
        deferReason: '선행 PR 대기',
      );
      expect(updated.status, 'deferred');
      expect(updated.deferReason, '선행 PR 대기');
      expect(captured.last.method, 'PATCH');
      expect(captured.last.url.path, '/api/schedules/12');

      await client.deleteBotSchedule(12);
      expect(captured.last.method, 'DELETE');
      expect(captured.last.url.path, '/api/schedules/12');
    });
  });

  group('DemoHubApiClient schedules parity', () {
    test(
      'seeds all 4 statuses, exposes snapshot summary, and supports CRUD',
      () async {
        final demo = DemoHubApiClient(replyDelay: Duration.zero);
        addTearDown(demo.close);

        final snap = await demo.fetchSnapshot();
        expect(snap.schedulesSummary, isNotNull);
        expect(snap.schedulesSummary!.total, greaterThanOrEqualTo(4));

        final initial = await demo.fetchBotSchedules();
        expect(initial.bots, isNotEmpty);
        expect(initial.themes, isNotEmpty);
        expect(initial.counts.pending, greaterThanOrEqualTo(1));
        expect(initial.counts.done, greaterThanOrEqualTo(1));
        expect(initial.counts.hold, greaterThanOrEqualTo(1));
        expect(initial.counts.deferred, greaterThanOrEqualTo(1));
        expect(
          initial.schedules.any(
            (s) => s.wakeupCount > 0 && s.lastWakeupAt != null,
          ),
          isTrue,
        );
        expect(
          initial.schedules.any(
            (s) => s.wakeupCount == 0 && s.lastWakeupAt == null,
          ),
          isTrue,
        );

        final created = await demo.createBotSchedule(
          botId: 'scout',
          theme: 'QA',
          title: '모바일 스모크 체크',
          why: '출시 직전 크래시 방지',
          scheduledAt: '2026-12-14T15:00:00Z',
          durationMin: 30,
        );
        expect(created.botId, 'scout');
        expect(created.title, '모바일 스모크 체크');

        final deferred = await demo.updateBotSchedule(
          created.id,
          status: 'deferred',
          scheduledAt: '2026-12-15T15:00:00Z',
          deferReason: 'QA 환경 점검',
        );
        expect(deferred.status, 'deferred');
        expect(deferred.deferredFrom, created.scheduledAt);
        expect(deferred.deferReason, 'QA 환경 점검');

        await demo.deleteBotSchedule(created.id);
        final afterDelete = await demo.fetchBotSchedules();
        expect(afterDelete.schedules.any((s) => s.id == created.id), isFalse);
      },
    );
  });

  group('packScheduleLanes collision stacking', () {
    test('packs overlapping intervals into distinct collision-free lanes', () {
      BotScheduleItem mk(int id, String start, int mins) => BotScheduleItem(
        id: id,
        botId: 'scout',
        botName: 'Scout',
        theme: 'T',
        title: 'Item $id',
        why: 'Why $id',
        scheduledAt: start,
        durationMin: mins,
      );

      expect(packScheduleLanes(const []).laneCount, 1);

      final items = <BotScheduleItem>[
        mk(1, '2026-12-14T09:00:00Z', 60), // 09:00-10:00 -> lane 0
        mk(
          2,
          '2026-12-14T09:30:00Z',
          60,
        ), // 09:30-10:30 -> overlaps #1 -> lane 1
        mk(
          3,
          '2026-12-14T09:45:00Z',
          30,
        ), // 09:45-10:15 -> overlaps #1,#2 -> lane 2
        mk(
          4,
          '2026-12-14T10:00:00Z',
          60,
        ), // 10:00-11:00 -> touches #1 end -> reuses lane 0!
      ];

      final packed = packScheduleLanes(items);
      expect(packed.laneCount, 3);
      final byId = {for (final s in packed.slots) s.item.id: s.laneIndex};
      expect(byId[1], 0);
      expect(byId[2], 1);
      expect(byId[3], 2);
      expect(byId[4], 0);
    });
  });

  group('HubController SSE silent schedule refresh (Gate 1 #2)', () {
    test(
      'does not fetch schedules on initial snapshot, refreshes silently only after loaded',
      () async {
        SharedPreferences.setMockInitialValues({});
        late _FakeScheduleHubClient fake;
        final controller = HubController(
          enableNotifications: false,
          clientFactory: (_) {
            fake = _FakeScheduleHubClient(
              schedules: [BotScheduleItem.fromJson(_schedulePayload(id: 1))],
              bots: const [
                BotScheduleBotLane(
                  id: 'scout',
                  name: 'Scout',
                  status: 'online',
                ),
              ],
            );
            return fake;
          },
        );
        addTearDown(controller.dispose);

        await controller.init();
        await controller.addAndActivateHub(
          url: 'https://hub.example.test',
          token: 'tok',
          name: 'Sched Hub',
        );

        // Initial snapshot MUST NOT trigger /api/schedules fetch
        expect(controller.schedulesSummary?.total, 1);
        expect(fake.fetchScheduleCalls, 0);

        // Even an SSE snapshot with new updated_at before schedules are loaded
        // MUST NOT trigger /api/schedules fetch
        fake.emitSnapshotWithSummaryUpdatedAt('2026-12-14T09:05:00Z');
        await Future<void>.delayed(const Duration(milliseconds: 20));
        expect(fake.fetchScheduleCalls, 0);

        // Once schedule view loads data, subsequent updated_at change triggers silent refresh
        await controller.loadBotSchedules();
        expect(fake.fetchScheduleCalls, 1);

        fake.emitSnapshotWithSummaryUpdatedAt('2026-12-14T09:10:00Z');
        await Future<void>.delayed(const Duration(milliseconds: 30));
        expect(fake.fetchScheduleCalls, 2);
      },
    );
  });

  group('BoardTab + BotScheduleView widget tests', () {
    Future<(HubController, _FakeScheduleHubClient)> mountBoardWithSchedules(
      WidgetTester tester, {
      required Size size,
      ThemeMode themeMode = ThemeMode.light,
      double textScale = 1.0,
      AppLanguage lang = AppLanguage.ko,
      List<BotScheduleBotLane> extraBots = const [],
      bool emptySchedules = false,
    }) async {
      SharedPreferences.setMockInitialValues({});
      tester.view.physicalSize = size;
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      final now = DateTime.now();
      final today10 = DateTime(now.year, now.month, now.day, 10, 0).toUtc();
      final today1030 = DateTime(now.year, now.month, now.day, 10, 30).toUtc();
      final today14 = DateTime(now.year, now.month, now.day, 14, 0).toUtc();
      final tomorrow11 = DateTime(
        now.year,
        now.month,
        now.day,
        11,
        0,
      ).add(const Duration(days: 1)).toUtc();

      late _FakeScheduleHubClient fake;
      final controller = HubController(
        enableNotifications: false,
        defaultLanguage: lang,
        clientFactory: (_) {
          fake = _FakeScheduleHubClient(
            schedules: emptySchedules
                ? const []
                : [
                    BotScheduleItem.fromJson(
                      _schedulePayload(
                        id: 1,
                        botId: 'scout',
                        botName: 'Scout',
                        theme: 'Shipmas 해커톤',
                        title: 'API Key 수령',
                        why: '오후 통합 테스트 전 파트너 키 확보 필수',
                        scheduledAt: today10.toIso8601String(),
                        status: 'pending',
                      ),
                    ),
                    BotScheduleItem.fromJson(
                      _schedulePayload(
                        id: 2,
                        botId: 'scout',
                        botName: 'Scout',
                        theme: 'Shipmas 해커톤',
                        title: '경쟁사 리서치 정리',
                        why: '발표 차별화 포인트 정리 목적',
                        scheduledAt: today1030.toIso8601String(),
                        status: 'hold',
                      ),
                    ),
                    BotScheduleItem.fromJson(
                      _schedulePayload(
                        id: 3,
                        botId: 'builder',
                        botName: 'Builder',
                        theme: '품질 게이트',
                        title: '정적 분석 완료',
                        why: '경고 0건 보장',
                        scheduledAt: today14.toIso8601String(),
                        status: 'done',
                        lastWakeupAt: '2026-12-14T08:30:00Z',
                        wakeupCount: 2,
                      ),
                    ),
                    BotScheduleItem.fromJson(
                      _schedulePayload(
                        id: 4,
                        botId: 'builder',
                        botName: 'Builder',
                        theme: '릴리스 준비',
                        title: '스토어 캡처',
                        why: '최종 UI 패치 머지 이후 캡처 필요',
                        scheduledAt: tomorrow11.toIso8601String(),
                        status: 'deferred',
                        deferredFrom: today14.toIso8601String(),
                        deferReason: '다크모드 대비 패치 대기',
                      ),
                    ),
                  ],
            bots: [
              const BotScheduleBotLane(
                id: 'scout',
                name: 'Scout',
                status: 'online',
              ),
              const BotScheduleBotLane(
                id: 'builder',
                name: 'Builder',
                status: 'online',
              ),
              ...extraBots,
            ],
          );
          return fake;
        },
      );
      addTearDown(controller.dispose);

      await controller.init();
      await controller.addAndActivateHub(
        url: 'https://hub.example.test',
        token: 'tok',
        name: 'Test Hub',
      );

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
          home: BoardTab(
            controller: controller,
            enableScheduleLiveTimer: false,
          ),
        ),
      );
      await tester.pumpAndSettle();
      return (controller, fake);
    }

    testWidgets(
      'BoardTab switches to BotScheduleView, filters by status chips, inspects why, and PATCHes status',
      (tester) async {
        final (_, fake) = await mountBoardWithSchedules(
          tester,
          size: const Size(390, 844),
        );

        // Default mode is tasks (BotScheduleView not built yet)
        expect(find.byKey(const ValueKey('bot-schedule-view')), findsNothing);
        expect(
          find.byKey(const ValueKey('board-mode-schedule-btn')),
          findsOneWidget,
        );

        // Switch to 봇 일정표
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        expect(find.byKey(const ValueKey('bot-schedule-view')), findsOneWidget);
        expect(find.byKey(const ValueKey('schedule-card-1')), findsOneWidget);
        expect(find.byKey(const ValueKey('schedule-card-3')), findsOneWidget);

        // Filter by 완료 (done) chip inside schedule filter sheet
        await tester.tap(
          find.byKey(const ValueKey('schedule-filter-sheet-btn')),
        );
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('schedule-status-chip-done')),
        );
        await tester.pumpAndSettle();
        await tester.tap(find.text('적용'));
        await tester.pumpAndSettle();
        expect(find.byKey(const ValueKey('schedule-card-3')), findsOneWidget);
        expect(find.byKey(const ValueKey('schedule-card-1')), findsNothing);
        expect(
          find.byKey(const ValueKey('schedule-active-status-pill')),
          findsOneWidget,
        );

        // Reset to 전체 (all) via 1-tap clearable active-status pill
        await tester.tap(
          find.byKey(const ValueKey('schedule-active-status-pill')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('schedule-active-status-pill')),
          findsNothing,
        );
        expect(find.byKey(const ValueKey('schedule-card-1')), findsOneWidget);

        // Tap card #1 to open Bottom-Sheet Inspector
        await tester.tap(find.byKey(const ValueKey('schedule-card-1')));
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('schedule-inspector-sheet')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('schedule-inspector-why-box')),
          findsOneWidget,
        );
        expect(find.text('Shipmas 해커톤'), findsWidgets);
        expect(find.text('API Key 수령'), findsWidgets);
        expect(find.text('오후 통합 테스트 전 파트너 키 확보 필수'), findsWidgets);

        // 1-tap status switch to 완료 (done) triggers PATCH
        await tester.tap(
          find.byKey(const ValueKey('schedule-inspector-status-done')),
        );
        await tester.pumpAndSettle();

        expect(fake.patchLog.length, 1);
        expect(fake.patchLog.single['id'], 1);
        expect(fake.patchLog.single['status'], 'done');

        // Tap 이연 (deferred) reveals inline deferral form
        await tester.tap(
          find.byKey(const ValueKey('schedule-inspector-status-deferred')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('schedule-inspector-defer-form')),
          findsOneWidget,
        );
        await tester.enterText(
          find.byKey(const ValueKey('schedule-inspector-defer-reason-field')),
          '파트너 응답 대기',
        );
        await tester.tap(
          find.byKey(const ValueKey('schedule-inspector-defer-confirm-btn')),
        );
        await tester.pumpAndSettle();

        expect(fake.patchLog.length, 2);
        expect(fake.patchLog.last['status'], 'deferred');
        expect(fake.patchLog.last['defer_reason'], '파트너 응답 대기');
      },
    );

    testWidgets(
      'Create sheet validates required why field and POSTs new schedule',
      (tester) async {
        final (_, fake) = await mountBoardWithSchedules(
          tester,
          size: const Size(390, 844),
        );

        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        final addBtn = find.byKey(const ValueKey('board-new-task-btn'));
        expect(addBtn, findsOneWidget);
        await tester.tap(addBtn);
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('schedule-form-sheet')),
          findsOneWidget,
        );

        await tester.enterText(
          find.byKey(const ValueKey('schedule-form-theme-field')),
          '신규 캠페인',
        );
        await tester.enterText(
          find.byKey(const ValueKey('schedule-form-title-field')),
          '지표 리포트 작성',
        );

        // Leave why empty -> inline validation error blocks submit
        final saveBtn = find.byKey(const ValueKey('schedule-form-save-btn'));
        await tester.ensureVisible(saveBtn);
        await tester.tap(saveBtn);
        await tester.pumpAndSettle();

        expect(find.text('왜 하는가를 입력해 주세요.'), findsOneWidget);
        expect(fake.postLog, isEmpty);

        // Fill why -> POST succeeds
        await tester.enterText(
          find.byKey(const ValueKey('schedule-form-why-field')),
          '주간 리뷰 회의 자료 준비',
        );
        await tester.ensureVisible(saveBtn);
        await tester.tap(saveBtn);
        await tester.pumpAndSettle();

        expect(fake.postLog.length, 1);
        expect(fake.postLog.single['theme'], '신규 캠페인');
        expect(fake.postLog.single['title'], '지표 리포트 작성');
        expect(fake.postLog.single['why'], '주간 리뷰 회의 자료 준비');
      },
    );

    testWidgets(
      'Horizontal Timeline renders bot lanes and cards with ZERO overflow on phone 390x844 (light) and tablet 900x700 (dark)',
      (tester) async {
        // 1) Phone 390x844 (light) -> defaults to cards, 1-tap switches to timeline
        await mountBoardWithSchedules(
          tester,
          size: const Size(390, 844),
          themeMode: ThemeMode.light,
        );
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('schedule-card-list')),
          findsOneWidget,
        );
        final tlBtn = find.byKey(const ValueKey('schedule-view-timeline-btn'));
        await tester.ensureVisible(tlBtn);
        await tester.tap(tlBtn);
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('schedule-timeline-view')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('schedule-timeline-bot-scout')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('schedule-timeline-bot-builder')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('schedule-timeline-card-1')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);

        // 2) Tablet 900x700 (dark) -> defaults directly to timeline!
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
        await mountBoardWithSchedules(
          tester,
          size: const Size(900, 700),
          themeMode: ThemeMode.dark,
        );
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('schedule-timeline-view')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('schedule-timeline-bot-scout')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('schedule-timeline-card-1')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'Zero RenderFlex overflow at 360x640 textScale 1.3 in both task and schedule modes (KO & EN)',
      (tester) async {
        for (final lang in const [AppLanguage.ko, AppLanguage.en]) {
          await mountBoardWithSchedules(
            tester,
            size: const Size(360, 640),
            textScale: 1.3,
            lang: lang,
          );
          expect(tester.takeException(), isNull);

          await tester.tap(
            find.byKey(const ValueKey('board-mode-schedule-btn')),
          );
          await tester.pumpAndSettle();
          expect(
            find.byKey(const ValueKey('bot-schedule-view')),
            findsOneWidget,
          );
          expect(tester.takeException(), isNull);
        }
      },
    );

    testWidgets(
      'Inspector sheet renders auto-wakeup history (formatted timestamp + count with tabularFigures) and unwoken fallback in KO & EN',
      (tester) async {
        final expectedLocal = DateTime.parse('2026-12-14T08:30:00Z').toLocal();
        String pad2(int n) => n.toString().padLeft(2, '0');
        final expectedStamp =
            '${expectedLocal.year}-${pad2(expectedLocal.month)}-${pad2(expectedLocal.day)} '
            '${pad2(expectedLocal.hour)}:${pad2(expectedLocal.minute)}';

        // 1) Korean locale: woken card #3 & unwoken card #1
        await mountBoardWithSchedules(
          tester,
          size: const Size(390, 844),
          lang: AppLanguage.ko,
        );
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        // Card #3 has wakeupCount: 2 & lastWakeupAt: 2026-12-14T08:30:00Z
        final card3 = find.byKey(const ValueKey('schedule-card-3'));
        await tester.ensureVisible(card3);
        await tester.tap(card3);
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('schedule-inspector-wakeup-row')),
          findsOneWidget,
        );
        expect(find.text('자동 깨우기'), findsOneWidget);
        final wokenTextWidget = tester.widget<Text>(
          find.byKey(const ValueKey('schedule-inspector-wakeup-value')),
        );
        expect(wokenTextWidget.data, contains(expectedStamp));
        expect(wokenTextWidget.data, contains('총 2회'));
        expect(
          wokenTextWidget.style?.fontFeatures,
          contains(const FontFeature.tabularFigures()),
        );

        // Close sheet and inspect unwoken card #1 (wakeupCount: 0)
        await tester.tap(find.byTooltip('닫기'));
        await tester.pumpAndSettle();

        final card1 = find.byKey(const ValueKey('schedule-card-1'));
        await tester.ensureVisible(card1);
        await tester.tap(card1);
        await tester.pumpAndSettle();

        expect(find.text('자동 깨우기'), findsOneWidget);
        final unwokenTextWidget = tester.widget<Text>(
          find.byKey(const ValueKey('schedule-inspector-wakeup-value')),
        );
        expect(unwokenTextWidget.data, '미발송');
        expect(tester.takeException(), isNull);

        // 2) English locale at 360x640 textScale 1.3 (zero overflow check)
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
        await mountBoardWithSchedules(
          tester,
          size: const Size(360, 640),
          textScale: 1.3,
          lang: AppLanguage.en,
        );
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        final enCard1 = find.byKey(const ValueKey('schedule-card-1'));
        await tester.ensureVisible(enCard1);
        await tester.tap(enCard1);
        await tester.pumpAndSettle();

        expect(find.text('Auto-wakeup'), findsOneWidget);
        final enUnwoken = tester.widget<Text>(
          find.byKey(const ValueKey('schedule-inspector-wakeup-value')),
        );
        expect(enUnwoken.data, 'None');
        expect(tester.takeException(), isNull);

        await tester.tap(find.byTooltip('Close'));
        await tester.pumpAndSettle();

        final enCard3 = find.byKey(const ValueKey('schedule-card-3'));
        await tester.scrollUntilVisible(
          enCard3,
          200,
          scrollable: find.descendant(
            of: find.byKey(const ValueKey('schedule-card-list')),
            matching: find.byType(Scrollable),
          ),
        );
        await tester.tap(enCard3);
        await tester.pumpAndSettle();

        expect(find.text('Auto-wakeup'), findsOneWidget);
        final enWoken = tester.widget<Text>(
          find.byKey(const ValueKey('schedule-inspector-wakeup-value')),
        );
        expect(enWoken.data, contains(expectedStamp));
        expect(enWoken.data, contains('2x'));
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'Compact mobile header <= 130dp on 390x844, single mode switch across widths, 48x48 FAB with unique heroTag, and >= 40dp toggle hit area',
      (tester) async {
        // 1) Phone 390x844
        await mountBoardWithSchedules(tester, size: const Size(390, 844));
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        // Mode switch buttons render exactly once
        expect(
          find.byKey(const ValueKey('board-mode-schedule-btn')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('board-mode-tasks-btn')),
          findsOneWidget,
        );

        // C7: Header height above schedule-card-list <= 130dp
        final headerHeight =
            tester
                .getTopLeft(find.byKey(const ValueKey('schedule-card-list')))
                .dy -
            tester
                .getTopLeft(find.byKey(const ValueKey('bot-schedule-view')))
                .dy;
        expect(headerHeight, lessThanOrEqualTo(130.0));

        // C8: View toggle segments >= 40dp tall
        expect(
          tester
              .getSize(find.byKey(const ValueKey('schedule-view-cards-btn')))
              .height,
          greaterThanOrEqualTo(40.0),
        );
        expect(
          tester
              .getSize(find.byKey(const ValueKey('schedule-view-timeline-btn')))
              .height,
          greaterThanOrEqualTo(40.0),
        );

        // C3: the unified header action is the only create control.
        expect(find.byType(Scaffold), findsOneWidget);
        expect(find.byType(FloatingActionButton), findsNothing);
        expect(find.byKey(const ValueKey('schedule-add-btn')), findsNothing);
        final addFinder = find.byKey(const ValueKey('board-new-task-btn'));
        expect(addFinder, findsOneWidget);
        final addSize = tester.getSize(addFinder);
        expect(addSize.width, greaterThanOrEqualTo(48.0));
        expect(addSize.height, greaterThanOrEqualTo(48.0));

        // 2) Wide 900x700: mode switch still renders exactly once
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
        await mountBoardWithSchedules(tester, size: const Size(900, 700));
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('board-mode-schedule-btn')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('board-mode-tasks-btn')),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'Filter bottom sheet toggles active-bots default, theme, search, badge count, reset, and empty-day timeline fallback',
      (tester) async {
        await mountBoardWithSchedules(
          tester,
          size: const Size(390, 844),
          extraBots: const [
            BotScheduleBotLane(
              id: 'hermes',
              name: 'paperwork 리드 Hermes Long Name',
              status: 'offline',
            ),
          ],
        );
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        // Switch to timeline: active-bots-only default hides 0-schedule hermes
        await tester.tap(
          find.byKey(const ValueKey('schedule-view-timeline-btn')),
        );
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('schedule-timeline-bot-scout')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('schedule-timeline-bot-builder')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('schedule-timeline-bot-hermes')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('schedule-filter-badge')),
          findsNothing,
        );

        // Open filter bottom sheet
        await tester.tap(
          find.byKey(const ValueKey('schedule-filter-sheet-btn')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('schedule-filter-sheet')),
          findsOneWidget,
        );

        // 1) Toggle active bots off -> hermes appears & badge = 1
        await tester.tap(
          find.byKey(const ValueKey('schedule-active-bots-only-chip')),
        );
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('schedule-timeline-bot-hermes')),
          findsOneWidget,
        );

        // 2) Select theme chip -> badge = 2
        await tester.tap(
          find.byKey(const ValueKey('schedule-theme-chip-Shipmas 해커톤')),
        );
        await tester.pumpAndSettle();

        // 3) Enter search query -> badge = 3
        await tester.enterText(
          find.byKey(const ValueKey('schedule-search-field')),
          'API Key',
        );
        await tester.pumpAndSettle();

        // Close sheet and verify badge shows 3
        await tester.tap(find.text('적용'));
        await tester.pumpAndSettle();
        final badgeText = tester.widget<Text>(
          find.descendant(
            of: find.byKey(const ValueKey('schedule-filter-badge')),
            matching: find.byType(Text),
          ),
        );
        expect(badgeText.data, '3');

        // Reopen sheet and tap Reset -> restores _onlyScheduledBots = true
        await tester.tap(
          find.byKey(const ValueKey('schedule-filter-sheet-btn')),
        );
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('schedule-filter-reset-btn')),
        );
        await tester.pumpAndSettle();
        await tester.tap(find.text('적용'));
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('schedule-filter-badge')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('schedule-timeline-bot-hermes')),
          findsNothing,
        );

        // C6: 0 schedules -> cards view keeps empty state, timeline falls back to all bots
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
        await mountBoardWithSchedules(
          tester,
          size: const Size(390, 844),
          emptySchedules: true,
        );
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('schedule-empty-state')),
          findsOneWidget,
        );

        await tester.tap(
          find.byKey(const ValueKey('schedule-view-timeline-btn')),
        );
        await tester.pumpAndSettle();

        expect(
          find.byKey(const ValueKey('schedule-timeline-view')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('schedule-timeline-bot-scout')),
          findsOneWidget,
        );
        expect(
          find.byKey(const ValueKey('schedule-timeline-bot-builder')),
          findsOneWidget,
        );
      },
    );

    testWidgets(
      'Timeline auto-scrolls to Now - 1h on entry and Today tap without fighting manual scroll',
      (tester) async {
        await mountBoardWithSchedules(tester, size: const Size(390, 844));
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        await tester.tap(
          find.byKey(const ValueKey('schedule-view-timeline-btn')),
        );
        await tester.pumpAndSettle();

        final hScroll = tester.widget<SingleChildScrollView>(
          find.byKey(const ValueKey('schedule-timeline-horizontal-scroll')),
        );
        final ctrl = hScroll.controller!;
        expect(ctrl.hasClients, isTrue);
        final initialOffset = ctrl.offset;
        expect(initialOffset, greaterThan(0.0));

        // Simulate user scroll to 120.0 -> unrelated rebuild must not fight it
        ctrl.jumpTo(120.0);
        await tester.pump();
        await tester.tap(
          find.byKey(const ValueKey('schedule-filter-sheet-btn')),
        );
        await tester.pumpAndSettle();
        await tester.tap(
          find.byKey(const ValueKey('schedule-status-chip-pending')),
        );
        await tester.pumpAndSettle();
        await tester.tap(find.text('적용'));
        await tester.pumpAndSettle();
        expect(ctrl.offset, closeTo(120.0, 0.5));

        // Navigate away from today so schedule-date-today-btn appears, then tap Today
        expect(
          find.byKey(const ValueKey('schedule-date-today-btn')),
          findsNothing,
        );
        await tester.tap(find.byKey(const ValueKey('schedule-date-next-btn')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('schedule-date-today-btn')),
          findsOneWidget,
        );
        await tester.tap(find.byKey(const ValueKey('schedule-date-today-btn')));
        await tester.pumpAndSettle();
        expect(ctrl.offset, greaterThan(1000.0));
      },
    );

    testWidgets(
      'Zero RenderFlex overflow in Timeline and Filter sheet at 360x640 textScale 1.3 (KO & EN, Light & Dark)',
      (tester) async {
        for (final lang in const [AppLanguage.ko, AppLanguage.en]) {
          for (final themeMode in const [ThemeMode.light, ThemeMode.dark]) {
            await tester.pumpWidget(const SizedBox.shrink());
            await tester.pump();
            await mountBoardWithSchedules(
              tester,
              size: const Size(360, 640),
              textScale: 1.3,
              lang: lang,
              themeMode: themeMode,
              extraBots: const [
                BotScheduleBotLane(
                  id: 'paperwork',
                  name: 'paperwork 리드',
                  status: 'online',
                ),
              ],
            );
            expect(tester.takeException(), isNull);

            await tester.tap(
              find.byKey(const ValueKey('board-mode-schedule-btn')),
            );
            await tester.pumpAndSettle();
            expect(
              find.byKey(const ValueKey('schedule-card-list')),
              findsOneWidget,
            );
            expect(tester.takeException(), isNull);

            await tester.tap(
              find.byKey(const ValueKey('schedule-view-timeline-btn')),
            );
            await tester.pumpAndSettle();
            expect(
              find.byKey(const ValueKey('schedule-timeline-view')),
              findsOneWidget,
            );
            expect(
              find.byKey(const ValueKey('schedule-timeline-card-1')),
              findsOneWidget,
            );
            expect(tester.takeException(), isNull);

            await tester.tap(
              find.byKey(const ValueKey('schedule-filter-sheet-btn')),
            );
            await tester.pumpAndSettle();
            expect(
              find.byKey(const ValueKey('schedule-filter-sheet')),
              findsOneWidget,
            );
            expect(tester.takeException(), isNull);
          }
        }
      },
    );

    testWidgets(
      'Style 02 Chamfered Bot Module renders _ChamferCardPainter and _ChamferCardClipper on both agenda & timeline cards with cardHeight = 64',
      (tester) async {
        // 1) Agenda view (phone 390x844 Light)
        await mountBoardWithSchedules(
          tester,
          size: const Size(390, 844),
          themeMode: ThemeMode.light,
        );
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        final agendaChamfer1 = find.byKey(
          const ValueKey('schedule-card-chamfer-1'),
        );
        expect(agendaChamfer1, findsOneWidget);
        final agendaPaint = tester.widget<CustomPaint>(agendaChamfer1);
        expect(
          agendaPaint.painter.runtimeType.toString(),
          '_ChamferCardPainter',
        );
        expect(
          agendaPaint.foregroundPainter.runtimeType.toString(),
          '_ChamferCardPainter',
        );
        expect(
          find.descendant(
            of: agendaChamfer1,
            matching: find.byWidgetPredicate(
              (w) =>
                  w is ClipPath &&
                  w.clipper.runtimeType.toString() == '_ChamferCardClipper',
            ),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: agendaChamfer1,
            matching: find.byKey(const ValueKey('schedule-card-1')),
          ),
          findsOneWidget,
        );

        // Tap chamfered agenda card -> inspector opens cleanly
        await tester.tap(find.byKey(const ValueKey('schedule-card-1')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('schedule-inspector-sheet')),
          findsOneWidget,
        );
        await tester.tap(find.byTooltip('닫기'));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);

        // 2) Timeline view (phone 390x844 Light + tablet 900x700 Dark)
        await tester.tap(
          find.byKey(const ValueKey('schedule-view-timeline-btn')),
        );
        await tester.pumpAndSettle();

        final timelineChamfer1 = find.byKey(
          const ValueKey('schedule-timeline-chamfer-1'),
        );
        expect(timelineChamfer1, findsOneWidget);
        final timelinePaint = tester.widget<CustomPaint>(timelineChamfer1);
        expect(
          timelinePaint.painter.runtimeType.toString(),
          '_ChamferCardPainter',
        );
        expect(
          timelinePaint.foregroundPainter.runtimeType.toString(),
          '_ChamferCardPainter',
        );
        expect(
          find.descendant(
            of: timelineChamfer1,
            matching: find.byWidgetPredicate(
              (w) =>
                  w is ClipPath &&
                  w.clipper.runtimeType.toString() == '_ChamferCardClipper',
            ),
          ),
          findsOneWidget,
        );
        expect(tester.getSize(timelineChamfer1).height, 64.0);
        expect(
          find.descendant(
            of: timelineChamfer1,
            matching: find.byKey(const ValueKey('schedule-timeline-card-1')),
          ),
          findsOneWidget,
        );
        expect(tester.takeException(), isNull);

        // 3) Dark mode tablet 900x700 timeline renders all 4 status chamfer cards
        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
        await mountBoardWithSchedules(
          tester,
          size: const Size(900, 700),
          themeMode: ThemeMode.dark,
        );
        await tester.tap(find.byKey(const ValueKey('board-mode-schedule-btn')));
        await tester.pumpAndSettle();

        for (final id in const [1, 2, 3, 4]) {
          final finder = find.byKey(ValueKey('schedule-timeline-chamfer-$id'));
          expect(finder, findsOneWidget);
          final paint = tester.widget<CustomPaint>(finder);
          expect(paint.painter.runtimeType.toString(), '_ChamferCardPainter');
          expect(
            paint.foregroundPainter.runtimeType.toString(),
            '_ChamferCardPainter',
          );
          expect(tester.getSize(finder).height, 64.0);
        }
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'Chamfered agenda & timeline cards have ZERO RenderFlex overflow at 360x640 textScale 1.3 across KO & EN and Light & Dark',
      (tester) async {
        for (final lang in const [AppLanguage.ko, AppLanguage.en]) {
          for (final themeMode in const [ThemeMode.light, ThemeMode.dark]) {
            await tester.pumpWidget(const SizedBox.shrink());
            await tester.pump();
            await mountBoardWithSchedules(
              tester,
              size: const Size(360, 640),
              textScale: 1.3,
              lang: lang,
              themeMode: themeMode,
            );
            expect(tester.takeException(), isNull);

            await tester.tap(
              find.byKey(const ValueKey('board-mode-schedule-btn')),
            );
            await tester.pumpAndSettle();

            final cardListScrollable = find.descendant(
              of: find.byKey(const ValueKey('schedule-card-list')),
              matching: find.byType(Scrollable),
            );
            for (final id in const [1, 2, 3, 4]) {
              final chamferCard = find.byKey(
                ValueKey('schedule-card-chamfer-$id'),
              );
              await tester.scrollUntilVisible(
                chamferCard,
                160,
                scrollable: cardListScrollable,
              );
              await tester.pumpAndSettle();
              expect(chamferCard, findsOneWidget);
              final cp = tester.widget<CustomPaint>(chamferCard);
              expect(cp.painter.runtimeType.toString(), '_ChamferCardPainter');
              expect(tester.takeException(), isNull);
            }

            await tester.tap(
              find.byKey(const ValueKey('schedule-view-timeline-btn')),
            );
            await tester.pumpAndSettle();

            for (final id in const [1, 2, 3, 4]) {
              final tlChamfer = find.byKey(
                ValueKey('schedule-timeline-chamfer-$id'),
              );
              expect(tlChamfer, findsOneWidget);
              final cp = tester.widget<CustomPaint>(tlChamfer);
              expect(cp.painter.runtimeType.toString(), '_ChamferCardPainter');
              expect(tester.getSize(tlChamfer).height, 64.0);
            }
            expect(tester.takeException(), isNull);
          }
        }
      },
    );
  });
}
