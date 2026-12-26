part of '../board_tab.dart';

/// First thing a task in `review` shows: why it is here, what was asked, what
/// the bot reported, and the one question to answer.
class _TaskReviewPanel extends StatefulWidget {
  const _TaskReviewPanel({
    required this.controller,
    required this.task,
    required this.busy,
    required this.failed,
    required this.canSendMore,
    required this.onConfirmDone,
    required this.onSendMore,
    required this.onOpenChat,
  });

  final HubController controller;
  final TaskItem task;
  final bool busy;

  /// The last answer did not reach the hub.
  final bool failed;
  final bool canSendMore;
  final VoidCallback onConfirmDone;
  final ValueChanged<String> onSendMore;

  /// Room and message of the report, when known. Null: no chat to open.
  final void Function(String? roomId, int? messageId)? onOpenChat;

  @override
  State<_TaskReviewPanel> createState() => _TaskReviewPanelState();
}

class _TaskReviewPanelState extends State<_TaskReviewPanel> {
  final _moreCtrl = TextEditingController();
  bool _askingMore = false;
  bool _showWholeReport = false;
  ChatMessage? _fullReport;
  String? _fullReportRoomId;
  int _loadGen = 0;

  @override
  void initState() {
    super.initState();
    unawaited(_loadFullReport());
  }

  @override
  void didUpdateWidget(covariant _TaskReviewPanel oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.task.latestMessageId != widget.task.latestMessageId) {
      unawaited(_loadFullReport());
    }
  }

  @override
  void dispose() {
    _moreCtrl.dispose();
    super.dispose();
  }

  TaskReviewBrief _brief() => TaskReviewBrief.fromTask(
    widget.task,
    isHuman: (id) => widget.controller.peerById(id)?.isHuman ?? false,
  );

  /// The log keeps only the start of a report, so read the message itself.
  /// On any failure the short text stays.
  Future<void> _loadFullReport() async {
    final gen = ++_loadGen;
    final messageId = widget.task.latestMessageId;
    final report = _brief().report;
    final client = widget.controller.client;
    if (messageId == null || report == null || client == null) return;
    if (!report.text.trim().endsWith('…')) return;
    final taskRoom = widget.task.roomId?.trim() ?? '';
    for (final roomId in <String>{
      if (taskRoom.isNotEmpty) taskRoom,
      if (report.by.isNotEmpty) 'direct:${report.by}',
    }) {
      try {
        final page = await client.fetchRoomMessages(
          roomId,
          limit: 1,
          beforeId: messageId + 1,
        );
        if (!mounted || gen != _loadGen) return;
        for (final message in page.messages) {
          if (message.id == messageId &&
              isFullTextOfTaskReport(message, report)) {
            setState(() {
              _fullReport = message;
              _fullReportRoomId = roomId;
            });
            return;
          }
        }
      } catch (_) {
        // Try the next room, then keep the short text.
      }
    }
  }

  String _why(AppStrings s, TaskReviewBrief brief) {
    if (!brief.movedBySchedule) {
      return s.t(
        '완료로 볼지 확인을 기다리는 업무예요.',
        'This task waits for you to confirm that it is done.',
      );
    }
    if (brief.reportIsOlderThanMove) {
      return s.t(
        '연결된 일정이 모두 끝나 자동으로 넘어왔어요. 그 뒤로 새 보고가 없어서 아직 진행 중일 수 있어요.',
        'Its schedules ended, so it moved here by itself. No report has come since, so work may still be going on.',
      );
    }
    return s.t(
      '연결된 일정이 모두 끝나 자동으로 넘어왔어요.',
      'Its schedules ended, so it moved here by itself.',
    );
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final muted = cs.onSurface.withValues(alpha: isDark ? 0.76 : 0.72);
    final amber = AppColors.amberTextFor(Theme.of(context).brightness);
    final task = widget.task;
    final brief = _brief();
    final report = brief.report;
    final full = report != null && _fullReport?.id == task.latestMessageId
        ? _fullReport
        : null;
    final reportText = (full?.text ?? report?.text ?? '').trim();
    final reportAt = DateTime.tryParse(report?.at ?? '');
    final who = task.assignees
        .map((id) => '@${widget.controller.peerLabelById(id)}')
        .join(', ');

    Widget label(String text) => Padding(
      padding: const EdgeInsets.only(top: 14, bottom: 4),
      child: Text(
        text,
        style: TextStyle(
          fontSize: 12.5,
          fontWeight: FontWeight.w700,
          color: muted,
        ),
      ),
    );

    return Column(
      key: const Key('task-review-panel'),
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          task.title,
          key: const Key('task-review-title'),
          style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
        ),
        if (who.isNotEmpty) ...[
          const SizedBox(height: 2),
          Text(who, style: TextStyle(fontSize: 12.5, color: muted)),
        ],
        const SizedBox(height: 8),
        Text(
          _why(s, brief),
          key: const Key('task-review-why'),
          style: TextStyle(
            fontSize: 13,
            height: 1.4,
            fontWeight: FontWeight.w600,
            color: brief.reportIsOlderThanMove ? amber : cs.onSurface,
          ),
        ),
        if (task.description.trim().isNotEmpty) ...[
          label(s.t('맡긴 일', 'What was asked')),
          Text(
            task.description.trim(),
            key: const Key('task-review-request'),
            maxLines: 4,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 13.5, height: 1.45),
          ),
        ],
        label(
          report == null
              ? s.t('봇의 마지막 보고', 'Last report')
              : [
                  s.t('봇의 마지막 보고', 'Last report'),
                  if (report.by.isNotEmpty)
                    widget.controller.peerLabelById(report.by),
                  if (reportAt != null)
                    formatTaskRelativeAge(reportAt, isEnglish: s.isEnglish),
                ].join(' · '),
        ),
        if (report == null)
          Text(
            s.t(
              '아직 남긴 보고가 없어요. 대화를 열어 확인해 주세요.',
              'No report yet. Open the chat to check.',
            ),
            key: const Key('task-review-no-report'),
            style: TextStyle(fontSize: 13.5, height: 1.45, color: muted),
          )
        else
          _reportBox(s, reportText, isDark: isDark, cs: cs),
        if (brief.evidence.isNotEmpty) ...[
          label(s.t('근거', 'Evidence')),
          Text(
            brief.evidence,
            key: const Key('task-review-evidence'),
            maxLines: 4,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 13.5, height: 1.45),
          ),
        ],
        const SizedBox(height: 16),
        Text(
          s.t('맡긴 일이 끝났나요?', 'Is this done?'),
          key: const Key('task-review-question'),
          style: const TextStyle(fontSize: 14.5, fontWeight: FontWeight.w700),
        ),
        const SizedBox(height: 8),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            FilledButton.icon(
              key: const Key('task-review-done-btn'),
              style: FilledButton.styleFrom(
                minimumSize: const Size(48, 48),
                visualDensity: VisualDensity.standard,
              ),
              onPressed: widget.busy ? null : widget.onConfirmDone,
              icon: const Icon(Icons.check_rounded, size: 18),
              label: Text(s.t('네, 완료로 확인', 'Yes, mark done')),
            ),
            OutlinedButton.icon(
              key: const Key('task-review-more-btn'),
              style: OutlinedButton.styleFrom(
                minimumSize: const Size(48, 48),
                visualDensity: VisualDensity.standard,
              ),
              onPressed: widget.busy || !widget.canSendMore
                  ? null
                  : () => setState(() => _askingMore = !_askingMore),
              icon: const Icon(Icons.reply_rounded, size: 18),
              label: Text(s.t('아직이요, 더 시키기', 'Not yet, ask for more')),
            ),
            TextButton.icon(
              key: const Key('task-review-chat-btn'),
              style: TextButton.styleFrom(
                minimumSize: const Size(48, 48),
                visualDensity: VisualDensity.standard,
                foregroundColor: isDark
                    ? AppColors.teal
                    : AppColors.chatUnreadLight,
              ),
              onPressed: widget.onOpenChat == null
                  ? null
                  : () => widget.onOpenChat!(
                      full == null ? null : _fullReportRoomId,
                      task.latestMessageId,
                    ),
              icon: const Icon(Icons.forum_outlined, size: 18),
              label: Text(s.t('대화에서 보기', 'Open the chat')),
            ),
          ],
        ),
        if (widget.failed) ...[
          const SizedBox(height: 6),
          Semantics(
            liveRegion: true,
            child: Text(
              s.t(
                '반영하지 못했어요. 잠시 뒤 다시 눌러 주세요.',
                'That did not go through. Please try again.',
              ),
              key: const Key('task-review-failed'),
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
                color: isDark ? AppColors.rose : AppColors.roseLightText,
              ),
            ),
          ),
        ],
        if (!widget.canSendMore) ...[
          const SizedBox(height: 6),
          Text(
            s.t(
              '담당 봇이 없거나 쉬는 중이라 지금은 더 시킬 수 없어요.',
              'No active bot is assigned, so you cannot ask for more now.',
            ),
            key: const Key('task-review-more-disabled-hint'),
            style: TextStyle(fontSize: 12, color: muted),
          ),
        ],
        if (_askingMore) ...[
          const SizedBox(height: 10),
          Row(
            crossAxisAlignment: CrossAxisAlignment.end,
            children: [
              Expanded(
                child: TextField(
                  key: const Key('task-review-more-field'),
                  controller: _moreCtrl,
                  autofocus: true,
                  enabled: !widget.busy && widget.canSendMore,
                  minLines: 1,
                  maxLines: 4,
                  decoration: InputDecoration(
                    hintText: s.t(
                      '무엇을 더 해야 하는지 적어 주세요',
                      'What is still missing?',
                    ),
                    isDense: true,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              FilledButton.tonalIcon(
                key: const Key('task-review-more-send-btn'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  visualDensity: VisualDensity.standard,
                ),
                onPressed: widget.busy || !widget.canSendMore
                    ? null
                    : () {
                        final text = _moreCtrl.text.trim();
                        if (text.isNotEmpty) widget.onSendMore(text);
                      },
                icon: const Icon(Icons.send_rounded, size: 17),
                label: Text(s.t('전송', 'Send')),
              ),
            ],
          ),
        ],
      ],
    );
  }

  Widget _reportBox(
    AppStrings s,
    String text, {
    required bool isDark,
    required ColorScheme cs,
  }) {
    final isLong = text.length > 320 || '\n'.allMatches(text).length > 8;
    final folded = isLong && !_showWholeReport;
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final body = RichMessageBody(
      text: text,
      baseStyle: TextStyle(fontSize: 13.5, height: 1.45, color: cs.onSurface),
      isDark: isDark,
      isMine: false,
    );
    return Container(
      key: const Key('task-review-report'),
      padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
      decoration: BoxDecoration(
        color: isDark ? AppColors.darkCard : AppColors.lightCard,
        borderRadius: BorderRadius.circular(AppRadius.md),
        border: Border.all(
          color: isDark ? AppColors.darkBorder : AppColors.lightBorder,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          if (folded)
            ClipRect(
              child: ConstrainedBox(
                constraints: const BoxConstraints(maxHeight: 180),
                child: SingleChildScrollView(
                  physics: const NeverScrollableScrollPhysics(),
                  child: body,
                ),
              ),
            )
          else
            body,
          if (isLong)
            TextButton(
              key: const Key('task-review-report-toggle'),
              style: TextButton.styleFrom(
                minimumSize: const Size(48, 48),
                padding: EdgeInsets.zero,
                foregroundColor: accent,
              ),
              onPressed: () =>
                  setState(() => _showWholeReport = !_showWholeReport),
              child: Text(
                folded
                    ? s.t('보고 전체 보기', 'Show the whole report')
                    : s.t('접기', 'Show less'),
              ),
            ),
        ],
      ),
    );
  }
}
