part of '../chats_tab.dart';

/// Consolidated management sheet for completed task rooms.
///
/// Progressive disclosure keeps `완료 자동숨김`, bulk hiding and the hidden-room
/// list out of the permanent Chats chrome. The sheet listens to the controller
/// so toggling / hiding / restoring updates it live without closing it.
class _CompletedTaskRoomsSheet extends StatefulWidget {
  const _CompletedTaskRoomsSheet({
    required this.controller,
    required this.onHideAll,
    required this.onRestoreAll,
    required this.onToggleHidden,
    required this.onOpenRoom,
    required this.labelForRoom,
    required this.onListRefresh,
  });

  final HubController controller;
  final Future<void> Function() onHideAll;
  final Future<void> Function() onRestoreAll;
  final Future<void> Function(String roomId) onToggleHidden;
  final void Function(String roomId) onOpenRoom;
  final String Function(String roomId) labelForRoom;
  final VoidCallback onListRefresh;

  @override
  State<_CompletedTaskRoomsSheet> createState() =>
      _CompletedTaskRoomsSheetState();
}

class _CompletedTaskRoomsSheetState extends State<_CompletedTaskRoomsSheet> {
  bool _hiddenExpanded = false;

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final emeraldFg = isDark ? AppColors.emerald : AppColors.emeraldLightText;

    return AnimatedBuilder(
      animation: widget.controller,
      builder: (context, _) {
        final controller = widget.controller;
        final completedRoomIds = <String>{
          for (final id in controller.allRoomIds)
            if (controller.isCompletedTaskRoom(id)) id,
          for (final id in controller.hiddenTaskRoomIds)
            if (controller.isCompletedTaskRoom(id)) id,
        };
        final hiddenRooms =
            completedRoomIds.where(controller.isTaskRoomHidden).toList()
              ..sort();
        final visibleCount = completedRoomIds.length - hiddenRooms.length;
        final auto = controller.autoHideCompletedTaskRooms;

        return Padding(
          padding: const EdgeInsets.fromLTRB(14, 10, 14, 14),
          child: Column(
            key: const ValueKey('chats-completed-task-controls'),
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              KubaiSheetHeader(
                title: s.t('완료된 업무방 정리', 'Completed task rooms'),
                icon: KubaiIconName.check,
                accentColor: accent,
                closeTooltip: s.t('닫기', 'Close'),
                onClose: () => Navigator.of(context).pop(),
              ),
              const SizedBox(height: 8),
              KubaiMenuCard(
                children: [
                  KubaiMenuRow(
                    key: const ValueKey('chats-auto-hide-completed-btn'),
                    icon: KubaiIconName.eye,
                    accentColor: accent,
                    selected: auto,
                    semanticLabel: s.t('완료 자동숨김', 'Auto-hide done rooms'),
                    label: s.t('완료 자동숨김', 'Auto-hide done rooms'),
                    subtitle: s.t(
                      '사용자가 완료 확인한 방만 자동으로 숨깁니다',
                      'Only auto-hide rooms you confirmed done',
                    ),
                    trailing: Switch(
                      value: auto,
                      onChanged: (value) => unawaited(
                        controller
                            .setAutoHideCompletedTaskRooms(value)
                            .then((_) => widget.onListRefresh()),
                      ),
                    ),
                    onTap: () => unawaited(
                      controller
                          .setAutoHideCompletedTaskRooms(!auto)
                          .then((_) => widget.onListRefresh()),
                    ),
                  ),
                  // Nothing left to hide: the bulk-hide row disappears instead
                  // of showing a dead `완료 숨기기 (0)` action.
                  if (visibleCount > 0)
                    KubaiMenuRow(
                      key: const ValueKey('chats-bulk-hide-completed-btn'),
                      leading: _SheetMenuIcon(
                        icon: Icons.visibility_off_outlined,
                        color: accent,
                      ),
                      accentColor: accent,
                      semanticLabel: s.t(
                        '지금 $visibleCount개 일괄 숨기기',
                        'Hide $visibleCount done now',
                      ),
                      label: s.t(
                        '지금 $visibleCount개 일괄 숨기기',
                        'Hide $visibleCount done now',
                      ),
                      subtitle: s.t(
                        '완료된 업무방을 목록에서 숨깁니다',
                        'Hide completed task rooms from the list',
                      ),
                      onTap: () => unawaited(widget.onHideAll()),
                    ),
                  if (hiddenRooms.isNotEmpty)
                    KubaiMenuRow(
                      key: const ValueKey('chats-hidden-completed-toggle'),
                      icon: KubaiIconName.list,
                      accentColor: accent,
                      semanticLabel: s.t(
                        '숨긴 완료방 (${hiddenRooms.length})',
                        'Hidden completed (${hiddenRooms.length})',
                      ),
                      label: s.t(
                        '숨긴 완료방 (${hiddenRooms.length})',
                        'Hidden completed (${hiddenRooms.length})',
                      ),
                      trailing: Icon(
                        _hiddenExpanded
                            ? Icons.keyboard_arrow_up_rounded
                            : Icons.keyboard_arrow_down_rounded,
                        size: 20,
                        color: cs.onSurface.withValues(alpha: 0.7),
                      ),
                      onTap: () =>
                          setState(() => _hiddenExpanded = !_hiddenExpanded),
                    ),
                ],
              ),
              if (hiddenRooms.isNotEmpty && _hiddenExpanded)
                Container(
                  key: const ValueKey('chats-hidden-completed-panel'),
                  margin: const EdgeInsets.only(top: 8),
                  padding: const EdgeInsets.fromLTRB(10, 6, 10, 6),
                  decoration: BoxDecoration(
                    color: isDark
                        ? Colors.white.withValues(alpha: 0.04)
                        : const Color(0xFFF8FAFC),
                    // Concentric: outer = inner (AppRadius.md actions) + padding + border.
                    borderRadius: BorderRadius.circular(
                      AppRadius.concentric(AppRadius.md, padding: 10),
                    ),
                    border: Border.all(
                      color: isDark
                          ? AppColors.darkBorder
                          : AppColors.lightBorder,
                    ),
                  ),
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxHeight: 220),
                    child: SingleChildScrollView(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Align(
                            alignment: Alignment.centerLeft,
                            child: TextButton.icon(
                              key: const ValueKey(
                                'chats-restore-all-completed-btn',
                              ),
                              style: TextButton.styleFrom(
                                minimumSize: const Size(44, 44),
                                visualDensity: VisualDensity.compact,
                                tapTargetSize: MaterialTapTargetSize.padded,
                                foregroundColor: accent,
                                textStyle: const TextStyle(
                                  fontSize: 12.5,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                              onPressed: () => unawaited(widget.onRestoreAll()),
                              icon: const Icon(
                                Icons.visibility_outlined,
                                size: 16,
                              ),
                              label: Text(s.t('모두 다시 보이기', 'Show all again')),
                            ),
                          ),
                          for (final roomId in hiddenRooms)
                            Padding(
                              padding: const EdgeInsets.symmetric(vertical: 2),
                              child: Row(
                                children: [
                                  Icon(
                                    Icons.assignment_outlined,
                                    size: 15,
                                    color: emeraldFg,
                                  ),
                                  const SizedBox(width: 7),
                                  Expanded(
                                    child: Semantics(
                                      button: true,
                                      label: s.t(
                                        '${widget.labelForRoom(roomId)} 대화방 열기',
                                        'Open ${widget.labelForRoom(roomId)}',
                                      ),
                                      child: Material(
                                        type: MaterialType.transparency,
                                        child: InkWell(
                                          key: ValueKey(
                                            'hidden-task-room-open-$roomId',
                                          ),
                                          borderRadius: BorderRadius.circular(
                                            AppRadius.sm,
                                          ),
                                          onTap: () =>
                                              widget.onOpenRoom(roomId),
                                          child: ConstrainedBox(
                                            constraints:
                                                const BoxConstraints(
                                                  minHeight: 48,
                                                ),
                                            child: Padding(
                                              padding:
                                                  const EdgeInsets.symmetric(
                                                horizontal: 6,
                                                vertical: 8,
                                              ),
                                              child: Row(
                                                children: [
                                                  Expanded(
                                                    child: Text(
                                                      widget.labelForRoom(
                                                        roomId,
                                                      ),
                                                      maxLines: 1,
                                                      overflow:
                                                          TextOverflow
                                                              .ellipsis,
                                                      style: const TextStyle(
                                                        fontSize: 12.5,
                                                        fontWeight:
                                                            FontWeight.w600,
                                                      ),
                                                    ),
                                                  ),
                                                  const SizedBox(width: 4),
                                                  Icon(
                                                    Icons
                                                        .chevron_right_rounded,
                                                    size: 17,
                                                    color: cs.onSurface
                                                        .withValues(
                                                          alpha: 0.45,
                                                        ),
                                                  ),
                                                ],
                                              ),
                                            ),
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                  TextButton(
                                    key: ValueKey('restore-task-room-$roomId'),
                                    style: TextButton.styleFrom(
                                      minimumSize: const Size(44, 40),
                                      visualDensity: VisualDensity.compact,
                                      tapTargetSize:
                                          MaterialTapTargetSize.padded,
                                      textStyle: const TextStyle(
                                        fontSize: 12,
                                        fontWeight: FontWeight.w700,
                                      ),
                                    ),
                                    onPressed: () => unawaited(
                                      widget.onToggleHidden(roomId),
                                    ),
                                    child: Text(s.t('복원', 'Restore')),
                                  ),
                                ],
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                ),
            ],
          ),
        );
      },
    );
  }
}

/// Icon chip matching [KubaiMenuRow]'s built-in 32x32 icon container so raw
/// Material icons (e.g. the non-destructive visibility-off batch hide) can
/// lead a menu row with identical visuals.
class _SheetMenuIcon extends StatelessWidget {
  const _SheetMenuIcon({required this.icon, required this.color});

  final IconData icon;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 32,
      height: 32,
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.11),
        borderRadius: BorderRadius.circular(AppRadius.sm),
      ),
      child: Center(child: Icon(icon, size: 18, color: color)),
    );
  }
}

class _ApprovalBatchTriageSheet extends StatefulWidget {
  const _ApprovalBatchTriageSheet({required this.controller});

  final HubController controller;

  @override
  State<_ApprovalBatchTriageSheet> createState() =>
      _ApprovalBatchTriageSheetState();
}

class _ApprovalBatchTriageSheetState extends State<_ApprovalBatchTriageSheet> {
  final Map<int, TextEditingController> _noteControllers =
      <int, TextEditingController>{};
  final Set<int> _busyIds = <int>{};
  final Set<int> _expandedInputIds = <int>{};
  final Map<int, String> _errors = <int, String>{};

  TextEditingController _noteCtrlFor(int approvalId) =>
      _noteControllers.putIfAbsent(approvalId, TextEditingController.new);

  @override
  void dispose() {
    for (final ctrl in _noteControllers.values) {
      ctrl.dispose();
    }
    super.dispose();
  }

  Future<void> _decide(
    HumanApproval approval,
    String decision,
    AppStrings s, {
    String? selectedOption,
    List<String>? selectedOptions,
    String? otherText,
    Map<String, dynamic>? answers,
  }) async {
    if (_busyIds.contains(approval.id)) return;
    if (approval.requiresVaultAdmin &&
        !widget.controller.isVaultUnlocked) {
      final token = await promptVaultAdminUnlock(
        context,
        widget.controller,
      );
      if (token == null || !mounted) return;
    }
    final note = _noteCtrlFor(approval.id).text.trim();
    if (decision == 'revised' && note.isEmpty) {
      setState(() {
        _errors[approval.id] = s.t(
          '수정 지시에는 메모를 입력해야 합니다.',
          'A note is required when requesting revisions.',
        );
      });
      return;
    }
    setState(() {
      _busyIds.add(approval.id);
      _errors.remove(approval.id);
    });
    try {
      await widget.controller.decideApproval(
        approval.id,
        decision: decision,
        note: note.isEmpty ? null : note,
        selectedOption: selectedOption,
        selectedOptions: selectedOptions,
        otherText: otherText,
        answers: answers,
        vaultAdminToken: widget.controller.vaultAdminToken,
        secretCapable: approval.hasSecretFields,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(switch (decision) {
              'approved' => s.t(
                '#${approval.id} 승인 완료',
                'Approved #${approval.id}.',
              ),
              'rejected' => s.t(
                '#${approval.id} 거절 완료',
                'Rejected #${approval.id}.',
              ),
              _ => s.t(
                '#${approval.id} 수정 지시 전송됨',
                'Requested revision for #${approval.id}.',
              ),
            }),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      setState(() => _errors[approval.id] = '$e');
    } finally {
      if (mounted) setState(() => _busyIds.remove(approval.id));
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final mutedColor = cs.onSurface.withValues(alpha: isDark ? 0.76 : 0.72);
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    final roseFg = isDark ? AppColors.rose : AppColors.roseLightText;
    final approveBg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final approveFg = isDark ? AppColors.darkBg : Colors.white;

    return AnimatedBuilder(
      animation: widget.controller,
      builder: (context, _) {
        final pending = widget.controller.pendingApprovals;
        return DraggableScrollableSheet(
          expand: false,
          initialChildSize: 0.82,
          minChildSize: 0.45,
          maxChildSize: 0.95,
          builder: (context, scrollController) => AppSheetSafeArea(
            child: ListView(
              key: const ValueKey('approval-batch-triage-sheet'),
              controller: scrollController,
              padding: const EdgeInsets.fromLTRB(18, 12, 18, 24),
              children: [
                Row(
                  children: [
                    Icon(
                      Icons.verified_user_outlined,
                      size: 20,
                      color: amberFg,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        s.t(
                          '승인 대기 일괄 처리 (${pending.length})',
                          'Batch Approval Triage (${pending.length})',
                        ),
                        style: const TextStyle(
                          fontSize: 16.5,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                    IconButton(
                      style: IconButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        visualDensity: VisualDensity.standard,
                      ),
                      tooltip: s.t('닫기', 'Close'),
                      icon: const Icon(Icons.close_rounded),
                      onPressed: () => Navigator.of(context).pop(),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                if (pending.isEmpty)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 32),
                    child: Column(
                      children: [
                        Icon(
                          Icons.check_circle_outline_rounded,
                          size: 36,
                          color: isDark
                              ? AppColors.emerald
                              : AppColors.emeraldLightText,
                        ),
                        const SizedBox(height: 10),
                        Text(
                          s.t(
                            '대기 중인 승인 요청을 모두 처리했습니다.',
                            'All pending approvals have been resolved.',
                          ),
                          textAlign: TextAlign.center,
                          style: TextStyle(color: mutedColor),
                        ),
                        const SizedBox(height: 14),
                        FilledButton(
                          style: FilledButton.styleFrom(
                            minimumSize: const Size(48, 48),
                            visualDensity: VisualDensity.standard,
                          ),
                          onPressed: () => Navigator.of(context).pop(),
                          child: Text(s.t('닫기', 'Done')),
                        ),
                      ],
                    ),
                  )
                else
                  for (final approval in pending) ...[
                    Builder(
                      builder: (context) {
                        final noteCtrl = _noteCtrlFor(approval.id);
                        final hasNote = noteCtrl.text.trim().isNotEmpty;
                        final isBusy = _busyIds.contains(approval.id);
                        final isExpanded = _expandedInputIds.contains(
                          approval.id,
                        );
                        final err = _errors[approval.id];
                        return Card(
                          key: ValueKey('batch-approval-card-${approval.id}'),
                          margin: const EdgeInsets.only(bottom: 12),
                          child: Padding(
                            padding: const EdgeInsets.all(14),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Wrap(
                                  spacing: 8,
                                  runSpacing: 4,
                                  crossAxisAlignment: WrapCrossAlignment.center,
                                  children: [
                                    Container(
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 8,
                                        vertical: 2,
                                      ),
                                      decoration: BoxDecoration(
                                        color: AppColors.amber.withValues(
                                          alpha: 0.14,
                                        ),
                                        borderRadius: BorderRadius.circular(
                                          AppRadius.pill,
                                        ),
                                      ),
                                      child: Text(
                                        approval.requesterAlias.isNotEmpty
                                            ? approval.requesterAlias
                                            : approval.requesterId,
                                        style: TextStyle(
                                          fontSize: 11.5,
                                          fontWeight: FontWeight.w700,
                                          color: amberFg,
                                        ),
                                      ),
                                    ),
                                    Text(
                                      '#${approval.id}',
                                      style: TextStyle(
                                        fontSize: 11,
                                        fontFamily: 'monospace',
                                        color: mutedColor,
                                      ),
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 6),
                                Text(
                                  approval.title,
                                  style: const TextStyle(
                                    fontSize: 14.5,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                                if (approval.summary.trim().isNotEmpty) ...[
                                  const SizedBox(height: 4),
                                  Text(
                                    approval.summary,
                                    style: TextStyle(
                                      fontSize: 12.8,
                                      color: mutedColor,
                                    ),
                                  ),
                                ],
                                const SizedBox(height: 10),
                                TextField(
                                  key: ValueKey(
                                    'batch-approval-note-${approval.id}',
                                  ),
                                  controller: noteCtrl,
                                  enabled: !isBusy,
                                  onChanged: (_) => setState(() {}),
                                  decoration: InputDecoration(
                                    isDense: true,
                                    labelText: s.t(
                                      '메모 (수정 지시 시 필수)',
                                      'Note (required for Revise)',
                                    ),
                                  ),
                                ),
                                if (!hasNote) ...[
                                  const SizedBox(height: 4),
                                  Text(
                                    s.t(
                                      '수정 지시 버튼을 활성화하려면 메모를 입력하세요.',
                                      'Enter a note to enable Revise.',
                                    ),
                                    key: ValueKey(
                                      'batch-approval-revise-hint-${approval.id}',
                                    ),
                                    style: TextStyle(
                                      fontSize: 11.5,
                                      color: mutedColor,
                                    ),
                                  ),
                                ],
                                if (err != null) ...[
                                  const SizedBox(height: 6),
                                  Text(
                                    err,
                                    style: TextStyle(
                                      fontSize: 12,
                                      fontWeight: FontWeight.w600,
                                      color: roseFg,
                                    ),
                                  ),
                                ],
                                const SizedBox(height: 10),
                                if (approval.requiresInput)
                                  if (!isExpanded)
                                    Wrap(
                                      spacing: 8,
                                      runSpacing: 8,
                                      children: [
                                        FilledButton.icon(
                                          key: ValueKey(
                                            'batch-approval-open-${approval.id}',
                                          ),
                                          style: FilledButton.styleFrom(
                                            minimumSize: const Size(48, 48),
                                            visualDensity:
                                                VisualDensity.standard,
                                            backgroundColor: approveBg,
                                            foregroundColor: approveFg,
                                          ),
                                          onPressed: isBusy
                                              ? null
                                              : () => setState(
                                                  () => _expandedInputIds.add(
                                                    approval.id,
                                                  ),
                                                ),
                                          icon: const Icon(
                                            Icons.edit_note_rounded,
                                            size: 17,
                                          ),
                                          label: Text(
                                            s.t('입력하기', 'Open'),
                                          ),
                                        ),
                                      ],
                                    )
                                  else
                                    ApprovalFormWidget(
                                      key: ValueKey(
                                        'batch-approval-form-${approval.id}',
                                      ),
                                      approval: approval,
                                      draft: widget.controller.draftForApproval(
                                        approval.id,
                                      ),
                                      submitting: isBusy,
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
                                            approval,
                                            decision,
                                            s,
                                            selectedOption: selectedOption,
                                            selectedOptions: selectedOptions,
                                            otherText: otherText,
                                            answers: answers,
                                          ),
                                      onRequestVaultUnlock: () async {
                                        final token =
                                            await promptVaultAdminUnlock(
                                              context,
                                              widget.controller,
                                            );
                                        return token != null;
                                      },
                                      onRevise: () =>
                                          _decide(approval, 'revised', s),
                                    )
                                else
                                Wrap(
                                  spacing: 8,
                                  runSpacing: 8,
                                  children: [
                                    FilledButton.icon(
                                      key: ValueKey(
                                        'batch-approval-approve-${approval.id}',
                                      ),
                                      style: FilledButton.styleFrom(
                                        minimumSize: const Size(48, 48),
                                        visualDensity: VisualDensity.standard,
                                        backgroundColor: approveBg,
                                        foregroundColor: approveFg,
                                      ),
                                      onPressed: isBusy
                                          ? null
                                          : () => _decide(
                                              approval,
                                              'approved',
                                              s,
                                            ),
                                      icon: const Icon(
                                        Icons.check_rounded,
                                        size: 17,
                                      ),
                                      label: Text(s.t('승인', 'Approve')),
                                    ),
                                    OutlinedButton.icon(
                                      key: ValueKey(
                                        'batch-approval-reject-${approval.id}',
                                      ),
                                      style: OutlinedButton.styleFrom(
                                        minimumSize: const Size(48, 48),
                                        visualDensity: VisualDensity.standard,
                                        foregroundColor: roseFg,
                                      ),
                                      onPressed: isBusy
                                          ? null
                                          : () => _decide(
                                              approval,
                                              'rejected',
                                              s,
                                            ),
                                      icon: const Icon(
                                        Icons.close_rounded,
                                        size: 17,
                                      ),
                                      label: Text(s.t('거절', 'Reject')),
                                    ),
                                    OutlinedButton.icon(
                                      key: ValueKey(
                                        'batch-approval-revise-${approval.id}',
                                      ),
                                      style: OutlinedButton.styleFrom(
                                        minimumSize: const Size(48, 48),
                                        visualDensity: VisualDensity.standard,
                                        foregroundColor: amberFg,
                                      ),
                                      onPressed: (isBusy || !hasNote)
                                          ? null
                                          : () =>
                                                _decide(approval, 'revised', s),
                                      icon: const Icon(
                                        Icons.edit_note_rounded,
                                        size: 17,
                                      ),
                                      label: Text(s.t('수정 지시', 'Revise')),
                                    ),
                                  ],
                                ),
                              ],
                            ),
                          ),
                        );
                      },
                    ),
                  ],
              ],
            ),
          ),
        );
      },
    );
  }
}

/// Picker pool for the new-group-room member sheet: the virtual HubBot (when
/// available) pinned first, then `botPeers` (which never contains HubBot),
/// deduped by id. `controller.botPeers` itself stays untouched so the
/// PeersTab/HubsTab contracts keep holding.
List<PeerInfo> _assignableBotsWithHubBot(HubController controller) {
  final bots = controller.botPeers;
  final hubBot = controller.virtualHubBotPeer();
  if (hubBot == null) return bots;
  if (bots.any((b) => b.id == hubBot.id)) return bots;
  return [hubBot, ...bots];
}

class _CreateGroupRoomSheet extends StatefulWidget {
  const _CreateGroupRoomSheet({required this.controller});

  final HubController controller;

  @override
  State<_CreateGroupRoomSheet> createState() => _CreateGroupRoomSheetState();
}

class _CreateGroupRoomSheetState extends State<_CreateGroupRoomSheet> {
  final TextEditingController _nameCtrl = TextEditingController();
  final Set<String> _selected = <String>{};
  bool _botRelay = false;

  @override
  void dispose() {
    _nameCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final bots = _assignableBotsWithHubBot(widget.controller);
    return AppSheetSafeArea(
      padding: const EdgeInsets.all(20),
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              s.t('새 그룹방 만들기', 'Create Group Room'),
              style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: _nameCtrl,
              decoration: InputDecoration(
                labelText: s.t('그룹방 이름', 'Group Name'),
                hintText: s.t(
                  '비우면 멤버 이름으로 자동 표시',
                  'Leave blank to use member names',
                ),
              ),
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Text(
                  s.t('초대할 봇 선택', 'Select Bots to Invite'),
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const Spacer(),
                if (bots.any((b) => b.isOnline))
                  TextButton(
                    style: TextButton.styleFrom(
                      visualDensity: VisualDensity.compact,
                      padding: const EdgeInsets.symmetric(horizontal: 8),
                    ),
                    onPressed: () {
                      setState(() {
                        _selected
                          ..clear()
                          ..addAll(
                            bots.where((b) => b.isOnline).map((b) => b.id),
                          );
                      });
                    },
                    child: Text(
                      s.t('온라인만 선택', 'Select online'),
                      style: const TextStyle(fontSize: 12),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 8),
            if (bots.isEmpty)
              Text(s.t('등록된 봇이 없습니다.', 'No bots registered.'))
            else
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  for (final b in bots)
                    FilterChip(
                      avatar: Container(
                        width: 8,
                        height: 8,
                        decoration: BoxDecoration(
                          color: b.isOnline
                              ? AppColors.emerald
                              : Colors.transparent,
                          shape: BoxShape.circle,
                          border: b.isOnline
                              ? null
                              : Border.all(
                                  color: AppColors.slateLightText,
                                  width: 1.6,
                                ),
                        ),
                      ),
                      label: Text(
                        b.isOnline
                            ? b.label
                            : '${b.label} (${s.t('오프라인', 'Off')})',
                      ),
                      selected: _selected.contains(b.id),
                      onSelected: (v) {
                        setState(() {
                          if (v) {
                            _selected.add(b.id);
                          } else {
                            _selected.remove(b.id);
                          }
                        });
                      },
                    ),
                ],
              ),
            const SizedBox(height: 8),
            SwitchListTile(
              key: const ValueKey('create-room-bot-relay-switch'),
              contentPadding: EdgeInsets.zero,
              dense: true,
              value: _botRelay,
              onChanged: (v) => setState(() => _botRelay = v),
              title: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const BotAvatarWidget(
                    key: ValueKey('create-room-bot-relay-hubbot-icon'),
                    peerId: 'hubbot',
                    size: 18,
                    animate: false,
                  ),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      s.t(
                        '봇끼리 단톡방 (자동 릴레이)',
                        'Bot-to-Bot Group (Auto-Relay)',
                      ),
                      style: const TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                ],
              ),
              subtitle: Text(
                s.t(
                  '봇들이 이 방에서 서로 대화하며 협업합니다',
                  'Bots see and reply to each other here',
                ),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 11.5),
              ),
            ),
            const SizedBox(height: 12),
            SizedBox(
              width: double.infinity,
              child: FilledButton(
                onPressed: _selected.isEmpty
                    ? null
                    : () async {
                        final name = _nameCtrl.text.trim();
                        final room = await widget.controller.createGroupRoom(
                          name: name,
                          memberIds: _selected.toList(),
                          botRelay: _botRelay,
                        );
                        if (!context.mounted) return;
                        Navigator.of(context).pop(room);
                      },
                child: Text(s.t('그룹방 생성', 'Create Group')),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _AssignRoomFolderDialog extends StatefulWidget {
  const _AssignRoomFolderDialog({
    required this.s,
    required this.roomTitle,
    required this.currentFolder,
    required this.existingFolders,
  });

  final AppStrings s;
  final String roomTitle;
  final String? currentFolder;
  final List<String> existingFolders;

  @override
  State<_AssignRoomFolderDialog> createState() =>
      _AssignRoomFolderDialogState();
}

class _AssignRoomFolderDialogState extends State<_AssignRoomFolderDialog> {
  late final TextEditingController _ctrl = TextEditingController(
    text: widget.currentFolder ?? '',
  );

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.s;
    final suggestions = <String>{
      ...widget.existingFolders,
      s.t('업무', 'Work'),
      s.t('운영', 'Ops'),
      s.t('알림', 'Alerts'),
    }.toList();

    return AlertDialog(
      key: const ValueKey('chats-assign-folder-dialog'),
      title: Text(
        s.t(
          '폴더 지정 · ${widget.roomTitle}',
          'Assign Folder · ${widget.roomTitle}',
        ),
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
      ),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            TextField(
              key: const ValueKey('chats-folder-name-input'),
              controller: _ctrl,
              autofocus: false,
              onChanged: (_) => setState(() {}),
              decoration: InputDecoration(
                labelText: s.t('폴더 이름', 'Folder name'),
                hintText: s.t('예: 운영, 핵심 프로젝트', 'e.g. Ops, Core Project'),
              ),
            ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (final name in suggestions)
                  ChoiceChip(
                    key: ValueKey('chats-folder-suggestion-$name'),
                    visualDensity: VisualDensity.standard,
                    materialTapTargetSize: MaterialTapTargetSize.padded,
                    showCheckmark: false,
                    shape: const StadiumBorder(),
                    label: Text(name),
                    selected: _ctrl.text.trim() == name,
                    onSelected: (_) {
                      _ctrl.text = name;
                      setState(() {});
                    },
                  ),
              ],
            ),
          ],
        ),
      ),
      actions: [
        if (widget.currentFolder != null && widget.currentFolder!.isNotEmpty)
          TextButton(
            key: const ValueKey('chats-folder-clear-btn'),
            style: TextButton.styleFrom(
              minimumSize: const Size(48, 48),
              visualDensity: VisualDensity.standard,
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: () => Navigator.of(context).pop(''),
            child: Text(s.t('해제', 'Remove')),
          ),
        TextButton(
          style: TextButton.styleFrom(
            minimumSize: const Size(48, 48),
            visualDensity: VisualDensity.standard,
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: () => Navigator.of(context).pop(null),
          child: Text(s.t('취소', 'Cancel')),
        ),
        FilledButton(
          key: const ValueKey('chats-folder-save-btn'),
          style: FilledButton.styleFrom(
            minimumSize: const Size(48, 48),
            visualDensity: VisualDensity.standard,
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: () => Navigator.of(context).pop(_ctrl.text.trim()),
          child: Text(s.t('저장', 'Save')),
        ),
      ],
    );
  }
}

class _OfflineOutboxSheet extends StatelessWidget {
  const _OfflineOutboxSheet({required this.controller});

  final HubController controller;

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final mutedFg = cs.onSurface.withValues(alpha: isDark ? 0.74 : 0.70);
    final roseFg = isDark ? AppColors.rose : AppColors.roseLightText;
    final maxHeight = MediaQuery.sizeOf(context).height * 0.72;

    return AnimatedBuilder(
      animation: controller,
      builder: (context, _) {
        final items = controller.outboxItems;
        return SizedBox(
          key: const ValueKey('chats-outbox-sheet'),
          height: maxHeight,
          child: SafeArea(
            top: false,
            child: Column(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 10, 6, 6),
                  child: Row(
                    children: [
                      Icon(
                        Icons.outbox_rounded,
                        size: 20,
                        color: AppColors.amberTextFor(
                          Theme.of(context).brightness,
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          s.t(
                            '오프라인 대기열 (${items.length})',
                            'Offline Outbox (${items.length})',
                          ),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 16,
                            fontWeight: FontWeight.w700,
                            fontFeatures: [FontFeature.tabularFigures()],
                          ),
                        ),
                      ),
                      IconButton(
                        style: IconButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                          tapTargetSize: MaterialTapTargetSize.padded,
                        ),
                        tooltip: s.t('닫기', 'Close'),
                        icon: const Icon(Icons.close_rounded),
                        onPressed: () => Navigator.of(context).pop(),
                      ),
                    ],
                  ),
                ),
                const Divider(height: 1),
                Expanded(
                  child: items.isEmpty
                      ? Center(
                          child: Text(
                            s.t('대기 중인 메시지가 없습니다.', 'No queued messages.'),
                            style: TextStyle(color: mutedFg),
                          ),
                        )
                      : ListView.separated(
                          padding: const EdgeInsets.symmetric(vertical: 6),
                          itemCount: items.length,
                          separatorBuilder: (_, _) => const Divider(height: 1),
                          itemBuilder: (context, i) {
                            final item = items[i];
                            return ListTile(
                              key: ValueKey('chats-outbox-item-${item.id}'),
                              minTileHeight: 56,
                              title: Text(
                                item.text,
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 13.5,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                              subtitle: Text(
                                [
                                  controller.roomTitle(item.roomId),
                                  if (item.lastError != null &&
                                      item.lastError!.isNotEmpty)
                                    item.lastError!,
                                ].join(' · '),
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(fontSize: 12, color: mutedFg),
                              ),
                              trailing: Semantics(
                                button: true,
                                label: s.t(
                                  '대기 메시지 삭제',
                                  'Remove queued message',
                                ),
                                child: IconButton(
                                  key: ValueKey(
                                    'chats-outbox-remove-${item.id}',
                                  ),
                                  style: IconButton.styleFrom(
                                    minimumSize: const Size(48, 48),
                                    visualDensity: VisualDensity.standard,
                                    tapTargetSize: MaterialTapTargetSize.padded,
                                  ),
                                  tooltip: s.t('삭제', 'Remove'),
                                  icon: Icon(
                                    Icons.delete_outline_rounded,
                                    color: roseFg,
                                  ),
                                  onPressed: () =>
                                      controller.removeOutboxItem(item.id),
                                ),
                              ),
                            );
                          },
                        ),
                ),
                if (items.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 8, 16, 14),
                    child: SizedBox(
                      width: double.infinity,
                      child: FilledButton.icon(
                        style: FilledButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                          tapTargetSize: MaterialTapTargetSize.padded,
                        ),
                        onPressed: controller.flushingOutbox
                            ? null
                            : () async {
                                if (controller.connectionState ==
                                    HubConnectionState.live) {
                                  await controller.flushOutbox();
                                } else {
                                  await controller.reconnect();
                                }
                              },
                        icon: const Icon(Icons.send_rounded, size: 18),
                        label: Text(
                          controller.flushingOutbox
                              ? s.t('재전송 중…', 'Retrying…')
                              : s.t('모두 재시도', 'Retry All'),
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ),
        );
      },
    );
  }
}
