part of '../hub_controller.dart';

class _CeoDecisionsState {
  CeoDecisionQueueSnapshot? snapshot;
  bool loading = false;
  int requestGen = 0;
  String lastSeenRevision = '';
  int actionSeq = 0;
}

/// Canonical server CEO Decision Queue state, live SSE sync, and lifecycle
/// actions (`/api/executive-overview/decisions`).
extension HubControllerCeoDecisionsExt on HubController {
  /// Formal `human_approvals` pending count kept strictly separate from
  /// non-approval CEO decisions (`person_question`, `org_case`, etc.).
  int get formalPendingApprovalsCount => pendingApprovals.length;

  CeoDecisionQueueSnapshot? get ceoDecisions => _ceoDecisionsState.snapshot;

  bool get ceoDecisionsLoading => _ceoDecisionsState.loading;

  bool get ceoDecisionsLegacyFallback =>
      _ceoDecisionsState.snapshot?.legacyUnsupported ?? false;

  /// Canonical open non-approval CEO decisions (`person_question`, `org_case`,
  /// `task_review`) from `GET /api/executive-overview/decisions`.
  List<CeoDecisionItem> get canonicalCeoDecisions {
    final snap = _ceoDecisionsState.snapshot;
    if (snap == null || snap.legacyUnsupported) {
      return const <CeoDecisionItem>[];
    }
    return List<CeoDecisionItem>.unmodifiable(
      snap.items.where(
        (item) => item.isCeoDecision && !item.isApproval && item.isOpen,
      ),
    );
  }

  /// Authoritative count of open non-approval CEO decisions.
  int get canonicalNonApprovalCeoDecisionCount {
    final snap = _ceoDecisionsState.snapshot;
    if (snap == null || snap.legacyUnsupported) return 0;
    final fromTotals = (snap.canonicalCeoTotal - snap.formalApprovalsPending)
        .clamp(0, 1 << 30);
    final fromItems = canonicalCeoDecisions.length;
    return fromTotals > fromItems ? fromTotals : fromItems;
  }

  /// Authoritative total CEO decisions count (formal approvals + non-approval
  /// CEO decisions). Falls back to [pendingApprovals.length] on legacy hubs.
  int get canonicalCeoDecisionCount {
    final snap = _ceoDecisionsState.snapshot;
    if (snap == null || snap.legacyUnsupported) {
      return pendingApprovals.length;
    }
    return formalPendingApprovalsCount + canonicalNonApprovalCeoDecisionCount;
  }

  /// Authoritative operational issues count, kept strictly separate from CEO
  /// decisions.
  int get canonicalOpsIssuesCount {
    final snap = _ceoDecisionsState.snapshot;
    if (snap == null || snap.legacyUnsupported) return 0;
    return snap.canonicalOpsTotal;
  }

  int _inboxActionCountWithCeoDecisions() {
    final extraCeo = canonicalNonApprovalCeoDecisionCount;
    final inbox = _inbox;
    if (inbox != null) {
      return inbox.counts.totalAction + extraCeo;
    }
    return pendingApprovals.length + extraCeo + reviewTaskCount;
  }

  void _resetInboxAndCeoDecisions() {
    _approvals = const [];
    _inbox = null;
    _inboxLoading = false;
    _ceoDecisionsState
      ..snapshot = null
      ..loading = false
      ..lastSeenRevision = '';
    _ceoDecisionsState.requestGen++;
  }

  void _scheduleInitialInboxAndCeoDecisions() {
    unawaited(refreshInbox(silent: true, includeDecisions: false));
    if (_ceoDecisionsState.lastSeenRevision.isEmpty) {
      unawaited(refreshCeoDecisions(silent: true));
    }
  }

  void _scheduleInboxAndCeoDecisionsRefresh() {
    unawaited(refreshInbox(silent: true, includeDecisions: false));
    unawaited(refreshCeoDecisions(silent: true));
  }

  void _syncCeoDecisionsFromSnapshot(HubSnapshot snap) {
    final incomingDecisionRev = snap.ceoDecisionsRevision?.trim() ?? '';
    if (incomingDecisionRev.isNotEmpty &&
        incomingDecisionRev != _ceoDecisionsState.lastSeenRevision) {
      _ceoDecisionsState.lastSeenRevision = incomingDecisionRev;
      unawaited(refreshCeoDecisions(silent: true));
    }
  }

  Future<void> refreshCeoDecisions({bool silent = true}) async {
    final st = _ceoDecisionsState;
    final gen = ++st.requestGen;
    final client = _client;
    final epoch = _connectionEpoch;
    if (client == null) return;
    if (!st.loading) {
      st.loading = true;
      if (!_disposed) _notify();
    }

    bool isCurrent() =>
        !_disposed &&
        gen == st.requestGen &&
        epoch == _connectionEpoch &&
        identical(client, _client);

    try {
      final snap = await client.fetchCeoDecisions(
        lane: 'ceo',
        status: 'open',
        dedup: true,
        limit: 50,
      );
      if (!isCurrent()) return;
      st.snapshot = snap;
      if (snap.decisionsRevision.isNotEmpty) {
        st.lastSeenRevision = snap.decisionsRevision;
      }
    } catch (_) {
      if (!isCurrent()) return;
      if (!silent) rethrow;
    } finally {
      if (isCurrent()) {
        st.loading = false;
        _notify();
      }
    }
  }

  Future<CeoDecisionDetail> loadCeoDecisionDetail(String decisionId) async {
    final c = _client;
    if (c == null) throw HubApiException('허브에 연결되지 않았습니다.');
    return c.fetchCeoDecisionDetail(decisionId);
  }

  Future<CeoDecisionActionResult> actOnCeoDecision(
    String decisionId, {
    required String action,
    required String expectedState,
    required String expectedRevision,
    String? idempotencyKey,
    String? selectedOption,
    String? note,
    int? deferHours,
  }) async {
    final c = _client;
    if (c == null) throw HubApiException('허브에 연결되지 않았습니다.');
    final key = (idempotencyKey != null && idempotencyKey.trim().isNotEmpty)
        ? idempotencyKey.trim()
        : 'mobile:$decisionId:$action:${DateTime.now().microsecondsSinceEpoch}:${++_ceoDecisionsState.actionSeq}';
    final CeoDecisionActionResult result;
    try {
      result = await c.actOnCeoDecision(
        decisionId,
        action: action,
        expectedState: expectedState,
        expectedRevision: expectedRevision,
        idempotencyKey: key,
        selectedOption: selectedOption,
        note: note,
        deferHours: deferHours,
      );
    } on HubApiException catch (e) {
      if (e.statusCode == 409) {
        _scheduleInboxAndCeoDecisionsRefresh();
      }
      rethrow;
    }
    await Future.wait<void>([
      refreshCeoDecisions(silent: true),
      refreshInbox(silent: true, includeDecisions: false),
    ]);
    return result;
  }
}
