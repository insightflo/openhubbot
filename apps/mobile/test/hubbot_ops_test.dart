import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/screens/chat_room_screen.dart';
import 'package:peers_bridge_mobile/screens/chats_tab.dart';
import 'package:peers_bridge_mobile/screens/hubbot_ops_sheet.dart';
import 'package:peers_bridge_mobile/screens/hubbot_settings_sheet.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

Map<String, dynamic> _hubBotPayload({bool includeOpsFields = true}) =>
    <String, dynamic>{
      'id': 'hubbot',
      'name': 'hubbot',
      'display_name': '허브봇',
      'kind': 'hubbot',
      'is_builtin': true,
      'status': 'online',
      'online': true,
      'room_id': 'direct:hubbot',
      'activity': 'idle',
      'activity_detail': '',
      'summary': '내 봇·업무·설정을 안내하는 기본 내장 AI',
      'mode': 'autonomous',
      'provider': 'chatgpt-sub',
      'auth_type': 'subscription',
      'model': 'gpt-5.2',
      'configured': true,
      'confirm_before_action': true,
      'auto_welcome': true,
      'avatar_id': 'spark',
      'avatar_color': 'teal',
      if (includeOpsFields) ...<String, dynamic>{
        'proactive_watchdog': true,
        'stall_threshold_minutes': 25,
        'needs_you_count': 3,
        'active_memories_count': 2,
        'running_missions_count': 1,
      },
      'last_message': {
        'id': 7,
        'from_id': 'hubbot',
        'text': '안녕하세요! 허브봇입니다.',
        'created_at': '2026-12-08T01:00:00Z',
      },
    };

Map<String, dynamic> _configPayload() => <String, dynamic>{
  'configured': true,
  'mode': 'autonomous',
  'provider': 'chatgpt-sub',
  'auth_type': 'subscription',
  'model': 'gpt-5.2',
  'base_url': '',
  'api_key_set': false,
  'api_key_hint': '',
  'confirm_before_action': true,
  'auto_welcome': true,
  'proactive_watchdog': true,
  'stall_threshold_minutes': 25,
  'system_prompt': '간결하게 안내합니다.',
  'providers': [
    {'id': 'chatgpt-sub', 'label': 'ChatGPT 구독', 'auth_type': 'subscription'},
    {'id': 'openai', 'label': 'OpenAI', 'auth_type': 'api_key'},
  ],
  'cli_status': [
    {'id': 'claude', 'label': 'Claude Code CLI', 'installed': true},
  ],
};

/// Canonical broker briefing payload (`GET /hubbot/briefing`).
Map<String, dynamic> _briefingPayload() => <String, dynamic>{
  'ok': true,
  'briefing': <String, dynamic>{
    'generated_at': '2026-12-08T03:00:00Z',
    'summary': '결제 승인 2건과 멈춘 작업 1건이 있습니다.',
    'needs_you_count': 3,
    'pending_approvals': [
      {
        'id': 11,
        'title': '결제 승인: 호스팅 비용',
        'summary': '결제 승인: 호스팅 비용',
        'peer_id': 'codex',
        'peer_name': 'Codex',
        'room_id': 'task:99',
        'age_minutes': 12,
      },
      '배포 승인: 프로덕션',
    ],
    'stalled_tasks': [
      {
        'id': 77,
        'title': '알림 정리 작업',
        'summary': '알림 정리 작업이 25분째 멈춤',
        'assignee_names': ['codex'],
        'idle_minutes': 25,
      },
    ],
    'degraded_bots': ['codex 응답 저하'],
    'idle_bots': ['grok 대기 중'],
    'ops_watch_count': 2,
    'mode': 'autonomous',
    'proactive_watchdog': true,
    'stall_threshold_minutes': 25,
  },
};

class _FakeHub {
  _FakeHub({this.briefingOverride});
  final Map<String, dynamic>? briefingOverride;
  final List<StreamController<List<int>>> _sse = [];
  final List<http.Request> requests = [];
  final List<Map<String, dynamic>> configPuts = [];
  final List<Map<String, dynamic>> memoryPosts = [];
  final List<Map<String, dynamic>> missionPosts = [];
  final List<String> calls = [];

  final List<Map<String, dynamic>> memories = <Map<String, dynamic>>[
    {
      'id': 1,
      'title': '승인 기준',
      'content': '10만원 이상 결제는 사람이 승인한다.',
      'active': true,
    },
  ];
  final List<Map<String, dynamic>> missions = <Map<String, dynamic>>[
    {
      'id': 1,
      'goal': '이번 주 봇 알림 정리',
      'status': 'planned',
      'summary': '쌓인 알림을 분류합니다.',
      'steps': [
        {'index': 0, 'title': '알림 수집', 'status': 'done'},
        {'index': 1, 'title': '중요도 분류', 'status': 'pending'},
        {'index': 2, 'title': '정리 결과 보고', 'status': 'pending'},
      ],
    },
  ];
  int _nextMemoryId = 2;
  int _nextMissionId = 2;
  int _nextMessageId = 100;

  http.StreamedResponse _json(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
      final rawBody = await bodyStream.bytesToString();
      Map<String, dynamic> body = const {};
      if (rawBody.trim().isNotEmpty) {
        try {
          final decoded = jsonDecode(rawBody);
          if (decoded is Map<String, dynamic>) body = decoded;
        } catch (_) {}
      }
      requests.add(http.Request(req.method, req.url)..body = rawBody);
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
        return _json({
          'peers': [
            {'id': 'me1', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
          ],
          'recent_messages': const [],
          'rooms': const [],
          'tasks': const [],
          'task_counts': const {},
          'hubbot': _hubBotPayload(),
        });
      }

      if (p == '/api/messages' && req.method == 'GET') {
        return _json({'messages': const [], 'has_more': false});
      }
      if (p == '/api/messages' && req.method == 'POST') {
        return _json({'ok': true, 'id': _nextMessageId++});
      }

      if (p == '/hubbot/welcome' && req.method == 'POST') {
        return _json({'ok': true, 'seeded': true});
      }

      if (p == '/hubbot/config') {
        if (req.method == 'GET') return _json(_configPayload());
        if (req.method == 'PUT') {
          configPuts.add(body);
          return _json({..._configPayload(), ...body});
        }
        if (req.method == 'DELETE') {
          return _json({'configured': false, 'mode': 'builtin_stage1'});
        }
      }

      if (p == '/hubbot/briefing' && req.method == 'GET') {
        return _json(briefingOverride ?? _briefingPayload());
      }
      if (p == '/hubbot/watchdog/scan' && req.method == 'POST') {
        return _json({
          ...(briefingOverride ?? _briefingPayload()),
          'posted_to_chat': body['post_to_chat'] == true,
          'force': body['force'] == true,
        });
      }

      if (p == '/hubbot/memories' && req.method == 'GET') {
        return _json({'memories': memories});
      }
      if (p == '/hubbot/memories' && req.method == 'POST') {
        memoryPosts.add(body);
        final memory = {
          'id': _nextMemoryId++,
          'title': body['title'] ?? '',
          'content': body['content'] ?? '',
          'active': true,
        };
        memories.add(memory);
        return _json({'ok': true, 'memory': memory});
      }
      if (p.startsWith('/hubbot/memories/') && req.method == 'PATCH') {
        final id = int.tryParse(p.split('/').last) ?? 0;
        final index = memories.indexWhere((m) => m['id'] == id);
        if (index < 0) return _json({'error': 'not found'}, 404);
        memories[index] = {...memories[index], ...body};
        return _json({'ok': true, 'memory': memories[index]});
      }
      if (p.startsWith('/hubbot/memories/') && req.method == 'DELETE') {
        final id = int.tryParse(p.split('/').last) ?? 0;
        memories.removeWhere((m) => m['id'] == id);
        return _json({'ok': true});
      }

      if (p == '/hubbot/missions' && req.method == 'GET') {
        return _json({'missions': missions});
      }
      if (p == '/hubbot/missions' && req.method == 'POST') {
        missionPosts.add(body);
        final mission = {
          'id': _nextMissionId++,
          'goal': body['goal'] ?? '',
          'status': 'planned',
          'summary': '허브봇이 단계별 계획을 세웠습니다.',
          'steps': [
            {'index': 0, 'title': '현재 상태 확인', 'status': 'pending'},
            {'index': 1, 'title': '작업 실행', 'status': 'pending'},
          ],
        };
        missions.insert(0, mission);
        return _json({'ok': true, 'mission': mission});
      }
      if (p.startsWith('/hubbot/missions/') && req.method == 'POST') {
        final parts = p.split('/');
        final id = int.tryParse(parts[parts.length - 2]) ?? 0;
        final action = parts.last;
        final index = missions.indexWhere((m) => m['id'] == id);
        if (index < 0) return _json({'error': 'not found'}, 404);
        missions[index] = {
          ...missions[index],
          'status': action == 'launch' ? 'running' : 'cancelled',
        };
        return _json({'ok': true, 'mission': missions[index]});
      }

      if (p == '/api/version') {
        return _json({
          'server_version': kAppVersion,
          'app_version': kAppVersion,
          'update_available': false,
        });
      }
      if (p == '/api/voice/config') return _json({'livekit_enabled': false});
      if (p == '/api/telephony/config') return _json({'enabled': false});
      if (p == '/api/peers') return _json({'peers': const []});
      if (p == '/health') return _json({'status': 'ok'});

      return _json(const {});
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

Future<HubController> _createController(_FakeHub fake) async {
  SharedPreferences.setMockInitialValues({});
  final controller = HubController(
    enableNotifications: false,
    reconnectDelays: const [Duration(milliseconds: 20)],
    maxReconnectAttempts: 1,
    clientFactory: fake.buildClient,
  );
  await controller.init();
  await controller.addAndActivateHub(
    name: 'HubBot Ops Hub',
    url: 'https://hub.example.test',
    token: 'tok',
  );
  return controller;
}

Widget _scaledApp(Widget child) => MaterialApp(
  theme: buildLightTheme(),
  home: MediaQuery(
    data: const MediaQueryData(
      size: Size(360, 640),
      textScaler: TextScaler.linear(1.3),
    ),
    child: Scaffold(body: child),
  ),
);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('HubBot ops models', () {
    test('HubBotBriefing parses the canonical briefing payload', () {
      final briefing = HubBotBriefing.fromJson(_briefingPayload());
      expect(briefing.summary, contains('결제 승인'));
      expect(briefing.needsYouCount, 3);
      expect(briefing.pendingApprovals, hasLength(2));
      expect(briefing.pendingApprovals.first, '결제 승인: 호스팅 비용');
      expect(briefing.stalledTasks.single, contains('멈춤'));
      expect(briefing.degradedBots.single, contains('codex'));
      expect(briefing.idleBots.single, contains('grok'));
      expect(briefing.proactiveWatchdog, isTrue);
      expect(briefing.stallThresholdMinutes, 25);
      expect(briefing.isEmpty, isFalse);
    });

    test('HubBotBriefing tolerates an older hub omitting every field', () {
      final briefing = HubBotBriefing.fromJson(const {});
      expect(briefing.needsYouCount, 0);
      expect(briefing.proactiveWatchdog, isTrue);
      expect(briefing.stallThresholdMinutes, 15);
      expect(briefing.isEmpty, isTrue);
    });

    test('HubBotBriefing parses structured approval & stalled-task items', () {
      final briefing = HubBotBriefing.fromJson(_briefingPayload());
      expect(briefing.mode, 'autonomous');
      expect(briefing.isAutonomous, isTrue);
      expect(briefing.opsWatchCount, 2);

      expect(briefing.approvalItems, hasLength(1));
      final approval = briefing.approvalItems.single;
      expect(approval.id, 11);
      expect(approval.title, '결제 승인: 호스팅 비용');
      expect(approval.peerName, 'Codex');
      expect(approval.ageMinutes, 12);
      expect(approval.targetRoomId, 'task:99');

      expect(briefing.stalledTaskItems, hasLength(1));
      final stalled = briefing.stalledTaskItems.single;
      expect(stalled.id, 77);
      expect(stalled.assigneeNames, ['codex']);
      expect(stalled.idleMinutes, 25);
      expect(stalled.targetRoomId, 'task:77');
    });

    test('approval targetRoomId falls back direct:<peerId> then all', () {
      expect(
        HubBotBriefingApproval.fromJson({
          'id': 1,
          'title': 'x',
          'room_id': '  ',
          'peer_id': 'codex',
        }).targetRoomId,
        'direct:codex',
      );
      expect(
        HubBotBriefingApproval.fromJson({
          'id': 2,
          'title': 'x',
          'source_room_id': '',
          'peer_id': '  ',
        }).targetRoomId,
        'all',
      );
      expect(
        HubBotBriefingStalledTask.fromJson({
          'id': 5,
          'title': 'x',
          'source_room_id': '  ',
        }).targetRoomId,
        'task:5',
      );
      expect(
        HubBotBriefingStalledTask.fromJson({
          'title': 'x',
          'room_id': '',
        }).targetRoomId,
        '',
      );
    });

    test('ops_watch_count derives from stalled + degraded when omitted', () {
      final briefing = HubBotBriefing.fromJson({
        'briefing': {
          'stalled_tasks': [
            {'id': 1, 'title': 'a'},
          ],
          'degraded_bots': ['b', 'c'],
        },
      });
      expect(briefing.opsWatchCount, 3);
      expect(briefing.mode, '');
      expect(briefing.isAutonomous, isTrue);
    });

    test('HubBotMemory parses canonical list and tolerates garbage', () {
      final memories = HubBotMemory.parseAll([
        {
          'id': 4,
          'title': '승인 기준',
          'content': '10만원 이상은 사람이 승인',
          'active': true,
        },
        {'id': '5', 'rule': '항상 한국어로', 'active': 'weird'},
        'not-a-map',
      ]);
      expect(memories, hasLength(2));
      expect(memories.first.id, 4);
      expect(memories.first.active, isTrue);
      expect(memories.last.id, 5);
      expect(memories.last.content, '항상 한국어로');
      expect(memories.last.active, isTrue);
      expect(HubBotMemory.parseAll(null), isEmpty);
    });

    test('HubBotMission and HubBotMissionStep parse canonical missions', () {
      final missions = HubBotMission.parseAll([
        {
          'id': 9,
          'goal': '알림 정리',
          'status': 'running',
          'steps': [
            {'index': 0, 'title': '수집', 'status': 'done'},
            {'index': 1, 'title': '분류', 'status': 'running'},
            '보고',
          ],
        },
      ]);
      expect(missions, hasLength(1));
      final mission = missions.single;
      expect(mission.id, 9);
      expect(mission.label, '알림 정리');
      expect(mission.isRunning, isTrue);
      expect(mission.steps, hasLength(3));
      expect(mission.steps.first.isDone, isTrue);
      expect(mission.steps[1].isActive, isTrue);
      expect(mission.completedSteps, 1);
      expect(mission.progress, closeTo(1 / 3, 0.001));
      expect(mission.canLaunch, isFalse);
      expect(mission.canCancel, isTrue);
      expect(HubBotMission.parseAll('nope'), isEmpty);
    });

    test('snapshot.hubbot additive ops fields parse cleanly', () {
      final snapshot = HubSnapshot.fromJson({
        'peers': const [],
        'recent_messages': const [],
        'rooms': const [],
        'tasks': const [],
        'task_counts': const {},
        'hubbot': _hubBotPayload(),
      });
      final hubbot = snapshot.hubbot!;
      expect(hubbot.needsYouCount, 3);
      expect(hubbot.activeMemoriesCount, 2);
      expect(hubbot.runningMissionsCount, 1);
      expect(hubbot.proactiveWatchdog, isTrue);
      expect(hubbot.stallThresholdMinutes, 25);
      expect(hubbot.needsYou, isTrue);
    });

    test('older hub omitting the additive ops fields uses safe defaults', () {
      final snapshot = HubSnapshot.fromJson({
        'peers': const [],
        'recent_messages': const [],
        'rooms': const [],
        'tasks': const [],
        'task_counts': const {},
        'hubbot': _hubBotPayload(includeOpsFields: false),
      });
      final hubbot = snapshot.hubbot!;
      expect(hubbot.needsYouCount, 0);
      expect(hubbot.activeMemoriesCount, 0);
      expect(hubbot.runningMissionsCount, 0);
      expect(hubbot.proactiveWatchdog, isTrue);
      expect(hubbot.stallThresholdMinutes, 15);
      expect(hubbot.needsYou, isFalse);
    });

    test('HubBotConfig exposes the additive watchdog fields defensively', () {
      final cfg = HubBotConfig.fromJson(_configPayload());
      expect(cfg.proactiveWatchdog, isTrue);
      expect(cfg.stallThresholdMinutes, 25);

      final older = HubBotConfig.fromJson({'mode': 'builtin_stage1'});
      expect(older.proactiveWatchdog, isTrue);
      expect(older.stallThresholdMinutes, 15);
    });
  });

  group('HubApiClient HubBot ops endpoints', () {
    test('non-/api -> /api 404 fallback works for briefing, memories, '
        'missions', () async {
      final calls = <String>[];
      final mock = MockClient((req) async {
        calls.add('${req.method} ${req.url.path}');
        if (!req.url.path.startsWith('/api/')) {
          return http.Response(
            '{}',
            404,
            headers: {'content-type': 'application/json'},
          );
        }
        final p = req.url.path;
        if (p == '/api/hubbot/briefing') {
          return http.Response(
            jsonEncode(_briefingPayload()),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (p == '/api/hubbot/memories') {
          return http.Response(
            jsonEncode({
              'memories': [
                {'id': 1, 'title': '승인', 'content': '10만원', 'active': true},
              ],
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        if (p == '/api/hubbot/missions') {
          return http.Response(
            jsonEncode({
              'missions': [
                {'id': 1, 'goal': '정리', 'status': 'planned'},
              ],
            }),
            200,
            headers: {'content-type': 'application/json'},
          );
        }
        return http.Response('{}', 200);
      });
      final client = HubApiClient(
        baseUrl: 'https://hub.example.test',
        token: 'tok',
        httpClient: mock,
      );

      final briefing = await client.fetchHubBotBriefing();
      expect(briefing.needsYouCount, 3);
      final memories = await client.fetchHubBotMemories();
      expect(memories.single.title, '승인');
      final missions = await client.fetchHubBotMissions();
      expect(missions.single.goal, '정리');
      expect(calls, [
        'GET /hubbot/briefing',
        'GET /api/hubbot/briefing',
        'GET /hubbot/memories',
        'GET /api/hubbot/memories',
        'GET /hubbot/missions',
        'GET /api/hubbot/missions',
      ]);
    });

    test('401/403 NEVER fall back to /api for the ops endpoints', () async {
      for (final status in [401, 403]) {
        for (final path in ['briefing', 'memories', 'missions']) {
          final calls = <String>[];
          final mock = MockClient((req) async {
            calls.add('${req.method} ${req.url.path}');
            return http.Response(
              jsonEncode({'message': 'auth required'}),
              status,
              headers: {'content-type': 'application/json'},
            );
          });
          final client = HubApiClient(
            baseUrl: 'https://hub.example.test',
            token: 'tok',
            httpClient: mock,
          );

          Future<Object?> call() async {
            return switch (path) {
              'briefing' => client.fetchHubBotBriefing(),
              'memories' => client.fetchHubBotMemories(),
              _ => client.fetchHubBotMissions(),
            };
          }

          await expectLater(
            call(),
            throwsA(
              isA<HubApiException>()
                  .having((e) => e.statusCode, 'statusCode', status)
                  .having((e) => e.isAuthGate, 'isAuthGate', isTrue),
            ),
          );
          expect(
            calls,
            ['GET /hubbot/$path'],
            reason: 'HTTP $status on $path must never retry /api',
          );
        }
      }
    });
  });

  group('ChatsTab 확인 N pill', () {
    testWidgets('shows the warning pill when needsYouCount > 0', (tester) async {
      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(
        MaterialApp(
          theme: buildLightTheme(),
          home: ChatsTab(controller: controller),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 50));

      expect(
        find.byKey(const ValueKey('chats-hubbot-needs-you-pill')),
        findsOneWidget,
      );
      expect(find.text('확인 3'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

  });

  group('ChatRoomScreen direct:hubbot ops', () {
    testWidgets('shows the Needs You banner and ops AppBar button', (
      tester,
    ) async {
      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(
        MaterialApp(
          theme: buildLightTheme(),
          home: ChatRoomScreen(controller: controller, roomId: 'direct:hubbot'),
        ),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));

      expect(
        find.byKey(const ValueKey('chat-hubbot-needs-you-banner')),
        findsOneWidget,
      );
      expect(find.byKey(const ValueKey('chat-hubbot-scan-btn')), findsOneWidget);
      // Header diet: the ops board now lives inside the single ⋮ overflow menu
      // instead of a dedicated 2nd AppBar button.
      await tester.tap(find.byKey(const ValueKey('chat-room-menu-btn')));
      await tester.pumpAndSettle();
      expect(
        find.byKey(const ValueKey('chat-hubbot-ops-btn')),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
    });
  });

  group('HubBotOpsSheet', () {
    testWidgets('switches all three tabs, adds a rule and launches a mission '
        'with 0 overflow at 360x640 @ 1.3x', (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(
        _scaledApp(HubBotOpsSheet(controller: controller)),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));

      // 확인 필요 tab.
      expect(find.byKey(const ValueKey('hubbot-ops-sheet')), findsOneWidget);
      expect(
        find.byKey(const ValueKey('hubbot-ops-pane-needs-you')),
        findsOneWidget,
      );
      expect(find.textContaining('확인 필요'), findsWidgets);
      expect(find.byKey(const ValueKey('hubbot-ops-scan-btn')), findsOneWidget);
      expect(tester.takeException(), isNull);

      final scanBtn = find.byKey(const ValueKey('hubbot-ops-scan-btn'));
      await tester.ensureVisible(scanBtn);
      await tester.pump();
      await tester.tap(scanBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(
        fake.calls.where((c) => c == 'POST /hubbot/watchdog/scan'),
        hasLength(1),
      );
      expect(tester.takeException(), isNull);

      // 공유 규칙 tab.
      await tester.tap(find.text('공유 규칙').first);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(
        find.byKey(const ValueKey('hubbot-ops-pane-memories')),
        findsOneWidget,
      );
      // List-first: the create form is hidden until the CTA is tapped.
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-title')),
        findsNothing,
      );
      final memoryNewBtn = find.byKey(
        const ValueKey('hubbot-ops-memory-new-btn'),
      );
      expect(memoryNewBtn, findsOneWidget);
      await tester.ensureVisible(memoryNewBtn);
      await tester.tap(memoryNewBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-title')),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);

      await tester.enterText(
        find.byKey(const ValueKey('hubbot-ops-memory-title')),
        '배포 규칙',
      );
      await tester.enterText(
        find.byKey(const ValueKey('hubbot-ops-memory-content')),
        '금요일 배포는 사람이 승인한다.',
      );
      await tester.pump();
      final memoryAddBtn = find.byKey(
        const ValueKey('hubbot-ops-memory-add-btn'),
      );
      await tester.ensureVisible(memoryAddBtn);
      await tester.tap(memoryAddBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));
      expect(fake.memoryPosts, hasLength(1));
      expect(fake.memoryPosts.single['title'], '배포 규칙');
      expect(fake.memoryPosts.single['content'], '금요일 배포는 사람이 승인한다.');
      expect(find.text('배포 규칙'), findsOneWidget);
      // Returned to the list with a top-level confirmation banner.
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-title')),
        findsNothing,
      );
      expect(find.byKey(const ValueKey('hubbot-ops-feedback')), findsOneWidget);
      expect(tester.takeException(), isNull);

      // 미션 tab.
      await tester.tap(find.text('미션').first);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(
        find.byKey(const ValueKey('hubbot-ops-pane-missions')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-goal')),
        findsNothing,
      );
      final missionNewBtn = find.byKey(
        const ValueKey('hubbot-ops-mission-new-btn'),
      );
      expect(missionNewBtn, findsOneWidget);
      await tester.ensureVisible(missionNewBtn);
      await tester.tap(missionNewBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-goal')),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);

      await tester.enterText(
        find.byKey(const ValueKey('hubbot-ops-mission-goal')),
        '오래된 알림 정리',
      );
      await tester.pump();
      final missionCreateBtn = find.byKey(
        const ValueKey('hubbot-ops-mission-create-btn'),
      );
      await tester.ensureVisible(missionCreateBtn);
      await tester.tap(missionCreateBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));
      expect(fake.missionPosts, hasLength(1));
      expect(fake.missionPosts.single['goal'], '오래된 알림 정리');
      expect(find.text('오래된 알림 정리'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-goal')),
        findsNothing,
      );
      expect(tester.takeException(), isNull);

      final launchBtn = find.byKey(
        const ValueKey('hubbot-ops-mission-launch-2'),
      );
      await tester.ensureVisible(launchBtn);
      await tester.pump();
      await tester.tap(launchBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));
      expect(
        fake.calls.where((c) => c == 'POST /hubbot/missions/2/launch'),
        hasLength(1),
      );
      expect(controller.hubBotMissions.first.isRunning, isTrue);
      expect(tester.takeException(), isNull);
    });
  });

  group('HubBotOpsSheet list-first drill-down', () {
    Future<(HubController, _FakeHub)> openAtPhone(WidgetTester tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });
      await tester.pumpWidget(
        _scaledApp(HubBotOpsSheet(controller: controller)),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      return (controller, fake);
    }

    Future<void> tapKey(WidgetTester tester, String key) async {
      final finder = find.byKey(ValueKey(key));
      await tester.ensureVisible(finder);
      await tester.pump();
      await tester.tap(finder);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
    }

    testWidgets('hides inline forms until + new is tapped and back returns '
        'to the list without closing the sheet', (tester) async {
      await openAtPhone(tester);

      // 공유 규칙
      await tapKey(tester, 'hubbot-ops-tab-memories');
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-form')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-title')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-new-btn')),
        findsOneWidget,
      );
      await tapKey(tester, 'hubbot-ops-memory-new-btn');
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-form')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-title')),
        findsOneWidget,
      );
      await tapKey(tester, 'hubbot-ops-drill-back');
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-form')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-new-btn')),
        findsOneWidget,
      );
      expect(find.byType(HubBotOpsSheet), findsOneWidget);

      // 루틴
      await tapKey(tester, 'hubbot-ops-tab-routines');
      expect(
        find.byKey(const ValueKey('hubbot-routine-create-card')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-routine-title-field')),
        findsNothing,
      );
      await tapKey(tester, 'hubbot-ops-routine-new-btn');
      expect(
        find.byKey(const ValueKey('hubbot-routine-create-card')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-routine-title-field')),
        findsOneWidget,
      );
      await tapKey(tester, 'hubbot-ops-drill-back');
      expect(
        find.byKey(const ValueKey('hubbot-routine-create-card')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-routine-new-btn')),
        findsOneWidget,
      );
      expect(find.byType(HubBotOpsSheet), findsOneWidget);

      // 미션
      await tapKey(tester, 'hubbot-ops-tab-missions');
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-form')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-goal')),
        findsNothing,
      );
      await tapKey(tester, 'hubbot-ops-mission-new-btn');
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-form')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-goal')),
        findsOneWidget,
      );
      await tapKey(tester, 'hubbot-ops-drill-back');
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-form')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-new-btn')),
        findsOneWidget,
      );
      expect(find.byType(HubBotOpsSheet), findsOneWidget);

      // All existing tab keys stay intact.
      for (final key in <String>[
        'hubbot-ops-tab-needs-you',
        'hubbot-ops-tab-memories',
        'hubbot-ops-tab-routines',
        'hubbot-ops-tab-missions',
        'hubbot-ops-tab-jobs',
      ]) {
        expect(find.byKey(ValueKey(key)), findsOneWidget);
      }
      expect(tester.takeException(), isNull);
    });

    testWidgets('edit on an existing shared rule drills down and saves', (
      tester,
    ) async {
      final (_, fake) = await openAtPhone(tester);
      await tapKey(tester, 'hubbot-ops-tab-memories');

      await tapKey(tester, 'hubbot-ops-memory-edit-1');
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-form')),
        findsOneWidget,
      );
      final titleField = find.byKey(const ValueKey('hubbot-ops-memory-title'));
      expect(tester.widget<TextField>(titleField).controller?.text, '승인 기준');

      await tester.enterText(titleField, '승인 기준 수정');
      await tester.pump();
      final saveBtn = find.byKey(const ValueKey('hubbot-ops-memory-add-btn'));
      await tester.ensureVisible(saveBtn);
      await tester.tap(saveBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));

      expect(fake.memories.first['title'], '승인 기준 수정');
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-form')),
        findsNothing,
      );
      expect(find.byKey(const ValueKey('hubbot-ops-feedback')), findsOneWidget);
      expect(find.textContaining('수정했습니다'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    testWidgets(
      'long rules list resets scroll into edit and keeps the saved status '
      'banner pinned outside the scroll view',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        final fake = _FakeHub();
        fake.memories
          ..clear()
          ..addAll(
            List<Map<String, dynamic>>.generate(
              14,
              (i) => <String, dynamic>{
                'id': i + 1,
                'title': '규칙 ${i + 1}',
                'content': '내용 ${i + 1}',
                'active': true,
              },
            ),
          );
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });
        await tester.pumpWidget(
          _scaledApp(HubBotOpsSheet(controller: controller)),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));

        await tapKey(tester, 'hubbot-ops-tab-memories');
        final scrollFinder = find.byKey(const ValueKey('hubbot-ops-scroll'));
        final scrollController = tester
            .widget<SingleChildScrollView>(scrollFinder)
            .controller!;
        await tester.drag(scrollFinder, const Offset(0, -2000));
        await tester.pump();
        expect(scrollController.offset, greaterThan(0));

        // Tapping edit at the bottom jumps back to the top of the form so the
        // back header and title input are visible.
        await tapKey(tester, 'hubbot-ops-memory-edit-14');
        expect(
          find.byKey(const ValueKey('hubbot-ops-memory-form')),
          findsOneWidget,
        );
        expect(scrollController.offset, 0.0);

        // Saving returns to the list with the confirmation banner pinned
        // outside the scroll view and on-screen.
        await tapKey(tester, 'hubbot-ops-memory-add-btn');
        expect(
          find.byKey(const ValueKey('hubbot-ops-memory-form')),
          findsNothing,
        );
        final feedback = find.byKey(const ValueKey('hubbot-ops-feedback'));
        expect(feedback, findsOneWidget);
        expect(
          find.descendant(of: scrollFinder, matching: feedback),
          findsNothing,
        );
        final feedbackRect = tester.getRect(feedback);
        expect(feedbackRect.top, greaterThanOrEqualTo(0));
        expect(feedbackRect.bottom, lessThanOrEqualTo(640));
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets('returning from a form clears stale validation errors', (
      tester,
    ) async {
      await openAtPhone(tester);
      await tapKey(tester, 'hubbot-ops-tab-memories');
      await tapKey(tester, 'hubbot-ops-memory-new-btn');
      await tapKey(tester, 'hubbot-ops-memory-add-btn');
      expect(find.text('제목이나 규칙 내용을 입력해 주세요.'), findsOneWidget);
      expect(find.byKey(const ValueKey('hubbot-ops-feedback')), findsOneWidget);

      await tapKey(tester, 'hubbot-ops-drill-back');
      expect(
        find.byKey(const ValueKey('hubbot-ops-memory-form')),
        findsNothing,
      );
      expect(find.byKey(const ValueKey('hubbot-ops-feedback')), findsNothing);
      expect(find.text('제목이나 규칙 내용을 입력해 주세요.'), findsNothing);
      expect(tester.takeException(), isNull);
    });

    testWidgets('확인 필요 mission jump lands on the missions list view', (
      tester,
    ) async {
      await openAtPhone(tester);
      expect(
        find.byKey(const ValueKey('hubbot-ops-tab-needs-you')),
        findsOneWidget,
      );
      final jumpBtn = find.byKey(
        const ValueKey('hubbot-ops-needs-you-missions-btn'),
      );
      await tester.ensureVisible(jumpBtn);
      await tester.tap(jumpBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));

      expect(
        find.byKey(const ValueKey('hubbot-ops-pane-missions')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-form')),
        findsNothing,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-new-btn')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('hubbot-ops-mission-goal')),
        findsNothing,
      );
      expect(find.text('이번 주 봇 알림 정리'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });

    for (final dark in <bool>[false, true]) {
      testWidgets('360x640 @ 1.3x has zero overflow in list and drill-down '
          '(${dark ? 'dark' : 'light'})', (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);
        final fake = _FakeHub();
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });
        await tester.pumpWidget(
          MaterialApp(
            theme: dark ? buildDarkTheme() : buildLightTheme(),
            home: MediaQuery(
              data: const MediaQueryData(
                size: Size(360, 640),
                textScaler: TextScaler.linear(1.3),
              ),
              child: Scaffold(body: HubBotOpsSheet(controller: controller)),
            ),
          ),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));
        expect(tester.takeException(), isNull);

        for (final (tabKey, newKey, formKey) in <(String, String, String)>[
          (
            'hubbot-ops-tab-memories',
            'hubbot-ops-memory-new-btn',
            'hubbot-ops-memory-form',
          ),
          (
            'hubbot-ops-tab-routines',
            'hubbot-ops-routine-new-btn',
            'hubbot-ops-routine-form',
          ),
          (
            'hubbot-ops-tab-missions',
            'hubbot-ops-mission-new-btn',
            'hubbot-ops-mission-form',
          ),
        ]) {
          await tapKey(tester, tabKey);
          expect(find.byKey(ValueKey(formKey)), findsNothing);
          expect(tester.takeException(), isNull);

          // List view scrolls without overflow.
          await tester.drag(
            find.byKey(const ValueKey('hubbot-ops-scroll')),
            const Offset(0, -400),
          );
          await tester.pump();
          expect(tester.takeException(), isNull);

          await tapKey(tester, newKey);
          expect(find.byKey(ValueKey(formKey)), findsOneWidget);
          await tester.drag(
            find.byKey(const ValueKey('hubbot-ops-scroll')),
            const Offset(0, -500),
          );
          await tester.pump();
          expect(tester.takeException(), isNull);

          await tapKey(tester, 'hubbot-ops-drill-back');
          expect(find.byKey(ValueKey(formKey)), findsNothing);
          expect(tester.takeException(), isNull);
        }
      });
    }
  });

  group('HubBotOpsSheet navigation & touch targets', () {
    Widget sheetHost(
      HubController controller,
      HubBotOpenRoomCallback? onOpenRoom,
    ) {
      return _scaledApp(
        Builder(
          builder: (context) => Scaffold(
            body: Center(
              child: TextButton(
                key: const ValueKey('open-ops-sheet-btn'),
                onPressed: () => Navigator.of(context).push(
                  MaterialPageRoute<void>(
                    builder: (_) => Scaffold(
                      body: HubBotOpsSheet(
                        controller: controller,
                        onOpenRoom: onOpenRoom,
                      ),
                    ),
                  ),
                ),
                child: const Text('open'),
              ),
            ),
          ),
        ),
      );
    }

    Future<void> openSheet(WidgetTester tester) async {
      await tester.tap(find.byKey(const ValueKey('open-ops-sheet-btn')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
    }

    testWidgets(
      'approval & stalled rows invoke onOpenRoom, pop the sheet, keep '
      '>=48dp and 0 overflow at 360x640 @ 1.3x',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final fake = _FakeHub();
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        final opened = <(String, int?)>[];
        await tester.pumpWidget(
          sheetHost(
            controller,
            (roomId, {approvalId}) => opened.add((roomId, approvalId)),
          ),
        );
        await tester.pump();
        await openSheet(tester);

        final approvalItem = find.byKey(
          const ValueKey('hubbot-ops-approval-item-11'),
        );
        final stalledItem = find.byKey(
          const ValueKey('hubbot-ops-stalled-item-77'),
        );
        expect(approvalItem, findsOneWidget);
        expect(stalledItem, findsOneWidget);
        expect(tester.takeException(), isNull);

        // >= 48dp touch targets even at 1.3x text scaling.
        expect(tester.getSize(find.descendant(
          of: approvalItem,
          matching: find.byType(ConstrainedBox),
        )).height, greaterThanOrEqualTo(48));
        expect(tester.getSize(find.descendant(
          of: stalledItem,
          matching: find.byType(ConstrainedBox),
        )).height, greaterThanOrEqualTo(48));

        await tester.ensureVisible(approvalItem);
        await tester.pump();
        await tester.tap(approvalItem);
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        expect(opened, [('task:99', 11)]);
        expect(find.byType(HubBotOpsSheet), findsNothing);

        await openSheet(tester);
        await tester.ensureVisible(stalledItem);
        await tester.pump();
        await tester.tap(stalledItem);
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 300));
        expect(opened, [
          ('task:99', 11),
          ('task:77', null),
        ]);
        expect(find.byType(HubBotOpsSheet), findsNothing);
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets('scan button shows live-report feedback', (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(sheetHost(controller, null));
      await tester.pump();
      await openSheet(tester);

      await tester.tap(find.byKey(const ValueKey('hubbot-ops-scan-btn')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));
      expect(
        fake.calls.where((c) => c == 'POST /hubbot/watchdog/scan'),
        hasLength(1),
      );
      expect(
        find.textContaining('실시간 점검·보고를 요청했습니다'),
        findsOneWidget,
      );
      expect(tester.takeException(), isNull);
    });
    testWidgets(
      'system back inside a drill-down returns to the list without closing '
      'the sheet, then a second back closes it',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.resetPhysicalSize);
        addTearDown(tester.view.resetDevicePixelRatio);

        final fake = _FakeHub();
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await tester.pumpWidget(sheetHost(controller, null));
        await tester.pump();
        await openSheet(tester);
        expect(find.byType(HubBotOpsSheet), findsOneWidget);

        await tester.tap(find.byKey(const ValueKey('hubbot-ops-tab-memories')));
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));
        final newBtn = find.byKey(const ValueKey('hubbot-ops-memory-new-btn'));
        await tester.ensureVisible(newBtn);
        await tester.tap(newBtn);
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));
        expect(
          find.byKey(const ValueKey('hubbot-ops-memory-title')),
          findsOneWidget,
        );

        // Simulated system back: PopScope intercepts and returns to the list.
        await tester.binding.handlePopRoute();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));
        expect(find.byType(HubBotOpsSheet), findsOneWidget);
        expect(
          find.byKey(const ValueKey('hubbot-ops-memory-title')),
          findsNothing,
        );
        expect(
          find.byKey(const ValueKey('hubbot-ops-memory-new-btn')),
          findsOneWidget,
        );

        // Second system back on the list closes the sheet route.
        await tester.binding.handlePopRoute();
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 500));
        await tester.pump(const Duration(milliseconds: 500));
        expect(find.byType(HubBotOpsSheet), findsNothing);
        expect(tester.takeException(), isNull);
      },
    );
  });

  group('HubBotSettingsSheet ops options', () {
    testWidgets('includes and saves proactive_watchdog + '
        'stall_threshold_minutes', (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(
        _scaledApp(HubBotSettingsSheet(controller: controller)),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));

      // 운영 옵션 is a collapsible card at the bottom of the single scroll.

      if (find.byKey(const ValueKey('hubbot-pane-options')).evaluate().isEmpty) {

        final optionsToggle = find.byKey(const ValueKey('hubbot-options-toggle'));

        await tester.ensureVisible(optionsToggle);

        await tester.pump();

        await tester.tap(optionsToggle);

      }
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));

      final watchdogSwitch = find.byKey(
        const ValueKey('hubbot-proactive-watchdog-switch'),
      );
      final thresholdField = find.byKey(
        const ValueKey('hubbot-stall-threshold-field'),
      );
      expect(watchdogSwitch, findsOneWidget);
      expect(thresholdField, findsOneWidget);
      expect(find.text('능동 멈춤·장애 감지'), findsWidgets);
      expect(tester.takeException(), isNull);

      await tester.ensureVisible(watchdogSwitch);
      await tester.pump();
      await tester.tap(watchdogSwitch);
      await tester.pump();

      await tester.ensureVisible(thresholdField);
      await tester.pump();
      await tester.enterText(thresholdField, '30');
      await tester.pump();

      final saveBtn = find.byKey(const ValueKey('hubbot-save-btn'));
      await tester.ensureVisible(saveBtn);
      await tester.pump();
      await tester.tap(saveBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));

      expect(fake.configPuts, hasLength(1));
      final put = fake.configPuts.single;
      expect(put['proactive_watchdog'], isFalse);
      expect(put['stall_threshold_minutes'], 30);
      expect(tester.takeException(), isNull);
    });
  });

  group('HubBot user timezone', () {
    test('HubBotConfig parses user_timezone & resolved_timezone and '
        'defaults to empty', () {
      final withTz = HubBotConfig.fromJson({
        ..._configPayload(),
        'user_timezone': 'America/New_York',
        'resolved_timezone': 'America/New_York',
      });
      expect(withTz.userTimezone, 'America/New_York');
      expect(withTz.resolvedTimezone, 'America/New_York');

      final withoutTz = HubBotConfig.fromJson(_configPayload());
      expect(withoutTz.userTimezone, '');
      expect(withoutTz.resolvedTimezone, '');

      final fallback = HubBotConfig.empty();
      expect(fallback.userTimezone, '');
      expect(fallback.resolvedTimezone, '');
    });

    test('HubBotConfig.copyWith preserves & updates timezone fields', () {
      final base = HubBotConfig.fromJson({
        ..._configPayload(),
        'user_timezone': 'Asia/Seoul',
        'resolved_timezone': 'Asia/Seoul',
      });

      // Omitted -> preserved.
      final preserved = base.copyWith();
      expect(preserved.userTimezone, 'Asia/Seoul');
      expect(preserved.resolvedTimezone, 'Asia/Seoul');

      // Provided -> updated.
      final updated = base.copyWith(
        userTimezone: 'Europe/London',
        resolvedTimezone: 'Europe/London',
      );
      expect(updated.userTimezone, 'Europe/London');
      expect(updated.resolvedTimezone, 'Europe/London');

      // Explicit '' resets both to auto.
      final reset = updated.copyWith(
        userTimezone: '',
        resolvedTimezone: '',
      );
      expect(reset.userTimezone, '');
      expect(reset.resolvedTimezone, '');

      // Unrelated fields survive the copy.
      expect(reset.stallThresholdMinutes, base.stallThresholdMinutes);
      expect(reset.systemPrompt, base.systemPrompt);
    });

    testWidgets('settings sheet chip selection saves user_timezone', (
      tester,
    ) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      await tester.pumpWidget(
        _scaledApp(HubBotSettingsSheet(controller: controller)),
      );
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));

      // 운영 옵션 is a collapsible card at the bottom of the single scroll.

      if (find.byKey(const ValueKey('hubbot-pane-options')).evaluate().isEmpty) {

        final optionsToggle = find.byKey(const ValueKey('hubbot-options-toggle'));

        await tester.ensureVisible(optionsToggle);

        await tester.pump();

        await tester.tap(optionsToggle);

      }
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 80));

      final tzField = find.byKey(const Key('hubbot-user-timezone-field'));
      expect(tzField, findsOneWidget);
      expect(find.text('사용자 시간대 (IANA Timezone)'), findsOneWidget);

      final nyChip = find.widgetWithText(ChoiceChip, 'America/New_York');
      await tester.ensureVisible(nyChip);
      await tester.pump();
      await tester.tap(nyChip);
      await tester.pump();
      expect(find.widgetWithText(TextField, 'America/New_York'), findsOneWidget);

      final saveBtn = find.byKey(const ValueKey('hubbot-save-btn'));
      await tester.ensureVisible(saveBtn);
      await tester.pump();
      await tester.tap(saveBtn);
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 120));

      expect(fake.configPuts, hasLength(1));
      expect(fake.configPuts.single['user_timezone'], 'America/New_York');
      expect(tester.takeException(), isNull);
    });

    testWidgets('timezone field + chips stay overflow-safe at 360x640 @1.3x '
        'in light and dark themes', (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);

      final fake = _FakeHub();
      final controller = await _createController(fake);
      addTearDown(() async {
        controller.dispose();
        await fake.dispose();
      });

      for (final dark in [false, true]) {
        await tester.pumpWidget(
          MaterialApp(
            theme: dark ? buildDarkTheme() : buildLightTheme(),
            home: MediaQuery(
              data: const MediaQueryData(
                size: Size(360, 640),
                textScaler: TextScaler.linear(1.3),
              ),
              child: Scaffold(
                body: HubBotSettingsSheet(controller: controller),
              ),
            ),
          ),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));

        // 운영 옵션 is a collapsible card at the bottom of the single scroll.

        if (find.byKey(const ValueKey('hubbot-pane-options')).evaluate().isEmpty) {

          final optionsToggle = find.byKey(const ValueKey('hubbot-options-toggle'));

          await tester.ensureVisible(optionsToggle);

          await tester.pump();

          await tester.tap(optionsToggle);

        }
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));

        final tzField = find.byKey(const Key('hubbot-user-timezone-field'));
        final utcChip = find.widgetWithText(ChoiceChip, 'UTC');
        await tester.ensureVisible(tzField);
        await tester.pump();
        await tester.ensureVisible(utcChip);
        await tester.pump();
        await tester.tap(utcChip);
        await tester.pump();
        expect(
          find.widgetWithText(TextField, 'UTC'),
          dark ? findsOneWidget : findsOneWidget,
        );
        expect(tester.takeException(), isNull);
      }
    });
  });

  group('HubBotOpsSheet pending approval visual hierarchy', () {
    for (final dark in [false, true]) {
      testWidgets(
        'renders pending approvals above demoted Outlined scan button in '
        '${dark ? "dark" : "light"} theme',
        (tester) async {
          tester.view.physicalSize = const Size(360, 640);
          tester.view.devicePixelRatio = 1.0;
          addTearDown(tester.view.resetPhysicalSize);
          addTearDown(tester.view.resetDevicePixelRatio);

          final fake = _FakeHub();
          final controller = await _createController(fake);
          addTearDown(() async {
            controller.dispose();
            await fake.dispose();
          });

          await tester.pumpWidget(
            MaterialApp(
              theme: dark ? buildDarkTheme() : buildLightTheme(),
              home: MediaQuery(
                data: const MediaQueryData(
                  size: Size(360, 640),
                  textScaler: TextScaler.linear(1.3),
                ),
                child: Scaffold(
                  body: HubBotOpsSheet(
                    controller: controller,
                    onOpenRoom: (_, {approvalId}) {},
                  ),
                ),
              ),
            ),
          );
          await tester.pump();
          await tester.pump(const Duration(milliseconds: 80));

          final approvalItem = find.byKey(
            const ValueKey('hubbot-ops-approval-item-11'),
          );
          final scanBtn = find.byKey(const ValueKey('hubbot-ops-scan-btn'));
          expect(approvalItem, findsOneWidget);
          expect(scanBtn, findsOneWidget);

          expect(
            tester.getTopLeft(approvalItem).dy,
            lessThan(tester.getTopLeft(scanBtn).dy),
          );
          expect(tester.widget(scanBtn), isA<OutlinedButton>());
          expect(tester.widget(scanBtn), isNot(isA<FilledButton>()));

          final expectedAccent =
              dark ? AppColors.teal : AppColors.chatUnreadLight;
          final approvalMaterial = tester.widget<Material>(
            find
                .ancestor(
                  of: approvalItem,
                  matching: find.byType(Material),
                )
                .first,
          );
          expect(
            approvalMaterial.color,
            expectedAccent.withValues(alpha: dark ? 0.09 : 0.06),
          );
          final shape = approvalMaterial.shape! as RoundedRectangleBorder;
          expect(
            shape.side.color,
            expectedAccent.withValues(alpha: dark ? 0.50 : 0.42),
          );
          expect(shape.side.width, 1.0);

          final openLabel = tester.widget<Text>(
            find.descendant(
              of: approvalItem,
              matching: find.text('열기'),
            ),
          );
          expect(openLabel.style?.color, expectedAccent);
          expect(openLabel.style?.fontWeight, FontWeight.w700);
          expect(tester.takeException(), isNull);
        },
      );
    }

    testWidgets(
      'keeps scan button as FilledButton when there are no pending approvals',
      (tester) async {
        final fake = _FakeHub(
          briefingOverride: <String, dynamic>{
            'ok': true,
            'briefing': <String, dynamic>{
              'generated_at': '2026-12-08T03:00:00Z',
              'summary': '대기 중인 승인이 없습니다.',
              'needs_you_count': 0,
              'pending_approvals': const [],
              'stalled_tasks': const [],
              'degraded_bots': const [],
              'idle_bots': const [],
              'ops_watch_count': 0,
              'mode': 'autonomous',
              'proactive_watchdog': true,
              'stall_threshold_minutes': 25,
            },
          },
        );
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await tester.pumpWidget(
          _scaledApp(HubBotOpsSheet(controller: controller)),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));

        final scanBtn = find.byKey(const ValueKey('hubbot-ops-scan-btn'));
        expect(scanBtn, findsOneWidget);
        expect(tester.widget(scanBtn), isA<FilledButton>());
        expect(tester.widget(scanBtn), isNot(isA<OutlinedButton>()));
        expect(tester.takeException(), isNull);
      },
    );

    testWidgets(
      'places fallback string pendingApprovals above Outlined scan button',
      (tester) async {
        final fake = _FakeHub(
          briefingOverride: <String, dynamic>{
            'ok': true,
            'briefing': <String, dynamic>{
              'generated_at': '2026-12-08T03:00:00Z',
              'summary': '배포 승인이 대기 중입니다.',
              'needs_you_count': 1,
              'pending_approvals': ['배포 승인: 프로덕션'],
              'stalled_tasks': const [],
              'degraded_bots': const [],
              'idle_bots': const [],
              'ops_watch_count': 0,
              'mode': 'autonomous',
              'proactive_watchdog': true,
              'stall_threshold_minutes': 25,
            },
          },
        );
        final controller = await _createController(fake);
        addTearDown(() async {
          controller.dispose();
          await fake.dispose();
        });

        await tester.pumpWidget(
          _scaledApp(HubBotOpsSheet(controller: controller)),
        );
        await tester.pump();
        await tester.pump(const Duration(milliseconds: 80));

        final fallbackItem = find.text('배포 승인: 프로덕션');
        final scanBtn = find.byKey(const ValueKey('hubbot-ops-scan-btn'));
        expect(fallbackItem, findsOneWidget);
        expect(scanBtn, findsOneWidget);
        expect(
          tester.getTopLeft(fallbackItem).dy,
          lessThan(tester.getTopLeft(scanBtn).dy),
        );
        expect(tester.widget(scanBtn), isA<OutlinedButton>());
        expect(tester.takeException(), isNull);
      },
    );
  });
}
