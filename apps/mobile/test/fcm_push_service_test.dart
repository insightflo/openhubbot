import 'dart:async';
import 'dart:convert';

import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:peers_bridge_mobile/services/background_alert_service.dart';
import 'package:peers_bridge_mobile/services/fcm_push_service.dart';
import 'package:peers_bridge_mobile/services/hub_api_client.dart';
import 'package:peers_bridge_mobile/state/hub_controller.dart';

class _FakeFcmTransport implements FcmTransport {
  _FakeFcmTransport({
    this.initResult = true,
    this.token = 'fcm-token-1',
  });

  final bool initResult;
  String? token;
  FcmAlertPayload? initialMessage;
  bool deleteTokenCalled = false;
  bool backgroundHandlerRegistered = false;

  final StreamController<String> tokenRefreshController =
      StreamController<String>.broadcast();
  final StreamController<FcmAlertPayload> foregroundController =
      StreamController<FcmAlertPayload>.broadcast();
  final StreamController<FcmAlertPayload> openedController =
      StreamController<FcmAlertPayload>.broadcast();

  @override
  Future<bool> initialize() async => initResult;

  @override
  Future<String?> getToken() async => token;

  @override
  Future<void> deleteToken() async {
    deleteTokenCalled = true;
  }

  @override
  Stream<String> get onTokenRefresh => tokenRefreshController.stream;

  @override
  Stream<FcmAlertPayload> get onForegroundMessage =>
      foregroundController.stream;

  @override
  Stream<FcmAlertPayload> get onMessageOpenedApp => openedController.stream;

  @override
  Future<FcmAlertPayload?> getInitialMessage() async => initialMessage;

  @override
  void registerBackgroundHandler(BackgroundMessageHandler handler) {
    backgroundHandlerRegistered = true;
  }

  Future<void> close() async {
    await tokenRefreshController.close();
    await foregroundController.close();
    await openedController.close();
  }
}

http.StreamedResponse _jsonResp(Object data, [int status = 200]) =>
    http.StreamedResponse(
      Stream.value(utf8.encode(jsonEncode(data))),
      status,
      headers: const {'content-type': 'application/json; charset=utf-8'},
    );

class _FakePushHub {
  _FakePushHub({this.fcmEnabled = true});

  bool fcmEnabled;
  final List<({String method, String path, Map<String, dynamic>? body})>
  requests = [];
  final List<StreamController<List<int>>> _streams = [];

  late final http.Client client = MockClient.streaming((
    request,
    bodyStream,
  ) async {
    final rawBody = await bodyStream.bytesToString();
    Map<String, dynamic>? body;
    if (rawBody.trim().isNotEmpty) {
      try {
        final decoded = jsonDecode(rawBody);
        if (decoded is Map<String, dynamic>) body = decoded;
      } catch (_) {}
    }
    requests.add((
      method: request.method,
      path: request.url.path,
      body: body,
    ));

    if (request.url.path == '/api/stream') {
      final ctrl = StreamController<List<int>>();
      ctrl.add(utf8.encode(': connected\n\n'));
      _streams.add(ctrl);
      return http.StreamedResponse(
        ctrl.stream,
        200,
        headers: const {'content-type': 'text/event-stream'},
      );
    }
    if (request.url.path == '/api/snapshot') {
      return _jsonResp({
        'peers': [
          {
            'id': 'op01',
            'alias': 'Operator',
            'role': 'human',
            'status': 'online',
          },
        ],
        'recent_messages': const [],
        'rooms': const [],
        'tasks': const [],
        'task_counts': const {},
      });
    }
    if (request.url.path == '/api/push/capabilities') {
      return _jsonResp({
        'web_push': {'enabled': false, 'count': 0},
        'fcm': {
          'enabled': fcmEnabled,
          'project_id': fcmEnabled ? 'demo-proj' : null,
          'active_devices': fcmEnabled ? 1 : 0,
        },
      });
    }
    if (request.url.path == '/api/push/fcm/register' &&
        request.method == 'POST') {
      return _jsonResp({
        'ok': true,
        'id': 7,
        'active_devices': 1,
        'privacy_mode': body?['privacy_mode'] ?? 'minimal',
      });
    }
    if (request.url.path == '/api/push/fcm/register' &&
        request.method == 'DELETE') {
      return _jsonResp({'ok': true, 'revoked': true});
    }
    return _jsonResp({'ok': true});
  });

  void dispose() {
    for (final s in _streams) {
      s.close();
    }
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const bgChannel = MethodChannel(BackgroundAlertService.channelName);
  final messenger =
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });

  tearDown(() {
    messenger.setMockMethodCallHandler(bgChannel, null);
  });

  group('FcmAlertPayload parsing & dedup helpers', () {
    test('uses exact 4200 + (messageId % 50000) notification id formula', () {
      expect(fcmNotificationIdForPayload(messageId: 1), 4201);
      expect(fcmNotificationIdForPayload(messageId: 50005), 4205);

      final payload = FcmAlertPayload.fromMap({
        'type': 'message',
        'hub_id': 'default',
        'room_id': 'topic:ops',
        'message_id': '1234',
        'tag': 'room-topic:ops',
        'route': '#room=topic:ops',
      });
      expect(payload.messageId, 1234);
      expect(payload.notificationId(), 4200 + (1234 % 50000));
      // When message_id is present, tag is omitted so (null, 4200+id) matches
      // HubAlertService.kt and foreground SSE notifications directly.
      expect(payload.resolveTag(), isNull);
      expect(payload.resolveRoute(), '#room=topic:ops');
      expect(payload.isMinimal, isTrue);
    });

    test('minimal mode hides body and uses clean type-aware fallback text', () {
      final msg = FcmAlertPayload.fromMap({
        'type': 'message',
        'room_id': 'direct:bot1',
        'message_id': '99',
      });
      expect(msg.isMinimal, isTrue);
      expect(msg.resolveDisplayContent().title, '새 알림');
      expect(msg.resolveDisplayContent().body, '탭하여 확인');

      final approval = FcmAlertPayload.fromMap({
        'type': 'approval',
        'approval_id': '7',
      });
      expect(approval.resolveDisplayContent().title, '승인 요청');
      expect(approval.resolveRoute(), '#object=approval:7');
      expect(approval.resolveTag(), 'approval-7');
      expect(approval.notificationId(), greaterThanOrEqualTo(54200));

      final preview = FcmAlertPayload.fromMap({
        'type': 'message',
        'room_id': 'all',
        'message_id': '100',
        'title': '리서처',
        'body': '배포 완료되었습니다.',
      });
      expect(preview.isMinimal, isFalse);
      expect(preview.resolveDisplayContent().title, '리서처');
      expect(preview.resolveDisplayContent().body, '배포 완료되었습니다.');
    });

    test('malformed fragment route is rejected and falls back safely', () {
      final bad = FcmAlertPayload.fromMap({
        'type': 'message',
        'room_id': 'direct:hubbot',
        'route': '#unknown=bad?foo=bar',
      });
      expect(bad.resolveRoute(), '#room=direct:hubbot');

      final board = FcmAlertPayload.fromMap({
        'type': 'task_review',
        'route': '/board',
      });
      expect(board.resolveRoute(), '/board');
    });

    test('shouldShowFcmAlert enforces enabled, quiet hours, seen-ID set, and open room', () {
      expect(
        shouldShowFcmAlert(
          notificationsEnabled: false,
          isQuietHours: false,
          seenMsgIds: const {},
          messageId: 10,
        ),
        isFalse,
      );
      expect(
        shouldShowFcmAlert(
          notificationsEnabled: true,
          isQuietHours: true,
          seenMsgIds: const {},
          messageId: 10,
        ),
        isFalse,
      );
      expect(
        shouldShowFcmAlert(
          notificationsEnabled: true,
          isQuietHours: false,
          seenMsgIds: const {50},
          messageId: 50,
        ),
        isFalse,
      );
      // Out-of-order lower ID (49) must still show when only 50 was seen.
      expect(
        shouldShowFcmAlert(
          notificationsEnabled: true,
          isQuietHours: false,
          seenMsgIds: const {50},
          messageId: 49,
        ),
        isTrue,
      );
      expect(
        shouldShowFcmAlert(
          notificationsEnabled: true,
          isQuietHours: false,
          seenMsgIds: const {50},
          messageId: 51,
          roomId: 'direct:bot1',
          currentlyOpenRoomId: 'direct:bot1',
        ),
        isFalse,
      );
      expect(
        shouldShowFcmAlert(
          notificationsEnabled: true,
          isQuietHours: false,
          seenMsgIds: const {50},
          messageId: 51,
          roomId: 'direct:bot1',
          currentlyOpenRoomId: 'direct:bot2',
        ),
        isTrue,
      );
    });

    test('out-of-order seen-ID list shows 101 then 100 once, dedups duplicate 100, and caps at 200', () async {
      final capped = List<int>.generate(205, (i) => i + 1).fold<List<int>>(
        const [],
        (acc, id) => appendBoundedSeenMsgId(acc, id),
      );
      expect(capped, hasLength(kFcmMaxSeenMsgIds));
      expect(capped.first, 6);
      expect(capped.last, 205);

      SharedPreferences.setMockInitialValues({
        kFcmRegisteredHubIdPrefKey: 'hub-ooo',
      });
      final shown = <int?>[];
      Future<void> sink({
        int? id,
        required String title,
        required String body,
        String? payload,
        String? tag,
      }) async {
        shown.add(id);
      }

      expect(
        await handleBackgroundFcmData(
          {'type': 'message', 'room_id': 'direct:bot1', 'message_id': '101'},
          localAlertDispatcher: sink,
        ),
        isTrue,
      );
      expect(
        await handleBackgroundFcmData(
          {'type': 'message', 'room_id': 'direct:bot1', 'message_id': '100'},
          localAlertDispatcher: sink,
        ),
        isTrue,
      );
      expect(
        await handleBackgroundFcmData(
          {'type': 'message', 'room_id': 'direct:bot1', 'message_id': '100'},
          localAlertDispatcher: sink,
        ),
        isFalse,
      );
      expect(shown, [4200 + 101, 4200 + 100]);
    });

    test('shouldStartBackgroundSseService suppresses HubAlertService when FCM is active', () {
      expect(
        shouldStartBackgroundSseService(
          backgroundAlertsEnabled: true,
          hasActiveHub: true,
          isDemoHub: false,
          fcmActiveForActiveHub: true,
        ),
        isFalse,
      );
      expect(
        shouldStartBackgroundSseService(
          backgroundAlertsEnabled: true,
          hasActiveHub: true,
          isDemoHub: false,
          fcmActiveForActiveHub: false,
        ),
        isTrue,
      );
      expect(
        shouldStartBackgroundSseService(
          backgroundAlertsEnabled: false,
          hasActiveHub: true,
          isDemoHub: false,
          fcmActiveForActiveHub: false,
        ),
        isFalse,
      );
    });
  });

  group('FcmPushService lifecycle & HubController integration', () {
    test('registers stable device_id, handles token refresh, and revokes cleanly', () async {
      final transport = _FakeFcmTransport(token: 'tok-initial');
      final hub = _FakePushHub(fcmEnabled: true);
      addTearDown(() async {
        await transport.close();
        hub.dispose();
      });

      final service = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        deviceIdGenerator: () => 'device-uuid-stable-1',
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {},
      );
      final client = HubApiClient(
        baseUrl: 'https://hub.test',
        token: 'secret',
        httpClient: hub.client,
      );
      addTearDown(client.close);

      final ok = await service.syncRegistrationForHub(
        client: client,
        hubId: 'hub1',
        appVersion: '0.8.78',
      );
      expect(ok, isTrue);
      expect(transport.backgroundHandlerRegistered, isTrue);
      expect(service.isRegisteredForHub('hub1'), isTrue);

      final post1 = hub.requests.singleWhere(
        (r) => r.method == 'POST' && r.path == '/api/push/fcm/register',
      );
      expect(post1.body?['device_id'], 'device-uuid-stable-1');
      expect(post1.body?['token'], 'tok-initial');
      expect(post1.body?['platform'], 'android');
      expect(post1.body?['privacy_mode'], 'minimal');

      // Token refresh re-registers with the same device_id.
      transport.tokenRefreshController.add('tok-refreshed');
      await Future<void>.delayed(Duration.zero);
      await Future<void>.delayed(Duration.zero);
      final posts = hub.requests
          .where((r) => r.method == 'POST' && r.path == '/api/push/fcm/register')
          .toList();
      expect(posts, hasLength(2));
      expect(posts.last.body?['device_id'], 'device-uuid-stable-1');
      expect(posts.last.body?['token'], 'tok-refreshed');

      // Revoke sends DELETE with device_id + current token and clears registration.
      final revoked = await service.revokeRegistration(
        client: client,
        hubId: 'hub1',
      );
      expect(revoked, isTrue);
      expect(service.isRegisteredForHub('hub1'), isFalse);
      final del = hub.requests.singleWhere(
        (r) => r.method == 'DELETE' && r.path == '/api/push/fcm/register',
      );
      expect(del.body?['device_id'], 'device-uuid-stable-1');
      expect(del.body?['token'], 'tok-refreshed');
    });

    test('gracefully returns false when Firebase initialization fails (OSS build)', () async {
      final transport = _FakeFcmTransport(initResult: false);
      final hub = _FakePushHub(fcmEnabled: true);
      addTearDown(() async {
        await transport.close();
        hub.dispose();
      });

      final service = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {},
      );
      final client = HubApiClient(
        baseUrl: 'https://hub.test',
        token: 'secret',
        httpClient: hub.client,
      );
      addTearDown(client.close);

      final ok = await service.syncRegistrationForHub(
        client: client,
        hubId: 'hub1',
        appVersion: '0.8.78',
      );
      expect(ok, isFalse);
      expect(service.isAvailable, isFalse);
      expect(service.isRegistered, isFalse);
      expect(
        hub.requests.where((r) => r.path == '/api/push/fcm/register'),
        isEmpty,
      );
    });

    test('HubController stops HubAlertService when FCM activates and revokes on opt-out', () async {
      final bgCalls = <MethodCall>[];
      messenger.setMockMethodCallHandler(bgChannel, (call) async {
        bgCalls.add(call);
        return call.method == 'start' || call.method == 'isRunning'
            ? true
            : null;
      });

      final transport = _FakeFcmTransport(token: 'tok-live');
      final dispatched = <({int? id, String title, String body, String? payload, String? tag})>[];
      final fcmService = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        deviceIdGenerator: () => 'dev-1',
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
          dispatched.add((
            id: id,
            title: title,
            body: body,
            payload: payload,
            tag: tag,
          ));
        },
      );
      final hub = _FakePushHub(fcmEnabled: true);
      addTearDown(() async {
        await transport.close();
        hub.dispose();
      });

      SharedPreferences.setMockInitialValues({
        'peers_bridge.hubs.v1': jsonEncode([
          {
            'id': 'hub1',
            'name': 'Hub 1',
            'url': 'https://hub.test',
            'token': 'secret',
          },
        ]),
        'peers_bridge.active_hub.v1': 'hub1',
        'peers_bridge.bg_alerts_enabled.v1': true,
      });

      final controller = HubController(
        enableNotifications: true,
        fcmPushService: fcmService,
        backgroundAlertService: BackgroundAlertService(
          channel: bgChannel,
          isAndroidOverride: true,
        ),
        clientFactory: (profile) => HubApiClient(
          baseUrl: profile.url,
          token: profile.token,
          httpClient: hub.client,
        ),
      );
      addTearDown(() async {
        controller.disconnect();
        controller.dispose();
        await Future<void>.delayed(Duration.zero);
      });

      await controller.init();
      // Let async _syncFcmRegistration finish and stop HubAlertService.
      for (var i = 0; i < 6; i++) {
        await Future<void>.delayed(Duration.zero);
      }

      expect(controller.fcmActiveForActiveHub, isTrue);
      expect(controller.pushCapabilities?.fcmEnabled, isTrue);
      expect(bgCalls.any((c) => c.method == 'stop'), isTrue);

      // Foreground FCM payload dispatches once and deduplicates repeat message_id.
      transport.foregroundController.add(
        FcmAlertPayload.fromMap({
          'type': 'message',
          'room_id': 'direct:bot1',
          'message_id': '200',
        }),
      );
      transport.foregroundController.add(
        FcmAlertPayload.fromMap({
          'type': 'message',
          'room_id': 'direct:bot1',
          'message_id': '200',
        }),
      );
      for (var i = 0; i < 6; i++) {
        await Future<void>.delayed(Duration.zero);
      }
      expect(dispatched, hasLength(1));
      expect(dispatched.single.id, 4200 + (200 % 50000));
      expect(dispatched.single.title, '새 알림');
      expect(dispatched.single.tag, isNull);
      expect(dispatched.single.payload, '#room=direct:bot1');

      // Opting out of notifications revokes FCM token.
      await controller.setNotificationsEnabled(false);
      for (var i = 0; i < 4; i++) {
        await Future<void>.delayed(Duration.zero);
      }
      expect(controller.fcmActiveForActiveHub, isFalse);
      expect(
        hub.requests.any(
          (r) => r.method == 'DELETE' && r.path == '/api/push/fcm/register',
        ),
        isTrue,
      );
    });
    test('hub-scoped watermarks prevent Hub A message IDs from suppressing Hub B', () async {
      final transport = _FakeFcmTransport(token: 'tok-live');
      final dispatched = <int?>[];
      final service = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
          dispatched.add(id);
        },
      );
      addTearDown(transport.close);

      await service.recordLastSeenMessageId(5000, hubId: 'hub-alpha');
      expect(await service.getLastSeenMessageId(hubId: 'hub-alpha'), 5000);
      expect(await service.getLastSeenMessageId(hubId: 'hub-beta'), 0);

      // Message ID 100 on hub-beta must still notify even though hub-alpha is at 5000.
      final shown = await service.handleForegroundPayload(
        FcmAlertPayload.fromMap({
          'type': 'message',
          'room_id': 'direct:bot1',
          'message_id': '100',
        }),
        notificationsEnabled: true,
        isQuietHours: false,
        highestNotifiedMsgId: 0,
        hubId: 'hub-beta',
      );
      expect(shown, isTrue);
      expect(dispatched, [4200 + (100 % 50000)]);
      expect(await service.getLastSeenMessageId(hubId: 'hub-beta'), 100);
      expect(await service.getLastSeenMessageId(hubId: 'hub-alpha'), 5000);
    });

    test('failed offline revoke preserves persisted registration and marks pending revoke', () async {
      final transport = _FakeFcmTransport(token: 'tok-stale');
      var failDelete = true;
      final client = HubApiClient(
        baseUrl: 'https://hub.test',
        token: 'secret',
        httpClient: MockClient((request) async {
          if (request.url.path == '/api/push/capabilities') {
            return http.Response(
              jsonEncode({
                'web_push': {'enabled': false, 'count': 0},
                'fcm': {'enabled': true, 'active_devices': 1},
              }),
              200,
              headers: const {'content-type': 'application/json'},
            );
          }
          if (request.url.path == '/api/push/fcm/register' &&
              request.method == 'POST') {
            return http.Response(
              jsonEncode({'ok': true, 'id': 1, 'active_devices': 1}),
              200,
              headers: const {'content-type': 'application/json'},
            );
          }
          if (request.url.path == '/api/push/fcm/register' &&
              request.method == 'DELETE') {
            return failDelete
                ? http.Response('{"ok":false}', 503)
                : http.Response('{"ok":true,"revoked":true}', 200);
          }
          return http.Response('{"ok":true}', 200);
        }),
      );
      addTearDown(() async {
        client.close();
        await transport.close();
      });

      final service = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        deviceIdGenerator: () => 'dev-offline-test',
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {},
      );
      final registered = await service.syncRegistrationForHub(
        client: client,
        hubId: 'hub1',
        appVersion: '0.8.78',
      );
      expect(registered, isTrue);

      // Offline DELETE failure keeps persisted registration + marks pending revoke.
      final firstRevoke = await service.revokeRegistration(
        client: client,
        hubId: 'hub1',
      );
      expect(firstRevoke, isFalse);
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString(kFcmRegisteredHubIdPrefKey), 'hub1');
      expect(prefs.getString(kFcmRegisteredTokenPrefKey), 'tok-stale');
      expect(prefs.getString(kFcmPendingRevokeHubIdPrefKey), 'hub1');
      expect(prefs.getString(kFcmPendingRevokeTokenPrefKey), 'tok-stale');
      expect(service.isRegisteredForHub('hub1'), isFalse);

      // Subsequent successful revoke clears persisted + pending-revoke keys.
      failDelete = false;
      final retryRevoke = await service.revokeRegistration(
        client: client,
        hubId: 'hub1',
      );
      expect(retryRevoke, isTrue);
      expect(prefs.getString(kFcmRegisteredHubIdPrefKey), isNull);
      expect(prefs.getString(kFcmRegisteredTokenPrefKey), isNull);
      expect(prefs.getString(kFcmPendingRevokeHubIdPrefKey), isNull);
      expect(prefs.getString(kFcmPendingRevokeTokenPrefKey), isNull);
    });
  });

  group('Minimal-mode background preview fetch', () {
    Map<String, Object> seedHubPrefs({
      String hubId = 'hub-1',
      String token = 'tok-secret',
    }) => {
      kFcmRegisteredHubIdPrefKey: hubId,
      'peers_bridge.hubs.v1': jsonEncode([
        {
          'id': hubId,
          'name': 'Hub 1',
          'url': 'https://hub1.test',
          'token': token,
          'cfAccessClientId': 'cf-id',
          'cfAccessClientSecret': 'cf-sec',
          'extraHeaders': {'Cookie': 'CF_Authorization=abc'},
        },
      ]),
    };

    test('① fetch success shows sender and clipped text once', () async {
      SharedPreferences.setMockInitialValues(seedHubPrefs());
      Uri? requestedUri;
      Map<String, String>? requestedHeaders;
      final longText = List.filled(40, '배포완료').join(' ');
      final mockHttp = MockClient((request) async {
        requestedUri = request.url;
        requestedHeaders = request.headers;
        return http.Response(
          jsonEncode({
            'messages': [
              {
                'id': 321,
                'from_alias': '릴리스봇',
                'text': longText,
              },
            ],
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });
      addTearDown(mockHttp.close);

      final shown = <({String title, String body})>[];
      final result = await handleBackgroundFcmData(
        {
          'type': 'message',
          'hub_id': 'default',
          'room_id': 'topic:ops',
          'message_id': '321',
        },
        previewFetcher: ({required payload, required prefs, required registeredHubId}) =>
            fetchMinimalFcmPreview(
              payload: payload,
              prefs: prefs,
              registeredHubId: registeredHubId,
              httpClient: mockHttp,
            ),
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
          shown.add((title: title, body: body));
        },
      );
      expect(result, isTrue);
      expect(requestedUri?.path, '/api/messages');
      expect(requestedUri?.queryParameters['since_id'], '320');
      expect(requestedUri?.queryParameters['limit'], '10');
      expect(requestedUri?.queryParameters.containsKey('room_id'), isFalse);
      expect(requestedHeaders?['Authorization'], 'Bearer tok-secret');
      expect(requestedHeaders?['CF-Access-Client-Id'], 'cf-id');
      expect(requestedHeaders?['Cookie'], 'CF_Authorization=abc');
      expect(shown, hasLength(1));
      expect(shown.single.title, '릴리스봇');
      expect(shown.single.body.length, lessThanOrEqualTo(kFcmPreviewMaxChars + 1));
      expect(shown.single.body.endsWith('…'), isTrue);
    });

    test('② timeout falls back cleanly and shows generic notification once', () async {
      SharedPreferences.setMockInitialValues(seedHubPrefs());
      final slowClient = MockClient((request) async {
        await Future<void>.delayed(const Duration(milliseconds: 200));
        return http.Response('{"messages":[]}', 200);
      });
      addTearDown(slowClient.close);

      final shown = <({String title, String body})>[];
      final result = await handleBackgroundFcmData(
        {
          'type': 'message',
          'hub_id': 'default',
          'room_id': 'topic:ops',
          'message_id': '322',
        },
        previewFetcher: ({required payload, required prefs, required registeredHubId}) =>
            fetchMinimalFcmPreview(
              payload: payload,
              prefs: prefs,
              registeredHubId: registeredHubId,
              httpClient: slowClient,
              timeout: const Duration(milliseconds: 20),
            ),
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
          shown.add((title: title, body: body));
        },
      );
      expect(result, isTrue);
      expect(shown, [(title: '새 알림', body: '탭하여 확인')]);
    });

    test('③ HTTP 401 falls back cleanly and shows generic notification once', () async {
      SharedPreferences.setMockInitialValues(seedHubPrefs());
      final unauthClient = MockClient((request) async {
        return http.Response('{"error":"unauthorized"}', 401);
      });
      addTearDown(unauthClient.close);

      final shown = <({String title, String body})>[];
      final result = await handleBackgroundFcmData(
        {
          'type': 'message',
          'hub_id': 'default',
          'room_id': 'topic:ops',
          'message_id': '323',
        },
        previewFetcher: ({required payload, required prefs, required registeredHubId}) =>
            fetchMinimalFcmPreview(
              payload: payload,
              prefs: prefs,
              registeredHubId: registeredHubId,
              httpClient: unauthClient,
            ),
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
          shown.add((title: title, body: body));
        },
      );
      expect(result, isTrue);
      expect(shown, [(title: '새 알림', body: '탭하여 확인')]);
    });

    test('④ hub-id mismatch does not fetch from wrong hub and falls back once', () async {
      SharedPreferences.setMockInitialValues(seedHubPrefs(hubId: 'hub-1'));
      var fetchCount = 0;
      final mockClient = MockClient((request) async {
        fetchCount++;
        return http.Response('{"messages":[{"id":324,"from_alias":"Wrong","text":"Leak"}]}', 200);
      });
      addTearDown(mockClient.close);

      final shown = <({String title, String body})>[];
      final result = await handleBackgroundFcmData(
        {
          'type': 'message',
          'hub_id': 'hub-other',
          'room_id': 'topic:ops',
          'message_id': '324',
        },
        previewFetcher: ({required payload, required prefs, required registeredHubId}) =>
            fetchMinimalFcmPreview(
              payload: payload,
              prefs: prefs,
              registeredHubId: registeredHubId,
              httpClient: mockClient,
            ),
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
          shown.add((title: title, body: body));
        },
      );
      expect(result, isTrue);
      expect(fetchCount, 0);
      expect(shown, [(title: '새 알림', body: '탭하여 확인')]);
    });

    test('Duet ① approval push omits room_id query param and fetches HubBot card title', () async {
      SharedPreferences.setMockInitialValues(seedHubPrefs(hubId: 'hub-1'));
      Uri? capturedUri;
      final mockClient = MockClient((request) async {
        capturedUri = request.url;
        return http.Response(
          jsonEncode({
            'messages': [
              {
                'id': 501,
                'from_display_name': '허브봇',
                'text': '[승인요청] 프로덕션 배포 승인',
              },
            ],
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });
      addTearDown(mockClient.close);

      final shown = <({int? id, String title, String body})>[];
      final result = await handleBackgroundFcmData(
        {
          'type': 'approval',
          'hub_id': 'default',
          'room_id': 'approval:7',
          'approval_id': '7',
          'message_id': '501',
          'revision': '1',
        },
        previewFetcher: ({required payload, required prefs, required registeredHubId}) =>
            fetchMinimalFcmPreview(
              payload: payload,
              prefs: prefs,
              registeredHubId: registeredHubId,
              httpClient: mockClient,
            ),
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
          shown.add((id: id, title: title, body: body));
        },
      );
      expect(result, isTrue);
      expect(capturedUri?.queryParameters.containsKey('room_id'), isFalse);
      expect(capturedUri?.queryParameters['since_id'], '500');
      expect(shown, [(id: 4200 + 501, title: '허브봇', body: '[승인요청] 프로덕션 배포 승인')]);
    });

    test('Duet ②③ approval rev 1 dedups with dup rev 1 & SSE plain messageId, while rev 2 re-alerts', () async {
      SharedPreferences.setMockInitialValues({
        kFcmRegisteredHubIdPrefKey: 'hub-rev',
      });
      final shown = <int?>[];
      Future<void> sink({
        int? id,
        required String title,
        required String body,
        String? payload,
        String? tag,
      }) async {
        shown.add(id);
      }

      // SSE rings plain messageId 500 first.
      final service = FcmPushService(
        transport: _FakeFcmTransport(),
        isAndroidOverride: true,
        localAlertDispatcher: sink,
      );
      await service.recordSeenMessageId(500, hubId: 'hub-rev');

      // FCM approval rev 1 for messageId 500 must dedup against SSE plain 500.
      final rev1AfterSse = await handleBackgroundFcmData(
        {
          'type': 'approval',
          'approval_id': '7',
          'message_id': '500',
          'revision': '1',
        },
        localAlertDispatcher: sink,
      );
      expect(rev1AfterSse, isFalse);

      // FCM approval rev 2 for same messageId 500 MUST re-alert cleanly.
      final rev2 = await handleBackgroundFcmData(
        {
          'type': 'approval',
          'approval_id': '7',
          'message_id': '500',
          'revision': '2',
        },
        localAlertDispatcher: sink,
      );
      expect(rev2, isTrue);

      // Duplicate rev 2 must be suppressed.
      final dupRev2 = await handleBackgroundFcmData(
        {
          'type': 'approval',
          'approval_id': '7',
          'message_id': '500',
          'revision': '2',
        },
        localAlertDispatcher: sink,
      );
      expect(dupRev2, isFalse);
      expect(shown, [4200 + 500]);
    });

    test('Duet ④ throwing during show does not record seen key so retry still alerts', () async {
      SharedPreferences.setMockInitialValues({
        kFcmRegisteredHubIdPrefKey: 'hub-retry',
      });
      var attempt = 0;
      final shown = <int?>[];
      Future<void> flakySink({
        int? id,
        required String title,
        required String body,
        String? payload,
        String? tag,
      }) async {
        attempt++;
        if (attempt == 1) throw StateError('simulated OS kill mid-show');
        shown.add(id);
      }

      await expectLater(
        () => handleBackgroundFcmData(
          {'type': 'message', 'room_id': 'direct:bot1', 'message_id': '777'},
          localAlertDispatcher: flakySink,
        ),
        throwsStateError,
      );

      final retry = await handleBackgroundFcmData(
        {'type': 'message', 'room_id': 'direct:bot1', 'message_id': '777'},
        localAlertDispatcher: flakySink,
      );
      expect(retry, isTrue);
      expect(shown, [4200 + 777]);
    });

    test('Duet ⑤ quiet hours bypass for approval/decision/incident_open/incident_resolve only', () async {
      final allDayQuiet = jsonEncode({'enabled': true, 'startHour': 5, 'endHour': 5});
      SharedPreferences.setMockInitialValues({
        kFcmRegisteredHubIdPrefKey: 'hub-qh',
        'peers_bridge.quietHours': allDayQuiet,
      });

      final shown = <String>[];
      Future<void> sink({
        int? id,
        required String title,
        required String body,
        String? payload,
        String? tag,
      }) async {
        shown.add(title);
      }

      final types = [
        ('approval', '901', true),
        ('decision', '902', true),
        ('incident_open', '903', true),
        ('incident_resolve', '904', true),
        ('message', '905', false),
        ('schedule_escalation', '906', false),
      ];
      for (final (type, msgId, expected) in types) {
        final ok = await handleBackgroundFcmData(
          {'type': type, 'message_id': msgId, 'title': type, 'body': 'test'},
          localAlertDispatcher: sink,
        );
        expect(ok, expected, reason: 'type=$type during quiet hours');
      }
      expect(shown, ['approval', 'decision', 'incident_open', 'incident_resolve']);
    });

    test('Duet ⑥ foreground handleForegroundPayload fetches minimal preview', () async {
      SharedPreferences.setMockInitialValues(seedHubPrefs(hubId: 'hub-fg'));
      final mockClient = MockClient((request) async {
        return http.Response(
          jsonEncode({
            'messages': [
              {
                'id': 801,
                'from_alias': '리서처',
                'text': '포그라운드 프리뷰 본문',
              },
            ],
          }),
          200,
          headers: const {'content-type': 'application/json; charset=utf-8'},
        );
      });
      addTearDown(mockClient.close);

      final transport = _FakeFcmTransport();
      addTearDown(transport.close);
      final shown = <({String title, String body})>[];
      final service = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        previewFetcher: ({required payload, required prefs, required registeredHubId}) =>
            fetchMinimalFcmPreview(
              payload: payload,
              prefs: prefs,
              registeredHubId: registeredHubId,
              httpClient: mockClient,
            ),
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
          shown.add((title: title, body: body));
        },
      );

      final ok = await service.handleForegroundPayload(
        FcmAlertPayload.fromMap({
          'type': 'message',
          'hub_id': 'default',
          'room_id': 'direct:bot1',
          'message_id': '801',
        }),
        notificationsEnabled: true,
        isQuietHours: false,
        highestNotifiedMsgId: 0,
        hubId: 'hub-fg',
      );
      expect(ok, isTrue);
      expect(shown, [(title: '리서처', body: '포그라운드 프리뷰 본문')]);
    });

    test('Duet final ① quiet hours: SSE approval rings once + FCM dedups; regular message stays quiet and unrecorded', () async {
      final sseStreams = <StreamController<List<int>>>[];
      final hubClient = MockClient.streaming((request, bodyStream) async {
        await bodyStream.bytesToString();
        if (request.url.path == '/api/stream') {
          final ctrl = StreamController<List<int>>();
          ctrl.add(utf8.encode(': connected\n\n'));
          sseStreams.add(ctrl);
          return http.StreamedResponse(
            ctrl.stream,
            200,
            headers: const {'content-type': 'text/event-stream'},
          );
        }
        if (request.url.path == '/api/snapshot') {
          return _jsonResp({
            'peers': [
              {'id': 'op01', 'alias': 'Operator', 'role': 'human', 'status': 'online'},
              {'id': 'hubbot', 'alias': '허브봇', 'role': 'hubbot', 'status': 'online'},
            ],
            'recent_messages': const [],
            'rooms': const [],
            'tasks': const [],
            'task_counts': const {},
            'hub': {'alert_message_ids': const []},
          });
        }
        if (request.url.path == '/api/push/capabilities') {
          return _jsonResp({
            'web_push': {'enabled': false, 'count': 0},
            'fcm': {'enabled': true, 'project_id': 'demo', 'active_devices': 1},
          });
        }
        if (request.url.path == '/api/push/fcm/register') {
          return _jsonResp({'ok': true, 'id': 1, 'active_devices': 1});
        }
        return _jsonResp({'ok': true});
      });
      addTearDown(() {
        for (final s in sseStreams) {
          s.close();
        }
      });

      final transport = _FakeFcmTransport(token: 'tok-qh-sse');
      addTearDown(transport.close);
      final dispatched = <({int? id, String title, String body})>[];
      final fcmService = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        deviceIdGenerator: () => 'dev-qh-sse',
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
          dispatched.add((id: id, title: title, body: body));
        },
      );

      SharedPreferences.setMockInitialValues({
        'peers_bridge.hubs.v1': jsonEncode([
          {'id': 'hub-qh-sse', 'name': 'Hub', 'url': 'https://hub.test', 'token': 'secret'},
        ]),
        'peers_bridge.active_hub.v1': 'hub-qh-sse',
        'peers_bridge.quietHours': jsonEncode({'enabled': true, 'startHour': 5, 'endHour': 5}),
      });

      final controller = HubController(
        enableNotifications: true,
        fcmPushService: fcmService,
        alertDispatcher: ({id, required title, required body, payload}) {
          dispatched.add((id: id, title: title, body: body));
        },
        clientFactory: (profile) => HubApiClient(
          baseUrl: profile.url,
          token: profile.token,
          httpClient: hubClient,
        ),
      );
      addTearDown(() async {
        controller.disconnect();
        controller.dispose();
        await Future<void>.delayed(Duration.zero);
      });

      await controller.init();
      for (var i = 0; i < 6; i++) {
        await Future<void>.delayed(Duration.zero);
      }
      expect(controller.fcmActiveForActiveHub, isTrue);

      // Regular message via SSE during quiet hours -> 0 alerts, NOT recorded in FCM seen keys.
      sseStreams.single.add(
        utf8.encode(
          'event: alert\ndata: ${jsonEncode({'message_id': 910, 'room_id': 'direct:hubbot', 'body': '일반 안내'})}\n\n',
        ),
      );
      // Urgent approval via SSE during quiet hours -> rings once and records seen key.
      sseStreams.single.add(
        utf8.encode(
          'event: alert\ndata: ${jsonEncode({'message_id': 911, 'room_id': 'direct:hubbot', 'type': 'approval', 'body': '[승인요청] 배포 승인'})}\n\n',
        ),
      );
      for (var i = 0; i < 6; i++) {
        await Future<void>.delayed(Duration.zero);
      }

      // Subsequent FCM approval rev 1 for 911 must dedup (still 1 alert total).
      transport.foregroundController.add(
        FcmAlertPayload.fromMap({
          'type': 'approval',
          'message_id': '911',
          'revision': '1',
          'title': '허브봇',
          'body': '[승인요청] 배포 승인',
        }),
      );
      for (var i = 0; i < 6; i++) {
        await Future<void>.delayed(Duration.zero);
      }

      expect(dispatched, hasLength(1));
      expect(dispatched.single.id, 4200 + 911);
      final seenKeys = await fcmService.getSeenKeys(hubId: 'hub-qh-sse');
      expect(seenKeys.contains('910'), isFalse);
      expect(seenKeys.contains('911'), isTrue);
    });

    test('Duet final ② preview race: SSE marking msgId rung mid-fetch suppresses FCM alert', () async {
      SharedPreferences.setMockInitialValues(seedHubPrefs(hubId: 'hub-race'));
      final transport = _FakeFcmTransport();
      addTearDown(transport.close);
      final shown = <int?>[];
      final service = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
          shown.add(id);
        },
      );

      var sseWon = false;
      final okFg = await service.handleForegroundPayload(
        FcmAlertPayload.fromMap({
          'type': 'message',
          'hub_id': 'default',
          'room_id': 'direct:bot1',
          'message_id': '950',
        }),
        notificationsEnabled: true,
        isQuietHours: false,
        highestNotifiedMsgId: 0,
        hubId: 'hub-race',
        hasAlreadyRung: (id) => sseWon && id == 950,
        previewFetcher: ({required payload, required prefs, required registeredHubId}) async {
          // Simulate SSE winning the race while the 5s preview fetch is in flight.
          sseWon = true;
          return (title: '봇', body: '프리뷰');
        },
      );
      expect(okFg, isFalse);
      expect(shown, isEmpty);

      // Background isolate re-check: SSE persists seen key while preview is in flight.
      final okBg = await handleBackgroundFcmData(
        {
          'type': 'message',
          'hub_id': 'default',
          'room_id': 'direct:bot1',
          'message_id': '951',
        },
        previewFetcher: ({required payload, required prefs, required registeredHubId}) async {
          await prefs.setStringList(
            fcmSeenMsgIdsPrefKeyForHub('hub-race'),
            const ['951'],
          );
          return (title: '봇', body: '프리뷰');
        },
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
          shown.add(id);
        },
      );
      expect(okBg, isFalse);
      expect(shown, isEmpty);
    });
  });

  group('Gate 3 audit P1: registration loss → HubAlertService fallback', () {
    test('(a) onTokenRefresh failure clears registration and falls back to HubAlertService', () async {
      final bgCalls = <MethodCall>[];
      messenger.setMockMethodCallHandler(bgChannel, (call) async {
        bgCalls.add(call);
        return call.method == 'start' || call.method == 'isRunning'
            ? true
            : null;
      });

      var failRegister = false;
      final sseStreams = <StreamController<List<int>>>[];
      final hubClient = MockClient.streaming((request, bodyStream) async {
        await bodyStream.bytesToString();
        if (request.url.path == '/api/stream') {
          final ctrl = StreamController<List<int>>();
          ctrl.add(utf8.encode(': connected\n\n'));
          sseStreams.add(ctrl);
          return http.StreamedResponse(
            ctrl.stream,
            200,
            headers: const {'content-type': 'text/event-stream'},
          );
        }
        if (request.url.path == '/api/snapshot') {
          return _jsonResp({
            'peers': [
              {'id': 'op01', 'alias': 'Operator', 'role': 'human', 'status': 'online'},
            ],
            'recent_messages': const [],
            'rooms': const [],
            'tasks': const [],
            'task_counts': const {},
          });
        }
        if (request.url.path == '/api/push/capabilities') {
          return _jsonResp({
            'web_push': {'enabled': false, 'count': 0},
            'fcm': {'enabled': true, 'project_id': 'demo', 'active_devices': 1},
          });
        }
        if (request.url.path == '/api/push/fcm/register' &&
            request.method == 'POST') {
          return failRegister
              ? _jsonResp({'ok': false}, 500)
              : _jsonResp({'ok': true, 'id': 1, 'active_devices': 1});
        }
        return _jsonResp({'ok': true});
      });
      addTearDown(() {
        for (final s in sseStreams) {
          s.close();
        }
      });

      final transport = _FakeFcmTransport(token: 'tok-initial');
      addTearDown(transport.close);
      final fcmService = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        deviceIdGenerator: () => 'dev-refresh-fail',
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {},
      );

      SharedPreferences.setMockInitialValues({
        'peers_bridge.hubs.v1': jsonEncode([
          {'id': 'hub-rf', 'name': 'Hub', 'url': 'https://hub.test', 'token': 'secret'},
        ]),
        'peers_bridge.active_hub.v1': 'hub-rf',
        'peers_bridge.bg_alerts_enabled.v1': true,
      });

      final controller = HubController(
        enableNotifications: true,
        fcmPushService: fcmService,
        backgroundAlertService: BackgroundAlertService(
          channel: bgChannel,
          isAndroidOverride: true,
        ),
        clientFactory: (profile) => HubApiClient(
          baseUrl: profile.url,
          token: profile.token,
          httpClient: hubClient,
        ),
      );
      addTearDown(() async {
        controller.disconnect();
        controller.dispose();
        await Future<void>.delayed(Duration.zero);
      });

      await controller.init();
      for (var i = 0; i < 6; i++) {
        await Future<void>.delayed(Duration.zero);
      }
      expect(controller.fcmActiveForActiveHub, isTrue);
      bgCalls.clear();

      // Token refresh fails with HTTP 500 -> must drop FCM and start HubAlertService.
      failRegister = true;
      transport.tokenRefreshController.add('tok-rotated');
      for (var i = 0; i < 8; i++) {
        await Future<void>.delayed(Duration.zero);
      }

      expect(controller.fcmActiveForActiveHub, isFalse);
      expect(fcmService.isRegisteredForHub('hub-rf'), isFalse);
      final prefs = await SharedPreferences.getInstance();
      expect(prefs.getString(kFcmRegisteredHubIdPrefKey), isNull);
      expect(prefs.getString(kFcmRegisteredTokenPrefKey), isNull);
      expect(bgCalls.any((c) => c.method == 'start'), isTrue);
    });

    test('(b) resume detects server revocation (active_devices == 0): re-registers or falls back', () async {
      final bgCalls = <MethodCall>[];
      messenger.setMockMethodCallHandler(bgChannel, (call) async {
        bgCalls.add(call);
        return call.method == 'start' || call.method == 'isRunning'
            ? true
            : null;
      });

      var activeDevices = 1;
      var failRegister = false;
      var registerPosts = 0;
      final sseStreams = <StreamController<List<int>>>[];
      final hubClient = MockClient.streaming((request, bodyStream) async {
        await bodyStream.bytesToString();
        if (request.url.path == '/api/stream') {
          final ctrl = StreamController<List<int>>();
          ctrl.add(utf8.encode(': connected\n\n'));
          sseStreams.add(ctrl);
          return http.StreamedResponse(
            ctrl.stream,
            200,
            headers: const {'content-type': 'text/event-stream'},
          );
        }
        if (request.url.path == '/api/snapshot') {
          return _jsonResp({
            'peers': [
              {'id': 'op01', 'alias': 'Operator', 'role': 'human', 'status': 'online'},
            ],
            'recent_messages': const [],
            'rooms': const [],
            'tasks': const [],
            'task_counts': const {},
          });
        }
        if (request.url.path == '/api/push/capabilities') {
          return _jsonResp({
            'web_push': {'enabled': false, 'count': 0},
            'fcm': {
              'enabled': true,
              'project_id': 'demo',
              'active_devices': activeDevices,
            },
          });
        }
        if (request.url.path == '/api/push/fcm/register' &&
            request.method == 'POST') {
          registerPosts++;
          return failRegister
              ? _jsonResp({'ok': false}, 503)
              : _jsonResp({'ok': true, 'id': 1, 'active_devices': 1});
        }
        return _jsonResp({'ok': true});
      });
      addTearDown(() {
        for (final s in sseStreams) {
          s.close();
        }
      });

      final transport = _FakeFcmTransport(token: 'tok-resume');
      addTearDown(transport.close);
      final fcmService = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        deviceIdGenerator: () => 'dev-resume',
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {},
      );

      SharedPreferences.setMockInitialValues({
        'peers_bridge.hubs.v1': jsonEncode([
          {'id': 'hub-rs', 'name': 'Hub', 'url': 'https://hub.test', 'token': 'secret'},
        ]),
        'peers_bridge.active_hub.v1': 'hub-rs',
        'peers_bridge.bg_alerts_enabled.v1': true,
      });

      final controller = HubController(
        enableNotifications: true,
        fcmPushService: fcmService,
        backgroundAlertService: BackgroundAlertService(
          channel: bgChannel,
          isAndroidOverride: true,
        ),
        clientFactory: (profile) => HubApiClient(
          baseUrl: profile.url,
          token: profile.token,
          httpClient: hubClient,
        ),
      );
      addTearDown(() async {
        controller.disconnect();
        controller.dispose();
        await Future<void>.delayed(Duration.zero);
      });

      await controller.init();
      for (var i = 0; i < 6; i++) {
        await Future<void>.delayed(Duration.zero);
      }
      expect(controller.fcmActiveForActiveHub, isTrue);
      expect(registerPosts, 1);

      // Server revoked device -> pause/resume re-registers cleanly.
      activeDevices = 0;
      controller.pauseForegroundStream();
      controller.resumeForegroundStream();
      for (var i = 0; i < 8; i++) {
        await Future<void>.delayed(Duration.zero);
      }
      expect(registerPosts, 2);
      expect(controller.fcmActiveForActiveHub, isTrue);

      // Server revoked again AND re-register fails -> drops FCM and starts HubAlertService.
      bgCalls.clear();
      failRegister = true;
      controller.pauseForegroundStream();
      controller.resumeForegroundStream();
      for (var i = 0; i < 8; i++) {
        await Future<void>.delayed(Duration.zero);
      }
      expect(registerPosts, 3);
      expect(controller.fcmActiveForActiveHub, isFalse);
      expect(bgCalls.any((c) => c.method == 'start'), isTrue);
    });

    test('(c) onTokenRefresh uses fresh client provider and ignores closed client', () async {
      final transport = _FakeFcmTransport(token: 'tok-1');
      addTearDown(transport.close);

      var oldClientPosts = 0;
      var newClientPosts = 0;
      final oldClient = HubApiClient(
        baseUrl: 'https://hub.test',
        token: 'secret',
        httpClient: MockClient((req) async {
          if (req.url.path == '/api/push/fcm/register' && req.method == 'POST') {
            oldClientPosts++;
          }
          if (req.url.path == '/api/push/capabilities') {
            return http.Response(
              jsonEncode({'web_push': {'enabled': false, 'count': 0}, 'fcm': {'enabled': true, 'active_devices': 1}}),
              200,
              headers: const {'content-type': 'application/json'},
            );
          }
          return http.Response('{"ok":true}', 200);
        }),
      );
      final newClient = HubApiClient(
        baseUrl: 'https://hub.test',
        token: 'secret',
        httpClient: MockClient((req) async {
          if (req.url.path == '/api/push/fcm/register' && req.method == 'POST') {
            newClientPosts++;
          }
          return http.Response('{"ok":true,"id":2,"active_devices":1}', 200);
        }),
      );
      addTearDown(() {
        oldClient.close();
        newClient.close();
      });

      HubApiClient? liveClient = oldClient;
      final service = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        deviceIdGenerator: () => 'dev-fresh-client',
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {},
      );
      service.setActiveClientProvider((hubId) => liveClient);

      expect(
        await service.syncRegistrationForHub(
          client: oldClient,
          hubId: 'hub-c',
          appVersion: '0.8.79',
        ),
        isTrue,
      );
      expect(oldClientPosts, 1);

      // Simulate reconnect replacing the client instance.
      liveClient = newClient;
      transport.tokenRefreshController.add('tok-2');
      for (var i = 0; i < 6; i++) {
        await Future<void>.delayed(Duration.zero);
      }
      expect(oldClientPosts, 1);
      expect(newClientPosts, 1);
    });

    test('(d) non-resume capabilities == null while active clears FCM and starts HubAlertService', () async {
      final bgCalls = <MethodCall>[];
      messenger.setMockMethodCallHandler(bgChannel, (call) async {
        bgCalls.add(call);
        return call.method == 'start' || call.method == 'isRunning'
            ? true
            : null;
      });

      var capabilitiesStatus = 200;
      final sseStreams = <StreamController<List<int>>>[];
      final hubClient = MockClient.streaming((request, bodyStream) async {
        await bodyStream.bytesToString();
        if (request.url.path == '/api/stream') {
          final ctrl = StreamController<List<int>>();
          ctrl.add(utf8.encode(': connected\n\n'));
          sseStreams.add(ctrl);
          return http.StreamedResponse(
            ctrl.stream,
            200,
            headers: const {'content-type': 'text/event-stream'},
          );
        }
        if (request.url.path == '/api/snapshot') {
          return _jsonResp({
            'peers': [
              {'id': 'op01', 'alias': 'Operator', 'role': 'human', 'status': 'online'},
            ],
            'recent_messages': const [],
            'rooms': const [],
            'tasks': const [],
            'task_counts': const {},
          });
        }
        if (request.url.path == '/api/push/capabilities') {
          return capabilitiesStatus == 200
              ? _jsonResp({
                  'web_push': {'enabled': false, 'count': 0},
                  'fcm': {'enabled': true, 'project_id': 'demo', 'active_devices': 1},
                })
              : _jsonResp({'error': 'not found'}, capabilitiesStatus);
        }
        if (request.url.path == '/api/push/fcm/register' &&
            request.method == 'POST') {
          return _jsonResp({'ok': true, 'id': 1, 'active_devices': 1});
        }
        return _jsonResp({'ok': true});
      });
      addTearDown(() {
        for (final s in sseStreams) {
          s.close();
        }
      });

      final transport = _FakeFcmTransport(token: 'tok-downgrade');
      addTearDown(transport.close);
      final fcmService = FcmPushService(
        transport: transport,
        isAndroidOverride: true,
        deviceIdGenerator: () => 'dev-downgrade',
        localAlertDispatcher: ({id, required title, required body, payload, tag}) async {},
      );

      SharedPreferences.setMockInitialValues({
        'peers_bridge.hubs.v1': jsonEncode([
          {'id': 'hub-dg', 'name': 'Hub', 'url': 'https://hub.test', 'token': 'secret'},
        ]),
        'peers_bridge.active_hub.v1': 'hub-dg',
        'peers_bridge.bg_alerts_enabled.v1': true,
      });

      final controller = HubController(
        enableNotifications: true,
        fcmPushService: fcmService,
        backgroundAlertService: BackgroundAlertService(
          channel: bgChannel,
          isAndroidOverride: true,
        ),
        clientFactory: (profile) => HubApiClient(
          baseUrl: profile.url,
          token: profile.token,
          httpClient: hubClient,
        ),
      );
      addTearDown(() async {
        controller.disconnect();
        controller.dispose();
        await Future<void>.delayed(Duration.zero);
      });

      await controller.init();
      for (var i = 0; i < 6; i++) {
        await Future<void>.delayed(Duration.zero);
      }
      expect(controller.fcmActiveForActiveHub, isTrue);

      // Simulate hub downgrade/404 on reconnect (non-resume capabilities == null).
      bgCalls.clear();
      capabilitiesStatus = 404;
      await controller.connectActiveHub();
      for (var i = 0; i < 8; i++) {
        await Future<void>.delayed(Duration.zero);
      }
      expect(controller.fcmActiveForActiveHub, isFalse);
      expect(fcmService.isRegisteredForHub('hub-dg'), isFalse);
      expect(bgCalls.any((c) => c.method == 'start'), isTrue);
    });
  });
}
