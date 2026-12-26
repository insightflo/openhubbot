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

    test('shouldShowFcmAlert enforces enabled, quiet hours, watermark, and open room', () {
      expect(
        shouldShowFcmAlert(
          notificationsEnabled: false,
          isQuietHours: false,
          lastSeenMsgId: 0,
          messageId: 10,
        ),
        isFalse,
      );
      expect(
        shouldShowFcmAlert(
          notificationsEnabled: true,
          isQuietHours: true,
          lastSeenMsgId: 0,
          messageId: 10,
        ),
        isFalse,
      );
      expect(
        shouldShowFcmAlert(
          notificationsEnabled: true,
          isQuietHours: false,
          lastSeenMsgId: 50,
          messageId: 50,
        ),
        isFalse,
      );
      expect(
        shouldShowFcmAlert(
          notificationsEnabled: true,
          isQuietHours: false,
          lastSeenMsgId: 50,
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
          lastSeenMsgId: 50,
          messageId: 51,
          roomId: 'direct:bot1',
          currentlyOpenRoomId: 'direct:bot2',
        ),
        isTrue,
      );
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
}
