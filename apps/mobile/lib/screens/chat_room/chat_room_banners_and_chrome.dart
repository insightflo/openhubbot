part of '../chat_room_screen.dart';

/// Room administration sheets, interrupt/pending-queue bars, summarize
/// sheet, connection/degraded/HubBot banners, quick-tools popover, search
/// bar, optimistic bubbles, and multi-select bars for `_ChatRoomScreenState`.
extension _ChatRoomBannersAndChrome on _ChatRoomScreenState {
  Future<void> _showRenameRoomDialog(AppStrings s) async {
    final room = widget.controller.roomById(widget.roomId);
    final ctrl = TextEditingController(text: room?.name ?? '');
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(s.t('방 이름 변경', 'Rename Room')),
        content: TextField(
          key: const ValueKey('rename-room-input'),
          controller: ctrl,
          autofocus: true,
          maxLength: 48,
          decoration: InputDecoration(
            labelText: s.t('새 방 이름', 'New room name'),
            hintText: s.t('비우면 멤버 이름으로 표시', 'Leave blank for member names'),
          ),
          onSubmitted: (_) => Navigator.of(ctx).pop(true),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: Text(s.t('취소', 'Cancel')),
          ),
          FilledButton(
            key: const ValueKey('rename-room-save-btn'),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: Text(s.t('저장', 'Save')),
          ),
        ],
      ),
    );
    final nextName = ctrl.text.trim();
    if (confirmed != true || !mounted) return;
    try {
      await widget.controller.updateGroupRoom(
        roomId: widget.roomId,
        name: nextName,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('방 이름을 변경했습니다.', 'Room name updated.'))),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('변경 실패: $e', 'Rename failed: $e'))),
      );
    }
  }

  Future<void> _showEditMembersSheet(AppStrings s) async {
    final room = widget.controller.roomById(widget.roomId);
    final selected = <String>{...(room?.members ?? const [])};
    final bots = widget.controller.botPeers;

    final saved = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setModalState) => AppSheetSafeArea(
          padding: const EdgeInsets.all(20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Text(
                    s.t('그룹 멤버 편집', 'Edit Group Members'),
                    style: const TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const Spacer(),
                  if (bots.any((b) => b.isOnline))
                    TextButton(
                      onPressed: () {
                        setModalState(() {
                          selected
                            ..clear()
                            ..addAll(
                              bots.where((b) => b.isOnline).map((b) => b.id),
                            );
                        });
                      },
                      child: Text(s.t('온라인만 선택', 'Select online')),
                    ),
                ],
              ),
              const SizedBox(height: 10),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  for (final b in bots)
                    Opacity(
                      opacity: b.isOnline ? 1.0 : 0.48,
                      child: FilterChip(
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
                                    color: AppColors.darkMuted,
                                    width: 1.6,
                                  ),
                          ),
                        ),
                        label: Text(
                          b.isOnline
                              ? b.label
                              : '${b.label} (${s.t('오프라인', 'Off')})',
                        ),
                        selected: selected.contains(b.id),
                        onSelected: (v) {
                          setModalState(() {
                            if (v) {
                              selected.add(b.id);
                            } else {
                              selected.remove(b.id);
                            }
                          });
                        },
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 16),
              SizedBox(
                width: double.infinity,
                child: FilledButton(
                  key: const ValueKey('edit-members-save-btn'),
                  onPressed: selected.isEmpty
                      ? null
                      : () => Navigator.of(ctx).pop(true),
                  child: Text(s.t('멤버 저장', 'Save Members')),
                ),
              ),
            ],
          ),
        ),
      ),
    );
    if (saved != true || !mounted) return;
    try {
      await widget.controller.updateGroupRoom(
        roomId: widget.roomId,
        memberIds: selected.toList(),
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(s.t('그룹 멤버를 업데이트했습니다.', 'Group members updated.')),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('저장 실패: $e', 'Update failed: $e'))),
      );
    }
  }

  Future<void> _confirmDeleteRoom(AppStrings s) async {
    final title = widget.controller.roomTitle(widget.roomId);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(s.t('그룹방 삭제', 'Delete Group Room')),
        content: Text(
          s.t('"$title" 그룹방을 삭제하시겠습니까?', 'Delete group room "$title"?'),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(ctx).pop(false),
            child: Text(s.t('취소', 'Cancel')),
          ),
          FilledButton(
            key: const ValueKey('delete-room-confirm-btn'),
            style: FilledButton.styleFrom(backgroundColor: AppColors.rose),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: Text(s.t('삭제', 'Delete')),
          ),
        ],
      ),
    );
    if (ok != true || !mounted) return;
    try {
      await widget.controller.deleteGroupRoom(widget.roomId);
      if (!mounted) return;
      Navigator.of(context).pop();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('삭제 실패: $e', 'Delete failed: $e'))),
      );
    }
  }

  Future<void> _showInviteToGroupSheet(
    AppStrings s,
    PeerInfo directPeer,
  ) async {
    final nameCtrl = TextEditingController();
    final selected = <String>{directPeer.id};
    final bots = widget.controller.botPeers;
    ChatRoomInfo? createdRoom;

    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setModalState) => AppSheetSafeArea(
          padding: const EdgeInsets.all(20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                s.t('그룹방 초대', 'Invite to Group'),
                style: const TextStyle(
                  fontSize: 17,
                  fontWeight: FontWeight.w700,
                ),
              ),
              const SizedBox(height: 12),
              TextField(
                controller: nameCtrl,
                decoration: InputDecoration(
                  labelText: s.t('그룹방 이름', 'Group Name'),
                  hintText: s.t(
                    '비우면 멤버 이름으로 자동 표시',
                    'Leave blank to use member names',
                  ),
                ),
              ),
              const SizedBox(height: 12),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  for (final b in bots)
                    Opacity(
                      opacity: b.isOnline ? 1.0 : 0.48,
                      child: FilterChip(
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
                                    color: AppColors.darkMuted,
                                    width: 1.6,
                                  ),
                          ),
                        ),
                        label: Text(
                          b.isOnline
                              ? b.label
                              : '${b.label} (${s.t('오프라인', 'Off')})',
                        ),
                        selected: selected.contains(b.id),
                        onSelected: (v) {
                          setModalState(() {
                            if (v) {
                              selected.add(b.id);
                            } else {
                              selected.remove(b.id);
                            }
                          });
                        },
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 16),
              SizedBox(
                width: double.infinity,
                child: FilledButton(
                  onPressed: selected.isEmpty
                      ? null
                      : () async {
                          createdRoom = await widget.controller.createGroupRoom(
                            name: nameCtrl.text.trim(),
                            memberIds: selected.toList(),
                          );
                          if (ctx.mounted) Navigator.of(ctx).pop();
                        },
                  child: Text(s.t('그룹방 열기', 'Open Group Room')),
                ),
              ),
            ],
          ),
        ),
      ),
    );
    if (createdRoom != null && mounted) {
      _textFocus.unfocus();
      Navigator.of(context).pushReplacement(
        MaterialPageRoute(
          builder: (_) => ChatRoomScreen(
            controller: widget.controller,
            roomId: createdRoom!.id,
          ),
        ),
      );
    }
  }

  Future<void> _wakePeer(AppStrings s, PeerInfo peer) async {
    try {
      final msg = await widget.controller.wakePeer(peer.id);
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(msg)));
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('깨우기 실패: $e', 'Wake failed: $e'))),
      );
    }
  }

  Future<void> _interruptWorkingBots(AppStrings s) async {
    if (_interrupting) return;
    _mutate(() => _interrupting = true);
    try {
      final ok = await widget.controller.interruptWorkingBotsInRoom(
        widget.roomId,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              ok
                  ? s.t('⏹ 작업 중단을 요청했습니다.', '⏹ Stop requested.')
                  : s.t('중단할 작업이 없거나 요청에 실패했습니다.', 'No active task to stop.'),
            ),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(content: Text(s.t('중단 요청 실패: $e', 'Stop failed: $e'))),
        );
    } finally {
      if (mounted) _mutate(() => _interrupting = false);
    }
  }

  Future<void> _cancelPendingMessage(AppStrings s, ChatMessage msg) async {
    if (_cancellingMsgIds.contains(msg.id)) return;
    _mutate(() => _cancellingMsgIds.add(msg.id));
    try {
      final result = await widget.controller.cancelPendingMessageDetailed(
        msg.id,
        roomId: widget.roomId,
      );
      if (!mounted) return;
      if (result == CancelPendingResult.alreadyDelivered) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(
            SnackBar(
              duration: const Duration(seconds: 2),
              content: Text(
                s.t(
                  '이미 전달 완료되어 대기 목록에서 정리했습니다.',
                  'Already delivered; cleared from queue.',
                ),
              ),
            ),
          );
      } else if (result == CancelPendingResult.notFound) {
        ScaffoldMessenger.of(context)
          ..hideCurrentSnackBar()
          ..showSnackBar(
            SnackBar(
              duration: const Duration(seconds: 2),
              content: Text(
                s.t(
                  '서버에 남아 있지 않아 대기 목록에서 정리했습니다.',
                  'Already removed on server; cleared from queue.',
                ),
              ),
            ),
          );
      }
      // CancelPendingResult.cancelled: the chip disappears immediately via
      // the controller's local cache removal; no extra feedback needed.
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(content: Text(s.t('전송 취소 실패: $e', 'Cancel failed: $e'))),
        );
    } finally {
      if (mounted) _mutate(() => _cancellingMsgIds.remove(msg.id));
    }
  }

  Widget _buildInterruptBar(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required ColorScheme cs,
    required List<PeerInfo> members,
    required List<TypingPeerStatus> typingPeers,
  }) {
    final workingMembers = members
        .where(
          (b) =>
              b.isOnline &&
              !b.isHuman &&
              !b.muted &&
              (b.isWorking || b.isWaiting),
        )
        .toList();
    final isWaiting =
        workingMembers.any((b) => b.isWaiting) ||
        typingPeers.any((t) => t.phase == 'waiting');
    final accent = isWaiting
        ? AppColors.amber
        : (isDark ? AppColors.teal : AppColors.lightTeal);

    final String statusLabel;
    if (workingMembers.isNotEmpty) {
      final first = workingMembers.first;
      statusLabel = workingMembers.length == 1
          ? (first.isWaiting
                ? s.t(
                    '${first.label} 승인 대기 중…',
                    '${first.label} awaiting approval…',
                  )
                : s.t('${first.label} 작업 중…', '${first.label} working…'))
          : s.t(
              '${first.label} 외 ${workingMembers.length - 1}명 작업 중…',
              '${first.label} +${workingMembers.length - 1} working…',
            );
    } else {
      final first = typingPeers.first;
      statusLabel = typingPeers.length == 1
          ? '${first.name} · ${first.label}'
          : s.t(
              '${first.name} 외 ${typingPeers.length - 1}명 응답 준비 중…',
              '${first.name} +${typingPeers.length - 1} preparing reply…',
            );
    }

    return Container(
      key: const ValueKey('chat-interrupt-bar'),
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 5),
      decoration: BoxDecoration(
        color: accent.withValues(alpha: isDark ? 0.11 : 0.08),
        border: Border(
          top: BorderSide(
            color: accent.withValues(alpha: isDark ? 0.30 : 0.24),
            width: 0.7,
          ),
        ),
      ),
      child: Row(
        children: [
          Container(
            width: 7,
            height: 7,
            decoration: BoxDecoration(color: accent, shape: BoxShape.circle),
          ),
          const SizedBox(width: 7),
          Expanded(
            child: Text(
              statusLabel,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w600,
                color: cs.onSurface.withValues(alpha: 0.88),
              ),
            ),
          ),
          const SizedBox(width: 8),
          Material(
            color: AppColors.rose.withValues(alpha: isDark ? 0.18 : 0.12),
            borderRadius: BorderRadius.circular(999),
            child: InkWell(
              key: const ValueKey('chat-interrupt-bot-btn'),
              borderRadius: BorderRadius.circular(999),
              onTap: _interrupting ? null : () => _interruptWorkingBots(s),
              child: Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 4,
                ),
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(
                    color: AppColors.rose.withValues(
                      alpha: isDark ? 0.55 : 0.45,
                    ),
                  ),
                ),
                child: Text(
                  s.t('■ 중지', '■ Stop'),
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    color: isDark
                        ? const Color(0xFFFDA4AF)
                        : const Color(0xFFBE123C),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildPendingQueueBar(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required ColorScheme cs,
    required bool isMulti,
    required List<ChatMessage> pendingOutgoing,
  }) {
    final badgeBg = AppColors.amber.withValues(alpha: isDark ? 0.16 : 0.14);
    final chipBg = isDark ? const Color(0xFF261E10) : const Color(0xFFFFFBEB);
    final chipBorder = AppColors.amber.withValues(alpha: isDark ? 0.45 : 0.42);
    final textColor = isDark
        ? const Color(0xFFF6C87C)
        : const Color(0xFF92400E);

    return Container(
      key: const ValueKey('chat-pending-queue-bar'),
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: AppColors.amber.withValues(alpha: isDark ? 0.09 : 0.08),
        border: Border(
          top: BorderSide(
            color: AppColors.amber.withValues(alpha: isDark ? 0.30 : 0.25),
            width: 0.7,
          ),
        ),
      ),
      child: Row(
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
            decoration: BoxDecoration(
              color: badgeBg,
              borderRadius: BorderRadius.circular(999),
            ),
            child: Text(
              s.t(
                '⏳ 대기 중 (${pendingOutgoing.length})',
                '⏳ Queued (${pendingOutgoing.length})',
              ),
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w700,
                color: isDark ? AppColors.amber : const Color(0xFFB45309),
              ),
            ),
          ),
          const SizedBox(width: 7),
          Expanded(
            child: SingleChildScrollView(
              scrollDirection: Axis.horizontal,
              child: Row(
                children: [
                  for (var i = 0; i < pendingOutgoing.length; i++) ...[
                    if (i > 0) const SizedBox(width: 6),
                    Builder(
                      builder: (_) {
                        final msg = pendingOutgoing[i];
                        final cancelling = _cancellingMsgIds.contains(msg.id);
                        final cleanText = msg.text
                            .replaceAll(RegExp(r'\s+'), ' ')
                            .trim();
                        final preview = cleanText.isNotEmpty
                            ? cleanText
                            : (msg.attachments.isNotEmpty
                                  ? '📎 ${msg.attachments.first.name}'
                                  : s.t('(내용 없음)', '(empty)'));
                        final targetLabel = isMulti && msg.toId.isNotEmpty
                            ? '@${widget.controller.peerLabelById(msg.toId)} '
                            : '';
                        return Container(
                          padding: const EdgeInsets.fromLTRB(9, 3, 4, 3),
                          decoration: BoxDecoration(
                            color: chipBg,
                            borderRadius: BorderRadius.circular(999),
                            border: Border.all(color: chipBorder),
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              ConstrainedBox(
                                constraints: const BoxConstraints(
                                  maxWidth: 155,
                                ),
                                child: Text(
                                  '$targetLabel$preview',
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(
                                    fontSize: 11.5,
                                    fontWeight: FontWeight.w500,
                                    color: textColor,
                                  ),
                                ),
                              ),
                              const SizedBox(width: 4),
                              Tooltip(
                                message: s.t('전송 취소', 'Cancel queued message'),
                                child: InkWell(
                                  key: ValueKey(
                                    'chat-cancel-pending-${msg.id}',
                                  ),
                                  borderRadius: BorderRadius.circular(999),
                                  onTap: cancelling
                                      ? null
                                      : () => _cancelPendingMessage(s, msg),
                                  child: Padding(
                                    padding: const EdgeInsets.all(2),
                                    child: Icon(
                                      Icons.close_rounded,
                                      size: 14,
                                      color: cancelling
                                          ? cs.onSurface.withValues(alpha: 0.35)
                                          : textColor,
                                    ),
                                  ),
                                ),
                              ),
                            ],
                          ),
                        );
                      },
                    ),
                  ],
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }

  List<TimelineMessage> _collectSummaryItems(
    List<TimelineMessage> timeline,
    String scope,
  ) {
    final valid = timeline
        .where((item) => item.primary.text.trim().isNotEmpty)
        .toList();
    if (valid.isEmpty) return const [];
    if (scope == 'latest_round') {
      final lastMineIdx = valid.lastIndexWhere((it) => it.fromMe);
      if (lastMineIdx >= 0) {
        final slice = valid.sublist(lastMineIdx);
        if (slice.length > 1) return slice;
      }
      return valid.length <= 15 ? valid : valid.sublist(valid.length - 15);
    }
    if (scope == 'last_15') {
      return valid.length <= 15 ? valid : valid.sublist(valid.length - 15);
    }
    if (scope == 'last_30') {
      return valid.length <= 30 ? valid : valid.sublist(valid.length - 30);
    }
    final botOnly = valid.where((it) => !it.fromMe).toList();
    return botOnly.length <= 20
        ? botOnly
        : botOnly.sublist(botOnly.length - 20);
  }

  Future<void> _showSummarizeSheet(
    AppStrings s,
    List<PeerInfo> members,
    List<TimelineMessage> timeline,
  ) async {
    final bots = members.isNotEmpty ? members : widget.controller.botPeers;
    if (bots.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(s.t('정리할 봇이 없습니다.', 'No bots available to summarize.')),
        ),
      );
      return;
    }
    String selectedBotId =
        bots.where((b) => b.isOnline && !b.muted).firstOrNull?.id ??
        bots.first.id;
    String scope = 'latest_round';
    final promptCtrl = TextEditingController(
      text: s.t(
        '아래 그룹 대화방에 모인 에이전트별 의견을 공통점·차이점·핵심 결론 순으로 한 번에 정리해 줘.',
        'Summarize the agent opinions below by commonalities, differences, and key conclusions.',
      ),
    );

    final shouldSend = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setModalState) {
          final items = _collectSummaryItems(timeline, scope);
          return AppSheetSafeArea(
            padding: const EdgeInsets.all(20),
            child: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    s.t('📋 그룹 의견 한 번에 정리', '📋 Summarize Group Opinions'),
                    style: const TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 12),
                  Text(
                    s.t('정리할 봇', 'Summarizer bot'),
                    style: const TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      for (final b in bots)
                        ChoiceChip(
                          label: Text(
                            '${b.label}${b.isOnline ? '' : ' (OFF)'}',
                            style: const TextStyle(fontSize: 12),
                          ),
                          selected: selectedBotId == b.id,
                          onSelected: (_) =>
                              setModalState(() => selectedBotId = b.id),
                        ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  Text(
                    s.t('포함 범위', 'Scope'),
                    style: const TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      for (final entry in [
                        ('latest_round', s.t('최근 라운드', 'Latest round')),
                        ('last_15', s.t('최근 15건', 'Last 15')),
                        ('last_30', s.t('최근 30건', 'Last 30')),
                        ('bots_20', s.t('봇 발언만 20건', 'Bots only (20)')),
                      ])
                        ChoiceChip(
                          label: Text(
                            entry.$2,
                            style: const TextStyle(fontSize: 12),
                          ),
                          selected: scope == entry.$1,
                          onSelected: (_) =>
                              setModalState(() => scope = entry.$1),
                        ),
                    ],
                  ),
                  const SizedBox(height: 10),
                  Text(
                    s.t(
                      '포함될 메시지: ${items.length}건',
                      'Messages included: ${items.length}',
                    ),
                    style: const TextStyle(
                      fontSize: 12,
                      color: AppColors.darkMuted,
                    ),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    controller: promptCtrl,
                    minLines: 2,
                    maxLines: 4,
                    decoration: InputDecoration(
                      labelText: s.t('정리 지시문', 'Summary instruction'),
                    ),
                  ),
                  const SizedBox(height: 14),
                  SizedBox(
                    width: double.infinity,
                    child: FilledButton(
                      key: const ValueKey('summarize-send-btn'),
                      onPressed: items.isEmpty
                          ? null
                          : () => Navigator.of(ctx).pop(true),
                      child: Text(s.t('✨ 정리 요청 보내기', '✨ Send Summary Request')),
                    ),
                  ),
                ],
              ),
            ),
          );
        },
      ),
    );

    final instruction = promptCtrl.text.trim();
    if (shouldSend != true || !mounted) return;

    final items = _collectSummaryItems(timeline, scope);
    if (items.isEmpty) return;

    const maxTotal = 24000;
    const maxEach = 3500;
    final lines = <String>[];
    var used = 0;
    for (final it in items) {
      final who = it.fromMe
          ? s.t('나', 'Me')
          : widget.controller.senderLabelFor(it.primary);
      final body = it.primary.text.trim();
      final clipped = body.length > maxEach
          ? '${body.substring(0, maxEach)}…'
          : body;
      final entry = '[$who]\n$clipped';
      if (used + entry.length > maxTotal && lines.isNotEmpty) {
        lines.add(s.t('… (이후 메시지 생략)', '… (remaining messages truncated)'));
        break;
      }
      lines.add(entry);
      used += entry.length;
    }

    final roomName = widget.controller.roomTitle(widget.roomId);
    final header = s.t(
      '[그룹 의견 정리 요청 · $roomName]',
      '[Group opinion summary · $roomName]',
    );
    final divider = s.t(
      '--- 모인 의견 (${items.length}건) ---',
      '--- Collected opinions (${items.length}) ---',
    );
    final footer = s.t('--- 끝 ---', '--- End ---');
    final fullText =
        '$header\n$instruction\n\n$divider\n${lines.join('\n\n')}\n$footer';

    try {
      await widget.controller.sendDirectTargetInRoom(
        roomId: widget.roomId,
        targetBotId: selectedBotId,
        text: fullText,
      );
      _scrollToBottom();
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('정리 요청 실패: $e', 'Summary failed: $e'))),
      );
    }
  }

  Future<void> _toggleNotifyMute(AppStrings s, PeerInfo directPeer) async {
    final next = !directPeer.notifyMuted;
    final ok = await widget.controller.setPeerNotifyMuted(directPeer.id, next);
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            ok
                ? (next
                      ? s.t(
                          '${directPeer.label} 알림을 껐습니다',
                          'Muted alerts for ${directPeer.label}',
                        )
                      : s.t(
                          '${directPeer.label} 알림을 켰습니다',
                          'Unmuted alerts for ${directPeer.label}',
                        ))
                : s.t(
                    '알림 설정을 변경하지 못했습니다.',
                    'Failed to update alert setting.',
                  ),
          ),
        ),
      );
  }

  Future<void> _toggleAutoReadTts(AppStrings s) async {
    final next = !widget.controller.autoReadTts;
    await widget.controller.setAutoReadTts(next);
    if (!next && _speakingMsgId != null) {
      await _voice.stopSpeak();
      if (mounted) _mutate(() => _speakingMsgId = null);
    }
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            next
                ? s.t(
                    '새 봇 답장을 자동으로 읽어줍니다.',
                    'Auto-Read enabled for new bot replies.',
                  )
                : s.t('자동 읽기가 꺼졌습니다.', 'Auto-Read disabled.'),
          ),
        ),
      );
  }

  Widget _buildConnectionBanner(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required HubConnectionState connState,
  }) {
    final isConnecting = connState == HubConnectionState.connecting;
    final isReconnecting = connState == HubConnectionState.reconnecting;
    final isWarning = isConnecting || isReconnecting;
    final bgColor = isWarning
        ? (isDark
              ? AppColors.amber.withValues(alpha: 0.16)
              : const Color(0xFFFFFBEB))
        : (isDark
              ? AppColors.rose.withValues(alpha: 0.16)
              : const Color(0xFFFFF1F2));
    final fgColor = isWarning
        ? (isDark ? const Color(0xFFFCD34D) : const Color(0xFFB45309))
        : (isDark ? const Color(0xFFFDA4AF) : const Color(0xFFBE123C));
    final borderColor = fgColor.withValues(alpha: isDark ? 0.35 : 0.28);
    final label = isConnecting
        ? s.t('연결 중…', 'Connecting…')
        : isReconnecting
        ? s.t('재연결 중…', 'Reconnecting…')
        : s.t('오프라인 · 연결 끊김', 'Offline · Disconnected');

    return Semantics(
      liveRegion: true,
      container: true,
      child: Container(
        key: const ValueKey('chat-connection-banner'),
        width: double.infinity,
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 7),
        decoration: BoxDecoration(
          color: bgColor,
          border: Border(bottom: BorderSide(color: borderColor, width: 0.8)),
        ),
        child: Row(
          children: [
            if (isWarning)
              SizedBox(
                width: 14,
                height: 14,
                child: CircularProgressIndicator(
                  strokeWidth: 2,
                  color: fgColor,
                ),
              )
            else
              Icon(Icons.cloud_off_rounded, size: 16, color: fgColor),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                label,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: fgColor,
                ),
              ),
            ),
            const SizedBox(width: 6),
            TextButton(
              key: const ValueKey('chat-connection-retry-btn'),
              style: TextButton.styleFrom(
                foregroundColor: fgColor,
                visualDensity: VisualDensity.compact,
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                minimumSize: const Size(0, 30),
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
              ),
              onPressed: () => unawaited(_retryConnection()),
              child: Text(
                s.t('다시 연결', 'Retry'),
                style: const TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildHubVoiceCallLink(
    BuildContext context, {
    required AppStrings s,
    required Color color,
    required HubBotInfo hubbot,
    required bool enabled,
  }) {
    // Voice-t2 LiveKit call gate: with LiveKit unconfigured the pill stays
    // visible but inert (muted color, disabled semantics, no navigation).
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final effectiveColor = enabled
        ? color
        : (isDark ? AppColors.darkMuted : AppColors.slateLightText);
    return Padding(
      padding: const EdgeInsets.only(left: 6),
      child: Semantics(
        button: true,
        enabled: enabled,
        label: s.t('허브봇 음성 통화', 'HubBot voice call'),
        child: Tooltip(
          message: enabled
              ? s.t(
                  '허브봇 음성 통화 (AI 자율)',
                  'HubBot voice call (AI autonomous)',
                )
              : s.t(
                  'LiveKit 설정 필요 (통화 비활성화)',
                  'LiveKit setup required (calls disabled)',
                ),
          child: Material(
            color: Colors.transparent,
            child: InkWell(
              key: const ValueKey('hubbot-voice-call-btn'),
              borderRadius: BorderRadius.circular(999),
              onTap: enabled
                  ? () {
                      final peer = hubbot.toVirtualPeerInfo();
                      Navigator.of(context).push(
                        MaterialPageRoute<void>(
                          builder: (_) => VoiceCallScreen(
                            controller: widget.controller,
                            peer: peer,
                            roomId: widget.roomId,
                            voiceService: widget.voiceService,
                          ),
                        ),
                      );
                    }
                  : null,
              child: Container(
                constraints: const BoxConstraints(minHeight: 22),
                padding: const EdgeInsets.symmetric(
                  horizontal: 7,
                  vertical: 2,
                ),
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(
                    color: effectiveColor.withValues(alpha: 0.45),
                    width: 0.9,
                  ),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.call_rounded, size: 11, color: effectiveColor),
                    const SizedBox(width: 3),
                    Text(
                      s.t('통화', 'Call'),
                      style: TextStyle(
                        fontSize: 10,
                        fontWeight: FontWeight.w700,
                        height: 1.1,
                        color: effectiveColor,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  void _handlePendingApprovalsBarTap(List<HumanApproval> approvals) {
    if (approvals.isEmpty) return;
    unawaited(_focusApprovalInRoom(approvals.first));
  }

  Widget _buildPendingApprovalsBar(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required List<HumanApproval> approvals,
  }) {
    final count = approvals.length;
    final label = s.t(
      '승인 대기 $count건 · 바로 보기',
      count == 1
          ? '1 pending approval · Jump'
          : '$count pending approvals · Jump',
    );
    final hint = s.t(
      '대기 중인 승인 카드로 바로 이동',
      'Jump straight to the pending approval card',
    );
    final bgColor = isDark
        ? AppColors.alertStripDark
        : AppColors.alertStripLight;
    final borderColor = AppColors.docAmber.withValues(
      alpha: isDark ? 0.30 : 0.22,
    );
    final fgColor = isDark
        ? const Color(0xFFFDE68A)
        : const Color(0xFF92400E);
    final iconColor = isDark
        ? AppColors.docAmber
        : const Color(0xFF92400E);
    return Material(
      color: bgColor,
      child: Container(
        key: const ValueKey('room-pending-approvals-bar'),
        width: double.infinity,
        decoration: BoxDecoration(
          border: Border(bottom: BorderSide(color: borderColor, width: 1)),
        ),
        child: Semantics(
          button: true,
          label: label,
          hint: hint,
          child: Tooltip(
            message: hint,
            child: InkWell(
              onTap: () => _handlePendingApprovalsBarTap(approvals),
              child: ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 48),
                child: Padding(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 8,
                  ),
                  child: Row(
                    children: [
                      Icon(
                        Icons.verified_user_outlined,
                        size: 16,
                        color: iconColor,
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          label,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 12.5,
                            height: 1.25,
                            fontWeight: FontWeight.w700,
                            color: fgColor,
                          ),
                        ),
                      ),
                      const SizedBox(width: 4),
                      Icon(
                        Icons.chevron_right_rounded,
                        size: 18,
                        color: fgColor,
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildHubBotNeedsYouBanner(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required int count,
  }) {
    final bgColor = isDark
        ? AppColors.alertStripDark
        : AppColors.alertStripLight;
    final accentFg = isDark ? AppColors.docAmber : const Color(0xFF92400E);
    final detailFg = isDark ? const Color(0xFFFDE68A) : const Color(0xFF7C2D12);
    return Semantics(
      liveRegion: true,
      container: true,
      child: Container(
        key: const ValueKey('chat-hubbot-needs-you-banner'),
        width: double.infinity,
        padding: const EdgeInsets.fromLTRB(12, 4, 6, 4),
        decoration: BoxDecoration(
          color: bgColor,
          border: Border(
            bottom: BorderSide(
              color: AppColors.docAmber.withValues(alpha: isDark ? 0.30 : 0.22),
              width: 0.9,
            ),
          ),
        ),
        child: Row(
          children: [
            Container(
              width: 22,
              height: 22,
              alignment: Alignment.center,
              decoration: BoxDecoration(
                color: AppColors.docAmber.withValues(alpha: 0.16),
                shape: BoxShape.circle,
              ),
              child: Icon(
                Icons.notifications_active_rounded,
                size: 13,
                color: accentFg,
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                s.t(
                  '확인 필요 $count건',
                  '$count need you',
                ),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12.5,
                  height: 1.25,
                  fontWeight: FontWeight.w600,
                  fontFeatures: const [FontFeature.tabularFigures()],
                  color: detailFg,
                ),
              ),
            ),
            const SizedBox(width: 4),
            Semantics(
              button: true,
              label: s.t('확인 필요 항목 열기', 'Open items that need you'),
              child: TextButton(
                key: const ValueKey('chat-hubbot-scan-btn'),
                style: TextButton.styleFrom(
                  foregroundColor: accentFg,
                  minimumSize: const Size(48, 36),
                  tapTargetSize: MaterialTapTargetSize.padded,
                  padding: const EdgeInsets.symmetric(horizontal: 8),
                  visualDensity: VisualDensity.compact,
                  textStyle: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                onPressed: () => showHubBotOpsSheet(
                  context,
                  widget.controller,
                  onOpenRoom: _openRoomFromHubBotOps,
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(s.t('확인하기', 'Review')),
                    const SizedBox(width: 1),
                    const Icon(Icons.chevron_right_rounded, size: 16),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  // ---------------------------------------------------------------------------
  // Header-diet bell popover: `🔔 알림 및 빠른 도구`
  // ---------------------------------------------------------------------------

  void _closeQuickTools() {
    if (!_quickToolsOpen) return;
    _mutate(() => _quickToolsOpen = false);
  }

  void _toggleQuickTools() {
    _mutate(() => _quickToolsOpen = !_quickToolsOpen);
  }

  Widget _quickToolsSmallButton({
    required Key buttonKey,
    required String label,
    required bool isDark,
    required Color fg,
    required VoidCallback onTap,
  }) {
    return Material(
      color: isDark ? const Color(0x1FFFFFFF) : Colors.white,
      borderRadius: BorderRadius.circular(AppRadius.sm),
      child: InkWell(
        key: buttonKey,
        borderRadius: BorderRadius.circular(AppRadius.sm),
        onTap: onTap,
        child: Container(
          constraints: const BoxConstraints(minHeight: 34),
          alignment: Alignment.center,
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 7),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(AppRadius.sm),
            border: Border.all(
              color: AppColors.docAmber.withValues(alpha: isDark ? 0.38 : 0.3),
              width: 1,
            ),
          ),
          child: Text(
            label,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: 11.5,
              height: 1.15,
              fontWeight: FontWeight.w700,
              letterSpacing: -0.1,
              color: fg,
            ),
          ),
        ),
      ),
    );
  }

  Widget _quickToolTile(
    ({
      IconData icon,
      String label,
      VoidCallback? onTap,
      String? disabledTooltip,
    }) tool, {
    required bool isDark,
    required Color ink,
    required Color accent,
  }) {
    final enabled = tool.onTap != null;
    final disabledFg = isDark
        ? AppColors.darkMuted
        : AppColors.slateLightText;
    final iconColor = enabled ? accent : disabledFg;
    final labelColor = enabled ? ink : disabledFg;
    Widget tile = Semantics(
      button: true,
      enabled: enabled,
      label: tool.label,
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          borderRadius: BorderRadius.circular(AppRadius.sm),
          onTap: tool.onTap,
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 5, horizontal: 1),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 30,
                  height: 30,
                  alignment: Alignment.center,
                  decoration: BoxDecoration(
                    color: isDark
                        ? const Color(0xFF1E2836)
                        : const Color(0xFFF1F5FA),
                    borderRadius: BorderRadius.circular(10),
                  ),
                  child: Icon(tool.icon, size: 16, color: iconColor),
                ),
                const SizedBox(height: 4),
                // `FittedBox(scaleDown)` keeps every label on one unclipped
                // line inside the 75dp tile at textScale 1.3 — the ellipsis
                // stays as a last-resort guard for longer locales.
                FittedBox(
                  fit: BoxFit.scaleDown,
                  child: Text(
                    tool.label,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      fontSize: 10.5,
                      height: 1.15,
                      fontWeight: FontWeight.w600,
                      color: labelColor,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
    if (!enabled && tool.disabledTooltip != null) {
      tile = Tooltip(message: tool.disabledTooltip!, child: tile);
    }
    return tile;
  }

  Widget _buildQuickToolsPopover(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required int needsYou,
    required PeerInfo? voicePeer,
  }) {
    final surface = isDark
        ? AppColors.docSurfaceDark
        : AppColors.docSurfaceLight;
    final hairline = isDark
        ? AppColors.docHairlineDark
        : AppColors.docHairlineLight;
    final ink = isDark ? const Color(0xFFEBF1FA) : const Color(0xFF111827);
    final muted = isDark ? const Color(0xFF9FB0C7) : const Color(0xFF64748B);
    final accent = isDark ? AppColors.teal : AppColors.docBlue;
    final needsBg = isDark ? const Color(0x29F59E0B) : const Color(0xFFFFF7E8);
    final amberFg = isDark ? const Color(0xFFFBD28A) : const Color(0xFF8A5A00);
    final amberBody = isDark ? const Color(0xFFD9C7A6) : const Color(0xFF7A5210);

    void run(VoidCallback action) {
      _closeQuickTools();
      action();
    }

    final callEnabled = widget.controller.isVoiceCallEnabled;

    final tools =
        <({
          IconData icon,
          String label,
          VoidCallback? onTap,
          String? disabledTooltip,
        })>[
      (
        icon: Icons.dashboard_customize_outlined,
        label: s.t('앱·모듈', 'Apps'),
        onTap: () => run(
          () => unawaited(showHubBotOpsSheet(context, widget.controller, onOpenRoom: _openRoomFromHubBotOps)),
        ),
        disabledTooltip: null,
      ),
      (
        icon: Icons.tune_rounded,
        label: s.t('설정·제어', 'Settings'),
        onTap: () => run(
          () => unawaited(showHubBotSettingsSheet(context, widget.controller)),
        ),
        disabledTooltip: null,
      ),
      (
        icon: Icons.search_rounded,
        label: s.t('검색', 'Search'),
        onTap: () => run(() {
          if (_zenMode) unawaited(_setZenMode(false));
          _toggleSearch();
        }),
        disabledTooltip: null,
      ),
      (
        icon: Icons.groups_2_outlined,
        label: s.t('담당자', 'Assignees'),
        onTap: () => run(() => unawaited(_showEditMembersSheet(s))),
        disabledTooltip: null,
      ),
      (
        icon: Icons.call_rounded,
        label: s.t('음성 통화', 'Voice call'),
        // Voice-t2 LiveKit call gate: the quick-tools call tile stays visible
        // but inert (muted + tooltip) while LiveKit is unconfigured.
        onTap: callEnabled
            ? () => run(() {
                if (voicePeer == null) return;
                unawaited(
                  Navigator.of(context).push(
                    MaterialPageRoute<void>(
                      builder: (_) => VoiceCallScreen(
                        controller: widget.controller,
                        peer: voicePeer,
                        roomId: widget.roomId,
                        voiceService: widget.voiceService,
                      ),
                    ),
                  ),
                );
              })
            : null,
        disabledTooltip: callEnabled
            ? null
            : s.t(
                'LiveKit 설정 필요 (통화 비활성화)',
                'LiveKit setup required (calls disabled)',
              ),
      ),
      (
        icon: widget.controller.autoReadTts
            ? Icons.volume_up_rounded
            : Icons.volume_up_outlined,
        label: s.t('소리·스피커', 'Speaker'),
        onTap: () => run(() => _toggleAutoReadTts(s)),
        disabledTooltip: null,
      ),
      (
        icon: Icons.refresh_rounded,
        label: s.t('새로고침', 'Refresh'),
        onTap: () => run(
          () => unawaited(widget.controller.loadRoomInitial(widget.roomId)),
        ),
        disabledTooltip: null,
      ),
      (
        icon: Icons.more_horiz_rounded,
        label: s.t('더보기', 'More'),
        onTap: () => run(() => _roomMenuKey.currentState?.showButtonMenu()),
        disabledTooltip: null,
      ),
    ];

    Widget row(int start) => Row(
      children: [
        for (var i = start; i < start + 4; i++) ...[
          if (i > start) const SizedBox(width: 4),
          Expanded(
            child: _quickToolTile(
              tools[i],
              isDark: isDark,
              ink: ink,
              accent: accent,
            ),
          ),
        ],
      ],
    );

    return Material(
      key: const ValueKey('chat-quick-tools-popover'),
      color: surface,
      elevation: 10,
      shadowColor: Colors.black.withValues(alpha: 0.18),
      borderRadius: BorderRadius.circular(AppRadius.card),
      clipBehavior: Clip.antiAlias,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          borderRadius: BorderRadius.circular(AppRadius.card),
          border: Border.all(color: hairline, width: 1),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(14, 10, 4, 0),
              child: Row(
                children: [
                  Expanded(
                    child: Text(
                      s.t('알림 및 빠른 도구', 'Alerts & quick tools'),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 14,
                        height: 1.2,
                        fontWeight: FontWeight.w700,
                        letterSpacing: -0.2,
                        color: ink,
                      ),
                    ),
                  ),
                  IconButton(
                    key: const ValueKey('chat-quick-tools-close-btn'),
                    visualDensity: VisualDensity.compact,
                    padding: EdgeInsets.zero,
                    constraints: const BoxConstraints(
                      minWidth: 40,
                      minHeight: 40,
                    ),
                    tooltip: s.t('닫기', 'Close'),
                    icon: Icon(Icons.close_rounded, size: 17, color: muted),
                    onPressed: _closeQuickTools,
                  ),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 4, 12, 0),
              child: Container(
                key: const ValueKey('chat-quick-tools-needs-you'),
                width: double.infinity,
                padding: const EdgeInsets.fromLTRB(10, 9, 10, 10),
                decoration: BoxDecoration(
                  color: needsBg,
                  borderRadius: BorderRadius.circular(AppRadius.md),
                  border: Border.all(
                    color: AppColors.docAmber.withValues(
                      alpha: isDark ? 0.3 : 0.22,
                    ),
                    width: 1,
                  ),
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Icon(
                          needsYou > 0
                              ? Icons.notifications_active_rounded
                              : Icons.check_circle_outline_rounded,
                          size: 14,
                          color: amberFg,
                        ),
                        const SizedBox(width: 6),
                        Expanded(
                          child: Text(
                            needsYou > 0
                                ? s.t(
                                    '확인 필요 $needsYou건',
                                    '$needsYou need you',
                                  )
                                : s.t('확인 필요 없음', 'Nothing needs you'),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 13,
                              height: 1.2,
                              fontWeight: FontWeight.w700,
                              fontFeatures: const [
                                FontFeature.tabularFigures(),
                              ],
                              color: amberFg,
                            ),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 3),
                    Text(
                      s.t(
                        '승인·멈춤 작업이 기다리고 있습니다.',
                        'Approvals and blocked tasks are waiting.',
                      ),
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 11.5,
                        height: 1.35,
                        fontWeight: FontWeight.w500,
                        color: amberBody,
                      ),
                    ),
                    const SizedBox(height: 9),
                    Row(
                      children: [
                        Expanded(
                          child: _quickToolsSmallButton(
                            buttonKey: const ValueKey(
                              'chat-quick-tools-scan-btn',
                            ),
                            label: s.t('지금 점검', 'Scan now'),
                            isDark: isDark,
                            fg: amberFg,
                            onTap: () => run(
                              () => _triggerLiveHubBotScan(s),
                            ),
                          ),
                        ),
                        const SizedBox(width: 6),
                        Expanded(
                          child: _quickToolsSmallButton(
                            buttonKey: const ValueKey(
                              'chat-quick-tools-ops-btn',
                            ),
                            label: s.t('규칙·미션', 'Rules'),
                            isDark: isDark,
                            fg: amberFg,
                            onTap: () => run(
                              () => unawaited(
                                showHubBotOpsSheet(context, widget.controller, onOpenRoom: _openRoomFromHubBotOps),
                              ),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(12, 10, 12, 2),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    s.t('빠른 도구', 'Quick tools'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 11.5,
                      height: 1.2,
                      fontWeight: FontWeight.w700,
                      letterSpacing: 0.1,
                      color: muted,
                    ),
                  ),
                  const SizedBox(height: 6),
                  row(0),
                  const SizedBox(height: 4),
                  row(4),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(8, 2, 8, 8),
              child: Material(
                color: Colors.transparent,
                child: InkWell(
                  key: const ValueKey('chat-quick-tools-settings-btn'),
                  borderRadius: BorderRadius.circular(AppRadius.sm),
                  onTap: () => run(
                    () => unawaited(
                      showHubBotSettingsSheet(context, widget.controller),
                    ),
                  ),
                  child: Container(
                    constraints: const BoxConstraints(minHeight: 36),
                    alignment: Alignment.center,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 6,
                    ),
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Flexible(
                          child: Text(
                            s.t(
                              '알림 및 도구 설정',
                              'Alerts & tools settings',
                            ),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 12,
                              height: 1.2,
                              fontWeight: FontWeight.w700,
                              color: accent,
                            ),
                          ),
                        ),
                        const SizedBox(width: 1),
                        Icon(
                          Icons.chevron_right_rounded,
                          size: 16,
                          color: accent,
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildDegradedBanner(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required PeerInfo peer,
  }) {
    final bgColor = isDark
        ? const Color(0xFF2B2111)
        : const Color(0xFFFFFBEB);
    final accentFg = isDark ? AppColors.amber : const Color(0xFF92400E);
    final detailFg = isDark ? AppColors.darkText : const Color(0xFF78350F);
    final borderColor = accentFg.withValues(alpha: 0.42);
    final errorDetail = (peer.backendError ?? '').trim();
    final isReconnecting = widget.controller.isReconnectingPeer(peer.id);

    return Semantics(
      liveRegion: true,
      container: true,
      child: Container(
        key: const ValueKey('chat-degraded-banner'),
        width: double.infinity,
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
        decoration: BoxDecoration(
          color: bgColor,
          border: Border(bottom: BorderSide(color: borderColor, width: 0.9)),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Padding(
                  padding: const EdgeInsets.only(top: 1),
                  child: KubaiDuoIcon(
                    KubaiIconName.warning,
                    size: 16,
                    color: accentFg,
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        s.t(
                          '${peer.label} API 연결이 끊어졌습니다',
                          '${peer.label} API connection is degraded',
                        ),
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w700,
                          color: accentFg,
                        ),
                      ),
                      if (errorDetail.isNotEmpty) ...[
                        const SizedBox(height: 2),
                        Text(
                          errorDetail,
                          key: const ValueKey('chat-degraded-error-text'),
                          maxLines: 2,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 11.5,
                            height: 1.35,
                            fontWeight: FontWeight.w500,
                            color: detailFg,
                          ),
                        ),
                      ],
                    ],
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                OutlinedButton.icon(
                  key: const ValueKey('chat-degraded-probe-btn'),
                  style: OutlinedButton.styleFrom(
                    foregroundColor: accentFg,
                    side: BorderSide(color: accentFg.withValues(alpha: 0.55)),
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 8,
                    ),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                  ),
                  onPressed: isReconnecting
                      ? null
                      : () => unawaited(
                          _handleDegradedReconnect(
                            context,
                            s,
                            peer,
                            mode: 'probe',
                          ),
                        ),
                  icon: isReconnecting
                      ? SizedBox(
                          width: 14,
                          height: 14,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: accentFg,
                          ),
                        )
                      : KubaiDuoIcon(
                          KubaiIconName.refresh,
                          size: 15,
                          color: accentFg,
                        ),
                  label: Text(
                    s.t('연결 재점검', 'Probe'),
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                OutlinedButton.icon(
                  key: const ValueKey('chat-degraded-restart-btn'),
                  style: OutlinedButton.styleFrom(
                    foregroundColor: accentFg,
                    side: BorderSide(color: accentFg.withValues(alpha: 0.55)),
                    minimumSize: const Size(48, 48),
                    tapTargetSize: MaterialTapTargetSize.padded,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 12,
                      vertical: 8,
                    ),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(10),
                    ),
                  ),
                  onPressed: isReconnecting
                      ? null
                      : () => unawaited(
                          _handleDegradedReconnect(
                            context,
                            s,
                            peer,
                            mode: 'restart',
                          ),
                        ),
                  icon: KubaiDuoIcon(
                    KubaiIconName.bolt,
                    size: 15,
                    color: accentFg,
                  ),
                  label: Text(
                    s.t('브리지 재시작', 'Restart'),
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _handleDegradedReconnect(
    BuildContext context,
    AppStrings s,
    PeerInfo peer, {
    required String mode,
  }) async {
    final reqMode = mode == 'restart' ? 'restart' : 'probe';
    if (reqMode == 'restart') {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (dialogCtx) => AlertDialog(
          title: Text(s.t('브리지 재시작', 'Restart Bridge')),
          content: Text(
            s.t(
              '${peer.label} 브리지 프로세스를 재시작할까요? 약 3초 뒤 자동 복구됩니다.',
              'Restart the bridge process for ${peer.label}? It will recover automatically in ~3 seconds.',
            ),
          ),
          actions: [
            TextButton(
              style: TextButton.styleFrom(
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: () => Navigator.of(dialogCtx).pop(false),
              child: Text(s.t('취소', 'Cancel')),
            ),
            FilledButton(
              key: const ValueKey('chat-degraded-restart-confirm-btn'),
              style: FilledButton.styleFrom(
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: () => Navigator.of(dialogCtx).pop(true),
              child: Text(s.t('재시작', 'Restart')),
            ),
          ],
        ),
      );
      if (confirmed != true || !mounted) return;
    }

    final result = await widget.controller.reconnectPeer(
      peer.id,
      mode: reqMode,
    );
    if (!mounted) return;
    final via = (result.deliveredVia ?? '').trim();
    final msg = result.ok
        ? (reqMode == 'restart'
                  ? s.t('브리지 재시작을 요청했습니다', 'Bridge restart requested')
                  : s.t('연결 재점검을 요청했습니다', 'Connection probe requested')) +
              (via.isNotEmpty ? ' ($via)' : '')
        : ((result.error ?? '').trim().isNotEmpty
              ? result.error!.trim()
              : s.t('재연결 요청에 실패했습니다.', 'Reconnect request failed.'));
    ScaffoldMessenger.of(this.context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 3),
          content: Text(msg),
        ),
      );
  }

  Widget _buildSearchBar(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required ColorScheme cs,
    required List<TimelineMessage> timeline,
    required List<int> searchMatches,
    required int activeSearchIdx,
    required int leadingOffset,
    required int totalListItems,
  }) {
    final mutedFg = cs.onSurface.withValues(alpha: isDark ? 0.78 : 0.74);
    final countText = searchMatches.isEmpty
        ? '0 / 0'
        : '${activeSearchIdx + 1} / ${searchMatches.length}';
    return Container(
      key: const Key('chat-search-bar'),
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: isDark ? AppColors.chatHeaderDark : AppColors.lightCard,
        border: Border(
          bottom: BorderSide(
            color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
            width: 0.8,
          ),
        ),
      ),
      child: Row(
        children: [
          Expanded(
            child: TextField(
              key: const Key('chat-search-input'),
              controller: _searchCtrl,
              focusNode: _searchFocusNode,
              textInputAction: TextInputAction.search,
              onChanged: (val) {
                _mutate(() {
                  _searchQuery = val;
                  _searchMatchIndex = 0;
                });
                final nextMatches = _computeSearchMatches(timeline);
                if (nextMatches.isNotEmpty) {
                  _jumpToMessageId(
                    timeline[nextMatches.first].primary.id,
                    timeline,
                    leadingOffset: leadingOffset,
                    totalItems: totalListItems,
                  );
                }
              },
              onSubmitted: (_) => _stepSearchMatch(
                1,
                timeline,
                leadingOffset: leadingOffset,
                totalItems: totalListItems,
              ),
              style: const TextStyle(fontSize: 13.5),
              decoration: InputDecoration(
                isDense: true,
                hintText: s.t('대화 내용 검색…', 'Search messages…'),
                prefixIcon: Icon(
                  Icons.search_rounded,
                  size: 18,
                  color: mutedFg,
                ),
                prefixIconConstraints: const BoxConstraints(
                  minWidth: 32,
                  minHeight: 32,
                ),
                filled: true,
                fillColor: isDark
                    ? const Color(0xFF1A2230)
                    : const Color(0xFFF1F5F6),
                contentPadding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 8,
                ),
                border: OutlineInputBorder(
                  borderRadius: BorderRadius.circular(10),
                  borderSide: BorderSide.none,
                ),
              ),
            ),
          ),
          const SizedBox(width: 6),
          Text(
            countText,
            key: const Key('chat-search-count'),
            style: TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w600,
              color: mutedFg,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
          Semantics(
            button: true,
            label: s.t('이전 검색 결과', 'Previous match'),
            child: IconButton(
              key: const Key('chat-search-prev'),
              tooltip: s.t('이전 결과', 'Previous match'),
              visualDensity: VisualDensity.compact,
              padding: const EdgeInsets.all(4),
              constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
              icon: const Icon(Icons.keyboard_arrow_up_rounded, size: 20),
              onPressed: searchMatches.isEmpty
                  ? null
                  : () => _stepSearchMatch(
                      -1,
                      timeline,
                      leadingOffset: leadingOffset,
                      totalItems: totalListItems,
                    ),
            ),
          ),
          Semantics(
            button: true,
            label: s.t('다음 검색 결과', 'Next match'),
            child: IconButton(
              key: const Key('chat-search-next'),
              tooltip: s.t('다음 결과', 'Next match'),
              visualDensity: VisualDensity.compact,
              padding: const EdgeInsets.all(4),
              constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
              icon: const Icon(Icons.keyboard_arrow_down_rounded, size: 20),
              onPressed: searchMatches.isEmpty
                  ? null
                  : () => _stepSearchMatch(
                      1,
                      timeline,
                      leadingOffset: leadingOffset,
                      totalItems: totalListItems,
                    ),
            ),
          ),
          Semantics(
            button: true,
            label: s.t('검색 닫기', 'Close search'),
            child: IconButton(
              key: const Key('chat-search-close'),
              tooltip: s.t('검색 닫기', 'Close search'),
              visualDensity: VisualDensity.compact,
              padding: const EdgeInsets.all(4),
              constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
              icon: const Icon(Icons.close_rounded, size: 18),
              onPressed: _closeSearch,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildOptimisticBubble(
    BuildContext context, {
    required AppStrings s,
    required _OptimisticMessage opt,
    required bool isDark,
  }) {
    final isFailed = opt.status == _OptimisticSendStatus.failed;
    final bubbleBg = isDark ? AppColors.myBubbleDark : AppColors.myBubbleLight;
    final bubbleFg = isDark
        ? AppColors.myBubbleTextDark
        : AppColors.myBubbleText;
    final statusColor = isFailed
        ? (isDark ? const Color(0xFFFDA4AF) : const Color(0xFFBE123C))
        : (isDark ? const Color(0xFFA9B8CF) : const Color(0xFF334948));

    return Padding(
      key: ValueKey('optimistic-msg-${opt.localId}'),
      padding: const EdgeInsets.only(top: 8.5, bottom: 2),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.end,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.end,
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              Padding(
                padding: const EdgeInsets.only(right: 6, bottom: 2),
                child: isFailed
                    ? Icon(Icons.error_outline_rounded, size: 15, color: statusColor)
                    : SizedBox(
                        width: 12,
                        height: 12,
                        child: CircularProgressIndicator(
                          strokeWidth: 1.8,
                          color: statusColor,
                        ),
                      ),
              ),
              Flexible(
                child: Opacity(
                  opacity: isFailed ? 0.92 : 0.78,
                  child: Container(
                    constraints: BoxConstraints(
                      maxWidth: MediaQuery.sizeOf(context).width * 0.78,
                    ),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 11.5,
                      vertical: 8,
                    ),
                    decoration: BoxDecoration(
                      color: bubbleBg,
                      border: isFailed
                          ? Border.all(
                              color: isDark
                                  ? const Color(0xFFFDA4AF)
                                  : const Color(0xFFBE123C),
                              width: 1.4,
                            )
                          : null,
                      borderRadius: const BorderRadius.only(
                        topLeft: _kBubbleRadius,
                        topRight: _kBubbleTailRadius,
                        bottomLeft: _kBubbleRadius,
                        bottomRight: _kBubbleRadius,
                      ),
                    ),
                    child: Text(
                      opt.text,
                      style: TextStyle(
                        fontSize: 13.5,
                        height: 1.44,
                        color: bubbleFg,
                      ),
                    ),
                  ),
                ),
              ),
            ],
          ),
          if (isFailed && (opt.errorText ?? '').trim().isNotEmpty)
            Padding(
              padding: const EdgeInsets.only(top: 3, right: 2),
              child: Text(
                opt.errorText!.trim(),
                key: ValueKey('optimistic-reason-${opt.localId}'),
                textAlign: TextAlign.end,
                maxLines: 3,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 11, color: statusColor),
              ),
            ),
          Padding(
            padding: const EdgeInsets.only(top: 3, right: 2),
            child: isFailed
                ? Wrap(
                    alignment: WrapAlignment.end,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    spacing: 4,
                    runSpacing: 2,
                    children: [
                      Text(
                        s.t('전송 실패', 'Failed to send'),
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w700,
                          color: statusColor,
                        ),
                      ),
                      TextButton.icon(
                        key: ValueKey('optimistic-retry-${opt.localId}'),
                        style: TextButton.styleFrom(
                          foregroundColor: isDark
                              ? AppColors.teal
                              : const Color(0xFF0D5C55),
                          visualDensity: VisualDensity.compact,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 2,
                          ),
                          minimumSize: const Size(0, 28),
                          tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                        ),
                        onPressed: () =>
                            unawaited(_retryOptimisticMessage(opt)),
                        icon: const Icon(Icons.refresh_rounded, size: 14),
                        label: Text(
                          s.t('재시도', 'Retry'),
                          style: const TextStyle(
                            fontSize: 11.5,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                      TextButton.icon(
                        key: ValueKey('optimistic-discard-${opt.localId}'),
                        style: TextButton.styleFrom(
                          foregroundColor: statusColor,
                          visualDensity: VisualDensity.compact,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 2,
                          ),
                          minimumSize: const Size(0, 28),
                          tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                        ),
                        onPressed: () => _discardOptimisticMessage(opt),
                        icon: const Icon(
                          Icons.delete_outline_rounded,
                          size: 14,
                        ),
                        label: Text(
                          s.t('삭제', 'Discard'),
                          style: const TextStyle(
                            fontSize: 11.5,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                    ],
                  )
                : Text(
                    s.t('전송 중…', 'Sending…'),
                    style: TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w600,
                      color: statusColor,
                    ),
                  ),
          ),
        ],
      ),
    );
  }

  Future<void> _toggleHiddenTaskRoom(AppStrings s) async {
    final roomId = widget.roomId;
    final wasHidden = widget.controller.isTaskRoomHidden(roomId);
    if (wasHidden) {
      await widget.controller.restoreTaskRoom(roomId);
    } else {
      await widget.controller.hideTaskRoom(roomId);
    }
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            wasHidden
                ? s.t(
                    '이 업무방을 목록에 다시 표시합니다.',
                    'Showing this task room in the list again.',
                  )
                : s.t(
                    '이 업무방을 목록에서 숨겼습니다.',
                    'Hid this task room from the list.',
                  ),
          ),
        ),
      );
  }

  /// One-tap completion for `task:<id>` topic rooms: marks the task
  /// `done` (or reopens it as `in_progress`) through the hub SSOT
  /// (`PATCH /api/tasks/:id`, which atomically updates `tasks` and the
  /// linked `chat_rooms` entry). `taskId` may come from
  /// `taskForRoom(roomId)` or from `parseTaskRoomId(roomId)` fallback.
  Future<void> _toggleTaskRoomCompletion(
    int taskId, {
    required bool markDone,
    required AppStrings s,
  }) async {
    if (_taskConfirmBusy) return;
    _mutate(() => _taskConfirmBusy = true);
    try {
      await widget.controller.updateTaskStatus(
        taskId,
        markDone ? 'done' : 'in_progress',
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              markDone
                  ? s.t(
                      '#$taskId 업무를 완료 처리했습니다.',
                      'Marked task #$taskId as done.',
                    )
                  : s.t(
                      '#$taskId 업무를 다시 열었습니다.',
                      'Reopened task #$taskId.',
                    ),
            ),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      final detail = e.toString();
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 3),
            content: Text(
              s.t(
                '업무 상태 변경에 실패했습니다. $detail',
                'Failed to change task status. $detail',
              ),
            ),
          ),
        );
    } finally {
      if (mounted) _mutate(() => _taskConfirmBusy = false);
    }
  }

  PreferredSizeWidget _buildSelectionAppBar({
    required AppStrings s,
    required bool isDark,
    required List<TimelineMessage> timeline,
    required List<TimelineMessage> selectedItems,
  }) {
    final allSelected =
        timeline.isNotEmpty && selectedItems.length == timeline.length;
    final headerBg = isDark
        ? AppColors.chatHeaderDark
        : AppColors.chatHeaderLight;
    final titleFg = isDark ? AppColors.darkText : AppColors.lightText;
    final actionFg = isDark ? AppColors.teal : const Color(0xFF0A4F48);
    return AppBar(
      key: const Key('chat-multiselect-appbar'),
      backgroundColor: headerBg,
      foregroundColor: titleFg,
      leading: Semantics(
        button: true,
        label: s.t('선택 취소', 'Cancel selection'),
        child: IconButton(
          key: const Key('chat-multiselect-cancel'),
          tooltip: s.t('선택 취소', 'Cancel'),
          visualDensity: VisualDensity.standard,
          constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
          style: IconButton.styleFrom(minimumSize: const Size(48, 48)),
          icon: Icon(Icons.close_rounded, color: titleFg),
          onPressed: _exitSelectionMode,
        ),
      ),
      title: Text(
        s.t(
          '${selectedItems.length}개 선택됨',
          '${selectedItems.length} selected',
        ),
        key: const Key('chat-multiselect-count'),
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          fontSize: 16,
          fontWeight: FontWeight.w700,
          color: titleFg,
          fontFeatures: const [FontFeature.tabularFigures()],
        ),
      ),
      actions: [
        Semantics(
          button: true,
          label: allSelected
              ? s.t('전체 선택 해제', 'Clear selection')
              : s.t('전체 선택', 'Select all'),
          child: Tooltip(
            message: allSelected
                ? s.t('전체 선택 해제', 'Clear selection')
                : s.t('전체 선택', 'Select all'),
            child: TextButton(
              key: const Key('chat-multiselect-select-all'),
              style: TextButton.styleFrom(
                foregroundColor: actionFg,
                minimumSize: const Size(48, 48),
                visualDensity: VisualDensity.standard,
                tapTargetSize: MaterialTapTargetSize.padded,
                padding: const EdgeInsets.symmetric(horizontal: 10),
              ),
              onPressed: timeline.isEmpty
                  ? null
                  : () => _toggleSelectAll(timeline),
              child: Text(
                allSelected ? s.t('해제', 'Clear') : s.t('전체 선택', 'Select All'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
          ),
        ),
      ],
      bottom: PreferredSize(
        preferredSize: const Size.fromHeight(0.6),
        child: Container(
          height: 0.6,
          color: isDark
              ? Colors.white.withValues(alpha: 0.08)
              : Colors.black.withValues(alpha: 0.08),
        ),
      ),
    );
  }

  Widget _buildBatchActionButton({
    required Key key,
    required IconData icon,
    required String label,
    required String tooltip,
    required Color activeColor,
    required Color disabledColor,
    required bool enabled,
    required VoidCallback onPressed,
  }) {
    final fg = enabled ? activeColor : disabledColor;
    return Semantics(
      button: true,
      enabled: enabled,
      label: tooltip,
      child: Tooltip(
        message: tooltip,
        child: Material(
          color: Colors.transparent,
          child: InkWell(
            key: key,
            borderRadius: BorderRadius.circular(12),
            onTap: enabled ? onPressed : null,
            child: ConstrainedBox(
              constraints: const BoxConstraints(minWidth: 48, minHeight: 52),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 4, vertical: 6),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Icon(icon, size: 20, color: fg),
                    const SizedBox(height: 2),
                    Text(
                      label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w700,
                        color: fg,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildMultiSelectBar({
    required AppStrings s,
    required bool isDark,
    required List<TimelineMessage> selectedItems,
  }) {
    final hasSelection = selectedItems.isNotEmpty;
    final allSelectedStarred =
        hasSelection && selectedItems.every(_isTimelineItemStarred);
    final barBg = isDark ? AppColors.darkChrome : AppColors.lightCard;
    final primaryFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final starFg = isDark ? AppColors.amber : AppColors.amberLightText;
    final disabledFg = isDark ? AppColors.darkMuted : AppColors.lightMuted;

    return SafeArea(
      top: false,
      child: Container(
        key: const Key('chat-multiselect-bar'),
        width: double.infinity,
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
        decoration: BoxDecoration(
          color: barBg,
          border: Border(
            top: BorderSide(
              color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
            ),
          ),
        ),
        child: Row(
          children: [
            Expanded(
              child: _buildBatchActionButton(
                key: const Key('chat-multiselect-copy'),
                icon: Icons.copy_rounded,
                label: s.t('복사', 'Copy'),
                tooltip: s.t('선택한 메시지 복사', 'Copy selected messages'),
                activeColor: primaryFg,
                disabledColor: disabledFg,
                enabled: hasSelection,
                onPressed: () =>
                    unawaited(_batchCopySelected(s, selectedItems)),
              ),
            ),
            const SizedBox(width: 4),
            Expanded(
              child: _buildBatchActionButton(
                key: const Key('chat-multiselect-star'),
                icon: allSelectedStarred
                    ? Icons.star_rounded
                    : Icons.star_outline_rounded,
                label: allSelectedStarred
                    ? s.t('해제', 'Unstar')
                    : s.t('즐겨찾기', 'Star'),
                tooltip: allSelectedStarred
                    ? s.t('선택한 메시지 즐겨찾기 해제', 'Unstar selected messages')
                    : s.t('선택한 메시지 즐겨찾기', 'Star selected messages'),
                activeColor: starFg,
                disabledColor: disabledFg,
                enabled: hasSelection,
                onPressed: () =>
                    unawaited(_batchToggleStarSelected(s, selectedItems)),
              ),
            ),
            const SizedBox(width: 4),
            Expanded(
              child: _buildBatchActionButton(
                key: const Key('chat-multiselect-task'),
                icon: Icons.push_pin_outlined,
                label: s.t('업무 등록', 'Create Task'),
                tooltip: s.t(
                  '선택한 메시지로 업무 등록',
                  'Create task from selected messages',
                ),
                activeColor: primaryFg,
                disabledColor: disabledFg,
                enabled: hasSelection,
                onPressed: () =>
                    unawaited(_batchCreateTaskFromSelected(s, selectedItems)),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
