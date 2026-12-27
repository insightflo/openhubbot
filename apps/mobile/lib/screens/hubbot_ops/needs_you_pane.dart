import 'package:flutter/material.dart';

import '../../l10n/app_strings.dart';
import '../../models/hub_models.dart';
import '../../state/hub_controller.dart';
import '../../theme/app_theme.dart';
import '../chat_room_screen.dart';

/// Opens the room of an ops-sheet row from a host that is not itself a chat
/// room (HubBot settings): closes every sheet, then shows the room with the
/// approval in focus. Never decides an approval.
void openHubBotOpsRoom(
  NavigatorState navigator,
  HubController controller,
  String roomId, {
  int? approvalId,
}) {
  final approval = controller.approvals
      .where((item) => approvalId != null && item.id == approvalId)
      .firstOrNull;
  final resolved = approval == null
      ? ''
      : controller.resolveApprovalRoomId(approval).trim();
  final target = resolved.isNotEmpty ? resolved : roomId.trim();
  if (target.isEmpty) return;
  navigator.popUntil((route) => route.isFirst);
  navigator.push(
    MaterialPageRoute<void>(
      builder: (_) => ChatRoomScreen(
        controller: controller,
        roomId: target,
        initialHighlightMessageId: approval == null
            ? null
            : controller.resolveApprovalJumpMessageId(approval),
        initialApprovalId: approvalId,
      ),
    ),
  );
}

/// 확인 필요 tab of the HubBot ops sheet.
///
/// Three looks, one per meaning, so the eye lands on what has to be pressed:
/// - needs the user: tinted, outlined row with the only filled button here;
/// - HubBot is on it: flat row with a chevron, still opens the task room;
/// - information: plain text without any surface.
class HubBotNeedsYouPane extends StatelessWidget {
  const HubBotNeedsYouPane({
    super.key,
    required this.strings,
    required this.briefing,
    required this.needsYouCount,
    required this.loading,
    required this.scanning,
    required this.onScan,
    required this.onOpenMissions,
    required this.onOpenRoom,
  });

  final AppStrings strings;
  final HubBotBriefing briefing;
  final int needsYouCount;
  final bool loading;
  final bool scanning;

  /// `null` while another ops action runs.
  final VoidCallback? onScan;
  final VoidCallback onOpenMissions;
  final void Function(String roomId, {int? approvalId}) onOpenRoom;

  /// Without an LLM brain the hub counts stalled tasks as the user's to check.
  bool get _stalledNeedsUser =>
      briefing.mode.trim().toLowerCase() == 'builtin_stage1';

  /// Hub summary without the "지금 확인 필요 N건 — " lead that the title
  /// above it already says.
  static String summaryDetail(String summary) => summary.trim().replaceFirst(
    RegExp(r'^지금 확인 필요 \d+건\s*[—–-]\s*'),
    '',
  );

  @override
  Widget build(BuildContext context) {
    final s = strings;
    final stalledItems = briefing.stalledTaskItems;
    return Column(
      key: const ValueKey('hubbot-ops-pane-needs-you'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        _buildSummary(context),
        if (loading)
          const Padding(
            padding: EdgeInsets.symmetric(vertical: 12),
            child: Center(
              child: SizedBox(
                width: 20,
                height: 20,
                child: CircularProgressIndicator(strokeWidth: 2),
              ),
            ),
          )
        else ...[
          if (briefing.approvalItems.isNotEmpty)
            _Section(
              icon: Icons.verified_user_outlined,
              label: s.t('대기 중인 승인', 'Pending approvals'),
              count: briefing.approvalItems.length,
              needsUser: true,
              children: [
                for (final item in briefing.approvalItems)
                  HubBotActionRow(
                    rowKey: ValueKey('hubbot-ops-approval-item-${item.id}'),
                    title: item.title,
                    subtitle: [
                      if (item.peerName.trim().isNotEmpty) item.peerName.trim(),
                      if (item.ageMinutes > 0) '${item.ageMinutes}분 전',
                    ].join(' · '),
                    openLabel: s.t('열기', 'Open'),
                    onTap: () =>
                        onOpenRoom(item.targetRoomId, approvalId: item.id),
                  ),
              ],
            )
          else
            _buildInfo(
              s.t('대기 중인 승인', 'Pending approvals'),
              briefing.pendingApprovals,
              Icons.verified_user_outlined,
            ),
          if (_stalledNeedsUser && stalledItems.isNotEmpty)
            _Section(
              icon: Icons.timer_off_outlined,
              label: s.t('멈춘 작업', 'Stalled tasks'),
              count: stalledItems.length,
              needsUser: true,
              children: [
                for (final item in stalledItems)
                  HubBotActionRow(
                    rowKey: ValueKey('hubbot-ops-stalled-item-${item.id}'),
                    title: item.title,
                    subtitle: _stalledSubtitle(item),
                    openLabel: s.t('열기', 'Open'),
                    onTap: _openTask(item),
                  ),
              ],
            ),
        ],
        const SizedBox(height: 12),
        _buildTools(),
        if (!loading) ...[
          if (!_stalledNeedsUser && stalledItems.isNotEmpty)
            _Section(
              icon: Icons.timer_off_outlined,
              label: s.t(
                '허브봇 감시 중인 멈춤 의심',
                'HubBot watching stalled tasks',
              ),
              count: stalledItems.length,
              hint: s.t(
                '허브봇이 점검하고 보고합니다. 지금 하실 일은 없습니다.',
                'HubBot checks and reports. Nothing for you to do now.',
              ),
              children: [
                for (final (index, item) in stalledItems.indexed)
                  _WatchRow(
                    rowKey: ValueKey('hubbot-ops-stalled-item-${item.id}'),
                    title: item.title,
                    subtitle: _stalledSubtitle(item),
                    divided: index > 0,
                    onTap: _openTask(item),
                  ),
              ],
            )
          else if (stalledItems.isEmpty)
            _buildInfo(
              briefing.isAutonomous
                  ? s.t(
                      '허브봇 감시 중인 멈춤 의심',
                      'HubBot watching stalled tasks',
                    )
                  : s.t('멈춘 작업', 'Stalled tasks'),
              briefing.stalledTasks,
              Icons.timer_off_outlined,
            ),
          _buildInfo(
            s.t('상태 저하 봇', 'Degraded bots'),
            briefing.degradedBots,
            Icons.warning_amber_rounded,
          ),
          _buildInfo(
            s.t('대기 중 봇', 'Idle bots'),
            briefing.idleBots,
            Icons.bedtime_outlined,
          ),
        ],
      ],
    );
  }

  /// Reads as text on the sheet itself: it opens nothing, so it has no surface.
  Widget _buildSummary(BuildContext context) {
    final s = strings;
    final cs = Theme.of(context).colorScheme;
    final detail = summaryDetail(briefing.summary);
    final title = needsYouCount > 0
        ? s.t('지금 확인 필요 $needsYouCount건', '$needsYouCount need you now')
        : loading
        ? s.t('확인할 일을 불러오는 중입니다.', 'Loading what needs you.')
        : s.t('지금 확인하실 일이 없습니다.', 'Nothing needs you right now.');
    return Padding(
      key: const ValueKey('hubbot-ops-needs-you-summary'),
      padding: const EdgeInsets.only(top: 2),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            title,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 14, fontWeight: FontWeight.w700),
          ),
          if (detail.isNotEmpty) ...[
            const SizedBox(height: 2),
            Text(
              detail,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11.5,
                height: 1.35,
                color: cs.onSurface.withValues(alpha: 0.72),
              ),
            ),
          ],
        ],
      ),
    );
  }

  /// Optional tools: outlined, so they never compete with a pending approval.
  Widget _buildTools() {
    final style = OutlinedButton.styleFrom(
      minimumSize: const Size(48, 48),
      tapTargetSize: MaterialTapTargetSize.padded,
    );
    return Wrap(
      spacing: 8,
      runSpacing: 8,
      children: [
        OutlinedButton.icon(
          key: const ValueKey('hubbot-ops-scan-btn'),
          style: style,
          onPressed: onScan,
          icon: scanning
              ? const SizedBox(
                  width: 16,
                  height: 16,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Icon(Icons.radar_rounded, size: 17),
          label: Text(strings.t('지금 점검', 'Scan now')),
        ),
        OutlinedButton.icon(
          key: const ValueKey('hubbot-ops-needs-you-missions-btn'),
          style: style,
          onPressed: onOpenMissions,
          icon: const Icon(Icons.flag_outlined, size: 17),
          label: Text(strings.t('규칙·미션', 'Rules & missions')),
        ),
      ],
    );
  }

  Widget _buildInfo(String label, List<String> items, IconData icon) {
    if (items.isEmpty) return const SizedBox.shrink();
    return _Section(
      icon: icon,
      label: label,
      count: items.length,
      children: [for (final item in items.take(4)) _InfoLine(item)],
    );
  }

  VoidCallback? _openTask(HubBotBriefingStalledTask item) {
    final roomId = item.targetRoomId;
    return roomId.isEmpty ? null : () => onOpenRoom(roomId);
  }

  static String _stalledSubtitle(HubBotBriefingStalledTask item) =>
      item.assigneeNames.isNotEmpty
      ? item.assigneeNames.join(', ')
      : (item.idleMinutes > 0 ? '${item.idleMinutes}분 무활동' : '');
}

class _Section extends StatelessWidget {
  const _Section({
    required this.icon,
    required this.label,
    required this.count,
    required this.children,
    this.hint = '',
    this.needsUser = false,
  });

  final IconData icon;
  final String label;
  final int count;
  final List<Widget> children;
  final String hint;
  final bool needsUser;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                icon,
                size: 15,
                color: needsUser
                    ? cs.primary
                    : cs.onSurface.withValues(alpha: 0.7),
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  '$label · $count',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            ],
          ),
          if (hint.isNotEmpty) ...[
            const SizedBox(height: 2),
            Text(
              hint,
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11,
                height: 1.3,
                color: cs.onSurface.withValues(alpha: 0.66),
              ),
            ),
          ],
          const SizedBox(height: 6),
          ...children,
        ],
      ),
    );
  }
}

/// A row that waits for the user. The whole row is the `>= 48dp` target; the
/// filled button inside shows where to press.
class HubBotActionRow extends StatelessWidget {
  const HubBotActionRow({
    super.key,
    required this.rowKey,
    required this.title,
    required this.subtitle,
    required this.openLabel,
    required this.onTap,
    this.surface,
  });

  final Key rowKey;
  final String title;
  final String subtitle;
  final String openLabel;
  final VoidCallback? onTap;

  /// Set where the row stands on a coloured box, so that the tint stays teal.
  final Color? surface;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final tint = cs.primary.withValues(alpha: isDark ? 0.10 : 0.06);
    return Padding(
      padding: const EdgeInsets.only(bottom: 6),
      child: Material(
        color: surface == null ? tint : Color.alphaBlend(tint, surface!),
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AppRadius.md),
          side: BorderSide(color: cs.primary.withValues(alpha: 0.7)),
        ),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          key: rowKey,
          onTap: onTap,
          child: Semantics(
            button: true,
            enabled: onTap != null,
            child: Container(
              constraints: const BoxConstraints(minHeight: 56),
              alignment: Alignment.centerLeft,
              padding: const EdgeInsets.fromLTRB(12, 10, 10, 10),
              child: Row(
                children: [
                  Expanded(
                    child: _RowText(
                      title: title,
                      subtitle: subtitle,
                      weight: FontWeight.w700,
                      maxLines: 3,
                    ),
                  ),
                  if (onTap != null) ...[
                    const SizedBox(width: 10),
                    DecoratedBox(
                      decoration: BoxDecoration(
                        color: cs.primary,
                        borderRadius: BorderRadius.circular(AppRadius.sm),
                      ),
                      child: Padding(
                        padding: const EdgeInsets.fromLTRB(12, 8, 6, 8),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(
                              openLabel,
                              style: TextStyle(
                                fontSize: 12.5,
                                height: 1.2,
                                fontWeight: FontWeight.w700,
                                color: cs.onPrimary,
                              ),
                            ),
                            Icon(
                              Icons.chevron_right_rounded,
                              size: 17,
                              color: cs.onPrimary,
                            ),
                          ],
                        ),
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
}

/// A row HubBot is handling: opens the task room, asks for nothing.
class _WatchRow extends StatelessWidget {
  const _WatchRow({
    required this.rowKey,
    required this.title,
    required this.subtitle,
    required this.divided,
    required this.onTap,
  });

  final Key rowKey;
  final String title;
  final String subtitle;
  final bool divided;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return Material(
      type: MaterialType.transparency,
      child: InkWell(
        key: rowKey,
        borderRadius: BorderRadius.circular(AppRadius.xs),
        onTap: onTap,
        child: Semantics(
          button: onTap != null,
          child: Container(
            constraints: const BoxConstraints(minHeight: 48),
            alignment: Alignment.centerLeft,
            padding: const EdgeInsets.symmetric(vertical: 8),
            decoration: divided
                ? BoxDecoration(
                    border: Border(
                      top: BorderSide(color: cs.outline, width: 0.8),
                    ),
                  )
                : null,
            child: Row(
              children: [
                Expanded(
                  child: _RowText(
                    title: title,
                    subtitle: subtitle,
                    weight: FontWeight.w500,
                    maxLines: 2,
                  ),
                ),
                if (onTap != null) ...[
                  const SizedBox(width: 6),
                  Icon(
                    Icons.chevron_right_rounded,
                    size: 18,
                    color: cs.onSurface.withValues(alpha: 0.55),
                  ),
                ],
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _RowText extends StatelessWidget {
  const _RowText({
    required this.title,
    required this.subtitle,
    required this.weight,
    required this.maxLines,
  });

  final String title;
  final String subtitle;
  final FontWeight weight;
  final int maxLines;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          title,
          maxLines: maxLines,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(fontSize: 12.5, height: 1.3, fontWeight: weight),
        ),
        if (subtitle.trim().isNotEmpty) ...[
          const SizedBox(height: 1),
          Text(
            subtitle,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 11,
              height: 1.25,
              color: cs.onSurface.withValues(alpha: 0.7),
            ),
          ),
        ],
      ],
    );
  }
}

/// Plain information: no surface, no chevron, nothing that looks pressable.
class _InfoLine extends StatelessWidget {
  const _InfoLine(this.text);

  final String text;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    return Padding(
      padding: const EdgeInsets.only(left: 21, bottom: 6),
      child: Text(
        text,
        maxLines: 2,
        overflow: TextOverflow.ellipsis,
        style: TextStyle(
          fontSize: 12,
          height: 1.3,
          color: cs.onSurface.withValues(alpha: 0.78),
        ),
      ),
    );
  }
}
