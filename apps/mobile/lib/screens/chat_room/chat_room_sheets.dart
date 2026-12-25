part of '../chat_room_screen.dart';

class _TypingIndicatorRow extends StatefulWidget {
  const _TypingIndicatorRow({
    super.key,
    required this.s,
    required this.status,
    required this.monogram,
  });

  final AppStrings s;
  final TypingPeerStatus status;
  final String monogram;

  @override
  State<_TypingIndicatorRow> createState() => _TypingIndicatorRowState();
}

class _TypingIndicatorRowState extends State<_TypingIndicatorRow> {
  Timer? _tick;

  @override
  void initState() {
    super.initState();
    _tick = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _tick?.cancel();
    super.dispose();
  }

  String _formatElapsed(DateTime? since) {
    if (since == null) return '';
    final sec = DateTime.now().difference(since).inSeconds;
    if (sec < 3) return '';
    if (sec < 60) return widget.s.t('$sec초', '${sec}s');
    final min = sec ~/ 60;
    final rem = sec % 60;
    return rem > 0
        ? widget.s.t('$min분 $rem초', '${min}m ${rem}s')
        : widget.s.t('$min분', '${min}m');
  }

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final tp = widget.status;
    final peerAccent = AppColors.avatarColorFor(tp.peer.id);
    final phaseColor = switch (tp.phase) {
      'waiting' => isDark ? AppColors.amber : const Color(0xFFB45309),
      'queued' => isDark ? AppColors.amber : const Color(0xFFB45309),
      'working' => isDark ? AppColors.cyan : const Color(0xFF0369A1),
      _ => isDark ? AppColors.teal : const Color(0xFF0F766E),
    };
    final elapsed = _formatElapsed(tp.since);

    return Padding(
      padding: const EdgeInsets.only(top: 10, bottom: 2),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (!tp.peer.isHuman)
            BotAvatarWidget(
              peer: tp.peer,
              size: 34,
              slimeState: BotSlimeState.busy,
              fallbackMonogram: widget.monogram,
            )
          else
            Container(
              width: 34,
              height: 34,
              decoration: BoxDecoration(
                color: peerAccent.withValues(alpha: isDark ? 0.22 : 0.14),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: peerAccent.withValues(alpha: 0.5)),
              ),
              alignment: Alignment.center,
              child: Text(
                widget.monogram,
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w700,
                  color: isDark ? AppColors.darkText : peerAccent,
                ),
              ),
            ),
          const SizedBox(width: 8),
          Flexible(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Padding(
                  padding: const EdgeInsets.only(left: 2, bottom: 4),
                  child: Text(
                    tp.name,
                    style: TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w600,
                      color: isDark
                          ? AppColors.darkSoft
                          : const Color(0xFF334155),
                    ),
                  ),
                ),
                Row(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.end,
                  children: [
                    Flexible(
                      child: Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 12,
                          vertical: 9,
                        ),
                        decoration: BoxDecoration(
                          color: isDark
                              ? AppColors.peerBubbleDark
                              : AppColors.peerBubbleLight,
                          borderRadius: const BorderRadius.only(
                            topLeft: _kBubbleTailRadius,
                            topRight: _kBubbleRadius,
                            bottomLeft: _kBubbleRadius,
                            bottomRight: _kBubbleRadius,
                          ),
                          border: Border.all(
                            color: phaseColor.withValues(alpha: 0.45),
                          ),
                        ),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            TypingDots(color: phaseColor, size: 5),
                            const SizedBox(width: 8),
                            Flexible(
                              child: Text(
                                tp.label,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 13,
                                  fontWeight: FontWeight.w600,
                                  color: phaseColor,
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                    if (elapsed.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(left: 6, bottom: 2),
                        child: Text(
                          elapsed,
                          style: TextStyle(
                            fontSize: 10,
                            color: cs.onSurface.withValues(
                              alpha: isDark ? 0.76 : 0.74,
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _LiveWorkItem {
  const _LiveWorkItem({
    required this.key,
    required this.name,
    required this.activity,
    required this.detail,
    this.updatedAt,
    this.isSubAgent = false,
    this.hostLabel = '',
  });

  final String key;
  final String name;
  final String activity; // 'working' | 'waiting'
  final String detail;
  final DateTime? updatedAt;
  final bool isSubAgent;
  final String hostLabel;
  bool get isWaiting => activity == 'waiting';
}

List<_LiveWorkItem> _collectLiveWorkItems(
  HubController controller,
  List<PeerInfo> members,
) {
  final items = <_LiveWorkItem>[];
  final seenAgentKeys = <String>{};
  final hostIds = <String>{};
  final memberAgentKeys = <String>{};

  for (final bot in members) {
    if (!bot.isOnline || bot.muted) continue;
    final hid = bot.hostId?.trim() ?? '';
    final aid = bot.agentId?.trim() ?? '';
    if (hid.isNotEmpty) {
      hostIds.add(hid);
      if (aid.isNotEmpty) {
        memberAgentKeys.add('$hid:id:${aid.toLowerCase()}');
      }
    }
    if (bot.isHost) {
      hostIds.add(bot.id);
    }
    if (bot.isWorking || bot.isWaiting) {
      final act = bot.isWaiting ? 'waiting' : 'working';
      DateTime? since;
      final rawTs = bot.activityUpdatedAt?.trim() ?? '';
      if (rawTs.isNotEmpty) {
        since = DateTime.tryParse(rawTs)?.toLocal();
      }
      items.add(
        _LiveWorkItem(
          key: 'peer:${bot.id}',
          name: bot.label,
          activity: act,
          detail: bot.activityDetail.trim(),
          updatedAt: since,
        ),
      );
      if (hid.isNotEmpty) {
        if (aid.isNotEmpty) {
          seenAgentKeys.add('$hid:id:${aid.toLowerCase()}');
        }
        final lbl = bot.label.trim().toLowerCase();
        if (lbl.isNotEmpty) {
          seenAgentKeys.add('$hid:name:$lbl');
        }
      }
    }
  }

  final live = controller.connectionState == HubConnectionState.live;
  for (final hid in live ? hostIds : const <String>{}) {
    final host = controller.peerById(hid);
    if (host == null || !host.isOnline || host.muted) continue;
    for (final meta in host.hostAgents.values) {
      final act = meta.activity.trim().toLowerCase();
      if (act != 'working' && act != 'waiting') continue;
      final aid = meta.id.trim();
      final aname = meta.name.trim().isNotEmpty ? meta.name.trim() : aid;
      if (aid.isEmpty && aname.isEmpty) continue;
      final idKey = aid.isNotEmpty ? '$hid:id:${aid.toLowerCase()}' : '';
      final nameKey = aname.isNotEmpty
          ? '$hid:name:${aname.toLowerCase()}'
          : '';
      if ((idKey.isNotEmpty && seenAgentKeys.contains(idKey)) ||
          (nameKey.isNotEmpty && seenAgentKeys.contains(nameKey))) {
        continue;
      }
      if (idKey.isNotEmpty) seenAgentKeys.add(idKey);
      if (nameKey.isNotEmpty) seenAgentKeys.add(nameKey);
      DateTime? since;
      final rawTs = meta.activityUpdatedAt?.trim() ?? '';
      if (rawTs.isNotEmpty) {
        since = DateTime.tryParse(rawTs)?.toLocal();
      }
      final isSub = idKey.isEmpty || !memberAgentKeys.contains(idKey);
      items.add(
        _LiveWorkItem(
          key: 'agent:$hid:${aid.isNotEmpty ? aid : aname}',
          name: aname,
          activity: act,
          detail: meta.activityDetail.trim(),
          updatedAt: since,
          isSubAgent: isSub,
          hostLabel: host.label,
        ),
      );
    }
  }

  items.sort((a, b) {
    final wa = a.isWaiting ? 0 : 1;
    final wb = b.isWaiting ? 0 : 1;
    if (wa != wb) return wa.compareTo(wb);
    final sa = a.isSubAgent ? 1 : 0;
    final sb = b.isSubAgent ? 1 : 0;
    if (sa != sb) return sa.compareTo(sb);
    final ta = a.updatedAt?.millisecondsSinceEpoch ?? 0x7fffffffffffffff;
    final tb = b.updatedAt?.millisecondsSinceEpoch ?? 0x7fffffffffffffff;
    return ta.compareTo(tb);
  });

  return items;
}

String _formatWorkMmSs(DateTime? since) {
  if (since == null) return '';
  final rawSec = DateTime.now().difference(since).inSeconds;
  final sec = rawSec < 0 ? 0 : rawSec;
  final h = sec ~/ 3600;
  final m = (sec % 3600) ~/ 60;
  final s = sec % 60;
  final mm = m.toString().padLeft(2, '0');
  final ss = s.toString().padLeft(2, '0');
  return h > 0 ? '$h:$mm:$ss' : '$mm:$ss';
}

class _LiveWorkStatusBar extends StatefulWidget {
  const _LiveWorkStatusBar({
    required this.controller,
    required this.roomId,
    required this.members,
    this.interrupting = false,
    this.onInterrupt,
  });

  final HubController controller;
  final String roomId;
  final List<PeerInfo> members;
  final bool interrupting;
  final VoidCallback? onInterrupt;

  @override
  State<_LiveWorkStatusBar> createState() => _LiveWorkStatusBarState();
}

class _LiveWorkStatusBarState extends State<_LiveWorkStatusBar>
    with SingleTickerProviderStateMixin {
  Timer? _tick;
  late final AnimationController _pulseCtrl;

  @override
  void initState() {
    super.initState();
    _pulseCtrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1200),
    );
    _syncTimers(
      _collectLiveWorkItems(widget.controller, widget.members).isNotEmpty,
    );
  }

  @override
  void didUpdateWidget(covariant _LiveWorkStatusBar oldWidget) {
    super.didUpdateWidget(oldWidget);
    _syncTimers(
      _collectLiveWorkItems(widget.controller, widget.members).isNotEmpty,
    );
  }

  void _syncTimers(bool active) {
    if (active) {
      _tick ??= Timer.periodic(const Duration(seconds: 1), (_) {
        if (mounted) setState(() {});
      });
      if (!_pulseCtrl.isAnimating) {
        _pulseCtrl.repeat(reverse: true);
      }
    } else {
      _tick?.cancel();
      _tick = null;
      if (_pulseCtrl.isAnimating) {
        _pulseCtrl.stop();
      }
    }
  }

  @override
  void dispose() {
    _tick?.cancel();
    _pulseCtrl.dispose();
    super.dispose();
  }

  Future<void> _openDetailSheet(BuildContext context) async {
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (_) => _LiveWorkDetailSheet(
        controller: widget.controller,
        roomId: widget.roomId,
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final items = _collectLiveWorkItems(widget.controller, widget.members);
    if (items.isEmpty) {
      return const SizedBox.shrink();
    }

    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final s = AppStrings.of(context, widget.controller);
    final primary = items.first;
    final isWaiting = primary.isWaiting;
    final accent = isWaiting
        ? AppColors.amber
        : (isDark ? AppColors.teal : AppColors.lightTeal);
    final surface = isDark ? AppColors.docSurfaceDark : Colors.white;
    final hairline = isDark
        ? AppColors.docHairlineDark
        : AppColors.docHairlineLight;
    final elapsed = _formatWorkMmSs(primary.updatedAt);
    final detailBody = primary.detail.isNotEmpty
        ? primary.detail
        : (isWaiting
              ? s.t('승인/입력 대기 중…', 'Awaiting approval/input…')
              : s.t('처리 중…', 'Processing…'));

    return Material(
      key: const ValueKey('chat-work-status-bar'),
      color: surface,
      child: InkWell(
        onTap: () => _openDetailSheet(context),
        child: Container(
          width: double.infinity,
          padding: const EdgeInsets.fromLTRB(12, 7, 8, 7),
          decoration: BoxDecoration(
            border: Border(top: BorderSide(color: hairline, width: 0.9)),
            boxShadow: [
              BoxShadow(
                color: Colors.black.withValues(alpha: isDark ? 0.30 : 0.05),
                blurRadius: 10,
                offset: const Offset(0, -2),
              ),
            ],
          ),
          child: Row(
            children: [
              SizedBox(
                width: 17,
                height: 17,
                child: CircularProgressIndicator(
                  strokeWidth: 2.2,
                  valueColor: AlwaysStoppedAnimation<Color>(accent),
                  backgroundColor: accent.withValues(alpha: 0.18),
                ),
              ),
              const SizedBox(width: 9),
              Expanded(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Flexible(
                          child: Text(
                            '${primary.name} ${isWaiting ? s.t('승인 대기', 'Waiting') : s.t('작업 중', 'Working')}',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 12.5,
                              fontWeight: FontWeight.w700,
                              height: 1.25,
                              letterSpacing: -0.15,
                              color: isWaiting
                                  ? (isDark
                                        ? const Color(0xFFFDE68A)
                                        : const Color(0xFF92400E))
                                  : (isDark
                                        ? AppColors.docBlue
                                        : const Color(0xFF1D4ED8)),
                            ),
                          ),
                        ),
                        if (items.length > 1) ...[
                          const SizedBox(width: 5),
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 5,
                              vertical: 1,
                            ),
                            decoration: BoxDecoration(
                              color: accent.withValues(alpha: 0.16),
                              borderRadius: BorderRadius.circular(999),
                            ),
                            child: Text(
                              '+${items.length - 1}',
                              style: TextStyle(
                                fontSize: 10,
                                fontWeight: FontWeight.w800,
                                height: 1.15,
                                color: accent,
                              ),
                            ),
                          ),
                        ],
                      ],
                    ),
                    const SizedBox(height: 2),
                    Text(
                      detailBody,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 11.5,
                        height: 1.25,
                        fontWeight: FontWeight.w500,
                        color: cs.onSurface.withValues(alpha: 0.66),
                      ),
                    ),
                  ],
                ),
              ),
              if (elapsed.isNotEmpty) ...[
                const SizedBox(width: 8),
                Text(
                  elapsed,
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    height: 1.2,
                    fontFeatures: const [FontFeature.tabularFigures()],
                    color: cs.onSurface.withValues(alpha: 0.58),
                  ),
                ),
              ],
              if (widget.onInterrupt != null) ...[
                const SizedBox(width: 8),
                Material(
                  color: AppColors.rose.withValues(alpha: isDark ? 0.16 : 0.08),
                  borderRadius: BorderRadius.circular(999),
                  child: InkWell(
                    key: const ValueKey('chat-interrupt-bot-btn'),
                    borderRadius: BorderRadius.circular(999),
                    onTap: widget.interrupting ? null : widget.onInterrupt,
                    child: Container(
                      constraints: const BoxConstraints(minHeight: 30),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 9,
                        vertical: 5,
                      ),
                      decoration: BoxDecoration(
                        borderRadius: BorderRadius.circular(999),
                        border: Border.all(
                          color: AppColors.rose.withValues(
                            alpha: isDark ? 0.55 : 0.42,
                          ),
                        ),
                      ),
                      child: Text(
                        s.t('■ 중지', '■ Stop'),
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w700,
                          height: 1.15,
                          color: isDark
                              ? const Color(0xFFFDA4AF)
                              : const Color(0xFFBE123C),
                        ),
                      ),
                    ),
                  ),
                ),
              ],
              const SizedBox(width: 2),
              Icon(
                Icons.chevron_right_rounded,
                size: 15,
                color: cs.onSurface.withValues(alpha: 0.4),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _LiveWorkDetailSheet extends StatefulWidget {
  const _LiveWorkDetailSheet({required this.controller, required this.roomId});

  final HubController controller;
  final String roomId;

  @override
  State<_LiveWorkDetailSheet> createState() => _LiveWorkDetailSheetState();
}

class _LiveWorkDetailSheetState extends State<_LiveWorkDetailSheet> {
  Timer? _tick;

  List<_LiveWorkItem> get _liveItems => _collectLiveWorkItems(
    widget.controller,
    widget.controller.roomMembers(widget.roomId),
  );

  @override
  void initState() {
    super.initState();
    widget.controller.addListener(_onChanged);
    _syncTick();
  }

  @override
  void dispose() {
    _tick?.cancel();
    widget.controller.removeListener(_onChanged);
    super.dispose();
  }

  void _onChanged() {
    if (!mounted) return;
    _syncTick();
    setState(() {});
  }

  /// Battery gate: the 1-second refresh timer only runs while at least one
  /// active/running live work item is in the sheet; it cancels as soon as
  /// the sheet empties and restarts when new work arrives.
  void _syncTick() {
    if (_liveItems.isNotEmpty) {
      _tick ??= Timer.periodic(const Duration(seconds: 1), (_) {
        if (mounted) setState(() {});
      });
    } else {
      _tick?.cancel();
      _tick = null;
    }
  }

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final s = AppStrings.of(context, widget.controller);
    final items = _liveItems;

    return SafeArea(
      child: Container(
        key: const ValueKey('chat-work-detail-sheet'),
        constraints: BoxConstraints(
          maxHeight: MediaQuery.of(context).size.height * 0.72,
        ),
        clipBehavior: Clip.antiAlias,
        decoration: BoxDecoration(
          color: isDark ? AppColors.darkPanel : AppColors.lightCard,
          borderRadius: const BorderRadius.vertical(
            top: Radius.circular(AppRadius.sheet),
          ),
          border: Border(
            top: BorderSide(
              color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
            ),
          ),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(height: 10),
            Container(
              width: 38,
              height: 4,
              decoration: BoxDecoration(
                color: cs.onSurface.withValues(alpha: 0.2),
                borderRadius: BorderRadius.circular(999),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 12, 12, 10),
              child: Row(
                children: [
                  Text(
                    s.t('실시간 작업 현황', 'Live Activity'),
                    style: const TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(width: 8),
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 2,
                    ),
                    decoration: BoxDecoration(
                      color: (isDark ? AppColors.teal : AppColors.lightTeal)
                          .withValues(alpha: 0.16),
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text(
                      s.t('${items.length}건', '${items.length}'),
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w700,
                        color: isDark ? AppColors.teal : AppColors.lightTeal,
                      ),
                    ),
                  ),
                  const Spacer(),
                  IconButton(
                    icon: const Icon(Icons.close, size: 20),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                ],
              ),
            ),
            Divider(
              height: 1,
              color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
            ),
            if (items.isEmpty)
              Padding(
                padding: const EdgeInsets.all(24),
                child: Text(
                  s.t('현재 진행 중인 작업이 없습니다.', 'No active work right now.'),
                  style: TextStyle(
                    fontSize: 13,
                    color: cs.onSurface.withValues(alpha: 0.6),
                  ),
                ),
              )
            else
              Flexible(
                child: ListView.separated(
                  shrinkWrap: true,
                  padding: const EdgeInsets.fromLTRB(16, 12, 16, 18),
                  itemCount: items.length,
                  separatorBuilder: (_, _) => const SizedBox(height: 10),
                  itemBuilder: (context, idx) {
                    final item = items[idx];
                    final isWaiting = item.isWaiting;
                    final accent = isWaiting
                        ? AppColors.amber
                        : (isDark ? AppColors.teal : AppColors.lightTeal);
                    final elapsed = _formatWorkMmSs(item.updatedAt);
                    final detailText = item.detail.isNotEmpty
                        ? item.detail
                        : (isWaiting
                              ? s.t('승인/입력 대기 중…', 'Awaiting approval/input…')
                              : s.t('진행 중인 작업 처리 중…', 'Processing task…'));
                    return Container(
                      padding: const EdgeInsets.all(12),
                      decoration: BoxDecoration(
                        color: isDark
                            ? AppColors.darkCard
                            : const Color(0xFFF8FAFC),
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(
                          color: accent.withValues(alpha: 0.35),
                        ),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            children: [
                              Container(
                                width: 8,
                                height: 8,
                                decoration: BoxDecoration(
                                  color: accent,
                                  shape: BoxShape.circle,
                                ),
                              ),
                              const SizedBox(width: 7),
                              Expanded(
                                child: Text(
                                  item.name,
                                  style: const TextStyle(
                                    fontSize: 13.5,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                              ),
                              if (item.isSubAgent) ...[
                                Container(
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: 6,
                                    vertical: 2,
                                  ),
                                  decoration: BoxDecoration(
                                    color: cs.onSurface.withValues(alpha: 0.08),
                                    borderRadius: BorderRadius.circular(6),
                                  ),
                                  child: Text(
                                    item.hostLabel.isNotEmpty
                                        ? s.t(
                                            '서브 · ${item.hostLabel}',
                                            'Sub · ${item.hostLabel}',
                                          )
                                        : s.t('서브 에이전트', 'Sub-agent'),
                                    style: TextStyle(
                                      fontSize: 10,
                                      fontWeight: FontWeight.w600,
                                      color: cs.onSurface.withValues(
                                        alpha: 0.72,
                                      ),
                                    ),
                                  ),
                                ),
                                const SizedBox(width: 6),
                              ],
                              Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 7,
                                  vertical: 2,
                                ),
                                decoration: BoxDecoration(
                                  color: accent.withValues(alpha: 0.16),
                                  borderRadius: BorderRadius.circular(999),
                                ),
                                child: Text(
                                  isWaiting
                                      ? s.t('승인 대기', 'Waiting')
                                      : s.t('작업 중', 'Working'),
                                  style: TextStyle(
                                    fontSize: 10.5,
                                    fontWeight: FontWeight.w700,
                                    color: accent,
                                  ),
                                ),
                              ),
                              if (elapsed.isNotEmpty) ...[
                                const SizedBox(width: 6),
                                Text(
                                  elapsed,
                                  style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.w600,
                                    fontFeatures: const [
                                      FontFeature.tabularFigures(),
                                    ],
                                    color: cs.onSurface.withValues(alpha: 0.58),
                                  ),
                                ),
                              ],
                            ],
                          ),
                          const SizedBox(height: 6),
                          Padding(
                            padding: const EdgeInsets.only(left: 15),
                            child: Text(
                              detailText,
                              style: TextStyle(
                                fontSize: 12.5,
                                height: 1.4,
                                color: cs.onSurface.withValues(alpha: 0.84),
                              ),
                            ),
                          ),
                        ],
                      ),
                    );
                  },
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _MentionCandidate {
  const _MentionCandidate({
    this.peer,
    this.isAll = false,
    required this.label,
    required this.subtitle,
  });

  final PeerInfo? peer;
  final bool isAll;
  final String label;
  final String subtitle;
}

class _BubbleTailPainter extends CustomPainter {
  const _BubbleTailPainter({required this.color, required this.isRight});

  final Color color;
  final bool isRight;

  @override
  void paint(Canvas canvas, Size size) {
    final paint = Paint()
      ..color = color
      ..style = PaintingStyle.fill;
    final path = Path();
    if (isRight) {
      path.moveTo(0, 0);
      path.lineTo(size.width, 0);
      path.quadraticBezierTo(
        size.width * 0.35,
        size.height * 0.35,
        0,
        size.height,
      );
      path.close();
    } else {
      path.moveTo(size.width, 0);
      path.lineTo(0, 0);
      path.quadraticBezierTo(
        size.width * 0.65,
        size.height * 0.35,
        size.width,
        size.height,
      );
      path.close();
    }
    canvas.drawPath(path, paint);
  }

  @override
  bool shouldRepaint(_BubbleTailPainter oldDelegate) =>
      oldDelegate.color != color || oldDelegate.isRight != isRight;
}

class _RoomGoalDialog extends StatefulWidget {
  const _RoomGoalDialog({
    required this.initialGoal,
    required this.title,
    required this.labelText,
    required this.hintText,
    required this.cancelLabel,
    required this.clearLabel,
    required this.saveLabel,
  });

  final String initialGoal;
  final String title;
  final String labelText;
  final String hintText;
  final String cancelLabel;
  final String clearLabel;
  final String saveLabel;

  @override
  State<_RoomGoalDialog> createState() => _RoomGoalDialogState();
}

class _RoomGoalDialogState extends State<_RoomGoalDialog> {
  late final TextEditingController _goalCtrl;

  @override
  void initState() {
    super.initState();
    _goalCtrl = TextEditingController(text: widget.initialGoal);
  }

  @override
  void dispose() {
    _goalCtrl.dispose();
    super.dispose();
  }

  void _save() {
    Navigator.of(context).pop(_goalCtrl.text.trim());
  }

  void _clear() {
    Navigator.of(context).pop('');
  }

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cancelFg = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final clearFg = isDark ? AppColors.rose : AppColors.roseLightText;
    final saveBg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final saveFg = isDark ? const Color(0xFF04221F) : Colors.white;

    return AlertDialog(
      key: const ValueKey('chat-room-goal-dialog'),
      title: Text(widget.title),
      content: SingleChildScrollView(
        child: TextField(
          key: const ValueKey('chat-room-goal-input'),
          controller: _goalCtrl,
          autofocus: true,
          minLines: 2,
          maxLines: 5,
          textInputAction: TextInputAction.newline,
          decoration: InputDecoration(
            labelText: widget.labelText,
            hintText: widget.hintText,
            border: const OutlineInputBorder(),
          ),
        ),
      ),
      actions: [
        Semantics(
          button: true,
          label: widget.cancelLabel,
          child: Tooltip(
            message: widget.cancelLabel,
            child: TextButton(
              key: const ValueKey('chat-room-goal-cancel-btn'),
              style: TextButton.styleFrom(
                foregroundColor: cancelFg,
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: () => Navigator.of(context).pop(null),
              child: Text(widget.cancelLabel),
            ),
          ),
        ),
        Semantics(
          button: true,
          label: widget.clearLabel,
          child: Tooltip(
            message: widget.clearLabel,
            child: TextButton(
              key: const ValueKey('chat-room-goal-clear-btn'),
              style: TextButton.styleFrom(
                foregroundColor: clearFg,
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: _clear,
              child: Text(widget.clearLabel),
            ),
          ),
        ),
        Semantics(
          button: true,
          label: widget.saveLabel,
          child: Tooltip(
            message: widget.saveLabel,
            child: FilledButton(
              key: const ValueKey('chat-room-goal-save-btn'),
              style: FilledButton.styleFrom(
                backgroundColor: saveBg,
                foregroundColor: saveFg,
                minimumSize: const Size(48, 48),
                tapTargetSize: MaterialTapTargetSize.padded,
              ),
              onPressed: _save,
              child: Text(widget.saveLabel),
            ),
          ),
        ),
      ],
    );
  }
}

class _ReviseApprovalDialog extends StatefulWidget {
  const _ReviseApprovalDialog({
    required this.approvalId,
    required this.title,
    required this.labelText,
    required this.hintText,
    required this.emptyErrorText,
    required this.cancelLabel,
    required this.sendLabel,
  });

  final int approvalId;
  final String title;
  final String labelText;
  final String hintText;
  final String emptyErrorText;
  final String cancelLabel;
  final String sendLabel;

  @override
  State<_ReviseApprovalDialog> createState() => _ReviseApprovalDialogState();
}

class _ReviseApprovalDialogState extends State<_ReviseApprovalDialog> {
  final TextEditingController _noteCtrl = TextEditingController();
  String? _errorText;

  @override
  void dispose() {
    _noteCtrl.dispose();
    super.dispose();
  }

  void _submit() {
    final trimmed = _noteCtrl.text.trim();
    if (trimmed.isEmpty) {
      setState(() => _errorText = widget.emptyErrorText);
      return;
    }
    Navigator.of(context).pop(trimmed);
  }

  @override
  Widget build(BuildContext context) {
    return AlertDialog(
      title: Text(widget.title),
      content: TextField(
        key: ValueKey('approval-revise-note-${widget.approvalId}'),
        controller: _noteCtrl,
        autofocus: true,
        minLines: 2,
        maxLines: 4,
        onChanged: (_) {
          if (_errorText != null) {
            setState(() => _errorText = null);
          }
        },
        decoration: InputDecoration(
          labelText: widget.labelText,
          hintText: widget.hintText,
          errorText: _errorText,
        ),
        onSubmitted: (_) => _submit(),
      ),
      actions: [
        TextButton(
          onPressed: () => Navigator.of(context).pop(null),
          child: Text(widget.cancelLabel),
        ),
        FilledButton(
          key: ValueKey('approval-revise-submit-${widget.approvalId}'),
          onPressed: _submit,
          child: Text(widget.sendLabel),
        ),
      ],
    );
  }
}

/// Picker pool for the message task / split-to-topic sheets: the virtual
/// HubBot (when available) pinned first, then `botPeers` (which never
/// contains HubBot), deduped by id. `controller.botPeers` itself stays
/// untouched so the PeersTab/HubsTab contracts keep holding.
List<PeerInfo> _assignableBotsWithHubBot(HubController controller) {
  final bots = controller.botPeers;
  final hubBot = controller.virtualHubBotPeer();
  if (hubBot == null) return bots;
  if (bots.any((b) => b.id == hubBot.id)) return bots;
  return [hubBot, ...bots];
}

class _CreateTaskFromMessageSheet extends StatefulWidget {
  const _CreateTaskFromMessageSheet({
    required this.controller,
    required this.initialTitle,
    required this.initialDescription,
    required this.initialAssignees,
    this.roomId,
    this.sourceMessageId,
  });

  final HubController controller;
  final String initialTitle;
  final String initialDescription;
  final Set<String> initialAssignees;
  final String? roomId;
  final int? sourceMessageId;

  @override
  State<_CreateTaskFromMessageSheet> createState() =>
      _CreateTaskFromMessageSheetState();
}

class _CreateTaskFromMessageSheetState
    extends State<_CreateTaskFromMessageSheet> {
  late final TextEditingController _titleCtrl;
  late final TextEditingController _descCtrl;
  late final Set<String> _selectedAssignees;
  String _priority = 'normal';
  bool _submitting = false;
  String? _titleError;
  String? _submitError;

  @override
  void initState() {
    super.initState();
    _titleCtrl = TextEditingController(text: widget.initialTitle);
    _descCtrl = TextEditingController(text: widget.initialDescription);
    _selectedAssignees = Set<String>.from(widget.initialAssignees);
  }

  @override
  void dispose() {
    _titleCtrl.dispose();
    _descCtrl.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    final s = AppStrings.of(context, widget.controller);
    final title = _titleCtrl.text.trim();
    if (title.isEmpty) {
      setState(() {
        _titleError = s.t('업무 제목을 입력해 주세요.', 'Please enter a task title.');
      });
      return;
    }
    setState(() {
      _submitting = true;
      _titleError = null;
      _submitError = null;
    });
    try {
      await widget.controller.createTask(
        title: title,
        description: _descCtrl.text.trim(),
        priority: _priority,
        assignees: _selectedAssignees.toList(),
        dispatch: false,
        roomId: widget.roomId,
        sourceMessageId: widget.sourceMessageId,
      );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _submitting = false;
        _submitError = s.t('업무 등록 실패: $e', 'Failed to create task: $e');
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final bots = _assignableBotsWithHubBot(widget.controller);
    final labelColor = cs.onSurface.withValues(alpha: isDark ? 0.80 : 0.78);

    return AppSheetSafeArea(
      key: const ValueKey('msg-task-sheet'),
      padding: const EdgeInsets.fromLTRB(20, 4, 20, 20),
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              s.t('업무 현황판에 등록', 'Add to Task Board'),
              style: const TextStyle(
                fontSize: 17,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 12),
            TextField(
              key: const ValueKey('msg-task-title-field'),
              controller: _titleCtrl,
              maxLength: 80,
              onChanged: (_) {
                if (_titleError != null) setState(() => _titleError = null);
              },
              decoration: InputDecoration(
                labelText: s.t('업무 제목', 'Title'),
                errorText: _titleError,
                counterText: '',
              ),
            ),
            const SizedBox(height: 10),
            TextField(
              key: const ValueKey('msg-task-desc-field'),
              controller: _descCtrl,
              minLines: 2,
              maxLines: 4,
              decoration: InputDecoration(
                labelText: s.t('상세 내용', 'Description'),
              ),
            ),
            const SizedBox(height: 12),
            Text(
              s.t('우선순위', 'Priority'),
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
                color: labelColor,
              ),
            ),
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                for (final entry in <(String, String)>[
                  ('low', s.t('낮음', 'Low')),
                  ('normal', s.t('보통', 'Normal')),
                  ('high', s.t('높음', 'High')),
                ])
                  ChoiceChip(
                    key: ValueKey('msg-task-priority-${entry.$1}'),
                    label: Text(entry.$2),
                    selected: _priority == entry.$1,
                    onSelected: _submitting
                        ? null
                        : (_) => setState(() => _priority = entry.$1),
                  ),
              ],
            ),
            if (bots.isNotEmpty) ...[
              const SizedBox(height: 12),
              Text(
                s.t('담당 봇', 'Assignee'),
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w600,
                  color: labelColor,
                ),
              ),
              const SizedBox(height: 6),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: [
                  for (final bot in bots)
                    FilterChip(
                      key: ValueKey('msg-task-assignee-${bot.id}'),
                      label: Text(bot.label),
                      selected: _selectedAssignees.contains(bot.id),
                      onSelected: _submitting
                          ? null
                          : (selected) {
                              setState(() {
                                if (selected) {
                                  _selectedAssignees.add(bot.id);
                                } else {
                                  _selectedAssignees.remove(bot.id);
                                }
                              });
                            },
                    ),
                ],
              ),
            ],
            if (_submitError != null) ...[
              const SizedBox(height: 10),
              Text(
                _submitError!,
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: isDark
                      ? const Color(0xFFFDA4AF)
                      : const Color(0xFFBE123C),
                ),
              ),
            ],
            const SizedBox(height: 16),
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                TextButton(
                  onPressed: _submitting
                      ? null
                      : () => Navigator.of(context).pop(false),
                  child: Text(s.t('취소', 'Cancel')),
                ),
                const SizedBox(width: 8),
                FilledButton(
                  key: const ValueKey('msg-task-submit-btn'),
                  onPressed: _submitting ? null : _submit,
                  child: _submitting
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : Text(s.t('등록', 'Create')),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

enum _SplitContextScope { fromMessage, recent5, recent10, recent20, none }

class _SplitTopicRoomSheet extends StatefulWidget {
  const _SplitTopicRoomSheet({
    required this.controller,
    required this.sourceRoomId,
    required this.roomMessages,
    required this.initialTitle,
    required this.initialAssignees,
    this.anchorMessage,
  });

  final HubController controller;
  final String sourceRoomId;
  final List<ChatMessage> roomMessages;
  final String initialTitle;
  final Set<String> initialAssignees;
  final ChatMessage? anchorMessage;

  @override
  State<_SplitTopicRoomSheet> createState() => _SplitTopicRoomSheetState();
}

class _SplitTopicRoomSheetState extends State<_SplitTopicRoomSheet> {
  late final TextEditingController _titleCtrl;
  late final Set<String> _selectedAssignees;
  late _SplitContextScope _scope;
  bool _notifyBots = true;
  bool _postSourceNotice = true;
  bool _submitting = false;
  String? _submitError;

  @override
  void initState() {
    super.initState();
    _titleCtrl = TextEditingController(text: widget.initialTitle);
    _selectedAssignees = Set<String>.from(widget.initialAssignees);
    _scope = widget.anchorMessage != null
        ? _SplitContextScope.fromMessage
        : _SplitContextScope.recent10;
  }

  @override
  void dispose() {
    _titleCtrl.dispose();
    super.dispose();
  }

  List<ChatMessage> _previewMessages() {
    switch (_scope) {
      case _SplitContextScope.none:
        return const [];
      case _SplitContextScope.fromMessage:
        final anchor = widget.anchorMessage;
        if (anchor == null) return const [];
        final fromHere = widget.roomMessages
            .where((m) => m.id >= anchor.id)
            .take(30)
            .toList();
        if (fromHere.isNotEmpty) return fromHere;
        return anchor.text.trim().isNotEmpty ? [anchor] : const [];
      case _SplitContextScope.recent5:
        return _tailMessages(5);
      case _SplitContextScope.recent10:
        return _tailMessages(10);
      case _SplitContextScope.recent20:
        return _tailMessages(20);
    }
  }

  List<ChatMessage> _tailMessages(int count) {
    if (widget.roomMessages.length <= count) return widget.roomMessages;
    return widget.roomMessages.sublist(widget.roomMessages.length - count);
  }

  String _contextModeParam() {
    switch (_scope) {
      case _SplitContextScope.fromMessage:
        return 'from_message';
      case _SplitContextScope.none:
        return 'none';
      case _SplitContextScope.recent5:
      case _SplitContextScope.recent10:
      case _SplitContextScope.recent20:
        return 'recent';
    }
  }

  int _recentCountParam() {
    switch (_scope) {
      case _SplitContextScope.recent5:
        return 5;
      case _SplitContextScope.recent10:
        return 10;
      case _SplitContextScope.recent20:
        return 20;
      case _SplitContextScope.none:
        return 0;
      case _SplitContextScope.fromMessage:
        return 10;
    }
  }

  Future<void> _submit() async {
    if (_submitting || _selectedAssignees.isEmpty) return;
    final s = AppStrings.of(context, widget.controller);
    setState(() {
      _submitting = true;
      _submitError = null;
    });
    try {
      final result = await widget.controller.splitRoomToTask(
        sourceRoomId: widget.sourceRoomId,
        title: _titleCtrl.text.trim().isNotEmpty ? _titleCtrl.text.trim() : null,
        assignees: _selectedAssignees.toList(),
        contextMode: _contextModeParam(),
        recentCount: _recentCountParam(),
        anchorMessageId: _scope == _SplitContextScope.fromMessage
            ? widget.anchorMessage?.id
            : null,
        notifyBots: _notifyBots,
        postSourceNotice: _postSourceNotice,
      );
      if (!mounted) return;
      Navigator.of(context).pop(result);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _submitting = false;
        _submitError = s.t('주제방 분리 실패: $e', 'Failed to split topic room: $e');
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final bots = _assignableBotsWithHubBot(widget.controller);
    final preview = _previewMessages();

    final headingColor = isDark ? AppColors.darkText : AppColors.lightText;
    final labelColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final accentColor = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final previewBg = isDark ? AppColors.darkCard : const Color(0xFFF1F5F9);
    final previewBorder = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final chipSelectedBg = isDark
        ? AppColors.primaryBg
        : const Color(0xFFD8F3EE);
    final chipSelectedFg = isDark
        ? AppColors.primaryText
        : const Color(0xFF0A4F48);
    final chipUnselectedBg = isDark ? AppColors.darkCard : Colors.white;
    final chipUnselectedFg = isDark ? AppColors.darkSoft : AppColors.lightText;
    final errorColor = isDark
        ? const Color(0xFFFDA4AF)
        : const Color(0xFFBE123C);
    final submitBg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final submitFg = isDark ? const Color(0xFF04221F) : Colors.white;

    final scopeOptions = <(_SplitContextScope, String, String)>[
      if (widget.anchorMessage != null)
        (
          _SplitContextScope.fromMessage,
          'from_message',
          s.t('이 메시지부터', 'From here'),
        ),
      (_SplitContextScope.recent5, 'recent_5', s.t('최근 5건', 'Last 5')),
      (_SplitContextScope.recent10, 'recent_10', s.t('최근 10건', 'Last 10')),
      (_SplitContextScope.recent20, 'recent_20', s.t('최근 20건', 'Last 20')),
      (_SplitContextScope.none, 'none', s.t('맥락 없이', 'No context')),
    ];

    String buildPreviewSnippet() {
      if (preview.isEmpty) {
        return s.t(
          '이전 대화 맥락 없이 새 주제방을 시작합니다.',
          'Starts a fresh topic room without previous context.',
        );
      }
      final first = preview.first;
      final sender = widget.controller.senderLabelFor(first);
      final singleLine = first.text.trim().replaceAll(RegExp(r'\s+'), ' ');
      return '$sender: $singleLine';
    }

    return AppSheetSafeArea(
      key: const ValueKey('split-topic-sheet'),
      padding: const EdgeInsets.fromLTRB(20, 4, 20, 20),
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                KubaiDuoIcon(KubaiIconName.board, size: 20, color: accentColor),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    s.t('업무 주제로 분리', 'Split to Topic Room'),
                    style: TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                      color: headingColor,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 12),
            TextField(
              key: const ValueKey('split-topic-title-field'),
              controller: _titleCtrl,
              maxLength: 80,
              enabled: !_submitting,
              decoration: InputDecoration(
                labelText: s.t('주제방 업무 제목', 'Topic Task Title'),
                hintText: s.t('비워두면 첫 메시지에서 자동 생성', 'Auto-generated if blank'),
                counterText: '',
              ),
            ),
            const SizedBox(height: 12),
            Text(
              s.t('대화 맥락 범위', 'Conversation Context'),
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w700,
                color: labelColor,
              ),
            ),
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              runSpacing: 4,
              children: [
                for (final opt in scopeOptions)
                  ChoiceChip(
                    key: ValueKey('split-topic-scope-${opt.$2}'),
                    label: Text(opt.$3),
                    selected: _scope == opt.$1,
                    materialTapTargetSize: MaterialTapTargetSize.padded,
                    backgroundColor: chipUnselectedBg,
                    selectedColor: chipSelectedBg,
                    checkmarkColor: chipSelectedFg,
                    labelStyle: TextStyle(
                      fontSize: 12.5,
                      fontWeight: _scope == opt.$1
                          ? FontWeight.w700
                          : FontWeight.w600,
                      color: _scope == opt.$1
                          ? chipSelectedFg
                          : chipUnselectedFg,
                    ),
                    onSelected: _submitting
                        ? null
                        : (_) => setState(() => _scope = opt.$1),
                  ),
              ],
            ),
            const SizedBox(height: 10),
            Container(
              key: const ValueKey('split-topic-preview-banner'),
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              decoration: BoxDecoration(
                color: previewBg,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: previewBorder),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    s.t(
                      '가져갈 대화 ${preview.length}건',
                      preview.length == 1
                          ? '1 message to carry over'
                          : '${preview.length} messages to carry over',
                    ),
                    style: TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700,
                      color: headingColor,
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    buildPreviewSnippet(),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(fontSize: 12, color: labelColor),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 12),
            Text(
              s.t('담당 봇', 'Assign Bots'),
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w700,
                color: labelColor,
              ),
            ),
            const SizedBox(height: 6),
            Wrap(
              spacing: 8,
              runSpacing: 4,
              children: [
                for (final bot in bots)
                  FilterChip(
                    key: ValueKey('split-topic-assignee-${bot.id}'),
                    label: Text(bot.label),
                    selected: _selectedAssignees.contains(bot.id),
                    materialTapTargetSize: MaterialTapTargetSize.padded,
                    backgroundColor: chipUnselectedBg,
                    selectedColor: chipSelectedBg,
                    checkmarkColor: chipSelectedFg,
                    labelStyle: TextStyle(
                      fontSize: 12.5,
                      fontWeight: _selectedAssignees.contains(bot.id)
                          ? FontWeight.w700
                          : FontWeight.w600,
                      color: _selectedAssignees.contains(bot.id)
                          ? chipSelectedFg
                          : chipUnselectedFg,
                    ),
                    onSelected: _submitting
                        ? null
                        : (selected) {
                            setState(() {
                              if (selected) {
                                _selectedAssignees.add(bot.id);
                              } else {
                                _selectedAssignees.remove(bot.id);
                              }
                            });
                          },
                  ),
              ],
            ),
            if (_selectedAssignees.isEmpty) ...[
              const SizedBox(height: 6),
              Text(
                s.t(
                  '담당 봇을 1명 이상 선택해 주세요.',
                  'Select at least one bot to assign.',
                ),
                key: const ValueKey('split-topic-no-assignee-hint'),
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: errorColor,
                ),
              ),
            ],
            const SizedBox(height: 8),
            SwitchListTile(
              key: const ValueKey('split-topic-notify-switch'),
              contentPadding: EdgeInsets.zero,
              title: Text(
                s.t(
                  '새 주제방에서 담당 봇에게 바로 전달',
                  'Notify bots in new topic room',
                ),
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w500,
                  color: headingColor,
                ),
              ),
              value: _notifyBots,
              onChanged: _submitting
                  ? null
                  : (v) => setState(() => _notifyBots = v),
            ),
            SwitchListTile(
              key: const ValueKey('split-topic-notice-switch'),
              contentPadding: EdgeInsets.zero,
              title: Text(
                s.t(
                  '원래 대화방에 이동 안내 남기기',
                  'Post link notice in original room',
                ),
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w500,
                  color: headingColor,
                ),
              ),
              value: _postSourceNotice,
              onChanged: _submitting
                  ? null
                  : (v) => setState(() => _postSourceNotice = v),
            ),
            if (_submitError != null) ...[
              const SizedBox(height: 8),
              Text(
                _submitError!,
                key: const ValueKey('split-topic-error-text'),
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: errorColor,
                ),
              ),
            ],
            const SizedBox(height: 14),
            Row(
              children: [
                TextButton(
                  style: TextButton.styleFrom(
                    minimumSize: const Size(64, 48),
                    foregroundColor: labelColor,
                  ),
                  onPressed: _submitting
                      ? null
                      : () => Navigator.of(context).pop(null),
                  child: Text(s.t('취소', 'Cancel')),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: FilledButton(
                    key: const ValueKey('split-topic-submit-btn'),
                    style: FilledButton.styleFrom(
                      minimumSize: const Size(0, 48),
                      backgroundColor: submitBg,
                      foregroundColor: submitFg,
                      disabledBackgroundColor: cs.onSurface.withValues(
                        alpha: 0.14,
                      ),
                      disabledForegroundColor: cs.onSurface.withValues(
                        alpha: 0.45,
                      ),
                    ),
                    onPressed: (_submitting || _selectedAssignees.isEmpty)
                        ? null
                        : _submit,
                    child: _submitting
                        ? SizedBox(
                            width: 18,
                            height: 18,
                            child: CircularProgressIndicator(
                              strokeWidth: 2,
                              color: submitFg,
                            ),
                          )
                        : Text(
                            s.t('업무 주제로 분리', 'Split to Topic Room'),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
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
}

class _ManageSlashMacrosSheet extends StatefulWidget {
  const _ManageSlashMacrosSheet({
    required this.controller,
    required this.builtInMacros,
    required this.initialCustomMacros,
    required this.onChanged,
  });

  final HubController controller;
  final List<_SlashMacro> builtInMacros;
  final List<_SlashMacro> initialCustomMacros;
  final Future<void> Function(List<_SlashMacro> next) onChanged;

  @override
  State<_ManageSlashMacrosSheet> createState() =>
      _ManageSlashMacrosSheetState();
}

class _ManageSlashMacrosSheetState extends State<_ManageSlashMacrosSheet> {
  final TextEditingController _cmdCtrl = TextEditingController();
  final TextEditingController _promptCtrl = TextEditingController();

  late List<_SlashMacro> _customMacros;
  String? _editingId;
  String? _cmdError;
  String? _promptError;
  int _idSeq = 0;

  @override
  void initState() {
    super.initState();
    _customMacros = List<_SlashMacro>.from(widget.initialCustomMacros);
  }

  @override
  void dispose() {
    _cmdCtrl.dispose();
    _promptCtrl.dispose();
    super.dispose();
  }

  void _startEdit(_SlashMacro macro) {
    setState(() {
      _editingId = macro.id;
      _cmdCtrl.text = macro.command;
      _promptCtrl.text = macro.prompt;
      _cmdError = null;
      _promptError = null;
    });
  }

  void _cancelEdit() {
    setState(() {
      _editingId = null;
      _cmdCtrl.clear();
      _promptCtrl.clear();
      _cmdError = null;
      _promptError = null;
    });
  }

  Future<void> _saveMacro(AppStrings s) async {
    final normalizedCmd = _cmdCtrl.text
        .trim()
        .replaceFirst(RegExp(r'^/+'), '')
        .trim();
    final prompt = _promptCtrl.text.trim();

    String? cmdErr;
    String? promptErr;
    if (normalizedCmd.isEmpty) {
      cmdErr = s.t('명령어를 입력해 주세요.', 'Please enter a command.');
    } else if (RegExp(r'[\s/]').hasMatch(normalizedCmd)) {
      cmdErr = s.t(
        '공백이나 / 없이 입력해 주세요.',
        'Command cannot contain spaces or /.',
      );
    } else {
      final lower = normalizedCmd.toLowerCase();
      final conflictsBuiltIn = widget.builtInMacros.any(
        (m) =>
            m.command.toLowerCase() == lower ||
            (m.altCommand?.toLowerCase() == lower),
      );
      final conflictsCustom = _customMacros.any(
        (m) => m.id != _editingId && m.command.toLowerCase() == lower,
      );
      if (conflictsBuiltIn || conflictsCustom) {
        cmdErr = s.t('이미 같은 이름의 매크로가 있습니다.', 'A macro with this name exists.');
      }
    }
    if (prompt.isEmpty) {
      promptErr = s.t('삽입할 문구를 입력해 주세요.', 'Please enter prompt text.');
    }

    if (cmdErr != null || promptErr != null) {
      setState(() {
        _cmdError = cmdErr;
        _promptError = promptErr;
      });
      return;
    }

    final next = List<_SlashMacro>.from(_customMacros);
    if (_editingId != null) {
      final idx = next.indexWhere((m) => m.id == _editingId);
      if (idx >= 0) {
        next[idx] = _SlashMacro(
          id: _editingId!,
          command: normalizedCmd,
          prompt: prompt,
        );
      }
    } else {
      final id =
          'custom_${DateTime.now().microsecondsSinceEpoch}_${++_idSeq}';
      next.add(
        _SlashMacro(id: id, command: normalizedCmd, prompt: prompt),
      );
    }

    setState(() {
      _customMacros = next;
      _editingId = null;
      _cmdCtrl.clear();
      _promptCtrl.clear();
      _cmdError = null;
      _promptError = null;
    });
    await widget.onChanged(next);
  }

  Future<void> _deleteMacro(_SlashMacro macro) async {
    final next = _customMacros.where((m) => m.id != macro.id).toList();
    setState(() {
      _customMacros = next;
      if (_editingId == macro.id) {
        _editingId = null;
        _cmdCtrl.clear();
        _promptCtrl.clear();
      }
    });
    await widget.onChanged(next);
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final subColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final deleteColor = isDark ? AppColors.rose : AppColors.roseLightText;
    final primaryBg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final primaryFg = isDark ? AppColors.darkBg : Colors.white;

    return AppSheetSafeArea(
      key: const ValueKey('slash-macros-manage-sheet'),
      padding: const EdgeInsets.fromLTRB(20, 0, 20, 20),
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    s.t('매크로 관리', 'Manage Macros'),
                    style: const TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                Semantics(
                  button: true,
                  label: s.t('닫기', 'Close'),
                  child: IconButton(
                    tooltip: s.t('닫기', 'Close'),
                    visualDensity: VisualDensity.standard,
                    constraints: const BoxConstraints(
                      minWidth: 48,
                      minHeight: 48,
                    ),
                    style: IconButton.styleFrom(
                      minimumSize: const Size(48, 48),
                    ),
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            TextField(
              key: const ValueKey('slash-macro-cmd-field'),
              controller: _cmdCtrl,
              maxLength: 24,
              onChanged: (_) {
                if (_cmdError != null) setState(() => _cmdError = null);
              },
              decoration: InputDecoration(
                prefixText: '/',
                labelText: s.t('명령어', 'Command'),
                hintText: s.t('예: 배포체크', 'e.g. deploy'),
                errorText: _cmdError,
                counterText: '',
              ),
            ),
            const SizedBox(height: 10),
            TextField(
              key: const ValueKey('slash-macro-prompt-field'),
              controller: _promptCtrl,
              minLines: 2,
              maxLines: 4,
              onChanged: (_) {
                if (_promptError != null) setState(() => _promptError = null);
              },
              decoration: InputDecoration(
                labelText: s.t('삽입할 프롬프트', 'Prompt template'),
                hintText: s.t(
                  '예: 배포 전 체크리스트를 점검해 줘.',
                  'e.g. Review the pre-deploy checklist.',
                ),
                errorText: _promptError,
              ),
            ),
            const SizedBox(height: 10),
            Row(
              mainAxisAlignment: MainAxisAlignment.end,
              children: [
                if (_editingId != null) ...[
                  TextButton(
                    style: TextButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                    ),
                    onPressed: _cancelEdit,
                    child: Text(s.t('취소', 'Cancel')),
                  ),
                  const SizedBox(width: 8),
                ],
                FilledButton(
                  key: const ValueKey('slash-macro-save-btn'),
                  style: FilledButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    visualDensity: VisualDensity.standard,
                    backgroundColor: primaryBg,
                    foregroundColor: primaryFg,
                  ),
                  onPressed: () => unawaited(_saveMacro(s)),
                  child: Text(
                    _editingId != null
                        ? s.t('수정 저장', 'Save Edit')
                        : s.t('매크로 추가', 'Add Macro'),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 14),
            Text(
              s.t('사용자 매크로', 'Custom Macros'),
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w700,
                color: subColor,
              ),
            ),
            const SizedBox(height: 6),
            if (_customMacros.isEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 8),
                child: Text(
                  s.t(
                    '등록된 사용자 매크로가 없습니다. 위 입력란에서 새 매크로를 추가해 보세요.',
                    'No custom macros yet. Add one using the form above.',
                  ),
                  style: TextStyle(fontSize: 12.5, color: subColor),
                ),
              )
            else
              for (final macro in _customMacros)
                Container(
                  key: ValueKey('slash-manage-row-${macro.id}'),
                  margin: const EdgeInsets.only(bottom: 6),
                  padding: const EdgeInsets.fromLTRB(12, 6, 4, 6),
                  decoration: BoxDecoration(
                    color: isDark ? AppColors.darkCard : AppColors.lightBg,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(
                      color: isDark
                          ? AppColors.darkBorder
                          : AppColors.lightBorder,
                    ),
                  ),
                  child: Row(
                    children: [
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              '/${macro.command}',
                              style: TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.w700,
                                color: accentFg,
                              ),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              macro.prompt,
                              maxLines: 2,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(fontSize: 12, color: subColor),
                            ),
                          ],
                        ),
                      ),
                      Semantics(
                        button: true,
                        label: s.t(
                          '/${macro.command} 수정',
                          'Edit /${macro.command}',
                        ),
                        child: IconButton(
                          key: ValueKey('slash-macro-edit-${macro.id}'),
                          tooltip: s.t('수정', 'Edit'),
                          visualDensity: VisualDensity.standard,
                          constraints: const BoxConstraints(
                            minWidth: 48,
                            minHeight: 48,
                          ),
                          style: IconButton.styleFrom(
                            minimumSize: const Size(48, 48),
                          ),
                          icon: Icon(
                            Icons.edit_outlined,
                            size: 20,
                            color: accentFg,
                          ),
                          onPressed: () => _startEdit(macro),
                        ),
                      ),
                      Semantics(
                        button: true,
                        label: s.t(
                          '/${macro.command} 삭제',
                          'Delete /${macro.command}',
                        ),
                        child: IconButton(
                          key: ValueKey('slash-macro-delete-${macro.id}'),
                          tooltip: s.t('삭제', 'Delete'),
                          visualDensity: VisualDensity.standard,
                          constraints: const BoxConstraints(
                            minWidth: 48,
                            minHeight: 48,
                          ),
                          style: IconButton.styleFrom(
                            minimumSize: const Size(48, 48),
                          ),
                          icon: Icon(
                            Icons.delete_outline_rounded,
                            size: 20,
                            color: deleteColor,
                          ),
                          onPressed: () => unawaited(_deleteMacro(macro)),
                        ),
                      ),
                    ],
                  ),
                ),
            const SizedBox(height: 10),
            Text(
              s.t('기본 매크로', 'Built-in Macros'),
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w700,
                color: subColor,
              ),
            ),
            const SizedBox(height: 6),
            for (final macro in widget.builtInMacros)
              Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Row(
                  children: [
                    Text(
                      macro.displayCommand(s),
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w700,
                        color: accentFg,
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        macro.displayPrompt(s),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(fontSize: 12, color: subColor),
                      ),
                    ),
                  ],
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _StarredMessagesSheet extends StatefulWidget {
  const _StarredMessagesSheet({
    required this.controller,
    required this.items,
    required this.onUnstar,
  });

  final HubController controller;
  final List<TimelineMessage> items;
  final Future<void> Function(TimelineMessage item) onUnstar;

  @override
  State<_StarredMessagesSheet> createState() => _StarredMessagesSheetState();
}

class _StarredMessagesSheetState extends State<_StarredMessagesSheet> {
  late List<TimelineMessage> _items;

  @override
  void initState() {
    super.initState();
    _items = List<TimelineMessage>.from(widget.items);
  }

  String _formatItemTime(String iso, AppStrings s) {
    try {
      final dt = DateTime.parse(iso).toLocal();
      return DateFormat(s.isEnglish ? 'MMM d, HH:mm' : 'M/d HH:mm').format(dt);
    } catch (_) {
      return '';
    }
  }

  Future<void> _handleUnstar(TimelineMessage item) async {
    setState(() {
      _items.removeWhere((e) => e.primary.id == item.primary.id);
    });
    await widget.onUnstar(item);
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final starColor = isDark ? AppColors.amber : AppColors.amberLightText;
    final subColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final primaryBg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final primaryFg = isDark ? AppColors.darkBg : Colors.white;

    return AppSheetSafeArea(
      key: const ValueKey('starred-messages-sheet'),
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 20),
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.of(context).size.height * 0.72,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(Icons.star_rounded, size: 20, color: starColor),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    _items.isEmpty
                        ? s.t('저장된 메시지', 'Saved Messages')
                        : s.t(
                            '저장된 메시지 (${_items.length})',
                            'Saved Messages (${_items.length})',
                          ),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                Semantics(
                  button: true,
                  label: s.t('닫기', 'Close'),
                  child: IconButton(
                    tooltip: s.t('닫기', 'Close'),
                    visualDensity: VisualDensity.standard,
                    constraints: const BoxConstraints(
                      minWidth: 48,
                      minHeight: 48,
                    ),
                    style: IconButton.styleFrom(
                      minimumSize: const Size(48, 48),
                    ),
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                ),
              ],
            ),
            const Divider(height: 1),
            if (_items.isEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(
                  vertical: 24,
                  horizontal: 8,
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      Icons.star_outline_rounded,
                      size: 32,
                      color: starColor,
                    ),
                    const SizedBox(height: 10),
                    Text(
                      s.t(
                        '저장된 메시지가 없습니다.\n메시지를 길게 눌러 즐겨찾기할 수 있어요.',
                        'No saved messages yet.\nLong-press any message to star it.',
                      ),
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 13, color: subColor),
                    ),
                    const SizedBox(height: 14),
                    FilledButton(
                      style: FilledButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        visualDensity: VisualDensity.standard,
                        backgroundColor: primaryBg,
                        foregroundColor: primaryFg,
                      ),
                      onPressed: () => Navigator.of(context).pop(),
                      child: Text(s.t('확인', 'Got it')),
                    ),
                  ],
                ),
              )
            else
              Flexible(
                child: ListView.separated(
                  shrinkWrap: true,
                  padding: const EdgeInsets.symmetric(vertical: 6),
                  itemCount: _items.length,
                  separatorBuilder: (_, _) => const Divider(height: 1),
                  itemBuilder: (ctx, i) {
                    final item = _items[i];
                    final m = item.primary;
                    final sender = widget.controller.senderLabelFor(m);
                    final timeStr = _formatItemTime(m.sentAt, s);
                    final preview = m.text.trim().isNotEmpty
                        ? m.text.trim()
                        : (m.attachments.isNotEmpty
                              ? s.t('📎 첨부파일', '📎 Attachment')
                              : s.t('메시지', 'Message'));
                    return Semantics(
                      button: true,
                      label: '$sender $preview',
                      child: InkWell(
                        key: ValueKey('starred-item-${m.id}'),
                        borderRadius: BorderRadius.circular(10),
                        onTap: () => Navigator.of(context).pop(m.id),
                        child: ConstrainedBox(
                          constraints: const BoxConstraints(minHeight: 48),
                          child: Padding(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 4,
                              vertical: 8,
                            ),
                            child: Row(
                              crossAxisAlignment: CrossAxisAlignment.center,
                              children: [
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment:
                                        CrossAxisAlignment.start,
                                    children: [
                                      Row(
                                        children: [
                                          Flexible(
                                            child: Text(
                                              sender,
                                              maxLines: 1,
                                              overflow: TextOverflow.ellipsis,
                                              style: const TextStyle(
                                                fontSize: 12.5,
                                                fontWeight: FontWeight.w700,
                                              ),
                                            ),
                                          ),
                                          if (timeStr.isNotEmpty) ...[
                                            const SizedBox(width: 8),
                                            Text(
                                              timeStr,
                                              style: TextStyle(
                                                fontSize: 11,
                                                fontFeatures: const [
                                                  FontFeature.tabularFigures(),
                                                ],
                                                color: subColor,
                                              ),
                                            ),
                                          ],
                                        ],
                                      ),
                                      const SizedBox(height: 3),
                                      Text(
                                        preview,
                                        maxLines: 2,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          fontSize: 13,
                                          color: subColor,
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                                Semantics(
                                  button: true,
                                  label: s.t('즐겨찾기 해제', 'Unstar message'),
                                  child: IconButton(
                                    key: ValueKey('starred-unstar-${m.id}'),
                                    tooltip: s.t('즐겨찾기 해제', 'Unstar'),
                                    visualDensity: VisualDensity.standard,
                                    constraints: const BoxConstraints(
                                      minWidth: 48,
                                      minHeight: 48,
                                    ),
                                    style: IconButton.styleFrom(
                                      minimumSize: const Size(48, 48),
                                    ),
                                    icon: Icon(
                                      Icons.star_rounded,
                                      color: starColor,
                                    ),
                                    onPressed: () =>
                                        unawaited(_handleUnstar(item)),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ),
                    );
                  },
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _ChatDateEntry {
  const _ChatDateEntry({
    required this.dateKey,
    required this.label,
    required this.firstMessageId,
    required this.messageCount,
  });

  final String dateKey;
  final String label;
  final int firstMessageId;
  final int messageCount;
}

class _ReplyThreadAction {
  const _ReplyThreadAction._({
    this.jumpMessageId,
    this.replyToRoot = false,
  });

  const _ReplyThreadAction.jump(int messageId)
      : this._(jumpMessageId: messageId);

  const _ReplyThreadAction.replyToRoot() : this._(replyToRoot: true);

  final int? jumpMessageId;
  final bool replyToRoot;
}

class _ReplyThreadSheet extends StatelessWidget {
  const _ReplyThreadSheet({
    required this.controller,
    required this.rootMessage,
    required this.replies,
    required this.allowReply,
  });

  final HubController controller;
  final ChatMessage rootMessage;
  final List<ChatMessage> replies;
  final bool allowReply;

  String _formatItemTime(String iso, AppStrings s) {
    try {
      final dt = DateTime.parse(iso).toLocal();
      return DateFormat(s.isEnglish ? 'MMM d, HH:mm' : 'M/d HH:mm').format(dt);
    } catch (_) {
      return '';
    }
  }

  String _previewFor(ChatMessage m, AppStrings s) {
    final clean = m.text.trim();
    if (clean.isNotEmpty) return clean;
    if (m.attachments.isNotEmpty) {
      return s.t('📎 첨부파일', '📎 Attachment');
    }
    return s.t('메시지', 'Message');
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final primaryBg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final primaryFg = isDark ? AppColors.darkBg : Colors.white;
    final subColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final rootCardBg = isDark ? AppColors.darkCard : AppColors.lightBg;
    final rootBorder = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final rootSender = controller.senderLabelFor(rootMessage);
    final rootTime = _formatItemTime(rootMessage.sentAt, s);
    final rootPreview = _previewFor(rootMessage, s);

    return AppSheetSafeArea(
      key: const ValueKey('reply-thread-sheet'),
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 20),
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.of(context).size.height * 0.78,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Icon(Icons.forum_outlined, size: 20, color: accentFg),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    s.t(
                      '답장 스레드 (${replies.length})',
                      'Reply Thread (${replies.length})',
                    ),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                Semantics(
                  button: true,
                  label: s.t('닫기', 'Close'),
                  child: IconButton(
                    key: const ValueKey('reply-thread-close-btn'),
                    tooltip: s.t('닫기', 'Close'),
                    visualDensity: VisualDensity.standard,
                    constraints: const BoxConstraints(
                      minWidth: 48,
                      minHeight: 48,
                    ),
                    style: IconButton.styleFrom(
                      minimumSize: const Size(48, 48),
                    ),
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                ),
              ],
            ),
            const Divider(height: 1),
            const SizedBox(height: 10),
            Semantics(
              button: true,
              label: '${s.t('원본 메시지', 'Original message')} · $rootSender',
              child: Material(
                color: rootCardBg,
                borderRadius: BorderRadius.circular(12),
                child: InkWell(
                  key: ValueKey('thread-root-${rootMessage.id}'),
                  borderRadius: BorderRadius.circular(12),
                  onTap: () => Navigator.of(
                    context,
                  ).pop(_ReplyThreadAction.jump(rootMessage.id)),
                  child: Container(
                    constraints: const BoxConstraints(minHeight: 48),
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      borderRadius: BorderRadius.circular(12),
                      border: Border.all(color: rootBorder),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Container(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 7,
                                vertical: 2,
                              ),
                              decoration: BoxDecoration(
                                color: primaryBg,
                                borderRadius: BorderRadius.circular(999),
                              ),
                              child: Text(
                                s.t('원본', 'Root'),
                                style: TextStyle(
                                  fontSize: 10.5,
                                  fontWeight: FontWeight.w800,
                                  color: primaryFg,
                                ),
                              ),
                            ),
                            const SizedBox(width: 8),
                            Expanded(
                              child: Text(
                                rootSender,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 13,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                            ),
                            if (rootTime.isNotEmpty) ...[
                              const SizedBox(width: 8),
                              Text(
                                rootTime,
                                style: TextStyle(
                                  fontSize: 11,
                                  fontFeatures: const [
                                    FontFeature.tabularFigures(),
                                  ],
                                  color: subColor,
                                ),
                              ),
                            ],
                          ],
                        ),
                        const SizedBox(height: 6),
                        Text(
                          rootPreview,
                          maxLines: 4,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 13.5, height: 1.4),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
            const SizedBox(height: 10),
            Text(
              s.t(
                '답장 ${replies.length}개',
                '${replies.length} ${replies.length == 1 ? 'reply' : 'replies'}',
              ),
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w700,
                color: subColor,
              ),
            ),
            const SizedBox(height: 4),
            Flexible(
              child: ListView.separated(
                shrinkWrap: true,
                padding: const EdgeInsets.symmetric(vertical: 4),
                itemCount: replies.length,
                separatorBuilder: (_, _) => const Divider(height: 1),
                itemBuilder: (ctx, i) {
                  final reply = replies[i];
                  final sender = controller.senderLabelFor(reply);
                  final timeStr = _formatItemTime(reply.sentAt, s);
                  final preview = _previewFor(reply, s);
                  return Semantics(
                    button: true,
                    label: '$sender $preview',
                    child: InkWell(
                      key: ValueKey('thread-reply-${reply.id}'),
                      borderRadius: BorderRadius.circular(10),
                      onTap: () => Navigator.of(
                        context,
                      ).pop(_ReplyThreadAction.jump(reply.id)),
                      child: ConstrainedBox(
                        constraints: const BoxConstraints(minHeight: 48),
                        child: Padding(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 4,
                            vertical: 8,
                          ),
                          child: Row(
                            children: [
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Row(
                                      children: [
                                        Flexible(
                                          child: Text(
                                            sender,
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: const TextStyle(
                                              fontSize: 12.5,
                                              fontWeight: FontWeight.w700,
                                            ),
                                          ),
                                        ),
                                        if (timeStr.isNotEmpty) ...[
                                          const SizedBox(width: 8),
                                          Text(
                                            timeStr,
                                            style: TextStyle(
                                              fontSize: 11,
                                              fontFeatures: const [
                                                FontFeature.tabularFigures(),
                                              ],
                                              color: subColor,
                                            ),
                                          ),
                                        ],
                                      ],
                                    ),
                                    const SizedBox(height: 3),
                                    Text(
                                      preview,
                                      maxLines: 3,
                                      overflow: TextOverflow.ellipsis,
                                      style: TextStyle(
                                        fontSize: 13,
                                        color: subColor,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                              const SizedBox(width: 6),
                              Icon(
                                Icons.chevron_right_rounded,
                                size: 20,
                                color: subColor,
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  );
                },
              ),
            ),
            if (allowReply) ...[
              const SizedBox(height: 10),
              Semantics(
                button: true,
                label: s.t('이 스레드에 답장', 'Reply to Thread'),
                child: FilledButton.icon(
                  key: const Key('reply-thread-reply-btn'),
                  style: FilledButton.styleFrom(
                    minimumSize: const Size(double.infinity, 48),
                    visualDensity: VisualDensity.standard,
                    backgroundColor: primaryBg,
                    foregroundColor: primaryFg,
                  ),
                  onPressed: () => Navigator.of(
                    context,
                  ).pop(const _ReplyThreadAction.replyToRoot()),
                  icon: const Icon(Icons.reply_rounded, size: 18),
                  label: Text(
                    s.t('이 스레드에 답장', 'Reply to Thread'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _JumpToDateSheet extends StatelessWidget {
  const _JumpToDateSheet({
    required this.controller,
    required this.entries,
  });

  final HubController controller;
  final List<_ChatDateEntry> entries;

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final badgeBg = isDark ? AppColors.darkCard : AppColors.lightBg;
    final badgeBorder = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final badgeFg = isDark ? AppColors.darkSoft : AppColors.slateLightText;

    return AppSheetSafeArea(
      key: const ValueKey('jump-to-date-sheet'),
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 20),
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.of(context).size.height * 0.65,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Icon(Icons.calendar_month_rounded, size: 20, color: accentFg),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    s.t('날짜로 이동', 'Jump to Date'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                Semantics(
                  button: true,
                  label: s.t('닫기', 'Close'),
                  child: IconButton(
                    key: const ValueKey('jump-date-close-btn'),
                    tooltip: s.t('닫기', 'Close'),
                    visualDensity: VisualDensity.standard,
                    constraints: const BoxConstraints(
                      minWidth: 48,
                      minHeight: 48,
                    ),
                    style: IconButton.styleFrom(
                      minimumSize: const Size(48, 48),
                    ),
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                ),
              ],
            ),
            const Divider(height: 1),
            Flexible(
              child: ListView.separated(
                shrinkWrap: true,
                padding: const EdgeInsets.symmetric(vertical: 6),
                itemCount: entries.length,
                separatorBuilder: (_, _) => const Divider(height: 1),
                itemBuilder: (ctx, i) {
                  final entry = entries[i];
                  return Semantics(
                    button: true,
                    label:
                        '${entry.label} · ${s.t('${entry.messageCount}개 메시지', '${entry.messageCount} messages')}',
                    child: InkWell(
                      key: ValueKey('jump-date-item-${entry.firstMessageId}'),
                      borderRadius: BorderRadius.circular(10),
                      onTap: () =>
                          Navigator.of(context).pop(entry.firstMessageId),
                      child: ConstrainedBox(
                        constraints: const BoxConstraints(minHeight: 48),
                        child: Padding(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 10,
                          ),
                          child: Row(
                            children: [
                              Expanded(
                                child: Text(
                                  entry.label,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 14,
                                    fontWeight: FontWeight.w600,
                                  ),
                                ),
                              ),
                              const SizedBox(width: 8),
                              Container(
                                key: ValueKey(
                                  'jump-date-count-${entry.firstMessageId}',
                                ),
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 9,
                                  vertical: 3,
                                ),
                                decoration: BoxDecoration(
                                  color: badgeBg,
                                  borderRadius: BorderRadius.circular(999),
                                  border: Border.all(color: badgeBorder),
                                ),
                                child: Text(
                                  s.t(
                                    '${entry.messageCount}개',
                                    '${entry.messageCount}',
                                  ),
                                  style: TextStyle(
                                    fontSize: 12,
                                    fontWeight: FontWeight.w700,
                                    fontFeatures: const [
                                      FontFeature.tabularFigures(),
                                    ],
                                    color: badgeFg,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  );
                },
              ),
            ),
          ],
        ),
      ),
    );
  }
}

enum _RoomGalleryKind { image, file, link }

enum _RoomGalleryFilter { all, mediaAndFiles, links }

class _ExtractedGalleryLink {
  const _ExtractedGalleryLink({required this.url, this.label});

  final String url;
  final String? label;
}

final RegExp _kGalleryLinkScanRe = RegExp(
  r'\[([^\]\n]+)\]\(([^)\s]+)\)|(https?://[^\s<>"]+)',
  caseSensitive: false,
);

String _sanitizeExtractedGalleryUrl(String raw) {
  var cleaned = raw.trim();
  while (cleaned.isNotEmpty &&
      const {'<', '(', '[', '{', '"', "'"}.contains(cleaned[0])) {
    cleaned = cleaned.substring(1);
  }
  while (cleaned.isNotEmpty) {
    final last = cleaned[cleaned.length - 1];
    if (last == ')') {
      final opens = '('.allMatches(cleaned).length;
      final closes = ')'.allMatches(cleaned).length;
      if (closes > opens) {
        cleaned = cleaned.substring(0, cleaned.length - 1);
        continue;
      }
      break;
    }
    if (const {
      ']',
      '.',
      ',',
      ';',
      '>',
      '!',
      '?',
      ':',
      "'",
      '"',
      '…',
    }.contains(last)) {
      cleaned = cleaned.substring(0, cleaned.length - 1);
      continue;
    }
    break;
  }
  return cleaned;
}

bool _isSafeGalleryUrl(String url) {
  if (url.isEmpty) return false;
  if (url.contains(RegExp(r'[\s\x00-\x1f]'))) return false;
  if (url.startsWith('/')) {
    return !url.startsWith('//');
  }
  final uri = Uri.tryParse(url);
  if (uri == null || !uri.hasScheme) return false;
  final scheme = uri.scheme.toLowerCase();
  if (scheme != 'http' && scheme != 'https') return false;
  return uri.host.isNotEmpty;
}

List<_ExtractedGalleryLink> _extractSafeGalleryLinks(String text) {
  final out = <_ExtractedGalleryLink>[];
  for (final m in _kGalleryLinkScanRe.allMatches(text)) {
    final mdLabel = m.group(1);
    final rawTarget = m.group(2) ?? m.group(3) ?? '';
    final clean = _sanitizeExtractedGalleryUrl(rawTarget);
    if (!_isSafeGalleryUrl(clean)) continue;
    out.add(_ExtractedGalleryLink(url: clean, label: mdLabel));
  }
  return out;
}

class _RoomGalleryItem {
  const _RoomGalleryItem({
    required this.keyId,
    required this.kind,
    required this.messageId,
    required this.sender,
    required this.sentAt,
    required this.title,
    required this.subtitle,
    this.attachment,
    this.url,
  });

  final String keyId;
  final _RoomGalleryKind kind;
  final int messageId;
  final String sender;
  final String sentAt;
  final String title;
  final String subtitle;
  final MessageAttachment? attachment;
  final String? url;
}

class _RoomGalleryAction {
  const _RoomGalleryAction._({this.jumpMessageId, this.attachment});

  const _RoomGalleryAction.jump(int messageId)
      : this._(jumpMessageId: messageId);

  const _RoomGalleryAction.openAttachment(MessageAttachment attachment)
      : this._(attachment: attachment);

  final int? jumpMessageId;
  final MessageAttachment? attachment;
}

class _RoomGallerySheet extends StatefulWidget {
  const _RoomGallerySheet({
    required this.controller,
    required this.items,
  });

  final HubController controller;
  final List<_RoomGalleryItem> items;

  @override
  State<_RoomGallerySheet> createState() => _RoomGallerySheetState();
}

class _RoomGallerySheetState extends State<_RoomGallerySheet> {
  _RoomGalleryFilter _filter = _RoomGalleryFilter.all;
  String? _copiedKeyId;
  Timer? _copiedResetTimer;

  @override
  void dispose() {
    _copiedResetTimer?.cancel();
    super.dispose();
  }

  String _formatItemTime(String iso, AppStrings s) {
    try {
      final dt = DateTime.parse(iso).toLocal();
      return DateFormat(s.isEnglish ? 'MMM d, HH:mm' : 'M/d HH:mm').format(dt);
    } catch (_) {
      return '';
    }
  }

  Future<void> _copyLink(_RoomGalleryItem item, AppStrings s) async {
    final url = item.url;
    if (url == null || url.isEmpty) return;
    await Clipboard.setData(ClipboardData(text: url));
    if (!mounted) return;
    _copiedResetTimer?.cancel();
    setState(() => _copiedKeyId = item.keyId);
    _copiedResetTimer = Timer(const Duration(milliseconds: 1600), () {
      if (mounted && _copiedKeyId == item.keyId) {
        setState(() => _copiedKeyId = null);
      }
    });
    ScaffoldMessenger.maybeOf(context)
      ?..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(s.t('링크를 복사했습니다.', 'Link copied.')),
        ),
      );
  }

  IconData _iconForItem(_RoomGalleryItem item) {
    switch (item.kind) {
      case _RoomGalleryKind.image:
        return Icons.image_outlined;
      case _RoomGalleryKind.file:
        final att = item.attachment;
        if (att != null && att.isVideo) return Icons.videocam_outlined;
        if (att != null && att.isAudio) return Icons.audiotrack_rounded;
        return Icons.insert_drive_file_outlined;
      case _RoomGalleryKind.link:
        return Icons.link_rounded;
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final primaryBg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final primaryFg = isDark ? AppColors.darkBg : Colors.white;
    final subColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final titleColor = isDark ? AppColors.darkText : AppColors.lightText;
    final cardBg = isDark ? AppColors.darkCard : AppColors.lightBg;
    final cardBorder = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final chipSelectedBg =
        isDark ? AppColors.primaryBg : const Color(0xFFD8F3EE);
    final chipSelectedFg =
        isDark ? AppColors.primaryText : const Color(0xFF0A4F48);
    final chipUnselectedBg = isDark ? AppColors.darkCard : AppColors.lightCard;
    final chipUnselectedFg = isDark ? AppColors.darkSoft : AppColors.lightText;
    final copiedFg = isDark ? AppColors.emerald : AppColors.emeraldLightText;

    final allCount = widget.items.length;
    final mediaCount = widget.items
        .where(
          (e) =>
              e.kind == _RoomGalleryKind.image ||
              e.kind == _RoomGalleryKind.file,
        )
        .length;
    final linksCount = widget.items
        .where((e) => e.kind == _RoomGalleryKind.link)
        .length;

    final filtered = switch (_filter) {
      _RoomGalleryFilter.all => widget.items,
      _RoomGalleryFilter.mediaAndFiles => widget.items
          .where(
            (e) =>
                e.kind == _RoomGalleryKind.image ||
                e.kind == _RoomGalleryKind.file,
          )
          .toList(),
      _RoomGalleryFilter.links => widget.items
          .where((e) => e.kind == _RoomGalleryKind.link)
          .toList(),
    };

    Widget buildFilterChip({
      required Key chipKey,
      required _RoomGalleryFilter value,
      required String label,
      required int count,
    }) {
      final selected = _filter == value;
      final fg = selected ? chipSelectedFg : chipUnselectedFg;
      return ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 52),
        child: Center(
          child: Semantics(
            button: true,
            selected: selected,
            label: '$label ($count)',
            child: Tooltip(
              message: '$label ($count)',
              child: ChoiceChip(
                key: chipKey,
                selected: selected,
                showCheckmark: false,
                visualDensity: VisualDensity.standard,
                materialTapTargetSize: MaterialTapTargetSize.padded,
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 8,
                ),
                backgroundColor: chipUnselectedBg,
                selectedColor: chipSelectedBg,
                side: BorderSide(
                  color: selected ? accentFg : cardBorder,
                  width: selected ? 1.2 : 0.9,
                ),
                label: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      label,
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: selected
                            ? FontWeight.w700
                            : FontWeight.w600,
                        color: fg,
                      ),
                    ),
                    const SizedBox(width: 6),
                    Text(
                      '$count',
                      style: TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w800,
                        fontFeatures: const [FontFeature.tabularFigures()],
                        color: fg,
                      ),
                    ),
                  ],
                ),
                onSelected: (_) => setState(() => _filter = value),
              ),
            ),
          ),
        ),
      );
    }

    return AppSheetSafeArea(
      key: const ValueKey('room-gallery-sheet'),
      padding: const EdgeInsets.fromLTRB(16, 0, 16, 20),
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.of(context).size.height * 0.82,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Icon(Icons.perm_media_outlined, size: 20, color: accentFg),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    allCount == 0
                        ? s.t('미디어 · 파일 · 링크', 'Media, Files & Links')
                        : s.t(
                            '미디어 · 파일 · 링크 ($allCount)',
                            'Media, Files & Links ($allCount)',
                          ),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                      fontFeatures: const [FontFeature.tabularFigures()],
                      color: titleColor,
                    ),
                  ),
                ),
                Semantics(
                  button: true,
                  label: s.t('닫기', 'Close'),
                  child: IconButton(
                    key: const ValueKey('room-gallery-close-btn'),
                    tooltip: s.t('닫기', 'Close'),
                    visualDensity: VisualDensity.standard,
                    constraints: const BoxConstraints(
                      minWidth: 48,
                      minHeight: 48,
                    ),
                    style: IconButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                ),
              ],
            ),
            const Divider(height: 1),
            if (widget.items.isNotEmpty) ...[
              const SizedBox(height: 6),
              ConstrainedBox(
                constraints: const BoxConstraints(minHeight: 52),
                child: SingleChildScrollView(
                  scrollDirection: Axis.horizontal,
                  child: Row(
                    children: [
                      buildFilterChip(
                        chipKey: const ValueKey('gallery-filter-all'),
                        value: _RoomGalleryFilter.all,
                        label: s.t('전체', 'All'),
                        count: allCount,
                      ),
                      const SizedBox(width: 8),
                      buildFilterChip(
                        chipKey: const ValueKey('gallery-filter-media'),
                        value: _RoomGalleryFilter.mediaAndFiles,
                        label: s.t('미디어 · 파일', 'Media & Files'),
                        count: mediaCount,
                      ),
                      const SizedBox(width: 8),
                      buildFilterChip(
                        chipKey: const ValueKey('gallery-filter-links'),
                        value: _RoomGalleryFilter.links,
                        label: s.t('링크', 'Links'),
                        count: linksCount,
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 4),
            ],
            if (widget.items.isEmpty)
              Padding(
                key: const ValueKey('room-gallery-empty-state'),
                padding: const EdgeInsets.symmetric(
                  vertical: 28,
                  horizontal: 8,
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      Icons.perm_media_outlined,
                      size: 36,
                      color: accentFg,
                    ),
                    const SizedBox(height: 10),
                    Text(
                      s.t(
                        '공유된 미디어, 파일, 링크가 아직 없습니다.\n대화방에 파일이나 링크를 공유하면 여기에 모아볼 수 있어요.',
                        'No media, files, or links shared yet.\nAttachments and links sent in this room will appear here.',
                      ),
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 13, color: subColor),
                    ),
                    const SizedBox(height: 16),
                    Semantics(
                      button: true,
                      label: s.t('대화로 돌아가기', 'Back to chat'),
                      child: FilledButton(
                        key: const ValueKey('room-gallery-empty-cta'),
                        style: FilledButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                          tapTargetSize: MaterialTapTargetSize.padded,
                          backgroundColor: primaryBg,
                          foregroundColor: primaryFg,
                        ),
                        onPressed: () => Navigator.of(context).pop(),
                        child: Text(s.t('대화로 돌아가기', 'Back to chat')),
                      ),
                    ),
                  ],
                ),
              )
            else if (filtered.isEmpty)
              Padding(
                key: const ValueKey('room-gallery-filter-empty'),
                padding: const EdgeInsets.symmetric(
                  vertical: 24,
                  horizontal: 8,
                ),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      _filter == _RoomGalleryFilter.links
                          ? Icons.link_off_rounded
                          : Icons.folder_off_outlined,
                      size: 32,
                      color: subColor,
                    ),
                    const SizedBox(height: 10),
                    Text(
                      _filter == _RoomGalleryFilter.links
                          ? s.t(
                              '이 대화방에 공유된 링크가 없습니다.',
                              'No links shared in this room yet.',
                            )
                          : s.t(
                              '이 대화방에 공유된 미디어·파일이 없습니다.',
                              'No media or files shared in this room yet.',
                            ),
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 13, color: subColor),
                    ),
                    const SizedBox(height: 14),
                    Semantics(
                      button: true,
                      label: s.t('전체 보기', 'Show all'),
                      child: FilledButton(
                        style: FilledButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                          tapTargetSize: MaterialTapTargetSize.padded,
                          backgroundColor: primaryBg,
                          foregroundColor: primaryFg,
                        ),
                        onPressed: () =>
                            setState(() => _filter = _RoomGalleryFilter.all),
                        child: Text(s.t('전체 보기', 'Show all')),
                      ),
                    ),
                  ],
                ),
              )
            else
              Flexible(
                child: ListView.separated(
                  shrinkWrap: true,
                  padding: const EdgeInsets.symmetric(vertical: 6),
                  itemCount: filtered.length,
                  separatorBuilder: (_, _) => const Divider(height: 1),
                  itemBuilder: (ctx, i) {
                    final item = filtered[i];
                    final isLink = item.kind == _RoomGalleryKind.link;
                    final isCopied = _copiedKeyId == item.keyId;
                    final timeStr = _formatItemTime(item.sentAt, s);
                    final actionTooltip = isLink
                        ? s.t('링크 복사', 'Copy link')
                        : s.t('첨부파일 열기', 'Open attachment');
                    return Row(
                      crossAxisAlignment: CrossAxisAlignment.center,
                      children: [
                        Expanded(
                          child: Semantics(
                            button: true,
                            label: '$actionTooltip: ${item.title}',
                            child: Tooltip(
                              message: actionTooltip,
                              child: InkWell(
                                key: ValueKey('gallery-item-${item.keyId}'),
                                borderRadius: BorderRadius.circular(10),
                                onTap: isLink
                                    ? () => unawaited(_copyLink(item, s))
                                    : () => Navigator.of(context).pop(
                                        _RoomGalleryAction.openAttachment(
                                          item.attachment!,
                                        ),
                                      ),
                                child: ConstrainedBox(
                                  constraints: const BoxConstraints(
                                    minHeight: 56,
                                  ),
                                  child: Padding(
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: 4,
                                      vertical: 8,
                                    ),
                                    child: Row(
                                      children: [
                                        Container(
                                          width: 40,
                                          height: 40,
                                          decoration: BoxDecoration(
                                            color: cardBg,
                                            borderRadius: BorderRadius.circular(
                                              10,
                                            ),
                                            border: Border.all(
                                              color: cardBorder,
                                            ),
                                          ),
                                          child: Icon(
                                            isCopied
                                                ? Icons.check_rounded
                                                : _iconForItem(item),
                                            size: 20,
                                            color: isCopied
                                                ? copiedFg
                                                : accentFg,
                                          ),
                                        ),
                                        const SizedBox(width: 10),
                                        Expanded(
                                          child: Column(
                                            crossAxisAlignment:
                                                CrossAxisAlignment.start,
                                            children: [
                                              Text(
                                                item.title,
                                                maxLines: 1,
                                                overflow: TextOverflow.ellipsis,
                                                style: TextStyle(
                                                  fontSize: 13.5,
                                                  fontWeight: FontWeight.w700,
                                                  color: titleColor,
                                                ),
                                              ),
                                              const SizedBox(height: 2),
                                              Text(
                                                isCopied
                                                    ? s.t(
                                                        '링크 복사됨',
                                                        'Link copied',
                                                      )
                                                    : item.subtitle,
                                                maxLines: 1,
                                                overflow: TextOverflow.ellipsis,
                                                style: TextStyle(
                                                  fontSize: 12,
                                                  color: isCopied
                                                      ? copiedFg
                                                      : subColor,
                                                ),
                                              ),
                                              const SizedBox(height: 2),
                                              Row(
                                                children: [
                                                  Flexible(
                                                    child: Text(
                                                      item.sender,
                                                      maxLines: 1,
                                                      overflow:
                                                          TextOverflow.ellipsis,
                                                      style: TextStyle(
                                                        fontSize: 11,
                                                        fontWeight:
                                                            FontWeight.w600,
                                                        color: subColor,
                                                      ),
                                                    ),
                                                  ),
                                                  if (timeStr.isNotEmpty) ...[
                                                    const SizedBox(width: 6),
                                                    Text(
                                                      timeStr,
                                                      style: TextStyle(
                                                        fontSize: 11,
                                                        fontFeatures: const [
                                                          FontFeature
                                                              .tabularFigures(),
                                                        ],
                                                        color: subColor,
                                                      ),
                                                    ),
                                                  ],
                                                ],
                                              ),
                                            ],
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
                        Semantics(
                          button: true,
                          label: s.t('메시지로 이동', 'Jump to message'),
                          child: IconButton(
                            key: ValueKey('gallery-jump-${item.keyId}'),
                            tooltip: s.t('메시지로 이동', 'Jump to message'),
                            visualDensity: VisualDensity.standard,
                            constraints: const BoxConstraints(
                              minWidth: 48,
                              minHeight: 48,
                            ),
                            style: IconButton.styleFrom(
                              minimumSize: const Size(48, 48),
                              tapTargetSize: MaterialTapTargetSize.padded,
                            ),
                            icon: Icon(
                              Icons.arrow_outward_rounded,
                              size: 20,
                              color: accentFg,
                            ),
                            onPressed: () => Navigator.of(
                              context,
                            ).pop(_RoomGalleryAction.jump(item.messageId)),
                          ),
                        ),
                      ],
                    );
                  },
                ),
              ),
          ],
        ),
      ),
    );
  }
}
