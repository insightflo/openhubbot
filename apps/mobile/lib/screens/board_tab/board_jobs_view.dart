import 'dart:async';

import 'package:flutter/material.dart';

import '../../l10n/app_strings.dart';
import '../../models/hub_models.dart';
import '../../state/hub_controller.dart';
import '../../state/job_cards_feed.dart';
import '../../theme/app_theme.dart';
import '../../widgets/job_card.dart';
import '../chat_room_screen.dart';
import '../job_progress_sheet.dart';

/// Every HubBot job from all rooms on one screen, running ones first.
class BoardJobsView extends StatefulWidget {
  const BoardJobsView({super.key, required this.controller});

  final HubController controller;

  @override
  State<BoardJobsView> createState() => _BoardJobsViewState();
}

class _BoardJobsViewState extends State<BoardJobsView> {
  final _feed = JobCardsFeed();

  @override
  void dispose() {
    _feed.dispose();
    super.dispose();
  }

  Future<void> _open(AppStrings s, HubBotJobCard card) => showJobProgressSheet(
    context,
    feed: _feed,
    card: card,
    strings: s,
    onShowReply: (messageId) {
      if (!mounted) return;
      Navigator.of(context).push(
        MaterialPageRoute<void>(
          builder: (_) => ChatRoomScreen(
            controller: widget.controller,
            roomId: card.roomId,
            initialHighlightMessageId: messageId,
          ),
        ),
      );
    },
  );

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    // Hidden behind another tab, or covered by another screen.
    if (Visibility.of(context) && TickerMode.of(context)) {
      _feed.watch(widget.controller);
    } else {
      _feed.pause();
    }
    return ListenableBuilder(
      listenable: _feed,
      builder: (context, _) {
        final active = <HubBotJobCard>[];
        final finished = <HubBotJobCard>[];
        for (final card in _feed.cards) {
          (card.isActive ? active : finished).add(card);
        }
        return RefreshIndicator(
          onRefresh: _feed.refresh,
          child: ListView(
            key: const ValueKey('board-jobs-list'),
            physics: const AlwaysScrollableScrollPhysics(),
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 96),
            children: [
              if (_feed.cards.isEmpty) _buildEmpty(s),
              if (active.isNotEmpty) ...[
                _buildHeading(s.t('지금 하는 일', 'Running now')),
                for (final card in active) _buildTile(s, card),
              ],
              if (finished.isNotEmpty) ...[
                _buildHeading(s.t('끝난 일', 'Finished')),
                for (final card in finished) _buildTile(s, card),
              ],
            ],
          ),
        );
      },
    );
  }

  Widget _buildTile(AppStrings s, HubBotJobCard card) => Padding(
    padding: const EdgeInsets.only(bottom: 8),
    child: JobCardTile(
      key: ValueKey('board-job-${card.id}'),
      card: card,
      strings: s,
      onTap: () => unawaited(_open(s, card)),
    ),
  );

  Widget _buildHeading(String text) => Padding(
    padding: const EdgeInsets.only(top: 10, bottom: 8),
    child: Semantics(
      header: true,
      child: Text(
        text,
        style: TextStyle(
          fontSize: 13,
          fontWeight: FontWeight.w700,
          color: JobColors.of(context).muted,
        ),
      ),
    ),
  );

  Widget _buildEmpty(AppStrings s) {
    if (!_feed.isLoaded && !_feed.hasFailed) {
      return const Padding(
        padding: EdgeInsets.only(top: 72),
        child: Center(child: CircularProgressIndicator()),
      );
    }
    final String message;
    if (_feed.hasFailed) {
      message = s.t('작업 목록을 불러오지 못했어요.', 'Could not load the jobs.');
    } else if (_feed.isUnsupported) {
      message = s.t(
        '허브를 업데이트하면 허브봇이 하는 일을 여기서 볼 수 있어요.',
        'Update the hub to see what HubBot is working on here.',
      );
    } else {
      message = s.t(
        '허브봇에게 시간이 걸리는 일을 부탁하면 진행 상황이 여기에 보여요.',
        'Ask HubBot for longer work and its progress shows here.',
      );
    }
    return Padding(
      padding: const EdgeInsets.fromLTRB(AppSpacing.lg, 72, AppSpacing.lg, 0),
      child: Column(
        children: [
          Text(
            message,
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: 14,
              height: 1.5,
              color: JobColors.of(context).muted,
            ),
          ),
          if (_feed.hasFailed)
            TextButton(
              key: const ValueKey('board-jobs-retry-btn'),
              onPressed: () => unawaited(_feed.refresh()),
              child: Text(s.t('다시 시도', 'Try again')),
            ),
        ],
      ),
    );
  }
}
