/// Models for the canonical server CEO Decision Queue
/// (`/api/executive-overview/decisions`).
///
/// Kept separate from [HumanApproval] so formal approval cards and non-approval
/// CEO decisions (`person_question`, `org_case`, `task_review`) never conflate
/// counts or bypass `POST /api/approvals/:id/decide`.
library;

String? _trimOrNull(Object? raw) {
  if (raw == null) return null;
  final s = raw.toString().trim();
  return s.isEmpty ? null : s;
}

int? _intOrNull(Object? raw) {
  if (raw is int) return raw;
  if (raw is num) return raw.toInt();
  if (raw is String) return int.tryParse(raw.trim());
  return null;
}

List<String> _parseStringList(Object? raw) {
  if (raw is! List) return const <String>[];
  final out = <String>[];
  for (final entry in raw) {
    if (entry is String) {
      final trimmed = entry.trim();
      if (trimmed.isNotEmpty) out.add(trimmed);
    } else if (entry is Map) {
      final label = _trimOrNull(entry['label'] ?? entry['title'] ?? entry['id']);
      if (label != null) out.add(label);
    } else if (entry != null) {
      final trimmed = entry.toString().trim();
      if (trimmed.isNotEmpty) out.add(trimmed);
    }
  }
  return List<String>.unmodifiable(out);
}

String _severityFromJson(Map<String, dynamic> json) {
  final explicit = _trimOrNull(json['severity']);
  if (explicit != null) return explicit.toLowerCase();
  final rank = _intOrNull(json['severity_rank']);
  return switch (rank) {
    1 => 'critical',
    2 => 'high',
    3 => 'medium',
    _ => 'normal',
  };
}

String? _extractReBriefStatus(Object? raw) {
  if (raw is String) {
    final s = raw.trim();
    return s.isEmpty ? null : s;
  }
  if (raw is Map) {
    final s = _trimOrNull(raw['status']);
    return (s == null || s == 'none') ? null : s;
  }
  return null;
}

String? _extractReBriefPreview(Map<String, dynamic> json) {
  final direct = _trimOrNull(json['re_brief_reply_preview']);
  if (direct != null) return direct;
  final raw = json['re_brief_status'];
  if (raw is Map) {
    return _trimOrNull(raw['reply_preview']);
  }
  return null;
}

/// Verified origin anchor for jumping to the exact conversation or message.
///
/// When [status] is `'none'` or [roomId] is empty, clients must never guess a
/// generic `direct:<bot>` DM fallback.
class CeoDecisionAnchor {
  const CeoDecisionAnchor({
    required this.status,
    this.roomId,
    this.messageId,
    this.roomLabel,
    this.reason,
    this.targetBotId,
  });

  const CeoDecisionAnchor.none({this.reason, this.targetBotId})
    : status = 'none',
      roomId = null,
      messageId = null,
      roomLabel = null;

  final String status;
  final String? roomId;
  final int? messageId;
  final String? roomLabel;
  final String? reason;
  final String? targetBotId;

  bool get isNone =>
      status.trim().toLowerCase() == 'none' ||
      (roomId?.trim().isEmpty ?? true);

  bool get hasRoom => !isNone;

  bool get hasExactMessage =>
      hasRoom &&
      messageId != null &&
      messageId! > 0 &&
      (status == 'exact' || status == 'exact_message');

  factory CeoDecisionAnchor.fromJson(Map<String, dynamic> json) {
    final rawStatus = (_trimOrNull(json['status']) ?? 'none').toLowerCase();
    final roomId = _trimOrNull(json['room_id']);
    final messageId = _intOrNull(json['message_id']);
    final normalizedStatus =
        roomId == null ? 'none' : rawStatus;
    return CeoDecisionAnchor(
      status: normalizedStatus,
      roomId: roomId,
      messageId: messageId,
      roomLabel: _trimOrNull(json['room_label']),
      reason: _trimOrNull(json['reason']),
      targetBotId: _trimOrNull(json['target_bot_id']),
    );
  }
}

/// One row from `GET /api/executive-overview/decisions`.
class CeoDecisionItem {
  const CeoDecisionItem({
    required this.id,
    required this.sourceKind,
    required this.ownerLane,
    required this.title,
    this.summary = '',
    this.status = 'open',
    this.severity = 'normal',
    this.dueAt,
    this.requesterId,
    this.requesterAlias = '',
    this.createdAt,
    this.revision = '',
    this.duplicateOfId,
    this.linkedIds = const <String>[],
    this.linkedResolved = false,
    this.options = const <String>[],
    this.recommend = '',
    this.reason = '',
    this.sourceAnchor = const CeoDecisionAnchor.none(),
    this.reBriefStatus,
    this.reBriefReplyPreview,
    this.isExpired = false,
  });

  final String id;
  final String sourceKind;
  final String ownerLane;
  final String title;
  final String summary;
  final String status;
  final String severity;
  final String? dueAt;
  final String? requesterId;
  final String requesterAlias;
  final String? createdAt;
  final String revision;
  final String? duplicateOfId;
  final List<String> linkedIds;
  final bool linkedResolved;
  final List<String> options;
  final String recommend;
  final String reason;
  final CeoDecisionAnchor sourceAnchor;
  final String? reBriefStatus;
  final String? reBriefReplyPreview;
  final bool isExpired;

  bool get isApproval => sourceKind == 'approval';
  bool get isCeoDecision => ownerLane == 'ceo_decision';
  bool get isOpsIssue => ownerLane == 'ops_issue';

  bool get isOpen {
    final s = status.trim().toLowerCase();
    return s == 'open' ||
        s == 'new' ||
        s == 'pending' ||
        s == 'problem' ||
        s == 'person' ||
        s == 'review';
  }

  factory CeoDecisionItem.fromJson(Map<String, dynamic> json) {
    final rawAnchor = json['source_anchor'];
    final CeoDecisionAnchor anchor;
    if (rawAnchor is Map) {
      anchor = CeoDecisionAnchor.fromJson(Map<String, dynamic>.from(rawAnchor));
    } else {
      final anchorStatus =
          (_trimOrNull(json['anchor_status']) ?? 'none').toLowerCase();
      final roomId = _trimOrNull(json['room_id']);
      final msgId = _intOrNull(json['shown_message_id']);
      anchor = roomId != null && anchorStatus != 'none'
          ? CeoDecisionAnchor(
              status: anchorStatus,
              roomId: roomId,
              messageId: msgId,
            )
          : const CeoDecisionAnchor.none();
    }

    final summary =
        _trimOrNull(json['summary']) ??
        _trimOrNull(json['situation_preview']) ??
        _trimOrNull(json['question']) ??
        '';
    final requesterId = _trimOrNull(json['requester_id']);
    final requesterAlias =
        _trimOrNull(json['requester_alias']) ??
        _trimOrNull(json['requester_label']) ??
        requesterId ??
        '';
    final linkedIds = _parseStringList(
      json['linked_ids'] ?? json['duplicate_title_ids'],
    );
    final status =
        _trimOrNull(json['status']) ?? _trimOrNull(json['state']) ?? 'open';
    final ownerLane =
        (_trimOrNull(json['owner_lane']) ?? 'ceo_decision').toLowerCase();
    final sourceKind =
        (_trimOrNull(json['source_kind']) ?? 'person_question').toLowerCase();

    return CeoDecisionItem(
      id: (_trimOrNull(json['id']) ?? ''),
      sourceKind: sourceKind,
      ownerLane: ownerLane,
      title: _trimOrNull(json['title']) ?? _trimOrNull(json['question']) ?? '',
      summary: summary,
      status: status,
      severity: _severityFromJson(json),
      dueAt: _trimOrNull(json['due_at']),
      requesterId: requesterId,
      requesterAlias: requesterAlias,
      createdAt: _trimOrNull(json['created_at']),
      revision:
          _trimOrNull(json['revision']) ??
          _trimOrNull(json['revision_token']) ??
          '',
      duplicateOfId: _trimOrNull(json['duplicate_of_id']),
      linkedIds: linkedIds,
      linkedResolved: json['linked_resolved'] == true,
      options: _parseStringList(json['options']),
      recommend: _trimOrNull(json['recommend']) ?? '',
      reason: _trimOrNull(json['reason']) ?? '',
      sourceAnchor: anchor,
      reBriefStatus: _extractReBriefStatus(json['re_brief_status']),
      reBriefReplyPreview: _extractReBriefPreview(json),
      isExpired: json['is_expired'] == true,
    );
  }
}

/// Full decision detail payload from
/// `GET /api/executive-overview/decisions/<encoded-id>`.
class CeoDecisionDetail {
  const CeoDecisionDetail({
    required this.id,
    required this.sourceKind,
    required this.ownerLane,
    required this.status,
    required this.title,
    this.summary = '',
    this.question = '',
    this.situation = '',
    this.raised = '',
    this.requesterId,
    this.requesterAlias = '',
    this.dueAt,
    this.createdAt,
    this.severity = 'normal',
    this.isExpired = false,
    this.linkedIds = const <String>[],
    this.options = const <String>[],
    this.recommend = '',
    this.reason = '',
    this.availableActions = const <String>[],
    this.sourceAnchor = const CeoDecisionAnchor.none(),
    this.reBriefStatus,
    this.reBriefReplyPreview,
    required this.expectedState,
    required this.expectedRevision,
    this.officialApprovalEndpoint,
    this.approvalRevision,
    this.canDecide = true,
    this.canDefer = false,
    this.readOnlyReason,
    this.alreadyResolvedHint,
    this.missingFields = const <String>[],
  });

  final String id;
  final String sourceKind;
  final String ownerLane;
  final String status;
  final String title;
  final String summary;
  final String question;
  final String situation;
  final String raised;
  final String? requesterId;
  final String requesterAlias;
  final String? dueAt;
  final String? createdAt;
  final String severity;
  final bool isExpired;
  final List<String> linkedIds;
  final List<String> options;
  final String recommend;
  final String reason;
  final List<String> availableActions;
  final CeoDecisionAnchor sourceAnchor;
  final String? reBriefStatus;
  final String? reBriefReplyPreview;
  final String expectedState;
  final String expectedRevision;
  final String? officialApprovalEndpoint;
  final int? approvalRevision;
  final bool canDecide;
  final bool canDefer;
  final String? readOnlyReason;
  final String? alreadyResolvedHint;
  final List<String> missingFields;

  bool get isApproval => sourceKind == 'approval';

  factory CeoDecisionDetail.fromJson(Map<String, dynamic> json) {
    final rawDetail = json['detail'];
    final root = rawDetail is Map
        ? Map<String, dynamic>.from(rawDetail)
        : json;

    Map<String, dynamic> mapOf(Object? v) =>
        v is Map ? Map<String, dynamic>.from(v) : const <String, dynamic>{};

    final what = mapOf(root['what_and_why']);
    final facts = mapOf(root['facts_and_impact']);
    final optActions = mapOf(
      root['options_and_actions'] ?? root['options_and_recommendation'],
    );
    final fence = mapOf(root['fence']);
    final requesterMap = mapOf(what['requester']);
    final anchorMap = mapOf(root['source_anchor']);

    final sourceKind =
        (_trimOrNull(root['source_kind']) ?? 'person_question').toLowerCase();
    final ownerLane =
        (_trimOrNull(root['owner_lane']) ?? 'ceo_decision').toLowerCase();
    final expectedState =
        _trimOrNull(fence['expected_state']) ??
        _trimOrNull(fence['state']) ??
        _trimOrNull(root['status']) ??
        _trimOrNull(root['state']) ??
        'open';
    final expectedRevision =
        _trimOrNull(fence['expected_revision']) ??
        _trimOrNull(fence['revision_token']) ??
        _trimOrNull(root['revision']) ??
        _trimOrNull(root['revision_token']) ??
        '';

    final canDecide = fence['can_decide'] != false;
    final canDefer = fence['can_defer'] == true;
    final explicitActions = _parseStringList(
      optActions['available_actions'] ?? root['available_actions'],
    );
    final derivedActions = explicitActions.isNotEmpty
        ? explicitActions
        : List<String>.unmodifiable(<String>[
            if (sourceKind == 'person_question') ...[
              if (canDecide) 'answer',
              if (canDefer) 'defer',
              if (canDefer || canDecide) 'cancel',
              're_brief',
            ] else if (sourceKind == 'org_case') ...[
              if (canDecide) 'resolve_case',
              if (canDecide) 'cancel',
              're_brief',
            ] else if (sourceKind == 'incident') ...[
              if (canDecide) 'resolve_incident',
              if (canDecide) 'cancel',
              're_brief',
            ] else ...[
              're_brief',
            ],
          ]);

    final requesterId =
        _trimOrNull(requesterMap['id']) ??
        _trimOrNull(facts['requester_id']) ??
        _trimOrNull(root['requester_id']);
    final requesterAlias =
        _trimOrNull(facts['requester_alias']) ??
        _trimOrNull(requesterMap['label']) ??
        _trimOrNull(root['requester_alias']) ??
        requesterId ??
        '';

    final options = _parseStringList(optActions['options'] ?? root['options']);
    final recommend =
        _trimOrNull(optActions['recommend']) ??
        _trimOrNull(root['recommend']) ??
        '';
    final reason =
        _trimOrNull(optActions['reason']) ?? _trimOrNull(root['reason']) ?? '';

    final reBriefStatus = _extractReBriefStatus(
      root['re_brief_status'] ?? json['re_brief_status'],
    );
    final reBriefPreview =
        _extractReBriefPreview(root) ?? _extractReBriefPreview(json);

    return CeoDecisionDetail(
      id: _trimOrNull(root['id']) ?? '',
      sourceKind: sourceKind,
      ownerLane: ownerLane,
      status: _trimOrNull(root['status']) ?? expectedState,
      title:
          _trimOrNull(root['title']) ??
          _trimOrNull(what['title']) ??
          _trimOrNull(what['question']) ??
          '',
      summary:
          _trimOrNull(what['summary']) ??
          _trimOrNull(root['summary']) ??
          _trimOrNull(what['situation']) ??
          '',
      question:
          _trimOrNull(what['question']) ?? _trimOrNull(root['question']) ?? '',
      situation:
          _trimOrNull(what['situation']) ??
          _trimOrNull(root['situation']) ??
          '',
      raised: _trimOrNull(what['raised']) ?? _trimOrNull(root['raised']) ?? '',
      requesterId: requesterId,
      requesterAlias: requesterAlias,
      dueAt:
          _trimOrNull(facts['due_at']) ??
          _trimOrNull(what['due_at']) ??
          _trimOrNull(root['due_at']),
      createdAt:
          _trimOrNull(what['created_at']) ?? _trimOrNull(root['created_at']),
      severity: _severityFromJson(facts.isNotEmpty ? facts : root),
      isExpired: what['is_expired'] == true || root['is_expired'] == true,
      linkedIds: _parseStringList(facts['linked_ids'] ?? root['linked_ids']),
      options: options,
      recommend: recommend,
      reason: reason,
      availableActions: derivedActions,
      sourceAnchor: anchorMap.isNotEmpty
          ? CeoDecisionAnchor.fromJson(anchorMap)
          : const CeoDecisionAnchor.none(),
      reBriefStatus: reBriefStatus,
      reBriefReplyPreview: reBriefPreview,
      expectedState: expectedState,
      expectedRevision: expectedRevision,
      officialApprovalEndpoint: _trimOrNull(
        fence['official_approval_endpoint'],
      ),
      approvalRevision: _intOrNull(fence['approval_revision']),
      canDecide: canDecide,
      canDefer: canDefer,
      readOnlyReason: _trimOrNull(fence['read_only_reason']),
      alreadyResolvedHint: _trimOrNull(facts['already_resolved_hint']),
      missingFields: _parseStringList(optActions['missing_fields']),
    );
  }
}

/// Canonical queue snapshot from `GET /api/executive-overview/decisions`.
class CeoDecisionQueueSnapshot {
  const CeoDecisionQueueSnapshot({
    this.items = const <CeoDecisionItem>[],
    this.canonicalCeoTotal = 0,
    this.canonicalOpsTotal = 0,
    this.formalApprovalsPending = 0,
    this.rawTotal = 0,
    this.duplicatesCollapsed = 0,
    this.linkedResolvedExcluded = 0,
    this.decisionsRevision = '',
    this.hasMore = false,
    this.legacyUnsupported = false,
  });

  const CeoDecisionQueueSnapshot.legacyUnsupported()
    : items = const <CeoDecisionItem>[],
      canonicalCeoTotal = 0,
      canonicalOpsTotal = 0,
      formalApprovalsPending = 0,
      rawTotal = 0,
      duplicatesCollapsed = 0,
      linkedResolvedExcluded = 0,
      decisionsRevision = '',
      hasMore = false,
      legacyUnsupported = true;

  final List<CeoDecisionItem> items;
  final int canonicalCeoTotal;
  final int canonicalOpsTotal;
  final int formalApprovalsPending;
  final int rawTotal;
  final int duplicatesCollapsed;
  final int linkedResolvedExcluded;
  final String decisionsRevision;
  final bool hasMore;
  final bool legacyUnsupported;

  factory CeoDecisionQueueSnapshot.fromJson(Map<String, dynamic> json) {
    final rawItems = json['items'];
    final items = <CeoDecisionItem>[];
    if (rawItems is List) {
      for (final raw in rawItems) {
        if (raw is Map<String, dynamic>) {
          items.add(CeoDecisionItem.fromJson(raw));
        } else if (raw is Map) {
          items.add(CeoDecisionItem.fromJson(Map<String, dynamic>.from(raw)));
        }
      }
    }
    final canonicalCeoTotal =
        _intOrNull(json['canonical_ceo_total']) ??
        _intOrNull(json['ceo_decision_total']) ??
        items.where((i) => i.isCeoDecision && i.isOpen).length;
    final canonicalOpsTotal =
        _intOrNull(json['canonical_ops_total']) ??
        _intOrNull(json['ops_issue_total']) ??
        items.where((i) => i.isOpsIssue && i.isOpen).length;
    final formalApprovalsPending =
        _intOrNull(json['formal_approvals_pending']) ??
        items.where((i) => i.isApproval && i.isOpen).length;
    final rawTotal =
        _intOrNull(json['raw_total']) ??
        _intOrNull(json['total']) ??
        items.length;

    return CeoDecisionQueueSnapshot(
      items: List<CeoDecisionItem>.unmodifiable(items),
      canonicalCeoTotal: canonicalCeoTotal,
      canonicalOpsTotal: canonicalOpsTotal,
      formalApprovalsPending: formalApprovalsPending,
      rawTotal: rawTotal,
      duplicatesCollapsed: _intOrNull(json['duplicates_collapsed']) ?? 0,
      linkedResolvedExcluded: _intOrNull(json['linked_resolved_excluded']) ?? 0,
      decisionsRevision: _trimOrNull(json['decisions_revision']) ?? '',
      hasMore: json['has_more'] == true,
      legacyUnsupported: false,
    );
  }
}

/// Response from `POST /api/executive-overview/decisions/<encoded-id>/act`.
class CeoDecisionActionResult {
  const CeoDecisionActionResult({
    required this.ok,
    this.duplicate = false,
    this.id = '',
    this.action = '',
    this.state,
    this.outcome,
    this.revision,
    this.roomId,
    this.requestMessageId,
    this.nextAt,
  });

  final bool ok;
  final bool duplicate;
  final String id;
  final String action;
  final String? state;
  final String? outcome;
  final String? revision;
  final String? roomId;
  final int? requestMessageId;
  final String? nextAt;

  factory CeoDecisionActionResult.fromJson(Map<String, dynamic> json) {
    return CeoDecisionActionResult(
      ok: json['ok'] != false,
      duplicate: json['duplicate'] == true,
      id: _trimOrNull(json['id']) ?? '',
      action: _trimOrNull(json['action']) ?? '',
      state: _trimOrNull(json['state']) ?? _trimOrNull(json['status']),
      outcome: _trimOrNull(json['outcome']),
      revision:
          _trimOrNull(json['revision']) ?? _trimOrNull(json['revision_token']),
      roomId: _trimOrNull(json['room_id']),
      requestMessageId: _intOrNull(json['request_message_id']),
      nextAt: _trimOrNull(json['next_at']),
    );
  }
}
