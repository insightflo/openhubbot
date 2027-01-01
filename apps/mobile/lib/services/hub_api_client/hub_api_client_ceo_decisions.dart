part of '../hub_api_client.dart';

extension _HubApiClientCeoDecisionsPart on HubApiClient {
  /// Fetches the canonical server CEO decision queue.
  ///
  /// Explicitly falls back to [CeoDecisionQueueSnapshot.legacyUnsupported] on
  /// HTTP `404`/`405`/`501` from legacy brokers instead of throwing.
  Future<CeoDecisionQueueSnapshot> _fetchCeoDecisions({
    String lane = 'ceo',
    String status = 'open',
    bool dedup = true,
    int limit = 50,
    int offset = 0,
  }) async {
    try {
      final data = await _requestJson(
        'GET',
        '/api/executive-overview/decisions',
        query: {
          'lane': lane,
          'status': status,
          'dedup': dedup ? '1' : '0',
          'limit': '$limit',
          'offset': '$offset',
        },
      );
      return CeoDecisionQueueSnapshot.fromJson(data);
    } on HubApiException catch (e) {
      if (!e.isAuthGate &&
          (e.statusCode == 404 || e.statusCode == 405 || e.statusCode == 501)) {
        return const CeoDecisionQueueSnapshot.legacyUnsupported();
      }
      rethrow;
    }
  }

  /// Fetches full read-only detail for one canonical decision item.
  Future<CeoDecisionDetail> _fetchCeoDecisionDetail(String decisionId) async {
    final data = await _requestJson(
      'GET',
      '/api/executive-overview/decisions/${Uri.encodeComponent(decisionId)}',
    );
    return CeoDecisionDetail.fromJson(data);
  }

  /// Executes a confirmation-gated lifecycle action on a canonical decision.
  ///
  /// Formal `approval` cards must still use [decideApproval].
  Future<CeoDecisionActionResult> _actOnCeoDecision(
    String decisionId, {
    required String action,
    required String expectedState,
    required String expectedRevision,
    required String idempotencyKey,
    String? selectedOption,
    String? note,
    int? deferHours,
  }) async {
    final trimmedOption = selectedOption?.trim() ?? '';
    final trimmedNote = note?.trim() ?? '';
    final body = <String, dynamic>{
      'action': action,
      'confirm': true,
      if (expectedState.trim().isNotEmpty)
        'expected_state': expectedState.trim(),
      if (expectedRevision.trim().isNotEmpty)
        'expected_revision': expectedRevision.trim(),
      if (idempotencyKey.trim().isNotEmpty)
        'idempotency_key': idempotencyKey.trim(),
      if (trimmedOption.isNotEmpty) 'selected_option': trimmedOption,
      if (trimmedNote.isNotEmpty) 'note': trimmedNote,
      if (trimmedNote.isNotEmpty && action == 'answer')
        'answer_text': trimmedNote,
      if (trimmedNote.isNotEmpty &&
          (action == 'cancel' ||
              action == 'resolve_case' ||
              action == 'resolve_incident'))
        'reason': trimmedNote,
      'defer_hours': ?deferHours,
    };
    final data = await _requestJson(
      'POST',
      '/api/executive-overview/decisions/${Uri.encodeComponent(decisionId)}/act',
      body: body,
    );
    return CeoDecisionActionResult.fromJson(data);
  }
}
