part of '../chat_room_screen.dart';

/// Slash-macro / chat-density / starred / room-goal / reactions /
/// TTS-rate / zen-mode preferences and their banners, plus the reply-thread,
/// date-jump, selection, batch, gallery, and unread helper flows for
/// `_ChatRoomScreenState`.
extension _ChatRoomPrefsAndTools on _ChatRoomScreenState {
  bool _isTimelineItemStarred(TimelineMessage item) {
    return _starredMsgIds.contains(item.primary.id) ||
        item.ids.any(_starredMsgIds.contains);
  }

  Future<void> _loadSlashMacros() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_slashMacrosStorageKey);
      if (raw == null || raw.trim().isEmpty) return;
      final decoded = jsonDecode(raw);
      if (decoded is! List) return;
      final loaded = <_SlashMacro>[];
      for (final entry in decoded) {
        final macro = _SlashMacro.fromJson(entry);
        if (macro != null) loaded.add(macro);
      }
      if (!mounted) return;
      _mutate(() => _customSlashMacros = loaded);
    } catch (_) {}
  }

  Future<void> _saveCustomSlashMacros(List<_SlashMacro> next) async {
    if (mounted) {
      _mutate(() => _customSlashMacros = List<_SlashMacro>.unmodifiable(next));
    }
    try {
      final prefs = await SharedPreferences.getInstance();
      if (next.isEmpty) {
        await prefs.remove(_slashMacrosStorageKey);
      } else {
        await prefs.setString(
          _slashMacrosStorageKey,
          jsonEncode(next.map((m) => m.toJson()).toList()),
        );
      }
    } catch (_) {}
  }

  Future<void> _loadChatDensity() async {
    final initialControllerDensity = widget.controller.chatDensity;
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getString(_chatDensityStorageKey);
      if (!mounted || saved == null) return;
      if (widget.controller.chatDensity != initialControllerDensity) return;
      final next = _parseChatDensity(saved);
      if (next != _chatDensity) {
        _mutate(() => _chatDensity = next);
      }
      final nextValue = _chatDensityValue(next);
      if (widget.controller.chatDensity != nextValue) {
        await widget.controller.setChatDensity(nextValue);
      }
    } catch (_) {}
  }

  Future<void> _toggleChatDensity() async {
    final next = _chatDensity == _ChatDensity.compact
        ? _ChatDensity.comfortable
        : _ChatDensity.compact;
    _mutate(() => _chatDensity = next);
    try {
      await widget.controller.setChatDensity(_chatDensityValue(next));
    } catch (_) {}
  }

  Future<void> _loadStarredMessages() async {
    final targetKey = _starredStorageKey;
    final seq = ++_starredLoadSeq;
    _loadedStarredStorageKey = targetKey;
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getStringList(targetKey) ?? const <String>[];
      final parsed = <int>{};
      for (final item in raw) {
        final id = int.tryParse(item);
        if (id != null) parsed.add(id);
      }
      if (!mounted ||
          seq != _starredLoadSeq ||
          _starredStorageKey != targetKey) {
        return;
      }
      _mutate(() => _starredMsgIds = parsed);
    } catch (_) {}
  }

  Future<void> _persistStarredMsgIds(Set<int> next, String targetKey) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      if (next.isEmpty) {
        await prefs.remove(targetKey);
      } else {
        final sorted = next.toList()..sort();
        await prefs.setStringList(
          targetKey,
          sorted.map((id) => id.toString()).toList(),
        );
      }
    } catch (_) {}
  }

  Future<void> _toggleStarMessageItem(TimelineMessage item) async {
    final targetKey = _starredStorageKey;
    final next = Set<int>.from(_starredMsgIds);
    final currentlyStarred = _isTimelineItemStarred(item);
    if (currentlyStarred) {
      next.remove(item.primary.id);
      for (final id in item.ids) {
        next.remove(id);
      }
    } else {
      next.add(item.primary.id);
    }
    _mutate(() => _starredMsgIds = next);
    await _persistStarredMsgIds(next, targetKey);
  }

  Future<void> _loadRoomGoal() async {
    final targetKey = _roomGoalStorageKey;
    final seq = ++_roomGoalLoadSeq;
    _loadedRoomGoalStorageKey = targetKey;
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = (prefs.getString(targetKey) ?? '').trim();
      if (!mounted ||
          seq != _roomGoalLoadSeq ||
          _roomGoalStorageKey != targetKey) {
        return;
      }
      _mutate(() {
        _roomGoal = saved;
        if (saved.isEmpty) {
          _roomGoalExpanded = false;
          _roomGoalDismissed = false;
        }
      });
    } catch (_) {}
  }

  Future<void> _saveRoomGoal(String rawGoal, AppStrings s) async {
    final targetKey = _roomGoalStorageKey;
    final trimmed = rawGoal.trim();
    _roomGoalLoadSeq++;
    _loadedRoomGoalStorageKey = targetKey;
    if (mounted) {
      _mutate(() {
        _roomGoal = trimmed;
        _roomGoalDismissed = false;
        if (trimmed.isEmpty) {
          _roomGoalExpanded = false;
        }
      });
    }
    try {
      final prefs = await SharedPreferences.getInstance();
      if (trimmed.isEmpty) {
        await prefs.remove(targetKey);
      } else {
        await prefs.setString(targetKey, trimmed);
      }
    } catch (_) {}
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            trimmed.isEmpty
                ? s.t('방 목표를 삭제했습니다.', 'Room goal cleared.')
                : s.t('방 목표를 저장했습니다.', 'Room goal saved.'),
          ),
        ),
      );
  }

  Future<void> _showRoomGoalDialog(AppStrings s) async {
    final result = await showDialog<String>(
      context: context,
      builder: (_) => _RoomGoalDialog(
        initialGoal: _roomGoal,
        title: s.t('방 목표 / 고정 메모', 'Room Goal'),
        labelText: s.t('방 목표 또는 고정 메모', 'Room goal or pinned note'),
        hintText: s.t(
          '이 방의 핵심 목표나 참고 메모를 입력하세요…',
          'Enter the key goal or pinned note for this room…',
        ),
        cancelLabel: s.t('취소', 'Cancel'),
        clearLabel: s.t('삭제', 'Clear'),
        saveLabel: s.t('저장', 'Save'),
      ),
    );
    if (result == null || !mounted) return;
    await _saveRoomGoal(result, s);
  }

  void _toggleRoomGoalExpanded() {
    _mutate(() => _roomGoalExpanded = !_roomGoalExpanded);
  }

  void _dismissRoomGoalBanner() {
    _mutate(() {
      _roomGoalDismissed = true;
      _roomGoalExpanded = false;
    });
  }

  void _cycleUnansweredJump(List<int> unansweredIds) {
    if (unansweredIds.isEmpty) return;
    final int nextIdx;
    if (!_hasFocusedUnanswered) {
      nextIdx = 0;
    } else {
      nextIdx = (_unansweredJumpIndex + 1) % unansweredIds.length;
    }
    _mutate(() {
      _unansweredJumpIndex = nextIdx;
      _hasFocusedUnanswered = true;
    });
    _jumpToMessageIdInRoom(unansweredIds[nextIdx]);
  }

  Future<void> _handleClearUnanswered(
    BuildContext context,
    AppStrings s,
  ) async {
    if (widget.controller.isClearingUnansweredForRoom(widget.roomId)) return;
    final messenger = ScaffoldMessenger.maybeOf(context);
    try {
      final cleared = await widget.controller.clearUnansweredForRoom(
        widget.roomId,
      );
      if (!mounted) return;
      _mutate(() {
        _unansweredJumpIndex = 0;
        _hasFocusedUnanswered = false;
      });
      messenger
        ?..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 3),
            content: Text(
              s.t(
                '봇 답장 대기 ${cleared > 0 ? '$cleared건 ' : ''}표시를 해제했습니다.',
                cleared > 0
                    ? 'Cleared $cleared awaiting-bot alert(s).'
                    : 'Cleared awaiting-bot alerts.',
              ),
            ),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      final detail = e is HubApiException ? e.message : e.toString();
      messenger
        ?..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 4),
            content: Text(
              s.t(
                '답장 대기 해제에 실패했습니다. 다시 시도해 주세요. ($detail)',
                'Failed to clear awaiting-bot alerts. Please retry. ($detail)',
              ),
            ),
            action: SnackBarAction(
              label: s.t('다시 시도', 'Retry'),
              onPressed: () {
                if (!mounted) return;
                unawaited(_handleClearUnanswered(context, s));
              },
            ),
          ),
        );
    }
  }

  Widget _buildUnansweredJumpBar(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required List<int> unansweredIds,
  }) {
    final total = unansweredIds.length;
    final currentPos = (_unansweredJumpIndex.clamp(0, total - 1)) + 1;
    final bgColor = isDark ? const Color(0xFF2B2110) : const Color(0xFFFFFBEB);
    final borderColor = isDark
        ? const Color(0xFF785116)
        : const Color(0xFFFDE68A);
    final fgColor = isDark
        ? const Color(0xFFFDE68A)
        : const Color(0xFF92400E);
    final iconColor = isDark
        ? const Color(0xFFFBBF24)
        : const Color(0xFF92400E);
    final label = s.t(
      '⏳ 봇 답장 대기 $total건 · 이동 ($currentPos/$total)',
      '⏳ Awaiting bot ($total) · Jump ($currentPos/$total)',
    );
    final tooltip = s.t(
      '탭하여 다음 답장 대기 메시지로 이동 ($currentPos/$total)',
      'Tap to jump to next awaiting-bot message ($currentPos/$total)',
    );
    final clearLabel = s.t('해제', 'Clear');
    final clearTooltip = s.t(
      '봇 답장 대기 $total건 영구 해제',
      'Permanently clear $total awaiting-bot alert(s)',
    );

    return Material(
      color: bgColor,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          border: Border(bottom: BorderSide(color: borderColor, width: 1)),
        ),
        child: Row(
          children: [
            Expanded(
              child: Semantics(
                button: true,
                label: label,
                hint: tooltip,
                child: Tooltip(
                  message: tooltip,
                  child: InkWell(
                    key: const Key('chat-unanswered-jump-chip'),
                    onTap: () => _cycleUnansweredJump(unansweredIds),
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(minHeight: 48),
                      child: Padding(
                        padding: const EdgeInsets.only(
                          left: 12,
                          right: 8,
                          top: 10,
                          bottom: 10,
                        ),
                        child: Row(
                          children: [
                            Expanded(
                              child: Text(
                                label,
                                key: const Key('chat-unanswered-jump-label'),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 12.5,
                                  fontWeight: FontWeight.w700,
                                  color: fgColor,
                                  fontFeatures: const [
                                    FontFeature.tabularFigures(),
                                  ],
                                ),
                              ),
                            ),
                            const SizedBox(width: 4),
                            Icon(
                              Icons.unfold_more_rounded,
                              size: 18,
                              color: iconColor,
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            ),
            Container(width: 1, height: 24, color: borderColor),
            Semantics(
              button: true,
              label: clearTooltip,
              child: Tooltip(
                message: clearTooltip,
                child: InkWell(
                  key: const ValueKey('chat-unanswered-clear-btn'),
                  onTap: () => _handleClearUnanswered(context, s),
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(
                      minWidth: 48,
                      minHeight: 48,
                    ),
                    child: Padding(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 10,
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          KubaiDuoIcon(
                            KubaiIconName.check,
                            size: 15,
                            color: fgColor,
                          ),
                          const SizedBox(width: 4),
                          Text(
                            clearLabel,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 12,
                              fontWeight: FontWeight.w700,
                              color: fgColor,
                            ),
                          ),
                        ],
                      ),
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

  Widget _buildRoomGoalBanner(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
  }) {
    final bgColor = isDark ? AppColors.primaryBg : const Color(0xFFF0FDFA);
    final borderColor = isDark
        ? AppColors.primaryBorder
        : const Color(0xFF99F6E4);
    final accentColor = isDark
        ? AppColors.primaryText
        : AppColors.chatUnreadLight;
    final bodyColor = isDark ? AppColors.darkText : AppColors.lightText;
    final actionColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final toggleTooltip = _roomGoalExpanded
        ? s.t('방 목표 접기', 'Collapse room goal')
        : s.t('방 목표 펼치기', 'Expand room goal');
    final editLabel = s.t('방 목표 편집', 'Edit room goal');
    final dismissLabel = s.t('방 목표 배너 숨기기', 'Dismiss room goal banner');

    return Material(
      key: const ValueKey('chat-room-goal-banner'),
      color: bgColor,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          border: Border(bottom: BorderSide(color: borderColor, width: 1)),
        ),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.center,
          children: [
            Expanded(
              child: Semantics(
                button: true,
                label: '${s.t('방 목표', 'Room Goal')}: $_roomGoal',
                hint: toggleTooltip,
                child: Tooltip(
                  message: toggleTooltip,
                  child: InkWell(
                    key: const ValueKey('chat-room-goal-toggle'),
                    onTap: _toggleRoomGoalExpanded,
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(minHeight: 48),
                      child: Padding(
                        padding: const EdgeInsets.fromLTRB(12, 8, 4, 8),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          mainAxisAlignment: MainAxisAlignment.center,
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                Icon(
                                  Icons.push_pin_rounded,
                                  size: 14,
                                  color: accentColor,
                                ),
                                const SizedBox(width: 4),
                                Flexible(
                                  child: Text(
                                    s.t('방 목표', 'Room Goal'),
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontSize: 11.5,
                                      fontWeight: FontWeight.w700,
                                      color: accentColor,
                                    ),
                                  ),
                                ),
                                const SizedBox(width: 2),
                                Icon(
                                  _roomGoalExpanded
                                      ? Icons.expand_less_rounded
                                      : Icons.expand_more_rounded,
                                  size: 16,
                                  color: accentColor,
                                ),
                              ],
                            ),
                            const SizedBox(height: 2),
                            if (_roomGoalExpanded)
                              ConstrainedBox(
                                constraints: const BoxConstraints(
                                  maxHeight: 160,
                                ),
                                child: SingleChildScrollView(
                                  child: Text(
                                    _roomGoal,
                                    key: const ValueKey('chat-room-goal-text'),
                                    style: TextStyle(
                                      fontSize: 13,
                                      height: 1.4,
                                      fontWeight: FontWeight.w500,
                                      color: bodyColor,
                                    ),
                                  ),
                                ),
                              )
                            else
                              Text(
                                _roomGoal,
                                key: const ValueKey('chat-room-goal-text'),
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 13,
                                  height: 1.35,
                                  fontWeight: FontWeight.w500,
                                  color: bodyColor,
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
              label: editLabel,
              child: IconButton(
                key: const ValueKey('chat-room-goal-edit-btn'),
                tooltip: editLabel,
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
                  Icons.edit_outlined,
                  size: 18,
                  color: actionColor,
                ),
                onPressed: () => unawaited(_showRoomGoalDialog(s)),
              ),
            ),
            Semantics(
              button: true,
              label: dismissLabel,
              child: IconButton(
                key: const ValueKey('chat-room-goal-dismiss-btn'),
                tooltip: dismissLabel,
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
                  Icons.close_rounded,
                  size: 18,
                  color: actionColor,
                ),
                onPressed: _dismissRoomGoalBanner,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _loadHapticsPreference() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final enabled = prefs.getBool(_hapticsEnabledStorageKey) ?? true;
      if (!mounted) return;
      _hapticsEnabled = enabled;
    } catch (_) {}
  }

  void _triggerLightHaptic() {
    if (!_hapticsEnabled) return;
    try {
      unawaited(HapticFeedback.lightImpact());
    } catch (_) {}
  }

  Future<void> _loadMessageReactions() async {
    final targetKey = _reactionsStorageKey;
    final seq = ++_reactionsLoadSeq;
    _loadedReactionsStorageKey = targetKey;
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(targetKey);
      final parsed = <int, List<String>>{};
      if (raw != null && raw.trim().isNotEmpty) {
        final decoded = jsonDecode(raw);
        if (decoded is Map) {
          for (final entry in decoded.entries) {
            final msgId = int.tryParse(entry.key.toString());
            if (msgId == null || entry.value is! List) continue;
            final emojis = <String>[];
            for (final item in (entry.value as List)) {
              final emoji = item.toString();
              if (_kQuickReactionEmojis.contains(emoji) &&
                  !emojis.contains(emoji)) {
                emojis.add(emoji);
              }
            }
            if (emojis.isNotEmpty) {
              parsed[msgId] = emojis;
            }
          }
        }
      }
      if (!mounted ||
          seq != _reactionsLoadSeq ||
          _reactionsStorageKey != targetKey) {
        return;
      }
      _mutate(() => _msgReactions = parsed);
    } catch (_) {}
  }

  Future<void> _persistMessageReactions(
    Map<int, List<String>> next,
    String targetKey,
  ) async {
    try {
      final prefs = await SharedPreferences.getInstance();
      if (next.isEmpty) {
        await prefs.remove(targetKey);
      } else {
        final payload = <String, List<String>>{
          for (final e in next.entries)
            if (e.value.isNotEmpty) e.key.toString(): e.value,
        };
        if (payload.isEmpty) {
          await prefs.remove(targetKey);
        } else {
          await prefs.setString(targetKey, jsonEncode(payload));
        }
      }
    } catch (_) {}
  }

  List<String> _reactionsForMessage(int msgId) =>
      _msgReactions[msgId] ?? const <String>[];

  Future<void> _toggleMessageReaction(int msgId, String emoji) async {
    if (!_kQuickReactionEmojis.contains(emoji)) return;
    _triggerLightHaptic();
    final targetKey = _reactionsStorageKey;
    final next = <int, List<String>>{
      for (final e in _msgReactions.entries) e.key: List<String>.from(e.value),
    };
    final current = next[msgId] ?? <String>[];
    if (current.contains(emoji)) {
      current.remove(emoji);
      if (current.isEmpty) {
        next.remove(msgId);
      } else {
        next[msgId] = current;
      }
    } else {
      current.add(emoji);
      next[msgId] = current;
    }
    _mutate(() => _msgReactions = next);
    await _persistMessageReactions(next, targetKey);
  }

  void _toggleLongMessageExpanded(int msgId) {
    _triggerLightHaptic();
    _mutate(() {
      if (_expandedLongMsgIds.contains(msgId)) {
        _expandedLongMsgIds.remove(msgId);
      } else {
        _expandedLongMsgIds.add(msgId);
      }
    });
  }

  Future<void> _loadTtsRate() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getDouble(_ttsRateStorageKey);
      if (!mounted || saved == null) return;
      final matched = _kTtsRates.firstWhere(
        (r) => (r - saved).abs() < 0.01,
        orElse: () => 1.0,
      );
      if (matched != _ttsRate) {
        _mutate(() => _ttsRate = matched);
      }
    } catch (_) {}
  }

  Future<void> _cycleTtsRate() async {
    _triggerLightHaptic();
    final curIdx = _kTtsRates.indexWhere((r) => (r - _ttsRate).abs() < 0.01);
    final nextRate = _kTtsRates[(curIdx + 1) % _kTtsRates.length];
    _mutate(() => _ttsRate = nextRate);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setDouble(_ttsRateStorageKey, nextRate);
    } catch (_) {}
  }

  Future<void> _stopActiveTts() async {
    _triggerLightHaptic();
    _cancelActiveTtsSequence();
    await _voice.stopSpeak();
    if (mounted) {
      _mutate(() => _speakingMsgId = null);
    }
  }

  Widget _buildTtsMiniPlayer(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
    required Map<int, ChatMessage> msgById,
  }) {
    final speakingId = _speakingMsgId;
    if (speakingId == null) return const SizedBox.shrink();
    final speakingMsg = msgById[speakingId];
    final sender = speakingMsg != null
        ? widget.controller.senderLabelFor(speakingMsg)
        : s.t('메시지', 'Message');
    final bgColor = isDark ? AppColors.darkCard : const Color(0xFFF0FDFA);
    final borderColor = isDark
        ? AppColors.primaryBorder
        : const Color(0xFF99F6E4);
    final accentColor = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final textColor = isDark ? AppColors.darkText : AppColors.lightText;
    final stopColor = isDark ? AppColors.rose : AppColors.roseLightText;
    final rateLabel = _formatTtsRate(_ttsRate);
    final rateTooltip = s.t(
      '읽기 속도 변경 (현재 $rateLabel)',
      'Cycle playback speed (current $rateLabel)',
    );
    final stopTooltip = s.t('음성 읽기 중지', 'Stop reading aloud');

    return Material(
      key: const ValueKey('chat-tts-mini-player'),
      color: bgColor,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          border: Border(top: BorderSide(color: borderColor, width: 1)),
        ),
        padding: const EdgeInsets.only(left: 12, right: 4),
        child: Row(
          children: [
            Icon(Icons.graphic_eq_rounded, size: 18, color: accentColor),
            const SizedBox(width: 8),
            Expanded(
              child: Text(
                s.t('읽는 중 · $sender', 'Speaking · $sender'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                  color: textColor,
                ),
              ),
            ),
            Semantics(
              button: true,
              label: rateTooltip,
              child: Tooltip(
                message: rateTooltip,
                child: TextButton(
                  key: const ValueKey('chat-tts-speed-btn'),
                  style: TextButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    visualDensity: VisualDensity.standard,
                    tapTargetSize: MaterialTapTargetSize.padded,
                    foregroundColor: accentColor,
                    padding: const EdgeInsets.symmetric(horizontal: 10),
                  ),
                  onPressed: () => unawaited(_cycleTtsRate()),
                  child: Text(
                    rateLabel,
                    style: TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w800,
                      fontFeatures: const [FontFeature.tabularFigures()],
                      color: accentColor,
                    ),
                  ),
                ),
              ),
            ),
            Semantics(
              button: true,
              label: stopTooltip,
              child: IconButton(
                key: const ValueKey('chat-tts-stop-btn'),
                tooltip: stopTooltip,
                visualDensity: VisualDensity.standard,
                constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
                style: IconButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  tapTargetSize: MaterialTapTargetSize.padded,
                ),
                icon: Icon(
                  Icons.stop_circle_rounded,
                  size: 22,
                  color: stopColor,
                ),
                onPressed: () => unawaited(_stopActiveTts()),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _loadZenMode() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final enabled = prefs.getBool(_chatZenModeStorageKey) ?? false;
      if (!mounted || enabled == _zenMode) return;
      _mutate(() => _zenMode = enabled);
    } catch (_) {}
  }

  Future<void> _setZenMode(bool enabled) async {
    _triggerLightHaptic();
    _mutate(() => _zenMode = enabled);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setBool(_chatZenModeStorageKey, enabled);
    } catch (_) {}
  }

  Future<void> _toggleZenMode() => _setZenMode(!_zenMode);

  Widget _buildZenIndicatorBar(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
  }) {
    final bgColor = isDark ? AppColors.primaryBg : const Color(0xFFF0FDFA);
    final borderColor = isDark
        ? AppColors.primaryBorder
        : const Color(0xFF99F6E4);
    final accentColor = isDark
        ? AppColors.primaryText
        : AppColors.chatUnreadLight;
    final exitLabel = s.t('집중 모드 종료 · Exit Zen', 'Exit Zen');

    return Material(
      key: const ValueKey('chat-zen-indicator'),
      color: bgColor,
      child: Container(
        width: double.infinity,
        decoration: BoxDecoration(
          border: Border(bottom: BorderSide(color: borderColor, width: 1)),
        ),
        padding: const EdgeInsets.only(left: 12, right: 4),
        child: Row(
          children: [
            Icon(
              Icons.self_improvement_rounded,
              size: 16,
              color: accentColor,
            ),
            const SizedBox(width: 6),
            Expanded(
              child: Text(
                s.t('집중 모드 활성화됨', 'Zen Focus Mode'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w700,
                  color: accentColor,
                ),
              ),
            ),
            Semantics(
              button: true,
              label: exitLabel,
              child: Tooltip(
                message: exitLabel,
                child: TextButton.icon(
                  key: const ValueKey('chat-zen-exit-btn'),
                  style: TextButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    visualDensity: VisualDensity.standard,
                    tapTargetSize: MaterialTapTargetSize.padded,
                    foregroundColor: accentColor,
                    padding: const EdgeInsets.symmetric(horizontal: 10),
                  ),
                  onPressed: () => unawaited(_setZenMode(false)),
                  icon: Icon(
                    Icons.fullscreen_exit_rounded,
                    size: 16,
                    color: accentColor,
                  ),
                  label: Text(
                    s.t('Exit Zen', 'Exit Zen'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w800,
                      color: accentColor,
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

  Future<void> _retryRoomLoad() async {
    if (!mounted) return;
    _triggerLightHaptic();
    final targetRoomId = widget.roomId;
    _mutate(() => _roomLoadError = null);
    if (widget.controller.connectionState != HubConnectionState.live &&
        widget.controller.activeHub != null) {
      await widget.controller.connectActiveHub();
    }
    if (!mounted || widget.roomId != targetRoomId) return;
    await widget.controller.loadRoomInitial(targetRoomId);
    if (!mounted || widget.roomId != targetRoomId) return;
    final msgs = widget.controller.messagesForRoom(targetRoomId);
    _mutate(() {
      _roomLoadError = msgs.isEmpty ? widget.controller.lastError : null;
    });
    if (msgs.isNotEmpty) {
      _lastSeenLatestMsgId = msgs.last.id;
      _scrollToBottom(animate: false, settlePasses: 4, markInitialDone: true);
    }
  }

  Widget _buildRoomErrorCard(
    BuildContext context, {
    required AppStrings s,
    required bool isDark,
  }) {
    final cardBg = isDark ? AppColors.darkCard : AppColors.lightCard;
    final borderColor = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final titleColor = isDark ? AppColors.darkText : AppColors.lightText;
    final bodyColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final iconColor = isDark ? AppColors.rose : AppColors.roseLightText;
    final retryBg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final retryFg = isDark ? AppColors.darkBg : Colors.white;
    final retryLabel = s.t('다시 시도', 'Retry');
    final errMsg = (_roomLoadError ?? '').trim();

    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(20),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Semantics(
            liveRegion: true,
            label: s.t('대화 불러오기 실패', 'Failed to load messages'),
            child: Container(
              key: const ValueKey('chat-error-card'),
              width: double.infinity,
              padding: const EdgeInsets.all(18),
              decoration: BoxDecoration(
                color: cardBg,
                borderRadius: BorderRadius.circular(AppRadius.lg),
                border: Border.all(color: borderColor, width: 1),
              ),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.cloud_off_rounded, size: 32, color: iconColor),
                  const SizedBox(height: 10),
                  Text(
                    s.t('대화를 불러오지 못했습니다', 'Couldn\'t load messages'),
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w700,
                      color: titleColor,
                    ),
                  ),
                  if (errMsg.isNotEmpty) ...[
                    const SizedBox(height: 6),
                    Text(
                      errMsg,
                      textAlign: TextAlign.center,
                      maxLines: 3,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 12.5,
                        height: 1.4,
                        color: bodyColor,
                      ),
                    ),
                  ],
                  const SizedBox(height: 14),
                  Semantics(
                    button: true,
                    label: retryLabel,
                    child: Tooltip(
                      message: retryLabel,
                      child: FilledButton.icon(
                        key: const ValueKey('chat-error-retry-btn'),
                        style: FilledButton.styleFrom(
                          backgroundColor: retryBg,
                          foregroundColor: retryFg,
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                          tapTargetSize: MaterialTapTargetSize.padded,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 18,
                            vertical: 12,
                          ),
                        ),
                        onPressed: () => unawaited(_retryRoomLoad()),
                        icon: Icon(
                          Icons.refresh_rounded,
                          size: 18,
                          color: retryFg,
                        ),
                        label: Text(
                          retryLabel,
                          style: TextStyle(
                            fontSize: 13.5,
                            fontWeight: FontWeight.w700,
                            color: retryFg,
                          ),
                        ),
                      ),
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

  Future<void> _expandChatWindowOrLoadOlder({
    required int hiddenOlderCount,
    required bool hasServerMore,
  }) async {
    _triggerLightHaptic();
    final hasClients = _scrollCtrl.hasClients;
    final prevMaxExtent = hasClients ? _scrollCtrl.position.maxScrollExtent : 0.0;
    final prevPixels = hasClients ? _scrollCtrl.position.pixels : 0.0;

    if (hiddenOlderCount > 0) {
      _mutate(() {
        _chatWindowLimit += _kChatWindowStep;
      });
      if (hasClients) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted || !_scrollCtrl.hasClients) return;
          final pos = _scrollCtrl.position;
          final delta = pos.maxScrollExtent - prevMaxExtent;
          if (delta > 0) {
            final anchored = (prevPixels + delta).clamp(0.0, pos.maxScrollExtent);
            _scrollCtrl.jumpTo(anchored);
          }
        });
      }
      return;
    }

    if (hasServerMore) {
      await widget.controller.loadOlderRoomMessages(widget.roomId);
      if (!mounted) return;
      final totalLen = widget.controller.timelineForRoom(widget.roomId).length;
      if (totalLen > _chatWindowLimit) {
        _mutate(() {
          _chatWindowLimit = totalLen;
        });
      }
      if (hasClients) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (!mounted || !_scrollCtrl.hasClients) return;
          final pos = _scrollCtrl.position;
          final delta = pos.maxScrollExtent - prevMaxExtent;
          if (delta > 0) {
            final anchored = (prevPixels + delta).clamp(0.0, pos.maxScrollExtent);
            _scrollCtrl.jumpTo(anchored);
          }
        });
      }
    }
  }

  Future<void> _copyRoomTranscript(
    AppStrings s,
    List<TimelineMessage> timeline,
  ) async {
    final loadedMessages = [for (final item in timeline) item.primary];
    if (loadedMessages.isEmpty) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              s.t('복사할 대화 내용이 없습니다.', 'No messages to copy.'),
            ),
          ),
        );
      return;
    }
    final roomTitle = widget.controller.roomTitle(widget.roomId);
    final markdown = ChatRoomScreen.formatRoomTranscriptMarkdown(
      roomTitle: roomTitle,
      messages: loadedMessages,
      senderLabelResolver: (m) => widget.controller.isMySender(m.fromId)
          ? s.t('나', 'Me')
          : widget.controller.senderLabelFor(m),
      emptyBodyPlaceholder: s.t('(내용 없음)', '(empty)'),
    );
    await Clipboard.setData(ClipboardData(text: markdown));
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            s.t(
              '대화록(Markdown)을 복사했습니다 (${loadedMessages.length}개 메시지).',
              'Copied room transcript (${loadedMessages.length} messages).',
            ),
          ),
        ),
      );
  }

  Map<int, List<ChatMessage>> _buildRepliesByParentId(
    List<TimelineMessage> timeline,
  ) {
    final idToParentPrimaryId = <int, int>{};
    for (final item in timeline) {
      final pid = item.primary.id;
      idToParentPrimaryId[pid] = pid;
      for (final id in item.ids) {
        idToParentPrimaryId[id] = pid;
      }
    }
    final map = <int, List<ChatMessage>>{};
    for (final item in timeline) {
      final replyToId = item.primary.replyToId;
      if (replyToId == null) continue;
      final parentPrimaryId = idToParentPrimaryId[replyToId];
      if (parentPrimaryId == null || parentPrimaryId == item.primary.id) {
        continue;
      }
      map.putIfAbsent(parentPrimaryId, () => <ChatMessage>[]).add(item.primary);
    }
    return map;
  }

  List<_ChatDateEntry> _buildDateEntries(
    List<TimelineMessage> timeline,
    AppStrings s,
  ) {
    final entriesByKey = <String, _ChatDateEntry>{};
    final orderedKeys = <String>[];
    for (final item in timeline) {
      final m = item.primary;
      final key = _dateKey(m.sentAt);
      if (key.isEmpty) continue;
      final existing = entriesByKey[key];
      if (existing == null) {
        orderedKeys.add(key);
        entriesByKey[key] = _ChatDateEntry(
          dateKey: key,
          label: _formatDateBadge(m.sentAt, s),
          firstMessageId: m.id,
          messageCount: 1,
        );
      } else {
        entriesByKey[key] = _ChatDateEntry(
          dateKey: existing.dateKey,
          label: existing.label,
          firstMessageId: existing.firstMessageId,
          messageCount: existing.messageCount + 1,
        );
      }
    }
    return [
      for (var i = orderedKeys.length - 1; i >= 0; i--)
        entriesByKey[orderedKeys[i]]!,
    ];
  }

  Future<void> _openReplyThreadSheet({
    required ChatMessage rootMsg,
    required List<ChatMessage> replies,
    required List<TimelineMessage> timeline,
    required int leadingOffset,
    required int totalItems,
  }) async {
    final isHistory = widget.roomId == 'history';
    final result = await showModalBottomSheet<_ReplyThreadAction>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _ReplyThreadSheet(
        controller: widget.controller,
        rootMessage: rootMsg,
        replies: replies,
        allowReply: !isHistory,
      ),
    );
    if (result == null || !mounted) return;
    if (result.replyToRoot) {
      _mutate(() => _replyTo = rootMsg);
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _textFocus.canRequestFocus) {
          _textFocus.requestFocus();
        }
      });
      return;
    }
    if (result.jumpMessageId != null) {
      _jumpToMessageId(
        result.jumpMessageId!,
        timeline,
        leadingOffset: leadingOffset,
        totalItems: totalItems,
      );
    }
  }

  Future<void> _openJumpToDateSheet(
    AppStrings s,
    List<TimelineMessage> timeline, {
    required int leadingOffset,
    required int totalItems,
  }) async {
    final entries = _buildDateEntries(timeline, s);
    if (entries.isEmpty) return;
    final targetMsgId = await showModalBottomSheet<int>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _JumpToDateSheet(
        controller: widget.controller,
        entries: entries,
      ),
    );
    if (targetMsgId != null && mounted) {
      _jumpToMessageId(
        targetMsgId,
        timeline,
        leadingOffset: leadingOffset,
        totalItems: totalItems,
      );
    }
  }

  void _enterSelectionMode(int initialMsgId) {
    ScaffoldMessenger.of(context).hideCurrentSnackBar();
    _mutate(() {
      _isSelectionMode = true;
      _selectedMsgIds
        ..clear()
        ..add(initialMsgId);
      _slashManualOpen = false;
      _slashStart = -1;
      _slashEnd = -1;
      _slashQuery = '';
      _mentionStart = -1;
      _mentionEnd = -1;
      _mentionQuery = '';
    });
  }

  void _exitSelectionMode() {
    if (!_isSelectionMode && _selectedMsgIds.isEmpty) return;
    _mutate(() {
      _isSelectionMode = false;
      _selectedMsgIds.clear();
    });
  }

  void _toggleMessageSelection(int msgId) {
    _mutate(() {
      if (_selectedMsgIds.contains(msgId)) {
        _selectedMsgIds.remove(msgId);
      } else {
        _selectedMsgIds.add(msgId);
      }
    });
  }

  void _toggleSelectAll(List<TimelineMessage> timeline) {
    final allIds = <int>{for (final item in timeline) item.primary.id};
    _mutate(() {
      if (allIds.isNotEmpty && _selectedMsgIds.containsAll(allIds)) {
        _selectedMsgIds.clear();
      } else {
        _selectedMsgIds
          ..clear()
          ..addAll(allIds);
      }
    });
  }

  String _formatTranscriptLine(TimelineMessage item, AppStrings s) {
    final m = item.primary;
    final sender = item.fromMe
        ? s.t('나', 'Me')
        : widget.controller.senderLabelFor(m);
    final body = m.text.trim().isNotEmpty
        ? m.text.trim()
        : (m.attachments.isNotEmpty
              ? '📎 ${m.attachments.first.name}'
              : s.t('(내용 없음)', '(empty)'));
    return '[$sender] $body';
  }

  Future<void> _batchCopySelected(
    AppStrings s,
    List<TimelineMessage> selectedItems,
  ) async {
    if (selectedItems.isEmpty) return;
    final combined = selectedItems
        .map((item) => _formatTranscriptLine(item, s))
        .join('\n');
    await Clipboard.setData(ClipboardData(text: combined));
    if (!mounted) return;
    _exitSelectionMode();
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            s.t(
              '${selectedItems.length}개 메시지를 복사했습니다.',
              'Copied ${selectedItems.length} messages.',
            ),
          ),
        ),
      );
  }

  Future<void> _batchToggleStarSelected(
    AppStrings s,
    List<TimelineMessage> selectedItems,
  ) async {
    if (selectedItems.isEmpty) return;
    final targetKey = _starredStorageKey;
    final allStarred = selectedItems.every(_isTimelineItemStarred);
    final next = Set<int>.from(_starredMsgIds);
    if (allStarred) {
      for (final item in selectedItems) {
        next.remove(item.primary.id);
        for (final id in item.ids) {
          next.remove(id);
        }
      }
    } else {
      for (final item in selectedItems) {
        next.add(item.primary.id);
      }
    }
    _mutate(() {
      _starredMsgIds = next;
      _isSelectionMode = false;
      _selectedMsgIds.clear();
    });
    await _persistStarredMsgIds(next, targetKey);
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            allStarred
                ? s.t(
                    '${selectedItems.length}개 메시지 즐겨찾기를 해제했습니다.',
                    'Unstarred ${selectedItems.length} messages.',
                  )
                : s.t(
                    '${selectedItems.length}개 메시지를 즐겨찾기했습니다.',
                    'Starred ${selectedItems.length} messages.',
                  ),
          ),
        ),
      );
  }

  Future<void> _batchCreateTaskFromSelected(
    AppStrings s,
    List<TimelineMessage> selectedItems,
  ) async {
    if (selectedItems.isEmpty) return;
    final firstMsg = selectedItems.first.primary;
    final initialTitle = _extractMessageTaskTitle(firstMsg.text, s);
    final initialDesc = selectedItems
        .map((item) => _formatTranscriptLine(item, s))
        .join('\n');
    _exitSelectionMode();
    await _openCreateTaskSheet(
      s: s,
      initialTitle: initialTitle,
      initialDescription: initialDesc,
      roomId: widget.roomId == 'history' ? null : widget.roomId,
      sourceMessageId: firstMsg.id > 0 ? firstMsg.id : null,
    );
  }

  Future<void> _openStarredMessagesSheet(
    AppStrings s,
    List<TimelineMessage> timeline, {
    required int leadingOffset,
    required int totalItems,
  }) async {
    final starredItems = timeline
        .where(_isTimelineItemStarred)
        .toList()
        .reversed
        .toList();
    final selectedId = await showModalBottomSheet<int>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _StarredMessagesSheet(
        controller: widget.controller,
        items: starredItems,
        onUnstar: _toggleStarMessageItem,
      ),
    );
    if (selectedId != null && mounted) {
      _jumpToMessageId(
        selectedId,
        timeline,
        leadingOffset: leadingOffset,
        totalItems: totalItems,
      );
    }
  }

  List<_RoomGalleryItem> _extractRoomGalleryItems(
    List<TimelineMessage> timeline,
    AppStrings s,
  ) {
    final items = <_RoomGalleryItem>[];
    final seenAttKeys = <String>{};
    final seenLinkKeys = <String>{};
    for (var i = timeline.length - 1; i >= 0; i--) {
      final entry = timeline[i];
      final m = entry.primary;
      final sender = entry.fromMe
          ? s.t('나', 'Me')
          : widget.controller.senderLabelFor(m);
      for (var aIdx = 0; aIdx < m.attachments.length; aIdx++) {
        final att = m.attachments[aIdx];
        final dedupeId = att.id.trim().isNotEmpty ? att.id.trim() : att.name;
        final attKey = '${m.id}|$dedupeId';
        if (!seenAttKeys.add(attKey)) continue;
        final kind = att.isImage
            ? _RoomGalleryKind.image
            : _RoomGalleryKind.file;
        final typeLabel = att.isImage
            ? s.t('이미지', 'Image')
            : att.isVideo
            ? s.t('동영상', 'Video')
            : att.isAudio
            ? s.t('오디오', 'Audio')
            : s.t('파일', 'File');
        final subtitle = att.sizeLabel.isNotEmpty
            ? '$typeLabel · ${att.sizeLabel}'
            : typeLabel;
        items.add(
          _RoomGalleryItem(
            keyId: 'att-${m.id}-$aIdx',
            kind: kind,
            messageId: m.id,
            sender: sender,
            sentAt: m.sentAt,
            title: att.name.trim().isNotEmpty ? att.name.trim() : typeLabel,
            subtitle: subtitle,
            attachment: att,
          ),
        );
      }

      if (m.text.trim().isNotEmpty) {
        final extractedLinks = _extractSafeGalleryLinks(m.text);
        for (var lIdx = 0; lIdx < extractedLinks.length; lIdx++) {
          final link = extractedLinks[lIdx];
          final linkKey = '${m.id}|${link.url}';
          if (!seenLinkKeys.add(linkKey)) continue;
          final uri = Uri.tryParse(link.url);
          final hostLabel =
              (uri != null && uri.host.isNotEmpty) ? uri.host : link.url;
          items.add(
            _RoomGalleryItem(
              keyId: 'link-${m.id}-$lIdx',
              kind: _RoomGalleryKind.link,
              messageId: m.id,
              sender: sender,
              sentAt: m.sentAt,
              title: link.label != null && link.label!.trim().isNotEmpty
                  ? link.label!.trim()
                  : hostLabel,
              subtitle: link.url,
              url: link.url,
            ),
          );
        }
      }
    }
    return items;
  }

  Future<void> _openRoomGallerySheet(
    AppStrings s,
    List<TimelineMessage> timeline, {
    required int leadingOffset,
    required int totalItems,
  }) async {
    final galleryItems = _extractRoomGalleryItems(timeline, s);
    final action = await showModalBottomSheet<_RoomGalleryAction>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _RoomGallerySheet(
        controller: widget.controller,
        items: galleryItems,
      ),
    );
    if (action == null || !mounted) return;
    if (action.jumpMessageId != null) {
      _jumpToMessageId(
        action.jumpMessageId!,
        timeline,
        leadingOffset: leadingOffset,
        totalItems: totalItems,
      );
      return;
    }
    if (action.attachment != null) {
      unawaited(_openAttachment(action.attachment!));
    }
  }

  void _openCodeArtifactSheet({
    required String code,
    required String language,
  }) {
    unawaited(
      showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        showDragHandle: true,
        builder: (_) => _CodeArtifactSheet(
          controller: widget.controller,
          code: code,
          language: language,
        ),
      ),
    );
  }

  void _openMarkdownReaderSheet({
    required String sender,
    required String timeLabel,
    required String text,
  }) {
    unawaited(
      showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        showDragHandle: true,
        builder: (_) => _MarkdownReaderSheet(
          controller: widget.controller,
          sender: sender,
          timeLabel: timeLabel,
          text: text,
          onOpenLink: (url, label) => _openMarkdownLink(url, label: label),
          onExpandCode: (code, language) =>
              _openCodeArtifactSheet(code: code, language: language),
        ),
      ),
    );
  }

  Future<void> _openManageSlashMacrosSheet() async {
    _mutate(() {
      _slashManualOpen = false;
      _slashStart = -1;
      _slashEnd = -1;
      _slashQuery = '';
    });
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      showDragHandle: true,
      builder: (_) => _ManageSlashMacrosSheet(
        controller: widget.controller,
        builtInMacros: _builtInSlashMacros,
        initialCustomMacros: _customSlashMacros,
        onChanged: _saveCustomSlashMacros,
      ),
    );
  }

  void _snapshotInitialUnreadWatermark(String roomId) {
    _firstUnreadMsgId = null;
    _pendingInitialUnreadCapture = false;
    if (roomId.startsWith('peer:') || roomId == 'history') return;
    final cachedMsgs = widget.controller.messagesForRoom(roomId);
    if (cachedMsgs.isEmpty) {
      // Room wasn't pre-cached in snapshot; capture earliest unread incoming
      // message when loadRoomInitial populates messages before read-ack settles.
      _pendingInitialUnreadCapture = true;
      return;
    }
    final preOpenUnread = widget.controller.unreadCountForRoom(roomId);
    if (preOpenUnread <= 0) return;
    final myId = widget.controller.mePeer?.id;
    final unreadIncoming = cachedMsgs.where((m) {
      if (m.fromId == myId || m.fromId == 'dashboard') return false;
      if (widget.controller.isMySender(m.fromId)) return false;
      if (widget.controller.isBotToBotMessage(
        m,
        classifiedRoomId: roomId,
      )) {
        return false;
      }
      if (!widget.controller.isMySender(m.toId)) return false;
      if (m.delivered) return false;
      return true;
    }).toList();
    if (unreadIncoming.isNotEmpty) {
      final firstUnreadIdx = (unreadIncoming.length - preOpenUnread).clamp(
        0,
        unreadIncoming.length - 1,
      );
      _firstUnreadMsgId = unreadIncoming[firstUnreadIdx].id;
    }
  }

  void _captureInitialUnreadIfPending(String roomId, List<ChatMessage> msgs) {
    if (!_pendingInitialUnreadCapture || msgs.isEmpty) return;
    _pendingInitialUnreadCapture = false;
    if (_firstUnreadMsgId != null) return;
    if (roomId.startsWith('peer:') || roomId == 'history') return;
    final myId = widget.controller.mePeer?.id;
    for (final m in msgs) {
      if (m.fromId == myId || m.fromId == 'dashboard') continue;
      if (widget.controller.isMySender(m.fromId)) continue;
      if (widget.controller.isBotToBotMessage(
        m,
        classifiedRoomId: roomId,
      )) {
        continue;
      }
      if (!widget.controller.isMySender(m.toId)) continue;
      if (m.delivered) continue;
      _firstUnreadMsgId = m.id;
      break;
    }
  }
}
