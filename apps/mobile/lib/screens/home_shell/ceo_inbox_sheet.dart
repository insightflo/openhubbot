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
    'decide' => counts.decide,
    'unblock' => counts.unblock,
    'respond' => counts.respond,
    'activity' => counts.activity,
    _ => 0,
  };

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
        if (snapshot.decide.isEmpty) {
          return _laneEmpty(
            context,
            s,
            s.t('결정할 항목이 없습니다.', 'Nothing to decide.'),
            s.t(
              '새 승인 요청이 도착하면 여기에 표시됩니다.',
              'New approval requests will appear here.',
            ),
          );
        }
        return ListView(
          padding: const EdgeInsets.only(bottom: 16),
          children: [
            for (final item in snapshot.decide) _decisionCard(context, s, item),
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
