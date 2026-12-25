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

/// Normalizes an incident target key, mirroring `broker/notify_policy.ts`.
String normalizeIncidentTargetKeyMobile(String target) {
  final edgePunct = RegExp(r'''^[`"'():;,.\-\s]+|[`"'():;,.\-\s]+$''');
  var cleaned = target
      .toLowerCase()
      .trim()
      .replaceAll(RegExp(r'^(?:\[(?:장애해소|장애)\]\s*)+'), '')
      .replaceAll(edgePunct, '')
      .replaceAll(RegExp(r'\s+'), ' ')
      .trim();
  while (cleaned.length >= 2 &&
      ((cleaned.startsWith('[') && cleaned.endsWith(']')) ||
          (cleaned.startsWith('(') && cleaned.endsWith(')')) ||
          (cleaned.startsWith('{') && cleaned.endsWith('}')))) {
    cleaned = cleaned.substring(1, cleaned.length - 1).replaceAll(edgePunct, '').trim();
  }
  return cleaned.length > 120 ? cleaned.substring(0, 120) : cleaned;
}

/// Strictly parses `[장애] <target>` / `[장애해소] <target>` on the FIRST
/// non-empty line, rejecting code fences, quotes, inline backticks, prose, and
/// punctuation-only targets. Returns `'open'`, `'resolve'`, or `null`.
String? parseIncidentMarkerKindMobile(String text) {
  if (text.isEmpty) return null;
  String? firstNonEmpty;
  for (final line in text.split(RegExp(r'\r?\n'))) {
    if (line.trim().isNotEmpty) {
      firstNonEmpty = line.trim();
      break;
    }
  }
  if (firstNonEmpty == null) return null;
  if (firstNonEmpty.startsWith('```') ||
      firstNonEmpty.startsWith('~~~') ||
      firstNonEmpty.startsWith('>') ||
      firstNonEmpty.startsWith('`')) {
    return null;
  }
  final match = RegExp(r'^\[(장애해소|장애)\]\s+(\S.*)$').firstMatch(firstNonEmpty);
  if (match == null) return null;
  final rawTarget = (match.group(2) ?? '').trim();
  if (rawTarget.isEmpty || normalizeIncidentTargetKeyMobile(rawTarget).isEmpty) {
    return null;
  }
  return match.group(1) == '장애해소' ? 'resolve' : 'open';
}

/// Pure mobile alert gate mirroring `broker/notify_policy.ts`.
///
/// `off` blocks everything (including approvals & incidents).
/// `decisions` allows approvals, incidents, and daily briefings. `focus` adds
/// task reviews, schedule escalations, and direct replies to the human.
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
      isDailyBriefing;
  if (effective == 'decisions') return isDecisionKind;

  // focus
  if (isDecisionKind) return true;
  if (kind == 'task_review' || kind == 'schedule_escalation') return true;
  if (kind == 'direct_reply' || kind == 'message') {
    return isDirectReply && !proactive;
  }
  return false;
}
