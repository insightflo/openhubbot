part of '../board_tab.dart';

class _TaskDetailSheet extends StatefulWidget {
  const _TaskDetailSheet({required this.controller, required this.initialTask});

  final HubController controller;
  final TaskItem initialTask;

  @override
  State<_TaskDetailSheet> createState() => _TaskDetailSheetState();
}

class _TaskDetailSheetState extends State<_TaskDetailSheet> {
  late final TextEditingController _titleCtrl;
  late final TextEditingController _descCtrl;
  final _followupCtrl = TextEditingController();
  final _newSubtaskCtrl = TextEditingController();
  final _newSubtaskFocus = FocusNode();
  late String _status;
  late String _priority;
  late Set<String> _assignees;
  bool _saving = false;
  bool _savingSchedule = false;
  bool _sendingFollowup = false;
  bool _updatingChecklist = false;
  bool _confirmingReview = false;
  bool _reviewAnswerFailed = false;

  /// A task in review opens on what to check; the form unfolds on demand.
  bool _editingReviewTask = false;
  String? _errorText;

  @override
  void initState() {
    super.initState();
    final t = widget.initialTask;
    _titleCtrl = TextEditingController(text: t.title);
    _descCtrl = TextEditingController(text: t.description);
    _descCtrl.addListener(_onDescriptionChanged);
    _status = normalizeTaskStatus(t.status);
    _priority = normalizeTaskPriority(t.priority);
    _assignees = Set<String>.from(t.assignees);
  }

  void _onDescriptionChanged() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    _descCtrl.removeListener(_onDescriptionChanged);
    _titleCtrl.dispose();
    _descCtrl.dispose();
    _followupCtrl.dispose();
    _newSubtaskCtrl.dispose();
    _newSubtaskFocus.dispose();
    super.dispose();
  }

  Future<void> _toggleChecklistItem(TaskItem liveTask, int itemIndex) async {
    if (_updatingChecklist) return;
    final previous = _descCtrl.text;
    final updated = toggleTaskChecklistItem(previous, itemIndex);
    if (updated == previous) return;
    setState(() {
      _updatingChecklist = true;
      _errorText = null;
      _descCtrl.text = updated;
    });
    try {
      await widget.controller.updateTask(liveTask.id, description: updated);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _descCtrl.text = previous;
        _errorText = '$e';
      });
    } finally {
      if (mounted) setState(() => _updatingChecklist = false);
    }
  }

  Future<void> _addSubtask(TaskItem liveTask) async {
    final itemText = _newSubtaskCtrl.text.trim();
    if (itemText.isEmpty || _updatingChecklist) return;
    final previous = _descCtrl.text;
    final updated = appendTaskChecklistItem(previous, itemText);
    if (updated == previous) return;
    setState(() {
      _updatingChecklist = true;
      _errorText = null;
      _descCtrl.text = updated;
      _newSubtaskCtrl.clear();
    });
    try {
      await widget.controller.updateTask(liveTask.id, description: updated);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _descCtrl.text = previous;
        _newSubtaskCtrl.text = itemText;
        _errorText = '$e';
      });
    } finally {
      if (mounted) setState(() => _updatingChecklist = false);
    }
  }

  TaskItem _resolveLiveTask() {
    for (final t in widget.controller.tasks) {
      if (t.id == widget.initialTask.id) return t;
    }
    return widget.initialTask;
  }

  Future<void> _saveChanges(TaskItem liveTask, AppStrings s) async {
    final title = _titleCtrl.text.trim();
    if (title.isEmpty || _saving) return;
    setState(() {
      _saving = true;
      _errorText = null;
    });
    try {
      await widget.controller.updateTask(
        liveTask.id,
        title: title,
        description: _descCtrl.text.trim(),
        status: _status,
        priority: _priority,
        assignees: _assignees.toList(),
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(s.t('업무 변경사항을 저장했습니다.', 'Task changes saved.')),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      setState(() => _errorText = '$e');
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Future<void> _sendFollowup(TaskItem liveTask, AppStrings s) async {
    final text = _followupCtrl.text.trim();
    if (text.isEmpty || _sendingFollowup) return;
    setState(() {
      _sendingFollowup = true;
      _errorText = null;
    });
    try {
      await widget.controller.followupTask(liveTask.id, text);
      if (!mounted) return;
      _followupCtrl.clear();
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(s.t('추가 지시를 전송했습니다.', 'Follow-up sent.')),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      setState(() => _errorText = '$e');
    } finally {
      if (mounted) setState(() => _sendingFollowup = false);
    }
  }

  /// Runs one answer from the review panel, then closes the sheet.
  Future<void> _answerReview(
    Future<void> Function() send,
    String confirmation,
  ) async {
    if (_confirmingReview) return;
    setState(() {
      _confirmingReview = true;
      _reviewAnswerFailed = false;
    });
    try {
      await send();
      if (!mounted) return;
      final messenger = ScaffoldMessenger.of(context);
      Navigator.of(context).pop();
      messenger
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(confirmation),
          ),
        );
    } catch (_) {
      if (!mounted) return;
      setState(() {
        _confirmingReview = false;
        _reviewAnswerFailed = true;
      });
    }
  }

  void _openReviewChat(TaskItem liveTask, String? reportRoomId, int? reportId) {
    final taskRoomId = liveTask.roomId?.trim() ?? '';
    final roomId =
        reportRoomId ??
        (taskRoomId.isNotEmpty
            ? taskRoomId
            : liveTask.assignees.isNotEmpty
            ? 'direct:${liveTask.assignees.first}'
            : '');
    if (roomId.isEmpty) return;
    final holdsReport = reportRoomId != null || roomId.startsWith('task:');
    if (reportId != null && holdsReport) {
      widget.controller.setPendingJumpMessage(roomId, reportId);
    }
    Navigator.of(context).pop(roomId);
  }

  Future<void> _scheduleTask(TaskItem liveTask, AppStrings s) async {
    final assignable = assignableScheduleBots(widget.controller);
    final assignableIds = assignable.map((bot) => bot.id).toSet();
    final intersectingIds = liveTask.assignees
        .where(assignableIds.contains)
        .toList(growable: false);
    if (intersectingIds.isEmpty) {
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            content: Text(
              s.t(
                '일정을 예약할 수 있는 담당 봇이 없습니다.',
                'No assigned bot can be scheduled.',
              ),
            ),
          ),
        );
      return;
    }
    final scheduleBots = assignable
        .where((bot) => intersectingIds.contains(bot.id))
        .toList(growable: false);
    final dueAt = DateTime.tryParse(liveTask.dueAt ?? '')?.toLocal();
    final saved = await showBotScheduleCreateSheet(
      context,
      controller: widget.controller,
      bots: scheduleBots,
      initialTaskId: liveTask.id,
      initialTitle: liveTask.title,
      initialTheme: s.t('업무 #${liveTask.id}', 'Task #${liveTask.id}'),
      initialWhy: liveTask.description.trim().isNotEmpty
          ? liveTask.description.trim()
          : s.t(
              '업무 #${liveTask.id} 처리 시간을 확보합니다.',
              'Reserve focus time for task #${liveTask.id}.',
            ),
      initialBotId: intersectingIds.first,
      initialDate: dueAt ?? DateTime.now().add(const Duration(hours: 1)),
      roomId: liveTask.roomId,
    );
    if (!mounted || saved == null) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          content: Text(
            s.t(
              '업무 #${liveTask.id} 일정을 예약했습니다.',
              'Scheduled task #${liveTask.id}.',
            ),
          ),
        ),
      );
  }

  String _pad2(int value) => value.toString().padLeft(2, '0');

  /// Parses the task's own due timestamp (local time) when present.
  DateTime? _dueAtLocal(TaskItem task) {
    final raw = task.dueAt?.trim() ?? '';
    if (raw.isEmpty) return null;
    return DateTime.tryParse(raw)?.toLocal();
  }

  /// Formats a schedule slot as `MM/dd HH:mm` (local time) for the unified
  /// schedule section; `null` when no time is set.
  String? _formatScheduleSlot(DateTime? value) {
    if (value == null) return null;
    return '${_pad2(value.month)}/${_pad2(value.day)} '
        '${_pad2(value.hour)}:${_pad2(value.minute)}';
  }

  /// Bot that should own a freshly created task schedule: an assigned
  /// schedulable bot first, then the default hub bot, then any schedulable
  /// bot. Returns `null` only when nothing can own a schedule.
  String? _preferredScheduleBotId(TaskItem liveTask) {
    final assignable = assignableScheduleBots(widget.controller);
    final assignableIds = assignable.map((bot) => bot.id).toSet();
    for (final id in liveTask.assignees) {
      if (assignableIds.contains(id)) return id;
    }
    final hubBot = widget.controller.virtualHubBotPeer();
    if (hubBot != null) return hubBot.id;
    if (assignable.isEmpty) return null;
    return assignable.first.id;
  }

  /// Unified inline date+time picker for the task's schedule slot: one tap
  /// opens the date picker, then the time picker, and the combined value is
  /// written through the Task = Schedule SSOT (update the linked bot
  /// schedule, or create one linked to this task when none exists).
  Future<void> _pickScheduleDateTime(TaskItem liveTask, AppStrings s) async {
    if (_savingSchedule) return;
    final schedule = _editableBotScheduleForTask(
      widget.controller.botSchedules,
      liveTask.id,
    );
    final now = DateTime.now();
    final firstDate = DateTime(now.year - 1, now.month, now.day);
    final lastDate = DateTime(now.year + 2);
    var base =
        schedule?.scheduledAtLocal ??
        _dueAtLocal(liveTask) ??
        DateTime(now.year, now.month, now.day, now.hour, now.minute).add(
              const Duration(hours: 1),
            );
    if (base.isBefore(firstDate)) {
      base = firstDate;
    } else if (base.isAfter(lastDate)) {
      base = lastDate;
    }
    final date = await showDatePicker(
      context: context,
      helpText: s.t('일정 날짜 선택', 'Select date'),
      initialDate: base,
      firstDate: firstDate,
      lastDate: lastDate,
    );
    if (date == null || !mounted) return;
    final time = await showTimePicker(
      context: context,
      helpText: s.t('일정 시간 선택', 'Select time'),
      initialTime: TimeOfDay(hour: base.hour, minute: base.minute),
    );
    if (time == null || !mounted) return;
    final start = DateTime(
      date.year,
      date.month,
      date.day,
      time.hour,
      time.minute,
    );
    await _applyScheduleDateTime(liveTask, start, schedule, s);
  }

  Future<void> _applyScheduleDateTime(
    TaskItem liveTask,
    DateTime start,
    BotScheduleItem? schedule,
    AppStrings s,
  ) async {
    if (_savingSchedule) return;
    setState(() {
      _savingSchedule = true;
      _errorText = null;
    });
    try {
      final scheduledIso = start.toUtc().toIso8601String();
      if (schedule != null) {
        await widget.controller.updateBotSchedule(
          schedule.id,
          scheduledAt: scheduledIso,
        );
      } else {
        final botId = _preferredScheduleBotId(liveTask);
        if (botId == null) {
          if (!mounted) return;
          ScaffoldMessenger.of(context)
            ..hideCurrentSnackBar()
            ..showSnackBar(
              SnackBar(
                content: Text(
                  s.t(
                    '일정을 예약할 수 있는 담당 봇이 없습니다.',
                    'No assigned bot can be scheduled.',
                  ),
                ),
              ),
            );
          return;
        }
        await widget.controller.createBotSchedule(
          botId: botId,
          theme: s.t('업무 #${liveTask.id}', 'Task #${liveTask.id}'),
          title: liveTask.title,
          why: liveTask.description.trim().isNotEmpty
              ? liveTask.description.trim()
              : s.t(
                  '업무 #${liveTask.id} 처리 시간을 확보합니다.',
                  'Reserve focus time for task #${liveTask.id}.',
                ),
          scheduledAt: scheduledIso,
          durationMin: 60,
          taskId: liveTask.id,
          roomId: liveTask.roomId,
        );
      }
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              s.t(
                '업무 #${liveTask.id} 일정 시간을 저장했습니다.',
                'Saved schedule time for task #${liveTask.id}.',
              ),
            ),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      setState(() => _errorText = '$e');
    } finally {
      if (mounted) setState(() => _savingSchedule = false);
    }
  }

  /// Removes the bot schedule linked to this task so its schedule slot
  /// clears back to the task's own due time (or `미지정`).
  Future<void> _clearLinkedSchedule(
    BotScheduleItem schedule,
    AppStrings s,
  ) async {
    if (_savingSchedule) return;
    setState(() {
      _savingSchedule = true;
      _errorText = null;
    });
    try {
      await widget.controller.deleteBotSchedule(schedule.id);
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              s.t('연결된 일정을 삭제했습니다.', 'Linked schedule removed.'),
            ),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      setState(() => _errorText = '$e');
    } finally {
      if (mounted) setState(() => _savingSchedule = false);
    }
  }

  /// Unified `일정 · 시간` section: shows the task's schedule slot (linked
  /// bot schedule first, then the task's own due time) and offers a 1-tap
  /// inline date+time picker plus a clear trigger for the linked schedule.
  Widget _buildScheduleSection(
    AppStrings s,
    TaskItem liveTask, {
    required bool isDark,
    required Color accentFg,
    required Color mutedColor,
  }) {
    final schedules = widget.controller.botSchedules;
    final next = _nextBotScheduleForTask(schedules, liveTask.id);
    final linked = _editableBotScheduleForTask(schedules, liveTask.id);
    final slot = next?.scheduledAtLocal ?? _dueAtLocal(liveTask);
    final slotLabel = _formatScheduleSlot(slot) ?? s.t('미지정', 'Not set');

    return Container(
      key: const Key('task-detail-schedule-section'),
      padding: const EdgeInsets.fromLTRB(10, 2, 4, 2),
      decoration: BoxDecoration(
        color: isDark
            ? AppColors.darkCard
            : AppColors.lightBg.withValues(alpha: 0.7),
        borderRadius: BorderRadius.circular(AppRadius.md),
        border: Border.all(
          color: isDark ? AppColors.darkBorderSubtle : AppColors.lightBorder,
        ),
      ),
      child: InkWell(
        key: const Key('task-detail-schedule-edit-btn'),
        borderRadius: BorderRadius.circular(AppRadius.sm),
        onTap: _savingSchedule
            ? null
            : () => unawaited(_pickScheduleDateTime(liveTask, s)),
        child: Padding(
          padding: const EdgeInsets.fromLTRB(2, 8, 4, 8),
          child: Row(
            children: [
              Icon(Icons.event_available_outlined, size: 17, color: accentFg),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  s.t('일정 · 시간', 'Schedule & Time'),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              const SizedBox(width: 6),
              Text(
                slotLabel,
                key: const Key('task-detail-schedule-value'),
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w800,
                  fontFeatures: const [FontFeature.tabularFigures()],
                  color: slot != null ? accentFg : mutedColor,
                ),
              ),
              const SizedBox(width: 5),
              Icon(
                _savingSchedule
                    ? Icons.hourglass_top_rounded
                    : Icons.edit_calendar_rounded,
                size: 15,
                color: accentFg,
              ),
              if (linked != null) ...[
                const SizedBox(width: 2),
                IconButton(
                  key: const Key('task-detail-schedule-clear-btn'),
                  style: IconButton.styleFrom(
                    minimumSize: const Size(40, 40),
                    visualDensity: VisualDensity.compact,
                    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  ),
                  tooltip: s.t('연결된 일정 삭제', 'Remove linked schedule'),
                  icon: Icon(
                    Icons.event_busy_outlined,
                    size: 16,
                    color: isDark ? AppColors.rose : AppColors.roseLightText,
                  ),
                  onPressed: _savingSchedule
                      ? null
                      : () => unawaited(_clearLinkedSchedule(linked, s)),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }

  /// Vertical progress timeline: a 1.5px left rail with 14px hollow ring
  /// nodes (brand teal for the latest entry, muted slate for the rest) and a
  /// right column with timestamp/actor/kind header, hairline divider, and
  /// body text. Renders in both themes without overflow at 360x640@1.3x.
  Widget _buildVerticalTimeline(
    TaskItem liveTask, {
    required bool isDark,
    required ColorScheme cs,
    required Color accentFg,
    required Color mutedColor,
  }) {
    final updates = liveTask.updates;
    final railColor = cs.outline.withValues(alpha: isDark ? 0.32 : 0.4);
    final hairline = cs.outline.withValues(alpha: isDark ? 0.3 : 0.38);

    return Container(
      key: const Key('task-detail-vertical-timeline'),
      padding: const EdgeInsets.only(left: 2, top: 2, bottom: 2),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          for (var i = 0; i < updates.length; i++)
            _buildTimelineEntry(
              updates[i],
              index: i,
              isLatest: i == updates.length - 1,
              railColor: railColor,
              hairline: hairline,
              accentFg: accentFg,
              mutedColor: mutedColor,
            ),
        ],
      ),
    );
  }

  Widget _buildTimelineEntry(
    TaskUpdateEntry entry, {
    required int index,
    required bool isLatest,
    required Color railColor,
    required Color hairline,
    required Color accentFg,
    required Color mutedColor,
  }) {
    final nodeColor = isLatest ? accentFg : mutedColor;
    final s = AppStrings.of(context, widget.controller);
    final who = entry.by == kScheduleSyncActor
        ? s.t('일정 연동', 'Schedule sync')
        : entry.by.isNotEmpty
        ? widget.controller.peerLabelById(entry.by)
        : 'System';
    final kind = switch (entry.kind) {
      'reply' => s.t('보고', 'Report'),
      'followup' => s.t('추가 지시', 'Follow-up'),
      'status' => s.t('상태', 'Status'),
      'note' => s.t('메모', 'Note'),
      _ => entry.kind,
    };
    final timestamp = _formatScheduleSlot(
      DateTime.tryParse(entry.at)?.toLocal(),
    );

    return IntrinsicHeight(
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SizedBox(
            width: 14,
            child: Column(
              children: [
                Container(
                  key: ValueKey('task-detail-timeline-node-$index'),
                  width: 14,
                  height: 14,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: isLatest ? accentFg.withValues(alpha: 0.14) : null,
                    border: Border.all(
                      color: nodeColor,
                      width: isLatest ? 1.8 : 1.5,
                    ),
                  ),
                ),
                if (isLatest)
                  const SizedBox(height: 2)
                else
                  Expanded(
                    child: Center(
                      child: Container(
                        key: ValueKey('task-detail-timeline-rail-$index'),
                        width: 1.5,
                        color: railColor,
                      ),
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Padding(
              padding: const EdgeInsets.only(top: 1, bottom: 12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Wrap(
                    spacing: 6,
                    runSpacing: 2,
                    crossAxisAlignment: WrapCrossAlignment.center,
                    children: [
                      if (timestamp != null)
                        Text(
                          timestamp,
                          style: TextStyle(
                            fontSize: 11,
                            fontWeight: FontWeight.w600,
                            fontFeatures: const [
                              FontFeature.tabularFigures(),
                            ],
                            color: mutedColor,
                          ),
                        ),
                      Text(
                        who,
                        style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      Text(
                        kind,
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                          color: accentFg,
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Container(height: 0.7, color: hairline),
                  const SizedBox(height: 5),
                  Text(
                    entry.text,
                    style: const TextStyle(fontSize: 12.8),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final mutedColor = cs.onSurface.withValues(alpha: isDark ? 0.76 : 0.72);
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;

    return AnimatedBuilder(
      animation: widget.controller,
      builder: (context, _) {
        final liveTask = _resolveLiveTask();
        final bots = _assignableBotsWithHubBot(widget.controller);
        final savedAssignees = liveTask.assignees;
        final activeSavedAssignees = savedAssignees.where((id) {
          final p = widget.controller.peerById(id);
          return p == null || !p.muted;
        }).toList();
        final canFollowup =
            savedAssignees.isNotEmpty && activeSavedAssignees.isNotEmpty;
        final sourceRoomId = liveTask.roomId?.trim() ?? '';
        // Keep the panel until the sheet closes, also once the answer landed.
        final isReview =
            _confirmingReview ||
            normalizeTaskStatus(liveTask.status) == 'review';
        final showForm = !isReview || _editingReviewTask;

        return DraggableScrollableSheet(
          expand: false,
          initialChildSize: 0.85,
          minChildSize: 0.5,
          maxChildSize: 0.95,
          builder: (context, scrollController) => AppSheetSafeArea(
            child: ListView(
              key: ValueKey('task-detail-sheet-${liveTask.id}'),
              controller: scrollController,
              padding: const EdgeInsets.fromLTRB(20, 14, 20, 24),
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        s.t(
                          '업무 상세 · #${liveTask.id}',
                          'Task Detail · #${liveTask.id}',
                        ),
                        style: const TextStyle(
                          fontSize: 17,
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
                if (_errorText != null) ...[
                  const SizedBox(height: 6),
                  Semantics(
                    liveRegion: true,
                    child: Text(
                      _errorText!,
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w600,
                        color: isDark
                            ? AppColors.rose
                            : AppColors.roseLightText,
                      ),
                    ),
                  ),
                ],
                if (isReview) ...[
                  const SizedBox(height: 6),
                  _TaskReviewPanel(
                    controller: widget.controller,
                    task: liveTask,
                    busy: _confirmingReview,
                    failed: _reviewAnswerFailed,
                    canSendMore: canFollowup,
                    onConfirmDone: () => unawaited(
                      _answerReview(
                        () => widget.controller.updateTaskStatus(
                          liveTask.id,
                          'done',
                        ),
                        s.t(
                          '완료로 확인했습니다 · 업무 #${liveTask.id}',
                          'Marked done · Task #${liveTask.id}',
                        ),
                      ),
                    ),
                    onSendMore: (text) => unawaited(
                      _answerReview(
                        () => widget.controller.followupTask(liveTask.id, text),
                        s.t('추가 지시를 전송했습니다.', 'Follow-up sent.'),
                      ),
                    ),
                    onOpenChat: sourceRoomId.isEmpty && savedAssignees.isEmpty
                        ? null
                        : (roomId, messageId) =>
                              _openReviewChat(liveTask, roomId, messageId),
                  ),
                  const SizedBox(height: 14),
                  const Divider(height: 1),
                  if (!_editingReviewTask)
                    Align(
                      alignment: Alignment.centerLeft,
                      child: TextButton.icon(
                        key: const Key('task-review-edit-btn'),
                        style: TextButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                          foregroundColor: mutedColor,
                        ),
                        onPressed: () =>
                            setState(() => _editingReviewTask = true),
                        icon: const Icon(Icons.edit_outlined, size: 17),
                        label: Text(s.t('업무 내용 고치기', 'Edit this task')),
                      ),
                    ),
                ],
                if (showForm) ...[
                  const SizedBox(height: 10),
                  TextField(
                    key: const Key('task-detail-title-field'),
                    controller: _titleCtrl,
                    decoration: InputDecoration(labelText: s.t('업무 제목', 'Title')),
                  ),
                  const SizedBox(height: 10),
                  TextField(
                    key: const Key('task-detail-desc-field'),
                    controller: _descCtrl,
                    maxLines: 3,
                    decoration: InputDecoration(
                      labelText: s.t('상세 설명', 'Description'),
                    ),
                  ),
                  const SizedBox(height: 12),
                  Text(
                    s.t('상태', 'Status'),
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    children: [
                      for (final item in [
                        ('queued', s.t('⏳ 대기', '⏳ Queued')),
                        ('in_progress', s.t('⚡ 진행중', '⚡ In Progress')),
                        ('review', s.t('👀 확인필요', '👀 Review')),
                        ('done', s.t('✅ 완료', '✅ Done')),
                      ])
                        ChoiceChip(
                          key: ValueKey('task-detail-status-${item.$1}'),
                          showCheckmark: false,
                          shape: const StadiumBorder(),
                          label: Text(item.$2),
                          selected: _status == item.$1,
                          onSelected: (_) => setState(() => _status = item.$1),
                        ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  Text(
                    s.t('우선순위', 'Priority'),
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Wrap(
                    spacing: 8,
                    runSpacing: 6,
                    children: [
                      for (final pr in [
                        ('low', s.t('낮음', 'Low')),
                        ('normal', s.t('보통', 'Normal')),
                        ('high', s.t('🔥 높음', '🔥 High')),
                      ])
                        ChoiceChip(
                          key: ValueKey('task-detail-priority-${pr.$1}'),
                          showCheckmark: false,
                          shape: const StadiumBorder(),
                          label: Text(pr.$2),
                          selected: _priority == pr.$1,
                          onSelected: (_) => setState(() => _priority = pr.$1),
                        ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  Text(
                    s.t('담당 봇', 'Assignees'),
                    style: const TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 6),
                  if (bots.isEmpty)
                    Text(
                      s.t('등록된 봇이 없습니다.', 'No bots registered.'),
                      style: TextStyle(fontSize: 12.5, color: mutedColor),
                    )
                  else
                    Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      children: [
                        for (final b in bots)
                          FilterChip(
                            key: ValueKey('task-detail-assignee-${b.id}'),
                            selected: _assignees.contains(b.id),
                            label: Text(
                              b.muted
                                  ? '${b.label} (${s.t('일시정지', 'Paused')})'
                                  : b.label,
                            ),
                            onSelected: (sel) => setState(() {
                              if (sel) {
                                _assignees.add(b.id);
                              } else {
                                _assignees.remove(b.id);
                              }
                            }),
                          ),
                      ],
                    ),
                  const SizedBox(height: 12),
                  _buildScheduleSection(
                    s,
                    liveTask,
                    isDark: isDark,
                    accentFg: accentFg,
                    mutedColor: mutedColor,
                  ),
                  const SizedBox(height: 14),
                  Wrap(
                    spacing: 8,
                    runSpacing: 8,
                    children: [
                      FilledButton.icon(
                        key: const Key('task-detail-save-btn'),
                        style: FilledButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                        ),
                        onPressed: _saving
                            ? null
                            : () => _saveChanges(liveTask, s),
                        icon: const Icon(Icons.save_outlined, size: 18),
                        label: Text(s.t('변경사항 저장', 'Save Changes')),
                      ),
                      OutlinedButton.icon(
                        key: const Key('task-detail-schedule-btn'),
                        style: OutlinedButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                        ),
                        onPressed: savedAssignees.isEmpty
                            ? null
                            : () => unawaited(_scheduleTask(liveTask, s)),
                        icon: Icon(
                          Icons.event_available_outlined,
                          size: 17,
                          color: accentFg,
                        ),
                        label: Text(s.t('일정 예약', 'Schedule')),
                      ),
                      if (sourceRoomId.isNotEmpty)
                        OutlinedButton.icon(
                          key: const Key('task-detail-jump-source-btn'),
                          style: OutlinedButton.styleFrom(
                            minimumSize: const Size(48, 48),
                            visualDensity: VisualDensity.standard,
                          ),
                          onPressed: () {
                            if (liveTask.sourceMessageId != null) {
                              widget.controller.setPendingJumpMessage(
                                sourceRoomId,
                                liveTask.sourceMessageId!,
                              );
                            }
                            Navigator.of(context).pop(sourceRoomId);
                          },
                          icon: Icon(
                            Icons.open_in_new_rounded,
                            size: 17,
                            color: accentFg,
                          ),
                          label: Text(s.t('원본 방으로 이동', 'Jump to Source Room')),
                        ),
                    ],
                  ),
                ],
                if (showForm ||
                    parseTaskChecklist(liveTask.description).isNotEmpty) ...[
                  const SizedBox(height: 16),
                  _buildChecklistSection(
                    context,
                    s,
                    liveTask,
                    isDark: isDark,
                    cs: cs,
                    accentFg: accentFg,
                    mutedColor: mutedColor,
                  ),
                ],
                const SizedBox(height: 18),
                const Divider(),
                const SizedBox(height: 12),
                Text(
                  s.t(
                    '진행 타임라인 (${liveTask.updates.length})',
                    'Progress Timeline (${liveTask.updates.length})',
                  ),
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 8),
                if (liveTask.updates.isEmpty)
                  Text(
                    s.t('아직 기록된 진행 내역이 없습니다.', 'No progress updates yet.'),
                    style: TextStyle(fontSize: 12.5, color: mutedColor),
                  )
                else
                  _buildVerticalTimeline(
                    liveTask,
                    isDark: isDark,
                    cs: cs,
                    accentFg: accentFg,
                    mutedColor: mutedColor,
                  ),
                if (showForm) ...[
                  const SizedBox(height: 12),
                  Text(
                    s.t('이어서 지시 보내기', 'Send Follow-up'),
                    style: const TextStyle(
                      fontSize: 13.5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  const SizedBox(height: 6),
                  if (!canFollowup) ...[
                    Text(
                      s.t(
                        '담당 봇이 없거나 모두 일시정지 상태라 이어서 지시를 보낼 수 없습니다. 활성 담당 봇을 지정하고 저장해 주세요.',
                        'Assign at least one active (non-paused) bot and save before sending a follow-up.',
                      ),
                      key: const Key('task-detail-followup-disabled-hint'),
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: amberFg,
                      ),
                    ),
                    const SizedBox(height: 6),
                  ],
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.end,
                    children: [
                      Expanded(
                        child: TextField(
                          key: const Key('task-detail-followup-field'),
                          controller: _followupCtrl,
                          enabled: canFollowup && !_sendingFollowup,
                          maxLines: 2,
                          minLines: 1,
                          decoration: InputDecoration(
                            hintText: s.t(
                              '담당 봇에게 추가 지시 입력…',
                              'Enter follow-up instruction…',
                            ),
                            isDense: true,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      FilledButton.tonalIcon(
                        key: const Key('task-detail-followup-btn'),
                        style: FilledButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                        ),
                        onPressed: (!canFollowup || _sendingFollowup)
                            ? null
                            : () => _sendFollowup(liveTask, s),
                        icon: const Icon(Icons.send_rounded, size: 17),
                        label: Text(s.t('전송', 'Send')),
                      ),
                    ],
                  ),
                ],
              ],
            ),
          ),
        );
      },
    );
  }

  Widget _buildChecklistSection(
    BuildContext context,
    AppStrings s,
    TaskItem liveTask, {
    required bool isDark,
    required ColorScheme cs,
    required Color accentFg,
    required Color mutedColor,
  }) {
    final items = parseTaskChecklist(_descCtrl.text);
    final doneCount = items.where((i) => i.checked).length;
    final totalCount = items.length;
    final progress = totalCount == 0 ? 0.0 : doneCount / totalCount;
    final doneColor = isDark ? AppColors.emerald : AppColors.emeraldLightText;

    return Container(
      key: const Key('task-detail-checklist-section'),
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: isDark
            ? AppColors.darkCard
            : AppColors.lightBg.withValues(alpha: 0.7),
        borderRadius: BorderRadius.circular(AppRadius.md),
        border: Border.all(
          color: isDark ? AppColors.darkBorderSubtle : AppColors.lightBorder,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(Icons.checklist_rounded, size: 17, color: accentFg),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  s.t('하위 체크리스트', 'Checklist'),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                decoration: BoxDecoration(
                  color:
                      (totalCount > 0 && doneCount == totalCount
                              ? doneColor
                              : accentFg)
                          .withValues(alpha: 0.14),
                  borderRadius: BorderRadius.circular(AppRadius.pill),
                ),
                child: Text(
                  '$doneCount/$totalCount',
                  key: const Key('task-detail-checklist-count'),
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    fontFeatures: const [FontFeature.tabularFigures()],
                    color: totalCount > 0 && doneCount == totalCount
                        ? doneColor
                        : accentFg,
                  ),
                ),
              ),
            ],
          ),
          if (items.isNotEmpty) ...[
            const SizedBox(height: 8),
            ClipRRect(
              borderRadius: BorderRadius.circular(AppRadius.pill),
              child: LinearProgressIndicator(
                key: const Key('task-detail-checklist-progress'),
                value: progress,
                minHeight: 6,
                backgroundColor: cs.outlineVariant.withValues(alpha: 0.45),
                valueColor: AlwaysStoppedAnimation<Color>(
                  doneCount == totalCount ? doneColor : accentFg,
                ),
              ),
            ),
            const SizedBox(height: 6),
            for (final item in items)
              Semantics(
                checked: item.checked,
                label: item.text,
                child: ConstrainedBox(
                  constraints: const BoxConstraints(minHeight: 48),
                  child: CheckboxListTile(
                    key: ValueKey('task-detail-checklist-item-${item.index}'),
                    value: item.checked,
                    dense: false,
                    visualDensity: VisualDensity.standard,
                    materialTapTargetSize: MaterialTapTargetSize.padded,
                    controlAffinity: ListTileControlAffinity.leading,
                    contentPadding: EdgeInsets.zero,
                    title: Text(
                      item.text,
                      style: TextStyle(
                        fontSize: 13,
                        decoration: item.checked
                            ? TextDecoration.lineThrough
                            : null,
                        color: item.checked ? mutedColor : cs.onSurface,
                      ),
                    ),
                    onChanged: _updatingChecklist
                        ? null
                        : (_) => _toggleChecklistItem(liveTask, item.index),
                  ),
                ),
              ),
          ] else ...[
            const SizedBox(height: 6),
            Text(
              s.t(
                '아직 체크리스트가 없습니다. 아래에서 하위 작업을 추가해 보세요.',
                'No checklist items yet. Add a subtask below.',
              ),
              style: TextStyle(fontSize: 12, color: mutedColor),
            ),
          ],
          const SizedBox(height: 8),
          Row(
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              Expanded(
                child: TextField(
                  key: const Key('task-detail-add-subtask-field'),
                  controller: _newSubtaskCtrl,
                  focusNode: _newSubtaskFocus,
                  enabled: !_updatingChecklist,
                  textInputAction: TextInputAction.done,
                  onSubmitted: (_) => _addSubtask(liveTask),
                  decoration: InputDecoration(
                    hintText: s.t('+ 하위 작업 추가…', '+ Add subtask…'),
                    isDense: true,
                    contentPadding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 10,
                    ),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              FilledButton.tonalIcon(
                key: const Key('task-detail-add-subtask-btn'),
                style: FilledButton.styleFrom(
                  minimumSize: const Size(48, 48),
                  visualDensity: VisualDensity.standard,
                  tapTargetSize: MaterialTapTargetSize.padded,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 8,
                  ),
                ),
                onPressed: _updatingChecklist
                    ? null
                    : () => _addSubtask(liveTask),
                icon: const Icon(Icons.add_rounded, size: 18),
                label: Text(s.t('추가', 'Add')),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
