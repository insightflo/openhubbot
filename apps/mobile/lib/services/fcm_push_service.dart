import 'dart:async';
import 'dart:convert';
import 'dart:math';

import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import '../models/hub_models.dart';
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
const String kFcmSeenMsgIdsPrefKey = 'peers_bridge.fcm.seen_msg_ids.v1';
const int kFcmMaxSeenMsgIds = 200;

/// Urgent notification types that bypass quiet hours / DND (matching HubBot's
/// "장애는 바로" policy). Regular `message` and `schedule_escalation` stay quiet.
const Set<String> kFcmQuietHoursBypassTypes = <String>{
  'approval',
  'decision',
  'incident_open',
  'incident_resolve',
};

/// Returns `true` when [type] should alert even during quiet hours.
bool fcmBypassesQuietHours(String type) =>
    kFcmQuietHoursBypassTypes.contains(type.trim().toLowerCase());

const String _kHubsPrefKey = 'peers_bridge.hubs.v1';
const String _kNotifEnabledPrefKey = 'peers_bridge.notif_enabled.v1';
const String _kQuietHoursPrefKey = 'peers_bridge.quietHours';
const Duration kFcmPreviewFetchTimeout = Duration(seconds: 5);
const int kFcmPreviewMaxChars = 140;

String _sanitizeHubPrefSuffix(String? hubId) {
  final raw = hubId?.trim() ?? '';
  if (raw.isEmpty) return 'default';
  final sanitized = raw.replaceAll(RegExp(r'[^a-zA-Z0-9._-]'), '_');
  return sanitized.isEmpty ? 'default' : sanitized;
}

/// Returns a hub-scoped watermark key so switching between hubs with
/// different message ID sequences never suppresses alerts for another hub.
String fcmLastSeenMsgIdPrefKeyForHub(String? hubId) =>
    '$kFcmLastSeenMsgIdPrefKey.${_sanitizeHubPrefSuffix(hubId)}';

/// Returns a hub-scoped bounded seen-ID list key so out-of-order FCM delivery
/// never drops an unseen lower message ID.
String fcmSeenMsgIdsPrefKeyForHub(String? hubId) =>
    '$kFcmSeenMsgIdsPrefKey.${_sanitizeHubPrefSuffix(hubId)}';

/// Appends [messageId] to an insertion-ordered bounded seen-ID list.
List<int> appendBoundedSeenMsgId(
  Iterable<int> existing,
  int messageId, {
  int maxSize = kFcmMaxSeenMsgIds,
}) {
  final out = <int>[];
  final seen = <int>{};
  for (final id in existing) {
    if (id > 0 && seen.add(id)) out.add(id);
  }
  if (messageId > 0 && seen.add(messageId)) {
    out.add(messageId);
  }
  while (out.length > maxSize) {
    out.removeAt(0);
  }
  return out;
}

/// Appends a dedup key (e.g. `'500'` or `'500:r2'`) to a bounded seen list.
List<String> appendBoundedSeenKey(
  Iterable<String> existing,
  String key, {
  int maxSize = kFcmMaxSeenMsgIds,
}) {
  final cleanKey = key.trim();
  final out = <String>[];
  final seen = <String>{};
  for (final raw in existing) {
    final trimmed = raw.trim();
    if (trimmed.isNotEmpty && seen.add(trimmed)) out.add(trimmed);
  }
  if (cleanKey.isNotEmpty && seen.add(cleanKey)) {
    out.add(cleanKey);
  }
  while (out.length > maxSize) {
    out.removeAt(0);
  }
  return out;
}

/// Normalizes and clips a preview body for minimal-mode notifications.
String clipFcmPreviewText(String text, {int maxChars = kFcmPreviewMaxChars}) {
  final normalized = text.replaceAll(RegExp(r'\s+'), ' ').trim();
  if (normalized.length <= maxChars) return normalized;
  return '${normalized.substring(0, maxChars).trimRight()}…';
}

/// Callback signature for resolving a minimal-mode preview from the hub.
typedef FcmPreviewFetcher =
    Future<({String title, String body})?> Function({
      required FcmAlertPayload payload,
      required SharedPreferences prefs,
      required String registeredHubId,
    });

/// Fetches a single message preview directly from the registered hub when an
/// FCM payload is `minimal` (no `title`/`body`). Never logs tokens or bodies
/// and degrades quietly to `null` on timeout, auth failure, hub mismatch, or
/// malformed responses.
Future<({String title, String body})?> fetchMinimalFcmPreview({
  required FcmAlertPayload payload,
  required SharedPreferences prefs,
  required String registeredHubId,
  http.Client? httpClient,
  Duration timeout = kFcmPreviewFetchTimeout,
}) async {
  final messageId = payload.messageId;
  final targetHubId = registeredHubId.trim();
  if (messageId == null || messageId <= 0 || targetHubId.isEmpty) return null;

  // Never fetch from a different hub when a non-default tenant/hub id mismatches.
  if (payload.hubId.isNotEmpty &&
      payload.hubId != 'default' &&
      payload.hubId != targetHubId) {
    return null;
  }

  final rawHubs = prefs.getString(_kHubsPrefKey);
  if (rawHubs == null || rawHubs.isEmpty) return null;

  HubProfile? matchedHub;
  try {
    final decoded = jsonDecode(rawHubs);
    if (decoded is! List) return null;
    for (final entry in decoded) {
      if (entry is Map) {
        final map = Map<String, dynamic>.from(entry);
        final profile = HubProfile.fromJson(map);
        if (profile.id == targetHubId) {
          matchedHub = profile;
          break;
        }
      }
    }
  } catch (_) {
    return null;
  }
  if (matchedHub == null) return null;

  final baseUrl = normalizeHubUrl(matchedHub.url);
  if (baseUrl.isEmpty) return null;

  final token = matchedHub.token.trim();
  final headers = <String, String>{
    'Accept': 'application/json',
    ...matchedHub.serviceAuthHeaders,
  };
  if (token.isNotEmpty) {
    headers['Authorization'] = token.startsWith('Bearer ')
        ? token
        : 'Bearer $token';
  }
  if (token.isEmpty && !matchedHub.hasServiceAuth) return null;

  // Omit room_id: approval pushes carry room_id=approval:N while the relay
  // message itself lives in direct:hubbot or task:N. Match exact id below.
  final query = <String, String>{
    'since_id': '${messageId - 1}',
    'limit': '10',
  };
  final uri = Uri.parse('$baseUrl/api/messages').replace(queryParameters: query);

  final ownsClient = httpClient == null;
  final client = httpClient ?? http.Client();
  try {
    final response = await client.get(uri, headers: headers).timeout(timeout);
    if (response.statusCode != 200) return null;
    final decoded = jsonDecode(utf8.decode(response.bodyBytes));
    if (decoded is! Map) return null;
    final rawMessages = decoded['messages'];
    if (rawMessages is! List) return null;
    for (final item in rawMessages) {
      if (item is! Map) continue;
      final msg = Map<String, dynamic>.from(item);
      final rawId = msg['id'];
      final id = rawId is num
          ? rawId.toInt()
          : int.tryParse(rawId?.toString().trim() ?? '');
      if (id != messageId) continue;

      final sender =
          (msg['from_display_name'] ?? msg['from_alias'] ?? msg['from_id'])
              ?.toString()
              .trim() ??
          '';
      final rawText = msg['text']?.toString() ?? '';
      final clipped = clipFcmPreviewText(rawText);
      final attachments = msg['attachments'];
      final body = clipped.isNotEmpty
          ? clipped
          : (attachments is List && attachments.isNotEmpty
                ? '📎 첨부파일 ${attachments.length}개'
                : '');
      if (sender.isEmpty && body.isEmpty) return null;
      return (
        title: sender.isNotEmpty ? sender : '새 알림',
        body: body.isNotEmpty ? body : '탭하여 확인',
      );
    }
    return null;
  } catch (_) {
    return null;
  } finally {
    if (ownsClient) client.close();
  }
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
///
/// Deduplicates against a bounded [seenMsgIds] set (or [seenKeys] when
/// revision-aware keys like `'500:r2'` are used) instead of a monotonic
/// watermark so out-of-order FCM delivery never drops an unseen lower ID.
bool shouldShowFcmAlert({
  required bool notificationsEnabled,
  required bool isQuietHours,
  String type = 'message',
  Set<int> seenMsgIds = const <int>{},
  Set<String> seenKeys = const <String>{},
  String? dedupKey,
  int? messageId,
  String? roomId,
  String? currentlyOpenRoomId,
}) {
  if (!notificationsEnabled) return false;
  if (isQuietHours && !fcmBypassesQuietHours(type)) return false;
  if (dedupKey != null && dedupKey.isNotEmpty && seenKeys.contains(dedupKey)) {
    return false;
  }
  if (dedupKey == null &&
      messageId != null &&
      messageId > 0 &&
      seenMsgIds.contains(messageId)) {
    return false;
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
    this.revision,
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
  final int? revision;
  final int? approvalId;
  final int? taskId;
  final int? scheduleId;
  final String route;
  final String tag;
  final String sentAt;
  final String? title;
  final String? body;

  /// Returns the dedup key for this payload.
  ///
  /// Uses plain `'<messageId>'` when revision is absent or `1` so foreground
  /// SSE and FCM approval rev 1 deduplicate together. Revision `>= 2` uses
  /// `'<messageId>:r<revision>'` so updated approval cards re-alert cleanly.
  String? dedupKey() {
    final id = messageId;
    if (id == null || id <= 0) return null;
    if (revision != null && revision! > 1) return '$id:r$revision';
    return '$id';
  }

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
      revision: _parsePositiveInt(data['revision']),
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
/// notification opt-out, and per-hub seen-ID deduplication.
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

  await handleBackgroundFcmData(
    message.data,
    localAlertDispatcher: ({id, required title, required body, payload, tag}) async {
      await NotificationService.instance.init();
      await NotificationService.instance.showAlert(
        id: id,
        title: title,
        body: body,
        payload: payload,
        tag: tag,
      );
    },
  );
}

/// Testable background FCM data handler used by
/// [firebaseMessagingBackgroundHandler].
@visibleForTesting
Future<bool> handleBackgroundFcmData(
  Map<String, dynamic> data, {
  FcmPreviewFetcher? previewFetcher,
  required FcmLocalAlertDispatcher localAlertDispatcher,
}) async {
  final payload = FcmAlertPayload.fromMap(data);
  final prefs = await SharedPreferences.getInstance();
  await prefs.reload();
  final notificationsEnabled = prefs.getBool(_kNotifEnabledPrefKey) ?? true;
  final quietHours = isWithinQuietHoursPrefs(prefs);
  // Scope dedup to the registered local HubProfile.id when available
  // (self-hosted hubs commonly share broker hub_id == "default").
  final registeredHubId =
      prefs.getString(kFcmRegisteredHubIdPrefKey)?.trim() ?? '';
  final scopeHubId = registeredHubId.isNotEmpty
      ? registeredHubId
      : (payload.hubId.isNotEmpty ? payload.hubId : 'default');
  final seenKey = fcmSeenMsgIdsPrefKeyForHub(scopeHubId);
  final existingSeen = _readSeenKeysList(prefs, seenKey);
  final dedupKey = payload.dedupKey();

  if (!shouldShowFcmAlert(
    notificationsEnabled: notificationsEnabled,
    isQuietHours: quietHours,
    type: payload.type,
    seenKeys: existingSeen.toSet(),
    dedupKey: dedupKey,
    messageId: payload.messageId,
    roomId: payload.roomId,
  )) {
    return false;
  }

  ({String title, String body})? preview;
  final shouldFetchPreview =
      payload.isMinimal &&
      payload.messageId != null &&
      payload.messageId! > 0 &&
      registeredHubId.isNotEmpty;
  if (shouldFetchPreview) {
    final fetch = previewFetcher ?? fetchMinimalFcmPreview;
    preview = await fetch(
      payload: payload,
      prefs: prefs,
      registeredHubId: registeredHubId,
    );
    // Re-check seen keys after the async preview fetch so an alert rung by
    // foreground SSE during that window suppresses this duplicate delivery.
    await prefs.reload();
    final latestBeforeShow = _readSeenKeysList(prefs, seenKey).toSet();
    if (!shouldShowFcmAlert(
      notificationsEnabled: notificationsEnabled,
      isQuietHours: quietHours,
      type: payload.type,
      seenKeys: latestBeforeShow,
      dedupKey: dedupKey,
      messageId: payload.messageId,
      roomId: payload.roomId,
    )) {
      return false;
    }
  }

  final display = payload.resolveDisplayContent(
    fallbackTitle: preview?.title,
    fallbackBody: preview?.body,
  );
  final route = payload.resolveRoute();
  await localAlertDispatcher(
    id: payload.notificationId(),
    title: display.title,
    body: display.body,
    payload: route.isEmpty ? null : route,
    tag: payload.resolveTag(),
  );

  // Record seen key ONLY after the notification is actually shown so an OS
  // kill or error mid-fetch/show still allows a retry to alert.
  if (dedupKey != null) {
    await prefs.reload();
    final latestSeen = _readSeenKeysList(prefs, seenKey);
    final updatedSeen = appendBoundedSeenKey(latestSeen, dedupKey);
    await prefs.setStringList(seenKey, updatedSeen);
  }
  if (payload.messageId != null && payload.messageId! > 0) {
    final watermarkKey = fcmLastSeenMsgIdPrefKeyForHub(scopeHubId);
    final lastSeen = prefs.getInt(watermarkKey) ?? 0;
    if (payload.messageId! > lastSeen) {
      await prefs.setInt(watermarkKey, payload.messageId!);
    }
  }
  return true;
}

List<String> _readSeenKeysList(SharedPreferences prefs, String key) {
  final raw = prefs.getStringList(key);
  if (raw == null || raw.isEmpty) return const <String>[];
  final keys = <String>[];
  for (final entry in raw) {
    final trimmed = entry.trim();
    if (trimmed.isNotEmpty) keys.add(trimmed);
  }
  return keys;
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
    FcmPreviewFetcher? previewFetcher,
    bool? isAndroidOverride,
    String Function()? deviceIdGenerator,
  }) : _transport = transport ?? _FirebaseFcmTransport(),
       _localAlertDispatcher =
           localAlertDispatcher ?? NotificationService.instance.showAlert,
       _previewFetcher = previewFetcher,
       _isAndroidOverride = isAndroidOverride,
       _deviceIdGenerator = deviceIdGenerator ?? _generateInstallDeviceId;

  static final FcmPushService instance = FcmPushService();

  final FcmTransport _transport;
  final FcmLocalAlertDispatcher _localAlertDispatcher;
  final FcmPreviewFetcher? _previewFetcher;
  final bool? _isAndroidOverride;
  final String Function() _deviceIdGenerator;

  final StreamController<String> _tapController =
      StreamController<String>.broadcast();
  final StreamController<FcmAlertPayload> _foregroundPayloadController =
      StreamController<FcmAlertPayload>.broadcast();
  final StreamController<String> _registrationLostController =
      StreamController<String>.broadcast();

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
  HubApiClient? Function(String hubId)? _activeClientProvider;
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
  Stream<String> get onRegistrationLost => _registrationLostController.stream;

  /// Supplies a live [HubApiClient] lookup so token refreshes never touch a
  /// stale or closed client after disconnect/reconnect or hub switching.
  void setActiveClientProvider(HubApiClient? Function(String hubId)? provider) {
    _activeClientProvider = provider;
  }

  /// Clears cached client references when disconnecting or disposing.
  void clearActiveClient() {
    _activeClient = null;
  }

  /// Clears persisted registration state for [hubId] without issuing a network
  /// revoke (used when the server already revoked or disabled FCM).
  Future<void> clearLocalRegistrationForHub(String hubId) async {
    final cleanHubId = hubId.trim();
    if (cleanHubId.isEmpty) return;
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    final persisted = prefs.getString(kFcmRegisteredHubIdPrefKey)?.trim();
    if (_registeredHubId == cleanHubId || persisted == cleanHubId) {
      await _clearPersistedRegistration();
      await prefs.remove(kFcmPendingRevokeHubIdPrefKey);
      await prefs.remove(kFcmPendingRevokeTokenPrefKey);
    }
  }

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

  Future<Set<String>> getSeenKeys({String? hubId}) async {
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    final key = fcmSeenMsgIdsPrefKeyForHub(hubId ?? _registeredHubId);
    return _readSeenKeysList(prefs, key).toSet();
  }

  Future<void> recordSeenKey(String seenKey, {String? hubId}) async {
    final cleanKey = seenKey.trim();
    if (cleanKey.isEmpty) return;
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    final key = fcmSeenMsgIdsPrefKeyForHub(hubId ?? _registeredHubId);
    final existing = _readSeenKeysList(prefs, key);
    if (existing.contains(cleanKey)) return;
    final updated = appendBoundedSeenKey(existing, cleanKey);
    await prefs.setStringList(key, updated);
  }

  Future<Set<int>> getSeenMessageIds({String? hubId}) async {
    final keys = await getSeenKeys(hubId: hubId);
    final out = <int>{};
    for (final k in keys) {
      final parsed = int.tryParse(k);
      if (parsed != null && parsed > 0) out.add(parsed);
    }
    return out;
  }

  Future<void> recordSeenMessageId(int messageId, {String? hubId}) async {
    if (messageId <= 0) return;
    await recordSeenKey(messageId.toString(), hubId: hubId);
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
    final hubId = _registeredHubId;
    if (hubId == null || !_activeNotificationsEnabled) return;
    final client = _activeClientProvider != null
        ? _activeClientProvider!(hubId)
        : _activeClient;
    if (client == null) return;
    final deviceId = await getOrCreateDeviceId();
    FcmRegistrationResult? result;
    try {
      result = await client.registerFcmToken(
        deviceId: deviceId,
        token: cleanToken,
        platform: 'android',
        appVersion: _activeAppVersion,
        label: _activeLabel,
        privacyMode: _activePrivacyMode,
      );
    } catch (_) {
      result = null;
    }
    if (result?.ok == true) {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(kFcmRegisteredHubIdPrefKey, hubId);
      await prefs.setString(kFcmRegisteredTokenPrefKey, cleanToken);
      await prefs.remove(kFcmPendingRevokeHubIdPrefKey);
      await prefs.remove(kFcmPendingRevokeTokenPrefKey);
      return;
    }
    // Failed refresh registration: drop active status immediately and notify
    // HubController so HubAlertService SSE fallback starts instead of going deaf.
    await _clearPersistedRegistration();
    if (!_registrationLostController.isClosed) {
      _registrationLostController.add(hubId);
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

    _activeClient = _activeClientProvider == null ? client : null;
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
    FcmPreviewFetcher? previewFetcher,
    bool Function(int messageId)? hasAlreadyRung,
    void Function(int messageId)? onAdvanceMsgId,
  }) async {
    final msgId = payload.messageId;
    final isRevisionUpdate = payload.revision != null && payload.revision! > 1;
    if (!isRevisionUpdate &&
        msgId != null &&
        msgId > 0 &&
        hasAlreadyRung?.call(msgId) == true) {
      return false;
    }

    final dedupKey = payload.dedupKey();
    final targetHubId = (hubId ?? _registeredHubId ?? '').trim();
    // Reserve (hubId, dedupKey) before awaiting prefs.reload()/preview fetch
    // so back-to-back duplicate foreground deliveries cannot race.
    final inflightKey = dedupKey != null
        ? '${targetHubId.isEmpty ? 'default' : targetHubId}:$dedupKey'
        : null;
    if (inflightKey != null && !_inFlightMessageKeys.add(inflightKey)) {
      return false;
    }

    try {
      final seenKeys = await getSeenKeys(hubId: hubId);
      if (!shouldShowFcmAlert(
        notificationsEnabled: notificationsEnabled,
        isQuietHours: isQuietHours,
        type: payload.type,
        seenKeys: seenKeys,
        dedupKey: dedupKey,
        messageId: msgId,
        roomId: payload.roomId,
        currentlyOpenRoomId: currentlyOpenRoomId,
      )) {
        return false;
      }

      ({String title, String body})? preview;
      final shouldFetchPreview =
          payload.isMinimal &&
          msgId != null &&
          msgId > 0 &&
          targetHubId.isNotEmpty;
      if (shouldFetchPreview) {
        final prefs = await SharedPreferences.getInstance();
        final fetch =
            previewFetcher ?? _previewFetcher ?? fetchMinimalFcmPreview;
        preview = await fetch(
          payload: payload,
          prefs: prefs,
          registeredHubId: targetHubId,
        );
        // Re-check in-memory and persisted seen state after preview fetch so
        // if SSE won the race during that window, FCM stays quiet.
        if (!isRevisionUpdate &&
            msgId > 0 &&
            hasAlreadyRung?.call(msgId) == true) {
          return false;
        }
        final latestKeys = await getSeenKeys(hubId: hubId);
        if (!shouldShowFcmAlert(
          notificationsEnabled: notificationsEnabled,
          isQuietHours: isQuietHours,
          type: payload.type,
          seenKeys: latestKeys,
          dedupKey: dedupKey,
          messageId: msgId,
          roomId: payload.roomId,
          currentlyOpenRoomId: currentlyOpenRoomId,
        )) {
          return false;
        }
      }

      final display = payload.resolveDisplayContent(
        fallbackTitle: preview?.title,
        fallbackBody: preview?.body,
      );
      final route = payload.resolveRoute();
      await _localAlertDispatcher(
        id: payload.notificationId(),
        title: display.title,
        body: display.body,
        payload: route.isEmpty ? null : route,
        tag: payload.resolveTag(),
      );

      // Record seen key ONLY after dispatch succeeds so interrupted attempts
      // can still alert on retry.
      if (dedupKey != null) {
        await recordSeenKey(dedupKey, hubId: hubId);
      }
      if (msgId != null && msgId > 0) {
        onAdvanceMsgId?.call(msgId);
        await recordLastSeenMessageId(msgId, hubId: hubId);
      }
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
    _activeClientProvider = null;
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
