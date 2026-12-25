import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/models/hub_models.dart';
import 'package:peers_bridge_mobile/services/background_alert_service.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/state/notify_policy.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';
import 'package:peers_bridge_mobile/widgets/background_alert_status_line.dart';

http.StreamedResponse _jsonResp(Object data, [int status = 200]) {
  return http.StreamedResponse(
    Stream.value(utf8.encode(jsonEncode(data))),
    status,
    headers: const {'content-type': 'application/json; charset=utf-8'},
  );
}

Future<void> _flush() async {
  await Future<void>.delayed(Duration.zero);
  await Future<void>.delayed(Duration.zero);
  await Future<void>.delayed(const Duration(milliseconds: 25));
}

Map<String, dynamic> _baseSnapshot({
  List<Map<String, dynamic>>? peers,
  List<Map<String, dynamic>> recentMessages = const [],
  Map<String, dynamic>? hub,
}) {
  return {
    'peers':
        peers ??
        [
          {'id': 'op01', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
          {
            'id': 'bot01',
            'alias': 'Ops',
            'display_name': '운영봇',
            'role': 'openbot',
            'status': 'online',
          },
        ],
    'recent_messages': recentMessages,
    'rooms': const [],
    'tasks': const [],
    'task_counts': const {},
    'hub': ?hub,
  };
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const channel = MethodChannel(BackgroundAlertService.channelName);
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  setUp(() {
    SharedPreferences.setMockInitialValues({
      'peers_bridge.notif_enabled.v1': true,
      'peers_bridge.bg_alerts_enabled.v1': true,
      'peers_bridge.hubs.v1': jsonEncode([
        {
          'id': 'hub1',
          'name': 'Hub 1',
          'url': 'https://hub1.example.com',
          'token': 'tok-1',
        },
      ]),
      'peers_bridge.active_hub.v1': 'hub1',
    });
  });

  tearDown(() {
    messenger.setMockMethodCallHandler(channel, null);
  });

  group('Requirement 1: isRunning() check and restart', () {
    test(
      'restarts stopped HubAlertService on resume even when sync key matches, and skips restart when running',
      () async {
        final calls = <String>[];
        var serviceRunning = true;
        final sseCtrl = StreamController<List<int>>.broadcast();
        addTearDown(sseCtrl.close);

        messenger.setMockMethodCallHandler(channel, (call) async {
          calls.add(call.method);
          switch (call.method) {
            case 'start':
              serviceRunning = true;
              return true;
            case 'isRunning':
              return serviceRunning;
            case 'getStatus':
              return {
                'state': serviceRunning ? 'connected' : 'timed_out',
                'isRunning': serviceRunning,
                'lastConnectedAtMs': 0,
                'lastError': serviceRunning ? '' : 'timeout (fgsType=1073741824)',
                'lastSeenMsgId': 0,
              };
            case 'getLastSeenMsgId':
              return 0;
            default:
              return true;
          }
        });

        final client = MockClient.streaming((request, bodyStream) async {
          await bodyStream.toBytes();
          if (request.url.path == '/health') {
            return _jsonResp({'status': 'ok'});
          }
          if (request.url.path == '/api/snapshot') {
            return _jsonResp(_baseSnapshot());
          }
          if (request.url.path == '/api/stream') {
            return http.StreamedResponse(
              sseCtrl.stream,
              200,
              headers: const {'content-type': 'text/event-stream'},
            );
          }
          return _jsonResp({'ok': true});
        });

        final controller = HubController(
          enableNotifications: true,
          backgroundAlertService: BackgroundAlertService(
            channel: channel,
            isAndroidOverride: true,
          ),
          clientFactory: (profile) => HubApiClient(
            baseUrl: profile.url,
            token: profile.token,
            httpClient: client,
          ),
        );
        addTearDown(() async {
          controller.disconnect();
          controller.dispose();
          await _flush();
        });

        await controller.init();
        await _flush();
        expect(calls.where((m) => m == 'start').length, 1);

        // Service is still running -> resume checks isRunning() and does NOT restart.
        calls.clear();
        controller.pauseForegroundStream();
        controller.resumeForegroundStream();
        await _flush();
        expect(calls.where((m) => m == 'isRunning').length, greaterThanOrEqualTo(1));
        expect(calls.where((m) => m == 'start'), isEmpty);

        // Simulate OS eviction / timeout / 12-retry exhaustion.
        serviceRunning = false;
        calls.clear();
        controller.pauseForegroundStream();
        controller.resumeForegroundStream();
        await _flush();
        expect(calls.where((m) => m == 'isRunning').length, greaterThanOrEqualTo(1));
        expect(calls.where((m) => m == 'start').length, 1);
      },
    );
  });

  group('Requirement 3: snapshot.hub.alert_message_ids & event: alert parity', () {
    test(
      'present empty alert_message_ids silences non-alert messages while rendering them in chat UI',
      () async {
        final alerts = <Map<String, Object?>>[];
        final sseCtrl = StreamController<List<int>>.broadcast();
        addTearDown(sseCtrl.close);
        final client = MockClient.streaming((request, bodyStream) async {
          await bodyStream.toBytes();
          if (request.url.path == '/api/snapshot') {
            return _jsonResp(
              _baseSnapshot(
                hub: const {'alert_message_ids': <int>[]},
                recentMessages: [
                  {
                    'id': 10,
                    'from_id': 'op01',
                    'to_id': 'bot01',
                    'text': '기준선',
                    'sent_at': '2026-12-25T00:00:00Z',
                    'delivered': true,
                    'room_id': 'direct:bot01',
                  },
                ],
              ),
            );
          }
          if (request.url.path == '/api/stream') {
            return http.StreamedResponse(
              sseCtrl.stream,
              200,
              headers: const {'content-type': 'text/event-stream'},
            );
          }
          return _jsonResp({'ok': true});
        });

        final controller = HubController(
          enableNotifications: true,
          isPlayStoreBuild: true,
          alertDispatcher: ({id, required title, required body, payload}) {
            alerts.add({'id': id, 'title': title, 'body': body, 'payload': payload});
          },
          clientFactory: (profile) => HubApiClient(
            baseUrl: profile.url,
            token: profile.token,
            httpClient: client,
          ),
        );
        addTearDown(() async {
          controller.disconnect();
          controller.dispose();
          await _flush();
        });

        await controller.init();
        await _flush();
        expect(controller.hubSupportsAlertEvents, isTrue);

        // Regular message arrives without `event: alert` -> visible in chat, NO notification.
        sseCtrl.add(
          utf8.encode(
            'event: message\ndata: ${jsonEncode({'id': 11, 'from_id': 'bot01', 'to_id': 'op01', 'text': '조용한 진행 업데이트', 'sent_at': '2026-12-25T00:01:00Z', 'delivered': false, 'room_id': 'direct:bot01'})}\n\n',
          ),
        );
        await _flush();

        expect(alerts, isEmpty);
        expect(
          controller.messagesForRoom('direct:bot01').any((m) => m.id == 11),
          isTrue,
        );
      },
    );

    test(
      'event: alert rings once whether arriving after or before message, and snapshot replay does not double-ring',
      () async {
        final alerts = <Map<String, Object?>>[];
        final sseCtrl = StreamController<List<int>>.broadcast();
        addTearDown(sseCtrl.close);
        final client = MockClient.streaming((request, bodyStream) async {
          await bodyStream.toBytes();
          if (request.url.path == '/api/snapshot') {
            return _jsonResp(
              _baseSnapshot(
                hub: const {'alert_message_ids': [5]},
                recentMessages: [
                  {
                    'id': 5,
                    'from_id': 'bot01',
                    'to_id': 'op01',
                    'text': '과거 알림 (재울림 금지)',
                    'sent_at': '2026-12-25T00:00:00Z',
                    'delivered': true,
                    'room_id': 'direct:bot01',
                  },
                ],
              ),
            );
          }
          if (request.url.path == '/api/stream') {
            return http.StreamedResponse(
              sseCtrl.stream,
              200,
              headers: const {'content-type': 'text/event-stream'},
            );
          }
          return _jsonResp({'ok': true});
        });

        final controller = HubController(
          enableNotifications: true,
          isPlayStoreBuild: true,
          alertDispatcher: ({id, required title, required body, payload}) {
            alerts.add({'id': id, 'title': title, 'body': body, 'payload': payload});
          },
          clientFactory: (profile) => HubApiClient(
            baseUrl: profile.url,
            token: profile.token,
            httpClient: client,
          ),
        );
        addTearDown(() async {
          controller.disconnect();
          controller.dispose();
          await _flush();
        });

        await controller.init();
        await _flush();
        // Historical id=5 from cold-launch snapshot must NOT ring.
        expect(alerts, isEmpty);

        // Case A: message 20 arrives first, then event: alert for 20.
        sseCtrl.add(
          utf8.encode(
            'event: message\ndata: ${jsonEncode({'id': 20, 'from_id': 'bot01', 'to_id': 'op01', 'text': '[승인요청] 배포 승인', 'sent_at': '2026-12-25T00:02:00Z', 'delivered': false, 'room_id': 'direct:bot01'})}\n\n',
          ),
        );
        await _flush();
        expect(alerts, isEmpty);

        sseCtrl.add(
          utf8.encode(
            'event: alert\ndata: ${jsonEncode({'message_id': 20, 'room_id': 'direct:bot01'})}\n\n',
          ),
        );
        await _flush();
        expect(alerts, hasLength(1));
        expect(alerts.last['body'], '[승인요청] 배포 승인');

        // Duplicate alert frame for 20 must NOT double-ring.
        sseCtrl.add(
          utf8.encode(
            'event: alert\ndata: ${jsonEncode({'message_id': 20, 'room_id': 'direct:bot01'})}\n\n',
          ),
        );
        await _flush();
        expect(alerts, hasLength(1));

        // Case B: event: alert for 21 arrives BEFORE message 21.
        sseCtrl.add(
          utf8.encode(
            'event: alert\ndata: ${jsonEncode({'message_id': 21, 'room_id': 'direct:bot01'})}\n\n',
          ),
        );
        await _flush();
        expect(alerts, hasLength(1));

        sseCtrl.add(
          utf8.encode(
            'event: message\ndata: ${jsonEncode({'id': 21, 'from_id': 'bot01', 'to_id': 'op01', 'text': '[장애] API 500 발생', 'sent_at': '2026-12-25T00:03:00Z', 'delivered': false, 'room_id': 'direct:bot01'})}\n\n',
          ),
        );
        await _flush();
        expect(alerts, hasLength(2));
        expect(alerts.last['body'], '[장애] API 500 발생');

        // Case C: subsequent snapshot containing id 22 in alert_message_ids rings 22 (not 20/21).
        sseCtrl.add(
          utf8.encode(
            'event: snapshot\ndata: ${jsonEncode(_baseSnapshot(hub: const {'alert_message_ids': [5, 20, 21, 22]}, recentMessages: [
              {'id': 20, 'from_id': 'bot01', 'to_id': 'op01', 'text': '[승인요청] 배포 승인', 'sent_at': '2026-12-25T00:02:00Z', 'delivered': false, 'room_id': 'direct:bot01'},
              {'id': 21, 'from_id': 'bot01', 'to_id': 'op01', 'text': '[장애] API 500 발생', 'sent_at': '2026-12-25T00:03:00Z', 'delivered': false, 'room_id': 'direct:bot01'},
              {'id': 22, 'from_id': 'bot01', 'to_id': 'op01', 'text': '[장애해소] API 정상화', 'sent_at': '2026-12-25T00:04:00Z', 'delivered': false, 'room_id': 'direct:bot01'},
            ]))}\n\n',
          ),
        );
        await _flush();
        expect(alerts, hasLength(3));
        expect(alerts.last['body'], '[장애해소] API 정상화');
      },
    );

    test(
      'absent hub.alert_message_ids falls back to notify_mode and notify_muted with burst cap',
      () async {
        final alerts = <Map<String, Object?>>[];
        final sseCtrl = StreamController<List<int>>.broadcast();
        addTearDown(sseCtrl.close);
        final client = MockClient.streaming((request, bodyStream) async {
          await bodyStream.toBytes();
          if (request.url.path == '/api/snapshot') {
            return _jsonResp(
              _baseSnapshot(
                peers: [
                  {'id': 'op01', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
                  {
                    'id': 'bot_off',
                    'alias': 'OffBot',
                    'role': 'openbot',
                    'status': 'online',
                    'notify_mode': 'off',
                  },
                  {
                    'id': 'bot_dec',
                    'alias': 'DecBot',
                    'role': 'openbot',
                    'status': 'online',
                    'notify_mode': 'decisions',
                  },
                  {
                    'id': 'bot_muted',
                    'alias': 'LegacyMuted',
                    'role': 'openbot',
                    'status': 'online',
                    'notify_muted': true,
                  },
                  {
                    'id': 'bot_all',
                    'alias': 'AllBot',
                    'role': 'openbot',
                    'status': 'online',
                    'notify_mode': 'all',
                  },
                ],
                recentMessages: [
                  {
                    'id': 1,
                    'from_id': 'op01',
                    'to_id': 'bot_all',
                    'text': 'seed',
                    'sent_at': '2026-12-25T00:00:00Z',
                    'delivered': true,
                    'room_id': 'direct:bot_all',
                  },
                ],
              ),
            );
          }
          if (request.url.path == '/api/stream') {
            return http.StreamedResponse(
              sseCtrl.stream,
              200,
              headers: const {'content-type': 'text/event-stream'},
            );
          }
          return _jsonResp({'ok': true});
        });

        final controller = HubController(
          enableNotifications: true,
          isPlayStoreBuild: true,
          alertDispatcher: ({id, required title, required body, payload}) {
            alerts.add({'id': id, 'title': title, 'body': body});
          },
          clientFactory: (profile) => HubApiClient(
            baseUrl: profile.url,
            token: profile.token,
            httpClient: client,
          ),
        );
        addTearDown(() async {
          controller.disconnect();
          controller.dispose();
          await _flush();
        });

        await controller.init();
        await _flush();
        expect(controller.hubSupportsAlertEvents, isFalse);

        void emit(Map<String, Object?> msg) {
          sseCtrl.add(utf8.encode('event: message\ndata: ${jsonEncode(msg)}\n\n'));
        }

        // off -> silent; legacy notify_muted -> silent; decisions ignores normal chat
        emit({'id': 2, 'from_id': 'bot_off', 'to_id': 'op01', 'text': '[장애] 무시', 'sent_at': '2026-12-25T00:01:00Z', 'delivered': false, 'room_id': 'direct:bot_off'});
        emit({'id': 3, 'from_id': 'bot_muted', 'to_id': 'op01', 'text': 'legacy mute', 'sent_at': '2026-12-25T00:01:01Z', 'delivered': false, 'room_id': 'direct:bot_muted'});
        emit({'id': 4, 'from_id': 'bot_dec', 'to_id': 'op01', 'text': '일반 보고', 'sent_at': '2026-12-25T00:01:02Z', 'delivered': false, 'room_id': 'direct:bot_dec'});
        await _flush();
        expect(alerts, isEmpty);

        // decisions rings on incident marker on first line
        emit({'id': 5, 'from_id': 'bot_dec', 'to_id': 'op01', 'text': '[장애] DB 응답 지연', 'sent_at': '2026-12-25T00:01:03Z', 'delivered': false, 'room_id': 'direct:bot_dec'});
        await _flush();
        expect(alerts, hasLength(1));
        expect(alerts.last['body'], '[장애] DB 응답 지연');

        // Burst cap: 5 missed messages in one snapshot only ring the latest 3.
        alerts.clear();
        sseCtrl.add(
          utf8.encode(
            'event: snapshot\ndata: ${jsonEncode(_baseSnapshot(peers: [
              {'id': 'op01', 'alias': 'CEO', 'role': 'human', 'status': 'online'},
              {'id': 'bot_all', 'alias': 'AllBot', 'role': 'openbot', 'status': 'online', 'notify_mode': 'all'},
            ], recentMessages: [
              for (var i = 10; i <= 14; i++)
                {'id': i, 'from_id': 'bot_all', 'to_id': 'op01', 'text': 'msg-$i', 'sent_at': '2026-12-25T00:02:00Z', 'delivered': false, 'room_id': 'direct:bot_all'},
            ]))}\n\n',
          ),
        );
        await _flush();
        expect(alerts.map((a) => a['body']).toList(), ['msg-12', 'msg-13', 'msg-14']);
      },
    );

    test('parseAlertMessageIds distinguishes absent/null vs empty vs ids', () {
      expect(parseAlertMessageIds({'peers': []}), isNull);
      expect(parseAlertMessageIds({'hub': {}}), isNull);
      expect(parseAlertMessageIds({'hub': {'alert_message_ids': null}}), isNull);
      expect(parseAlertMessageIds({'hub': {'alert_message_ids': []}}), isEmpty);
      expect(
        parseAlertMessageIds({'hub': {'alert_message_ids': [1, 2, '3', 0, -5]}}),
        {1, 2, 3},
      );
      expect(HubSnapshot.fromJson({'hub': {'alert_message_ids': []}}).alertMessageIds, isEmpty);
    });
  });

  group('Requirement 4: live BackgroundAlertStatus & UI rendering', () {
    test('BackgroundAlertService forwards getStatus, getLastSeenMsgId, setLastSeenMsgId', () async {
      final calls = <MethodCall>[];
      messenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        return switch (call.method) {
          'getStatus' => {
            'state': 'reconnecting',
            'isRunning': true,
            'lastConnectedAtMs': 0,
            'lastError': 'HTTP 502',
            'lastSeenMsgId': 42,
            'hubName': 'Hub 1',
          },
          'getLastSeenMsgId' => 42,
          _ => true,
        };
      });
      final service = BackgroundAlertService(channel: channel, isAndroidOverride: true);
      final status = await service.getStatus();
      expect(status?.state, BackgroundAlertState.reconnecting);
      expect(status?.lastError, 'HTTP 502');
      expect(await service.getLastSeenMsgId(), 42);
      await service.setLastSeenMsgId(55);
      expect(calls.map((c) => c.method).toList(), [
        'getStatus',
        'getLastSeenMsgId',
        'setLastSeenMsgId',
      ]);
      expect((calls.last.arguments as Map)['msgId'], 55);
    });

    testWidgets(
      'BackgroundAlertStatusLine shows real Korean state across all states without 360x640 @1.3x overflow',
      (tester) async {
        final cases = <(BackgroundAlertStatus, String)>[
          (
            const BackgroundAlertStatus(state: BackgroundAlertState.connected, isRunning: true),
            '백그라운드 알림 연결됨',
          ),
          (
            const BackgroundAlertStatus(state: BackgroundAlertState.connecting, isRunning: true),
            '백그라운드 알림 연결 중...',
          ),
          (
            const BackgroundAlertStatus(state: BackgroundAlertState.reconnecting, isRunning: true, lastError: 'HTTP 503'),
            '백그라운드 알림 재연결 중... · HTTP 503',
          ),
          (
            const BackgroundAlertStatus(state: BackgroundAlertState.pausedForeground, isRunning: true),
            '앱 실행 중 (백그라운드 대기)',
          ),
          (
            const BackgroundAlertStatus(state: BackgroundAlertState.authError, isRunning: false, lastError: 'HTTP 401'),
            '인증 오류로 알림 중지됨 · HTTP 401',
          ),
          (
            const BackgroundAlertStatus(state: BackgroundAlertState.timedOut, isRunning: false, lastError: 'timeout'),
            '시간 초과로 알림 중지됨 · timeout',
          ),
          (
            const BackgroundAlertStatus(state: BackgroundAlertState.disconnected, isRunning: false),
            '연결 끊김 (재시도 한도 초과)',
          ),
          (
            const BackgroundAlertStatus.stopped(),
            '백그라운드 알림 중지됨',
          ),
        ];

        for (final entry in cases) {
          await tester.pumpWidget(
            MediaQuery(
              data: const MediaQueryData(
                size: Size(360, 640),
                textScaler: TextScaler.linear(1.3),
              ),
              child: MaterialApp(
                theme: buildDarkTheme(),
                home: Scaffold(
                  body: SizedBox(
                    width: 240,
                    child: BackgroundAlertStatusLine(
                      enabled: true,
                      status: entry.$1,
                      isEnglish: false,
                    ),
                  ),
                ),
              ),
            ),
          );
          expect(find.text(entry.$2), findsOneWidget);
          expect(tester.takeException(), isNull);
        }

        // Light-theme verification pass across all states at 360x640 @1.3x.
        for (final entry in cases) {
          await tester.pumpWidget(
            MediaQuery(
              data: const MediaQueryData(
                size: Size(360, 640),
                textScaler: TextScaler.linear(1.3),
              ),
              child: MaterialApp(
                theme: buildLightTheme(),
                home: Scaffold(
                  body: SizedBox(
                    width: 240,
                    child: BackgroundAlertStatusLine(
                      enabled: true,
                      status: entry.$1,
                      isEnglish: false,
                    ),
                  ),
                ),
              ),
            ),
          );
          expect(find.text(entry.$2), findsOneWidget);
          expect(tester.takeException(), isNull);
        }
      },
    );

    test(
      'focus mode only alerts on escalations or direct human replies in legacy fallback',
      () {
        expect(
          shouldLegacyNotifyForMessage(
            mode: 'focus',
            text: '일반 진행 상황 공유',
            replyToHuman: false,
          ),
          isFalse,
        );
        expect(
          shouldLegacyNotifyForMessage(
            mode: 'focus',
            text: '요청하신 결과입니다.',
            replyToHuman: true,
          ),
          isTrue,
        );
        expect(
          shouldLegacyNotifyForMessage(
            mode: 'focus',
            text: '[확인필요] 배포 전 확인',
            replyToHuman: false,
          ),
          isTrue,
        );
        expect(
          shouldLegacyNotifyForMessage(
            mode: 'focus',
            text: '자동 알림',
            replyToHuman: true,
            proactive: true,
          ),
          isFalse,
        );
      },
    );

    test(
      'switching Hub A (5000) to Hub B (10) ignores stale onStatusChanged watermarks so Hub B msg 11 still alerts',
      () async {
        SharedPreferences.setMockInitialValues({
          'peers_bridge.notif_enabled.v1': true,
          'peers_bridge.bg_alerts_enabled.v1': true,
          'peers_bridge.hubs.v1': jsonEncode([
            {
              'id': 'hubA',
              'name': 'Hub A',
              'url': 'https://huba.example.com',
              'token': 'tok-a',
            },
            {
              'id': 'hubB',
              'name': 'Hub B',
              'url': 'https://hubb.example.com',
              'token': 'tok-b',
            },
          ]),
          'peers_bridge.active_hub.v1': 'hubA',
        });

        final alerts = <Map<String, Object?>>[];
        final sseA = StreamController<List<int>>.broadcast();
        final sseB = StreamController<List<int>>.broadcast();
        addTearDown(sseA.close);
        addTearDown(sseB.close);

        messenger.setMockMethodCallHandler(channel, (call) async {
          switch (call.method) {
            case 'start':
            case 'stop':
            case 'isRunning':
              return true;
            case 'getLastSeenMsgId':
              return 0;
            default:
              return null;
          }
        });

        final bgService = BackgroundAlertService(
          channel: channel,
          isAndroidOverride: true,
        );
        final controller = HubController(
          enableNotifications: true,
          backgroundAlertService: bgService,
          alertDispatcher: ({id, required title, required body, payload}) {
            alerts.add({'id': id, 'title': title, 'body': body});
          },
          clientFactory: (profile) => HubApiClient(
            baseUrl: profile.url,
            token: profile.token,
            httpClient: MockClient.streaming((request, bodyStream) async {
              await bodyStream.toBytes();
              final isHubA = profile.id == 'hubA';
              if (request.url.path == '/api/snapshot') {
                return _jsonResp(
                  _baseSnapshot(
                    recentMessages: [
                      {
                        'id': isHubA ? 5000 : 10,
                        'from_id': 'bot01',
                        'to_id': 'op01',
                        'text': isHubA ? 'Hub A msg' : 'Hub B baseline',
                        'sent_at': '2026-12-25T00:00:00Z',
                        'delivered': true,
                        'room_id': 'direct:bot01',
                      },
                    ],
                  ),
                );
              }
              if (request.url.path == '/api/stream') {
                return http.StreamedResponse(
                  isHubA ? sseA.stream : sseB.stream,
                  200,
                  headers: const {'content-type': 'text/event-stream'},
                );
              }
              return _jsonResp({'ok': true});
            }),
          ),
        );
        addTearDown(() async {
          controller.disconnect();
          controller.dispose();
          await _flush();
        });

        await controller.init();
        await _flush();

        // Switch from Hub A (5000) to Hub B (10).
        await controller.selectHub('hubB');
        await _flush();

        // Deliver delayed stale onStatusChanged events from Hub A.
        Future<void> pushNativeStatus(Map<String, Object?> status) async {
          final data = const StandardMethodCodec().encodeMethodCall(
            MethodCall('onStatusChanged', status),
          );
          await messenger.handlePlatformMessage(
            BackgroundAlertService.channelName,
            data,
            (_) {},
          );
        }

        await pushNativeStatus({
          'state': 'stopped',
          'isRunning': false,
          'lastSeenMsgId': 5000,
          'hubName': 'Hub A',
          'hubUrl': 'https://huba.example.com',
        });
        await pushNativeStatus({
          'state': 'connecting',
          'isRunning': true,
          'lastSeenMsgId': 5000,
          'hubName': 'Hub A',
          'hubUrl': 'https://huba.example.com',
        });
        await _flush();

        // Hub B message id 11 MUST still alert (not swallowed by Hub A's 5000).
        sseB.add(
          utf8.encode(
            'event: message\ndata: ${jsonEncode({'id': 11, 'from_id': 'bot01', 'to_id': 'op01', 'text': 'Hub B new alert', 'sent_at': '2026-12-25T00:01:00Z', 'delivered': false, 'room_id': 'direct:bot01'})}\n\n',
          ),
        );
        await _flush();
        expect(alerts, hasLength(1));
        expect(alerts.last['body'], 'Hub B new alert');
      },
    );
  });
}
