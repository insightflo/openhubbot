/// Pure notification-policy and background-alert status helpers.
///
/// Mirrors `broker/notify_policy.ts` for legacy hubs that omit
/// `snapshot.hub.alert_message_ids`. When the hub advertises
/// `alert_message_ids`, the server remains the single source of truth.
library;

import 'package:flutter/foundation.dart';

const Set<String> kNotifyModes = <String>{'all', 'focus', 'decisions', 'off'};

const int kMaxResumeBurstAlerts = 3;
const int kMaxTrackedAlertMessageIds = 200;

String? parseNotifyModeStrict(Object? value) {
  if (value is! String) return null;
  final normalized = value.trim().toLowerCase();
  return kNotifyModes.contains(normalized) ? normalized : null;
}

String resolveEffectiveNotifyMode({
  String? notifyMode,
  bool notifyMuted = false,
  String fallback = 'all',
}) {
  final explicit = parseNotifyModeStrict(notifyMode);
  if (explicit != null) return explicit;
  if (notifyMuted) return 'off';
  return parseNotifyModeStrict(fallback) ?? 'all';
}

/// Parses `snapshot.hub.alert_message_ids` preserving the distinction between:
/// - `null` (absent or null on older hubs -> legacy fallback mode)
/// - empty `{}` (present empty list -> hub is alert-event-capable, silence non-alert msgs)
/// - non-empty set of positive integer message IDs.
Set<int>? parseAlertMessageIds(Map<String, dynamic> snapshotJson) {
  final hub = snapshotJson['hub'];
  if (hub is! Map) return null;
  if (!hub.containsKey('alert_message_ids')) return null;
  final raw = hub['alert_message_ids'];
  if (raw is! List) return null;
  final ids = <int>{};
  for (final item in raw) {
    if (item is num) {
      final id = item.toInt();
      if (id > 0) ids.add(id);
    } else if (item is String) {
      final parsed = int.tryParse(item.trim());
      if (parsed != null && parsed > 0) ids.add(parsed);
    }
  }
  return ids;
}

enum IncidentMarkerKind { open, resolve }

class IncidentMarker {
  const IncidentMarker({required this.kind, required this.target});

  final IncidentMarkerKind kind;
  final String target;
}

/// Strict first-non-empty-line parser matching `broker/notify_policy.ts`.
/// Rejects code fences, block quotes, inline code spans, and prose-buried tags.
IncidentMarker? parseIncidentMarker(String? text) {
  if (text == null || text.isEmpty) return null;
  String? firstNonEmpty;
  for (final rawLine in text.split(RegExp(r'\r?\n'))) {
    if (rawLine.trim().isNotEmpty) {
      firstNonEmpty = rawLine;
      break;
    }
  }
  if (firstNonEmpty == null) return null;
  final trimmed = firstNonEmpty.trim();
  if (trimmed.startsWith('```') ||
      trimmed.startsWith('~~~') ||
      trimmed.startsWith('>') ||
      trimmed.startsWith('`')) {
    return null;
  }
  final match = RegExp(r'^\[(장애해소|장애)\]\s+(\S.*)$').firstMatch(trimmed);
  if (match == null) return null;
  final tag = match.group(1);
  final target = match.group(2)?.trim() ?? '';
  if (target.isEmpty) return null;
  return IncidentMarker(
    kind: tag == '장애해소' ? IncidentMarkerKind.resolve : IncidentMarkerKind.open,
    target: target,
  );
}

bool isDecisionLikeText(String text) {
  if (parseIncidentMarker(text) != null) return true;
  if (text.contains('[승인요청]')) return true;
  return false;
}

bool isFocusEscalationText(String text) {
  if (isDecisionLikeText(text)) return true;
  if (text.contains('[확인필요]') || text.contains('[검토요청]')) return true;
  return false;
}

/// Legacy notification filter when `snapshot.hub.alert_message_ids` is absent.
bool shouldLegacyNotifyForMessage({
  required String mode,
  required String text,
  String? fromKind,
  bool replyToHuman = false,
  bool proactive = false,
}) {
  final effective = parseNotifyModeStrict(mode) ?? 'all';
  if (effective == 'off') return false;
  if (effective == 'all') return true;
  if (effective == 'decisions') {
    return isDecisionLikeText(text);
  }
  // mode == 'focus'
  if (isFocusEscalationText(text)) return true;
  if (proactive) return false;
  if ((fromKind ?? '').trim().toLowerCase() == 'system') return false;
  return replyToHuman;
}

/// Adds [id] to a bounded insertion-ordered set, evicting the oldest entry
/// once [maxSize] is exceeded.
void addBoundedId(
  Set<int> target,
  int id, {
  int maxSize = kMaxTrackedAlertMessageIds,
}) {
  if (id <= 0) return;
  if (target.contains(id)) return;
  target.add(id);
  while (target.length > maxSize) {
    target.remove(target.first);
  }
}

enum BackgroundAlertState {
  stopped,
  connecting,
  connected,
  reconnecting,
  pausedForeground,
  authError,
  timedOut,
  disconnected;

  static BackgroundAlertState fromWire(Object? raw) {
    final s = (raw ?? '').toString().trim().toLowerCase();
    return switch (s) {
      'connecting' => BackgroundAlertState.connecting,
      'connected' => BackgroundAlertState.connected,
      'reconnecting' => BackgroundAlertState.reconnecting,
      'paused_foreground' => BackgroundAlertState.pausedForeground,
      'auth_error' => BackgroundAlertState.authError,
      'timed_out' => BackgroundAlertState.timedOut,
      'disconnected' => BackgroundAlertState.disconnected,
      _ => BackgroundAlertState.stopped,
    };
  }

  String get wireValue => switch (this) {
    BackgroundAlertState.stopped => 'stopped',
    BackgroundAlertState.connecting => 'connecting',
    BackgroundAlertState.connected => 'connected',
    BackgroundAlertState.reconnecting => 'reconnecting',
    BackgroundAlertState.pausedForeground => 'paused_foreground',
    BackgroundAlertState.authError => 'auth_error',
    BackgroundAlertState.timedOut => 'timed_out',
    BackgroundAlertState.disconnected => 'disconnected',
  };

  bool get isError =>
      this == BackgroundAlertState.authError ||
      this == BackgroundAlertState.timedOut ||
      this == BackgroundAlertState.disconnected;

  bool get isActiveOrWaiting =>
      this == BackgroundAlertState.connected ||
      this == BackgroundAlertState.connecting ||
      this == BackgroundAlertState.reconnecting ||
      this == BackgroundAlertState.pausedForeground;
}

@immutable
class BackgroundAlertStatus {
  const BackgroundAlertStatus({
    required this.state,
    this.isRunning = false,
    this.lastConnectedAtMs = 0,
    this.lastError = '',
    this.lastSeenMsgId = 0,
    this.hubName = '',
    this.hubUrl,
  });

  const BackgroundAlertStatus.stopped()
    : state = BackgroundAlertState.stopped,
      isRunning = false,
      lastConnectedAtMs = 0,
      lastError = '',
      lastSeenMsgId = 0,
      hubName = '',
      hubUrl = null;

  final BackgroundAlertState state;
  final bool isRunning;
  final int lastConnectedAtMs;
  final String lastError;
  final int lastSeenMsgId;
  final String hubName;
  final String? hubUrl;

  factory BackgroundAlertStatus.fromMap(Map<Object?, Object?> map) {
    final running = map['isRunning'] == true;
    final rawState = map['state'];
    final parsedState = BackgroundAlertState.fromWire(rawState);
    final effectiveState = (!running && parsedState.isActiveOrWaiting)
        ? BackgroundAlertState.stopped
        : parsedState;
    final rawHubUrl = (map['hubUrl'] ?? '').toString().trim();
    return BackgroundAlertStatus(
      state: effectiveState,
      isRunning: running,
      lastConnectedAtMs: (map['lastConnectedAtMs'] as num?)?.toInt() ?? 0,
      lastError: (map['lastError'] ?? '').toString().trim(),
      lastSeenMsgId: (map['lastSeenMsgId'] as num?)?.toInt() ?? 0,
      hubName: (map['hubName'] ?? '').toString().trim(),
      hubUrl: rawHubUrl.isEmpty ? null : rawHubUrl,
    );
  }

  String label({bool en = false}) => switch (state) {
    BackgroundAlertState.connected =>
      en ? 'Background alerts connected' : '백그라운드 알림 연결됨',
    BackgroundAlertState.connecting =>
      en ? 'Connecting background alerts...' : '백그라운드 알림 연결 중...',
    BackgroundAlertState.reconnecting =>
      en ? 'Reconnecting background alerts...' : '백그라운드 알림 재연결 중...',
    BackgroundAlertState.pausedForeground =>
      en ? 'Paused while app is open' : '앱 실행 중 (백그라운드 대기)',
    BackgroundAlertState.authError =>
      en ? 'Stopped due to auth error' : '인증 오류로 알림 중지됨',
    BackgroundAlertState.timedOut =>
      en ? 'Stopped due to OS timeout' : '시간 초과로 알림 중지됨',
    BackgroundAlertState.disconnected =>
      en ? 'Background alerts disconnected' : '연결 끊김 (재시도 한도 초과)',
    BackgroundAlertState.stopped =>
      en ? 'Background alerts stopped' : '백그라운드 알림 중지됨',
  };

  String detail({bool en = false}) {
    if (lastError.isNotEmpty &&
        (state.isError || state == BackgroundAlertState.reconnecting)) {
      return lastError;
    }
    if (lastConnectedAtMs > 0 && state == BackgroundAlertState.connected) {
      final dt = DateTime.fromMillisecondsSinceEpoch(lastConnectedAtMs);
      final hh = dt.hour.toString().padLeft(2, '0');
      final mm = dt.minute.toString().padLeft(2, '0');
      return en ? 'Connected at $hh:$mm' : '$hh:$mm 연결됨';
    }
    return '';
  }

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      (other is BackgroundAlertStatus &&
          other.state == state &&
          other.isRunning == isRunning &&
          other.lastConnectedAtMs == lastConnectedAtMs &&
          other.lastError == lastError &&
          other.lastSeenMsgId == lastSeenMsgId &&
          other.hubName == hubName &&
          other.hubUrl == hubUrl);

  @override
  int get hashCode => Object.hash(
    state,
    isRunning,
    lastConnectedAtMs,
    lastError,
    lastSeenMsgId,
    hubName,
    hubUrl,
  );
}
