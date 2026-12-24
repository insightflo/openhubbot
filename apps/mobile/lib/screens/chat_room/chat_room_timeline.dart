part of '../chat_room_screen.dart';

/// Timeline message tiles (`_buildTimelineItem`), attachment tiles,
/// message action sheets, split-topic/task helpers, the full-message
/// viewer, and the partial-copy sheet for `_ChatRoomScreenState`.
extension _ChatRoomTimeline on _ChatRoomScreenState {
  static const double _kStickyDateSlotHeight = 48.0;

  /// Coalesces sticky-date recomputations to at most one post-frame pass so
  /// scrolling never triggers a setState per pixel.
  void _scheduleStickyDateSync() {
    if (_stickyDateSyncScheduled) return;
    _stickyDateSyncScheduled = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _stickyDateSyncScheduled = false;
      if (!mounted) return;
      _syncStickyDateFromLayout();
    });
  }

  bool get _stickySlotWillShift => !_landedAtUnreadDivider || _isUserDragging;

  void _applyStickyDateState(
    String dayKey,
    String iso,
    String label,
    bool visible,
  ) {
    if (dayKey == _stickyDateKey &&
        iso == _stickyDateIso &&
        label == _stickyDateLabel &&
        visible == _stickyDateVisible) {
      return;
    }
    if (visible != _stickyDateVisible) {
      // A running programmatic animation has a fixed pixel target and would
      // override the offset shift; wait for its ScrollEndNotification.
      if (!_isUserDragging &&
          _scrollCtrl.hasClients &&
          _scrollCtrl.position.isScrollingNotifier.value) {
        return;
      }
      // Consumed by [_StickySlotScrollPhysics] when the resized list lays out.
      // Not while resting on the unread landing: keeping the offset moves the
      // divider down with the list top instead of sliding it under the slot.
      if (_stickySlotWillShift) {
        _stickySlotShift += visible
            ? _kStickyDateSlotHeight
            : -_kStickyDateSlotHeight;
      }
    }
    _mutate(() {
      _stickyDateKey = dayKey;
      _stickyDateIso = iso;
      _stickyDateLabel = label;
      _stickyDateVisible = visible;
    });
  }

  void _syncStickyDateFromLayout() {
    if (!mounted) return;
    final timeline = _stickyTimeline;
    final viewportObj = _timelineViewportKey.currentContext
        ?.findRenderObject();
    if (timeline.isEmpty ||
        viewportObj is! RenderBox ||
        !viewportObj.attached ||
        !viewportObj.hasSize) {
      _stickyTopItem = null;
      _applyStickyDateState('', '', '', false);
      return;
    }
    final listTop = viewportObj.localToGlobal(Offset.zero).dy;
    final willShift = _stickySlotWillShift;
    // When shifting, measure against the invariant collapsed/docked edges so
    // showing the slot cannot flip the decision back (flicker at a boundary).
    // When shift is suppressed (resting on unread landing), measure against
    // the live [listTop] so both states evaluate the exact same scroll offset.
    final collapsedTop = willShift
        ? listTop - (_stickyDateVisible ? _kStickyDateSlotHeight : 0.0)
        : listTop;
    final dockedTop = willShift
        ? collapsedTop + _kStickyDateSlotHeight
        : listTop;
    TimelineMessage? topItem;
    for (final item in timeline) {
      final box = _messageItemKeys[item.primary.id]?.currentContext
          ?.findRenderObject();
      if (box is! RenderBox || !box.attached || !box.hasSize) continue;
      final top = box.localToGlobal(Offset.zero).dy;
      if (top + box.size.height > dockedTop) {
        topItem = item;
        break;
      }
    }
    if (topItem == null) {
      _stickyTopItem = null;
      _applyStickyDateState('', '', '', false);
      return;
    }
    _stickyTopItem = topItem;
    final dayKey = _dateKey(topItem.primary.sentAt);
    if (dayKey.isEmpty) {
      _applyStickyDateState('', '', '', false);
      return;
    }
    TimelineMessage? anchor;
    for (final item in timeline) {
      if (_dateKey(item.primary.sentAt) == dayKey) {
        anchor = item;
        break;
      }
    }
    final anchorItem = anchor ?? topItem;
    bool show = false;
    final anchorBox = _messageItemKeys[anchorItem.primary.id]?.currentContext
        ?.findRenderObject();
    if (anchorBox is! RenderBox ||
        !anchorBox.attached ||
        !anchorBox.hasSize) {
      // The day's inline pill anchor is far above the built viewport (or not
      // laid out), so the inline pill is definitely scrolled off-screen.
      show = anchor == null ? false : true;
    } else {
      final anchorTop = anchorBox.localToGlobal(Offset.zero).dy;
      // Item top padding (8) + inline pill (2 + 48 + 6) is 64dp; reveal the
      // sticky pill only once all of it has scrolled past the top edge.
      show = anchorTop < collapsedTop - 64.0;
    }
    final s = AppStrings.of(context, widget.controller);
    final iso = anchorItem.primary.sentAt;
    final label = _formatDateBadge(iso, s);
    _applyStickyDateState(dayKey, iso, label, show);
  }

  /// Date pill docked above the message list (never overlaid on it), so it
  /// cannot cover cards or bubbles.
  Widget _buildStickyDateSlot(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required List<TimelineMessage> timeline,
    required int leadingOffset,
    required int totalListItems,
  }) {
    final fg = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    return SizedBox(
      key: const ValueKey('sticky-date-slot'),
      height: _kStickyDateSlotHeight,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 12),
        child: Center(
          child: Semantics(
            button: true,
            label: '$_stickyDateLabel · ${s.t('날짜로 이동', 'Jump to date')}',
            child: Tooltip(
              message: s.t('날짜로 이동', 'Jump to date'),
              child: Material(
                color: Colors.transparent,
                child: InkWell(
                  key: const ValueKey('sticky-date-pill'),
                  borderRadius: BorderRadius.circular(999),
                  onTap: () => unawaited(
                    _openJumpToDateSheet(
                      s,
                      timeline,
                      leadingOffset: leadingOffset,
                      totalItems: totalListItems,
                    ),
                  ),
                  // Long-press keeps opening actions for the topmost visible
                  // message.
                  onLongPress: () {
                    final top = _stickyTopItem;
                    if (top != null) {
                      _showMessageActions(context, top);
                    }
                  },
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(
                      minWidth: 48,
                      minHeight: 48,
                    ),
                    child: Align(
                      widthFactor: 1.0,
                      alignment: Alignment.center,
                      child: Container(
                        key: const ValueKey('sticky-date-pill-chip'),
                        constraints: const BoxConstraints(minHeight: 32),
                        padding: const EdgeInsets.symmetric(
                          horizontal: 13,
                          vertical: 5,
                        ),
                        decoration: BoxDecoration(
                          color: isDark
                              ? AppColors.darkCard
                              : AppColors.lightCard,
                          borderRadius: BorderRadius.circular(999),
                          border: Border.all(
                            color: isDark
                                ? AppColors.darkBorder
                                : AppColors.lightBorder,
                            width: 0.8,
                          ),
                        ),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Icon(
                              Icons.calendar_today_rounded,
                              size: 12,
                              color: fg,
                            ),
                            const SizedBox(width: 5),
                            Flexible(
                              child: Text(
                                _stickyDateLabel,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 11.5,
                                  fontWeight: FontWeight.w600,
                                  color: fg,
                                ),
                              ),
                            ),
                            const SizedBox(width: 2),
                            Icon(
                              Icons.expand_more_rounded,
                              size: 15,
                              color: fg,
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildTimelineItem(
    BuildContext context, {
    required AppStrings s,
    required List<TimelineMessage> timeline,
    required int index,
    required Map<int, ChatMessage> msgById,
    required Map<int, List<ChatMessage>> repliesByParentId,
    required bool isDark,
    required bool isGroup,
    required int leadingOffset,
    required int totalListItems,
    required int? activeSearchMsgId,
  }) {
    final item = timeline[index];
    final m = item.primary;
    final prev = index > 0 ? timeline[index - 1] : null;
    final next = index + 1 < timeline.length ? timeline[index + 1] : null;
    final isMine = widget.controller.isMySender(m.fromId);
    final isBotPair = widget.roomId.startsWith('peer:');
    final pairIds = isBotPair
        ? HubController.parseBotPairRoomId(widget.roomId)
        : null;
    final isPeerB =
        !isMine && isBotPair && pairIds != null && m.fromId == pairIds.$2;
    final alignRight = isMine || isPeerB;

    final curDate = _dateKey(m.sentAt);
    final prevDate = prev != null ? _dateKey(prev.primary.sentAt) : '';
    final nextDate = next != null ? _dateKey(next.primary.sentAt) : '';
    final showDatePill = curDate.isNotEmpty && curDate != prevDate;

    final curTime = _parseMessageTime(m.sentAt);
    final prevTime = prev != null ? _parseMessageTime(prev.primary.sentAt) : null;
    final nextTime = next != null ? _parseMessageTime(next.primary.sentAt) : null;

    final curKey = _senderGroupKey(item, isGroup);
    final prevKey = prev != null ? _senderGroupKey(prev, isGroup) : '';
    final nextKey = next != null ? _senderGroupKey(next, isGroup) : '';

    final showUnreadDivider =
        _firstUnreadMsgId != null && item.ids.contains(_firstUnreadMsgId);
    final nextHasUnreadDivider =
        next != null &&
        _firstUnreadMsgId != null &&
        next.ids.contains(_firstUnreadMsgId);

    final showTimeGapPill =
        prev != null && !showDatePill && _isTimeGap(prevTime, curTime);
    final nextHasTimeGap =
        next != null && curDate == nextDate && _isTimeGap(curTime, nextTime);

    final isSameGroupAsPrev =
        prev != null &&
        !showDatePill &&
        !showUnreadDivider &&
        !showTimeGapPill &&
        curKey == prevKey &&
        _withinGroupWindow(prevTime, curTime, const Duration(minutes: 5));
    final isFirstInGroup = !isSameGroupAsPrev;

    final nextInSameGroup =
        next != null &&
        curKey == nextKey &&
        curDate == nextDate &&
        !nextHasUnreadDivider &&
        !nextHasTimeGap &&
        _withinGroupWindow(curTime, nextTime, const Duration(minutes: 5));

    final isCompact = _chatDensity == _ChatDensity.compact;
    final isStarred = _isTimelineItemStarred(item);
    final reactions = _reactionsForMessage(m.id);
    final threadReplies = repliesByParentId[m.id] ?? const <ChatMessage>[];
    final isSelected = _isSelectionMode && _selectedMsgIds.contains(m.id);

    final senderName = widget.controller.senderLabelFor(m);
    final senderIsHuman =
        widget.controller.peerById(m.fromId)?.isHuman ?? false;
    // Group fan-out routes render `→ <PeerName>` only for real peer targets.
    // When a message is addressed to the room itself (`grp:...`, `task:...`,
    // `all`, or this room id) the label would leak the raw room id (for
    // example `→ grp:infra`) next to the sender name, so suppress it.
    bool isRawRoomIdTarget(String targetId) {
      final t = targetId.trim();
      if (t == 'all' || t.startsWith('grp:') || t.startsWith('task:')) {
        return true;
      }
      if (HubController.normalizeRoomId(t) ==
          HubController.normalizeRoomId(widget.roomId)) {
        return true;
      }
      return widget.controller.peerById(t) == null && t == widget.roomId;
    }

    final botToBotSuffix =
        (!isMine &&
            isGroup &&
            item.recipients.length == 1 &&
            !widget.controller.isMySender(m.toId) &&
            !isRawRoomIdTarget(m.toId))
        ? ' → ${widget.controller.peerLabelById(m.toId)}'
        : '';
    final singleTargetRoute = (isMine &&
        isGroup &&
        item.recipients.length == 1 &&
        !isRawRoomIdTarget(item.recipients.first.peerId))
        ? '→ ${widget.controller.peerLabelById(item.recipients.first.peerId)}'
        : null;

    // Resolve quoted reply from loaded messages OR server-supplied reply preview.
    final quotedMsg = m.replyToId != null ? msgById[m.replyToId!] : null;
    String? quoteWho;
    String? quoteBody;
    if (quotedMsg != null) {
      quoteWho = widget.controller.senderLabelFor(quotedMsg);
      quoteBody = quotedMsg.text.trim().isNotEmpty
          ? quotedMsg.text.trim()
          : (quotedMsg.attachments.isNotEmpty
                ? s.t('📎 첨부파일', '📎 Attachment')
                : s.t('원본 메시지', 'Original message'));
    } else if (m.replyToId != null &&
        ((m.replyToText?.trim().isNotEmpty ?? false) ||
            (m.replyToAlias?.trim().isNotEmpty ?? false))) {
      if (m.replyToFromId != null && m.replyToFromId!.trim().isNotEmpty) {
        quoteWho = widget.controller.isMySender(m.replyToFromId!)
            ? s.t('나', 'Me')
            : widget.controller.peerLabelById(m.replyToFromId!);
      } else {
        quoteWho = m.replyToAlias?.trim() ?? s.t('메시지', 'Message');
      }
      quoteBody = m.replyToText?.trim().isNotEmpty == true
          ? m.replyToText!.trim()
          : s.t('원본 메시지', 'Original message');
    }

    final approval = _approvalForMessage(m);
    // Inline report links (`[[report:<id>|<title>]]`) are stripped from the
    // bubble body first, then re-surfaced as tappable link cards below the
    // text, so raw marker tags never leak into the chat bubble.
    final reportLinks = parseReportMarkers(m.text);
    final markerStrippedText = reportLinks.isEmpty
        ? m.text
        : stripReportMarkers(m.text);
    final parsedChoices = !isMine
        ? extractMessageChoices(markerStrippedText)
        : ParsedMessageChoices(
            bodyText: markerStrippedText,
            choices: const [],
          );
    final displayText = parsedChoices.choices.isNotEmpty
        ? parsedChoices.bodyText
        : markerStrippedText;
    final reportParse = !isMine
        ? parseHubBotReportCard(markerStrippedText)
        : null;
    final hasReportCard = reportParse != null && !reportParse.card.isEmpty;
    final splitTopicMatch = _kSplitTopicNoticeRegex.firstMatch(m.text);
    final splitTopicTaskId = splitTopicMatch != null
        ? int.tryParse(splitTopicMatch.group(1)!)
        : null;
    final choicesDisabled = _sending || _consumedChoiceMsgIds.contains(m.id);

    final bubbleBg = isMine
        ? (isDark ? AppColors.myBubbleDark : AppColors.myBubbleLight)
        : isPeerB
        ? (isDark ? AppColors.peerBubbleDark : AppColors.peerBubbleLight)
        : (isDark ? AppColors.peerBubbleDark : AppColors.peerBubbleLight);
    final bubbleFg = isMine
        ? (isDark ? AppColors.myBubbleTextDark : AppColors.myBubbleText)
        : isPeerB
        ? (isDark ? const Color(0xFFEEF3FB) : const Color(0xFF111827))
        : (isDark ? const Color(0xFFEEF3FB) : const Color(0xFF111827));
    // Crisp 1px hairline on dark bubbles (Concept 2), subtle warm border on
    // light incoming bubbles; Peer B keeps a distinct slate surface that is
    // never equal to the human Mint-Teal outgoing bubble.
    final bubbleBorder = isDark && alignRight
        ? Border.all(
            color: isMine
                ? AppColors.myBubbleDarkBorder
                : AppColors.peerBubbleDarkBorder,
            width: 1,
          )
        : (!isDark && isPeerB)
        ? Border.all(color: AppColors.lightBorder, width: 0.8)
        : null;
    final peerAccent = AppColors.avatarColorFor(m.fromId);
    final showTime = !nextInSameGroup;
    final showUnread = item.undeliveredCount > 0;

    final showQuickSpeak = !isMine && displayText.trim().isNotEmpty;
    final isSpeakingThis = _speakingMsgId == m.id;
    final avatarSize = isCompact ? 28.0 : 36.0;

    final senderPeer = widget.controller.peerById(m.fromId);
    // HubBot is a virtual resident (lives on controller.hubbot, not peers),
    // so its messages have senderPeer == null and previously fell through to
    // the generic monogram box. Detect them explicitly so they render the
    // Concept A character avatar.
    final hubbot = widget.controller.hubbot;
    final cleanFromId = m.fromId.trim().toLowerCase();
    final isHubBotMsg =
        cleanFromId == 'hubbot' ||
        m.fromId == 'direct:hubbot' ||
        (senderPeer == null &&
            (m.fromAlias == '허브봇' || m.fromAlias == 'HubBot'));
    // HubBot's server-configured character; the built-in default ('spark')
    // renders the Concept A character image, so only a non-default pick
    // overrides it.
    Widget buildPeerAvatar() {
      return SizedBox(
        width: avatarSize,
        child: isFirstInGroup
            ? (isHubBotMsg
                  ? BotAvatarWidget(
                      key: ValueKey('msg-avatar-${m.id}'),
                      peerId: 'hubbot',
                      size: avatarSize,
                      characterOverride: hubbotCharacterOverride(
                        hubbot?.avatarId,
                      ),
                      colorOverride: hubbotColorOverride(hubbot?.avatarColor),
                      isOffline: hubbot?.online == false,
                      slimeState: resolveBotSlimeState(
                        status: hubbot?.online == false
                            ? 'offline'
                            : (hubbot?.status ?? 'online'),
                        activity: hubbot?.activity,
                        isBusy: hubbot?.isWorking ?? false,
                      ),
                      // Static message-row avatar: only actively working
                      // HubBot drives the continuous slime ticker.
                      animate: isBotActivelyEngaged(
                        activity: hubbot?.activity,
                        status: hubbot?.status,
                      ),
                      fallbackMonogram: _monogram(senderName),
                      semanticLabel: s.t('허브봇 아바타', 'HubBot avatar'),
                    )
                  : senderPeer != null && !senderPeer.isHuman
                  ? BotAvatarWidget(
                      key: ValueKey('msg-avatar-${m.id}'),
                      peer: senderPeer,
                      size: avatarSize,
                      isOffline: !senderPeer.isOnline,
                      slimeState: resolveBotSlimeState(
                        status: senderPeer.status,
                        activity: senderPeer.activity,
                        isBusy: senderPeer.isWorking,
                      ),
                      // Static message-row avatar: only actively working
                      // bots drive the continuous slime ticker.
                      animate: isBotActivelyEngaged(
                        activity: senderPeer.activity,
                        status: senderPeer.status,
                      ),
                      fallbackMonogram: _monogram(senderName),
                    )
                  : Container(
                      key: ValueKey('msg-avatar-${m.id}'),
                      width: avatarSize,
                      height: avatarSize,
                      decoration: BoxDecoration(
                        gradient: LinearGradient(
                          begin: Alignment.topLeft,
                          end: Alignment.bottomRight,
                          colors: [
                            peerAccent,
                            Color.lerp(peerAccent, Colors.black, 0.16)!,
                          ],
                        ),
                        borderRadius: BorderRadius.circular(
                          AppRadius.avatar(avatarSize),
                        ),
                        boxShadow: [
                          BoxShadow(
                            color: Colors.black.withValues(
                              alpha: isDark ? 0.28 : 0.10,
                            ),
                            blurRadius: 3,
                            offset: const Offset(0, 1),
                          ),
                        ],
                      ),
                      alignment: Alignment.center,
                      child: Text(
                        _monogram(senderName),
                        style: TextStyle(
                          fontSize: isCompact ? 10.5 : 12,
                          fontWeight: FontWeight.w700,
                          color: Colors.white,
                        ),
                      ),
                    ))
            : null,
      );
    }

    Widget buildMetaColumn({required bool alignRight}) {
      if (!showUnread && !showTime && !showQuickSpeak && !isStarred) {
        return const SizedBox.shrink();
      }
      return Padding(
        padding: EdgeInsets.only(
          left: alignRight ? 0 : 6,
          right: alignRight ? 6 : 0,
          bottom: 2,
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: alignRight
              ? CrossAxisAlignment.end
              : CrossAxisAlignment.start,
          children: [
            if (isStarred)
              Padding(
                padding: const EdgeInsets.only(bottom: 3),
                child: Semantics(
                  label: s.t('즐겨찾기된 메시지', 'Starred message'),
                  child: Tooltip(
                    message: s.t('즐겨찾기됨', 'Starred'),
                    child: Container(
                      key: ValueKey('msg-star-indicator-${m.id}'),
                      padding: const EdgeInsets.symmetric(
                        horizontal: 5,
                        vertical: 2,
                      ),
                      decoration: BoxDecoration(
                        color: isDark ? AppColors.darkCard : Colors.white,
                        borderRadius: BorderRadius.circular(999),
                        border: Border.all(
                          color:
                              (isDark
                                      ? AppColors.amber
                                      : AppColors.amberLightText)
                                  .withValues(alpha: 0.45),
                          width: 0.8,
                        ),
                      ),
                      child: Text(
                        '★',
                        style: TextStyle(
                          fontSize: 10.5,
                          fontWeight: FontWeight.w800,
                          height: 1.0,
                          color: isDark
                              ? AppColors.amber
                              : AppColors.amberLightText,
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            if (showQuickSpeak)
              Padding(
                padding: const EdgeInsets.only(bottom: 3),
                child: Tooltip(
                  message: isSpeakingThis
                      ? s.t('읽기 중지', 'Stop reading')
                      : s.t('음성으로 듣기', 'Listen'),
                  child: InkWell(
                    key: ValueKey('msg-speak-${m.id}'),
                    borderRadius: BorderRadius.circular(999),
                    onTap: () => _toggleSpeakMessage(m),
                    child: Padding(
                      padding: const EdgeInsets.all(2),
                      child: Icon(
                        isSpeakingThis
                            ? Icons.stop_circle_outlined
                            : Icons.volume_up_outlined,
                        size: 15,
                        color: isSpeakingThis
                            ? (isDark ? AppColors.teal : AppColors.lightTeal)
                            : (isDark
                                  ? const Color(0xFF8C9DB5)
                                  : const Color(0xFF4B6160)),
                      ),
                    ),
                  ),
                ),
              ),
            if (showUnread)
              Text(
                '${item.undeliveredCount}',
                key: ValueKey('unread-count-${m.id}'),
                style: TextStyle(
                  fontSize: 10.5,
                  fontWeight: FontWeight.w800,
                  height: 1.15,
                  color: isDark
                      ? AppColors.chatUnreadDark
                      : AppColors.chatUnreadLight,
                ),
              ),
            if (showTime)
              Text(
                _formatClock(m.sentAt, s),
                style: TextStyle(
                  fontSize: 10,
                  height: 1.2,
                  color: isDark
                      ? const Color(0xFF9EB0C8)
                      : const Color(0xFF334948),
                ),
              ),
          ],
        ),
      );
    }

        // Document-style incoming reply: quiet inline meta (star / listen /
        // time / unread) that sits next to the sender name instead of a
        // bulky side column.
        Widget buildDocMeta() {
          final parts = <Widget>[];
          final metaMuted = isDark
              ? const Color(0xFF8FA1BA)
              : const Color(0xFF6B7A90);
          final amberFg = isDark
              ? AppColors.amber
              : AppColors.amberLightText;
          if (isStarred) {
            parts.add(
              Padding(
                padding: const EdgeInsets.only(left: 6),
                child: Semantics(
                  label: s.t('즐겨찾기된 메시지', 'Starred message'),
                  child: Container(
                    key: ValueKey('msg-star-indicator-${m.id}'),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 5,
                      vertical: 1,
                    ),
                    decoration: BoxDecoration(
                      // Explicit soft amber surface so the ★ chip stays legible
                      // on the neutral chat canvas in both themes (WCAG AA).
                      color: isDark
                          ? const Color(0xFF2C2313)
                          : const Color(0xFFFFF7E8),
                      borderRadius: BorderRadius.circular(999),
                      border: Border.all(
                        color: amberFg.withValues(alpha: 0.45),
                        width: 0.8,
                      ),
                    ),
                    child: Text(
                      '★',
                      style: TextStyle(
                        fontSize: 10,
                        fontWeight: FontWeight.w800,
                        height: 1.0,
                        color: amberFg,
                      ),
                    ),
                  ),
                ),
              ),
            );
          }
          if (showQuickSpeak) {
            parts.add(
              Tooltip(
                message: isSpeakingThis
                    ? s.t('읽기 중지', 'Stop reading')
                    : s.t('음성으로 듣기', 'Listen'),
                child: InkWell(
                  key: ValueKey('msg-speak-${m.id}'),
                  borderRadius: BorderRadius.circular(999),
                  onTap: () => _toggleSpeakMessage(m),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 4,
                      vertical: 2,
                    ),
                    child: Icon(
                      isSpeakingThis
                          ? Icons.stop_circle_outlined
                          : Icons.volume_up_outlined,
                      size: 15,
                      color: isSpeakingThis
                          ? (isDark ? AppColors.teal : AppColors.lightTeal)
                          : metaMuted,
                    ),
                  ),
                ),
              ),
            );
          }
          if (showUnread) {
            parts.add(
              Padding(
                padding: const EdgeInsets.only(left: 4),
                child: Text(
                  '${item.undeliveredCount}',
                  key: ValueKey('unread-count-${m.id}'),
                  style: TextStyle(
                    fontSize: 10.5,
                    fontWeight: FontWeight.w800,
                    height: 1.15,
                    fontFeatures: const [FontFeature.tabularFigures()],
                    color: isDark
                        ? AppColors.chatUnreadDark
                        : AppColors.chatUnreadLight,
                  ),
                ),
              ),
            );
          }
          if (showTime) {
            parts.add(
              Padding(
                padding: const EdgeInsets.only(left: 6),
                child: Text(
                  _formatClock(m.sentAt, s),
                  style: TextStyle(
                    fontSize: 11,
                    height: 1.2,
                    fontWeight: FontWeight.w500,
                    fontFeatures: const [FontFeature.tabularFigures()],
                    color: metaMuted,
                  ),
                ),
              ),
            );
          }
          if (parts.isEmpty) return const SizedBox.shrink();
          return Row(mainAxisSize: MainAxisSize.min, children: parts);
        }

        // Quiet utility footer (copy / reply) under every bot reply.
        Widget buildDocFooter() {
          final footerMuted = isDark
              ? const Color(0xFF8FA1BA)
              : const Color(0xFF6B7A90);
          Widget action({
            required Key key,
            required IconData icon,
            required String label,
            required VoidCallback onTap,
          }) {
            return Semantics(
              button: true,
              label: label,
              child: Material(
                color: Colors.transparent,
                child: InkWell(
                  key: key,
                  borderRadius: BorderRadius.circular(AppRadius.sm),
                  onTap: onTap,
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(
                      minWidth: 52,
                      minHeight: 44,
                    ),
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 6),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Icon(icon, size: 14, color: footerMuted),
                          const SizedBox(width: 4),
                          Text(
                            label,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 11.5,
                              fontWeight: FontWeight.w600,
                              height: 1.2,
                              color: footerMuted,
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

          return Row(
            key: ValueKey('msg-utility-footer-${m.id}'),
            mainAxisSize: MainAxisSize.min,
            children: [
              action(
                key: ValueKey('msg-copy-${m.id}'),
                icon: Icons.content_copy_rounded,
                label: s.t('복사', 'Copy'),
                onTap: () {
                  Clipboard.setData(ClipboardData(text: m.text));
                  ScaffoldMessenger.of(context)
                    ..hideCurrentSnackBar()
                    ..showSnackBar(
                      SnackBar(
                        duration: const Duration(seconds: 2),
                        content: Text(s.t('복사되었습니다.', 'Copied.')),
                      ),
                    );
                },
              ),
              const SizedBox(width: 2),
              action(
                key: ValueKey('msg-reply-${m.id}'),
                icon: Icons.reply_rounded,
                label: s.t('답글', 'Reply'),
                onTap: () {
                  _mutate(() => _replyTo = m);
                  _textFocus.requestFocus();
                },
              ),
            ],
          );
        }

    final isHighlighted =
        (_highlightedMessageId != null &&
            item.ids.contains(_highlightedMessageId)) ||
        (activeSearchMsgId != null && item.ids.contains(activeSearchMsgId));
    final highlightColor = isDark ? AppColors.teal : AppColors.lightTeal;
    final unreadDividerColor = isDark
        ? AppColors.teal
        : const Color(0xFF0D5C55);

    return KeyedSubtree(
      key: _keyForMessage(m.id),
      child: Padding(
        padding: EdgeInsets.only(
          top: showDatePill
              ? (isCompact ? 5 : 8)
              : (isFirstInGroup
                    ? (isCompact ? 5.5 : 8.5)
                    : (isCompact ? 1.5 : 2.5)),
          bottom: isCompact ? 0.5 : 1,
        ),
        child: Column(
          crossAxisAlignment: alignRight
              ? CrossAxisAlignment.end
              : CrossAxisAlignment.start,
          children: [
            if (showDatePill)
              Center(
                child: Padding(
                  padding: const EdgeInsets.only(top: 2, bottom: 6),
                  child: Semantics(
                    button: true,
                    label:
                        '${_formatDateBadge(m.sentAt, s)} · ${s.t('날짜로 이동', 'Jump to date')}',
                    child: Tooltip(
                      message: s.t('날짜로 이동', 'Jump to date'),
                      child: Material(
                        color: Colors.transparent,
                        child: InkWell(
                          key: ValueKey('date-pill-${m.id}'),
                          borderRadius: BorderRadius.circular(999),
                          onTap: () => unawaited(
                            _openJumpToDateSheet(
                              s,
                              timeline,
                              leadingOffset: leadingOffset,
                              totalItems: totalListItems,
                            ),
                          ),
                          child: ConstrainedBox(
                            constraints: const BoxConstraints(
                              minWidth: 48,
                              minHeight: 48,
                            ),
                            child: Align(
                              widthFactor: 1.0,
                              alignment: Alignment.center,
                              child: Container(
                                key: ValueKey('date-pill-chip-${m.id}'),
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 13,
                                  vertical: 5,
                                ),
                                decoration: BoxDecoration(
                                  color: isDark
                                      ? AppColors.darkCard
                                      : AppColors.lightCard,
                                  borderRadius: BorderRadius.circular(999),
                                  border: Border.all(
                                    color: isDark
                                        ? AppColors.darkBorder
                                        : AppColors.lightBorder,
                                    width: 0.8,
                                  ),
                                ),
                                child: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Icon(
                                      Icons.calendar_today_rounded,
                                      size: 12,
                                      color: isDark
                                          ? AppColors.darkSoft
                                          : AppColors.slateLightText,
                                    ),
                                    const SizedBox(width: 5),
                                    Flexible(
                                      child: Text(
                                        _formatDateBadge(m.sentAt, s),
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          fontSize: 11.5,
                                          fontWeight: FontWeight.w600,
                                          color: isDark
                                              ? AppColors.darkSoft
                                              : AppColors.slateLightText,
                                        ),
                                      ),
                                    ),
                                    const SizedBox(width: 2),
                                    Icon(
                                      Icons.expand_more_rounded,
                                      size: 15,
                                      color: isDark
                                          ? AppColors.darkSoft
                                          : AppColors.slateLightText,
                                    ),
                                  ],
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            if (showTimeGapPill && curTime != null)
              Center(
                child: Semantics(
                  label: s.t(
                    '시간 간격 ${_formatTimeGapClock(curTime)}',
                    'Time gap ${_formatTimeGapClock(curTime)}',
                  ),
                  child: Container(
                    key: ValueKey('time-gap-${m.id}'),
                    margin: EdgeInsets.only(
                      top: isCompact ? 4 : 6,
                      bottom: isCompact ? 6 : 10,
                    ),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 11,
                      vertical: 3.5,
                    ),
                    decoration: BoxDecoration(
                      color: isDark ? AppColors.darkCard : AppColors.lightCard,
                      borderRadius: BorderRadius.circular(999),
                      border: Border.all(
                        color: isDark
                            ? AppColors.darkBorder
                            : AppColors.lightBorder,
                      ),
                    ),
                    child: Text(
                      _formatTimeGapClock(curTime),
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w600,
                        fontFeatures: const [FontFeature.tabularFigures()],
                        color: isDark
                            ? AppColors.darkSoft
                            : AppColors.slateLightText,
                      ),
                    ),
                  ),
                ),
              ),
            if (showUnreadDivider)
              Padding(
                key: const Key('chat-unread-divider'),
                padding: const EdgeInsets.symmetric(vertical: 10),
                child: Row(
                  children: [
                    Expanded(
                      child: Divider(
                        height: 1,
                        thickness: 1,
                        color: unreadDividerColor.withValues(alpha: 0.45),
                      ),
                    ),
                    Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 10),
                      child: Text(
                        s.t('여기까지 읽었습니다', 'New messages'),
                        style: TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w700,
                          color: unreadDividerColor,
                        ),
                      ),
                    ),
                    Expanded(
                      child: Divider(
                        height: 1,
                        thickness: 1,
                        color: unreadDividerColor.withValues(alpha: 0.45),
                      ),
                    ),
                  ],
                ),
              ),
            Builder(
              builder: (context) {
                final messageRow = Row(
              mainAxisAlignment: alignRight
                  ? MainAxisAlignment.end
                  : MainAxisAlignment.start,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                if (!alignRight) ...[
                  buildPeerAvatar(),
                  SizedBox(width: isCompact ? 6 : 8),
                ],
                Flexible(
                  child: Column(
                    crossAxisAlignment: alignRight
                        ? CrossAxisAlignment.end
                        : CrossAxisAlignment.start,
                    children: [
                      if (!isMine && isFirstInGroup)
                        Padding(
                          padding: EdgeInsets.only(
                            left: alignRight ? 0 : 2,
                            right: alignRight ? 2 : 0,
                            bottom: isCompact ? 2 : 4,
                          ),
                          child: alignRight
                              ? Text(
                                  '$senderName$botToBotSuffix',
                                  key: ValueKey('msg-sender-${m.id}'),
                                  style: TextStyle(
                                    fontSize: 12,
                                    fontWeight: FontWeight.w600,
                                    color: isDark
                                        ? const Color(0xFFB8C7DC)
                                        : const Color(0xFF2A3E3D),
                                  ),
                                )
                              : Row(
                                  children: [
                                    Flexible(
                                      child: Text(
                                        '$senderName$botToBotSuffix',
                                        key: ValueKey('msg-sender-${m.id}'),
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          fontSize: 13,
                                          fontWeight: FontWeight.w700,
                                          height: 1.25,
                                          letterSpacing: -0.2,
                                          color: isDark
                                              ? const Color(0xFFCFDCEC)
                                              : const Color(0xFF1F2A3B),
                                        ),
                                      ),
                                    ),
                                    buildDocMeta(),
                                  ],
                                ),
                        ),
                      if (singleTargetRoute != null && isFirstInGroup)
                        Padding(
                          padding: const EdgeInsets.only(right: 4, bottom: 3),
                          child: Text(
                            singleTargetRoute,
                            style: TextStyle(
                              fontSize: 10.5,
                              fontWeight: FontWeight.w600,
                              color: isDark
                                  ? AppColors.teal.withValues(alpha: 0.9)
                                  : const Color(0xFF0D5C55),
                            ),
                          ),
                        ),
                      // Muse-style collapsible trace strip: bot replies that
                      // carry `message.trace` render a compact `N단계 · X초`
                      // toggle + `트레이스` button right above the bubble.
                      // Gated strictly on non-own, non-human senders with a
                      // trace map (hubs only attach traces to bot runs).
                      if (!isMine && !senderIsHuman && m.trace != null)
                        _buildMessageTraceStrip(
                          context,
                          m: m,
                          s: s,
                          isDark: isDark,
                          alignRight: alignRight,
                        ),
                      Row(
                        mainAxisSize: MainAxisSize.min,
                        crossAxisAlignment: CrossAxisAlignment.end,
                        children: [
                          if (alignRight) buildMetaColumn(alignRight: true),
                          Flexible(
                            child: GestureDetector(
                              onLongPress: () =>
                                  _showMessageActions(context, item),
                              child: Stack(
                                clipBehavior: Clip.none,
                                children: [
                                  if (isFirstInGroup && alignRight)
                                    Positioned(
                                      top: 0,
                                      left: alignRight ? null : -5,
                                      right: alignRight ? -5 : null,
                                      child: CustomPaint(
                                        size: const Size(8, 10),
                                        painter: _BubbleTailPainter(
                                          color: bubbleBg,
                                          isRight: alignRight,
                                        ),
                                      ),
                                    ),
                                  AnimatedContainer(
                                    key: ValueKey('msg-bubble-${m.id}'),
                                    duration: const Duration(milliseconds: 180),
                                    curve: Curves.easeOut,
                                    constraints: BoxConstraints(
                                      maxWidth: alignRight
                                          ? MediaQuery.of(context).size.width *
                                                (_isSelectionMode
                                                    ? 0.68
                                                    : 0.78)
                                          : double.infinity,
                                    ),
                                    padding: isCompact
                                        ? const EdgeInsets.symmetric(
                                            horizontal: 10,
                                            vertical: 6,
                                          )
                                        : const EdgeInsets.symmetric(
                                            horizontal: 14,
                                            vertical: 10,
                                          ),
                                    decoration: BoxDecoration(
                                      color: isHighlighted
                                          ? Color.lerp(
                                              alignRight
                                                  ? bubbleBg
                                                  : (isDark
                                                        ? AppColors
                                                              .docSurfaceDark
                                                        : AppColors.docSurfaceLight),
                                              highlightColor,
                                              isDark ? 0.22 : 0.16,
                                            )
                                          : (alignRight
                                                ? bubbleBg
                                                : Colors.transparent),
                                      border: isHighlighted
                                          ? Border.all(
                                              color: highlightColor,
                                              width: 1.8,
                                            )
                                          : bubbleBorder,
                                      boxShadow: alignRight
                                          ? [
                                              // Soft ambient shadow under
                                              // light bubbles; tighter crisp
                                              // shadow in dark mode.
                                              BoxShadow(
                                                color: Colors.black
                                                    .withValues(
                                                      alpha: isDark
                                                          ? 0.22
                                                          : 0.08,
                                                    ),
                                                blurRadius: isDark ? 3 : 8,
                                                offset: Offset(
                                                  0,
                                                  isDark ? 1 : 2,
                                                ),
                                              ),
                                            ]
                                          : const [],
                                      borderRadius: BorderRadius.only(
                                        topLeft:
                                            !alignRight && isFirstInGroup
                                            ? _kBubbleTailRadius
                                            : _kBubbleRadius,
                                        topRight:
                                            alignRight && isFirstInGroup
                                            ? _kBubbleTailRadius
                                            : _kBubbleRadius,
                                        bottomLeft: _kBubbleRadius,
                                        bottomRight: _kBubbleRadius,
                                      ),
                                    ),
                                    child: AbsorbPointer(
                                      absorbing: _isSelectionMode,
                                      child: Column(
                                        crossAxisAlignment: alignRight
                                            ? CrossAxisAlignment.start
                                            : CrossAxisAlignment.stretch,
                                        children: [
                                        if (quoteWho != null &&
                                            quoteBody != null)
                                          Semantics(
                                            button: true,
                                            label: s.t(
                                              '원본 메시지로 이동: $quoteWho',
                                              'Jump to quoted message from $quoteWho',
                                            ),
                                            child: Tooltip(
                                              message: s.t(
                                                '원본 메시지로 이동',
                                                'Jump to original message',
                                              ),
                                              child: Material(
                                                color: Colors.transparent,
                                                child: InkWell(
                                                  key: ValueKey(
                                                    'msg-quote-jump-${m.id}',
                                                  ),
                                                  borderRadius:
                                                      BorderRadius.circular(6),
                                                  onTap: m.replyToId != null
                                                      ? () => _jumpToMessageId(
                                                          m.replyToId!,
                                                          timeline,
                                                          leadingOffset:
                                                              leadingOffset,
                                                          totalItems:
                                                              totalListItems,
                                                        )
                                                      : null,
                                                  child: Container(
                                                    width: double.infinity,
                                                    margin: const EdgeInsets.only(
                                                      bottom: 8,
                                                    ),
                                                    padding:
                                                        const EdgeInsets.fromLTRB(
                                                          8,
                                                          1,
                                                          0,
                                                          1,
                                                        ),
                                                    decoration: BoxDecoration(
                                                      border: Border(
                                                        left: BorderSide(
                                                          color: isMine
                                                              ? const Color(
                                                                  0xFF1B73E8,
                                                                )
                                                              : AppColors
                                                                    .docBlue,
                                                          width: 2.5,
                                                        ),
                                                      ),
                                                    ),
                                                    child: Column(
                                                      crossAxisAlignment:
                                                          CrossAxisAlignment
                                                              .start,
                                                      mainAxisSize:
                                                          MainAxisSize.min,
                                                      children: [
                                                        Text(
                                                          quoteWho,
                                                          maxLines: 1,
                                                          overflow: TextOverflow
                                                              .ellipsis,
                                                          style: TextStyle(
                                                            fontSize: 11.5,
                                                            fontWeight:
                                                                FontWeight.w700,
                                                            height: 1.25,
                                                            color: bubbleFg
                                                                .withValues(
                                                                  alpha: 0.92,
                                                                ),
                                                          ),
                                                        ),
                                                        const SizedBox(height: 1),
                                                        Text(
                                                          quoteBody,
                                                          maxLines: 1,
                                                          overflow: TextOverflow
                                                              .ellipsis,
                                                          style: TextStyle(
                                                            fontSize: 11.5,
                                                            height: 1.25,
                                                            color: bubbleFg
                                                                .withValues(
                                                                  alpha: 0.70,
                                                                ),
                                                          ),
                                                        ),
                                                      ],
                                                    ),
                                                  ),
                                                ),
                                              ),
                                            ),
                                          ),
                                      if (reportParse != null &&
                                          reportParse.card.items.isNotEmpty) ...[
                                        HubBotReportCard(
                                          data: reportParse.card,
                                          isDark: isDark,
                                          onAction: (action) =>
                                              _sendQuickChoice(
                                                m,
                                                action.sendText,
                                              ),
                                        ),
                                        if (reportParse.hasRest) ...[
                                          const SizedBox(height: 8),
                                          _ChatMessageRichBody(
                                            text: reportParse.rest,
                                            baseStyle: TextStyle(
                                              fontSize: 13.5,
                                              height: 1.44,
                                              color: bubbleFg,
                                            ),
                                            isDark: isDark,
                                            isMine: isMine,
                                            onOpenLink: (url, label) =>
                                                _openMarkdownLink(
                                                  url,
                                                  label: label,
                                                ),
                                            onExpandCode: (code, lang) =>
                                                _openCodeArtifactSheet(
                                                  code: code,
                                                  language: lang,
                                                ),
                                          ),
                                        ],
                                      ] else if (displayText
                                          .trim()
                                          .isNotEmpty) ...[
                                        if (hasChatVisualBlocks(displayText)) ...[
                                          ChatVisualSegmentsView(
                                            text: displayText,
                                            isDark: isDark,
                                            proseBuilder: (prose) =>
                                                _ChatMessageRichBody(
                                              text: prose,
                                              baseStyle: TextStyle(
                                                fontSize: 13.5,
                                                height: 1.44,
                                                color: bubbleFg,
                                              ),
                                              isDark: isDark,
                                              isMine: isMine,
                                              onOpenLink: (url, label) =>
                                                  _openMarkdownLink(
                                                    url,
                                                    label: label,
                                                  ),
                                              onExpandCode: (code, lang) =>
                                                  _openCodeArtifactSheet(
                                                    code: code,
                                                    language: lang,
                                                  ),
                                            ),
                                          ),
                                        ] else if (displayText.trim().length >
                                            _kAutoCollapseCharLimit) ...[
                                          Builder(
                                            builder: (_) {
                                              final isLongExpanded =
                                                  _expandedLongMsgIds.contains(
                                                    m.id,
                                                  );
                                              final readingMins =
                                                  estimateReadingMinutes(
                                                    displayText,
                                                  );
                                              final myBubbleFg = isDark
                                                  ? AppColors.myBubbleTextDark
                                                  : AppColors.myBubbleText;
                                              final badgeBg = isMine
                                                  ? myBubbleFg.withValues(
                                                        alpha: 0.10,
                                                      )
                                                  : (isDark
                                                        ? AppColors.darkCard
                                                        : const Color(
                                                            0xFFF1F5F9,
                                                          ));
                                              final badgeFg = isMine
                                                  ? myBubbleFg
                                                  : (isDark
                                                        ? AppColors.teal
                                                        : const Color(
                                                            0xFF0A534D,
                                                          ));
                                              final toggleLabel = isLongExpanded
                                                  ? s.t('접기', 'Show less')
                                                  : s.t('더 보기', 'Show more');
                                              final toggleTooltip =
                                                  isLongExpanded
                                                  ? s.t(
                                                      '긴 메시지 접기',
                                                      'Collapse long message',
                                                    )
                                                  : s.t(
                                                      '긴 메시지 펼치기',
                                                      'Expand long message',
                                                    );
                                              return Column(
                                                crossAxisAlignment:
                                                    CrossAxisAlignment.start,
                                                mainAxisSize: MainAxisSize.min,
                                                children: [
                                                  Padding(
                                                    padding:
                                                        const EdgeInsets.only(
                                                          bottom: 6,
                                                        ),
                                                    child: Container(
                                                      key: ValueKey(
                                                        'msg-reading-time-${m.id}',
                                                      ),
                                                      padding:
                                                          const EdgeInsets.symmetric(
                                                            horizontal: 8,
                                                            vertical: 3,
                                                          ),
                                                      decoration: BoxDecoration(
                                                        color: badgeBg,
                                                        borderRadius:
                                                            BorderRadius.circular(
                                                              999,
                                                            ),
                                                      ),
                                                      child: Row(
                                                        mainAxisSize:
                                                            MainAxisSize.min,
                                                        children: [
                                                          Icon(
                                                            Icons
                                                                .schedule_rounded,
                                                            size: 12,
                                                            color: badgeFg,
                                                          ),
                                                          const SizedBox(
                                                            width: 4,
                                                          ),
                                                          Flexible(
                                                            child: Text(
                                                              s.t(
                                                                '약 $readingMins분 읽기',
                                                                '~$readingMins min read',
                                                              ),
                                                              maxLines: 1,
                                                              overflow:
                                                                  TextOverflow
                                                                      .ellipsis,
                                                              style: TextStyle(
                                                                fontSize: 11,
                                                                fontWeight:
                                                                    FontWeight
                                                                        .w700,
                                                                color: badgeFg,
                                                              ),
                                                            ),
                                                          ),
                                                        ],
                                                      ),
                                                    ),
                                                  ),
                                                  _ChatMessageRichBody(
                                                    text: isLongExpanded
                                                        ? displayText
                                                        : _buildLongMessagePreview(
                                                            displayText,
                                                          ),
                                                    baseStyle: TextStyle(
                                                      fontSize: 13.5,
                                                      height: 1.44,
                                                      color: bubbleFg,
                                                    ),
                                                    isDark: isDark,
                                                    isMine: isMine,
                                                    maxLines: isLongExpanded
                                                        ? null
                                                        : 12,
                                                    onOpenLink: (url, label) =>
                                                        _openMarkdownLink(
                                                          url,
                                                          label: label,
                                                        ),
                                                    onExpandCode:
                                                        (code, lang) =>
                                                            _openCodeArtifactSheet(
                                                              code: code,
                                                              language: lang,
                                                            ),
                                                  ),
                                                  const SizedBox(height: 6),
                                                  Semantics(
                                                    button: true,
                                                    expanded: isLongExpanded,
                                                    label: toggleLabel,
                                                    child: Tooltip(
                                                      message: toggleTooltip,
                                                      child: Material(
                                                        color:
                                                            Colors.transparent,
                                                        child: InkWell(
                                                          key: ValueKey(
                                                            'msg-expand-toggle-${m.id}',
                                                          ),
                                                          borderRadius:
                                                              BorderRadius.circular(
                                                                8,
                                                              ),
                                                          onTap: () =>
                                                              _toggleLongMessageExpanded(
                                                                m.id,
                                                              ),
                                                          child: ConstrainedBox(
                                                            constraints:
                                                                const BoxConstraints(
                                                                  minWidth: 48,
                                                                  minHeight: 48,
                                                                ),
                                                            child: Container(
                                                              width: double
                                                                  .infinity,
                                                              alignment:
                                                                  Alignment
                                                                      .centerLeft,
                                                              padding:
                                                                  const EdgeInsets.symmetric(
                                                                    horizontal:
                                                                        4,
                                                                    vertical:
                                                                        10,
                                                                  ),
                                                              decoration: BoxDecoration(
                                                                border: Border(
                                                                  top: BorderSide(
                                                                    color: bubbleFg.withValues(
                                                                      alpha: isMine
                                                                          ? 0.16
                                                                          : 0.12,
                                                                    ),
                                                                    width: 0.7,
                                                                  ),
                                                                ),
                                                              ),
                                                              child: Row(
                                                                children: [
                                                                  Expanded(
                                                                    child: Text(
                                                                      toggleLabel,
                                                                      maxLines:
                                                                          1,
                                                                      overflow:
                                                                          TextOverflow
                                                                              .ellipsis,
                                                                      style: TextStyle(
                                                                        fontSize:
                                                                            12.5,
                                                                        fontWeight:
                                                                            FontWeight
                                                                                .w700,
                                                                        color:
                                                                            badgeFg,
                                                                      ),
                                                                    ),
                                                                  ),
                                                                  Icon(
                                                                    isLongExpanded
                                                                        ? Icons
                                                                              .expand_less_rounded
                                                                        : Icons
                                                                              .expand_more_rounded,
                                                                    size: 18,
                                                                    color:
                                                                        badgeFg,
                                                                  ),
                                                                ],
                                                              ),
                                                            ),
                                                          ),
                                                        ),
                                                      ),
                                                    ),
                                                  ),
                                                ],
                                              );
                                            },
                                          ),
                                        ] else if (_shouldCollapseLongMessage(
                                          displayText,
                                        )) ...[
                                          _ChatMessageRichBody(
                                            text: _buildLongMessagePreview(
                                              displayText,
                                            ),
                                            baseStyle: TextStyle(
                                              fontSize: 13.5,
                                              height: 1.44,
                                              color: bubbleFg,
                                            ),
                                            isDark: isDark,
                                            isMine: isMine,
                                            maxLines: 12,
                                            onOpenLink: (url, label) =>
                                                _openMarkdownLink(
                                                  url,
                                                  label: label,
                                                ),
                                            onExpandCode: (code, lang) =>
                                                _openCodeArtifactSheet(
                                                  code: code,
                                                  language: lang,
                                                ),
                                          ),
                                          const SizedBox(height: 8),
                                          InkWell(
                                            key: ValueKey(
                                              'msg-view-all-${m.id}',
                                            ),
                                            borderRadius: BorderRadius.circular(
                                              8,
                                            ),
                                            onTap: () => _openFullMessageViewer(
                                              context,
                                              sender: isMine
                                                  ? s.t('나', 'Me')
                                                  : widget.controller
                                                        .senderLabelFor(m),
                                              timeLabel: _formatClock(
                                                m.sentAt,
                                                s,
                                              ),
                                              text: displayText,
                                              isMine: isMine,
                                            ),
                                            child: Container(
                                              padding: const EdgeInsets.only(
                                                top: 7,
                                              ),
                                              decoration: BoxDecoration(
                                                border: Border(
                                                  top: BorderSide(
                                                    color: bubbleFg.withValues(
                                                      alpha: isMine
                                                          ? 0.16
                                                          : 0.12,
                                                    ),
                                                    width: 0.7,
                                                  ),
                                                ),
                                              ),
                                              child: Row(
                                                children: [
                                                  Text(
                                                    s.t('전체보기', 'View all'),
                                                    style: TextStyle(
                                                      fontSize: 12.5,
                                                      fontWeight:
                                                          FontWeight.w600,
                                                      color: bubbleFg
                                                          .withValues(
                                                            alpha: 0.9,
                                                          ),
                                                    ),
                                                  ),
                                                  const Spacer(),
                                                  Icon(
                                                    Icons.chevron_right_rounded,
                                                    size: 17,
                                                    color: bubbleFg.withValues(
                                                      alpha: 0.72,
                                                    ),
                                                  ),
                                                ],
                                              ),
                                            ),
                                          ),
                                        ] else
                                          _ChatMessageRichBody(
                                            text: displayText,
                                            baseStyle: TextStyle(
                                              fontSize: 13.5,
                                              height: 1.44,
                                              color: bubbleFg,
                                            ),
                                            isDark: isDark,
                                            isMine: isMine,
                                            onOpenLink: (url, label) =>
                                                _openMarkdownLink(
                                                  url,
                                                  label: label,
                                                ),
                                            onExpandCode: (code, lang) =>
                                                _openCodeArtifactSheet(
                                                  code: code,
                                                  language: lang,
                                                ),
                                          ),
                                      ],
                                      // Report link cards replace the stripped
                                      // `[[report:<id>|<title>]]` markers in
                                      // every branch (card, prose or marker-only).
                                      for (final link in reportLinks) ...[
                                        if (displayText.trim().isNotEmpty)
                                          const SizedBox(height: 8),
                                        HubBotReportLinkCard(
                                          key: ValueKey(
                                            'msg-report-link-${m.id}-${link.id}',
                                          ),
                                          reportId: link.id,
                                          title: link.title,
                                          isDark: isDark,
                                          onOpen: () => _openHubBotReportViewer(
                                            link.id,
                                            link.title,
                                          ),
                                        ),
                                      ],
                                      if (splitTopicTaskId != null &&
                                          widget.roomId !=
                                              'task:$splitTopicTaskId')
                                        Padding(
                                          padding: const EdgeInsets.only(
                                            top: 8,
                                          ),
                                          child: _buildSplitTopicJumpChip(
                                            context: context,
                                            s: s,
                                            taskId: splitTopicTaskId,
                                            isDark: isDark,
                                            isMine: isMine,
                                          ),
                                        ),
                                      if (approval != null)
                                        _buildApprovalCard(s, approval, isDark),
                                      if (parsedChoices.choices.isNotEmpty &&
                                          approval == null &&
                                          !hasReportCard)
                                        Padding(
                                          padding: const EdgeInsets.only(
                                            top: 8,
                                          ),
                                          child: Wrap(
                                            spacing: 6,
                                            runSpacing: 6,
                                            children: [
                                              for (final choice
                                                  in parsedChoices.choices)
                                                OutlinedButton(
                                                  style: OutlinedButton.styleFrom(
                                                    foregroundColor: isDark
                                                        ? AppColors.primaryText
                                                        : AppColors.lightTeal,
                                                    backgroundColor: isDark
                                                        ? AppColors.primaryBg
                                                        : AppColors.lightTeal
                                                              .withValues(
                                                                alpha: 0.08,
                                                              ),
                                                    side: BorderSide(
                                                      color: isDark
                                                          ? AppColors
                                                                .primaryBorder
                                                          : AppColors.lightTeal
                                                                .withValues(
                                                                  alpha: 0.45,
                                                                ),
                                                    ),
                                                    padding:
                                                        const EdgeInsets.symmetric(
                                                          horizontal: 11,
                                                          vertical: 6,
                                                        ),
                                                    minimumSize: const Size(
                                                      0,
                                                      32,
                                                    ),
                                                    tapTargetSize:
                                                        MaterialTapTargetSize
                                                            .shrinkWrap,
                                                    shape: RoundedRectangleBorder(
                                                      borderRadius:
                                                          BorderRadius.circular(
                                                            10,
                                                          ),
                                                    ),
                                                  ),
                                                  onPressed: choicesDisabled
                                                      ? null
                                                      : () => _sendQuickChoice(
                                                          m,
                                                          choice,
                                                        ),
                                                  child: Text(
                                                    choice,
                                                    style: const TextStyle(
                                                      fontSize: 12.5,
                                                      fontWeight:
                                                          FontWeight.w600,
                                                    ),
                                                  ),
                                                ),
                                            ],
                                          ),
                                        ),
                                      for (final att in m.attachments)
                                        Padding(
                                          padding: const EdgeInsets.only(
                                            top: 6,
                                          ),
                                          child: _buildAttachment(
                                            context,
                                            att,
                                            bubbleFg,
                                          ),
                                        ),
                                    ],
                                  ),
                                    ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ],
                    ),
                    if (!alignRight && !isFirstInGroup && !_isSelectionMode)
                      // Grouped follow-up bot replies have no sender header, so
                      // keep time / star / listen / unread reachable in a quiet
                      // meta row under the document body.
                      Padding(
                        padding: const EdgeInsets.only(left: 2, top: 3),
                        child: buildDocMeta(),
                      ),
                    if (!alignRight &&
                        !_isSelectionMode &&
                        displayText.trim().isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(left: 1, top: 1),
                        child: buildDocFooter(),
                      ),
                    if (reactions.isNotEmpty)
                      Padding(
                        padding: const EdgeInsets.only(top: 2),
                        child: Wrap(
                          key: ValueKey('msg-reactions-wrap-${m.id}'),
                          spacing: 4,
                          runSpacing: 2,
                          alignment: alignRight
                              ? WrapAlignment.end
                              : WrapAlignment.start,
                          children: [
                            for (final emoji in reactions)
                              Semantics(
                                button: true,
                                selected: true,
                                label: s.t(
                                  '반응 $emoji 해제',
                                  'Remove reaction $emoji',
                                ),
                                child: Tooltip(
                                  message: s.t(
                                    '반응 $emoji 토글',
                                    'Toggle reaction $emoji',
                                  ),
                                  child: Material(
                                    color: Colors.transparent,
                                    child: InkWell(
                                      key: ValueKey(
                                        'msg-reaction-pill-${m.id}-$emoji',
                                      ),
                                      borderRadius: BorderRadius.circular(999),
                                      onTap: _isSelectionMode
                                          ? () => _toggleMessageSelection(m.id)
                                          : () => unawaited(
                                              _toggleMessageReaction(
                                                m.id,
                                                emoji,
                                              ),
                                            ),
                                      child: ConstrainedBox(
                                        constraints: const BoxConstraints(
                                          minWidth: 48,
                                          minHeight: 48,
                                        ),
                                        child: Align(
                                          widthFactor: 1.0,
                                          alignment: Alignment.center,
                                          child: Container(
                                            padding: const EdgeInsets.symmetric(
                                              horizontal: 10,
                                              vertical: 5,
                                            ),
                                            decoration: BoxDecoration(
                                              color: isDark
                                                  ? AppColors.darkCard
                                                  : AppColors.lightCard,
                                              borderRadius:
                                                  BorderRadius.circular(999),
                                              border: Border.all(
                                                color:
                                                    (isDark
                                                            ? AppColors.teal
                                                            : const Color(
                                                                0xFF0A534D,
                                                              ))
                                                        .withValues(
                                                          alpha: 0.55,
                                                        ),
                                                width: 0.9,
                                              ),
                                            ),
                                            child: Row(
                                              mainAxisSize: MainAxisSize.min,
                                              children: [
                                                Text(
                                                  emoji,
                                                  style: const TextStyle(
                                                    fontSize: 13,
                                                    height: 1.1,
                                                  ),
                                                ),
                                                const SizedBox(width: 4),
                                                Text(
                                                  '1',
                                                  style: TextStyle(
                                                    fontSize: 11.5,
                                                    fontWeight: FontWeight.w700,
                                                    fontFeatures: const [
                                                      FontFeature.tabularFigures(),
                                                    ],
                                                    color: isDark
                                                        ? AppColors.teal
                                                        : const Color(
                                                            0xFF0A534D,
                                                          ),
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
                              ),
                          ],
                        ),
                      ),
                    if (threadReplies.isNotEmpty)
                      Semantics(
                        button: true,
                        label: s.t(
                          '답장 ${threadReplies.length}개 보기',
                          'View ${threadReplies.length} ${threadReplies.length == 1 ? 'reply' : 'replies'}',
                        ),
                        child: Tooltip(
                          message: s.t('답장 스레드 보기', 'View reply thread'),
                          child: Material(
                            color: Colors.transparent,
                            child: InkWell(
                              key: ValueKey('msg-thread-pill-${m.id}'),
                              borderRadius: BorderRadius.circular(999),
                              onTap: _isSelectionMode
                                  ? () => _toggleMessageSelection(m.id)
                                  : () => unawaited(
                                      _openReplyThreadSheet(
                                        rootMsg: m,
                                        replies: threadReplies,
                                        timeline: timeline,
                                        leadingOffset: leadingOffset,
                                        totalItems: totalListItems,
                                      ),
                                    ),
                              child: ConstrainedBox(
                                constraints: const BoxConstraints(
                                  minWidth: 48,
                                  minHeight: 48,
                                ),
                                child: Align(
                                  widthFactor: 1.0,
                                  alignment: Alignment.center,
                                  child: Container(
                                    key: ValueKey(
                                      'msg-thread-pill-chip-${m.id}',
                                    ),
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: 10,
                                      vertical: 5,
                                    ),
                                    decoration: BoxDecoration(
                                      color: isDark
                                          ? AppColors.darkCard
                                          : AppColors.lightCard,
                                      borderRadius: BorderRadius.circular(999),
                                      border: Border.all(
                                        color:
                                            (isDark
                                                    ? AppColors.teal
                                                    : AppColors.chatUnreadLight)
                                                .withValues(
                                                  alpha: isDark ? 0.50 : 0.45,
                                                ),
                                        width: 0.9,
                                      ),
                                    ),
                                    child: Row(
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        Flexible(
                                          child: Text(
                                            s.t(
                                              '💬 ${threadReplies.length}개 답장',
                                              '💬 ${threadReplies.length} ${threadReplies.length == 1 ? 'reply' : 'replies'}',
                                            ),
                                            maxLines: 1,
                                            overflow: TextOverflow.ellipsis,
                                            style: TextStyle(
                                              fontSize: 12,
                                              fontWeight: FontWeight.w700,
                                              color: isDark
                                                  ? AppColors.teal
                                                  : AppColors.chatUnreadLight,
                                            ),
                                          ),
                                        ),
                                        const SizedBox(width: 2),
                                        Icon(
                                          Icons.chevron_right_rounded,
                                          size: 16,
                                          color: isDark
                                              ? AppColors.teal
                                              : AppColors.chatUnreadLight,
                                        ),
                                      ],
                                    ),
                                  ),
                                ),
                              ),
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
              ),
              if (isPeerB) ...[const SizedBox(width: 8), buildPeerAvatar()],
            ],
          );
                if (!_isSelectionMode) {
                  if (widget.roomId == 'history') {
                    return messageRow;
                  }
                  final replyBg = isDark
                      ? AppColors.primaryBg
                      : const Color(0xFFF0FDFA);
                  final replyBorder = isDark
                      ? AppColors.primaryBorder
                      : const Color(0xFF99F6E4);
                  final replyFg = isDark
                      ? AppColors.primaryText
                      : AppColors.chatUnreadLight;
                  return Dismissible(
                    key: ValueKey('msg-swipe-reply-${m.id}'),
                    direction: DismissDirection.startToEnd,
                    dismissThresholds: const {
                      DismissDirection.startToEnd: 0.22,
                    },
                    confirmDismiss: (_) async {
                      if (!mounted) return false;
                      _triggerLightHaptic();
                      _mutate(() => _replyTo = m);
                      _textFocus.requestFocus();
                      return false;
                    },
                    background: Align(
                      alignment: Alignment.centerLeft,
                      child: Container(
                        margin: const EdgeInsets.only(left: 8),
                        padding: const EdgeInsets.symmetric(
                          horizontal: 10,
                          vertical: 6,
                        ),
                        decoration: BoxDecoration(
                          color: replyBg,
                          borderRadius: BorderRadius.circular(999),
                          border: Border.all(color: replyBorder),
                        ),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Icon(Icons.reply_rounded, size: 16, color: replyFg),
                            const SizedBox(width: 4),
                            Text(
                              s.t('답장', 'Reply'),
                              style: TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w700,
                                color: replyFg,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                    child: messageRow,
                  );
                }
                final checkFill = isDark
                    ? AppColors.teal
                    : AppColors.chatUnreadLight;
                final checkIconColor = isDark ? AppColors.darkBg : Colors.white;
                final unselectedBorder = isDark
                    ? AppColors.darkSoft
                    : AppColors.slateLightText;
                return Semantics(
                  selected: isSelected,
                  button: true,
                  label: isSelected
                      ? s.t('선택됨 · $senderName', 'Selected · $senderName')
                      : s.t('선택 안 됨 · $senderName', 'Not selected · $senderName'),
                  child: Material(
                    color: isSelected
                        ? checkFill.withValues(alpha: isDark ? 0.14 : 0.11)
                        : Colors.transparent,
                    borderRadius: BorderRadius.circular(12),
                    child: InkWell(
                      key: ValueKey('msg-select-row-${m.id}'),
                      borderRadius: BorderRadius.circular(12),
                      onTap: () => _toggleMessageSelection(m.id),
                      child: Padding(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 4,
                          vertical: 4,
                        ),
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.center,
                          children: [
                            Container(
                              key: ValueKey('msg-select-check-${m.id}'),
                              width: 22,
                              height: 22,
                              decoration: BoxDecoration(
                                color: isSelected
                                    ? checkFill
                                    : (isDark
                                          ? AppColors.darkCard
                                          : AppColors.lightCard),
                                shape: BoxShape.circle,
                                border: Border.all(
                                  color: isSelected
                                      ? checkFill
                                      : unselectedBorder,
                                  width: 1.6,
                                ),
                              ),
                              alignment: Alignment.center,
                              child: isSelected
                                  ? Icon(
                                      Icons.check_rounded,
                                      size: 14,
                                      color: checkIconColor,
                                    )
                                  : null,
                            ),
                            const SizedBox(width: 8),
                            Expanded(child: messageRow),
                          ],
                        ),
                      ),
                    ),
                  ),
                );
              },
            ),
        ],
      ),
    ),
    );
  }

  /// Quiet one-line trace strip rendered above bot-message bubbles when the
  /// message carries `trace`. The two controls are compact inline chips — a
  /// `N단계 · X초 ⌄` toggle and a `트레이스` waterfall shortcut — never
  /// full-width buttons. The shrink-wrapped row keeps the strip to one line
  /// while expanded steps can still wrap within the chat column below it.
  Widget _buildMessageTraceStrip(
    BuildContext context, {
    required ChatMessage m,
    required AppStrings s,
    required bool isDark,
    required bool alignRight,
  }) {
    final trace = m.trace!;
    final steps = _traceStepList(trace);
    final durationMs = _traceNum(trace, ['duration_ms', 'duration']);
    final expanded = _expandedTraceMsgIds.contains(m.id);
    final accent = isDark ? AppColors.teal : AppColors.lightTeal;
    final chipBg = accent.withValues(alpha: isDark ? 0.14 : 0.09);
    final chipBorder = accent.withValues(alpha: isDark ? 0.30 : 0.22);
    final stepFg = isDark ? AppColors.darkSoft : AppColors.slateLightText;

    Widget traceChip({
      required String keyId,
      required String label,
      required VoidCallback onTap,
    }) {
      return Material(
        color: Colors.transparent,
        child: InkWell(
          key: ValueKey(keyId),
          onTap: onTap,
          borderRadius: BorderRadius.circular(999),
          child: Container(
            height: 30,
            alignment: Alignment.center,
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
            decoration: BoxDecoration(
              color: chipBg,
              borderRadius: BorderRadius.circular(999),
              border: Border.all(color: chipBorder, width: 0.8),
            ),
            child: Text(
              label,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w700,
                letterSpacing: -0.1,
                height: 1.1,
                fontFeatures: const [FontFeature.tabularFigures()],
                color: accent,
              ),
            ),
          ),
        ),
      );
    }

    return Padding(
      padding: const EdgeInsets.only(bottom: 4),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: alignRight
            ? CrossAxisAlignment.end
            : CrossAxisAlignment.start,
        children: [
          Row(
            key: ValueKey('msg-trace-row-${m.id}'),
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              traceChip(
                keyId: 'msg-trace-toggle-${m.id}',
                label:
                    '${steps.length}${s.t('단계', ' steps')} · ${_traceDurationLabel(durationMs, s)} ${expanded ? '⌃' : '⌄'}',
                onTap: () => _mutate(() {
                  if (!_expandedTraceMsgIds.remove(m.id)) {
                    _expandedTraceMsgIds.add(m.id);
                  }
                }),
              ),
              const SizedBox(width: 6),
              traceChip(
                keyId: 'msg-trace-open-${m.id}',
                label: s.t('트레이스', 'Trace'),
                onTap: () => unawaited(_openTraceWaterfallSheet(trace)),
              ),
            ],
          ),
          if (expanded) ...[
            const SizedBox(height: 3),
            for (var i = 0; i < steps.length; i++)
              Padding(
                key: ValueKey('msg-trace-step-${m.id}-$i'),
                padding: const EdgeInsets.only(bottom: 2, left: 2, right: 2),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(
                      _stepStatusIcon(
                        (steps[i]['status'] ?? 'done').toString(),
                      ),
                      size: 13,
                      color: _stepStatusColor(
                        (steps[i]['status'] ?? 'done').toString(),
                        isDark,
                      ),
                    ),
                    const SizedBox(width: 5),
                    Flexible(
                      child: Text(
                        _traceStepDisplayLabel(steps[i], s),
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 10.5,
                          fontWeight: FontWeight.w600,
                          letterSpacing: -0.05,
                          color: stepFg,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
          ],
        ],
      ),
    );
  }

  Widget _buildAttachment(
    BuildContext context,
    MessageAttachment att,
    Color fg,
  ) {
    final url = widget.controller.client?.attachmentUrl(att.id);
    final imgHeaders = widget.controller.client?.imageHeaders;
    final inlineCacheWidth =
        (MediaQuery.devicePixelRatioOf(context) * 280).round().clamp(360, 960).toInt();
    if (att.isImage && url != null) {
      return GestureDetector(
        onTap: () {
          if (widget.attachmentLauncher == null && _mediaViewer.isSupported) {
            unawaited(_openAttachment(att, kind: 'image'));
            return;
          }
          showDialog<void>(
            context: context,
            builder: (_) => Dialog(
              backgroundColor: Colors.black,
              child: InteractiveViewer(
                child: Image.network(url, headers: imgHeaders),
              ),
            ),
          );
        },
        child: ClipRRect(
          borderRadius: BorderRadius.circular(10),
          child: _CachedInlineAttachmentImage(
            attachmentId: att.id,
            url: url,
            headers: imgHeaders,
            hubScope: widget.controller.attachmentCacheScope,
            cacheEnabled: !widget.controller.isDemoMode,
            cacheWidth: inlineCacheWidth,
            fg: fg,
            name: att.name,
            sizeLabel: att.sizeLabel,
          ),
        ),
      );
    }
    if (att.isVideo && url != null) {
      return GestureDetector(
        key: ValueKey('video-att-${att.id}'),
        onTap: () => _openAttachment(att, kind: 'video'),
        child: Container(
          width: 230,
          decoration: BoxDecoration(
            color: const Color(0xFF0A0F18),
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: AppColors.teal.withValues(alpha: 0.42)),
          ),
          clipBehavior: Clip.antiAlias,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Container(
                height: 124,
                width: double.infinity,
                decoration: const BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topLeft,
                    end: Alignment.bottomRight,
                    colors: [Color(0xFF132238), Color(0xFF090E17)],
                  ),
                ),
                child: Stack(
                  alignment: Alignment.center,
                  children: [
                    Container(
                      width: 48,
                      height: 48,
                      decoration: BoxDecoration(
                        color: AppColors.myBubbleDark.withValues(alpha: 0.92),
                        shape: BoxShape.circle,
                        border: Border.all(
                          color: AppColors.teal.withValues(alpha: 0.7),
                          width: 1.5,
                        ),
                      ),
                      child: const Icon(
                        Icons.play_arrow_rounded,
                        color: Color(0xFFF0FDFA),
                        size: 28,
                      ),
                    ),
                    Positioned(
                      top: 8,
                      left: 8,
                      child: Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 6,
                          vertical: 2,
                        ),
                        decoration: BoxDecoration(
                          color: Colors.black.withValues(alpha: 0.55),
                          borderRadius: BorderRadius.circular(5),
                        ),
                        child: Text(
                          att.sizeLabel.isNotEmpty
                              ? 'VIDEO · ${att.sizeLabel}'
                              : 'VIDEO',
                          style: const TextStyle(
                            fontSize: 10,
                            fontWeight: FontWeight.w700,
                            color: AppColors.teal,
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 7,
                ),
                child: Row(
                  children: [
                    const Icon(
                      Icons.movie_outlined,
                      size: 14,
                      color: AppColors.teal,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        att.name,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w600,
                          color: AppColors.darkText,
                        ),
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
    if (att.isAudio && url != null) {
      return GestureDetector(
        onTap: () => _openAttachment(att, kind: 'audio'),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
          decoration: BoxDecoration(
            color: Colors.black.withValues(alpha: 0.14),
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: AppColors.teal.withValues(alpha: 0.35)),
          ),
          child: Row(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(
                Icons.play_circle_outline_rounded,
                size: 20,
                color: AppColors.teal,
              ),
              const SizedBox(width: 7),
              ConstrainedBox(
                constraints: const BoxConstraints(maxWidth: 175),
                child: Text(
                  '${att.name}${att.sizeLabel.isNotEmpty ? ' · ${att.sizeLabel}' : ''}',
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                    color: fg,
                  ),
                ),
              ),
            ],
          ),
        ),
      );
    }
    final downloadUrl = widget.controller.client?.attachmentUrl(
      att.id,
      inline: false,
    );
    return GestureDetector(
      onTap: downloadUrl == null ? null : () => _openAttachment(att),
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 5),
        decoration: BoxDecoration(
          color: Colors.black.withValues(alpha: 0.08),
          borderRadius: BorderRadius.circular(8),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.insert_drive_file_outlined, size: 15, color: fg),
            const SizedBox(width: 5),
            ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 190),
              child: Text(
                att.name,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 12, color: fg),
              ),
            ),
            const SizedBox(width: 5),
            Icon(
              _downloadedFiles.containsKey(att.id)
                  ? Icons.check_circle_outline
                  : Icons.open_in_new,
              size: 13,
              color: _downloadedFiles.containsKey(att.id)
                  ? Colors.greenAccent.shade200
                  : fg.withValues(alpha: 0.75),
            ),
          ],
        ),
      ),
    );
  }

  void _showMessageActions(BuildContext context, TimelineMessage item) {
    final s = AppStrings.of(context, widget.controller);
    final m = item.primary;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final isStarred = _isTimelineItemStarred(item);
    final trimmedText = m.text.trim();
    final canReadFullscreen =
        trimmedText.length >= 300 || _hasFencedCodeBlock(trimmedText);
    final senderLabel = item.fromMe
        ? s.t('나', 'Me')
        : widget.controller.senderLabelFor(m);
    final timeLabel = _formatClock(m.sentAt, s);
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) => SafeArea(
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
            if (item.fromMe && item.recipients.isNotEmpty)
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 14, 16, 6),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      item.undeliveredCount == 0
                          ? s.t(
                              '✓ 모두 읽음 (${item.recipients.length}명)',
                              '✓ Read by all (${item.recipients.length})',
                            )
                          : s.t(
                              '읽음 확인 · ${item.recipients.length - item.undeliveredCount}/${item.recipients.length}명 전달됨',
                              'Read receipts · ${item.recipients.length - item.undeliveredCount}/${item.recipients.length} delivered',
                            ),
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                        color: AppColors.teal,
                      ),
                    ),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      children: [
                        for (final r in item.recipients)
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 3,
                            ),
                            decoration: BoxDecoration(
                              color:
                                  (r.delivered
                                          ? AppColors.emerald
                                          : AppColors.amber)
                                      .withValues(alpha: 0.14),
                              borderRadius: BorderRadius.circular(999),
                            ),
                            child: Text(
                              '${widget.controller.peerLabelById(r.peerId)} ${r.delivered ? '✓' : '⏳'}',
                              style: TextStyle(
                                fontSize: 11,
                                fontWeight: FontWeight.w600,
                                color: r.delivered
                                    ? AppColors.emerald
                                    : AppColors.amber,
                              ),
                            ),
                          ),
                      ],
                    ),
                    const SizedBox(height: 6),
                    const Divider(height: 1),
                  ],
                ),
              ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 10, 16, 6),
              child: Row(
                key: const ValueKey('msg-action-reactions-row'),
                mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                children: [
                  for (final emoji in _kQuickReactionEmojis)
                    Builder(
                      builder: (_) {
                        final active = _reactionsForMessage(m.id).contains(
                          emoji,
                        );
                        final activeBg = isDark
                            ? AppColors.primaryBg
                            : const Color(0xFFF0FDFA);
                        final activeBorder = isDark
                            ? AppColors.teal
                            : AppColors.chatUnreadLight;
                        final idleBg = isDark
                            ? AppColors.darkCard
                            : const Color(0xFFF1F5F9);
                        final idleBorder = isDark
                            ? AppColors.darkBorder
                            : AppColors.lightBorder;
                        final reactTooltip = active
                            ? s.t('반응 $emoji 해제', 'Remove $emoji reaction')
                            : s.t('반응 $emoji 추가', 'React with $emoji');
                        return Semantics(
                          button: true,
                          selected: active,
                          label: reactTooltip,
                          child: Tooltip(
                            message: reactTooltip,
                            child: Material(
                              color: active ? activeBg : idleBg,
                              shape: CircleBorder(
                                side: BorderSide(
                                  color: active ? activeBorder : idleBorder,
                                  width: active ? 1.5 : 1,
                                ),
                              ),
                              child: InkWell(
                                key: ValueKey(
                                  'msg-action-react-${m.id}-$emoji',
                                ),
                                customBorder: const CircleBorder(),
                                onTap: () {
                                  Navigator.of(ctx).pop();
                                  unawaited(
                                    _toggleMessageReaction(m.id, emoji),
                                  );
                                },
                                child: SizedBox(
                                  width: 48,
                                  height: 48,
                                  child: Center(
                                    child: Text(
                                      emoji,
                                      style: const TextStyle(fontSize: 20),
                                    ),
                                  ),
                                ),
                              ),
                            ),
                          ),
                        );
                      },
                    ),
                ],
              ),
            ),
            const Divider(height: 1),
            ListTile(
              leading: const Icon(Icons.reply),
              title: Text(s.t('인용 답장', 'Reply')),
              onTap: () {
                Navigator.of(ctx).pop();
                _mutate(() => _replyTo = m);
              },
            ),
            ListTile(
              key: const ValueKey('msg-action-star'),
              minTileHeight: 48,
              visualDensity: VisualDensity.standard,
              leading: Icon(
                isStarred ? Icons.star_rounded : Icons.star_outline_rounded,
                color: isDark ? AppColors.amber : AppColors.amberLightText,
              ),
              title: Text(
                isStarred
                    ? s.t('즐겨찾기 해제', 'Unstar')
                    : s.t('⭐ 즐겨찾기', '⭐ Star'),
              ),
              onTap: () {
                Navigator.of(ctx).pop();
                unawaited(_toggleStarMessageItem(item));
              },
            ),
            if (m.text.trim().isNotEmpty)
              ListTile(
                leading: Icon(
                  _speakingMsgId == m.id
                      ? Icons.stop_circle_outlined
                      : Icons.volume_up_outlined,
                ),
                title: Text(
                  _speakingMsgId == m.id
                      ? s.t('음성 읽기 중지', 'Stop Reading')
                      : s.t('음성으로 듣기 (내장 TTS)', 'Read Aloud (Built-in TTS)'),
                ),
                onTap: () {
                  Navigator.of(ctx).pop();
                  unawaited(_toggleSpeakMessage(m));
                },
              ),
            ListTile(
              leading: const Icon(Icons.copy),
              title: Text(s.t('전체 복사', 'Copy All')),
              onTap: () {
                Clipboard.setData(ClipboardData(text: m.text));
                Navigator.of(ctx).pop();
                ScaffoldMessenger.of(context)
                  ..hideCurrentSnackBar()
                  ..showSnackBar(
                    SnackBar(
                      duration: const Duration(seconds: 2),
                      content: Text(s.t('복사되었습니다.', 'Copied.')),
                    ),
                  );
              },
            ),
            if (canReadFullscreen)
              ListTile(
                key: const ValueKey('msg-action-read-fullscreen'),
                minTileHeight: 48,
                visualDensity: VisualDensity.standard,
                leading: Icon(
                  Icons.chrome_reader_mode_outlined,
                  color: isDark ? AppColors.teal : AppColors.chatUnreadLight,
                ),
                title: Text(s.t('전체 화면으로 읽기', 'Read Fullscreen')),
                onTap: () {
                  Navigator.of(ctx).pop();
                  _openMarkdownReaderSheet(
                    sender: senderLabel,
                    timeLabel: timeLabel,
                    text: m.text,
                  );
                },
              ),
            if (m.text.trim().isNotEmpty)
              ListTile(
                key: const ValueKey('msg-action-partial-copy'),
                leading: const Icon(Icons.select_all_rounded),
                title: Text(s.t('일부 텍스트 선택 · 복사', 'Select & Copy Text')),
                subtitle: Text(
                  s.t('원하는 부분만 드래그해서 복사', 'Drag to select and copy a portion'),
                ),
                onTap: () {
                  Navigator.of(ctx).pop();
                  _showPartialCopySheet(context, m.text);
                },
              ),
            ListTile(
              key: const ValueKey('msg-action-select'),
              minTileHeight: 48,
              visualDensity: VisualDensity.standard,
              leading: Icon(
                Icons.checklist_rounded,
                color: isDark ? AppColors.teal : AppColors.chatUnreadLight,
              ),
              title: Text(s.t('메시지 여러 개 선택', 'Select Messages')),
              onTap: () {
                Navigator.of(ctx).pop();
                _enterSelectionMode(m.id);
              },
            ),
            ListTile(
              key: const ValueKey('msg-action-add-task'),
              leading: const Icon(Icons.push_pin_outlined),
              title: Text(s.t('업무 현황판에 등록', 'Add to Task Board')),
              onTap: () {
                Navigator.of(ctx).pop();
                unawaited(_showCreateTaskFromMessageSheet(m));
              },
            ),
            if (!widget.roomId.startsWith('task:') && widget.roomId != 'history')
              ListTile(
                key: const ValueKey('msg-action-split-topic'),
                minTileHeight: 48,
                visualDensity: VisualDensity.standard,
                leading: KubaiDuoIcon(
                  KubaiIconName.board,
                  size: 18,
                  color: isDark ? AppColors.teal : AppColors.chatUnreadLight,
                ),
                title: Text(
                  s.t('이 메시지부터 업무 주제로 분리', 'Split to Topic from Here'),
                ),
                onTap: () {
                  Navigator.of(ctx).pop();
                  unawaited(_showSplitTopicRoomSheet(context, anchorMessage: m));
                },
              ),
          ],
          ),
        ),
      ),
    );
  }

  Widget _buildSplitTopicJumpChip({
    required BuildContext context,
    required AppStrings s,
    required int taskId,
    required bool isDark,
    required bool isMine,
  }) {
    final chipBg = isMine
        ? (isDark ? const Color(0xFF072522) : Colors.white)
        : (isDark ? AppColors.primaryBg : const Color(0xFFE6F6F3));
    final chipFg = isMine
        ? (isDark ? const Color(0xFF9BF5E5) : const Color(0xFF0A4F48))
        : (isDark ? AppColors.primaryText : const Color(0xFF0A4F48));
    final chipBorder = isMine
        ? (isDark ? const Color(0xFF28635A) : const Color(0xFF0F766E))
        : (isDark ? AppColors.primaryBorder : const Color(0xFF0F766E));
    return OutlinedButton.icon(
      key: Key('split-topic-jump-$taskId'),
      onPressed: () {
        _textFocus.unfocus();
        Navigator.of(context).push(
          MaterialPageRoute<void>(
            builder: (_) => ChatRoomScreen(
              controller: widget.controller,
              roomId: 'task:$taskId',
              attachmentPicker: widget.attachmentPicker,
              attachmentLauncher: widget.attachmentLauncher,
              voiceService: widget.voiceService,
              mediaViewerService: widget.mediaViewerService,
              onOpenBoard: widget.onOpenBoard,
            ),
          ),
        );
      },
      icon: KubaiDuoIcon(KubaiIconName.board, size: 16, color: chipFg),
      label: Text(
        s.t('업무 #$taskId 주제방 열기', 'Open Task #$taskId Topic Room'),
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
      ),
      style: OutlinedButton.styleFrom(
        foregroundColor: chipFg,
        backgroundColor: chipBg,
        side: BorderSide(color: chipBorder, width: 1),
        minimumSize: const Size(48, 48),
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
        tapTargetSize: MaterialTapTargetSize.padded,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
        textStyle: const TextStyle(
          fontSize: 12.5,
          fontWeight: FontWeight.w700,
        ),
      ),
    );
  }

  Future<void> _showSplitTopicRoomSheet(
    BuildContext context, {
    ChatMessage? anchorMessage,
  }) async {
    final s = AppStrings.of(context, widget.controller);
    final roomMessages =
        widget.controller
            .messagesForRoom(widget.roomId)
            .where((m) => m.text.trim().isNotEmpty)
            .toList()
          ..sort((a, b) => a.id.compareTo(b.id));

    String initialTitle = '';
    if (anchorMessage != null && anchorMessage.text.trim().isNotEmpty) {
      initialTitle = _extractMessageTaskTitle(anchorMessage.text, s);
    } else if (roomMessages.isNotEmpty) {
      initialTitle = _extractMessageTaskTitle(roomMessages.last.text, s);
    }

    final initialAssignees = widget.controller
        .roomMembers(widget.roomId)
        .where((p) => !p.isHuman)
        .map((p) => p.id)
        .toSet();
    if (widget.roomId == 'all') {
      final onlineIds = widget.controller.botPeers
          .where((p) => p.isOnline)
          .map((p) => p.id)
          .toSet();
      if (onlineIds.isNotEmpty) {
        initialAssignees
          ..clear()
          ..addAll(onlineIds);
      }
    }

    final result = await showModalBottomSheet<TaskSplitResult>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _SplitTopicRoomSheet(
        controller: widget.controller,
        sourceRoomId: widget.roomId,
        roomMessages: roomMessages,
        initialTitle: initialTitle,
        initialAssignees: initialAssignees,
        anchorMessage: anchorMessage,
      ),
    );
    if (result == null || !mounted) return;

    ScaffoldMessenger.of(this.context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          persist: false,
          content: Text(
            s.t(
              '업무 #${result.task.id} 주제방으로 분리했습니다',
              'Split into Task #${result.task.id} topic room',
            ),
          ),
        ),
      );

    _textFocus.unfocus();
    final targetRoomId = result.room.id.trim().isNotEmpty
        ? result.room.id.trim()
        : 'task:${result.task.id}';
    await Navigator.of(this.context).push(
      MaterialPageRoute<void>(
        builder: (_) => ChatRoomScreen(
          controller: widget.controller,
          roomId: targetRoomId,
          attachmentPicker: widget.attachmentPicker,
          attachmentLauncher: widget.attachmentLauncher,
          voiceService: widget.voiceService,
          mediaViewerService: widget.mediaViewerService,
          onOpenBoard: widget.onOpenBoard,
        ),
      ),
    );
  }

  String _extractMessageTaskTitle(String rawText, AppStrings s) {
    for (final line in rawText.split(RegExp(r'\r?\n'))) {
      final trimmed = line.trim();
      if (trimmed.isNotEmpty) {
        if (trimmed.length <= 80) return trimmed;
        return trimmed.substring(0, 80).trimRight();
      }
    }
    return s.t('메시지 업무', 'Message Task');
  }

  Future<void> _showCreateTaskFromMessageSheet(ChatMessage m) async {
    final s = AppStrings.of(context, widget.controller);
    final initialTitle = _extractMessageTaskTitle(m.text, s);
    final initialDesc = m.text.trim();
    await _openCreateTaskSheet(
      s: s,
      initialTitle: initialTitle,
      initialDescription: initialDesc,
      roomId: widget.roomId == 'history' ? null : widget.roomId,
      sourceMessageId: m.id > 0 ? m.id : null,
    );
  }

  Future<void> _openCreateTaskSheet({
    required AppStrings s,
    required String initialTitle,
    required String initialDescription,
    required String? roomId,
    required int? sourceMessageId,
  }) async {
    final initialAssignees = <String>{};
    if (widget.roomId.startsWith('direct:')) {
      final peerId = widget.roomId.substring(7);
      if (widget.controller.botPeers.any((b) => b.id == peerId)) {
        initialAssignees.add(peerId);
      }
    }
    final created = await showModalBottomSheet<bool>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _CreateTaskFromMessageSheet(
        controller: widget.controller,
        initialTitle: initialTitle,
        initialDescription: initialDescription,
        initialAssignees: initialAssignees,
        roomId: roomId,
        sourceMessageId: sourceMessageId,
      ),
    );
    if (created != true || !mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          persist: false,
          content: Text(s.t('업무 등록됨', 'Task created')),
          action: SnackBarAction(
            label: s.t('현황판 보기', 'View Board'),
            onPressed: () {
              final cb = widget.onOpenBoard;
              if (cb != null) {
                cb();
                return;
              }
              if (!mounted) return;
              Navigator.of(context).push(
                MaterialPageRoute<void>(
                  builder: (_) => Scaffold(
                    appBar: AppBar(
                      title: Text(s.t('업무 현황판', 'Task Board')),
                    ),
                    body: BoardTab(controller: widget.controller),
                  ),
                ),
              );
            },
          ),
        ),
      );
  }

  bool _shouldCollapseLongMessage(String text) {
    final trimmed = text.trim();
    if (trimmed.length > _kCollapseCharLimit) return true;
    var lines = 1;
    for (var i = 0; i < trimmed.length; i++) {
      if (trimmed.codeUnitAt(i) == 10) {
        lines++;
        if (lines >= _kCollapseLineLimit) return true;
      }
    }
    return false;
  }

  String _buildLongMessagePreview(String text) {
    return buildSmartMessagePreview(
      text,
      maxLines: _kPreviewLineLimit,
      maxChars: _kPreviewCharLimit,
    );
  }

  /// Pushes the full-screen report viewer for a chat-embedded
  /// `[[report:<id>|<title>]]` link card.
  void _openHubBotReportViewer(int reportId, String title) {
    final s = AppStrings.of(context, widget.controller);
    final client = widget.controller.client;
    if (client == null) {
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              s.t(
                '허브에 연결되어 있지 않아 보고서를 열 수 없습니다.',
                'Cannot open the report without a connected hub.',
              ),
            ),
          ),
        );
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => HubBotReportViewerScreen(
          controller: widget.controller,
          reportId: reportId,
          initialTitle: title,
        ),
      ),
    );
  }

  void _openFullMessageViewer(
    BuildContext context, {
    required String sender,
    required String timeLabel,
    required String text,
    required bool isMine,
  }) {
    final s = AppStrings.of(context, widget.controller);
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (ctx) {
          final isDark = Theme.of(ctx).brightness == Brightness.dark;
          final fg = isDark ? AppColors.darkText : AppColors.lightText;
          final muted = isDark ? AppColors.darkMuted : AppColors.lightMuted;
          return Scaffold(
            key: const ValueKey('full-message-viewer'),
            appBar: AppBar(
              titleSpacing: 0,
              title: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    sender,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 15.5,
                      fontWeight: FontWeight.w700,
                      letterSpacing: -0.2,
                    ),
                  ),
                  if (timeLabel.isNotEmpty)
                    Text(
                      timeLabel,
                      style: TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w500,
                        color: muted,
                      ),
                    ),
                ],
              ),
              bottom: PreferredSize(
                preferredSize: const Size.fromHeight(0.6),
                child: Container(
                  height: 0.6,
                  color: isDark
                      ? Colors.white.withValues(alpha: 0.08)
                      : const Color(0xFFE5ECF2),
                ),
              ),
              actions: [
                TextButton.icon(
                  onPressed: () {
                    Clipboard.setData(ClipboardData(text: text));
                    ScaffoldMessenger.of(ctx)
                      ..hideCurrentSnackBar()
                      ..showSnackBar(
                        SnackBar(
                          duration: const Duration(seconds: 2),
                          content: Text(s.t('복사되었습니다.', 'Copied.')),
                        ),
                      );
                  },
                  icon: const Icon(Icons.copy_rounded, size: 16),
                  label: Text(
                    s.t('복사', 'Copy'),
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                ),
                const SizedBox(width: 4),
              ],
            ),
            body: SafeArea(
              child: SelectionArea(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(18, 16, 18, 36),
                  child: SizedBox(
                    width: double.infinity,
                    child: _ChatMessageRichBody(
                      key: const ValueKey('full-message-text'),
                      text: text,
                      baseStyle: TextStyle(
                        fontSize: 15,
                        height: 1.6,
                        color: fg,
                      ),
                      isDark: isDark,
                      isMine: false,
                      onOpenLink: (url, label) =>
                          _openMarkdownLink(url, label: label),
                      onExpandCode: (code, lang) => _openCodeArtifactSheet(
                        code: code,
                        language: lang,
                      ),
                    ),
                  ),
                ),
              ),
            ),
          );
        },
      ),
    );
  }

  void _showPartialCopySheet(BuildContext context, String text) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      backgroundColor: isDark ? AppColors.darkPanel : AppColors.lightCard,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(
          top: Radius.circular(AppRadius.sheet),
        ),
      ),
      clipBehavior: Clip.antiAlias,
      builder: (ctx) {
        final maxHeight = MediaQuery.of(ctx).size.height * 0.78;
        final textColor = isDark ? AppColors.darkText : const Color(0xFF0F172A);
        final hintColor = isDark ? AppColors.darkSoft : const Color(0xFF475569);
        final boxBg = isDark ? AppColors.darkCard : AppColors.lightBg;
        final boxBorder = isDark ? AppColors.darkBorder : AppColors.lightBorder;
        final accent = isDark ? AppColors.teal : AppColors.lightTeal;

        return ConstrainedBox(
          constraints: BoxConstraints(maxHeight: maxHeight),
          child: SafeArea(
            top: false,
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          s.t('일부 텍스트 선택 · 복사', 'Select & Copy Text'),
                          style: TextStyle(
                            fontSize: 15.5,
                            fontWeight: FontWeight.w700,
                            color: textColor,
                          ),
                        ),
                      ),
                      TextButton.icon(
                        style: TextButton.styleFrom(
                          foregroundColor: accent,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 10,
                            vertical: 6,
                          ),
                          minimumSize: const Size(0, 32),
                          tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                        ),
                        onPressed: () {
                          Clipboard.setData(ClipboardData(text: text));
                          Navigator.of(ctx).pop();
                          ScaffoldMessenger.of(context)
                            ..hideCurrentSnackBar()
                            ..showSnackBar(
                              SnackBar(
                                duration: const Duration(seconds: 2),
                                content: Text(s.t('복사되었습니다.', 'Copied.')),
                              ),
                            );
                        },
                        icon: const Icon(Icons.copy_rounded, size: 16),
                        label: Text(
                          s.t('전체 복사', 'Copy All'),
                          style: const TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      ),
                      IconButton(
                        tooltip: s.t('닫기', 'Close'),
                        icon: Icon(
                          Icons.close_rounded,
                          size: 20,
                          color: hintColor,
                        ),
                        visualDensity: VisualDensity.compact,
                        onPressed: () => Navigator.of(ctx).pop(),
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(
                    s.t(
                      '복사할 부분을 길게 누르거나 드래그해서 선택하세요.',
                      'Long-press or drag to select the text you want to copy.',
                    ),
                    style: TextStyle(fontSize: 12, color: hintColor),
                  ),
                  const SizedBox(height: 12),
                  Flexible(
                    child: Container(
                      width: double.infinity,
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: boxBg,
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(color: boxBorder),
                      ),
                      child: SingleChildScrollView(
                        child: SelectableText(
                          text,
                          key: const ValueKey('partial-copy-selectable-text'),
                          enableInteractiveSelection: true,
                          style: TextStyle(
                            fontSize: 14.5,
                            height: 1.5,
                            color: textColor,
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      },
    );
  }
}


/// Inline 176px attachment tile backed by [AttachmentImageCache].
///
/// Uses the hub-scoped attachment id as the cache key (never the token-bearing
/// URL) and falls back to `Image.network` when the cache is unavailable, in
/// tests/Demo Mode, or after a decode/download error. [cacheWidth] caps decode
/// memory for 4K screenshots while the full viewer still shows full resolution.
class _CachedInlineAttachmentImage extends StatefulWidget {
  const _CachedInlineAttachmentImage({
    required this.attachmentId,
    required this.url,
    required this.headers,
    required this.hubScope,
    required this.cacheEnabled,
    required this.cacheWidth,
    required this.fg,
    required this.name,
    required this.sizeLabel,
  });

  final String attachmentId;
  final String url;
  final Map<String, String>? headers;
  final String hubScope;
  final bool cacheEnabled;
  final int cacheWidth;
  final Color fg;
  final String name;
  final String sizeLabel;

  @override
  State<_CachedInlineAttachmentImage> createState() =>
      _CachedInlineAttachmentImageState();
}

class _CachedInlineAttachmentImageState
    extends State<_CachedInlineAttachmentImage> {
  late Future<Uint8List?> _bytesFuture;

  @override
  void initState() {
    super.initState();
    _bytesFuture = _load();
  }

  @override
  void didUpdateWidget(covariant _CachedInlineAttachmentImage oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.attachmentId != widget.attachmentId ||
        oldWidget.url != widget.url ||
        oldWidget.hubScope != widget.hubScope ||
        oldWidget.cacheEnabled != widget.cacheEnabled) {
      _bytesFuture = _load();
    }
  }

  Future<Uint8List?> _load() {
    if (!widget.cacheEnabled) return Future<Uint8List?>.value(null);
    final uri = Uri.tryParse(widget.url);
    if (uri == null) return Future<Uint8List?>.value(null);
    return AttachmentImageCache.instance.load(
      hubScope: widget.hubScope,
      attachmentId: widget.attachmentId,
      uri: uri,
      headers: widget.headers ?? const <String, String>{},
    );
  }

  Widget _loading() => Container(
    height: 120,
    width: 210,
    color: Colors.black.withValues(alpha: 0.22),
    alignment: Alignment.center,
    child: const SizedBox(
      width: 22,
      height: 22,
      child: CircularProgressIndicator(strokeWidth: 2),
    ),
  );

  Widget _error() => Container(
    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
    decoration: BoxDecoration(
      color: Colors.black.withValues(alpha: 0.16),
      borderRadius: BorderRadius.circular(8),
    ),
    child: Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Icon(Icons.image_outlined, size: 16, color: widget.fg),
        const SizedBox(width: 6),
        Flexible(
          child: Text(
            '${widget.name}${widget.sizeLabel.isNotEmpty ? ' · ${widget.sizeLabel}' : ''}',
            overflow: TextOverflow.ellipsis,
            style: TextStyle(fontSize: 12, color: widget.fg),
          ),
        ),
      ],
    ),
  );

  Widget _networkImage() => Image.network(
    widget.url,
    headers: widget.headers,
    height: 176,
    fit: BoxFit.cover,
    cacheWidth: widget.cacheWidth,
    loadingBuilder: (_, child, progress) {
      if (progress == null) return child;
      return _loading();
    },
    errorBuilder: (_, _, _) => _error(),
  );

  @override
  Widget build(BuildContext context) {
    return FutureBuilder<Uint8List?>(
      future: _bytesFuture,
      builder: (context, snapshot) {
        final bytes = snapshot.data;
        if (bytes != null && bytes.isNotEmpty) {
          return Image.memory(
            bytes,
            height: 176,
            fit: BoxFit.cover,
            cacheWidth: widget.cacheWidth,
            gaplessPlayback: true,
            errorBuilder: (_, _, _) => _networkImage(),
          );
        }
        if (snapshot.connectionState == ConnectionState.done) {
          return _networkImage();
        }
        return _loading();
      },
    );
  }
}

/// The docked date slot resizes the top-anchored message list from its top
/// edge. Shifting the offset by the same amount during that layout keeps
/// messages where they are on screen (and a bottom-pinned list pinned), even
/// if a `jumpTo` computed from the old extents ran just before.
class _StickySlotScrollPhysics extends AlwaysScrollableScrollPhysics {
  const _StickySlotScrollPhysics(this.takeShift, {super.parent});

  /// Returns the pending offset shift and clears it.
  final double Function() takeShift;

  @override
  _StickySlotScrollPhysics applyTo(ScrollPhysics? ancestor) =>
      _StickySlotScrollPhysics(takeShift, parent: buildParent(ancestor));

  @override
  double adjustPositionForNewDimensions({
    required ScrollMetrics oldPosition,
    required ScrollMetrics newPosition,
    required bool isScrolling,
    required double velocity,
  }) {
    final shift = oldPosition.viewportDimension == newPosition.viewportDimension
        ? 0.0
        : takeShift();
    if (shift == 0.0) {
      return super.adjustPositionForNewDimensions(
        oldPosition: oldPosition,
        newPosition: newPosition,
        isScrolling: isScrolling,
        velocity: velocity,
      );
    }
    return clampDouble(
      newPosition.pixels + shift,
      newPosition.minScrollExtent,
      newPosition.maxScrollExtent,
    );
  }
}
