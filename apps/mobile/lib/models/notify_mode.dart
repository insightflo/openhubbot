/// 4-tier notification policy shared across mobile models, controller, and UI.
const List<String> kNotifyModes = <String>['all', 'focus', 'decisions', 'off'];

const String kDefaultNotifyMode = 'all';

/// Normalizes a raw notify mode string, falling back to `off` when legacy
/// `notify_muted` is true.
String normalizeNotifyMode(
  Object? raw, {
  bool notifyMuted = false,
  String fallback = kDefaultNotifyMode,
}) {
  if (raw is String) {
    final normalized = raw.trim().toLowerCase();
    if (kNotifyModes.contains(normalized)) return normalized;
  }
  if (notifyMuted) return 'off';
  return kNotifyModes.contains(fallback) ? fallback : kDefaultNotifyMode;
}

/// Resolves the effective notify mode from a peer JSON payload.
String resolvePeerNotifyMode(Map<String, dynamic> json) {
  final muted = json['notify_muted'] == true || json['notify_muted'] == 1;
  return normalizeNotifyMode(json['notify_mode'], notifyMuted: muted);
}

/// Localized compact label for the 4-tier segmented pill.
String notifyModeLabel(String mode, {bool english = false}) {
  switch (normalizeNotifyMode(mode)) {
    case 'focus':
      return english ? 'Focus' : '집중';
    case 'decisions':
      return english ? 'Decisions' : '결정만';
    case 'off':
      return english ? 'Off' : '끔';
    default:
      return english ? 'All' : '전체';
  }
}

/// Pure mobile alert gate mirroring `broker/notify_policy.ts`.
///
/// `off` blocks everything (including approvals & incidents).
/// `decisions` allows approvals, incidents, daily briefings, task reviews, and
/// schedule escalations. `focus` adds direct replies to the human.
bool canDispatchMobileAlert(
  String mode, {
  required String kind,
  bool isDirectReply = false,
  bool proactive = false,
  bool isDailyBriefing = false,
}) {
  final effective = normalizeNotifyMode(mode);
  if (effective == 'off') return false;
  if (effective == 'all') return true;

  final isDecisionKind =
      kind == 'approval' ||
      kind == 'incident_open' ||
      kind == 'incident_resolve' ||
      kind == 'daily_briefing' ||
      kind == 'task_review' ||
      kind == 'schedule_escalation' ||
      isDailyBriefing;
  if (effective == 'decisions') return isDecisionKind;

  // focus
  if (isDecisionKind) return true;
  if (kind == 'direct_reply' || kind == 'message') {
    return isDirectReply && !proactive;
  }
  return false;
}
