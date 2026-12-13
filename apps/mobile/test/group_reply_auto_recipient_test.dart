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
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';
import 'package:peers_bridge_mobile/theme/app_theme.dart';

class _SentPost {
  _SentPost(this.path, this.body);
  final String path;
  final Map<String, dynamic> body;
}

class _GroupReplyFakeHub {
  _GroupReplyFakeHub({
    this.includeMessagesInSnapshot = true,
    this.failNextSend = false,
  });

  final bool includeMessagesInSnapshot;
  bool failNextSend;
  final List<StreamController<List<int>>> _sse = [];
  final List<_SentPost> posts = [];

  List<Map<String, dynamic>> peers = [
    {
      'id': 'me1',
      'alias': 'CEO',
      'role': 'human',
      'status': 'online',
    },
    {
      'id': 'human2',
      'alias': 'CoFounder',
      'role': 'human',
      'status': 'online',
    },
    {
      'id': 'botA',
      'alias': 'ops_a',
      'display_name': '운영봇A',
      'role': 'openbot',
      'status': 'online',
      'muted': false,
    },
    {
      'id': 'botB',
      'alias': 'research_b',
      'display_name': '리서치봇B',
      'role': 'openbot',
      'status': 'online',
      'muted': false,
    },
    {
      'id': 'botMuted',
      'alias': 'muted_c',
      'display_name': '일시정지봇',
      'role': 'openbot',
      'status': 'online',
      'muted': true,
    },
    {
      'id': 'botOffline',
      'alias': 'offline_d',
      'display_name': '오프라인봇',
      'role': 'openbot',
      'status': 'offline',
      'muted': false,
    },
    {
      'id': 'host1',
      'alias': 'MacMiniHost',
      'kind': 'openbot-host',
      'role': 'openbot',
      'status': 'online',
      'muted': false,
    },
    {
      'id': 'childMuted',
      'alias': 'child_muted',
      'display_name': '차일드뮤트',
      'kind': 'openbot',
      'role': 'openbot',
      'host_id': 'host1',
      'agent_id': 'agent-muted',
      'status': 'online',
      'muted': true,
    },
    {
      'id': 'childActive',
      'alias': 'child_active',
      'display_name': '차일드봇',
      'kind': 'openbot',
      'role': 'openbot',
      'host_id': 'host1',
      'agent_id': 'agent-active',
      'status': 'online',
      'muted': false,
    },
  ];

  List<Map<String, dynamic>> rooms = [
    {
      'id': 'grp:team1',
      'name': '배포 점검 그룹방',
      'members': ['botA', 'botB'],
    },
    {
      'id': 'grp:mixed',
      'name': '혼합 그룹방',
      'members': ['botA', 'botB', 'botMuted', 'childMuted', 'childActive'],
    },
    {
      'id': 'task:42',
      'name': '업무 #42',
      'members': ['botA', 'botB'],
    },
  ];

  List<Map<String, dynamic>> tasks = [
    {
      'id': 42,
      'title': '릴리즈 검증',
      'status': 'in_progress',
      'assignees': ['botA', 'botB'],
    },
  ];

  List<Map<String, dynamic>> messages = [
    {
      'id': 1,
      'from_id': 'me1',
      'from_alias': 'CEO',
      'to_id': 'botA',
      'room_id': 'grp:team1',
      'text': '이번 배포 상태 공유해줘',
      'sent_at': '2026-12-12T00:00:00Z',
      'delivered': 1,
    },
    {
      'id': 2,
      'from_id': 'botA',
      'from_alias': '운영봇A',
      'to_id': 'me1',
      'room_id': 'grp:team1',
      'text': '빌드와 테스트 모두 통과했습니다.',
      'sent_at': '2026-12-12T00:01:00Z',
      'delivered': 1,
    },
    {
      'id': 3,
      'from_id': 'botB',
      'from_alias': '리서치봇B',
      'to_id': 'me1',
      'room_id': 'grp:team1',
      'text': '외부 의존성 변경사항도 이상 없습니다.',
      'sent_at': '2026-12-12T00:02:00Z',
      'delivered': 1,
    },
    {
      'id': 10,
      'from_id': 'botA',
      'from_alias': '운영봇A',
      'to_id': 'me1',
      'room_id': 'task:42',
      'text': '태스크 체크리스트 1차 완료',
      'sent_at': '2026-12-12T00:03:00Z',
      'delivered': 1,
    },
    {
      'id': 20,
      'from_id': 'botA',
      'from_alias': '운영봇A',
      'to_id': 'me1',
      'room_id': 'all',
      'text': '전체방 보고입니다.',
      'sent_at': '2026-12-12T00:04:00Z',
      'delivered': 1,
    },
    {
      'id': 21,
      'from_id': 'botOffline',
      'from_alias': '오프라인봇',
      'to_id': 'me1',
      'room_id': 'all',
      'text': '오프라인 전 마지막 보고입니다.',
      'sent_at': '2026-12-12T00:05:00Z',
      'delivered': 1,
    },
    {
      'id': 30,
      'from_id': 'botMuted',
      'from_alias': '일시정지봇',
      'to_id': 'me1',
      'room_id': 'grp:mixed',
      'text': '잠시 중단 전 메시지',
      'sent_at': '2026-12-12T00:06:00Z',
      'delivered': 1,
    },
    {
      'id': 31,
      'from_id': 'host1',
      'from_alias': 'MacMiniHost',
      'to_id': 'me1',
      'room_id': 'grp:mixed',
      'text': '호스트에서 보낸 알림',
      'sent_at': '2026-12-12T00:07:00Z',
      'delivered': 1,
    },
    {
      'id': 32,
      'from_id': 'human2',
      'from_alias': 'CoFounder',
      'to_id': 'botA',
      'room_id': 'grp:mixed',
      'text': '사람이 보낸 메시지',
      'sent_at': '2026-12-12T00:08:00Z',
      'delivered': 1,
    },
    {
      'id': 40,
      'from_id': 'botA',
      'from_alias': '운영봇A',
      'to_id': 'botB',
      'room_id': 'peer:botA:botB',
      'text': '봇 간 대화 메시지',
      'sent_at': '2026-12-12T00:09:00Z',
      'delivered': 1,
    },
  ];

  List<_SentPost> get messagePosts =>
      posts.where((p) => p.path.endsWith('/api/messages')).toList();

  http.StreamedResponse _jsonResp(Object data, [int status = 200]) {
    return http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );
  }

  HubApiClient buildClient(HubProfile profile) {
    final mock = MockClient.streaming((req, bodyStream) async {
      final rawBody = await bodyStream.bytesToString();
      var decoded = <String, dynamic>{};
      if (rawBody.trim().isNotEmpty) {
        try {
          final obj = jsonDecode(rawBody);
          if (obj is Map<String, dynamic>) decoded = obj;
        } catch (_) {}
      }
      final path = req.url.path;

      if (path.endsWith('/api/stream')) {
        final ctrl = StreamController<List<int>>();
        _sse.add(ctrl);
        return http.StreamedResponse(
          ctrl.stream,
          200,
          headers: const {'content-type': 'text/event-stream'},
        );
      }

      if (path.endsWith('/api/snapshot')) {
        return _jsonResp({
          'peers': peers,
          'recent_messages': includeMessagesInSnapshot ? messages : const [],
          'rooms': rooms,
          'tasks': tasks,
          'task_counts': {'in_progress': 1},
        });
      }

      if (path.endsWith('/api/messages') && req.method == 'GET') {
        final roomParam = req.url.queryParameters['room_id'];
        final filtered =
            roomParam == null || roomParam.isEmpty || roomParam == 'history'
            ? messages
            : messages.where((m) => m['room_id'] == roomParam).toList();
        return _jsonResp({'messages': filtered, 'has_more': false});
      }

      if (path.endsWith('/api/messages') && req.method == 'POST') {
        if (failNextSend) {
          failNextSend = false;
          return _jsonResp({'error': 'temporary network failure'}, 503);
        }
        posts.add(_SentPost(path, decoded));
        return _jsonResp({'ok': true, 'id': 900 + posts.length});
      }

      if (path.endsWith('/api/messages/read') && req.method == 'POST') {
        return _jsonResp({'ok': true});
      }

      if (path.endsWith('/api/rooms') && req.method == 'GET') {
        return _jsonResp({'rooms': rooms});
      }

      if (path.endsWith('/api/tasks') && req.method == 'GET') {
        return _jsonResp({
          'tasks': tasks,
          'counts': {'in_progress': 1},
          'auto_task_enabled': false,
        });
      }

      if (path.endsWith('/api/voice/config')) {
        return _jsonResp({'livekit_enabled': false});
      }

      if (path.endsWith('/api/version')) {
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
    for (final ctrl in _sse) {
      if (!ctrl.isClosed) await ctrl.close();
    }
    _sse.clear();
  }
}

Future<HubController> _createController(
  _GroupReplyFakeHub fake, {
  AppLanguage language = AppLanguage.ko,
  bool connect = true,
  Map<String, Object>? initialPrefs,
}) async {
  SharedPreferences.setMockInitialValues({
    'peers_bridge.language.v1': language == AppLanguage.en ? 'en' : 'ko',
    ...?initialPrefs,
  });
  final controller = HubController(
    clientFactory: fake.buildClient,
    enableNotifications: false,
    defaultLanguage: language,
    standaloneUpdateFetcher: (_) async => null,
    reconnectDelays: const [Duration(milliseconds: 20)],
    maxReconnectAttempts: 1,
  );
  await controller.init();
  if (connect) {
    await controller.addAndActivateHub(
      name: 'Test Hub',
      url: 'https://hub.example.test',
      token: 'tok',
    );
  }
  return controller;
}

void main() {
  group('Track E2 — HubController group reply auto-recipient routing', () {
    test(
      'grp:*, task:*, and all replies without mentions route ONLY to parent bot sender',
      () async {
        final fake = _GroupReplyFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        // 1) grp:team1 reply (via replyToSenderId) -> ONLY botA (not [botA, botB])
        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '이 항목만 먼저 진행해줘',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botA']);
        expect(fake.messagePosts.last.body['reply_to_id'], 2);
        expect(fake.messagePosts.last.body['room_id'], 'grp:team1');

        // 2) task:42 reply (falling back to loaded room message when replyToSenderId omitted)
        await controller.loadRoomInitial('task:42');
        await controller.sendRoomMessage(
          roomId: 'task:42',
          text: '2차 점검 이어서 진행해줘',
          replyToId: 10,
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botA']);
        expect(fake.messagePosts.last.body['reply_to_id'], 10);
        expect(fake.messagePosts.last.body['room_id'], 'task:42');

        // 3) all room reply -> ONLY botA (not all online bots)
        await controller.loadRoomInitial('all');
        await controller.sendRoomMessage(
          roomId: 'all',
          text: '상세 로그 첨부해줘',
          replyToId: 20,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botA']);
        expect(fake.messagePosts.last.body['reply_to_id'], 20);
        expect(fake.messagePosts.last.body['room_id'], 'all');

        // 4) direct: and peer: rooms remain 100% untouched
        await controller.sendRoomMessage(
          roomId: 'direct:botB',
          text: '1:1 답글',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_id'], 'botB');
        expect(fake.messagePosts.last.body['to_ids'], isNull);

        await controller.sendRoomMessage(
          roomId: 'peer:botA:botB',
          text: '봇간방 개입',
          replyToId: 40,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botA', 'botB']);
      },
    );

    test(
      'boundary regex keeps auto-reply on @alliance / @전체적인 and overrides on @all / @전체',
      () async {
        final fake = _GroupReplyFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        final pool = controller.roomMembers('grp:team1');

        // Substring false-positive guard: must keep auto-reply target 'botA'
        expect(
          controller.resolveGroupReplyTarget(
            'grp:team1',
            replyToId: 2,
            replyToSenderId: 'botA',
            text: '@alliance 확인 부탁해',
            mentionPeerIds: const [],
            pool: pool,
          ),
          'botA',
        );
        expect(
          controller.resolveGroupReplyTarget(
            'grp:team1',
            replyToId: 2,
            replyToSenderId: 'botA',
            text: '@전체적인 요약만 줘',
            mentionPeerIds: const [],
            pool: pool,
          ),
          'botA',
        );
        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '@alliance 확인',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botA']);

        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '@전체적인 요약',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botA']);

        // True boundary @all / @전체 overrides auto-reply to full room pool
        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '@all 확인',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botA', 'botB']);

        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '@전체 확인',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botA', 'botB']);

        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '다같이 봐줘 @ALL!',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botA', 'botB']);
      },
    );

    test(
      'explicit mention chip or typed @BotB (label or alias) overrides auto-reply target',
      () async {
        final fake = _GroupReplyFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        // 1) Explicit mention chip overrides parent botA -> routes to botB
        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '이건 리서치 관점으로 봐줘',
          replyToId: 2,
          replyToSenderId: 'botA',
          mentionPeerIds: const ['botB'],
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botB']);

        // 2) Typed @label overrides parent botA -> routes to botB
        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '@리서치봇B 교차 검증해줘',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botB']);

        // 3) Typed @alias overrides parent botA -> routes to botB
        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '@research_b 확인해줘',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botB']);

        // 4) Substring of alias does NOT override auto-reply target
        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '@research_b_extra 참고만 해',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botA']);
      },
    );

    test(
      'all room respects includeOfflineInAll pool scope for offline parent',
      () async {
        final fake = _GroupReplyFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        // includeOfflineInAll: false -> offline parent NOT in onlineBots pool -> falls back to onlineBots
        expect(
          controller.resolveGroupReplyTarget(
            'all',
            replyToId: 21,
            replyToSenderId: 'botOffline',
            text: '확인',
            mentionPeerIds: const [],
            pool: controller.onlineBots,
          ),
          isNull,
        );
        await controller.sendRoomMessage(
          roomId: 'all',
          text: '온라인 봇들 확인해줘',
          replyToId: 21,
          replyToSenderId: 'botOffline',
          includeOfflineInAll: false,
        );
        final onlineIds = controller.onlineBots.map((b) => b.id).toList();
        expect(fake.messagePosts.last.body['to_ids'], onlineIds);
        expect(
          fake.messagePosts.last.body['to_ids'],
          isNot(contains('botOffline')),
        );

        // includeOfflineInAll: true -> offline parent IS in botPeers pool -> routes ONLY to botOffline
        await controller.sendRoomMessage(
          roomId: 'all',
          text: '오프라인 봇에게만 남기기',
          replyToId: 21,
          replyToSenderId: 'botOffline',
          includeOfflineInAll: true,
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botOffline']);

        // Explicit @offline_d mention in all room still overrides auto-reply even when includeOfflineInAll is false
        await controller.sendRoomMessage(
          roomId: 'all',
          text: '@offline_d 복귀하면 확인해줘',
          replyToId: 20,
          replyToSenderId: 'botA',
          includeOfflineInAll: false,
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botOffline']);
      },
    );

    test(
      'muted, self, human parent falls back cleanly; openbot-host resolves to non-muted child in pool',
      () async {
        final fake = _GroupReplyFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(fake);
        addTearDown(controller.dispose);

        final mixedPool = controller.roomMembers('grp:mixed');
        final mixedPoolIds = mixedPool.map((b) => b.id).toList();

        // 1) Muted parent -> returns null, falls back to room pool
        expect(
          controller.resolveGroupReplyTarget(
            'grp:mixed',
            replyToId: 30,
            replyToSenderId: 'botMuted',
            text: '확인',
            mentionPeerIds: const [],
            pool: mixedPool,
          ),
          isNull,
        );
        await controller.sendRoomMessage(
          roomId: 'grp:mixed',
          text: '일시정지 봇 글에 답글',
          replyToId: 30,
          replyToSenderId: 'botMuted',
        );
        expect(fake.messagePosts.last.body['to_ids'], mixedPoolIds);

        // 2) Self / dashboard / human / other human peer -> returns null, falls back to room pool
        for (final humanSender in ['me1', 'dashboard', 'human', 'human2']) {
          expect(
            controller.resolveGroupReplyTarget(
              'grp:mixed',
              replyToId: 1,
              replyToSenderId: humanSender,
              text: '추가 확인',
              mentionPeerIds: const [],
              pool: mixedPool,
            ),
            isNull,
            reason: 'human sender "$humanSender" must not auto-route',
          );
        }
        await controller.sendRoomMessage(
          roomId: 'grp:team1',
          text: '내 글에 덧붙임',
          replyToId: 1,
          replyToSenderId: 'me1',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['botA', 'botB']);

        // 3) openbot-host parent -> resolves to non-muted child agent in pool (skipping childMuted)
        expect(
          controller.resolveGroupReplyTarget(
            'grp:mixed',
            replyToId: 31,
            replyToSenderId: 'host1',
            text: '호스트 알림 확인',
            mentionPeerIds: const [],
            pool: mixedPool,
          ),
          'childActive',
        );
        await controller.sendRoomMessage(
          roomId: 'grp:mixed',
          text: '호스트 알림 확인',
          replyToId: 31,
          replyToSenderId: 'host1',
        );
        expect(fake.messagePosts.last.body['to_ids'], ['childActive']);

        // 4) openbot-host with ONLY muted child in pool -> returns null
        final onlyMutedChildPool = mixedPool
            .where((p) => p.id != 'childActive')
            .toList();
        expect(
          controller.resolveGroupReplyTarget(
            'grp:mixed',
            replyToId: 31,
            replyToSenderId: 'host1',
            text: '호스트 알림 확인',
            mentionPeerIds: const [],
            pool: onlyMutedChildPool,
          ),
          isNull,
        );
      },
    );

    test(
      'OutboxItem JSON round-trip (with & without replyToSenderId) and flushOutbox preserves target without preloaded room messages',
      () async {
        // 1) Round-trip with replyToSenderId
        const itemWithSender = OutboxItem(
          id: 'ob-1',
          roomId: 'grp:team1',
          text: '오프라인 답글',
          createdAt: '2026-12-12T01:00:00Z',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        final jsonWithSender = itemWithSender.toJson();
        expect(jsonWithSender['replyToSenderId'], 'botA');
        final parsedWithSender = OutboxItem.fromJson(jsonWithSender);
        expect(parsedWithSender.replyToId, 2);
        expect(parsedWithSender.replyToSenderId, 'botA');

        // 2) Backward-compatible legacy JSON without replyToSenderId
        final legacyJson = {
          'id': 'ob-legacy',
          'roomId': 'grp:team1',
          'text': '레거시 아웃박스',
          'createdAt': '2026-12-12T01:00:00Z',
          'replyToId': 2,
        };
        final parsedLegacy = OutboxItem.fromJson(legacyJson);
        expect(parsedLegacy.replyToId, 2);
        expect(parsedLegacy.replyToSenderId, isNull);
        expect(parsedLegacy.toJson().containsKey('replyToSenderId'), isFalse);

        // 3) Enqueue offline -> rehydrate fresh controller with NO preloaded messages -> flushOutbox routes ONLY to botA!
        final offlineFake = _GroupReplyFakeHub(
          includeMessagesInSnapshot: false,
        );
        addTearDown(offlineFake.dispose);
        final c1 = await _createController(offlineFake, connect: false);
        await c1.enqueueOutboxMessage(
          roomId: 'grp:team1',
          text: '재연결 후 자동 답장',
          replyToId: 2,
          replyToSenderId: 'botA',
        );
        expect(c1.outboxItems.length, 1);
        expect(c1.outboxItems.first.replyToSenderId, 'botA');
        c1.dispose();

        // Simulate app restart with persisted SharedPreferences outbox and empty recent_messages
        final c2 = HubController(
          clientFactory: offlineFake.buildClient,
          enableNotifications: false,
          standaloneUpdateFetcher: (_) async => null,
          reconnectDelays: const [Duration(milliseconds: 20)],
          maxReconnectAttempts: 1,
        );
        addTearDown(c2.dispose);
        await c2.init();
        expect(c2.outboxItems.length, 1);
        expect(c2.outboxItems.first.replyToSenderId, 'botA');
        expect(c2.messagesForRoom('grp:team1'), isEmpty);

        await c2.addAndActivateHub(
          name: 'Test Hub',
          url: 'https://hub.example.test',
          token: 'tok',
        );
        // Allow auto-flush on transition to live to complete
        await Future<void>.delayed(const Duration(milliseconds: 80));

        expect(c2.outboxItems, isEmpty);
        final flushed = offlineFake.messagePosts.firstWhere(
          (p) => p.body['text'] == '재연결 후 자동 답장',
        );
        expect(flushed.body['to_ids'], ['botA']);
        expect(flushed.body['reply_to_id'], 2);
        expect(flushed.body['room_id'], 'grp:team1');
      },
    );
  });

  group('Track E2 — ChatRoomScreen reply banner & auto-routing widget tests', () {
    testWidgets(
      'grp:* reply banner shows auto-target at 360x640 @ 1.3x with zero overflow, routes to BotA, and @BotB overrides',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final errors = <FlutterErrorDetails>[];
        final prevOnError = FlutterError.onError;
        FlutterError.onError = (details) {
          errors.add(details);
        };
        addTearDown(() => FlutterError.onError = prevOnError);

        final fake = _GroupReplyFakeHub();
        addTearDown(fake.dispose);
        final controller = await _createController(
          fake,
          language: AppLanguage.ko,
        );
        addTearDown(controller.dispose);

        await tester.pumpWidget(
          MediaQuery(
            data: const MediaQueryData(
              size: Size(360, 640),
              textScaler: TextScaler.linear(1.3),
            ),
            child: MaterialApp(
              theme: buildLightTheme(),
              darkTheme: buildDarkTheme(),
              themeMode: ThemeMode.dark,
              home: ChatRoomScreen(controller: controller, roomId: 'grp:team1'),
            ),
          ),
        );
        await tester.pumpAndSettle();

        // Tap Reply on botA's message (id: 2)
        final replyBtn = find.byKey(const ValueKey('msg-reply-2'));
        expect(replyBtn, findsOneWidget);
        await tester.ensureVisible(replyBtn);
        await tester.tap(replyBtn);
        await tester.pumpAndSettle();

        // Reply banner renders subtle auto-target subtitle with Key('chat-reply-auto-target')
        final autoTargetFinder = find.byKey(const Key('chat-reply-auto-target'));
        expect(autoTargetFinder, findsOneWidget);
        expect(
          tester.widget<Text>(autoTargetFinder).data,
          '→ 운영봇A에게만 답장',
        );
        expect(errors, isEmpty);

        // Send reply without explicit mention -> routes ONLY to botA
        await tester.enterText(find.byType(TextField), '확인 완료, 진행해줘');
        await tester.pumpAndSettle();
        expect(autoTargetFinder, findsOneWidget);
        expect(errors, isEmpty);

        await tester.tap(find.byKey(const ValueKey('chat-send-btn')));
        await tester.pumpAndSettle();

        expect(fake.messagePosts, hasLength(1));
        expect(fake.messagePosts.last.body['to_ids'], ['botA']);
        expect(fake.messagePosts.last.body['reply_to_id'], 2);
        expect(fake.messagePosts.last.body['text'], '확인 완료, 진행해줘');

        // Tap Reply on botA's message again, then type explicit @리서치봇B -> hides auto-target subtitle & routes ONLY to botB
        await tester.ensureVisible(replyBtn);
        await tester.tap(replyBtn);
        await tester.pumpAndSettle();
        expect(autoTargetFinder, findsOneWidget);

        await tester.enterText(find.byType(TextField), '@리서치봇B 대신 검토해줘');
        await tester.pumpAndSettle();
        expect(autoTargetFinder, findsNothing);

        await tester.tap(find.byKey(const ValueKey('chat-send-btn')));
        await tester.pumpAndSettle();

        expect(fake.messagePosts, hasLength(2));
        expect(fake.messagePosts.last.body['to_ids'], ['botB']);
        expect(fake.messagePosts.last.body['reply_to_id'], 2);
        expect(errors, isEmpty);

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
    );

    testWidgets(
      'English locale shows "→ Replying to <name>" and optimistic retry preserves replyToSenderId after _replyTo clears',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(tester.view.reset);

        final fake = _GroupReplyFakeHub(failNextSend: true);
        addTearDown(fake.dispose);
        final controller = await _createController(
          fake,
          language: AppLanguage.en,
        );
        addTearDown(controller.dispose);

        await tester.pumpWidget(
          MediaQuery(
            data: const MediaQueryData(
              size: Size(360, 640),
              textScaler: TextScaler.linear(1.3),
            ),
            child: MaterialApp(
              theme: buildLightTheme(),
              themeMode: ThemeMode.light,
              home: ChatRoomScreen(controller: controller, roomId: 'grp:team1'),
            ),
          ),
        );
        await tester.pumpAndSettle();

        final replyBtn = find.byKey(const ValueKey('msg-reply-2'));
        await tester.ensureVisible(replyBtn);
        await tester.tap(replyBtn);
        await tester.pumpAndSettle();

        final autoTargetFinder = find.byKey(const Key('chat-reply-auto-target'));
        expect(autoTargetFinder, findsOneWidget);
        expect(
          tester.widget<Text>(autoTargetFinder).data,
          '→ Replying to 운영봇A',
        );

        // First send fails -> _replyTo is cleared, failed optimistic message appears
        await tester.enterText(find.byType(TextField), 'Retry reply test');
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('chat-send-btn')));
        await tester.pumpAndSettle();

        expect(fake.messagePosts, isEmpty);
        expect(autoTargetFinder, findsNothing);

        // Tap Retry on the failed optimistic message -> still routes ONLY to botA!
        final retryFinder = find.text('Retry');
        expect(retryFinder, findsOneWidget);
        await tester.ensureVisible(retryFinder);
        await tester.tap(retryFinder);
        await tester.pumpAndSettle();

        expect(fake.messagePosts, hasLength(1));
        expect(fake.messagePosts.last.body['to_ids'], ['botA']);
        expect(fake.messagePosts.last.body['reply_to_id'], 2);
        expect(fake.messagePosts.last.body['text'], 'Retry reply test');

        await tester.pumpWidget(const SizedBox.shrink());
        await tester.pump();
      },
    );
  });
}
