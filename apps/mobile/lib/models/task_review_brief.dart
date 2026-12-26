import 'hub_models.dart';

/// `by` of the log entry the hub writes when a task's schedules all ended.
/// Matches `SCHEDULE_SYNC_ACTOR` in `broker.remote-hub.ts`.
const String kScheduleSyncActor = 'schedule-sync';

/// What a person needs to decide whether a task in `review` is finished,
/// read from the task's own update log. Nothing here is guessed: a part the
/// log does not show stays empty.
class TaskReviewBrief {
  const TaskReviewBrief({
    this.movedByScheduleAt,
    this.report,
    this.evidence = '',
    this.reportIsOlderThanMove = false,
  });

  /// When the hub moved the task to review because its schedules ended.
  /// Null when the log does not show that.
  final DateTime? movedByScheduleAt;

  /// The newest report or note from a bot.
  final TaskUpdateEntry? report;

  /// Completion evidence attached to the task, without its `근거:` label.
  final String evidence;

  /// The schedules ended, and no bot has reported since.
  final bool reportIsOlderThanMove;

  bool get movedBySchedule => movedByScheduleAt != null;

  factory TaskReviewBrief.fromTask(
    TaskItem task, {
    bool Function(String actorId)? isHuman,
  }) {
    final updates = task.updates;
    bool byBot(TaskUpdateEntry entry) =>
        entry.by != kScheduleSyncActor &&
        entry.by != 'dashboard' &&
        entry.kind != 'followup' &&
        entry.kind != 'status' &&
        entry.text.trim().isNotEmpty &&
        !(isHuman?.call(entry.by) ?? false);

    var moveIndex = -1;
    var reportIndex = -1;
    var evidence = '';
    for (var i = 0; i < updates.length; i++) {
      final entry = updates[i];
      if (entry.by == kScheduleSyncActor) {
        // The hub writes one entry when it asks for review and another when a
        // schedule opens again.
        if (entry.text.contains('완료 확인 대기')) {
          moveIndex = i;
        } else {
          moveIndex = -1;
          evidence = '';
        }
      } else if (entry.kind == 'followup') {
        // A follow-up puts the task back in progress.
        moveIndex = -1;
        evidence = '';
      } else if (entry.kind == 'status' && entry.text.startsWith('근거:')) {
        evidence = entry.text.substring('근거:'.length).trim();
      } else if (byBot(entry)) {
        reportIndex = i;
      }
    }

    final latest = task.latestUpdate.trim();
    final report = reportIndex >= 0
        ? updates[reportIndex]
        : updates.isEmpty && latest.isNotEmpty
        ? TaskUpdateEntry(at: '', by: '', kind: 'note', text: latest)
        : null;
    return TaskReviewBrief(
      movedByScheduleAt: moveIndex >= 0
          ? DateTime.tryParse(updates[moveIndex].at)
          : null,
      report: report,
      evidence: evidence,
      reportIsOlderThanMove: moveIndex >= 0 && reportIndex < moveIndex,
    );
  }
}

/// The hub stores a shortened, single-line copy of each report. True when
/// [message] is the full text that [entry] was cut from.
bool isFullTextOfTaskReport(ChatMessage message, TaskUpdateEntry entry) {
  if (message.fromId != entry.by) return false;
  final cut = entry.text.trim();
  if (!cut.endsWith('…')) return false;
  final start = cut.substring(0, cut.length - 1).trimRight();
  final full = message.text.replaceAll(RegExp(r'\s+'), ' ').trim();
  return start.isNotEmpty && full.startsWith(start);
}
