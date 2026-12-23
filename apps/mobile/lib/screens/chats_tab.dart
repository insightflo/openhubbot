import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../state/hub_controller.dart';
import '../theme/app_theme.dart';
import '../widgets/app_sheet.dart';
import '../widgets/approval_form_widget.dart';
import '../widgets/bot_avatar.dart';
import '../widgets/kubai_icon.dart';
import '../widgets/kubai_menu.dart';
import '../widgets/typing_dots.dart';
import 'chat_room_screen.dart';

const String _kPinnedRoomsPrefKey = 'peers_bridge.pinnedRooms';
const String _kRoomFoldersPrefKey = 'peers_bridge.roomFolders';
const double _kWarmSoftCardRadius = 22;

BoxDecoration _warmSoftCardDecoration(
  bool isDark, {
  Color? color,
  Gradient? gradient,
  double radius = _kWarmSoftCardRadius,
}) {
  return BoxDecoration(
    color: gradient == null
        ? (color ?? (isDark ? AppColors.darkCard : AppColors.lightCard))
        : null,
    gradient: gradient,
    borderRadius: BorderRadius.circular(radius),
    border: Border.all(
      color: isDark ? AppColors.darkBorderSubtle : AppColors.lightBorder,
      width: 0.8,
    ),
    boxShadow: [
      BoxShadow(
        color: isDark
            ? Colors.black.withValues(alpha: 0.22)
            : const Color(0xFF3B342C).withValues(alpha: 0.055),
        blurRadius: isDark ? 12 : 14,
        offset: const Offset(0, 5),
      ),
    ],
  );
}

class ChatsTab extends StatefulWidget {
  const ChatsTab({super.key, required this.controller});

  final HubController controller;

  @override
  State<ChatsTab> createState() => _ChatsTabState();
}

sealed class _ChatListEntry {
  const _ChatListEntry();
}

class _ApprovalBannerEntry extends _ChatListEntry {
  const _ApprovalBannerEntry();
}

class _OutboxBannerEntry extends _ChatListEntry {
  const _OutboxBannerEntry();
}

class _SectionHeaderEntry extends _ChatListEntry {
  const _SectionHeaderEntry({
    required this.headerKey,
    required this.title,
    required this.count,
    required this.isAttention,
    this.isUnread = false,
  });

  final Key headerKey;
  final String title;
  final int count;
  final bool isAttention;
  final bool isUnread;
}

class _RoomEntry extends _ChatListEntry {
  const _RoomEntry(this.roomId);
  final String roomId;
}

class _BotPairHeaderEntry extends _ChatListEntry {
  const _BotPairHeaderEntry(this.count);
  final int count;
}

class _HubBotEntry extends _ChatListEntry {
  const _HubBotEntry();
}

class _BotPairEntry extends _ChatListEntry {
  const _BotPairEntry(this.pair);
  final BotPairRoom pair;
}

/// A cohesive run of consecutive room/bot-pair rows rendered inside a single
/// warm-soft rounded container (white/#1B1B1F, 22px radius, gentle shadow)
/// with indented hairline dividers between rows.
class _RoomGroupEntry extends _ChatListEntry {
  const _RoomGroupEntry(this.rows);
  final List<_ChatListEntry> rows;
}

class _ChatsTabState extends State<ChatsTab> {
  String _filter = 'all';
  Set<String> _userPinnedRooms = <String>{};
  Map<String, String> _roomFolders = <String, String>{};
  String? _selectedFolder;

  HubController get controller => widget.controller;

  @override
  void initState() {
    super.initState();
    controller.addListener(_onControllerChanged);
    _loadPinnedRooms();
    _loadRoomFolders();
  }

  @override
  void didUpdateWidget(covariant ChatsTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.controller != widget.controller) {
      oldWidget.controller.removeListener(_onControllerChanged);
      widget.controller.addListener(_onControllerChanged);
    }
  }

  @override
  void dispose() {
    controller.removeListener(_onControllerChanged);
    super.dispose();
  }

  void _onControllerChanged() {
    if (mounted) setState(() {});
  }

  Future<void> _loadPinnedRooms() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final saved = prefs.getStringList(_kPinnedRoomsPrefKey) ?? const [];
      final cleaned = saved
          .map((id) => id.trim())
          .where((id) => id.isNotEmpty && id != 'all' && id != 'history')
          .toSet();
      if (!mounted) return;
      setState(() => _userPinnedRooms = cleaned);
    } catch (_) {}
  }

  Future<void> _loadRoomFolders() async {
    try {
      final prefs = await SharedPreferences.getInstance();
      final raw = prefs.getString(_kRoomFoldersPrefKey);
      if (raw == null || raw.isEmpty) return;
      final decoded = jsonDecode(raw);
      if (decoded is! Map) return;
      final cleaned = <String, String>{};
      for (final entry in decoded.entries) {
        final rid = entry.key.toString().trim();
        final folder = entry.value.toString().trim();
        if (rid.isNotEmpty &&
            rid != 'all' &&
            rid != 'history' &&
            folder.isNotEmpty) {
          cleaned[rid] = folder;
        }
      }
      if (!mounted) return;
      setState(() => _roomFolders = cleaned);
    } catch (_) {}
  }

  Future<void> _setRoomFolder(String roomId, String? folderName) async {
    if (roomId == 'all' || roomId == 'history') return;
    final s = AppStrings.of(context, controller);
    final trimmed = (folderName ?? '').trim();
    final next = Map<String, String>.from(_roomFolders);
    if (trimmed.isEmpty) {
      next.remove(roomId);
    } else {
      next[roomId] = trimmed;
    }
    setState(() {
      _roomFolders = next;
      if (_selectedFolder != null && !next.values.contains(_selectedFolder)) {
        _selectedFolder = null;
      }
    });
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setString(_kRoomFoldersPrefKey, jsonEncode(next));
    } catch (_) {}
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            trimmed.isEmpty
                ? s.t(
                    '${controller.roomTitle(roomId)} 폴더 지정을 해제했습니다.',
                    'Removed folder from ${controller.roomTitle(roomId)}.',
                  )
                : s.t(
                    '${controller.roomTitle(roomId)} → "$trimmed" 폴더에 지정됨',
                    'Assigned ${controller.roomTitle(roomId)} to "$trimmed".',
                  ),
          ),
        ),
      );
  }

  Future<void> _showAssignFolderDialog(
    BuildContext context,
    String roomId,
  ) async {
    final s = AppStrings.of(context, controller);
    final existingFolders = _roomFolders.values.toSet().toList()..sort();
    final current = _roomFolders[roomId];
    final result = await showDialog<String?>(
      context: context,
      builder: (_) => _AssignRoomFolderDialog(
        s: s,
        roomTitle: controller.roomTitle(roomId),
        currentFolder: current,
        existingFolders: existingFolders,
      ),
    );
    if (result == null || !mounted) return;
    await _setRoomFolder(roomId, result);
  }

  Future<void> _showOutboxSheet(BuildContext context) async {
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (_) => _OfflineOutboxSheet(controller: controller),
    );
  }

  Future<void> _togglePinRoom(String roomId) async {
    if (roomId == 'all' || roomId == 'history') return;
    final s = AppStrings.of(context, controller);
    final next = Set<String>.from(_userPinnedRooms);
    final pinned = next.add(roomId);
    if (!pinned) {
      next.remove(roomId);
    }
    setState(() => _userPinnedRooms = next);
    try {
      final prefs = await SharedPreferences.getInstance();
      await prefs.setStringList(_kPinnedRoomsPrefKey, next.toList());
    } catch (_) {}
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            pinned
                ? s.t(
                    '${controller.roomTitle(roomId)} 방을 고정했습니다.',
                    'Pinned ${controller.roomTitle(roomId)}.',
                  )
                : s.t(
                    '${controller.roomTitle(roomId)} 고정을 해제했습니다.',
                    'Unpinned ${controller.roomTitle(roomId)}.',
                  ),
          ),
        ),
      );
  }

  Future<void> _handleEndToStartRoomAction(String roomId) async {
    final s = AppStrings.of(context, controller);
    final unread = controller.unreadCountForRoom(roomId);
    if (unread > 0) {
      controller.markRoomRead(roomId);
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              s.t(
                '${controller.roomTitle(roomId)} 읽음 처리됨',
                'Marked ${controller.roomTitle(roomId)} as read.',
              ),
            ),
          ),
        );
      return;
    }
    if (roomId.startsWith('direct:')) {
      final peer = controller.peerById(roomId.substring(7));
      if (peer != null && !peer.isHuman) {
        final next = !peer.notifyMuted;
        final ok = await controller.setPeerNotifyMuted(peer.id, next);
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
                              '${peer.label} 알림을 껐습니다.',
                              'Muted alerts for ${peer.label}.',
                            )
                          : s.t(
                              '${peer.label} 알림을 켰습니다.',
                              'Unmuted alerts for ${peer.label}.',
                            ))
                    : s.t(
                        '알림 설정 변경에 실패했습니다.',
                        'Failed to update alert setting.',
                      ),
              ),
            ),
          );
        return;
      }
    }
    controller.markRoomRead(roomId);
  }

  String _completedTaskRoomLabel(String roomId) {
    final task = controller.taskForRoom(roomId);
    final taskTitle = task?.title.trim() ?? '';
    if (taskTitle.isNotEmpty) return taskTitle;
    return controller.roomTitle(roomId);
  }

  Future<void> _toggleHiddenTaskRoom(String roomId) async {
    final s = AppStrings.of(context, controller);
    final wasHidden = controller.isTaskRoomHidden(roomId);
    if (wasHidden) {
      await controller.restoreTaskRoom(roomId);
    } else {
      await controller.hideTaskRoom(roomId);
    }
    if (!mounted) return;
    setState(() {});
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 3),
          content: Text(
            wasHidden
                ? s.t(
                    '${_completedTaskRoomLabel(roomId)} 방을 목록에 다시 표시합니다.',
                    'Showing ${_completedTaskRoomLabel(roomId)} in the list again.',
                  )
                : s.t(
                    '${_completedTaskRoomLabel(roomId)} 방을 목록에서 숨겼습니다.',
                    'Hid ${_completedTaskRoomLabel(roomId)} from the list.',
                  ),
          ),
          action: SnackBarAction(
            label: s.t('되돌리기', 'Undo'),
            onPressed: () {
              if (wasHidden) {
                unawaited(controller.hideTaskRoom(roomId));
              } else {
                unawaited(controller.restoreTaskRoom(roomId));
              }
            },
          ),
        ),
      );
  }

  Future<void> _hideAllCompletedTaskRooms() async {
    final s = AppStrings.of(context, controller);
    final targets = controller.tasks
        .where(
          (task) =>
              task.status.trim().toLowerCase() == 'done' ||
              task.status.trim().toLowerCase() == 'completed',
        )
        .map((task) => 'task:${task.id}')
        .where((id) => !controller.isTaskRoomHidden(id))
        .toList();
    final count = await controller.hideAllCompletedTaskRooms();
    if (!mounted) return;
    setState(() {});
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 3),
          content: Text(
            s.t('완료 업무방 $count개를 숨겼습니다.', 'Hid $count completed task room(s).'),
          ),
          action: SnackBarAction(
            label: s.t('되돌리기', 'Undo'),
            onPressed: () {
              for (final id in targets) {
                unawaited(controller.restoreTaskRoom(id));
              }
            },
          ),
        ),
      );
  }

  /// Marks the task behind a `task:<id>` room as `done` (the 1-tap
  /// `완료 확인` confirmation). Works even when the `TaskItem` is not in
  /// the cached `_tasks` list, so older/unpinned task rooms can still be
  /// confirmed directly from the long-press quick actions.
  Future<void> _confirmTaskDone(int taskId, String title) async {
    final s = AppStrings.of(context, controller);
    final failed = s.t('완료 확인에 실패했습니다.', 'Failed to confirm done.');
    try {
      await controller.updateTaskStatus(taskId, 'done');
      if (!mounted) return;
      setState(() {});
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(
              s.t(
                '$title 업무를 완료로 확인했습니다.',
                'Confirmed $title as done.',
              ),
            ),
          ),
        );
    } catch (_) {
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(duration: const Duration(seconds: 3), content: Text(failed)),
        );
    }
  }

  Future<void> _showCompletedTaskManageSheet(BuildContext context) async {
    await showAppModalBottomSheet<void>(
      context: context,
      builder: (_) => _CompletedTaskRoomsSheet(
        controller: controller,
        onHideAll: _hideAllCompletedTaskRooms,
        onRestoreAll: _restoreAllHiddenCompletedTaskRooms,
        onToggleHidden: _toggleHiddenTaskRoom,
        onOpenRoom: _openRoomFromCompletedSheet,
        labelForRoom: _completedTaskRoomLabel,
        // ChatsTab itself does not listen to the controller (the shell drives
        // rebuilds), so sheet-driven mutations refresh the list explicitly.
        onListRefresh: () {
          if (mounted) setState(() {});
        },
      ),
    );
    if (mounted) setState(() {});
  }

  /// Pops the completed-rooms sheet and opens [roomId] so the user can read
  /// the conversation before deciding whether to tap `복원`.
  void _openRoomFromCompletedSheet(String roomId) {
    Navigator.of(context).pop();
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) =>
            ChatRoomScreen(controller: controller, roomId: roomId),
      ),
    );
  }

  Future<void> _restoreAllHiddenCompletedTaskRooms() async {
    final s = AppStrings.of(context, controller);
    await controller.restoreAllHiddenTaskRooms();
    if (!mounted) return;
    setState(() {});
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            s.t(
              '숨긴 완료 업무방을 모두 다시 표시합니다.',
              'Showing all hidden completed task rooms again.',
            ),
          ),
        ),
      );
  }

  Future<void> _showRoomQuickActionsSheet(
    BuildContext context,
    String roomId,
  ) async {
    if (roomId == 'all' || roomId == 'history') return;
    final s = AppStrings.of(context, controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accentFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final isPinned = _userPinnedRooms.contains(roomId);
    final unread = controller.unreadCountForRoom(roomId);
    final directPeerId = roomId.startsWith('direct:')
        ? roomId.substring(7)
        : null;
    // Track M2: `direct:hubbot` resolves the virtual HubBot peer so the sheet
    // offers the same 알림 끄기/켜기 action as regular bot direct rooms.
    final peer = directPeerId == null
        ? null
        : (controller.peerById(directPeerId) ??
              (directPeerId.trim() == 'hubbot'
                  ? controller.virtualHubBotPeer()
                  : null));
    final canMute = peer != null && !peer.isHuman;
    final task = controller.taskForRoom(roomId);
    final taskStatus = task?.status.trim().toLowerCase() ?? '';
    final taskId = HubController.parseTaskRoomId(roomId);
    final isCompleted = controller.isCompletedTaskRoom(roomId) ||
        taskStatus == 'done' ||
        taskStatus == 'completed';
    final canConfirmDone = taskId != null && !isCompleted;
    final taskTitle = task?.title ?? controller.roomTitle(roomId);

    await showAppModalBottomSheet<void>(
      context: context,
      builder: (ctx) => Padding(
        padding: const EdgeInsets.fromLTRB(14, 10, 14, 14),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            KubaiSheetHeader(
              title: controller.roomTitle(roomId),
              icon: roomId.startsWith('task:')
                  ? KubaiIconName.board
                  : KubaiIconName.chat,
              accentColor: accentFg,
              closeTooltip: s.t('닫기', 'Close'),
              onClose: () => Navigator.of(ctx).pop(),
            ),
            const SizedBox(height: 8),
            KubaiMenuCard(
              children: [
                KubaiMenuRow(
                  key: ValueKey('room-action-pin-$roomId'),
                  icon: KubaiIconName.pin,
                  accentColor: accentFg,
                  selected: isPinned,
                  semanticLabel: isPinned
                      ? s.t('방 고정 해제', 'Unpin room')
                      : s.t('방 상단 고정', 'Pin room'),
                  label: isPinned
                      ? s.t('고정 해제', 'Unpin room')
                      : s.t('상단에 고정', 'Pin to top'),
                  onTap: () {
                    Navigator.of(ctx).pop();
                    _togglePinRoom(roomId);
                  },
                ),
                KubaiMenuRow(
                  key: ValueKey('room-action-folder-$roomId'),
                  icon: KubaiIconName.folder,
                  accentColor: accentFg,
                  semanticLabel: s.t('폴더 지정', 'Assign Folder'),
                  label: s.t('폴더 지정', 'Assign Folder'),
                  subtitle: _roomFolders[roomId],
                  onTap: () {
                    Navigator.of(ctx).pop();
                    _showAssignFolderDialog(context, roomId);
                  },
                ),
                KubaiMenuRow(
                  key: ValueKey('room-action-read-$roomId'),
                  icon: KubaiIconName.check,
                  accentColor: isDark
                      ? AppColors.emerald
                      : AppColors.emeraldLightText,
                  semanticLabel: s.t('읽음 처리', 'Mark as read'),
                  label: unread > 0
                      ? s.t('읽음 처리 ($unread건)', 'Mark as read ($unread)')
                      : s.t('읽음 처리', 'Mark as read'),
                  onTap: () {
                    Navigator.of(ctx).pop();
                    controller.markRoomRead(roomId);
                  },
                ),
                if (canMute)
                  KubaiMenuRow(
                    key: ValueKey('room-action-mute-$roomId'),
                    icon: peer.notifyMuted
                        ? KubaiIconName.bell
                        : KubaiIconName.bellOff,
                    accentColor: AppColors.amberTextFor(
                      Theme.of(ctx).brightness,
                    ),
                    semanticLabel: peer.notifyMuted
                        ? s.t('알림 켜기', 'Unmute alerts')
                        : s.t('알림 끄기', 'Mute alerts'),
                    label: peer.notifyMuted
                        ? s.t('알림 켜기', 'Unmute alerts')
                        : s.t('알림 끄기', 'Mute alerts'),
                    onTap: () {
                      Navigator.of(ctx).pop();
                      controller.setPeerNotifyMuted(peer.id, !peer.notifyMuted);
                    },
                  ),
                if (canConfirmDone)
                  KubaiMenuRow(
                    key: const ValueKey('quick-confirm-done-task-room'),
                    icon: KubaiIconName.check,
                    accentColor: isDark
                        ? AppColors.emerald
                        : AppColors.emeraldLightText,
                    semanticLabel: s.t('업무 완료 확인', 'Confirm task done'),
                    label: s.t('완료 확인', 'Confirm done'),
                    subtitle: s.t(
                      '사용자가 확인하면 완료로 표시합니다',
                      'Marks the task done once you confirm',
                    ),
                    onTap: () {
                      Navigator.of(ctx).pop();
                      unawaited(_confirmTaskDone(taskId, taskTitle));
                    },
                  ),
                if (controller.isCompletedTaskRoom(roomId))
                  KubaiMenuRow(
                    key: ValueKey(
                      controller.isTaskRoomHidden(roomId)
                          ? 'quick-restore-task-room'
                          : 'quick-hide-task-room',
                    ),
                    icon: KubaiIconName.eye,
                    accentColor: accentFg,
                    selected: controller.isTaskRoomHidden(roomId),
                    semanticLabel: controller.isTaskRoomHidden(roomId)
                        ? s.t('목록에 다시 보이기', 'Show in list again')
                        : s.t('목록에서 숨기기', 'Hide from list'),
                    label: controller.isTaskRoomHidden(roomId)
                        ? s.t('목록에 다시 보이기', 'Show in list again')
                        : s.t('목록에서 숨기기', 'Hide from list'),
                    onTap: () {
                      Navigator.of(ctx).pop();
                      unawaited(_toggleHiddenTaskRoom(roomId));
                    },
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _showApprovalBatchTriageSheet(BuildContext context) async {
    await showAppModalBottomSheet<void>(
      context: context,
      builder: (_) => _ApprovalBatchTriageSheet(controller: controller),
    );
  }

  String? _resolveNextUnreadRoomId(
    List<String> baseRoomIds,
    List<HumanApproval> pendingApprovals,
  ) {
    final approvalRooms = <String>{};
    for (final a in pendingApprovals) {
      final rid = _approvalAttentionRoomId(a);
      if (rid.isNotEmpty && rid != 'history') {
        approvalRooms.add(rid);
      }
    }
    final candidates = <String>{...approvalRooms};
    for (final id in baseRoomIds) {
      if (id == 'history') continue;
      if (_unreadCountForAttentionRoom(id) > 0 ||
          _pendingApprovalAttentionCountForRoom(id) > 0) {
        candidates.add(_canonicalAttentionRoomId(id));
      }
    }
    if (candidates.isEmpty) return null;
    final sorted = candidates.toList()
      ..sort((a, b) {
        final appA =
            (approvalRooms.contains(a) ||
                _pendingApprovalAttentionCountForRoom(a) > 0)
            ? 1
            : 0;
        final appB =
            (approvalRooms.contains(b) ||
                _pendingApprovalAttentionCountForRoom(b) > 0)
            ? 1
            : 0;
        if (appA != appB) return appB.compareTo(appA);
        final pa = _needsYouPriority(a);
        final pb = _needsYouPriority(b);
        if (pa != pb) return pb.compareTo(pa);
        final ua = _unreadCountForAttentionRoom(a);
        final ub = _unreadCountForAttentionRoom(b);
        if (ua != ub) return ub.compareTo(ua);
        final ma = controller.latestMessageForRoom(a)?.id ?? 0;
        final mb = controller.latestMessageForRoom(b)?.id ?? 0;
        if (ma != mb) return mb.compareTo(ma);
        return a.compareTo(b);
      });
    return sorted.first;
  }

  Future<void> _confirmMarkAllRead(
    BuildContext context,
    AppStrings s,
    List<String> unreadRooms,
  ) async {
    final totalUnread = controller.totalUnreadCount;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        key: const Key('chats-mark-all-read-dialog'),
        title: Text(s.t('모든 대화방 읽음 처리', 'Mark All Rooms Read')),
        content: Text(
          unreadRooms.isNotEmpty
              ? s.t(
                  '안 읽은 대화방 ${unreadRooms.length}개(총 $totalUnread건)를 모두 읽음으로 표시하시겠습니까?',
                  'Mark ${unreadRooms.length} unread room(s) ($totalUnread message(s)) as read?',
                )
              : s.t('모든 대화방을 읽음으로 표시하시겠습니까?', 'Mark all chat rooms as read?'),
        ),
        actions: [
          TextButton(
            key: const Key('chats-mark-all-read-cancel-btn'),
            style: TextButton.styleFrom(
              minimumSize: const Size(48, 48),
              visualDensity: VisualDensity.standard,
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: () => Navigator.of(ctx).pop(false),
            child: Text(s.t('취소', 'Cancel')),
          ),
          FilledButton(
            key: const Key('chats-mark-all-read-confirm-btn'),
            style: FilledButton.styleFrom(
              minimumSize: const Size(48, 48),
              visualDensity: VisualDensity.standard,
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: () => Navigator.of(ctx).pop(true),
            child: Text(s.t('모두 읽음', 'Mark All Read')),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    final targetRooms = <String>{
      ...unreadRooms,
      for (final id in controller.allRoomIds)
        if (controller.unreadCountForRoom(id) > 0) id,
    };
    for (final rid in targetRooms) {
      controller.markRoomRead(rid);
    }
    if (!context.mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(
          duration: const Duration(seconds: 2),
          content: Text(
            s.t(
              '대화방 ${targetRooms.length}개를 읽음 처리했습니다.',
              'Marked ${targetRooms.length} room(s) as read.',
            ),
          ),
        ),
      );
  }

  String get _hubBotCanonicalRoomId {
    final configured = controller.hubbot?.roomId.trim() ?? '';
    return HubController.normalizeRoomId(
      configured.isNotEmpty ? configured : 'direct:hubbot',
    );
  }

  Set<String> get _hubBotRoomAliases {
    final configured = controller.hubbot?.roomId.trim() ?? '';
    return <String>{
      'direct:hubbot',
      if (configured.isNotEmpty) HubController.normalizeRoomId(configured),
    };
  }

  bool _isHubBotRoomId(String roomId) =>
      _hubBotRoomAliases.contains(HubController.normalizeRoomId(roomId));

  String _canonicalAttentionRoomId(String roomId) {
    final normalized = HubController.normalizeRoomId(roomId);
    return _isHubBotRoomId(normalized) ? _hubBotCanonicalRoomId : normalized;
  }

  int _unreadCountForAttentionRoom(String roomId) {
    if (!_isHubBotRoomId(roomId)) return controller.unreadCountForRoom(roomId);
    var count = 0;
    for (final alias in _hubBotRoomAliases) {
      count += controller.unreadCountForRoom(alias);
    }
    return count;
  }

  String _approvalAttentionRoomId(HumanApproval approval) =>
      _canonicalAttentionRoomId(controller.resolveApprovalRoomId(approval));

  int _pendingApprovalAttentionCountForRoom(String roomId) {
    final target = _canonicalAttentionRoomId(roomId);
    var count = 0;
    for (final approval in controller.pendingApprovals) {
      if (_approvalAttentionRoomId(approval) == target) count++;
    }
    return count;
  }

  String _reviewTaskAttentionRoomId(TaskItem task) {
    final explicitRoom = task.roomId?.trim() ?? '';
    return _canonicalAttentionRoomId(
      explicitRoom.isNotEmpty ? explicitRoom : _hubBotCanonicalRoomId,
    );
  }

  int _reviewAttentionCountForRoom(String roomId) {
    final target = _canonicalAttentionRoomId(roomId);
    var count = 0;
    for (final task in controller.tasks) {
      if (task.status.trim().toLowerCase() != 'review') continue;
      if (_reviewTaskAttentionRoomId(task) == target) count++;
    }
    return count;
  }

  int get _hubBotAttentionCount {
    final hubbot = controller.hubbot;
    if (hubbot == null) return 0;
    final pendingCount = _pendingApprovalAttentionCountForRoom(
      _hubBotCanonicalRoomId,
    );
    final reviewCount = _reviewAttentionCountForRoom(_hubBotCanonicalRoomId);
    final baseCount = hubbot.needsYouCount > pendingCount
        ? hubbot.needsYouCount
        : pendingCount;
    return baseCount + reviewCount;
  }

  int _needsYouPriority(String roomId) {
    if (roomId == 'all' || roomId == 'history') return 0;
    if (_pendingApprovalAttentionCountForRoom(roomId) > 0) return 4;
    // `review` means the bot finished and the user must explicitly confirm
    // (`완료 확인`) before the room can be hidden.
    if (_reviewAttentionCountForRoom(roomId) > 0) return 3;
    final normalized = HubController.normalizeRoomId(roomId);
    final peer = normalized.startsWith('direct:')
        ? controller.peerById(normalized.substring(7))
        : null;
    final typing = controller.typingPeersForRoom(normalized);
    if (peer?.isWaiting == true ||
        typing.any((t) => t.phase == 'waiting') ||
        controller.botAwaitingCountForRoom(normalized) > 0) {
      return 2;
    }
    if (_unreadCountForAttentionRoom(normalized) > 0) return 1;
    return 0;
  }

  bool _matchesFilter(String roomId, String filter) {
    if (filter == 'all') return true;
    if (roomId == 'all' || roomId == 'history') return false;
    return switch (filter) {
      'needs_you' => _needsYouPriority(roomId) > 0,
      'online' =>
        _isHubBotRoomId(roomId)
            ? controller.hubbot?.online == true
            : roomId.startsWith('direct:')
            ? (controller.peerById(roomId.substring(7))?.isOnline == true)
            : controller.roomMembers(roomId).any((m) => m.isOnline),
      'groups' => !roomId.startsWith('direct:') && !roomId.startsWith('task:'),
      'tasks' => roomId.startsWith('task:'),
      _ => true,
    };
  }

  String _formatTime(String iso, AppStrings s) {
    if (iso.isEmpty) return '';
    try {
      final dt = DateTime.parse(iso).toLocal();
      final now = DateTime.now();
      final today = DateTime(now.year, now.month, now.day);
      final target = DateTime(dt.year, dt.month, dt.day);
      final diffDays = today.difference(target).inDays;
      if (diffDays == 0) {
        final h12 = dt.hour % 12 == 0 ? 12 : dt.hour % 12;
        final mm = dt.minute.toString().padLeft(2, '0');
        final isAm = dt.hour < 12;
        if (s.isEnglish) return '$h12:$mm ${isAm ? 'AM' : 'PM'}';
        return '${isAm ? '오전' : '오후'} $h12:$mm';
      }
      if (diffDays == 1) {
        return s.t('어제', 'Yesterday');
      }
      if (dt.year == now.year) {
        return s.isEnglish
            ? DateFormat('MMM d').format(dt)
            : '${dt.month}월 ${dt.day}일';
      }
      return DateFormat('yyyy.M.d').format(dt);
    } catch (_) {
      return '';
    }
  }

  Widget _buildGroupMosaicAvatar(
    String roomId,
    bool isDark,
    Color fallbackAccent,
  ) {
    final members = controller.roomMembers(roomId).take(4).toList();
    if (members.length < 2) {
      return Container(
        width: 50,
        height: 50,
        decoration: BoxDecoration(
          gradient: LinearGradient(
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
            colors: [
              fallbackAccent,
              Color.lerp(fallbackAccent, Colors.black, 0.16)!,
            ],
          ),
          borderRadius: BorderRadius.circular(16),
          boxShadow: [
            BoxShadow(
              color: Colors.black.withValues(alpha: isDark ? 0.28 : 0.10),
              blurRadius: 4,
              offset: const Offset(0, 1.5),
            ),
          ],
        ),
        alignment: Alignment.center,
        child: const Icon(Icons.groups_rounded, color: Colors.white, size: 24),
      );
    }
    Widget miniTile(String label, Color color, double size) {
      return Container(
        width: size,
        height: size,
        decoration: BoxDecoration(
          color: color,
          borderRadius: BorderRadius.circular(AppRadius.avatar(size)),
        ),
        alignment: Alignment.center,
        child: Text(
          _avatarMonogram(label).characters.first,
          style: TextStyle(
            color: Colors.white,
            fontSize: size * 0.48,
            fontWeight: FontWeight.w700,
            height: 1.0,
          ),
        ),
      );
    }

    return SizedBox(
      width: 50,
      height: 50,
      child: Wrap(
        spacing: 2,
        runSpacing: 2,
        alignment: WrapAlignment.center,
        runAlignment: WrapAlignment.center,
        children: [
          for (final m in members)
            miniTile(
              m.label,
              AppColors.avatarColorFor(m.id),
              members.length == 2 ? 23 : 23,
            ),
        ],
      ),
    );
  }

  Widget _buildBotPairAvatar(String peerAId, String peerBId, bool isDark) {
    final labelA = controller.peerLabelById(peerAId);
    final labelB = controller.peerLabelById(peerBId);
    final colorA = AppColors.avatarColorFor(peerAId);
    final colorB = AppColors.avatarColorFor(peerBId);
    final charA = _avatarMonogram(labelA).characters.first;
    final charB = _avatarMonogram(labelB).characters.first;
    final dividerColor = isDark ? AppColors.darkChrome : Colors.white;

    return Container(
      width: 50,
      height: 50,
      decoration: BoxDecoration(
        borderRadius: BorderRadius.circular(16),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: isDark ? 0.30 : 0.10),
            blurRadius: 4,
            offset: const Offset(0, 1.5),
          ),
        ],
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(16),
        child: Row(
          children: [
            Expanded(
              child: Container(
                height: 50,
                decoration: BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topLeft,
                    end: Alignment.bottomRight,
                    colors: [colorA, Color.lerp(colorA, Colors.black, 0.16)!],
                  ),
                ),
                alignment: Alignment.center,
                child: Text(
                  charA,
                  style: const TextStyle(
                    color: Colors.white,
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                    height: 1.0,
                  ),
                ),
              ),
            ),
            Container(width: 1.5, height: 50, color: dividerColor),
            Expanded(
              child: Container(
                height: 50,
                decoration: BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topLeft,
                    end: Alignment.bottomRight,
                    colors: [colorB, Color.lerp(colorB, Colors.black, 0.16)!],
                  ),
                ),
                alignment: Alignment.center,
                child: Text(
                  charB,
                  style: const TextStyle(
                    color: Colors.white,
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                    height: 1.0,
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _showCreateGroupDialog(BuildContext context) async {
    final s = AppStrings.of(context, controller);

    final createdRoom = await showModalBottomSheet<ChatRoomInfo>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      builder: (ctx) => _CreateGroupRoomSheet(controller: controller),
    );
    if (createdRoom != null && context.mounted) {
      Navigator.of(context).push(
        MaterialPageRoute(
          builder: (_) =>
              ChatRoomScreen(controller: controller, roomId: createdRoom.id),
        ),
      );
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(content: Text(s.t('새 그룹방이 생성되었습니다.', 'Group room created.'))),
      );
    }
  }

  /// Minimal horizontal filter pills for the warm-soft messenger mockup.
  /// Compact strip: the visual pill is ~30dp tall centered inside a 36dp
  /// transparent touch target; selected state uses the exact soft mint-teal
  /// pairing from the mockup.
  Widget _buildFilterPillStrip(
    BuildContext context,
    AppStrings s,
    bool isDark,
    List<(String, String, int)> options,
  ) {
    final activeFg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final inactiveFg = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    final activeBg = isDark
        ? AppColors.teal.withValues(alpha: 0.16)
        : const Color(0xFFE2F5F2);
    final inactiveBg = isDark
        ? Colors.white.withValues(alpha: 0.035)
        : Colors.black.withValues(alpha: 0.025);

    return SingleChildScrollView(
      key: const ValueKey('chats-filter-pill-strip'),
      scrollDirection: Axis.horizontal,
      padding: const EdgeInsets.symmetric(horizontal: 14),
      child: Row(
        children: [
          for (var i = 0; i < options.length; i++) ...[
            if (i > 0) const SizedBox(width: 5),
            () {
              final (value, label, count) = options[i];
              final selected = _filter == value;
              final displayLabel = value == 'unread' && count > 0
                  ? '$label $count'
                  : label;
              return Semantics(
                button: true,
                selected: selected,
                label: displayLabel,
                child: Material(
                  key: ValueKey('chats-filter-$value'),
                  type: MaterialType.transparency,
                  child: InkWell(
                    borderRadius: BorderRadius.circular(AppRadius.pill),
                    onTap: () => setState(() => _filter = value),
                    child: ConstrainedBox(
                      constraints: const BoxConstraints(
                        minWidth: 48,
                        minHeight: 36,
                      ),
                      child: Center(
                        child: AnimatedContainer(
                          duration: const Duration(milliseconds: 140),
                          curve: Curves.easeOutCubic,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 11,
                            vertical: 8,
                          ),
                          decoration: BoxDecoration(
                            color: selected ? activeBg : inactiveBg,
                            borderRadius: BorderRadius.circular(AppRadius.pill),
                            border: Border.all(
                              color: selected
                                  ? activeFg.withValues(
                                      alpha: isDark ? 0.30 : 0.18,
                                    )
                                  : (isDark
                                        ? AppColors.darkBorderSubtle
                                        : AppColors.lightBorder),
                              width: 0.8,
                            ),
                          ),
                          child: Text(
                            displayLabel,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            softWrap: false,
                            style: TextStyle(
                              fontSize: 12.5,
                              height: 1.1,
                              fontWeight: selected
                                  ? FontWeight.w800
                                  : FontWeight.w600,
                              letterSpacing: -0.1,
                              color: selected ? activeFg : inactiveFg,
                              fontFeatures: const [
                                FontFeature.tabularFigures(),
                              ],
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              );
            }(),
          ],
        ],
      ),
    );
  }

  String _avatarMonogram(String title) {
    final clean = title.trim();
    if (clean.isEmpty) return '?';
    final runes = clean.runes.toList();
    if (runes.length == 1) return String.fromCharCode(runes.first);
    final first = String.fromCharCode(runes.first);
    // Korean names (e.g. 도우미 -> 도우, 리서처 -> 리서) look super sharp with 2 chars
    if (runes.first >= 0xAC00 && runes.first <= 0xD7A3) {
      return String.fromCharCodes(runes.take(2));
    }
    return first.toUpperCase();
  }

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final s = AppStrings.of(context, controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    final mutedAlpha = isDark ? 0.72 : 0.68;

    final rawRoomIds = controller.allRoomIds;
    final baseRoomIds = List<String>.from(rawRoomIds)
      // The built-in 'all' broadcast room is retired from the mobile list:
      // only real rooms, 'history', direct chats, and the HubBot row render.
      // 'history' (전체 대화기록) and direct:hubbot (허브봇) stay intact.
      ..removeWhere((id) => id == 'all');
    if (rawRoomIds.isNotEmpty && !baseRoomIds.contains('history')) {
      baseRoomIds.insert(0, 'history');
    }

    final completedTaskRoomIds = <String>{
      for (final id in baseRoomIds)
        if (controller.isCompletedTaskRoom(id)) id,
      for (final id in controller.hiddenTaskRoomIds)
        if (controller.isCompletedTaskRoom(id)) id,
    };
    final hiddenCompletedRooms =
        completedTaskRoomIds.where(controller.isTaskRoomHidden).toList()
          ..sort();
    final visibleCompletedCount = completedTaskRoomIds
        .where((id) => !controller.isTaskRoomHidden(id))
        .length;
    // Completed task rooms are hidden from the main feed; a single compact
    // manage button (plus the long-press action sheet) surfaces them on demand.
    baseRoomIds.removeWhere(controller.isTaskRoomHidden);
    if (controller.hasHubBot) {
      final hubBotRoomId = _hubBotCanonicalRoomId;
      baseRoomIds.removeWhere(
        (id) =>
            _isHubBotRoomId(id) &&
            HubController.normalizeRoomId(id) != hubBotRoomId,
      );
      if (!baseRoomIds.contains(hubBotRoomId)) {
        // Keep the HubBot room right below the pinned system rows (the
        // retired 'all' row used to sit at index 0).
        final insertAt = baseRoomIds.length > 1 ? 1 : baseRoomIds.length;
        baseRoomIds.insert(insertAt, hubBotRoomId);
      }
    }
    final showCompletedManage =
        visibleCompletedCount > 0 ||
        hiddenCompletedRooms.isNotEmpty ||
        controller.autoHideCompletedTaskRooms;

    // Filter pill counts computed on the full room list (excluding folder
    // selection so counts stay informative).
    final needsYouTotal = baseRoomIds
        .where((id) => _matchesFilter(id, 'needs_you'))
        .length;
    final onlineTotal = baseRoomIds
        .where((id) => _matchesFilter(id, 'online'))
        .length;
    final groupsTotal = baseRoomIds
        .where((id) => _matchesFilter(id, 'groups'))
        .length;
    final tasksTotal = baseRoomIds
        .where((id) => _matchesFilter(id, 'tasks'))
        .length;

    final folders = _roomFolders.values.toSet().toList()..sort();
    final activeFolder =
        _selectedFolder != null && folders.contains(_selectedFolder)
        ? _selectedFolder
        : null;
    final showHubBotCard =
        controller.hasHubBot &&
        activeFolder == null &&
        (_filter == 'all' || _filter == 'needs_you' || _filter == 'online');

    final filteredRoomIds = baseRoomIds
        .where(
          (id) =>
              _matchesFilter(id, _filter) &&
              (activeFolder == null || _roomFolders[id] == activeFolder),
        )
        .toList();
    final displayRoomIds = showHubBotCard
        ? filteredRoomIds.where((id) => !_isHubBotRoomId(id)).toList()
        : filteredRoomIds;

    final pinnedRooms = <String>[];
    final userPinnedRooms = <String>[];
    final needsYouRooms = <String>[];
    final unreadRooms = <String>[];
    final quietRooms = <String>[];
    for (final id in displayRoomIds) {
      if (id == 'all' || id == 'history') {
        pinnedRooms.add(id);
      } else if (_userPinnedRooms.contains(id)) {
        userPinnedRooms.add(id);
      } else {
        final priority = _needsYouPriority(id);
        if (priority >= 2) {
          needsYouRooms.add(id);
        } else if (priority == 1) {
          unreadRooms.add(id);
        } else {
          quietRooms.add(id);
        }
      }
    }
    pinnedRooms.sort(
      (a, b) => a == 'all' ? -1 : (b == 'all' ? 1 : a.compareTo(b)),
    );
    userPinnedRooms.sort((a, b) {
      final pa = _needsYouPriority(a);
      final pb = _needsYouPriority(b);
      if (pa != pb) return pb.compareTo(pa);
      final ma = controller.latestMessageForRoom(a)?.id ?? 0;
      final mb = controller.latestMessageForRoom(b)?.id ?? 0;
      if (ma != mb) return mb.compareTo(ma);
      return a.compareTo(b);
    });
    needsYouRooms.sort((a, b) {
      final pa = _needsYouPriority(a);
      final pb = _needsYouPriority(b);
      if (pa != pb) return pb.compareTo(pa);
      final ma = controller.latestMessageForRoom(a)?.id ?? 0;
      final mb = controller.latestMessageForRoom(b)?.id ?? 0;
      if (ma != mb) return mb.compareTo(ma);
      return a.compareTo(b);
    });
    unreadRooms.sort((a, b) {
      final ua = controller.unreadCountForRoom(a);
      final ub = controller.unreadCountForRoom(b);
      if (ua != ub) return ub.compareTo(ua);
      final ma = controller.latestMessageForRoom(a)?.id ?? 0;
      final mb = controller.latestMessageForRoom(b)?.id ?? 0;
      if (ma != mb) return mb.compareTo(ma);
      return a.compareTo(b);
    });
    quietRooms.sort((a, b) {
      final ma = controller.latestMessageForRoom(a)?.id ?? 0;
      final mb = controller.latestMessageForRoom(b)?.id ?? 0;
      if (ma != mb) return mb.compareTo(ma);
      return a.compareTo(b);
    });

    final botPairRooms = (_filter == 'all' && activeFolder == null)
        ? controller.botToBotRooms
        : const <BotPairRoom>[];

    final pendingApprovals = controller.pendingApprovals;
    final unreadRoomIds = baseRoomIds
        .where((id) => id != 'history' && _unreadCountForAttentionRoom(id) > 0)
        .toList();
    final nextUnreadRoomId = _resolveNextUnreadRoomId(
      baseRoomIds,
      pendingApprovals,
    );
    final showUnreadActionStrip =
        nextUnreadRoomId != null &&
        (unreadRoomIds.isNotEmpty || pendingApprovals.isNotEmpty);

    // Skeleton/error chrome must stay compact enough for 360px layouts with
    // 1.3x text scale plus approvals, folders, and the unread action strip.
    final hasActiveFilter = _filter != 'all' || activeFolder != null;
    final hasNoHubRooms =
        controller.rooms.isEmpty &&
        controller.botPeers.isEmpty &&
        controller.messages.isEmpty;
    final showSkeleton =
        hasNoHubRooms &&
        !hasActiveFilter &&
        (controller.connectionState == HubConnectionState.connecting ||
            (!controller.initialized && controller.error == null));
    final showErrorCard =
        hasNoHubRooms &&
        !hasActiveFilter &&
        controller.error != null &&
        controller.connectionState != HubConnectionState.connecting;
    final totalUnreadCount = baseRoomIds.fold<int>(
      0,
      (total, id) => total + _unreadCountForAttentionRoom(id),
    );
    final attentionTotal = totalUnreadCount + pendingApprovals.length;
    final showPendingApprovalBanner =
        pendingApprovals.isNotEmpty &&
        (_filter == 'all' || _filter == 'needs_you');

    List<_ChatListEntry> roomRows(List<String> roomIds) => [
      for (final id in roomIds) _RoomEntry(id),
    ];

    final entries = <_ChatListEntry>[
      if (controller.outboxItems.isNotEmpty) const _OutboxBannerEntry(),
      if (showPendingApprovalBanner) const _ApprovalBannerEntry(),
      if (showHubBotCard) const _HubBotEntry(),
      if (pinnedRooms.isNotEmpty) _RoomGroupEntry(roomRows(pinnedRooms)),
      if (userPinnedRooms.isNotEmpty) ...[
        _SectionHeaderEntry(
          headerKey: const ValueKey('chats-pinned-header'),
          title: s.t('고정됨', 'Pinned'),
          count: userPinnedRooms.length,
          isAttention: false,
        ),
        _RoomGroupEntry(roomRows(userPinnedRooms)),
      ],
      if (needsYouRooms.isNotEmpty) ...[
        _SectionHeaderEntry(
          headerKey: const ValueKey('chats-needs-you-header'),
          title: s.t('확인 필요', 'Needs You'),
          count: needsYouRooms.length,
          isAttention: true,
        ),
        _RoomGroupEntry(roomRows(needsYouRooms)),
      ],
      if (unreadRooms.isNotEmpty) ...[
        _SectionHeaderEntry(
          headerKey: const ValueKey('chats-unread-header'),
          title: s.t('안 읽음', 'Unread'),
          count: unreadRooms.length,
          isAttention: false,
          isUnread: true,
        ),
        _RoomGroupEntry(roomRows(unreadRooms)),
      ],
      if (quietRooms.isNotEmpty) _RoomGroupEntry(roomRows(quietRooms)),
      if (botPairRooms.isNotEmpty) ...[
        _BotPairHeaderEntry(botPairRooms.length),
        _RoomGroupEntry([for (final pair in botPairRooms) _BotPairEntry(pair)]),
      ],
    ];

    final outboxItems = controller.outboxItems;
    final filterOptions = [
      (
        'all',
        s.t('전체 (${baseRoomIds.length})', 'All (${baseRoomIds.length})'),
        0,
      ),
      (
        'needs_you',
        s.t('확인 필요 ($needsYouTotal)', 'Needs You ($needsYouTotal)'),
        0,
      ),
      ('online', s.t('온라인 ($onlineTotal)', 'Online ($onlineTotal)'), 0),
      ('groups', s.t('그룹 ($groupsTotal)', 'Groups ($groupsTotal)'), 0),
      ('tasks', s.t('업무 ($tasksTotal)', 'Tasks ($tasksTotal)'), 0),
    ];

    return Scaffold(
      backgroundColor: isDark ? AppColors.darkBg : AppColors.lightBg,
      body: Builder(
        builder: (context) {
          return Column(
            children: [
              Padding(
                padding: const EdgeInsets.only(top: 3, bottom: 2),
                child: Row(
                  children: [
                    Expanded(
                      child: _buildFilterPillStrip(
                        context,
                        s,
                        isDark,
                        filterOptions,
                      ),
                    ),
                    if (showCompletedManage)
                      Padding(
                        padding: const EdgeInsets.only(left: 2, right: 12),
                        child: _buildCompletedManageButton(
                          context,
                          s,
                          isDark,
                          count:
                              visibleCompletedCount +
                              hiddenCompletedRooms.length,
                        ),
                      ),
                  ],
                ),
              ),
              if (folders.isNotEmpty)
                ConstrainedBox(
                  key: const ValueKey('chats-folder-chips-row'),
                  constraints: const BoxConstraints(minHeight: 52),
                  child: SingleChildScrollView(
                    scrollDirection: Axis.horizontal,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 14,
                      vertical: 2,
                    ),
                    child: Row(
                      children: [
                        Padding(
                          padding: const EdgeInsets.only(right: 6),
                          child: ChoiceChip(
                            key: const ValueKey('chats-folder-chip-all'),
                            visualDensity: VisualDensity.standard,
                            materialTapTargetSize: MaterialTapTargetSize.padded,
                            showCheckmark: false,
                            shape: const StadiumBorder(),
                            avatar: const KubaiDuoIcon(
                              KubaiIconName.folder,
                              size: 15,
                            ),
                            label: Text(
                              s.t('모든 폴더', 'All Folders'),
                              style: const TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                            selected: activeFolder == null,
                            onSelected: (_) =>
                                setState(() => _selectedFolder = null),
                          ),
                        ),
                        for (final folder in folders)
                          Padding(
                            padding: const EdgeInsets.only(right: 6),
                            child: ChoiceChip(
                              key: ValueKey('chats-folder-chip-$folder'),
                              visualDensity: VisualDensity.standard,
                              materialTapTargetSize:
                                  MaterialTapTargetSize.padded,
                              showCheckmark: false,
                              shape: const StadiumBorder(),
                              avatar: const KubaiDuoIcon(
                                KubaiIconName.folder,
                                size: 15,
                              ),
                              label: Text(
                                '$folder (${_roomFolders.values.where((v) => v == folder).length})',
                                style: const TextStyle(
                                  fontSize: 12,
                                  fontWeight: FontWeight.w600,
                                  fontFeatures: [FontFeature.tabularFigures()],
                                ),
                              ),
                              selected: activeFolder == folder,
                              onSelected: (_) => setState(
                                () => _selectedFolder = activeFolder == folder
                                    ? null
                                    : folder,
                              ),
                            ),
                          ),
                      ],
                    ),
                  ),
                ),
              if (showUnreadActionStrip)
                Padding(
                  key: const Key('chats-unread-action-strip'),
                  padding: const EdgeInsets.fromLTRB(14, 4, 14, 2),
                  child: Align(
                    alignment: Alignment.centerLeft,
                    child: Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        Semantics(
                          button: true,
                          label: s.t(
                            '다음 안 읽은 방으로 바로 이동: ${controller.roomTitle(nextUnreadRoomId)}',
                            'Jump to next unread room: ${controller.roomTitle(nextUnreadRoomId)}',
                          ),
                          child: Tooltip(
                            message: s.t(
                              '${controller.roomTitle(nextUnreadRoomId)} 바로 열기',
                              'Open ${controller.roomTitle(nextUnreadRoomId)}',
                            ),
                            child: FilledButton.tonalIcon(
                              key: const Key('chats-next-unread-btn'),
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
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 12,
                                  vertical: 8,
                                ),
                              ),
                              onPressed: () {
                                Navigator.of(context).push(
                                  MaterialPageRoute(
                                    builder: (_) => ChatRoomScreen(
                                      controller: controller,
                                      roomId: nextUnreadRoomId,
                                    ),
                                  ),
                                );
                              },
                              icon: const Icon(
                                Icons.mark_chat_unread_outlined,
                                size: 17,
                              ),
                              label: Text(
                                attentionTotal > 0
                                    ? s.t(
                                        '다음 안 읽은 방 ($attentionTotal)',
                                        'Next Unread ($attentionTotal)',
                                      )
                                    : s.t('다음 안 읽은 방', 'Next Unread'),
                                style: const TextStyle(
                                  fontSize: 12.5,
                                  fontWeight: FontWeight.w700,
                                  fontFeatures: [FontFeature.tabularFigures()],
                                ),
                              ),
                            ),
                          ),
                        ),
                        Semantics(
                          button: true,
                          label: s.t('모든 대화방 읽음 처리', 'Mark all rooms as read'),
                          child: Tooltip(
                            message: s.t(
                              '안 읽은 모든 대화방을 읽음 처리합니다',
                              'Mark all unread rooms as read',
                            ),
                            child: OutlinedButton.icon(
                              key: const Key('chats-mark-all-read-btn'),
                              style: OutlinedButton.styleFrom(
                                minimumSize: const Size(48, 48),
                                visualDensity: VisualDensity.standard,
                                tapTargetSize: MaterialTapTargetSize.padded,
                                foregroundColor: isDark
                                    ? AppColors.darkText
                                    : AppColors.lightText,
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 12,
                                  vertical: 8,
                                ),
                              ),
                              onPressed: () => _confirmMarkAllRead(
                                context,
                                s,
                                unreadRoomIds,
                              ),
                              icon: const Icon(
                                Icons.done_all_rounded,
                                size: 17,
                              ),
                              label: Text(
                                s.t('모두 읽음', 'Mark All Read'),
                                style: const TextStyle(
                                  fontSize: 12.5,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              Expanded(
                child: RefreshIndicator(
                  onRefresh: controller.refresh,
                  child: showSkeleton
                      ? _buildSkeletonList(context, isDark)
                      : showErrorCard
                      ? _buildErrorCard(context, cs, s, isDark, mutedAlpha)
                      : entries.isEmpty
                      ? ListView(
                          padding: const EdgeInsets.symmetric(horizontal: 20),
                          children: [
                            const SizedBox(height: 96),
                            Center(
                              child: Text(
                                hasActiveFilter
                                    ? s.t(
                                        '조건에 맞는 대화방이 없습니다.',
                                        'No chat rooms match your filters.',
                                      )
                                    : s.t(
                                        '연결된 대화방이 없습니다.',
                                        'No connected chat rooms.',
                                      ),
                                textAlign: TextAlign.center,
                                style: TextStyle(
                                  color: cs.onSurface.withValues(
                                    alpha: mutedAlpha,
                                  ),
                                ),
                              ),
                            ),
                            if (hasActiveFilter) ...[
                              const SizedBox(height: 14),
                              Center(
                                child: OutlinedButton.icon(
                                  key: const ValueKey(
                                    'chats-reset-filters-btn',
                                  ),
                                  style: OutlinedButton.styleFrom(
                                    minimumSize: const Size(48, 48),
                                    visualDensity: VisualDensity.standard,
                                    tapTargetSize: MaterialTapTargetSize.padded,
                                  ),
                                  onPressed: () {
                                    setState(() {
                                      _filter = 'all';
                                      _selectedFolder = null;
                                    });
                                  },
                                  icon: const Icon(
                                    Icons.filter_alt_off,
                                    size: 17,
                                  ),
                                  label: Text(s.t('필터 초기화', 'Reset filters')),
                                ),
                              ),
                            ],
                          ],
                        )
                      : ListView.separated(
                          padding: const EdgeInsets.fromLTRB(0, 4, 0, 88),
                          itemCount: entries.length,
                          separatorBuilder: (_, _) => const SizedBox(height: 3),
                          itemBuilder: (context, index) {
                            final entry = entries[index];
                            switch (entry) {
                              case _OutboxBannerEntry():
                                return _buildOutboxBanner(
                                  context,
                                  cs,
                                  s,
                                  isDark,
                                  amberFg,
                                  mutedAlpha,
                                  outboxItems,
                                );
                              case _ApprovalBannerEntry():
                                final approval = pendingApprovals.first;
                                final isMulti = pendingApprovals.length > 1;
                                final targetRoomId = controller
                                    .resolveApprovalRoomId(approval);
                                final bannerText = s.t(
                                  '승인 대기 ${pendingApprovals.length}건 · ${approval.requesterAlias}: ${approval.title}',
                                  '${pendingApprovals.length} pending approval(s) · ${approval.requesterAlias}: ${approval.title}',
                                );
                                return Padding(
                                  padding: const EdgeInsets.fromLTRB(
                                    12,
                                    6,
                                    12,
                                    4,
                                  ),
                                  child: Semantics(
                                    button: true,
                                    label: bannerText,
                                    child: Material(
                                      key: const ValueKey(
                                        'chats-pending-approvals-banner',
                                      ),
                                      color: Colors.transparent,
                                      child: InkWell(
                                        borderRadius: BorderRadius.circular(
                                          AppRadius.card,
                                        ),
                                        onTap: () {
                                          if (isMulti) {
                                            _showApprovalBatchTriageSheet(
                                              context,
                                            );
                                          } else {
                                            Navigator.of(context).push(
                                              MaterialPageRoute(
                                                builder: (_) => ChatRoomScreen(
                                                  controller: controller,
                                                  roomId: targetRoomId,
                                                  initialHighlightMessageId:
                                                      controller
                                                          .resolveApprovalJumpMessageId(
                                                            approval,
                                                          ),
                                                  initialApprovalId:
                                                      approval.id,
                                                ),
                                              ),
                                            );
                                          }
                                        },
                                        child: Container(
                                          padding: const EdgeInsets.symmetric(
                                            horizontal: 13,
                                            vertical: 8,
                                          ),
                                          decoration: BoxDecoration(
                                            color: AppColors.amber.withValues(
                                              alpha: 0.13,
                                            ),
                                            borderRadius: BorderRadius.circular(
                                              AppRadius.card,
                                            ),
                                            border: Border.all(
                                              color: AppColors.amber.withValues(
                                                alpha: 0.38,
                                              ),
                                            ),
                                          ),
                                          child: Column(
                                            crossAxisAlignment:
                                                CrossAxisAlignment.start,
                                            children: [
                                              Row(
                                                children: [
                                                  KubaiDuoIcon(
                                                    KubaiIconName.shield,
                                                    size: 19,
                                                    color: amberFg,
                                                    active: true,
                                                  ),
                                                  const SizedBox(width: 9),
                                                  Expanded(
                                                    child: Text(
                                                      bannerText,
                                                      maxLines: 1,
                                                      overflow:
                                                          TextOverflow.ellipsis,
                                                      style: const TextStyle(
                                                        fontSize: 12.8,
                                                        fontWeight:
                                                            FontWeight.w700,
                                                      ),
                                                    ),
                                                  ),
                                                  Icon(
                                                    Icons.chevron_right_rounded,
                                                    size: 20,
                                                    color: amberFg,
                                                  ),
                                                ],
                                              ),
                                              if (isMulti) ...[
                                                const SizedBox(height: 8),
                                                Wrap(
                                                  spacing: 8,
                                                  runSpacing: 6,
                                                  children: [
                                                    FilledButton.tonalIcon(
                                                      key: const ValueKey(
                                                        'chats-triage-all-approvals-btn',
                                                      ),
                                                      style:
                                                          FilledButton.styleFrom(
                                                            minimumSize:
                                                                const Size(
                                                                  48,
                                                                  48,
                                                                ),
                                                            visualDensity:
                                                                VisualDensity
                                                                    .standard,
                                                            foregroundColor:
                                                                amberFg,
                                                          ),
                                                      onPressed: () =>
                                                          _showApprovalBatchTriageSheet(
                                                            context,
                                                          ),
                                                      icon: const Icon(
                                                        Icons.checklist_rounded,
                                                        size: 17,
                                                      ),
                                                      label: Text(
                                                        s.t(
                                                          '전체 처리 (${pendingApprovals.length})',
                                                          'Triage All (${pendingApprovals.length})',
                                                        ),
                                                      ),
                                                    ),
                                                  ],
                                                ),
                                              ],
                                            ],
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                );
                              case _SectionHeaderEntry(
                                :final headerKey,
                                :final title,
                                :final count,
                                :final isAttention,
                                :final isUnread,
                              ):
                                final unreadAccent = isDark
                                    ? AppColors.chatUnreadDark
                                    : AppColors.chatUnreadLight;
                                final headerAccent = isAttention
                                    ? amberFg
                                    : isUnread
                                    ? unreadAccent
                                    : cs.onSurface.withValues(
                                        alpha: mutedAlpha,
                                      );
                                return Padding(
                                  key: headerKey,
                                  padding: EdgeInsets.fromLTRB(
                                    16,
                                    isUnread ? 4 : 6,
                                    16,
                                    isUnread ? 1 : 2,
                                  ),
                                  child: Row(
                                    children: [
                                      if (isAttention) ...[
                                        Icon(
                                          Icons.priority_high_rounded,
                                          size: 14,
                                          color: amberFg,
                                        ),
                                        const SizedBox(width: 5),
                                      ] else if (isUnread) ...[
                                        Icon(
                                          Icons.mark_chat_unread_outlined,
                                          size: 13,
                                          color: unreadAccent,
                                        ),
                                        const SizedBox(width: 5),
                                      ],
                                      Text(
                                        title,
                                        style: TextStyle(
                                          fontSize: 12,
                                          fontWeight: FontWeight.w700,
                                          letterSpacing: -0.1,
                                          color: headerAccent,
                                        ),
                                      ),
                                      const SizedBox(width: 6),
                                      Container(
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: 6,
                                          vertical: 1,
                                        ),
                                        decoration: BoxDecoration(
                                          color:
                                              (isAttention
                                                      ? AppColors.amber
                                                      : isUnread
                                                      ? unreadAccent
                                                      : cs.onSurface)
                                                  .withValues(alpha: 0.14),
                                          borderRadius: BorderRadius.circular(
                                            AppRadius.pill,
                                          ),
                                        ),
                                        child: Text(
                                          '$count',
                                          style: TextStyle(
                                            fontSize: 10.5,
                                            fontWeight: FontWeight.w700,
                                            color: headerAccent,
                                          ),
                                        ),
                                      ),
                                    ],
                                  ),
                                );
                              case _BotPairHeaderEntry(:final count):
                                final violetFg = isDark
                                    ? AppColors.violet
                                    : AppColors.violetLightText;
                                return Container(
                                  margin: EdgeInsets.only(
                                    top: filteredRoomIds.isNotEmpty ? 8 : 0,
                                  ),
                                  padding: const EdgeInsets.fromLTRB(
                                    16,
                                    10,
                                    16,
                                    6,
                                  ),
                                  decoration: BoxDecoration(
                                    border: Border(
                                      top: BorderSide(
                                        color: isDark
                                            ? AppColors.darkBorder
                                            : const Color(0xFFE2E8F0),
                                        width: 0.8,
                                      ),
                                    ),
                                  ),
                                  child: Row(
                                    children: [
                                      Icon(
                                        Icons.swap_horiz_rounded,
                                        size: 15,
                                        color: violetFg,
                                      ),
                                      const SizedBox(width: 6),
                                      Text(
                                        s.t('봇끼리 대화', 'Bot-to-Bot Chats'),
                                        style: TextStyle(
                                          fontSize: 12,
                                          fontWeight: FontWeight.w700,
                                          letterSpacing: -0.1,
                                          color: cs.onSurface.withValues(
                                            alpha: mutedAlpha,
                                          ),
                                        ),
                                      ),
                                      const SizedBox(width: 6),
                                      Container(
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: 6,
                                          vertical: 1,
                                        ),
                                        decoration: BoxDecoration(
                                          color: AppColors.violet.withValues(
                                            alpha: 0.14,
                                          ),
                                          borderRadius: BorderRadius.circular(
                                            AppRadius.pill,
                                          ),
                                        ),
                                        child: Text(
                                          '$count',
                                          style: TextStyle(
                                            fontSize: 10.5,
                                            fontWeight: FontWeight.w700,
                                            color: violetFg,
                                          ),
                                        ),
                                      ),
                                    ],
                                  ),
                                );
                              case _HubBotEntry():
                                return _buildHubBotRow(
                                  context,
                                  cs,
                                  s,
                                  isDark,
                                  mutedAlpha,
                                );
                              case _RoomGroupEntry(:final rows):
                                return _buildRoomGroup(
                                  context,
                                  cs,
                                  s,
                                  isDark,
                                  amberFg,
                                  mutedAlpha,
                                  rows,
                                );
                              case _BotPairEntry(:final pair):
                                return _buildBotPairRow(
                                  context,
                                  cs,
                                  s,
                                  isDark,
                                  mutedAlpha,
                                  pair,
                                );
                              case _RoomEntry(:final roomId):
                                return _buildRoomRow(
                                  context,
                                  cs,
                                  s,
                                  isDark,
                                  amberFg,
                                  mutedAlpha,
                                  roomId,
                                );
                            }
                          },
                        ),
                ),
              ),
            ],
          );
        },
      ),
      floatingActionButton: FloatingActionButton.extended(
        heroTag: 'chats-new-group-fab',
        onPressed: () => _showCreateGroupDialog(context),
        icon: const Icon(Icons.group_add_outlined, size: 20),
        label: Text(s.t('새 그룹방', 'New Group')),
      ),
    );
  }

  Widget _buildSkeletonList(BuildContext context, bool isDark) {
    final baseColor = isDark
        ? Colors.white.withValues(alpha: 0.08)
        : const Color(0xFFE2E8F0);
    final softColor = isDark
        ? Colors.white.withValues(alpha: 0.05)
        : const Color(0xFFF1F5F9);
    return ListView.separated(
      key: const ValueKey('chats-skeleton-list'),
      padding: const EdgeInsets.fromLTRB(16, 12, 16, 88),
      itemCount: 5,
      separatorBuilder: (_, _) => const SizedBox(height: 16),
      itemBuilder: (context, index) => Row(
        children: [
          Container(
            width: 50,
            height: 50,
            decoration: BoxDecoration(
              color: baseColor,
              borderRadius: BorderRadius.circular(16),
            ),
          ),
          const SizedBox(width: 13),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      flex: 3,
                      child: Container(
                        height: 14,
                        decoration: BoxDecoration(
                          color: baseColor,
                          borderRadius: BorderRadius.circular(AppRadius.xs),
                        ),
                      ),
                    ),
                    const SizedBox(width: 24),
                    Container(
                      width: 42,
                      height: 11,
                      decoration: BoxDecoration(
                        color: softColor,
                        borderRadius: BorderRadius.circular(AppRadius.xs),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Container(
                  height: 12,
                  width: double.infinity,
                  decoration: BoxDecoration(
                    color: softColor,
                    borderRadius: BorderRadius.circular(AppRadius.xs),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildOutboxBanner(
    BuildContext context,
    ColorScheme cs,
    AppStrings s,
    bool isDark,
    Color amberFg,
    double mutedAlpha,
    List<OutboxItem> outboxItems,
  ) {
    if (outboxItems.isEmpty) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.fromLTRB(12, 6, 12, 4),
      child: Container(
        key: const ValueKey('chats-outbox-banner'),
        padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
        decoration: BoxDecoration(
          color: AppColors.amber.withValues(alpha: isDark ? 0.14 : 0.12),
          borderRadius: BorderRadius.circular(AppRadius.card),
          border: Border.all(color: AppColors.amber.withValues(alpha: 0.42)),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(Icons.outbox_rounded, size: 18, color: amberFg),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    s.t(
                      '오프라인 전송 대기열 (${outboxItems.length}건)',
                      'Offline Outbox (${outboxItems.length} queued)',
                    ),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w700,
                      fontFeatures: const [FontFeature.tabularFigures()],
                      color: amberFg,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 3),
            Text(
              '${controller.roomTitle(outboxItems.first.roomId)}: ${outboxItems.first.text}',
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12,
                color: cs.onSurface.withValues(alpha: mutedAlpha),
              ),
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                Semantics(
                  button: true,
                  label: s.t('대기 메시지 모두 재전송', 'Retry all queued messages'),
                  child: Tooltip(
                    message: s.t('대기열 모두 전송', 'Flush offline outbox'),
                    child: FilledButton.tonalIcon(
                      key: const ValueKey('chats-outbox-retry-all-btn'),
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
                      ),
                      onPressed: controller.flushingOutbox
                          ? null
                          : () async {
                              if (controller.connectionState ==
                                  HubConnectionState.live) {
                                await controller.flushOutbox();
                              } else {
                                await controller.reconnect();
                              }
                            },
                      icon: const Icon(Icons.send_rounded, size: 17),
                      label: Text(
                        controller.flushingOutbox
                            ? s.t('전송 중…', 'Retrying…')
                            : s.t('모두 재시도', 'Retry All'),
                      ),
                    ),
                  ),
                ),
                Semantics(
                  button: true,
                  label: s.t('대기열 상세 보기', 'Manage queued messages'),
                  child: OutlinedButton.icon(
                    key: const ValueKey('chats-outbox-manage-btn'),
                    style: OutlinedButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    onPressed: () => _showOutboxSheet(context),
                    icon: const Icon(Icons.list_alt_rounded, size: 17),
                    label: Text(s.t('대기열 보기', 'Inspect')),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildErrorCard(
    BuildContext context,
    ColorScheme cs,
    AppStrings s,
    bool isDark,
    double mutedAlpha,
  ) {
    final roseFg = isDark ? AppColors.rose : AppColors.roseLightText;
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    return ListView(
      padding: const EdgeInsets.fromLTRB(16, 24, 16, 88),
      children: [
        if (controller.outboxItems.isNotEmpty) ...[
          _buildOutboxBanner(
            context,
            cs,
            s,
            isDark,
            amberFg,
            mutedAlpha,
            controller.outboxItems,
          ),
          const SizedBox(height: 12),
        ],
        Card(
          key: const ValueKey('chats-error-card'),
          child: Padding(
            padding: const EdgeInsets.all(18),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.cloud_off_rounded, size: 34, color: roseFg),
                const SizedBox(height: 10),
                Text(
                  s.t('대화방을 불러오지 못했습니다', 'Could not load chat rooms'),
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                    color: roseFg,
                  ),
                ),
                const SizedBox(height: 6),
                Text(
                  controller.error ?? '',
                  maxLines: 4,
                  overflow: TextOverflow.ellipsis,
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 12.5,
                    color: cs.onSurface.withValues(alpha: mutedAlpha),
                  ),
                ),
                const SizedBox(height: 14),
                Semantics(
                  button: true,
                  label: s.t('다시 시도', 'Retry connection'),
                  child: Tooltip(
                    message: s.t('허브에 다시 연결', 'Reconnect to hub'),
                    child: FilledButton.icon(
                      key: const ValueKey('chats-error-retry-btn'),
                      style: FilledButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        visualDensity: VisualDensity.standard,
                        tapTargetSize: MaterialTapTargetSize.padded,
                      ),
                      onPressed: () => controller.connectActiveHub(),
                      icon: const Icon(Icons.refresh_rounded, size: 18),
                      label: Text(s.t('다시 시도', 'Retry')),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }

  /// Renders one cohesive run of chat rows as a warm-soft grouped card.
  /// Rows stay borderless inside; only hairline dividers (indented past the
  /// avatar column) separate them, matching the approved mobile mockup.
  Widget _buildRoomGroup(
    BuildContext context,
    ColorScheme cs,
    AppStrings s,
    bool isDark,
    Color amberFg,
    double mutedAlpha,
    List<_ChatListEntry> rows,
  ) {
    final children = <Widget>[];
    for (var i = 0; i < rows.length; i++) {
      if (i > 0) {
        children.add(
          Divider(
            height: 0.6,
            thickness: 0.6,
            indent: 79,
            endIndent: 16,
            color: isDark
                ? AppColors.darkBorderSubtle
                : const Color(0xFFE9EEF3),
          ),
        );
      }
      final row = rows[i];
      children.add(switch (row) {
        _RoomEntry(:final roomId) => _buildRoomRow(
          context,
          cs,
          s,
          isDark,
          amberFg,
          mutedAlpha,
          roomId,
        ),
        _BotPairEntry(:final pair) => _buildBotPairRow(
          context,
          cs,
          s,
          isDark,
          mutedAlpha,
          pair,
        ),
        _ => const SizedBox.shrink(),
      });
    }

    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 3),
      child: Container(
        decoration: _warmSoftCardDecoration(isDark),
        clipBehavior: Clip.antiAlias,
        child: Material(
          type: MaterialType.transparency,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: children,
          ),
        ),
      ),
    );
  }

  Widget _buildHubBotRow(
    BuildContext context,
    ColorScheme cs,
    AppStrings s,
    bool isDark,
    double mutedAlpha,
  ) {
    final hubbot = controller.hubbot;
    if (hubbot == null) return const SizedBox.shrink();
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final isWorking = hubbot.isWorking;
    final hubBotUnreadCount = _unreadCountForAttentionRoom(
      _hubBotCanonicalRoomId,
    );
    final hubBotAttentionCount = _hubBotAttentionCount;
    final workingColor = isDark ? AppColors.cyan : AppColors.cyanLightText;
    final activityDetail = hubbot.activityDetail.trim();
    final badgeLabel = hubbot.isAutonomous
        ? s.t('AI 자율', 'AI Autonomous')
        : s.t('기본 모드', 'Built-in');
    final rawPreview = (hubbot.lastMessage?.text.trim().isNotEmpty ?? false)
        ? hubbot.lastMessage!.text.trim()
        : (hubbot.summary.trim().isNotEmpty
              ? hubbot.summary.trim()
              : s.t(
                  '내 봇·업무·설정을 안내하는 기본 내장 AI',
                  'Built-in AI guide for bots, tasks & settings',
                ));
    final preview = isWorking
        ? '${s.t('입력 중…', 'Typing…')}${activityDetail.isNotEmpty ? ' · $activityDetail' : ''}'
        : rawPreview;
    final attentionPill = hubBotAttentionCount == 0
        ? null
        : Container(
            key: const ValueKey('chats-hubbot-needs-you-pill'),
            padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
            decoration: BoxDecoration(
              color: AppColors.amber.withValues(alpha: 0.16),
              borderRadius: BorderRadius.circular(AppRadius.pill),
            ),
            child: Text(
              s.t('확인 $hubBotAttentionCount', 'Check $hubBotAttentionCount'),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 10.5,
                fontWeight: FontWeight.w700,
                color: isDark ? AppColors.amber : const Color(0xFF8A5A00),
              ),
            ),
          );
    return Semantics(
      button: true,
      label: s.t('허브봇, $badgeLabel, $preview', 'HubBot, $badgeLabel, $preview'),
      child: InkWell(
        key: const ValueKey('chats-hubbot-row'),
        onTap: () {
          Navigator.of(context).push(
            MaterialPageRoute(
              builder: (_) => ChatRoomScreen(
                controller: controller,
                roomId: hubbot.roomId.trim().isNotEmpty
                    ? hubbot.roomId.trim()
                    : 'direct:hubbot',
              ),
            ),
          );
        },
        // Track M2: long-pressing the HubBot card opens the same quick
        // actions sheet as regular rooms, so 알림 끄기/켜기 lives here too.
        onLongPress: () =>
            _showRoomQuickActionsSheet(context, _hubBotCanonicalRoomId),
        child: Container(
          key: const ValueKey('chats-hubbot-card'),
          margin: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 9),
          decoration:
              _warmSoftCardDecoration(
                isDark,
                gradient: LinearGradient(
                  begin: Alignment.topLeft,
                  end: Alignment.bottomRight,
                  colors: isDark
                      ? const [Color(0xFF1B1B1F), Color(0xFF16302D)]
                      : const [Color(0xFFFFFFFF), Color(0xFFEFF9F5)],
                ),
              ).copyWith(
                border: Border.all(
                  color: accent.withValues(alpha: isDark ? 0.24 : 0.16),
                  width: 0.8,
                ),
              ),
          child: Row(
            children: [
              Stack(
                clipBehavior: Clip.none,
                children: [
                  Container(
                    width: 50,
                    height: 50,
                    decoration: BoxDecoration(
                      gradient: LinearGradient(
                        begin: Alignment.topLeft,
                        end: Alignment.bottomRight,
                        colors: isDark
                            ? const [Color(0xFF173B37), Color(0xFF102623)]
                            : const [Color(0xFFE2F5F2), Color(0xFFFFFFFF)],
                      ),
                      borderRadius: BorderRadius.circular(16),
                      border: Border.all(
                        color: accent.withValues(alpha: isDark ? 0.22 : 0.14),
                        width: 0.8,
                      ),
                    ),
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(16),
                      child: BotAvatarWidget(
                        key: const ValueKey('chats-hubbot-avatar'),
                        peerId: 'hubbot',
                        characterOverride: hubbotCharacterOverride(
                          hubbot.avatarId,
                        ),
                        colorOverride: hubbotColorOverride(hubbot.avatarColor),
                        size: 50,
                        isOffline: !hubbot.online,
                        slimeState: resolveBotSlimeState(
                          status: hubbot.online ? hubbot.status : 'offline',
                          activity: hubbot.activity,
                          isBusy: hubbot.isWorking,
                        ),
                        semanticLabel: s.t('허브봇 아바타', 'HubBot avatar'),
                        animate: false,
                      ),
                    ),
                  ),
                  Positioned(
                    right: -2,
                    bottom: -2,
                    child: Container(
                      width: 14,
                      height: 14,
                      decoration: BoxDecoration(
                        color: hubbot.isWorking
                            ? AppColors.cyan
                            : (hubbot.online
                                  ? AppColors.emerald
                                  : (isDark
                                        ? AppColors.darkChrome
                                        : Colors.white)),
                        shape: BoxShape.circle,
                        border: Border.all(
                          color: isDark ? AppColors.darkChrome : Colors.white,
                          width: 2.4,
                        ),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(width: 13),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Wrap(
                      spacing: 6,
                      runSpacing: 2,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        Text(
                          s.t('허브봇', 'HubBot'),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontWeight: FontWeight.w700,
                            fontSize: 15,
                            letterSpacing: -0.2,
                          ),
                        ),
                        Container(
                          key: const ValueKey('chats-hubbot-mode-badge'),
                          padding: const EdgeInsets.symmetric(
                            horizontal: 6,
                            vertical: 2,
                          ),
                          decoration: BoxDecoration(
                            color: accent.withValues(alpha: 0.14),
                            borderRadius: BorderRadius.circular(AppRadius.pill),
                          ),
                          child: Text(
                            badgeLabel,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 10.5,
                              fontWeight: FontWeight.w700,
                              color: accent,
                            ),
                          ),
                        ),
                        if (isWorking)
                          Container(
                            key: const ValueKey('hubbot-working-badge'),
                            padding: const EdgeInsets.symmetric(
                              horizontal: 6,
                              vertical: 2,
                            ),
                            decoration: BoxDecoration(
                              color: workingColor.withValues(alpha: 0.16),
                              borderRadius: BorderRadius.circular(
                                AppRadius.pill,
                              ),
                            ),
                            child: Text(
                              s.t('작업 중', 'Working'),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 10.5,
                                fontWeight: FontWeight.w700,
                                color: workingColor,
                              ),
                            ),
                          ),
                      ],
                    ),
                    const SizedBox(height: 3),
                    if (isWorking)
                      Row(
                        key: const ValueKey('chats-hubbot-typing-preview'),
                        children: [
                          if (attentionPill != null) ...[
                            attentionPill,
                            const SizedBox(width: 6),
                          ],
                          TypingDots(color: workingColor, size: 4),
                          const SizedBox(width: 6),
                          Expanded(
                            child: Text(
                              preview,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 12.5,
                                height: 1.3,
                                fontWeight: FontWeight.w600,
                                color: workingColor,
                              ),
                            ),
                          ),
                        ],
                      )
                    else
                      Row(
                        children: [
                          if (attentionPill != null) ...[
                            attentionPill,
                            const SizedBox(width: 6),
                          ],
                          Expanded(
                            child: Text(
                              preview,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 12.5,
                                height: 1.3,
                                color: cs.onSurface.withValues(
                                  alpha: mutedAlpha,
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              if (hubBotUnreadCount > 0)
                Padding(
                  padding: const EdgeInsets.only(right: 6),
                  child: Container(
                    key: const ValueKey('chats-hubbot-unread-badge'),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 7,
                      vertical: 2,
                    ),
                    decoration: BoxDecoration(
                      color: accent,
                      borderRadius: BorderRadius.circular(AppRadius.pill),
                    ),
                    child: Text(
                      hubBotUnreadCount > 99 ? '99+' : '$hubBotUnreadCount',
                      style: TextStyle(
                        color: isDark ? AppColors.darkOnTeal : Colors.white,
                        fontSize: 10.5,
                        fontWeight: FontWeight.w700,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  ),
                ),
              Icon(
                Icons.chevron_right_rounded,
                size: 20,
                color: cs.onSurface.withValues(alpha: mutedAlpha),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildBotPairRow(
    BuildContext context,
    ColorScheme cs,
    AppStrings s,
    bool isDark,
    double mutedAlpha,
    BotPairRoom pair,
  ) {
    final latest = pair.latestMessage;
    final title = controller.roomTitle(pair.id);
    final peerA = controller.peerById(pair.peerAId);
    final peerB = controller.peerById(pair.peerBId);
    final bothOffline = (peerA?.isOnline != true) && (peerB?.isOnline != true);
    final senderPrefix = '${controller.senderLabelFor(latest)}: ';
    final preview = latest.text.trim().isNotEmpty
        ? '$senderPrefix${latest.text.trim()}'
        : '$senderPrefix${s.t('📎 첨부파일 ${latest.attachments.length}개', '📎 ${latest.attachments.length} attachment(s)')}';
    return Semantics(
      button: true,
      label: '$title, $preview',
      child: InkWell(
        key: ValueKey('peer-room-${pair.id}'),
        onTap: () {
          Navigator.of(context).push(
            MaterialPageRoute(
              builder: (_) =>
                  ChatRoomScreen(controller: controller, roomId: pair.id),
            ),
          );
        },
        child: Opacity(
          opacity: bothOffline ? 0.60 : 1.0,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 11),
            child: Row(
              children: [
                _buildBotPairAvatar(pair.peerAId, pair.peerBId, isDark),
                const SizedBox(width: 13),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Text(
                              title,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(
                                fontWeight: FontWeight.w700,
                                fontSize: 15,
                                letterSpacing: -0.2,
                              ),
                            ),
                          ),
                          const SizedBox(width: 8),
                          Text(
                            _formatTime(latest.sentAt, s),
                            style: TextStyle(
                              fontSize: 11,
                              color: cs.onSurface.withValues(alpha: mutedAlpha),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 4),
                      Text(
                        preview,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 12.8,
                          height: 1.32,
                          color: cs.onSurface.withValues(alpha: mutedAlpha),
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  /// Single compact cleanup affordance that replaces the old always-expanded
  /// `완료 숨기기 / 완료 자동숨김 / 숨긴 완료방` chrome above the chat list.
  Widget _buildCompletedManageButton(
    BuildContext context,
    AppStrings s,
    bool isDark, {
    required int count,
  }) {
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final label = s.t('완료된 업무방 정리', 'Manage completed task rooms');
    return Semantics(
      button: true,
      label: label,
      child: Tooltip(
        message: label,
        child: Material(
          color: Colors.transparent,
          child: InkWell(
            key: const ValueKey('chats-completed-manage-btn'),
            borderRadius: BorderRadius.circular(AppRadius.md),
            onTap: () => unawaited(_showCompletedTaskManageSheet(context)),
            child: Container(
              height: 32,
              padding: EdgeInsets.symmetric(horizontal: count > 0 ? 8 : 7),
              decoration: BoxDecoration(
                color: isDark ? AppColors.darkPanel : AppColors.lightBg,
                borderRadius: BorderRadius.circular(AppRadius.md),
                border: Border.all(
                  color: isDark
                      ? AppColors.darkBorderSubtle
                      : AppColors.lightBorder,
                  width: 0.8,
                ),
              ),
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  KubaiDuoIcon(
                    KubaiIconName.tune,
                    size: 16,
                    color: isDark
                        ? AppColors.darkSoft
                        : AppColors.slateLightText,
                  ),
                  if (count > 0) ...[
                    const SizedBox(width: 4),
                    Text(
                      '$count',
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w700,
                        color: accent,
                        fontFeatures: const [FontFeature.tabularFigures()],
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildRoomRow(
    BuildContext context,
    ColorScheme cs,
    AppStrings s,
    bool isDark,
    Color amberFg,
    double mutedAlpha,
    String roomId,
  ) {
    final isTaskTopic = roomId.startsWith('task:');
    final rawTitle = controller.roomTitle(roomId);
    // The purple assignment avatar already identifies task topic rooms, so the
    // duplicated `📋` prefix is stripped to give the title more width.
    final strippedTitle = isTaskTopic
        ? rawTitle.replaceFirst(RegExp(r'^📋\s*'), '').trim()
        : rawTitle;
    final title = strippedTitle.isEmpty ? rawTitle : strippedTitle;
    final memberCount = controller.roomMemberCount(roomId);
    final latest = controller.latestMessageForRoom(roomId);
    final unread = controller.unreadCountForRoom(roomId);
    final typing = controller.typingPeersForRoom(roomId);

    final isAll = roomId == 'all';
    final isHistory = roomId == 'history';
    final isDirect = roomId.startsWith('direct:');
    final isCompletedTask = controller.isCompletedTaskRoom(roomId);
    final peer = isDirect ? controller.peerById(roomId.substring(7)) : null;
    final roomInfo = (!isDirect && !isAll && !isHistory)
        ? controller.roomById(roomId)
        : null;
    final isBotRelayGroup = roomInfo?.botRelay == true;

    final accent = isAll
        ? AppColors.teal
        : isHistory
        ? AppColors.amber
        : isTaskTopic
        ? const Color(0xFF4F46E5)
        : isDirect
        ? AppColors.avatarColorFor(peer?.id ?? roomId)
        : AppColors.cyan;

    final String? latestSenderPrefix =
        (!isDirect &&
            !isHistory &&
            latest != null &&
            !controller.isMySender(latest.fromId))
        ? '${controller.senderLabelFor(latest)}: '
        : null;

    final preview = isHistory
        ? s.t(
            '모든 대화방 통합 기록 (읽기 전용)',
            'Unified feed across all rooms (read-only)',
          )
        : latest != null
        ? (latest.text.trim().isNotEmpty
              ? '${latestSenderPrefix ?? ''}${latest.text.trim()}'
              : '${latestSenderPrefix ?? ''}${s.t('📎 첨부파일 ${latest.attachments.length}개', '📎 ${latest.attachments.length} attachment(s)')}')
        : (isAll
              ? s.t(
                  '온라인 봇 ${controller.onlineBots.length}명에게 동시 전달',
                  'Broadcast to ${controller.onlineBots.length} online bot(s)',
                )
              : isDirect
              ? (peer?.muted == true
                    ? s.t('⏸ 일시정지됨 · 송수신 차단', '⏸ Paused · Messaging blocked')
                    : peer?.summary.isNotEmpty == true
                    ? peer!.summary
                    : peer?.isOnline == true
                    ? s.t('온라인 · 1:1 대화 가능', 'Online · Ready for 1:1 chat')
                    : s.t('오프라인 · 메시지 큐 대기', 'Offline · Queued for delivery'))
              : isTaskTopic
              ? s.t('업무 주제방 · 대화를 시작해 보세요', 'Task topic · Start a conversation')
              : s.t('초대된 그룹 대화방', 'Group chat room'));

    Widget? typingPreview;
    if (typing.isNotEmpty) {
      final first = typing.first;
      final phaseColor = switch (first.phase) {
        'waiting' || 'queued' => amberFg,
        'working' => isDark ? AppColors.cyan : AppColors.cyanLightText,
        _ => isDark ? AppColors.teal : AppColors.lightTeal,
      };
      final typingText = isDirect
          ? switch (first.phase) {
              'waiting' => s.t('승인 대기 중…', 'Awaiting approval…'),
              'queued' => s.t('메시지 전달 중…', 'Delivering message…'),
              _ => s.t('답변 입력 중…', 'Typing…'),
            }
          : (typing.length == 1
                ? s.t('${first.name} 입력 중…', '${first.name} is typing…')
                : s.t(
                    '${first.name} 외 ${typing.length - 1}명 입력 중…',
                    '${first.name} +${typing.length - 1} typing…',
                  ));
      typingPreview = Row(
        children: [
          TypingDots(color: phaseColor, size: 4),
          const SizedBox(width: 6),
          Expanded(
            child: Text(
              typingText,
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
      );
    }

    final isOfflinePeer = peer != null && !peer.isOnline;
    final taskStatus = isTaskTopic
        ? (controller.taskForRoom(roomId)?.status.trim().toLowerCase() ?? '')
        : '';
    final String? badgeLabel;
    final Color badgeColor;
    if (peer != null) {
      if (peer.muted) {
        badgeLabel = s.t('일시정지', 'PAUSED');
        badgeColor = isDark ? AppColors.rose : AppColors.roseLightText;
      } else if (!peer.isOnline) {
        badgeLabel = s.t('오프라인', 'OFFLINE');
        badgeColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
      } else if (peer.isWaiting) {
        badgeLabel = s.t('승인대기', 'WAITING');
        badgeColor = amberFg;
      } else if (peer.isWorking) {
        badgeLabel = s.t('작업중', 'WORKING');
        badgeColor = isDark ? AppColors.cyan : AppColors.cyanLightText;
      } else {
        badgeLabel = null;
        badgeColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
      }
    } else if (isTaskTopic) {
      // Compact one-word status pill: the purple assignment avatar already
      // marks the room, so no clipboard icon is repeated inside the chip.
      switch (taskStatus) {
        case 'review':
          badgeLabel = s.t('확인 대기', 'Review');
          badgeColor = amberFg;
        case 'done' || 'completed':
          badgeLabel = s.t('완료', 'Done');
          badgeColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
        case 'in_progress':
          badgeLabel = s.t('진행 중', 'In progress');
          badgeColor = isDark ? AppColors.cyan : AppColors.cyanLightText;
        case 'queued':
          badgeLabel = s.t('대기', 'Queued');
          badgeColor = isDark ? AppColors.violet : AppColors.violetLightText;
        default:
          badgeLabel = null;
          badgeColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
      }
    } else if (isBotRelayGroup) {
      badgeLabel = s.t('봇 단톡', 'Bot Group');
      badgeColor = isDark ? AppColors.violet : AppColors.violetLightText;
    } else {
      badgeLabel = null;
      badgeColor = isDark ? AppColors.darkSoft : AppColors.slateLightText;
    }
    final List<Color> avatarGrad = isOfflinePeer
        ? (isDark
              ? const [Color(0xFF475569), Color(0xFF334155)]
              : const [Color(0xFFCBD5E1), Color(0xFF94A3B8)])
        : [accent, Color.lerp(accent, Colors.black, 0.16)!];

    final isUserPinned =
        !isAll && !isHistory && _userPinnedRooms.contains(roomId);
    final pendingRoomApprovals = (isAll || isHistory)
        ? const <HumanApproval>[]
        : controller.pendingApprovalsForRoom(roomId);
    final firstPendingApproval = pendingRoomApprovals.isEmpty
        ? null
        : pendingRoomApprovals.first;
    final assignedFolder = (!isAll && !isHistory) ? _roomFolders[roomId] : null;
    final pinColor = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final unreadAccent = isDark
        ? AppColors.chatUnreadDark
        : AppColors.chatUnreadLight;
    final awaitingBotCount = (isAll || isHistory)
        ? 0
        : controller.botAwaitingCountForRoom(roomId);
    final needsYouAttention =
        !(isAll || isHistory) && _needsYouPriority(roomId) >= 2;
    final semanticsParts = <String>[
      title,
      if (isUserPinned) s.t('고정됨', 'Pinned'),
      if (assignedFolder != null)
        s.t('폴더 $assignedFolder', 'Folder $assignedFolder'),
      ?badgeLabel,
      if (needsYouAttention) s.t('확인 필요', 'Needs you'),
      if (awaitingBotCount > 0)
        s.t('봇 답장 대기 $awaitingBotCount건', 'Awaiting bot $awaitingBotCount'),
      if (unread > 0) s.t('읽지 않은 메시지 $unread건', '$unread unread'),
      preview,
    ];

    final rowWidget = Semantics(
      button: true,
      label: semanticsParts.join(', '),
      child: InkWell(
        key: isTaskTopic
            ? ValueKey('task-topic-row-$roomId')
            : ValueKey('chat-room-row-$roomId'),
        onTap: () {
          Navigator.of(context).push(
            MaterialPageRoute(
              builder: (_) => ChatRoomScreen(
                controller: controller,
                roomId: roomId,
                initialHighlightMessageId: firstPendingApproval == null
                    ? null
                    : controller.resolveApprovalJumpMessageId(
                        firstPendingApproval,
                      ),
                initialApprovalId: firstPendingApproval?.id,
              ),
            ),
          );
        },
        onLongPress: (isAll || isHistory)
            ? null
            : () => _showRoomQuickActionsSheet(context, roomId),
        child: Ink(
          // Borderless high-density messenger row. Unread rows keep only a
          // subtle teal-mint tint; the crisp unread pill carries the count.
          decoration: unread > 0
              ? BoxDecoration(
                  color: unreadAccent.withValues(alpha: isDark ? 0.09 : 0.055),
                )
              : null,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 8),
            child: Row(
              children: [
                Opacity(
                  opacity: isOfflinePeer ? 0.56 : 1.0,
                  child: Stack(
                    clipBehavior: Clip.none,
                    children: [
                      if (!isDirect && !isAll && !isHistory && !isTaskTopic)
                        _buildGroupMosaicAvatar(roomId, isDark, accent)
                      else if (isDirect && peer != null && !peer.isHuman)
                        BotAvatarWidget(
                          key: ValueKey('chat-tile-avatar-${peer.id}'),
                          peer: peer,
                          size: 50,
                          isOffline: isOfflinePeer,
                          slimeState: resolveBotSlimeState(
                            status: isOfflinePeer ? 'offline' : peer.status,
                            activity: peer.activity,
                            isBusy: peer.isWorking,
                          ),
                          // Static list-row avatar: only actively working
                          // bots drive the continuous slime ticker.
                          animate: isBotActivelyEngaged(
                            activity: peer.activity,
                            status: peer.status,
                          ),
                          fallbackMonogram: _avatarMonogram(title),
                        )
                      else
                        Container(
                          width: 50,
                          height: 50,
                          decoration: BoxDecoration(
                            gradient: LinearGradient(
                              begin: Alignment.topLeft,
                              end: Alignment.bottomRight,
                              colors: avatarGrad,
                            ),
                            borderRadius: BorderRadius.circular(16),
                            boxShadow: isOfflinePeer
                                ? const []
                                : [
                                    BoxShadow(
                                      color: Colors.black.withValues(
                                        alpha: isDark ? 0.30 : 0.10,
                                      ),
                                      blurRadius: 4,
                                      offset: const Offset(0, 1.5),
                                    ),
                                  ],
                          ),
                          alignment: Alignment.center,
                          child: isAll
                              ? const Icon(
                                  Icons.hub_rounded,
                                  color: Colors.white,
                                  size: 24,
                                )
                              : isHistory
                              ? const Icon(
                                  Icons.history_rounded,
                                  color: Colors.white,
                                  size: 24,
                                )
                              : isTaskTopic
                              ? const Icon(
                                  Icons.assignment_outlined,
                                  color: Colors.white,
                                  size: 24,
                                )
                              : Text(
                                  _avatarMonogram(title),
                                  style: const TextStyle(
                                    color: Colors.white,
                                    fontWeight: FontWeight.w700,
                                    fontSize: 15.5,
                                    letterSpacing: -0.3,
                                  ),
                                ),
                        ),
                      if (peer != null)
                        Positioned(
                          right: -2,
                          bottom: -2,
                          child: Container(
                            width: 14,
                            height: 14,
                            decoration: BoxDecoration(
                              color: peer.muted
                                  ? AppColors.rose
                                  : !peer.isOnline
                                  ? (isDark
                                        ? AppColors.darkChrome
                                        : Colors.white)
                                  : peer.isWaiting
                                  ? AppColors.amber
                                  : peer.isWorking
                                  ? AppColors.cyan
                                  : AppColors.emerald,
                              shape: BoxShape.circle,
                              border: Border.all(
                                color: !peer.isOnline && !peer.muted
                                    ? AppColors.darkMuted
                                    : (isDark
                                          ? AppColors.darkChrome
                                          : Colors.white),
                                width: 2.4,
                              ),
                              boxShadow: peer.isOnline && !peer.muted
                                  ? [
                                      BoxShadow(
                                        color:
                                            (peer.isWaiting
                                                    ? AppColors.amber
                                                    : peer.isWorking
                                                    ? AppColors.cyan
                                                    : AppColors.emerald)
                                                .withValues(alpha: 0.55),
                                        blurRadius: 5,
                                      ),
                                    ]
                                  : const [],
                            ),
                          ),
                        ),
                    ],
                  ),
                ),
                const SizedBox(width: 13),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Expanded(
                            child: Row(
                              children: [
                                Flexible(
                                  flex: 2,
                                  child: Text(
                                    title,
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontWeight: unread > 0
                                          ? FontWeight.w800
                                          : FontWeight.w700,
                                      fontSize: 15,
                                      letterSpacing: -0.2,
                                      color: isOfflinePeer
                                          ? cs.onSurface.withValues(
                                              alpha: mutedAlpha,
                                            )
                                          : null,
                                    ),
                                  ),
                                ),
                                if (isUserPinned) ...[
                                  const SizedBox(width: 5),
                                  Semantics(
                                    label: s.t('고정됨', 'Pinned'),
                                    child: Icon(
                                      Icons.push_pin_rounded,
                                      key: ValueKey(
                                        'chat-pinned-badge-$roomId',
                                      ),
                                      size: 14,
                                      color: pinColor,
                                    ),
                                  ),
                                ],
                                if (assignedFolder != null) ...[
                                  const SizedBox(width: 5),
                                  Flexible(
                                    child: Container(
                                      key: ValueKey('chat-folder-tag-$roomId'),
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 5,
                                        vertical: 1,
                                      ),
                                      decoration: BoxDecoration(
                                        color: isDark
                                            ? AppColors.primaryBg
                                            : const Color(0xFFE0F5F1),
                                        borderRadius: BorderRadius.circular(
                                          AppRadius.xs,
                                        ),
                                      ),
                                      child: Text(
                                        assignedFolder,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          fontSize: 9.5,
                                          fontWeight: FontWeight.w700,
                                          color: isDark
                                              ? AppColors.primaryText
                                              : AppColors.chatUnreadLight,
                                        ),
                                      ),
                                    ),
                                  ),
                                ],
                                if (peer != null &&
                                    !peer.isHuman &&
                                    peer.notifyMuted) ...[
                                  const SizedBox(width: 5),
                                  Icon(
                                    Icons.notifications_off_outlined,
                                    key: ValueKey(
                                      'chat-notify-muted-${peer.id}',
                                    ),
                                    size: 14,
                                    color: cs.onSurface.withValues(
                                      alpha: mutedAlpha,
                                    ),
                                  ),
                                ],
                                if (!isDirect &&
                                    memberCount > 0 &&
                                    !(isTaskTopic && memberCount <= 1)) ...[
                                  const SizedBox(width: 6),
                                  Text(
                                    '$memberCount',
                                    style: TextStyle(
                                      fontSize: 12,
                                      fontWeight: FontWeight.w600,
                                      color: cs.onSurface.withValues(
                                        alpha: mutedAlpha,
                                      ),
                                    ),
                                  ),
                                ],
                                if (badgeLabel != null) ...[
                                  const SizedBox(width: 6),
                                  Flexible(
                                    flex: 1,
                                    child: Container(
                                      key: isCompletedTask
                                          ? ValueKey(
                                              'task-completed-badge-$roomId',
                                            )
                                          : isTaskTopic
                                          ? ValueKey('task-topic-badge-$roomId')
                                          : null,
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 5,
                                        vertical: 1,
                                      ),
                                      decoration: BoxDecoration(
                                        color: badgeColor.withValues(
                                          alpha: 0.14,
                                        ),
                                        borderRadius: BorderRadius.circular(
                                          AppRadius.xs,
                                        ),
                                        border: Border.all(
                                          color: badgeColor.withValues(
                                            alpha: 0.45,
                                          ),
                                        ),
                                      ),
                                      child: Text(
                                        badgeLabel,
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          fontSize: 9.5,
                                          fontWeight: FontWeight.w700,
                                          color: badgeColor,
                                        ),
                                      ),
                                    ),
                                  ),
                                ],
                              ],
                            ),
                          ),
                          if (latest != null) ...[
                            const SizedBox(width: 6),
                            Text(
                              _formatTime(latest.sentAt, s),
                              style: TextStyle(
                                fontSize: 11,
                                color: cs.onSurface.withValues(
                                  alpha: mutedAlpha,
                                ),
                              ),
                            ),
                          ],
                        ],
                      ),
                      const SizedBox(height: 4),
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Expanded(
                            child:
                                typingPreview ??
                                Text(
                                  preview,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(
                                    fontSize: 12.8,
                                    height: 1.32,
                                    color: cs.onSurface.withValues(
                                      alpha: mutedAlpha,
                                    ),
                                  ),
                                ),
                          ),
                          if (unread > 0 ||
                              awaitingBotCount > 0 ||
                              needsYouAttention) ...[
                            const SizedBox(width: 8),
                            Column(
                              mainAxisSize: MainAxisSize.min,
                              crossAxisAlignment: CrossAxisAlignment.end,
                              children: [
                                if (needsYouAttention)
                                  ConstrainedBox(
                                    constraints: const BoxConstraints(
                                      maxWidth: 112,
                                    ),
                                    child: Container(
                                      key: ValueKey(
                                        'chat-needs-you-badge-$roomId',
                                      ),
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 7,
                                        vertical: 2,
                                      ),
                                      decoration: BoxDecoration(
                                        color: isDark
                                            ? const Color(0xFF2B2110)
                                            : const Color(0xFFFFFBEB),
                                        borderRadius: BorderRadius.circular(
                                          AppRadius.pill,
                                        ),
                                        border: Border.all(
                                          color: isDark
                                              ? const Color(0xFF785116)
                                              : const Color(0xFFFDE68A),
                                        ),
                                      ),
                                      child: Text(
                                        s.t('확인 필요', 'Needs You'),
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          color: isDark
                                              ? const Color(0xFFFDE68A)
                                              : const Color(0xFF92400E),
                                          fontSize: 10.5,
                                          fontWeight: FontWeight.w700,
                                        ),
                                      ),
                                    ),
                                  ),
                                if (needsYouAttention &&
                                    (unread > 0 || awaitingBotCount > 0))
                                  const SizedBox(height: 4),
                                if (unread > 0)
                                  Container(
                                    key: ValueKey('chat-unread-badge-$roomId'),
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: 7,
                                      vertical: 2,
                                    ),
                                    decoration: BoxDecoration(
                                      color: isDark
                                          ? AppColors.teal
                                          : AppColors.chatUnreadLight,
                                      borderRadius: BorderRadius.circular(
                                        AppRadius.pill,
                                      ),
                                    ),
                                    child: Text(
                                      unread > 99 ? '99+' : '$unread',
                                      style: TextStyle(
                                        color: isDark
                                            ? AppColors.darkOnTeal
                                            : Colors.white,
                                        fontSize: 10.5,
                                        fontWeight: FontWeight.w700,
                                        fontFeatures: const [
                                          FontFeature.tabularFigures(),
                                        ],
                                      ),
                                    ),
                                  ),
                                if (unread > 0 && awaitingBotCount > 0)
                                  const SizedBox(height: 4),
                                if (awaitingBotCount > 0)
                                  ConstrainedBox(
                                    constraints: const BoxConstraints(
                                      maxWidth: 160,
                                    ),
                                    child: Container(
                                      key: ValueKey(
                                        'chat-awaiting-bot-badge-$roomId',
                                      ),
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 7,
                                        vertical: 2,
                                      ),
                                      decoration: BoxDecoration(
                                        color: isDark
                                            ? const Color(0xFF2B2110)
                                            : const Color(0xFFFFFBEB),
                                        borderRadius: BorderRadius.circular(
                                          AppRadius.pill,
                                        ),
                                        border: Border.all(
                                          color: isDark
                                              ? const Color(0xFF785116)
                                              : const Color(0xFFFDE68A),
                                        ),
                                      ),
                                      child: Text(
                                        s.t(
                                          '봇 답장 대기 $awaitingBotCount',
                                          'Awaiting bot $awaitingBotCount',
                                        ),
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          color: isDark
                                              ? const Color(0xFFFDE68A)
                                              : const Color(0xFF92400E),
                                          fontSize: 10.5,
                                          fontWeight: FontWeight.w700,
                                          fontFeatures: const [
                                            FontFeature.tabularFigures(),
                                          ],
                                        ),
                                      ),
                                    ),
                                  ),
                              ],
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
    );

    if (isAll || isHistory) {
      return rowWidget;
    }

    final endToStartIsMute =
        unread == 0 && isDirect && peer != null && !peer.isHuman;
    final endToStartLabel = unread > 0
        ? s.t('읽음', 'Mark read')
        : endToStartIsMute
        ? (peer.notifyMuted ? s.t('알림 켜기', 'Unmute') : s.t('알림 끄기', 'Mute'))
        : s.t('읽음', 'Read');
    final endToStartIcon = unread > 0
        ? Icons.mark_chat_read_outlined
        : endToStartIsMute
        ? (peer.notifyMuted
              ? Icons.notifications_active_outlined
              : Icons.notifications_off_outlined)
        : Icons.done_all_rounded;

    return Dismissible(
      key: ValueKey('chat-room-dismissible-$roomId'),
      direction: DismissDirection.horizontal,
      confirmDismiss: (direction) async {
        if (direction == DismissDirection.startToEnd) {
          await _togglePinRoom(roomId);
        } else if (direction == DismissDirection.endToStart) {
          await _handleEndToStartRoomAction(roomId);
        }
        return false;
      },
      background: Container(
        alignment: Alignment.centerLeft,
        padding: const EdgeInsets.symmetric(horizontal: 20),
        color: isDark ? AppColors.primaryBg : AppColors.chatUnreadLight,
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              isUserPinned ? Icons.push_pin_outlined : Icons.push_pin_rounded,
              color: isDark ? AppColors.primaryText : Colors.white,
              size: 20,
            ),
            const SizedBox(width: 8),
            Text(
              isUserPinned ? s.t('고정 해제', 'Unpin') : s.t('고정', 'Pin'),
              style: TextStyle(
                color: isDark ? AppColors.primaryText : Colors.white,
                fontWeight: FontWeight.w700,
              ),
            ),
          ],
        ),
      ),
      secondaryBackground: Container(
        alignment: Alignment.centerRight,
        padding: const EdgeInsets.symmetric(horizontal: 20),
        color: endToStartIsMute
            ? (isDark ? AppColors.darkCard : AppColors.amberLightText)
            : (isDark ? AppColors.primaryBg : AppColors.emeraldLightText),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            Text(
              endToStartLabel,
              style: TextStyle(
                color: isDark ? AppColors.darkText : Colors.white,
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(width: 8),
            Icon(
              endToStartIcon,
              color: isDark ? AppColors.darkText : Colors.white,
              size: 20,
            ),
          ],
        ),
      ),
      child: rowWidget,
    );
  }
}

/// Consolidated management sheet for completed task rooms.
///
/// Progressive disclosure keeps `완료 자동숨김`, bulk hiding and the hidden-room
/// list out of the permanent Chats chrome. The sheet listens to the controller
/// so toggling / hiding / restoring updates it live without closing it.
class _CompletedTaskRoomsSheet extends StatefulWidget {
  const _CompletedTaskRoomsSheet({
    required this.controller,
    required this.onHideAll,
    required this.onRestoreAll,
    required this.onToggleHidden,
    required this.onOpenRoom,
    required this.labelForRoom,
    required this.onListRefresh,
  });

  final HubController controller;
  final Future<void> Function() onHideAll;
  final Future<void> Function() onRestoreAll;
  final Future<void> Function(String roomId) onToggleHidden;
  final void Function(String roomId) onOpenRoom;
  final String Function(String roomId) labelForRoom;
  final VoidCallback onListRefresh;

  @override
  State<_CompletedTaskRoomsSheet> createState() =>
      _CompletedTaskRoomsSheetState();
}

class _CompletedTaskRoomsSheetState extends State<_CompletedTaskRoomsSheet> {
  bool _hiddenExpanded = false;

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final emeraldFg = isDark ? AppColors.emerald : AppColors.emeraldLightText;

    return AnimatedBuilder(
      animation: widget.controller,
      builder: (context, _) {
        final controller = widget.controller;
        final completedRoomIds = <String>{
          for (final id in controller.allRoomIds)
            if (controller.isCompletedTaskRoom(id)) id,
          for (final id in controller.hiddenTaskRoomIds)
            if (controller.isCompletedTaskRoom(id)) id,
        };
        final hiddenRooms =
            completedRoomIds.where(controller.isTaskRoomHidden).toList()
              ..sort();
        final visibleCount = completedRoomIds.length - hiddenRooms.length;
        final auto = controller.autoHideCompletedTaskRooms;

        return Padding(
          padding: const EdgeInsets.fromLTRB(14, 10, 14, 14),
          child: Column(
            key: const ValueKey('chats-completed-task-controls'),
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              KubaiSheetHeader(
                title: s.t('완료된 업무방 정리', 'Completed task rooms'),
                icon: KubaiIconName.check,
                accentColor: accent,
                closeTooltip: s.t('닫기', 'Close'),
                onClose: () => Navigator.of(context).pop(),
              ),
              const SizedBox(height: 8),
              KubaiMenuCard(
                children: [
                  KubaiMenuRow(
                    key: const ValueKey('chats-auto-hide-completed-btn'),
                    icon: KubaiIconName.eye,
                    accentColor: accent,
                    selected: auto,
                    semanticLabel: s.t('완료 자동숨김', 'Auto-hide done rooms'),
                    label: s.t('완료 자동숨김', 'Auto-hide done rooms'),
                    subtitle: s.t(
                      '사용자가 완료 확인한 방만 자동으로 숨깁니다',
                      'Only auto-hide rooms you confirmed done',
                    ),
                    trailing: Switch(
                      value: auto,
                      onChanged: (value) => unawaited(
                        controller
                            .setAutoHideCompletedTaskRooms(value)
                            .then((_) => widget.onListRefresh()),
                      ),
                    ),
                    onTap: () => unawaited(
                      controller
                          .setAutoHideCompletedTaskRooms(!auto)
                          .then((_) => widget.onListRefresh()),
                    ),
                  ),
                  // Nothing left to hide: the bulk-hide row disappears instead
                  // of showing a dead `완료 숨기기 (0)` action.
                  if (visibleCount > 0)
                    KubaiMenuRow(
                      key: const ValueKey('chats-bulk-hide-completed-btn'),
                      leading: _SheetMenuIcon(
                        icon: Icons.visibility_off_outlined,
                        color: accent,
                      ),
                      accentColor: accent,
                      semanticLabel: s.t(
                        '지금 $visibleCount개 일괄 숨기기',
                        'Hide $visibleCount done now',
                      ),
                      label: s.t(
                        '지금 $visibleCount개 일괄 숨기기',
                        'Hide $visibleCount done now',
                      ),
                      subtitle: s.t(
                        '완료된 업무방을 목록에서 숨깁니다',
                        'Hide completed task rooms from the list',
                      ),
                      onTap: () => unawaited(widget.onHideAll()),
                    ),
                  if (hiddenRooms.isNotEmpty)
                    KubaiMenuRow(
                      key: const ValueKey('chats-hidden-completed-toggle'),
                      icon: KubaiIconName.list,
                      accentColor: accent,
                      semanticLabel: s.t(
                        '숨긴 완료방 (${hiddenRooms.length})',
                        'Hidden completed (${hiddenRooms.length})',
                      ),
                      label: s.t(
                        '숨긴 완료방 (${hiddenRooms.length})',
                        'Hidden completed (${hiddenRooms.length})',
                      ),
                      trailing: Icon(
                        _hiddenExpanded
                            ? Icons.keyboard_arrow_up_rounded
                            : Icons.keyboard_arrow_down_rounded,
                        size: 20,
                        color: cs.onSurface.withValues(alpha: 0.7),
                      ),
                      onTap: () =>
                          setState(() => _hiddenExpanded = !_hiddenExpanded),
                    ),
                ],
              ),
              if (hiddenRooms.isNotEmpty && _hiddenExpanded)
                Container(
                  key: const ValueKey('chats-hidden-completed-panel'),
                  margin: const EdgeInsets.only(top: 8),
                  padding: const EdgeInsets.fromLTRB(10, 6, 10, 6),
                  decoration: BoxDecoration(
                    color: isDark
                        ? Colors.white.withValues(alpha: 0.04)
                        : const Color(0xFFF8FAFC),
                    // Concentric: outer = inner (AppRadius.md actions) + padding + border.
                    borderRadius: BorderRadius.circular(
                      AppRadius.concentric(AppRadius.md, padding: 10),
                    ),
                    border: Border.all(
                      color: isDark
                          ? AppColors.darkBorder
                          : AppColors.lightBorder,
                    ),
                  ),
                  child: ConstrainedBox(
                    constraints: const BoxConstraints(maxHeight: 220),
                    child: SingleChildScrollView(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Align(
                            alignment: Alignment.centerLeft,
                            child: TextButton.icon(
                              key: const ValueKey(
                                'chats-restore-all-completed-btn',
                              ),
                              style: TextButton.styleFrom(
                                minimumSize: const Size(44, 44),
                                visualDensity: VisualDensity.compact,
                                tapTargetSize: MaterialTapTargetSize.padded,
                                foregroundColor: accent,
                                textStyle: const TextStyle(
                                  fontSize: 12.5,
                                  fontWeight: FontWeight.w700,
                                ),
                              ),
                              onPressed: () => unawaited(widget.onRestoreAll()),
                              icon: const Icon(
                                Icons.visibility_outlined,
                                size: 16,
                              ),
                              label: Text(s.t('모두 다시 보이기', 'Show all again')),
                            ),
                          ),
                          for (final roomId in hiddenRooms)
                            Padding(
                              padding: const EdgeInsets.symmetric(vertical: 2),
                              child: Row(
                                children: [
                                  Icon(
                                    Icons.assignment_outlined,
                                    size: 15,
                                    color: emeraldFg,
                                  ),
                                  const SizedBox(width: 7),
                                  Expanded(
                                    child: Semantics(
                                      button: true,
                                      label: s.t(
                                        '${widget.labelForRoom(roomId)} 대화방 열기',
                                        'Open ${widget.labelForRoom(roomId)}',
                                      ),
                                      child: Material(
                                        type: MaterialType.transparency,
                                        child: InkWell(
                                          key: ValueKey(
                                            'hidden-task-room-open-$roomId',
                                          ),
                                          borderRadius: BorderRadius.circular(
                                            AppRadius.sm,
                                          ),
                                          onTap: () =>
                                              widget.onOpenRoom(roomId),
                                          child: ConstrainedBox(
                                            constraints:
                                                const BoxConstraints(
                                                  minHeight: 48,
                                                ),
                                            child: Padding(
                                              padding:
                                                  const EdgeInsets.symmetric(
                                                horizontal: 6,
                                                vertical: 8,
                                              ),
                                              child: Row(
                                                children: [
                                                  Expanded(
                                                    child: Text(
                                                      widget.labelForRoom(
                                                        roomId,
                                                      ),
                                                      maxLines: 1,
                                                      overflow:
                                                          TextOverflow
                                                              .ellipsis,
                                                      style: const TextStyle(
                                                        fontSize: 12.5,
                                                        fontWeight:
                                                            FontWeight.w600,
                                                      ),
                                                    ),
                                                  ),
                                                  const SizedBox(width: 4),
                                                  Icon(
                                                    Icons
                                                        .chevron_right_rounded,
                                                    size: 17,
                                                    color: cs.onSurface
                                                        .withValues(
                                                          alpha: 0.45,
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
                                  TextButton(
                                    key: ValueKey('restore-task-room-$roomId'),
                                    style: TextButton.styleFrom(
                                      minimumSize: const Size(44, 40),
                                      visualDensity: VisualDensity.compact,
                                      tapTargetSize:
                                          MaterialTapTargetSize.padded,
                                      textStyle: const TextStyle(
                                        fontSize: 12,
                                        fontWeight: FontWeight.w700,
                                      ),
                                    ),
                                    onPressed: () => unawaited(
                                      widget.onToggleHidden(roomId),
                                    ),
                                    child: Text(s.t('복원', 'Restore')),
                                  ),
                                ],
                              ),
                            ),
                        ],
                      ),
                    ),
                  ),
                ),
            ],
          ),
        );
      },
    );
  }
}

/// Icon chip matching [KubaiMenuRow]'s built-in 32x32 icon container so raw
/// Material icons (e.g. the non-destructive visibility-off batch hide) can
/// lead a menu row with identical visuals.
class _SheetMenuIcon extends StatelessWidget {
  const _SheetMenuIcon({required this.icon, required this.color});

  final IconData icon;
  final Color color;

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 32,
      height: 32,
      decoration: BoxDecoration(
        color: color.withValues(alpha: 0.11),
        borderRadius: BorderRadius.circular(AppRadius.sm),
      ),
      child: Center(child: Icon(icon, size: 18, color: color)),
    );
  }
}

class _ApprovalBatchTriageSheet extends StatefulWidget {
  const _ApprovalBatchTriageSheet({required this.controller});

  final HubController controller;

  @override
  State<_ApprovalBatchTriageSheet> createState() =>
      _ApprovalBatchTriageSheetState();
}

class _ApprovalBatchTriageSheetState extends State<_ApprovalBatchTriageSheet> {
  final Map<int, TextEditingController> _noteControllers =
      <int, TextEditingController>{};
  final Set<int> _busyIds = <int>{};
  final Set<int> _expandedInputIds = <int>{};
  final Map<int, String> _errors = <int, String>{};

  TextEditingController _noteCtrlFor(int approvalId) =>
      _noteControllers.putIfAbsent(approvalId, TextEditingController.new);

  @override
  void dispose() {
    for (final ctrl in _noteControllers.values) {
      ctrl.dispose();
    }
    super.dispose();
  }

  Future<void> _decide(
    HumanApproval approval,
    String decision,
    AppStrings s, {
    String? selectedOption,
    List<String>? selectedOptions,
    String? otherText,
    Map<String, dynamic>? answers,
  }) async {
    if (_busyIds.contains(approval.id)) return;
    if (approval.requiresVaultAdmin &&
        !widget.controller.isVaultUnlocked) {
      final token = await promptVaultAdminUnlock(
        context,
        widget.controller,
      );
      if (token == null || !mounted) return;
    }
    final note = _noteCtrlFor(approval.id).text.trim();
    if (decision == 'revised' && note.isEmpty) {
      setState(() {
        _errors[approval.id] = s.t(
          '수정 지시에는 메모를 입력해야 합니다.',
          'A note is required when requesting revisions.',
        );
      });
      return;
    }
    setState(() {
      _busyIds.add(approval.id);
      _errors.remove(approval.id);
    });
    try {
      await widget.controller.decideApproval(
        approval.id,
        decision: decision,
        note: note.isEmpty ? null : note,
        selectedOption: selectedOption,
        selectedOptions: selectedOptions,
        otherText: otherText,
        answers: answers,
        vaultAdminToken: widget.controller.vaultAdminToken,
        secretCapable: approval.hasSecretFields,
      );
      if (!mounted) return;
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            duration: const Duration(seconds: 2),
            content: Text(switch (decision) {
              'approved' => s.t(
                '#${approval.id} 승인 완료',
                'Approved #${approval.id}.',
              ),
              'rejected' => s.t(
                '#${approval.id} 거절 완료',
                'Rejected #${approval.id}.',
              ),
              _ => s.t(
                '#${approval.id} 수정 지시 전송됨',
                'Requested revision for #${approval.id}.',
              ),
            }),
          ),
        );
    } catch (e) {
      if (!mounted) return;
      setState(() => _errors[approval.id] = '$e');
    } finally {
      if (mounted) setState(() => _busyIds.remove(approval.id));
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final mutedColor = cs.onSurface.withValues(alpha: isDark ? 0.76 : 0.72);
    final amberFg = AppColors.amberTextFor(Theme.of(context).brightness);
    final roseFg = isDark ? AppColors.rose : AppColors.roseLightText;
    final approveBg = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final approveFg = isDark ? AppColors.darkBg : Colors.white;

    return AnimatedBuilder(
      animation: widget.controller,
      builder: (context, _) {
        final pending = widget.controller.pendingApprovals;
        return DraggableScrollableSheet(
          expand: false,
          initialChildSize: 0.82,
          minChildSize: 0.45,
          maxChildSize: 0.95,
          builder: (context, scrollController) => AppSheetSafeArea(
            child: ListView(
              key: const ValueKey('approval-batch-triage-sheet'),
              controller: scrollController,
              padding: const EdgeInsets.fromLTRB(18, 12, 18, 24),
              children: [
                Row(
                  children: [
                    Icon(
                      Icons.verified_user_outlined,
                      size: 20,
                      color: amberFg,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        s.t(
                          '승인 대기 일괄 처리 (${pending.length})',
                          'Batch Approval Triage (${pending.length})',
                        ),
                        style: const TextStyle(
                          fontSize: 16.5,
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
                const SizedBox(height: 8),
                if (pending.isEmpty)
                  Padding(
                    padding: const EdgeInsets.symmetric(vertical: 32),
                    child: Column(
                      children: [
                        Icon(
                          Icons.check_circle_outline_rounded,
                          size: 36,
                          color: isDark
                              ? AppColors.emerald
                              : AppColors.emeraldLightText,
                        ),
                        const SizedBox(height: 10),
                        Text(
                          s.t(
                            '대기 중인 승인 요청을 모두 처리했습니다.',
                            'All pending approvals have been resolved.',
                          ),
                          textAlign: TextAlign.center,
                          style: TextStyle(color: mutedColor),
                        ),
                        const SizedBox(height: 14),
                        FilledButton(
                          style: FilledButton.styleFrom(
                            minimumSize: const Size(48, 48),
                            visualDensity: VisualDensity.standard,
                          ),
                          onPressed: () => Navigator.of(context).pop(),
                          child: Text(s.t('닫기', 'Done')),
                        ),
                      ],
                    ),
                  )
                else
                  for (final approval in pending) ...[
                    Builder(
                      builder: (context) {
                        final noteCtrl = _noteCtrlFor(approval.id);
                        final hasNote = noteCtrl.text.trim().isNotEmpty;
                        final isBusy = _busyIds.contains(approval.id);
                        final isExpanded = _expandedInputIds.contains(
                          approval.id,
                        );
                        final err = _errors[approval.id];
                        return Card(
                          key: ValueKey('batch-approval-card-${approval.id}'),
                          margin: const EdgeInsets.only(bottom: 12),
                          child: Padding(
                            padding: const EdgeInsets.all(14),
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Wrap(
                                  spacing: 8,
                                  runSpacing: 4,
                                  crossAxisAlignment: WrapCrossAlignment.center,
                                  children: [
                                    Container(
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 8,
                                        vertical: 2,
                                      ),
                                      decoration: BoxDecoration(
                                        color: AppColors.amber.withValues(
                                          alpha: 0.14,
                                        ),
                                        borderRadius: BorderRadius.circular(
                                          AppRadius.pill,
                                        ),
                                      ),
                                      child: Text(
                                        approval.requesterAlias.isNotEmpty
                                            ? approval.requesterAlias
                                            : approval.requesterId,
                                        style: TextStyle(
                                          fontSize: 11.5,
                                          fontWeight: FontWeight.w700,
                                          color: amberFg,
                                        ),
                                      ),
                                    ),
                                    Text(
                                      '#${approval.id}',
                                      style: TextStyle(
                                        fontSize: 11,
                                        fontFamily: 'monospace',
                                        color: mutedColor,
                                      ),
                                    ),
                                  ],
                                ),
                                const SizedBox(height: 6),
                                Text(
                                  approval.title,
                                  style: const TextStyle(
                                    fontSize: 14.5,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                                if (approval.summary.trim().isNotEmpty) ...[
                                  const SizedBox(height: 4),
                                  Text(
                                    approval.summary,
                                    style: TextStyle(
                                      fontSize: 12.8,
                                      color: mutedColor,
                                    ),
                                  ),
                                ],
                                const SizedBox(height: 10),
                                TextField(
                                  key: ValueKey(
                                    'batch-approval-note-${approval.id}',
                                  ),
                                  controller: noteCtrl,
                                  enabled: !isBusy,
                                  onChanged: (_) => setState(() {}),
                                  decoration: InputDecoration(
                                    isDense: true,
                                    labelText: s.t(
                                      '메모 (수정 지시 시 필수)',
                                      'Note (required for Revise)',
                                    ),
                                  ),
                                ),
                                if (!hasNote) ...[
                                  const SizedBox(height: 4),
                                  Text(
                                    s.t(
                                      '수정 지시 버튼을 활성화하려면 메모를 입력하세요.',
                                      'Enter a note to enable Revise.',
                                    ),
                                    key: ValueKey(
                                      'batch-approval-revise-hint-${approval.id}',
                                    ),
                                    style: TextStyle(
                                      fontSize: 11.5,
                                      color: mutedColor,
                                    ),
                                  ),
                                ],
                                if (err != null) ...[
                                  const SizedBox(height: 6),
                                  Text(
                                    err,
                                    style: TextStyle(
                                      fontSize: 12,
                                      fontWeight: FontWeight.w600,
                                      color: roseFg,
                                    ),
                                  ),
                                ],
                                const SizedBox(height: 10),
                                if (approval.requiresInput)
                                  if (!isExpanded)
                                    Wrap(
                                      spacing: 8,
                                      runSpacing: 8,
                                      children: [
                                        FilledButton.icon(
                                          key: ValueKey(
                                            'batch-approval-open-${approval.id}',
                                          ),
                                          style: FilledButton.styleFrom(
                                            minimumSize: const Size(48, 48),
                                            visualDensity:
                                                VisualDensity.standard,
                                            backgroundColor: approveBg,
                                            foregroundColor: approveFg,
                                          ),
                                          onPressed: isBusy
                                              ? null
                                              : () => setState(
                                                  () => _expandedInputIds.add(
                                                    approval.id,
                                                  ),
                                                ),
                                          icon: const Icon(
                                            Icons.edit_note_rounded,
                                            size: 17,
                                          ),
                                          label: Text(
                                            s.t('입력하기', 'Open'),
                                          ),
                                        ),
                                      ],
                                    )
                                  else
                                    ApprovalFormWidget(
                                      key: ValueKey(
                                        'batch-approval-form-${approval.id}',
                                      ),
                                      approval: approval,
                                      draft: widget.controller.draftForApproval(
                                        approval.id,
                                      ),
                                      submitting: isBusy,
                                      strings: s,
                                      onDecide:
                                          ({
                                            required decision,
                                            note,
                                            selectedOption,
                                            selectedOptions,
                                            otherText,
                                            answers,
                                          }) => _decide(
                                            approval,
                                            decision,
                                            s,
                                            selectedOption: selectedOption,
                                            selectedOptions: selectedOptions,
                                            otherText: otherText,
                                            answers: answers,
                                          ),
                                      onRequestVaultUnlock: () async {
                                        final token =
                                            await promptVaultAdminUnlock(
                                              context,
                                              widget.controller,
                                            );
                                        return token != null;
                                      },
                                      onRevise: () =>
                                          _decide(approval, 'revised', s),
                                    )
                                else
                                Wrap(
                                  spacing: 8,
                                  runSpacing: 8,
                                  children: [
                                    FilledButton.icon(
                                      key: ValueKey(
                                        'batch-approval-approve-${approval.id}',
                                      ),
                                      style: FilledButton.styleFrom(
                                        minimumSize: const Size(48, 48),
                                        visualDensity: VisualDensity.standard,
                                        backgroundColor: approveBg,
                                        foregroundColor: approveFg,
                                      ),
                                      onPressed: isBusy
                                          ? null
                                          : () => _decide(
                                              approval,
                                              'approved',
                                              s,
                                            ),
                                      icon: const Icon(
                                        Icons.check_rounded,
                                        size: 17,
                                      ),
                                      label: Text(s.t('승인', 'Approve')),
                                    ),
                                    OutlinedButton.icon(
                                      key: ValueKey(
                                        'batch-approval-reject-${approval.id}',
                                      ),
                                      style: OutlinedButton.styleFrom(
                                        minimumSize: const Size(48, 48),
                                        visualDensity: VisualDensity.standard,
                                        foregroundColor: roseFg,
                                      ),
                                      onPressed: isBusy
                                          ? null
                                          : () => _decide(
                                              approval,
                                              'rejected',
                                              s,
                                            ),
                                      icon: const Icon(
                                        Icons.close_rounded,
                                        size: 17,
                                      ),
                                      label: Text(s.t('거절', 'Reject')),
                                    ),
                                    OutlinedButton.icon(
                                      key: ValueKey(
                                        'batch-approval-revise-${approval.id}',
                                      ),
                                      style: OutlinedButton.styleFrom(
                                        minimumSize: const Size(48, 48),
                                        visualDensity: VisualDensity.standard,
                                        foregroundColor: amberFg,
                                      ),
                                      onPressed: (isBusy || !hasNote)
                                          ? null
                                          : () =>
                                                _decide(approval, 'revised', s),
                                      icon: const Icon(
                                        Icons.edit_note_rounded,
                                        size: 17,
                                      ),
                                      label: Text(s.t('수정 지시', 'Revise')),
                                    ),
                                  ],
                                ),
                              ],
                            ),
                          ),
                        );
                      },
                    ),
                  ],
              ],
            ),
          ),
        );
      },
    );
  }
}

/// Picker pool for the new-group-room member sheet: the virtual HubBot (when
/// available) pinned first, then `botPeers` (which never contains HubBot),
/// deduped by id. `controller.botPeers` itself stays untouched so the
/// PeersTab/HubsTab contracts keep holding.
List<PeerInfo> _assignableBotsWithHubBot(HubController controller) {
  final bots = controller.botPeers;
  final hubBot = controller.virtualHubBotPeer();
  if (hubBot == null) return bots;
  if (bots.any((b) => b.id == hubBot.id)) return bots;
  return [hubBot, ...bots];
}

class _CreateGroupRoomSheet extends StatefulWidget {
  const _CreateGroupRoomSheet({required this.controller});

  final HubController controller;

  @override
  State<_CreateGroupRoomSheet> createState() => _CreateGroupRoomSheetState();
}

class _CreateGroupRoomSheetState extends State<_CreateGroupRoomSheet> {
  final TextEditingController _nameCtrl = TextEditingController();
  final Set<String> _selected = <String>{};
  bool _botRelay = false;

  @override
  void dispose() {
    _nameCtrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, widget.controller);
    final bots = _assignableBotsWithHubBot(widget.controller);
    return AppSheetSafeArea(
      padding: const EdgeInsets.all(20),
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              s.t('새 그룹방 만들기', 'Create Group Room'),
              style: const TextStyle(fontSize: 17, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 12),
            TextField(
              controller: _nameCtrl,
              decoration: InputDecoration(
                labelText: s.t('그룹방 이름', 'Group Name'),
                hintText: s.t(
                  '비우면 멤버 이름으로 자동 표시',
                  'Leave blank to use member names',
                ),
              ),
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Text(
                  s.t('초대할 봇 선택', 'Select Bots to Invite'),
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                const Spacer(),
                if (bots.any((b) => b.isOnline))
                  TextButton(
                    style: TextButton.styleFrom(
                      visualDensity: VisualDensity.compact,
                      padding: const EdgeInsets.symmetric(horizontal: 8),
                    ),
                    onPressed: () {
                      setState(() {
                        _selected
                          ..clear()
                          ..addAll(
                            bots.where((b) => b.isOnline).map((b) => b.id),
                          );
                      });
                    },
                    child: Text(
                      s.t('온라인만 선택', 'Select online'),
                      style: const TextStyle(fontSize: 12),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 8),
            if (bots.isEmpty)
              Text(s.t('등록된 봇이 없습니다.', 'No bots registered.'))
            else
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  for (final b in bots)
                    FilterChip(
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
                                  color: AppColors.slateLightText,
                                  width: 1.6,
                                ),
                        ),
                      ),
                      label: Text(
                        b.isOnline
                            ? b.label
                            : '${b.label} (${s.t('오프라인', 'Off')})',
                      ),
                      selected: _selected.contains(b.id),
                      onSelected: (v) {
                        setState(() {
                          if (v) {
                            _selected.add(b.id);
                          } else {
                            _selected.remove(b.id);
                          }
                        });
                      },
                    ),
                ],
              ),
            const SizedBox(height: 8),
            SwitchListTile(
              key: const ValueKey('create-room-bot-relay-switch'),
              contentPadding: EdgeInsets.zero,
              dense: true,
              value: _botRelay,
              onChanged: (v) => setState(() => _botRelay = v),
              title: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  const BotAvatarWidget(
                    key: ValueKey('create-room-bot-relay-hubbot-icon'),
                    peerId: 'hubbot',
                    size: 18,
                    animate: false,
                  ),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      s.t(
                        '봇끼리 단톡방 (자동 릴레이)',
                        'Bot-to-Bot Group (Auto-Relay)',
                      ),
                      style: const TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                  ),
                ],
              ),
              subtitle: Text(
                s.t(
                  '봇들이 이 방에서 서로 대화하며 협업합니다',
                  'Bots see and reply to each other here',
                ),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(fontSize: 11.5),
              ),
            ),
            const SizedBox(height: 12),
            SizedBox(
              width: double.infinity,
              child: FilledButton(
                onPressed: _selected.isEmpty
                    ? null
                    : () async {
                        final name = _nameCtrl.text.trim();
                        final room = await widget.controller.createGroupRoom(
                          name: name,
                          memberIds: _selected.toList(),
                          botRelay: _botRelay,
                        );
                        if (!context.mounted) return;
                        Navigator.of(context).pop(room);
                      },
                child: Text(s.t('그룹방 생성', 'Create Group')),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _AssignRoomFolderDialog extends StatefulWidget {
  const _AssignRoomFolderDialog({
    required this.s,
    required this.roomTitle,
    required this.currentFolder,
    required this.existingFolders,
  });

  final AppStrings s;
  final String roomTitle;
  final String? currentFolder;
  final List<String> existingFolders;

  @override
  State<_AssignRoomFolderDialog> createState() =>
      _AssignRoomFolderDialogState();
}

class _AssignRoomFolderDialogState extends State<_AssignRoomFolderDialog> {
  late final TextEditingController _ctrl = TextEditingController(
    text: widget.currentFolder ?? '',
  );

  @override
  void dispose() {
    _ctrl.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.s;
    final suggestions = <String>{
      ...widget.existingFolders,
      s.t('업무', 'Work'),
      s.t('운영', 'Ops'),
      s.t('알림', 'Alerts'),
    }.toList();

    return AlertDialog(
      key: const ValueKey('chats-assign-folder-dialog'),
      title: Text(
        s.t(
          '폴더 지정 · ${widget.roomTitle}',
          'Assign Folder · ${widget.roomTitle}',
        ),
        maxLines: 1,
        overflow: TextOverflow.ellipsis,
        style: const TextStyle(fontSize: 16, fontWeight: FontWeight.w700),
      ),
      content: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            TextField(
              key: const ValueKey('chats-folder-name-input'),
              controller: _ctrl,
              autofocus: false,
              onChanged: (_) => setState(() {}),
              decoration: InputDecoration(
                labelText: s.t('폴더 이름', 'Folder name'),
                hintText: s.t('예: 운영, 핵심 프로젝트', 'e.g. Ops, Core Project'),
              ),
            ),
            const SizedBox(height: 10),
            Wrap(
              spacing: 6,
              runSpacing: 6,
              children: [
                for (final name in suggestions)
                  ChoiceChip(
                    key: ValueKey('chats-folder-suggestion-$name'),
                    visualDensity: VisualDensity.standard,
                    materialTapTargetSize: MaterialTapTargetSize.padded,
                    showCheckmark: false,
                    shape: const StadiumBorder(),
                    label: Text(name),
                    selected: _ctrl.text.trim() == name,
                    onSelected: (_) {
                      _ctrl.text = name;
                      setState(() {});
                    },
                  ),
              ],
            ),
          ],
        ),
      ),
      actions: [
        if (widget.currentFolder != null && widget.currentFolder!.isNotEmpty)
          TextButton(
            key: const ValueKey('chats-folder-clear-btn'),
            style: TextButton.styleFrom(
              minimumSize: const Size(48, 48),
              visualDensity: VisualDensity.standard,
              tapTargetSize: MaterialTapTargetSize.padded,
            ),
            onPressed: () => Navigator.of(context).pop(''),
            child: Text(s.t('해제', 'Remove')),
          ),
        TextButton(
          style: TextButton.styleFrom(
            minimumSize: const Size(48, 48),
            visualDensity: VisualDensity.standard,
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: () => Navigator.of(context).pop(null),
          child: Text(s.t('취소', 'Cancel')),
        ),
        FilledButton(
          key: const ValueKey('chats-folder-save-btn'),
          style: FilledButton.styleFrom(
            minimumSize: const Size(48, 48),
            visualDensity: VisualDensity.standard,
            tapTargetSize: MaterialTapTargetSize.padded,
          ),
          onPressed: () => Navigator.of(context).pop(_ctrl.text.trim()),
          child: Text(s.t('저장', 'Save')),
        ),
      ],
    );
  }
}

class _OfflineOutboxSheet extends StatelessWidget {
  const _OfflineOutboxSheet({required this.controller});

  final HubController controller;

  @override
  Widget build(BuildContext context) {
    final s = AppStrings.of(context, controller);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final cs = Theme.of(context).colorScheme;
    final mutedFg = cs.onSurface.withValues(alpha: isDark ? 0.74 : 0.70);
    final roseFg = isDark ? AppColors.rose : AppColors.roseLightText;
    final maxHeight = MediaQuery.sizeOf(context).height * 0.72;

    return AnimatedBuilder(
      animation: controller,
      builder: (context, _) {
        final items = controller.outboxItems;
        return SizedBox(
          key: const ValueKey('chats-outbox-sheet'),
          height: maxHeight,
          child: SafeArea(
            top: false,
            child: Column(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(16, 10, 6, 6),
                  child: Row(
                    children: [
                      Icon(
                        Icons.outbox_rounded,
                        size: 20,
                        color: AppColors.amberTextFor(
                          Theme.of(context).brightness,
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          s.t(
                            '오프라인 대기열 (${items.length})',
                            'Offline Outbox (${items.length})',
                          ),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            fontSize: 16,
                            fontWeight: FontWeight.w700,
                            fontFeatures: [FontFeature.tabularFigures()],
                          ),
                        ),
                      ),
                      IconButton(
                        style: IconButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                          tapTargetSize: MaterialTapTargetSize.padded,
                        ),
                        tooltip: s.t('닫기', 'Close'),
                        icon: const Icon(Icons.close_rounded),
                        onPressed: () => Navigator.of(context).pop(),
                      ),
                    ],
                  ),
                ),
                const Divider(height: 1),
                Expanded(
                  child: items.isEmpty
                      ? Center(
                          child: Text(
                            s.t('대기 중인 메시지가 없습니다.', 'No queued messages.'),
                            style: TextStyle(color: mutedFg),
                          ),
                        )
                      : ListView.separated(
                          padding: const EdgeInsets.symmetric(vertical: 6),
                          itemCount: items.length,
                          separatorBuilder: (_, _) => const Divider(height: 1),
                          itemBuilder: (context, i) {
                            final item = items[i];
                            return ListTile(
                              key: ValueKey('chats-outbox-item-${item.id}'),
                              minTileHeight: 56,
                              title: Text(
                                item.text,
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 13.5,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                              subtitle: Text(
                                [
                                  controller.roomTitle(item.roomId),
                                  if (item.lastError != null &&
                                      item.lastError!.isNotEmpty)
                                    item.lastError!,
                                ].join(' · '),
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(fontSize: 12, color: mutedFg),
                              ),
                              trailing: Semantics(
                                button: true,
                                label: s.t(
                                  '대기 메시지 삭제',
                                  'Remove queued message',
                                ),
                                child: IconButton(
                                  key: ValueKey(
                                    'chats-outbox-remove-${item.id}',
                                  ),
                                  style: IconButton.styleFrom(
                                    minimumSize: const Size(48, 48),
                                    visualDensity: VisualDensity.standard,
                                    tapTargetSize: MaterialTapTargetSize.padded,
                                  ),
                                  tooltip: s.t('삭제', 'Remove'),
                                  icon: Icon(
                                    Icons.delete_outline_rounded,
                                    color: roseFg,
                                  ),
                                  onPressed: () =>
                                      controller.removeOutboxItem(item.id),
                                ),
                              ),
                            );
                          },
                        ),
                ),
                if (items.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 8, 16, 14),
                    child: SizedBox(
                      width: double.infinity,
                      child: FilledButton.icon(
                        style: FilledButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                          tapTargetSize: MaterialTapTargetSize.padded,
                        ),
                        onPressed: controller.flushingOutbox
                            ? null
                            : () async {
                                if (controller.connectionState ==
                                    HubConnectionState.live) {
                                  await controller.flushOutbox();
                                } else {
                                  await controller.reconnect();
                                }
                              },
                        icon: const Icon(Icons.send_rounded, size: 18),
                        label: Text(
                          controller.flushingOutbox
                              ? s.t('재전송 중…', 'Retrying…')
                              : s.t('모두 재시도', 'Retry All'),
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ),
        );
      },
    );
  }
}
