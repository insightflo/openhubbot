import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../models/workspace_route.dart';
import 'hub_api_client.dart';
import 'notification_service.dart';

/// Shared high-importance Android notification channel matching
/// `AlertNotificationChannel` / `HubAlertService.kt` and `NotificationService`.
const String kFcmNotificationChannelId = NotificationService.alertChannelId;

/// SharedPreferences keys used across foreground and background isolates.
const String kFcmDeviceIdPrefKey = 'peers_bridge.fcm.device_id.v1';
const String kFcmRegisteredHubIdPrefKey =
    'peers_bridge.fcm.registered_hub_id.v1';
const String kFcmRegisteredTokenPrefKey = 'peers_bridge.fcm.registered_token.v1';
const String kFcmPendingRevokeHubIdPrefKey =
    'peers_bridge.fcm.pending_revoke_hub_id.v1';
const String kFcmPendingRevokeTokenPrefKey =
    'peers_bridge.fcm.pending_revoke_token.v1';
const String kFcmLastSeenMsgIdPrefKey = 'peers_bridge.fcm.last_seen_msg_id.v1';

const String _kNotifEnabledPrefKey = 'peers_bridge.notif_enabled.v1';
const String _kQuietHoursPrefKey = 'peers_bridge.quietHours';

/// Returns a hub-scoped watermark key so switching between hubs with
/// different message ID sequences never suppresses alerts for another hub.
String fcmLastSeenMsgIdPrefKeyForHub(String? hubId) {
  final raw = hubId?.trim() ?? '';
  if (raw.isEmpty) return '$kFcmLastSeenMsgIdPrefKey.default';
  final sanitized = raw.replaceAll(RegExp(r'[^a-zA-Z0-9._-]'), '_');
  return '$kFcmLastSeenMsgIdPrefKey.${sanitized.isEmpty ? 'default' : sanitized}';
}

/// Deterministic notification ID aligned with `HubAlertService.kt` and
/// `HubControllerAlertsExt`: `4200 + (messageId % 50000)`.
int fcmNotificationIdForPayload({
  int? messageId,
  String? type,
  int? objectId,
  String? tag,
}) {
  if (messageId != null && messageId > 0) {
    return 4200 + (messageId % 50000);
  }
  if (objectId != null && objectId > 0) {
    final kindOffset = switch ((type ?? '').trim().toLowerCase()) {
      'approval' => 1000,
      'task_review' => 3000,
      'schedule_escalation' => 5000,
      'incident_open' => 7000,
      'incident_resolve' => 8000,
      _ => 0,
    };
    return 54200 + ((objectId + kindOffset) % 10000);
  }
  final seed = (tag?.trim().isNotEmpty == true ? tag!.trim() : (type ?? 'alert'));
  var hash = 0;
  for (final codeUnit in seed.codeUnits) {
    hash = ((hash * 31) + codeUnit) & 0x7fffffff;
  }
  return 64200 + (hash % 10000);
}

/// Pure policy helper: returns `true` only when the legacy foreground-service
/// SSE listener (`HubAlertService`) should run.
///
/// When FCM push is active and registered for the current hub, the always-on
/// foreground notification is intentionally skipped.
bool shouldStartBackgroundSseService({
  required bool backgroundAlertsEnabled,
  required bool hasActiveHub,
  required bool isDemoHub,
  required bool fcmActiveForActiveHub,
}) {
  return backgroundAlertsEnabled &&
      hasActiveHub &&
      !isDemoHub &&
      !fcmActiveForActiveHub;
}

/// Pure gating helper used by both foreground and background FCM handlers.
bool shouldShowFcmAlert({
  required bool notificationsEnabled,
  required bool isQuietHours,
  required int lastSeenMsgId,
  int? messageId,
  String? roomId,
  String? currentlyOpenRoomId,
}) {
  if (!notificationsEnabled || isQuietHours) return false;
  if (messageId != null && messageId > 0 && lastSeenMsgId > 0) {
    if (messageId <= lastSeenMsgId) return false;
  }
  final cleanRoom = roomId?.trim() ?? '';
  final openRoom = currentlyOpenRoomId?.trim() ?? '';
  if (cleanRoom.isNotEmpty && openRoom.isNotEmpty && cleanRoom == openRoom) {
    return false;
  }
  return true;
}

/// Evaluates whether [now] falls inside persisted quiet hours JSON.
bool isWithinQuietHoursPrefs(SharedPreferences prefs, {DateTime? now}) {
  final raw = prefs.getString(_kQuietHoursPrefKey);
  if (raw == null || raw.isEmpty) return false;
  try {
    final decoded = jsonDecode(raw);
    if (decoded is! Map) return false;
    if (decoded['enabled'] != true) return false;
    final startRaw = decoded['startHour'];
    final endRaw = decoded['endHour'];
    final start = (startRaw is num ? startRaw.toInt() : 22).clamp(0, 23);
    final end = (endRaw is num ? endRaw.toInt() : 7).clamp(0, 23);
    final hour = (now ?? DateTime.now()).hour;
    if (start == end) return true;
    if (start < end) return hour >= start && hour < end;
    return hour >= start || hour < end;
  } catch (_) {
    return false;
  }
}

/// Parsed FCM `data`-only payload aligned with the PR 1 broker contract.
class FcmAlertPayload {
  const FcmAlertPayload({
    this.type = 'message',
    this.hubId = '',
    this.roomId = '',
    this.messageId,
    this.approvalId,
    this.taskId,
    this.scheduleId,
    this.route = '',
    this.tag = '',
    this.sentAt = '',
    this.title,
    this.body,
  });

  final String type;
  final String hubId;
  final String roomId;
  final int? messageId;
  final int? approvalId;
  final int? taskId;
  final int? scheduleId;
  final String route;
  final String tag;
  final String sentAt;
  final String? title;
  final String? body;

  bool get isMinimal =>
      (title == null || title!.trim().isEmpty) &&
      (body == null || body!.trim().isEmpty);

  int? get primaryObjectId => approvalId ?? taskId ?? scheduleId;

  static int? _parsePositiveInt(Object? raw) {
    if (raw == null) return null;
    if (raw is num) {
      final v = raw.toInt();
      return v > 0 ? v : null;
    }
    final parsed = int.tryParse(raw.toString().trim());
    return (parsed != null && parsed > 0) ? parsed : null;
  }

  static String _trimString(Object? raw) => raw?.toString().trim() ?? '';

  factory FcmAlertPayload.fromMap(Map<String, dynamic> data) {
    final rawType = _trimString(data['type']).toLowerCase();
    final rawTitle = _trimString(data['title']);
    final rawBody = _trimString(data['body']);
    return FcmAlertPayload(
      type: rawType.isEmpty ? 'message' : rawType,
      hubId: _trimString(data['hub_id']),
      roomId: _trimString(data['room_id']),
      messageId: _parsePositiveInt(data['message_id']),
      approvalId: _parsePositiveInt(data['approval_id']),
      taskId: _parsePositiveInt(data['task_id']),
      scheduleId: _parsePositiveInt(data['schedule_id']),
      route: _trimString(data['route']),
      tag: _trimString(data['tag']),
      sentAt: _trimString(data['sent_at']),
      title: rawTitle.isEmpty ? null : rawTitle,
      body: rawBody.isEmpty ? null : rawBody,
    );
  }

  int notificationId() => fcmNotificationIdForPayload(
    messageId: messageId,
    type: type,
    objectId: primaryObjectId,
    tag: resolveTag() ?? (roomId.isNotEmpty ? 'room-$roomId' : type),
  );

  /// Returns the Android notification tag.
  ///
  /// When [messageId] is present, intentionally returns `null` so Android's
  /// `(tag, id)` dedup key matches `(null, 4200 + (messageId % 50000))` used by
  /// `HubAlertService.kt` and `HubControllerAlertsExt`.
  String? resolveTag() {
    if (messageId != null && messageId! > 0) return null;
    if (tag.isNotEmpty) return tag;
    if (approvalId != null) return 'approval-$approvalId';
    if (taskId != null) return 'task-$taskId';
    if (scheduleId != null) return 'schedule-$scheduleId';
    if (roomId.isNotEmpty) return 'room-$roomId';
    return type;
  }

  /// Resolves the navigation payload compatible with
  /// `HomeShell._handleNotificationPayload` and `WorkspaceRoute.parse()`.
  String resolveRoute() {
    if (route.isNotEmpty) {
      if (route == '/board') return route;
      if (WorkspaceRoute.parse(route) != null) return route;
      // Strict fragments are never allowed to fall through as room ids.
      if (!route.startsWith('#')) return route;
    }
    if (approvalId != null) {
      return WorkspaceRoute.object(
        WorkspaceObjectType.approval,
        approvalId!,
      ).serialize();
    }
    if (taskId != null) {
      return WorkspaceRoute.object(
        WorkspaceObjectType.task,
        taskId!,
      ).serialize();
    }
    if (scheduleId != null) {
      return WorkspaceRoute.object(
        WorkspaceObjectType.schedule,
        scheduleId!,
      ).serialize();
    }
    if (roomId.isNotEmpty) {
      return WorkspaceRoute.room(roomId).serialize();
    }
    if (type == 'task_review') return '/board';
    return '';
  }

  /// Resolves user-visible notification text, respecting `minimal` mode when
  /// `title`/`body` are absent from the FCM payload.
  ({String title, String body}) resolveDisplayContent({
    String? fallbackTitle,
    String? fallbackBody,
  }) {
    final cleanTitle = title?.trim() ?? '';
    final cleanBody = body?.trim() ?? '';
    if (cleanTitle.isNotEmpty || cleanBody.isNotEmpty) {
      final defaultTitle = _defaultTitleForType(type);
      return (
        title: cleanTitle.isNotEmpty ? cleanTitle : defaultTitle,
        body: cleanBody.isNotEmpty ? cleanBody : '탭하여 확인',
      );
    }
    final fbTitle = fallbackTitle?.trim() ?? '';
    final fbBody = fallbackBody?.trim() ?? '';
    if (fbTitle.isNotEmpty || fbBody.isNotEmpty) {
      return (
        title: fbTitle.isNotEmpty ? fbTitle : _defaultTitleForType(type),
        body: fbBody.isNotEmpty ? fbBody : '탭하여 확인',
      );
    }
    return (
      title: _defaultTitleForType(type),
      body: type == 'test' ? 'FCM 푸시가 정상 연결되었습니다.' : '탭하여 확인',
    );
  }

  static String _defaultTitleForType(String type) => switch (type) {
    'approval' => '승인 요청',
    'task_review' => '검토 요청',
    'schedule_escalation' => '일정 알림',
    'incident_open' => '장애 알림',
    'incident_resolve' => '장애 해소',
    'test' => 'OpenHubBot 테스트 알림',
    _ => '새 알림',
  };
}

/// Callback signature for dispatching a local Android/iOS notification.
typedef FcmLocalAlertDispatcher =
    Future<void> Function({
      int? id,
      required String title,
      required String body,
      String? payload,
      String? tag,
    });

/// Lightweight wrapper around Firebase Messaging so unit tests can exercise
/// [FcmPushService] without a real Firebase project or platform channels.
abstract class FcmTransport {
  Future<bool> initialize();
  Future<String?> getToken();
  Future<void> deleteToken();
  Stream<String> get onTokenRefresh;
  Stream<FcmAlertPayload> get onForegroundMessage;
  Stream<FcmAlertPayload> get onMessageOpenedApp;
  Future<FcmAlertPayload?> getInitialMessage();
  void registerBackgroundHandler(BackgroundMessageHandler handler);
}

class _FirebaseFcmTransport implements FcmTransport {
  final StreamController<FcmAlertPayload> _fgController =
      StreamController<FcmAlertPayload>.broadcast();
  final StreamController<FcmAlertPayload> _openedController =
      StreamController<FcmAlertPayload>.broadcast();
  StreamSubscription<RemoteMessage>? _fgSub;
  StreamSubscription<RemoteMessage>? _openedSub;

  @override
  Future<bool> initialize() async {
    try {
      if (Firebase.apps.isEmpty) {
        await Firebase.initializeApp();
      }
      _fgSub ??= FirebaseMessaging.onMessage.listen((message) {
        _fgController.add(FcmAlertPayload.fromMap(message.data));
      });
      _openedSub ??= FirebaseMessaging.onMessageOpenedApp.listen((message) {
        _openedController.add(FcmAlertPayload.fromMap(message.data));
      });
      return true;
    } catch (_) {
      return false;
    }
  }

  @override
  Future<String?> getToken() async {
    try {
      // PR 1 broker sends FCM HTTP v1 messages by classic registration token.
      // ignore: deprecated_member_use
      return await FirebaseMessaging.instance.getToken();
    } catch (_) {
      return null;
    }
  }

  @override
  Future<void> deleteToken() async {
    try {
      // ignore: deprecated_member_use
      await FirebaseMessaging.instance.deleteToken();
    } catch (_) {}
  }

  @override
  Stream<String> get onTokenRefresh {
    try {
      // ignore: deprecated_member_use
      return FirebaseMessaging.instance.onTokenRefresh;
    } catch (_) {
      return const Stream<String>.empty();
    }
  }

  @override
  Stream<FcmAlertPayload> get onForegroundMessage => _fgController.stream;

  @override
  Stream<FcmAlertPayload> get onMessageOpenedApp => _openedController.stream;

  @override
  Future<FcmAlertPayload?> getInitialMessage() async {
    try {
      final msg = await FirebaseMessaging.instance.getInitialMessage();
      if (msg == null) return null;
      return FcmAlertPayload.fromMap(msg.data);
    } catch (_) {
      return null;
    }
  }

  @override
  void registerBackgroundHandler(BackgroundMessageHandler handler) {
    try {
      FirebaseMessaging.onBackgroundMessage(handler);
    } catch (_) {}
  }
}

/// Top-level Firebase Messaging background isolate entrypoint.
///
/// Displays `data`-only FCM payloads via `NotificationService` using the
/// `peers_bridge_alerts_v2` channel while respecting quiet hours,
/// notification opt-out, and `last_seen_msg_id` deduplication.
@pragma('vm:entry-point')
Future<void> firebaseMessagingBackgroundHandler(RemoteMessage message) async {
  WidgetsFlutterBinding.ensureInitialized();
  try {
    if (Firebase.apps.isEmpty) {
      await Firebase.initializeApp();
    }
  } catch (_) {
    // Firebase may already be initialized or unavailable in tests.
  }

  // When a server includes a `notification` block, Android already shows it.
  if (message.notification != null) return;

  final payload = FcmAlertPayload.fromMap(message.data);
  final prefs = await SharedPreferences.getInstance();
  await prefs.reload();
  final notificationsEnabled = prefs.getBool(_kNotifEnabledPrefKey) ?? true;
  final quietHours = isWithinQuietHoursPrefs(prefs);
  // Scope the watermark to the registered local HubProfile.id when available
  // (self-hosted hubs commonly share broker hub_id == "default").
  final registeredHubId = prefs.getString(kFcmRegisteredHubIdPrefKey)?.trim();
  final watermarkScope =
      (registeredHubId != null && registeredHubId.isNotEmpty)
      ? registeredHubId
      : (payload.hubId.isNotEmpty ? payload.hubId : 'default');
  final watermarkKey = fcmLastSeenMsgIdPrefKeyForHub(watermarkScope);
  final lastSeen = prefs.getInt(watermarkKey) ?? 0;

  if (!shouldShowFcmAlert(
    notificationsEnabled: notificationsEnabled,
    isQuietHours: quietHours,
    lastSeenMsgId: lastSeen,
    messageId: payload.messageId,
    roomId: payload.roomId,
  )) {
    return;
  }

  if (payload.messageId != null && payload.messageId! > lastSeen) {
    await prefs.setInt(watermarkKey, payload.messageId!);
  }

  await NotificationService.instance.init();
  final display = payload.resolveDisplayContent();
  final route = payload.resolveRoute();
  await NotificationService.instance.showAlert(
    id: payload.notificationId(),
    title: display.title,
    body: display.body,
    payload: route.isEmpty ? null : route,
    tag: payload.resolveTag(),
  );
}

/// Runtime-gated Firebase Cloud Messaging coordinator.
///
/// Safe on OSS forks and builds without `google-services.json`: initialization
/// catches configuration failures and exposes `isAvailable == false` so the
/// app falls back cleanly to SSE / `HubAlertService`.
class FcmPushService {
  FcmPushService({
    FcmTransport? transport,
    FcmLocalAlertDispatcher? localAlertDispatcher,
    bool? isAndroidOverride,
    String Function()? deviceIdGenerator,
  }) : _transport = transport ?? _FirebaseFcmTransport(),
       _localAlertDispatcher =
           localAlertDispatcher ?? NotificationService.instance.showAlert,
       _isAndroidOverride = isAndroidOverride,
       _deviceIdGenerator = deviceIdGenerator ?? _generateInstallDeviceId;

  static final FcmPushService instance = FcmPushService();

  final FcmTransport _transport;
  final FcmLocalAlertDispatcher _localAlertDispatcher;
  final bool? _isAndroidOverride;
  final String Function() _deviceIdGenerator;

  final StreamController<String> _tapController =
      StreamController<String>.broadcast();
  final StreamController<FcmAlertPayload> _foregroundPayloadController =
      StreamController<FcmAlertPayload>.broadcast();

  StreamSubscription<String>? _tokenRefreshSub;
  StreamSubscription<FcmAlertPayload>? _fgSub;
  StreamSubscription<FcmAlertPayload>? _openedSub;

  bool _initAttempted = false;
  bool _available = false;
  String? _currentToken;
  String? _registeredHubId;
  String? _pendingTapPayload;
  final Set<String> _inFlightMessageKeys = <String>{};

  HubApiClient? _activeClient;
  String _activeAppVersion = '';
  String _activeLabel = '';
  String _activePrivacyMode = 'minimal';
  bool _activeNotificationsEnabled = true;

  bool get _isAndroid =>
      _isAndroidOverride ??
      (!kIsWeb && defaultTargetPlatform == TargetPlatform.android);

  bool get isAvailable => _available;
  String? get currentToken => _currentToken;
  String? get registeredHubId => _registeredHubId;
  bool get isRegistered =>
      _registeredHubId != null &&
      _registeredHubId!.isNotEmpty &&
      _currentToken != null &&
      _currentToken!.isNotEmpty;

  Stream<String> get onNotificationTap => _tapController.stream;
  Stream<FcmAlertPayload> get onForegroundPayload =>
      _foregroundPayloadController.stream;

  bool isRegisteredForHub(String? hubId) {
    final clean = hubId?.trim() ?? '';
    return clean.isNotEmpty && _registeredHubId == clean && isRegistered;
  }

  String? consumePendingTapPayload() {
    final payload = _pendingTapPayload;
    _pendingTapPayload = null;
    return payload;
  }

  void _emitTapPayload(FcmAlertPayload payload) {
    final route = payload.resolveRoute();
    if (route.isEmpty) return;
    if (_tapController.hasListener) {
      _tapController.add(route);
    } else {
      _pendingTapPayload = route;
    }
  }

  static String _generateInstallDeviceId() {
    final rng = Random.secure();
    final bytes = List<int>.generate(16, (_) => rng.nextInt(256));
    // RFC 4122 version 4 UUID bits.
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    String hex(int start, int end) => bytes
        .sublist(start, end)
        .map((b) => b.toRadixString(16).padLeft(2, '0'))
        .join();
    return '${hex(0, 4)}-${hex(4, 6)}-${hex(6, 8)}-${hex(8, 10)}-${hex(10, 16)}';
  }

  Future<String> getOrCreateDeviceId() async {
    final prefs = await SharedPreferences.getInstance();
    final existing = prefs.getString(kFcmDeviceIdPrefKey)?.trim() ?? '';
    if (existing.isNotEmpty) return existing;
    final created = _deviceIdGenerator();
    await prefs.setString(kFcmDeviceIdPrefKey, created);
    return created;
  }

  Future<int> getLastSeenMessageId({String? hubId}) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    final key = fcmLastSeenMsgIdPrefKeyForHub(hubId ?? _registeredHubId);
    return prefs.getInt(key) ?? 0;
  }

  Future<void> recordLastSeenMessageId(int messageId, {String? hubId}) async {
    if (messageId <= 0) return;
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    final key = fcmLastSeenMsgIdPrefKeyForHub(hubId ?? _registeredHubId);
    final prev = prefs.getInt(key) ?? 0;
    if (messageId > prev) {
      await prefs.setInt(key, messageId);
    }
  }

  /// Lazily initializes Firebase Messaging. Never throws if unconfigured.
  Future<bool> ensureInitialized() async {
    if (!_isAndroid) return false;
    if (_initAttempted) return _available;
    _initAttempted = true;
    final ok = await _transport.initialize();
    _available = ok;
    if (!ok) return false;

    _transport.registerBackgroundHandler(firebaseMessagingBackgroundHandler);
    _fgSub ??= _transport.onForegroundMessage.listen(
      _foregroundPayloadController.add,
    );
    _openedSub ??= _transport.onMessageOpenedApp.listen(_emitTapPayload);
    _tokenRefreshSub ??= _transport.onTokenRefresh.listen((newToken) {
      unawaited(_handleTokenRefresh(newToken));
    });

    final initial = await _transport.getInitialMessage();
    if (initial != null) {
      _emitTapPayload(initial);
    }
    return true;
  }

  Future<void> _handleTokenRefresh(String newToken) async {
    final cleanToken = newToken.trim();
    if (cleanToken.isEmpty) return;
    _currentToken = cleanToken;
    final client = _activeClient;
    final hubId = _registeredHubId;
    if (client == null || hubId == null || !_activeNotificationsEnabled) return;
    final deviceId = await getOrCreateDeviceId();
    final result = await client.registerFcmToken(
      deviceId: deviceId,
      token: cleanToken,
      platform: 'android',
      appVersion: _activeAppVersion,
      label: _activeLabel,
      privacyMode: _activePrivacyMode,
    );
    if (result?.ok == true) {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(kFcmRegisteredHubIdPrefKey, hubId);
      await prefs.setString(kFcmRegisteredTokenPrefKey, cleanToken);
    }
  }

  /// Checks server capabilities, initializes Firebase lazily, fetches the FCM
  /// token, and registers it with [client]. Returns `true` only when the
  /// broker confirms registration.
  Future<bool> syncRegistrationForHub({
    required HubApiClient client,
    required String hubId,
    required String appVersion,
    String label = '',
    String privacyMode = 'minimal',
    bool notificationsEnabled = true,
    PushCapabilities? preloadedCapabilities,
  }) async {
    final cleanHubId = hubId.trim();
    if (cleanHubId.isEmpty) return false;

    _activeClient = client;
    _activeAppVersion = appVersion;
    _activeLabel = label;
    _activePrivacyMode = privacyMode;
    _activeNotificationsEnabled = notificationsEnabled;

    if (!notificationsEnabled) {
      await revokeRegistration(client: client, hubId: cleanHubId);
      return false;
    }

    final capabilities =
        preloadedCapabilities ?? await client.fetchPushCapabilities();
    if (capabilities == null || !capabilities.fcmEnabled) {
      if (_registeredHubId == cleanHubId) {
        await _clearPersistedRegistration();
      }
      return false;
    }

    final ready = await ensureInitialized();
    if (!ready) return false;

    final token = (await _transport.getToken())?.trim() ?? '';
    if (token.isEmpty) return false;

    final deviceId = await getOrCreateDeviceId();
    final result = await client.registerFcmToken(
      deviceId: deviceId,
      token: token,
      platform: 'android',
      appVersion: appVersion,
      label: label,
      privacyMode: privacyMode,
    );
    if (result?.ok != true) {
      return false;
    }

    _currentToken = token;
    _registeredHubId = cleanHubId;
    // Single-device registration model: registering the active hub updates the
    // persisted target hub so background FCM watermarks align with it.
    final prefs = await SharedPreferences.getInstance();
    await prefs.setString(kFcmRegisteredHubIdPrefKey, cleanHubId);
    await prefs.setString(kFcmRegisteredTokenPrefKey, token);
    await prefs.remove(kFcmPendingRevokeHubIdPrefKey);
    await prefs.remove(kFcmPendingRevokeTokenPrefKey);
    return true;
  }

  /// Revokes registration on the hub (`DELETE /api/push/fcm/register`).
  ///
  /// When the server confirms revocation (or no client/token exists), clears
  /// persisted registration state while keeping `device_id` stable. On offline
  /// or failed revocation, keeps the persisted registration and marks it
  /// pending revoke so the stale server token is not forgotten.
  Future<bool> revokeRegistration({
    HubApiClient? client,
    String? hubId,
  }) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    final deviceId = prefs.getString(kFcmDeviceIdPrefKey)?.trim() ?? '';
    final token =
        (_currentToken?.trim().isNotEmpty == true
            ? _currentToken!.trim()
            : prefs.getString(kFcmRegisteredTokenPrefKey)?.trim()) ??
        '';
    final cleanHubId = hubId?.trim();
    final matchesCurrent =
        cleanHubId == null ||
        cleanHubId.isEmpty ||
        _registeredHubId == cleanHubId ||
        prefs.getString(kFcmRegisteredHubIdPrefKey) == cleanHubId;

    var revoked = true;
    if (client != null && (deviceId.isNotEmpty || token.isNotEmpty)) {
      revoked = await client.unregisterFcmToken(
        deviceId: deviceId.isEmpty ? null : deviceId,
        token: token.isEmpty ? null : token,
      );
    }

    if (matchesCurrent) {
      if (revoked) {
        await _clearPersistedRegistration();
        await prefs.remove(kFcmPendingRevokeHubIdPrefKey);
        await prefs.remove(kFcmPendingRevokeTokenPrefKey);
      } else {
        // Keep persisted registration retryable so offline failures never drop
        // knowledge of a stale server token.
        _registeredHubId = null;
        if (cleanHubId != null && cleanHubId.isNotEmpty) {
          await prefs.setString(kFcmPendingRevokeHubIdPrefKey, cleanHubId);
        }
        if (token.isNotEmpty) {
          await prefs.setString(kFcmPendingRevokeTokenPrefKey, token);
        }
      }
      if (_activeClient == client) {
        _activeClient = null;
      }
    }
    return revoked;
  }

  Future<void> _clearPersistedRegistration() async {
    _registeredHubId = null;
    final prefs = await SharedPreferences.getInstance();
    await prefs.remove(kFcmRegisteredHubIdPrefKey);
    await prefs.remove(kFcmRegisteredTokenPrefKey);
  }

  /// Handles a foreground FCM payload using shared dedup and quiet-hours rules.
  Future<bool> handleForegroundPayload(
    FcmAlertPayload payload, {
    required bool notificationsEnabled,
    required bool isQuietHours,
    required int highestNotifiedMsgId,
    String? hubId,
    String? currentlyOpenRoomId,
    bool Function(int messageId)? hasAlreadyRung,
    void Function(int messageId)? onAdvanceMsgId,
  }) async {
    final msgId = payload.messageId;
    if (msgId != null && msgId > 0 && hasAlreadyRung?.call(msgId) == true) {
      return false;
    }

    // Reserve (hubId, messageId) before awaiting prefs.reload() so back-to-back
    // duplicate foreground deliveries cannot race past the watermark check.
    final inflightKey = (msgId != null && msgId > 0)
        ? '${hubId ?? _registeredHubId ?? 'default'}:$msgId'
        : null;
    if (inflightKey != null && !_inFlightMessageKeys.add(inflightKey)) {
      return false;
    }

    try {
      final persistedWatermark = await getLastSeenMessageId(hubId: hubId);
      final effectiveWatermark = max(highestNotifiedMsgId, persistedWatermark);
      if (!shouldShowFcmAlert(
        notificationsEnabled: notificationsEnabled,
        isQuietHours: isQuietHours,
        lastSeenMsgId: effectiveWatermark,
        messageId: msgId,
        roomId: payload.roomId,
        currentlyOpenRoomId: currentlyOpenRoomId,
      )) {
        return false;
      }

      if (msgId != null && msgId > 0) {
        onAdvanceMsgId?.call(msgId);
        await recordLastSeenMessageId(msgId, hubId: hubId);
      }

      final display = payload.resolveDisplayContent();
      final route = payload.resolveRoute();
      await _localAlertDispatcher(
        id: payload.notificationId(),
        title: display.title,
        body: display.body,
        payload: route.isEmpty ? null : route,
        tag: payload.resolveTag(),
      );
      return true;
    } finally {
      if (inflightKey != null) {
        _inFlightMessageKeys.remove(inflightKey);
      }
    }
  }

  @visibleForTesting
  void resetForTest() {
    _initAttempted = false;
    _available = false;
    _currentToken = null;
    _registeredHubId = null;
    _pendingTapPayload = null;
    _activeClient = null;
  }

  void dispose() {
    _tokenRefreshSub?.cancel();
    _tokenRefreshSub = null;
    _fgSub?.cancel();
    _fgSub = null;
    _openedSub?.cancel();
    _openedSub = null;
  }
}
