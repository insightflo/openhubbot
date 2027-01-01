part of '../demo_hub_client.dart';

extension _DemoCeoDecisionsPart on DemoHubApiClient {
  Future<CeoDecisionQueueSnapshot> _demoFetchCeoDecisions({
    String lane = 'ceo',
    String status = 'open',
    bool dedup = true,
    int limit = 50,
    int offset = 0,
  }) async {
    final pending = _approvals.where((a) => a.isPending).toList();
    final items = <CeoDecisionItem>[
      for (final a in pending)
        CeoDecisionItem(
          id: 'approval:${a.id}',
          sourceKind: 'approval',
          ownerLane: 'ceo_decision',
          title: a.title,
          summary: a.summary,
          status: a.status,
          severity: 'high',
          requesterId: a.requesterId,
          requesterAlias: a.requesterAlias,
          createdAt: a.createdAt,
          revision: 'demo-ap-${a.id}',
          options: a.options,
          sourceAnchor: a.sourceRoomId.trim().isNotEmpty
              ? CeoDecisionAnchor(
                  status: a.sourceMessageId != null ? 'exact' : 'room_only',
                  roomId: a.sourceRoomId.trim(),
                  messageId: a.sourceMessageId ?? a.relayMessageId,
                  roomLabel: a.sourceRoomLabel.trim().isEmpty
                      ? null
                      : a.sourceRoomLabel.trim(),
                )
              : const CeoDecisionAnchor.none(),
        ),
    ];
    return CeoDecisionQueueSnapshot(
      items: List<CeoDecisionItem>.unmodifiable(items),
      canonicalCeoTotal: items.length,
      canonicalOpsTotal: 0,
      formalApprovalsPending: items.length,
      rawTotal: items.length,
      decisionsRevision: 'demo-${items.length}',
    );
  }

  Future<CeoDecisionDetail> _demoFetchCeoDecisionDetail(
    String decisionId,
  ) async {
    if (decisionId.startsWith('approval:')) {
      final aid = int.tryParse(decisionId.substring('approval:'.length));
      for (final a in _approvals) {
        if (a.id == aid) {
          return CeoDecisionDetail(
            id: decisionId,
            sourceKind: 'approval',
            ownerLane: 'ceo_decision',
            status: a.status,
            title: a.title,
            summary: a.summary,
            question: a.title,
            situation: a.summary,
            requesterId: a.requesterId,
            requesterAlias: a.requesterAlias,
            createdAt: a.createdAt,
            options: a.options,
            availableActions: const <String>['re_brief'],
            sourceAnchor: a.sourceRoomId.trim().isNotEmpty
                ? CeoDecisionAnchor(
                    status: a.sourceMessageId != null ? 'exact' : 'room_only',
                    roomId: a.sourceRoomId.trim(),
                    messageId: a.sourceMessageId ?? a.relayMessageId,
                    roomLabel: a.sourceRoomLabel.trim().isEmpty
                        ? null
                        : a.sourceRoomLabel.trim(),
                  )
                : const CeoDecisionAnchor.none(),
            expectedState: a.status,
            expectedRevision: 'demo-ap-${a.id}',
            officialApprovalEndpoint: '/api/approvals/${a.id}/decide',
            canDecide: a.isPending,
          );
        }
      }
    }
    throw HubApiException('decision_not_found', statusCode: 404);
  }

  Future<CeoDecisionActionResult> _demoActOnCeoDecision(
    String decisionId, {
    required String action,
    required String expectedState,
    required String expectedRevision,
    required String idempotencyKey,
    String? selectedOption,
    String? note,
    int? deferHours,
  }) async {
    return CeoDecisionActionResult(
      ok: true,
      id: decisionId,
      action: action,
      state: action == 're_brief' ? 'pending_reply' : 'answered',
      outcome: selectedOption ?? note ?? action,
    );
  }
}
