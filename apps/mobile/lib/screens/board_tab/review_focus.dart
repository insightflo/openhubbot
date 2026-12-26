part of '../board_tab.dart';

/// One-shot deep-link request consumed by [BoardTab].
///
/// The first two fields are the original pre-A11 contract; all filter and
/// schedule route fields are optional additions so existing callers remain
/// source-compatible.
class BoardNavigationIntent {
  const BoardNavigationIntent({
    this.taskId,
    this.openScheduleMode = false,
    this.status,
    this.priority,
    this.assignee,
    this.query,
    this.sort,
    this.view,
    this.scheduleDate,
    this.scheduleBotId,
    this.scheduleStatus,
    this.scheduleId,
    this.reviewBadge = false,
  });

  /// The user tapped the Board tab: show what its badge counts, or put the
  /// earlier filters back when nothing waits for review any more.
  const BoardNavigationIntent.fromBadge() : this(reviewBadge: true);

  final int? taskId;
  final bool openScheduleMode;
  final String? status;
  final String? priority;
  final String? assignee;
  final String? query;
  final String? sort;
  final String? view;
  final String? scheduleDate;
  final String? scheduleBotId;
  final String? scheduleStatus;
  final int? scheduleId;
  final bool reviewBadge;
}

/// Filters the user had before the badge switched the board to review tasks.
class _BoardFilterMemory {
  const _BoardFilterMemory({
    required this.boardMode,
    required this.status,
    required this.priority,
    required this.highOnly,
    required this.assignee,
    required this.hasSubtasks,
    required this.age,
    required this.query,
    required this.viewMode,
    required this.presetId,
  });

  final String boardMode;
  final String status;
  final String priority;
  final bool highOnly;
  final String? assignee;
  final String hasSubtasks;
  final String age;
  final String query;
  final String viewMode;
  final String? presetId;
}

/// Ties the Board badge to the tasks it counts (`status == review`).
extension _BoardReviewFocus on _BoardTabState {
  bool get _isReviewFocused =>
      _beforeReviewFocus != null &&
      _boardMode == 'tasks' &&
      _statusFilter == 'review';

  void _openFromBadge() {
    if (widget.controller.reviewTaskCount > 0) {
      _focusReviewTasks();
    } else {
      _leaveReviewFocus();
    }
  }

  /// Shows exactly the tasks the badge counts, so every other filter goes off.
  void _focusReviewTasks() {
    final before = _isReviewFocused
        ? _beforeReviewFocus
        : _BoardFilterMemory(
            boardMode: _boardMode,
            status: _statusFilter,
            priority: _priorityFilter,
            highOnly: _highPriorityOnly,
            assignee: _assigneeFilter,
            hasSubtasks: _hasSubtasksFilter,
            age: _ageFilter,
            query: _queryFilter,
            viewMode: _viewMode,
            presetId: _activePresetId,
          );
    _mutate(() {
      _beforeReviewFocus = before;
      _boardMode = 'tasks';
      _statusFilter = 'review';
      _priorityFilter = 'all';
      _highPriorityOnly = false;
      _assigneeFilter = null;
      _hasSubtasksFilter = 'all';
      _ageFilter = 'any';
      _queryFilter = '';
      _activePresetId = null;
      // The dated timeline view spreads the tasks out; the list keeps them
      // together. This does not touch the saved view preference.
      if (_viewMode == 'timeline') _viewMode = 'list';
      _viewPreferenceVersion++;
    });
  }

  void _leaveReviewFocus() {
    final before = _beforeReviewFocus;
    if (before == null) return;
    final untouched = _isReviewFocused;
    _mutate(() {
      _beforeReviewFocus = null;
      if (!untouched) return;
      _boardMode = before.boardMode;
      _statusFilter = before.status;
      _priorityFilter = before.priority;
      _highPriorityOnly = before.highOnly;
      _assigneeFilter = before.assignee;
      _hasSubtasksFilter = before.hasSubtasks;
      _ageFilter = before.age;
      _queryFilter = before.query;
      _viewMode = before.viewMode;
      _activePresetId = before.presetId;
    });
  }

  /// Opens the review task after the one opened last, so repeated taps walk
  /// through all of them.
  void _openNextReviewTask() {
    final waiting = widget.controller.tasks
        .where((task) => normalizeTaskStatus(task.status) == 'review')
        .toList(growable: false);
    if (waiting.isEmpty) {
      _focusReviewTasks();
      return;
    }
    final last = waiting.indexWhere((task) => task.id == _lastReviewTaskId);
    final next = waiting[(last + 1) % waiting.length];
    _lastReviewTaskId = next.id;
    unawaited(_showTaskDetailSheet(next));
  }

  /// Same number as the badge, next to what it counts. Mirrors the Chats
  /// tab's `다음 안 읽은 방 (N)` button.
  Widget _buildNextReviewButton(AppStrings s, bool isDark) {
    final count = widget.controller.reviewTaskCount;
    return Padding(
      key: const Key('board-review-strip'),
      padding: const EdgeInsets.fromLTRB(12, 4, 12, 2),
      child: Align(
        alignment: Alignment.centerLeft,
        child: FilledButton.tonalIcon(
          key: const Key('board-next-review-btn'),
          style: FilledButton.styleFrom(
            minimumSize: const Size(48, 48),
            visualDensity: VisualDensity.standard,
            tapTargetSize: MaterialTapTargetSize.padded,
            backgroundColor: isDark
                ? AppColors.primaryBg
                : const Color(0xFFE0F5F1),
            foregroundColor: isDark
                ? AppColors.primaryText
                : AppColors.chatUnreadLight,
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
          ),
          onPressed: _openNextReviewTask,
          icon: const Icon(Icons.fact_check_outlined, size: 17),
          label: Text(
            s.t('다음 확인할 업무 ($count)', 'Next to review ($count)'),
            style: const TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w700,
              fontFeatures: [FontFeature.tabularFigures()],
            ),
          ),
        ),
      ),
    );
  }
}
