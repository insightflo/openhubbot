part of '../chat_room_screen.dart';

/// Job cards: HubBot work shown under the message that asked for it.
extension _ChatRoomJobCardsPart on _ChatRoomScreenState {
  /// Bot-to-bot rooms and other bots' chats never carry HubBot jobs.
  bool get _roomCanHaveJobs {
    final roomId = widget.roomId;
    return roomId == 'direct:hubbot' ||
        !(roomId.startsWith('direct:') || roomId.startsWith('peer:'));
  }

  /// Called from every build, also while another screen covers this one.
  void _watchJobs(List<TimelineMessage> timeline) {
    if (!_roomCanHaveJobs || timeline.isEmpty || !TickerMode.of(context)) {
      _jobCards.pause();
      return;
    }
    _jobCards
      ..onCardsChanged = _keepBottomForJobCards
      ..watch(
        widget.controller,
        roomId: widget.roomId,
        lastMessage: timeline.last,
      );
  }

  Widget _withJobCards(
    AppStrings s,
    List<TimelineMessage> timeline,
    int index,
    Widget child,
  ) {
    if (!_roomCanHaveJobs) return child;
    return ListenableBuilder(
      listenable: _jobCards,
      child: child,
      builder: (context, child) {
        final cards = _jobCards.cardsUnder(
          widget.roomId,
          timeline[index],
          index + 1 < timeline.length ? timeline[index + 1] : null,
        );
        if (cards.isEmpty) return child!;
        return Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            child!,
            for (final card in cards)
              Padding(
                padding: const EdgeInsets.only(top: 6, bottom: 4),
                child: JobCardTile(
                  key: ValueKey('job-card-${card.id}'),
                  card: card,
                  strings: s,
                  onTap: () => unawaited(_openJob(s, card)),
                ),
              ),
          ],
        );
      },
    );
  }

  /// A card that grows at the end must not push the newest line out of view.
  void _keepBottomForJobCards() {
    if (!mounted || !_scrollCtrl.hasClients) return;
    if (!_initialScrollDone || _landedAtUnreadDivider) return;
    final position = _scrollCtrl.position;
    if (position.maxScrollExtent - position.pixels > 64) return;
    _scrollToBottom(animate: false);
  }

  Future<void> _openJob(AppStrings s, HubBotJobCard card) {
    FocusScope.of(context).unfocus();
    return showJobProgressSheet(
      context,
      feed: _jobCards,
      card: card,
      strings: s,
      onShowReply: (messageId) {
        if (mounted) _jumpToMessageIdInRoom(messageId);
      },
    );
  }
}
