part of '../home_shell.dart';

class _CeoInboxSheet extends StatefulWidget {
  const _CeoInboxSheet({required this.controller});

  final HubController controller;

  @override
  State<_CeoInboxSheet> createState() => _CeoInboxSheetState();
}

class _CeoInboxSheetState extends State<_CeoInboxSheet> {
  String _lane = 'decide';
  final Set<int> _decisionInFlight = <int>{};
  final Set<int> _expandedInputIds = <int>{};

  int _countForLane(CeoInboxCounts counts, String lane) => switch (lane) {
    'decide' =>
      counts.decide + widget.controller.canonicalNonApprovalCeoDecisionCount,
    'unblock' => counts.unblock,
    'respond' => counts.respond,
    'activity' => counts.activity,
    _ => 0,
  };

  Future<void> _openCanonicalDecisionDetail(CeoDecisionItem item) async {
    final action = await showAppModalBottomSheet<_HomeSheetAction>(
      context: context,
      builder: (_) => _CeoDecisionDetailSheet(
        controller: widget.controller,
        item: item,
      ),
    );
    if (!mounted || action == null) return;
    Navigator.of(context).pop(action);
  }

  String _sourceKindLabel(AppStrings s, String sourceKind) =>
      switch (sourceKind) {
        'person_question' => s.t('대표 확인', 'CEO Question'),
        'org_case' => s.t('조직 결정', 'Org Decision'),
        'task_review' => s.t('완료 검토', 'Task Review'),
        'incident' => s.t('운영 장애', 'Incident'),
        _ => s.t('대표 결정', 'CEO Decision'),
      };

  Widget _decisionSummaryStrip(
    BuildContext context,
    AppStrings s, {
    required int formalCount,
    required int ceoCount,
    required int opsCount,
    required bool legacyUnsupported,
  }) {
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);

    return Container(
      key: const Key('ceo-inbox-decision-summary'),
      margin: const EdgeInsets.fromLTRB(14, 10, 14, 4),
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
      decoration: BoxDecoration(
        color: isDark
            ? AppColors.primaryBg
            : const Color(0xFFE0F5F1),
        borderRadius: BorderRadius.circular(AppRadius.md),
        border: Border.all(
          color: accent.withValues(alpha: isDark ? 0.34 : 0.28),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 6,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              Text(
                s.t(
                  '공식 승인 $formalCount · 대표 결정 $ceoCount',
                  'Formal approvals $formalCount · CEO decisions $ceoCount',
                ),
                key: const Key('ceo-inbox-decision-summary-counts'),
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w800,
                  fontFeatures: const [FontFeature.tabularFigures()],
                  color: accent,
                ),
              ),
              if (opsCount > 0)
                Container(
                  key: const Key('ceo-inbox-ops-issues-tag'),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 7,
                    vertical: 2,
                  ),
                  decoration: BoxDecoration(
                    color: amberFg.withValues(alpha: isDark ? 0.16 : 0.12),
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Text(
                    s.t('운영 이슈 $opsCount', 'Ops issues $opsCount'),
                    style: TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.w700,
                      fontFeatures: const [FontFeature.tabularFigures()],
                      color: amberFg,
                    ),
                  ),
                ),
            ],
          ),
          if (legacyUnsupported) ...[
            const SizedBox(height: 4),
            Text(
              s.t(
                '구버전 허브: 공식 승인 카드만 표시',
                'Legacy hub: formal approval cards only',
              ),
              key: const Key('ceo-inbox-legacy-fallback-note'),
              style: TextStyle(
                fontSize: 11.5,
                color: cs.onSurface.withValues(alpha: 0.74),
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _canonicalDecisionCard(
    BuildContext context,
    AppStrings s,
    CeoDecisionItem item,
  ) {
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    final requester = item.requesterAlias.trim();
    final metaParts = <String>[
      if (requester.isNotEmpty) '@$requester',
      if ((item.dueAt ?? '').trim().isNotEmpty)
        '${s.t('기한', 'Due')}: ${item.dueAt!.trim()}',
      if (item.isExpired) s.t('기한 만료', 'Expired'),
    ];

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 5),
      child: Material(
        color: isDark ? AppColors.darkCard : AppColors.lightCard,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AppRadius.md),
          side: BorderSide(
            color: cs.outlineVariant.withValues(alpha: isDark ? 0.52 : 0.9),
          ),
        ),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          key: ValueKey('ceo-decision-card-${item.id}'),
          onTap: () => unawaited(_openCanonicalDecisionDetail(item)),
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 48),
            child: Padding(
              padding: const EdgeInsets.all(12),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Wrap(
                          spacing: 6,
                          runSpacing: 4,
                          crossAxisAlignment: WrapCrossAlignment.center,
                          children: [
                            Container(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 7,
                                vertical: 2,
                              ),
                              decoration: BoxDecoration(
                                color: accent.withValues(
                                  alpha: isDark ? 0.16 : 0.12,
                                ),
                                borderRadius: BorderRadius.circular(999),
                              ),
                              child: Text(
                                _sourceKindLabel(s, item.sourceKind),
                                style: TextStyle(
                                  fontSize: 10.5,
                                  fontWeight: FontWeight.w700,
                                  color: accent,
                                ),
                              ),
                            ),
                            if (item.recommend.trim().isNotEmpty)
                              Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 7,
                                  vertical: 2,
                                ),
                                decoration: BoxDecoration(
                                  color: cs.onSurface.withValues(alpha: 0.08),
                                  borderRadius: BorderRadius.circular(999),
                                ),
                                child: Text(
                                  s.t(
                                    '추천: ${item.recommend.trim()}',
                                    'Rec: ${item.recommend.trim()}',
                                  ),
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(
                                    fontSize: 10.5,
                                    fontWeight: FontWeight.w700,
                                    color: cs.onSurface.withValues(alpha: 0.84),
                                  ),
                                ),
                              ),
                            if (item.reBriefStatus == 'pending_reply' ||
                                item.reBriefStatus == 'replied')
                              Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 7,
                                  vertical: 2,
                                ),
                                decoration: BoxDecoration(
                                  color: amberFg.withValues(
                                    alpha: isDark ? 0.16 : 0.12,
                                  ),
                                  borderRadius: BorderRadius.circular(999),
                                ),
                                child: Text(
                                  item.reBriefStatus == 'replied'
                                      ? s.t('재브리핑 회신', 'Re-brief replied')
                                      : s.t('재브리핑 대기', 'Re-brief pending'),
                                  style: TextStyle(
                                    fontSize: 10.5,
                                    fontWeight: FontWeight.w700,
                                    color: amberFg,
                                  ),
                                ),
                              ),
                          ],
                        ),
                        const SizedBox(height: 6),
                        Text(
                          item.title.trim().isNotEmpty
                              ? item.title.trim()
                              : item.id,
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.w800,
                            height: 1.25,
                          ),
                        ),
                        if (item.summary.trim().isNotEmpty) ...[
                          const SizedBox(height: 4),
                          Text(
                            item.summary.trim(),
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 12.5,
                              height: 1.35,
                              color: cs.onSurface.withValues(alpha: 0.76),
                            ),
                          ),
                        ],
                        if (metaParts.isNotEmpty) ...[
                          const SizedBox(height: 6),
                          Text(
                            metaParts.join(' · '),
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 11.5,
                              color: cs.onSurface.withValues(alpha: 0.64),
                            ),
                          ),
                        ],
                      ],
                    ),
                  ),
                  const SizedBox(width: 6),
                  Padding(
                    padding: const EdgeInsets.only(top: 10),
                    child: Icon(
                      Icons.chevron_right_rounded,
                      color: cs.onSurface.withValues(alpha: 0.58),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Future<void> _refreshInbox() async {
    final s = AppStrings.of(context, widget.controller);
    try {
      await widget.controller.refreshInbox(silent: false);
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            content: Text(
              s.t('인박스를 새로고침하지 못했습니다.', 'Could not refresh the inbox.'),
            ),
          ),
        );
    }
  }

  Future<void> _decide(
    CeoInboxDecideItem item, {
    required String decision,
    String? note,
    String? selectedOption,
    List<String>? selectedOptions,
    String? otherText,
    Map<String, dynamic>? answers,
  }) async {
    if (_decisionInFlight.contains(item.id)) return;
    if (item.requiresVaultAdmin && !widget.controller.isVaultUnlocked) {
      final token = await promptVaultAdminUnlock(
        context,
        widget.controller,
      );
      if (token == null || !mounted) return;
    }
    setState(() => _decisionInFlight.add(item.id));
    final s = AppStrings.of(context, widget.controller);
    try {
      await widget.controller.decideApproval(
        item.id,
        decision: decision,
        note: note,
        selectedOption: selectedOption,
        selectedOptions: selectedOptions,
        otherText: otherText,
        answers: answers,
        vaultAdminToken: widget.controller.vaultAdminToken,
        secretCapable: item.hasSecretFields,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(content: Text(s.t('결정을 반영했습니다.', 'Decision recorded.'))),
        );
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            content: Text(
              s.t(
                '결정을 반영하지 못했습니다. 다시 시도해 주세요.',
                'Could not record the decision. Please try again.',
              ),
            ),
          ),
        );
    } finally {
      if (mounted) {
        setState(() => _decisionInFlight.remove(item.id));
      }
    }
  }

  Future<void> _promptRevise(CeoInboxDecideItem item) async {
    final note = await showDialog<String>(
      context: context,
      builder: (_) => _CeoInboxReviseDialog(controller: widget.controller),
    );
    final trimmed = note?.trim() ?? '';
    if (trimmed.isEmpty) return;
    await _decide(item, decision: 'revised', note: trimmed);
  }

  Widget _laneEmpty(
    BuildContext context,
    AppStrings s,
    String title,
    String body,
  ) {
    final cs = Theme.of(context).colorScheme;
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              Icons.inbox_outlined,
              size: 34,
              color: cs.onSurface.withValues(alpha: 0.56),
            ),
            const SizedBox(height: 10),
            Text(
              title,
              textAlign: TextAlign.center,
              style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 4),
            Text(
              body,
              textAlign: TextAlign.center,
              style: TextStyle(
                fontSize: 12.5,
                color: cs.onSurface.withValues(alpha: 0.68),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _decisionCard(
    BuildContext context,
    AppStrings s,
    CeoInboxDecideItem item,
  ) {
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final busy = _decisionInFlight.contains(item.id);
    final expanded = _expandedInputIds.contains(item.id);
    final requester = item.requesterAlias.trim().isNotEmpty
        ? item.requesterAlias.trim()
        : item.requesterId.trim();
    return Container(
      key: ValueKey('ceo-inbox-decide-item-${item.id}'),
      margin: const EdgeInsets.symmetric(horizontal: 14, vertical: 5),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: isDark ? AppColors.darkCard : AppColors.lightCard,
        borderRadius: BorderRadius.circular(AppRadius.md),
        border: Border.all(
          color: cs.outlineVariant.withValues(alpha: isDark ? 0.52 : 0.9),
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Text(
                  item.title.trim().isNotEmpty
                      ? item.title.trim()
                      : s.t('승인 요청 #${item.id}', 'Approval #${item.id}'),
                  style: const TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w800,
                    height: 1.2,
                  ),
                ),
              ),
              if (busy)
                const Padding(
                  padding: EdgeInsets.only(left: 8, top: 2),
                  child: SizedBox(
                    width: 16,
                    height: 16,
                    child: CircularProgressIndicator(strokeWidth: 2),
                  ),
                ),
            ],
          ),
          if (item.summary.trim().isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              item.summary.trim(),
              style: TextStyle(
                fontSize: 12.5,
                height: 1.35,
                color: cs.onSurface.withValues(alpha: 0.76),
              ),
            ),
          ],
          const SizedBox(height: 6),
          Text(
            [
              if (requester.isNotEmpty) '@$requester',
              if (item.sourceRoomLabel?.trim().isNotEmpty == true)
                item.sourceRoomLabel!.trim(),
              item.status,
            ].join(' · '),
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 11.5,
              color: cs.onSurface.withValues(alpha: 0.62),
            ),
          ),
          if (item.multiSelect ||
              item.allowOther ||
              item.fields.isNotEmpty ||
              item.requiresVaultAdmin) ...[
            const SizedBox(height: 10),
            if (expanded)
              ApprovalFormWidget(
                key: ValueKey('ceo-inbox-approval-form-${item.id}'),
                approval: item.toHumanApproval(),
                draft: widget.controller.draftForApproval(item.id),
                submitting: busy,
                strings: s,
                onDecide:
                    ({
                      required decision,
                      note,
                      selectedOption,
                      selectedOptions,
                      otherText,
                      answers,
                    }) => _decide(
                      item,
                      decision: decision,
                      note: note,
                      selectedOption: selectedOption,
                      selectedOptions: selectedOptions,
                      otherText: otherText,
                      answers: answers,
                    ),
                onRequestVaultUnlock: () async {
                  final token = await promptVaultAdminUnlock(
                    context,
                    widget.controller,
                  );
                  return token != null;
                },
                onRevise: () => unawaited(_promptRevise(item)),
              )
            else
              Wrap(
                spacing: 6,
                runSpacing: 4,
                children: [
                  FilledButton.tonalIcon(
                    key: ValueKey('ceo-inbox-open-${item.id}'),
                    style: FilledButton.styleFrom(
                      minimumSize: const Size(48, 40),
                      visualDensity: VisualDensity.compact,
                    ),
                    onPressed: busy
                        ? null
                        : () => setState(
                            () => _expandedInputIds.add(item.id),
                          ),
                    icon: const Icon(Icons.edit_note_rounded, size: 17),
                    label: Text(s.t('입력하기', 'Open')),
                  ),
                  TextButton.icon(
                    key: ValueKey('ceo-inbox-reject-${item.id}'),
                    style: TextButton.styleFrom(
                      minimumSize: const Size(48, 40),
                      visualDensity: VisualDensity.compact,
                    ),
                    onPressed: busy
                        ? null
                        : () => unawaited(_decide(item, decision: 'rejected')),
                    icon: const Icon(Icons.close_rounded, size: 17),
                    label: Text(s.t('거절', 'Reject')),
                  ),
                  TextButton.icon(
                    key: ValueKey('ceo-inbox-revise-${item.id}'),
                    style: TextButton.styleFrom(
                      minimumSize: const Size(48, 40),
                      visualDensity: VisualDensity.compact,
                    ),
                    onPressed: busy
                        ? null
                        : () => unawaited(_promptRevise(item)),
                    icon: const Icon(Icons.edit_note_rounded, size: 18),
                    label: Text(s.t('수정', 'Revise')),
                  ),
                ],
              ),
          ] else ...[
            if (item.options.isNotEmpty) ...[
              const SizedBox(height: 10),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  for (final opt in item.options)
                    ActionChip(
                      key: ValueKey('ceo-inbox-option-${item.id}-$opt'),
                      label: Text(opt),
                      onPressed: busy
                          ? null
                          : () => unawaited(
                              _decide(
                                item,
                                decision: 'approved',
                                selectedOption: opt,
                              ),
                            ),
                    ),
                ],
              ),
            ],
            const SizedBox(height: 10),
            Wrap(
              spacing: 6,
              runSpacing: 4,
              children: [
                // Plain single-select option cards approve through their inline
                // option buttons; hide the option-less blind approve button.
                // Vault-gated cards (secret fields / vault_lease) must be
                // unlocked and decided through their interactive form.
                if (item.options.isEmpty && !item.requiresVaultAdmin)
                  FilledButton.tonalIcon(
                    key: ValueKey('ceo-inbox-approve-${item.id}'),
                    style: FilledButton.styleFrom(
                      minimumSize: const Size(48, 40),
                      visualDensity: VisualDensity.compact,
                    ),
                    onPressed: busy
                        ? null
                        : () => unawaited(_decide(item, decision: 'approved')),
                    icon: const Icon(Icons.check_rounded, size: 17),
                    label: Text(s.t('승인', 'Approve')),
                  ),
                TextButton.icon(
                  key: ValueKey('ceo-inbox-reject-${item.id}'),
                  style: TextButton.styleFrom(
                    minimumSize: const Size(48, 40),
                    visualDensity: VisualDensity.compact,
                  ),
                  onPressed: busy
                      ? null
                      : () => unawaited(_decide(item, decision: 'rejected')),
                  icon: const Icon(Icons.close_rounded, size: 17),
                  label: Text(s.t('거절', 'Reject')),
                ),
                TextButton.icon(
                  key: ValueKey('ceo-inbox-revise-${item.id}'),
                  style: TextButton.styleFrom(
                    minimumSize: const Size(48, 40),
                    visualDensity: VisualDensity.compact,
                  ),
                  onPressed: busy ? null : () => unawaited(_promptRevise(item)),
                  icon: const Icon(Icons.edit_note_rounded, size: 18),
                  label: Text(s.t('수정', 'Revise')),
                ),
              ],
            ),
          ],
        ],
      ),
    );
  }

  String _unblockReasonLabel(AppStrings s, String reason) => switch (reason) {
    'review' => s.t('검토 필요', 'Review needed'),
    'overdue' => s.t('기한 초과', 'Overdue'),
    'wakeup_max_reached' => s.t('재확인 한도 도달', 'Wakeup limit reached'),
    _ => reason,
  };

  Widget _unblockCard(
    BuildContext context,
    AppStrings s,
    CeoInboxUnblockItem item,
  ) {
    final cs = Theme.of(context).colorScheme;
    final isSchedule = item.kind == 'schedule';
    final owner = item.ownerAlias.trim().isNotEmpty
        ? item.ownerAlias.trim()
        : item.ownerId.trim();
    return Card(
      key: ValueKey('ceo-inbox-unblock-card-${item.kind}-${item.id}'),
      margin: const EdgeInsets.symmetric(horizontal: 14, vertical: 5),
      child: ListTile(
        key: ValueKey('ceo-inbox-unblock-${item.kind}-${item.id}'),
        leading: Icon(
          isSchedule ? Icons.event_repeat_rounded : Icons.view_kanban_outlined,
        ),
        title: Text(
          '#${item.id} ${item.title}',
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(fontWeight: FontWeight.w700),
        ),
        subtitle: Text(
          [
            if (owner.isNotEmpty) '@$owner',
            _unblockReasonLabel(s, item.reason),
            if ((item.dueAt ?? '').trim().isNotEmpty)
              '${s.t('기한', 'Due')}: ${item.dueAt!.trim()}',
          ].join(' · '),
        ),
        trailing: Icon(
          Icons.chevron_right_rounded,
          color: cs.onSurface.withValues(alpha: 0.58),
        ),
        onTap: () => Navigator.of(context).pop(
          isSchedule
              ? const _OpenBoardIntentSheetAction(openScheduleMode: true)
              : _OpenBoardIntentSheetAction(taskId: item.id),
        ),
      ),
    );
  }

  Widget _respondCard(
    BuildContext context,
    AppStrings s,
    CeoInboxRespondItem item,
  ) {
    final cs = Theme.of(context).colorScheme;
    final roomId = item.roomId.trim();
    final peerId = item.peerId.trim();
    final targetRoom = roomId.isNotEmpty
        ? roomId
        : (peerId.isNotEmpty ? 'direct:$peerId' : '');
    final peer = item.peerAlias.trim().isNotEmpty
        ? item.peerAlias.trim()
        : peerId;
    return Card(
      key: ValueKey('ceo-inbox-respond-card-${item.key}'),
      margin: const EdgeInsets.symmetric(horizontal: 14, vertical: 5),
      child: ListTile(
        key: ValueKey('ceo-inbox-respond-${item.key}'),
        leading: const Icon(Icons.mark_chat_unread_outlined),
        title: Text(
          peer.isEmpty ? s.t('알 수 없는 발신자', 'Unknown sender') : '@$peer',
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(fontWeight: FontWeight.w700),
        ),
        subtitle: Text(
          [
            s.t('미답신 ${item.count}개', '${item.count} unanswered'),
            if (item.preview.trim().isNotEmpty) item.preview.trim(),
          ].join(' · '),
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
        ),
        trailing: Icon(
          Icons.chevron_right_rounded,
          color: cs.onSurface.withValues(alpha: 0.58),
        ),
        onTap: targetRoom.isEmpty
            ? null
            : () => Navigator.of(context).pop(
                _OpenInboxRoomSheetAction(
                  targetRoom,
                  jumpMessageId: item.oldestMessageId,
                ),
              ),
      ),
    );
  }

  Widget _activityCard(
    BuildContext context,
    AppStrings s,
    CeoInboxActivityItem item,
  ) {
    final cs = Theme.of(context).colorScheme;
    final actor = item.actorAlias.trim().isNotEmpty
        ? item.actorAlias.trim()
        : item.actorId.trim();
    return Card(
      key: ValueKey('ceo-inbox-activity-card-${item.key}'),
      margin: const EdgeInsets.symmetric(horizontal: 14, vertical: 5),
      child: ListTile(
        key: ValueKey('ceo-inbox-activity-${item.key}'),
        enabled: false,
        leading: Icon(
          item.kind == 'approval'
              ? Icons.verified_outlined
              : Icons.task_alt_rounded,
        ),
        title: Text(
          '#${item.id} ${item.title}',
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(fontWeight: FontWeight.w700),
        ),
        subtitle: Text(
          [
            if (actor.isNotEmpty) '@$actor',
            item.status,
            if (item.at.trim().isNotEmpty) item.at.trim(),
          ].join(' · '),
          style: TextStyle(color: cs.onSurface.withValues(alpha: 0.68)),
        ),
      ),
    );
  }

  Widget _buildLaneBody(
    BuildContext context,
    AppStrings s,
    CeoInboxSnapshot? snapshot,
  ) {
    if (snapshot == null) {
      if (widget.controller.inboxLoading) {
        return const Center(child: CircularProgressIndicator());
      }
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Text(
                s.t('인박스를 아직 불러오지 못했습니다.', 'The inbox has not loaded yet.'),
                textAlign: TextAlign.center,
                style: const TextStyle(fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 10),
              FilledButton.tonal(
                key: const Key('ceo-inbox-retry-btn'),
                onPressed: () => unawaited(_refreshInbox()),
                child: Text(s.t('다시 시도', 'Retry')),
              ),
            ],
          ),
        ),
      );
    }

    switch (_lane) {
      case 'decide':
        final c = widget.controller;
        final canonicalItems = c.canonicalCeoDecisions;
        final formalCount = snapshot.decide.length;
        final ceoCount = c.canonicalNonApprovalCeoDecisionCount;
        final opsCount = c.canonicalOpsIssuesCount;
        final legacyUnsupported = c.ceoDecisionsLegacyFallback;
        final showSummary =
            formalCount > 0 ||
            ceoCount > 0 ||
            opsCount > 0 ||
            legacyUnsupported;

        if (snapshot.decide.isEmpty && canonicalItems.isEmpty) {
          final emptyWidget = _laneEmpty(
            context,
            s,
            s.t('지금 결정할 일이 없습니다.', 'Nothing to decide.'),
            s.t(
              '새 승인 요청이나 대표 결정 안건이 도착하면 여기에 표시됩니다.',
              'New approvals or CEO decision items will appear here.',
            ),
          );
          if (!showSummary) return emptyWidget;
          return Column(
            children: [
              _decisionSummaryStrip(
                context,
                s,
                formalCount: formalCount,
                ceoCount: ceoCount,
                opsCount: opsCount,
                legacyUnsupported: legacyUnsupported,
              ),
              Expanded(child: emptyWidget),
            ],
          );
        }
        return ListView(
          padding: const EdgeInsets.only(bottom: 16),
          children: [
            if (showSummary)
              _decisionSummaryStrip(
                context,
                s,
                formalCount: formalCount,
                ceoCount: ceoCount,
                opsCount: opsCount,
                legacyUnsupported: legacyUnsupported,
              ),
            for (final item in snapshot.decide) _decisionCard(context, s, item),
            for (final item in canonicalItems)
              _canonicalDecisionCard(context, s, item),
          ],
        );
      case 'unblock':
        if (snapshot.unblock.isEmpty) {
          return _laneEmpty(
            context,
            s,
            s.t('막힌 항목이 없습니다.', 'Nothing is blocked.'),
            s.t(
              '검토·기한 초과·일정 정체 항목이 생기면 여기에 표시됩니다.',
              'Review, overdue, and stalled schedule items will appear here.',
            ),
          );
        }
        return ListView(
          padding: const EdgeInsets.only(bottom: 16),
          children: [
            for (final item in snapshot.unblock) _unblockCard(context, s, item),
          ],
        );
      case 'respond':
        if (snapshot.respond.isEmpty) {
          return _laneEmpty(
            context,
            s,
            s.t('회신할 메시지가 없습니다.', 'No messages need a reply.'),
            s.t(
              '봇의 미답신 메시지가 생기면 여기에 표시됩니다.',
              'Unanswered bot messages will appear here.',
            ),
          );
        }
        return ListView(
          padding: const EdgeInsets.only(bottom: 16),
          children: [
            for (final item in snapshot.respond) _respondCard(context, s, item),
          ],
        );
      case 'activity':
        if (snapshot.activity.isEmpty) {
          return _laneEmpty(
            context,
            s,
            s.t('최근 활동이 없습니다.', 'No recent activity.'),
            s.t(
              '처리된 승인과 완료된 업무가 여기에 표시됩니다.',
              'Resolved approvals and completed tasks will appear here.',
            ),
          );
        }
        return ListView(
          padding: const EdgeInsets.only(bottom: 16),
          children: [
            for (final item in snapshot.activity)
              _activityCard(context, s, item),
          ],
        );
    }
    return const SizedBox.shrink();
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.controller;
    final s = AppStrings.of(context, c);
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final maxHeight = MediaQuery.sizeOf(context).height * 0.86;
    final lanes = <(String, String)>[
      ('decide', s.t('결정', 'Decide')),
      ('unblock', s.t('막힘', 'Unblock')),
      ('respond', s.t('회신', 'Respond')),
      ('activity', s.t('활동', 'Activity')),
    ];

    return AnimatedBuilder(
      animation: c,
      builder: (context, _) {
        final snapshot = c.inbox;
        final counts =
            snapshot?.counts ??
            const CeoInboxCounts(
              decide: 0,
              unblock: 0,
              respond: 0,
              activity: 0,
              totalAction: 0,
            );
        return SizedBox(
          key: const Key('ceo-inbox-sheet'),
          height: maxHeight,
          child: Column(
            children: [
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 10, 6, 2),
                child: KubaiSheetHeader(
                  title: s.t('인박스', 'Inbox'),
                  subtitle: snapshot == null
                      ? s.t(
                          '결정이 필요한 일부터 먼저 정리합니다.',
                          'Decision-needed work first.',
                        )
                      : snapshot.isFallback
                      ? s.t(
                          '이 허브는 인박스 API가 없어 로컬 요약을 표시합니다.',
                          'This hub lacks the inbox API; showing a local summary.',
                        )
                      : s.t(
                          '결정이 필요한 일부터 먼저 정리합니다.',
                          'Decision-needed work first.',
                        ),
                  icon: KubaiIconName.shield,
                  accentColor: isDark
                      ? AppColors.teal
                      : AppColors.chatUnreadLight,
                  closeButtonKey: const Key('ceo-inbox-close-btn'),
                  closeTooltip: s.t('닫기', 'Close'),
                  onClose: () => Navigator.of(context).pop(),
                ),
              ),
              SizedBox(
                height: 54,
                child: ListView(
                  scrollDirection: Axis.horizontal,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 14,
                    vertical: 5,
                  ),
                  children: [
                    for (final lane in lanes)
                      Padding(
                        padding: const EdgeInsets.only(right: 6),
                        child: ChoiceChip(
                          key: ValueKey('ceo-inbox-tab-${lane.$1}'),
                          selected: _lane == lane.$1,
                          showCheckmark: false,
                          materialTapTargetSize:
                              MaterialTapTargetSize.shrinkWrap,
                          visualDensity: VisualDensity.compact,
                          onSelected: (_) => setState(() => _lane = lane.$1),
                          label: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(lane.$2),
                              const SizedBox(width: 5),
                              Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 5,
                                  vertical: 1,
                                ),
                                decoration: BoxDecoration(
                                  color:
                                      (_lane == lane.$1
                                              ? cs.primary
                                              : cs.onSurface)
                                          .withValues(alpha: 0.12),
                                  borderRadius: BorderRadius.circular(999),
                                ),
                                child: Text(
                                  '${_countForLane(counts, lane.$1)}',
                                  key: ValueKey('ceo-inbox-count-${lane.$1}'),
                                  style: TextStyle(
                                    fontSize: 10.5,
                                    fontWeight: FontWeight.w800,
                                    fontFeatures: const [
                                      FontFeature.tabularFigures(),
                                    ],
                                    color: _lane == lane.$1
                                        ? cs.primary
                                        : cs.onSurface.withValues(alpha: 0.72),
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                  ],
                ),
              ),
              const Divider(height: 1),
              Expanded(child: _buildLaneBody(context, s, snapshot)),
            ],
          ),
        );
      },
    );
  }
}

class _CeoInboxReviseDialog extends StatefulWidget {
  const _CeoInboxReviseDialog({required this.controller});

  final HubController controller;

  @override
  State<_CeoInboxReviseDialog> createState() => _CeoInboxReviseDialogState();
}

class _CeoInboxReviseDialogState extends State<_CeoInboxReviseDialog> {
  final TextEditingController _noteCtrl = TextEditingController();

  @override
  void dispose() {
    _noteCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final blank = _noteCtrl.text.trim().isEmpty;
    return AlertDialog(
      title: Text(s.t('수정 요청', 'Request Revision')),
      content: TextField(
        key: const Key('ceo-inbox-revise-note'),
        controller: _noteCtrl,
        autofocus: true,
        minLines: 2,
        maxLines: 4,
        onChanged: (_) => setState(() {}),
        decoration: InputDecoration(
          labelText: s.t('수정 메모', 'Revision note'),
          hintText: s.t(
            '어떻게 수정해야 하는지 입력해 주세요.',
            'Describe what should be revised.',
          ),
        ),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(),
          child: Text(s.t('취소', 'Cancel')),
        ),
        FilledButton(
          key: const Key('ceo-inbox-revise-submit'),
          onPressed: blank
              ? null
              : () => Navigator.of(context).pop(_noteCtrl.text),
          child: Text(s.t('수정 요청', 'Request Revision')),
        ),
      ],
    );
  }
}

class _CeoDecisionDetailSheet extends StatefulWidget {
  const _CeoDecisionDetailSheet({
    required this.controller,
    required this.item,
  });

  final HubController controller;
  final CeoDecisionItem item;

  @override
  State<_CeoDecisionDetailSheet> createState() =>
      _CeoDecisionDetailSheetState();
}

class _CeoDecisionDetailSheetState extends State<_CeoDecisionDetailSheet> {
  final TextEditingController _noteCtrl = TextEditingController();
  CeoDecisionDetail? _detail;
  bool _loading = true;
  bool _acting = false;
  String? _loadError;
  String? _selectedOption;

  @override
  void initState() {
    super.initState();
    unawaited(_loadDetail());
  }

  @override
  void dispose() {
    _noteCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadDetail() async {
    setState(() {
      _loading = true;
      _loadError = null;
    });
    try {
      final detail = await widget.controller.loadCeoDecisionDetail(
        widget.item.id,
      );
      if (!mounted) return;
      setState(() {
        _detail = detail;
        _loading = false;
        if (_selectedOption == null &&
            detail.recommend.trim().isNotEmpty &&
            detail.options.contains(detail.recommend.trim())) {
          _selectedOption = detail.recommend.trim();
        }
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _loading = false;
        _loadError = e is HubApiException ? e.message : e.toString();
      });
    }
  }

  Future<void> _runAction(
    String action, {
    int? deferHours,
  }) async {
    final detail = _detail;
    if (detail == null || _acting) return;
    final s = AppStrings.of(context, widget.controller);
    setState(() => _acting = true);
    try {
      await widget.controller.actOnCeoDecision(
        detail.id,
        action: action,
        expectedState: detail.expectedState,
        expectedRevision: detail.expectedRevision,
        selectedOption: action == 'answer' ? _selectedOption : null,
        note: _noteCtrl.text.trim().isEmpty ? null : _noteCtrl.text.trim(),
        deferHours: deferHours,
      );
      if (!mounted) return;
      final successMsg = switch (action) {
        'answer' => s.t('결정을 확정했습니다.', 'Decision confirmed.'),
        'resolve_case' => s.t('조직 안건을 정리했습니다.', 'Organization case resolved.'),
        'resolve_incident' => s.t('운영 장애를 해소했습니다.', 'Incident resolved.'),
        'defer' => s.t('24시간 보류했습니다.', 'Deferred for 24 hours.'),
        'cancel' => s.t('안건을 취소했습니다.', 'Decision cancelled.'),
        're_brief' => s.t('대화방에 재브리핑을 요청했습니다.', 'Re-brief requested in room.'),
        _ => s.t('처리를 완료했습니다.', 'Action completed.'),
      };
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(content: Text(successMsg)));
      if (action == 're_brief') {
        setState(() => _acting = false);
        await _loadDetail();
        return;
      }
      Navigator.of(context).pop();
    } catch (e) {
      if (!mounted) return;
      setState(() => _acting = false);
      final msg = e is HubApiException
          ? e.message
          : s.t('처리에 실패했습니다. 다시 시도해 주세요.', 'Action failed. Please try again.');
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(SnackBar(content: Text(msg)));
    }
  }

  Widget _sectionLabel(BuildContext context, String label) {
    final cs = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.only(bottom: 4),
      child: Text(
        label,
        style: TextStyle(
          fontSize: 11.5,
          fontWeight: FontWeight.w800,
          color: cs.onSurface.withValues(alpha: 0.68),
        ),
      ),
    );
  }

  Widget _buildDetailContent(
    BuildContext context,
    AppStrings s,
    CeoDecisionDetail detail,
  ) {
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    final actions = detail.availableActions;

    final String? primaryAction = actions.contains('answer')
        ? 'answer'
        : actions.contains('resolve_case')
        ? 'resolve_case'
        : actions.contains('resolve_incident')
        ? 'resolve_incident'
        : null;
    final String primaryLabel = switch (primaryAction) {
      'answer' => s.t('결정 확정', 'Confirm'),
      'resolve_case' => s.t('안건 정리', 'Resolve'),
      'resolve_incident' => s.t('장애 해소', 'Resolve'),
      _ => s.t('확정', 'Confirm'),
    };
    final canSubmitPrimary =
        !_acting &&
        detail.canDecide &&
        (primaryAction != 'answer' ||
            (_selectedOption != null && _selectedOption!.trim().isNotEmpty) ||
            _noteCtrl.text.trim().isNotEmpty);

    final metaParts = <String>[
      if (detail.requesterAlias.trim().isNotEmpty)
        '@${detail.requesterAlias.trim()}',
      if ((detail.dueAt ?? '').trim().isNotEmpty)
        '${s.t('기한', 'Due')}: ${detail.dueAt!.trim()}',
      detail.status,
    ];

    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 20),
      children: [
        if (metaParts.isNotEmpty) ...[
          Text(
            metaParts.join(' · '),
            style: TextStyle(
              fontSize: 12,
              color: cs.onSurface.withValues(alpha: 0.68),
            ),
          ),
          const SizedBox(height: 10),
        ],
        if ((detail.alreadyResolvedHint ?? '').trim().isNotEmpty) ...[
          Container(
            padding: const EdgeInsets.all(10),
            margin: const EdgeInsets.only(bottom: 10),
            decoration: BoxDecoration(
              color: amberFg.withValues(alpha: isDark ? 0.14 : 0.1),
              borderRadius: BorderRadius.circular(AppRadius.sm),
              border: Border.all(color: amberFg.withValues(alpha: 0.36)),
            ),
            child: Text(
              detail.alreadyResolvedHint!.trim(),
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
                color: amberFg,
              ),
            ),
          ),
        ],
        if (detail.situation.trim().isNotEmpty) ...[
          _sectionLabel(context, s.t('상황', 'Situation')),
          Text(
            detail.situation.trim(),
            style: const TextStyle(fontSize: 13.5, height: 1.45),
          ),
          const SizedBox(height: 12),
        ],
        if (detail.question.trim().isNotEmpty &&
            detail.question.trim() != detail.title.trim()) ...[
          _sectionLabel(context, s.t('질문', 'Question')),
          Text(
            detail.question.trim(),
            style: const TextStyle(
              fontSize: 13.5,
              fontWeight: FontWeight.w600,
              height: 1.45,
            ),
          ),
          const SizedBox(height: 12),
        ],
        if (detail.raised.trim().isNotEmpty &&
            detail.raised.trim() != detail.situation.trim()) ...[
          _sectionLabel(context, s.t('제기 배경', 'Context')),
          Text(
            detail.raised.trim(),
            style: TextStyle(
              fontSize: 13,
              height: 1.4,
              color: cs.onSurface.withValues(alpha: 0.82),
            ),
          ),
          const SizedBox(height: 12),
        ],
        if (detail.recommend.trim().isNotEmpty ||
            detail.reason.trim().isNotEmpty) ...[
          Container(
            key: const Key('ceo-decision-detail-recommendation'),
            padding: const EdgeInsets.all(12),
            margin: const EdgeInsets.only(bottom: 12),
            decoration: BoxDecoration(
              color: isDark ? AppColors.primaryBg : const Color(0xFFE0F5F1),
              borderRadius: BorderRadius.circular(AppRadius.md),
              border: Border.all(
                color: accent.withValues(alpha: isDark ? 0.36 : 0.28),
              ),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (detail.recommend.trim().isNotEmpty)
                  Text(
                    s.t(
                      '추천안: ${detail.recommend.trim()}',
                      'Recommended: ${detail.recommend.trim()}',
                    ),
                    style: TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w800,
                      color: accent,
                    ),
                  ),
                if (detail.reason.trim().isNotEmpty) ...[
                  if (detail.recommend.trim().isNotEmpty)
                    const SizedBox(height: 4),
                  Text(
                    detail.reason.trim(),
                    style: const TextStyle(fontSize: 12.5, height: 1.4),
                  ),
                ],
              ],
            ),
          ),
        ],
        if ((detail.reBriefStatus ?? '').trim().isNotEmpty &&
            detail.reBriefStatus != 'none') ...[
          Container(
            key: const Key('ceo-decision-detail-rebrief'),
            padding: const EdgeInsets.all(10),
            margin: const EdgeInsets.only(bottom: 12),
            decoration: BoxDecoration(
              color: cs.surfaceContainerHighest.withValues(alpha: 0.45),
              borderRadius: BorderRadius.circular(AppRadius.sm),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  detail.reBriefStatus == 'replied'
                      ? s.t('최신 재브리핑 회신', 'Latest re-brief reply')
                      : s.t('대화방 재브리핑 대기 중', 'Waiting for re-brief reply'),
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                if ((detail.reBriefReplyPreview ?? '').trim().isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(
                    detail.reBriefReplyPreview!.trim(),
                    style: const TextStyle(fontSize: 12.5, height: 1.4),
                  ),
                ],
              ],
            ),
          ),
        ],
        Container(
          key: const Key('ceo-decision-detail-anchor'),
          margin: const EdgeInsets.only(bottom: 14),
          child: detail.sourceAnchor.hasRoom
              ? OutlinedButton.icon(
                  key: const Key('ceo-decision-detail-open-room'),
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    foregroundColor: accent,
                    side: BorderSide(color: accent.withValues(alpha: 0.5)),
                  ),
                  onPressed: () => Navigator.of(context).pop(
                    _OpenRoomSheetAction(
                      detail.sourceAnchor.roomId!,
                      jumpMessageId: detail.sourceAnchor.messageId,
                    ),
                  ),
                  icon: const Icon(Icons.forum_outlined, size: 18),
                  label: Text(
                    (detail.sourceAnchor.roomLabel ?? '').trim().isNotEmpty
                        ? s.t(
                            '원본 대화방 열기 · ${detail.sourceAnchor.roomLabel!.trim()}',
                            'Open source room · ${detail.sourceAnchor.roomLabel!.trim()}',
                          )
                        : s.t('원본 대화방 열기', 'Open source room'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                )
              : Container(
                  key: const Key('ceo-decision-detail-no-anchor'),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 10,
                  ),
                  decoration: BoxDecoration(
                    color: cs.surfaceContainerHighest.withValues(alpha: 0.4),
                    borderRadius: BorderRadius.circular(AppRadius.sm),
                  ),
                  child: Row(
                    children: [
                      Icon(
                        Icons.link_off_rounded,
                        size: 18,
                        color: cs.onSurface.withValues(alpha: 0.62),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          s.t(
                            '연결된 원본 대화방 없음',
                            'No linked source room',
                          ),
                          style: TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w600,
                            color: cs.onSurface.withValues(alpha: 0.72),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
        ),
        if (detail.options.isNotEmpty) ...[
          _sectionLabel(context, s.t('선택지', 'Options')),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              for (var i = 0; i < detail.options.length; i++)
                ChoiceChip(
                  key: ValueKey('ceo-decision-option-$i'),
                  label: Text(detail.options[i]),
                  selected: _selectedOption == detail.options[i],
                  onSelected: _acting
                      ? null
                      : (selected) => setState(() {
                          _selectedOption =
                              selected ? detail.options[i] : null;
                        }),
                ),
            ],
          ),
          const SizedBox(height: 12),
        ],
        if ((detail.readOnlyReason ?? '').trim().isNotEmpty) ...[
          Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: Text(
              detail.readOnlyReason!.trim(),
              style: TextStyle(
                fontSize: 12.5,
                color: cs.onSurface.withValues(alpha: 0.74),
              ),
            ),
          ),
        ],
        TextField(
          key: const Key('ceo-decision-detail-note'),
          controller: _noteCtrl,
          enabled: !_acting,
          minLines: 1,
          maxLines: 3,
          onChanged: (_) => setState(() {}),
          decoration: InputDecoration(
            labelText: s.t('메모 또는 결정 사유 (선택)', 'Note or reason (optional)'),
            border: const OutlineInputBorder(),
          ),
        ),
        const SizedBox(height: 14),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            if (primaryAction != null)
              FilledButton.icon(
                key: const Key('ceo-decision-act-primary'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  backgroundColor: accent,
                  foregroundColor: isDark ? AppColors.darkBg : Colors.white,
                ),
                onPressed: canSubmitPrimary
                    ? () => unawaited(_runAction(primaryAction))
                    : null,
                icon: const Icon(Icons.check_rounded, size: 18),
                label: Text(primaryLabel),
              ),
            if (actions.contains('defer'))
              FilledButton.tonalIcon(
                key: const Key('ceo-decision-act-defer'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 48),
                ),
                onPressed: _acting
                    ? null
                    : () => unawaited(_runAction('defer', deferHours: 24)),
                icon: const Icon(Icons.schedule_rounded, size: 18),
                label: Text(s.t('보류', 'Defer')),
              ),
            if (actions.contains('cancel'))
              OutlinedButton.icon(
                key: const Key('ceo-decision-act-cancel'),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size(48, 48),
                ),
                onPressed: _acting
                    ? null
                    : () => unawaited(_runAction('cancel')),
                icon: const Icon(Icons.close_rounded, size: 18),
                label: Text(s.t('취소', 'Cancel')),
              ),
            if (actions.contains('re_brief'))
              TextButton.icon(
                key: const Key('ceo-decision-act-rebrief'),
                style: TextButton.styleFrom(
                  minimumSize: const Size(48, 48),
                ),
                onPressed: _acting
                    ? null
                    : () => unawaited(_runAction('re_brief')),
                icon: const Icon(Icons.refresh_rounded, size: 18),
                label: Text(
                  s.t('대화방에서 다시 브리핑', 'Re-brief in room'),
                ),
              ),
          ],
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final c = widget.controller;
    final s = AppStrings.of(context, c);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final maxHeight = MediaQuery.sizeOf(context).height * 0.86;
    final detail = _detail;
    final headerTitle = (detail?.title.trim().isNotEmpty == true)
        ? detail!.title.trim()
        : (widget.item.title.trim().isNotEmpty
              ? widget.item.title.trim()
              : widget.item.id);

    return SizedBox(
      key: const Key('ceo-decision-detail-sheet'),
      height: maxHeight,
      child: Column(
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 10, 6, 2),
            child: KubaiSheetHeader(
              title: headerTitle,
              subtitle: detail?.id ?? widget.item.id,
              icon: KubaiIconName.shield,
              accentColor: isDark ? AppColors.teal : AppColors.chatUnreadLight,
              closeButtonKey: const Key('ceo-decision-detail-close'),
              closeTooltip: s.t('닫기', 'Close'),
              onClose: () => Navigator.of(context).pop(),
            ),
          ),
          const Divider(height: 1),
          Expanded(
            child: _loading
                ? const Center(child: CircularProgressIndicator())
                : _loadError != null || detail == null
                ? Center(
                    child: Padding(
                      padding: const EdgeInsets.all(24),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Text(
                            _loadError ??
                                s.t(
                                  '상세 정보를 불러오지 못했습니다.',
                                  'Could not load decision details.',
                                ),
                            textAlign: TextAlign.center,
                          ),
                          const SizedBox(height: 12),
                          FilledButton.tonal(
                            style: FilledButton.styleFrom(
                              minimumSize: const Size(48, 48),
                            ),
                            onPressed: () => unawaited(_loadDetail()),
                            child: Text(s.t('다시 시도', 'Retry')),
                          ),
                        ],
                      ),
                    ),
                  )
                : _buildDetailContent(context, s, detail),
          ),
        ],
      ),
    );
  }
}
