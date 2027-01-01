import 'package:flutter/material.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../state/hub_controller.dart';
import '../theme/app_theme.dart';

/// Pinned list of the approvals that the Manage tab's badge counts.
///
/// Rows only open an approval; deciding stays with its own card.
class PendingApprovalsStrip extends StatelessWidget {
  const PendingApprovalsStrip({
    super.key,
    required this.controller,
    this.onOpen,
    this.onOpenAll,
  });

  /// More rows than this would push the settings below off a small screen.
  static const int maxRows = 2;

  final HubController controller;
  final ValueChanged<HumanApproval>? onOpen;
  final VoidCallback? onOpenAll;

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: controller,
      builder: (context, _) {
        final pending = controller.pendingApprovals;
        final ceoDecisions = controller.canonicalCeoDecisions;
        final ceoCount = controller.canonicalNonApprovalCeoDecisionCount;
        if (pending.isEmpty && ceoCount == 0) return const SizedBox.shrink();
        final s = AppStrings.of(context, controller);
        final isDark = Theme.of(context).brightness == Brightness.dark;
        final accent = isDark ? AppColors.primaryText : AppColors.chatUnreadLight;

        if (pending.isEmpty && ceoCount > 0) {
          final firstTitle = ceoDecisions.isNotEmpty
              ? ceoDecisions.first.title.trim()
              : '';
          return Padding(
            key: const Key('manage-ceo-decisions-strip'),
            padding: const EdgeInsets.fromLTRB(12, 6, 12, 2),
            child: Material(
              color: isDark ? AppColors.primaryBg : const Color(0xFFE0F5F1),
              borderRadius: BorderRadius.circular(AppRadius.md),
              clipBehavior: Clip.antiAlias,
              child: _row(
                key: const Key('manage-ceo-decisions-open'),
                title: s.t(
                  '대표 결정 대기 $ceoCount건 · 공식 승인 0건',
                  'CEO decisions waiting: $ceoCount · Formal approvals: 0',
                ),
                subtitle: firstTitle.isNotEmpty
                    ? firstTitle
                    : s.t(
                        '탭하여 인박스 결정 탭에서 확인',
                        'Tap to review in Inbox Decide',
                      ),
                accent: accent,
                isDark: isDark,
                onTap: onOpenAll,
              ),
            ),
          );
        }

        return Padding(
          key: const Key('manage-pending-approvals'),
          padding: const EdgeInsets.fromLTRB(12, 6, 12, 2),
          child: Material(
            color: isDark ? AppColors.primaryBg : const Color(0xFFE0F5F1),
            borderRadius: BorderRadius.circular(AppRadius.md),
            clipBehavior: Clip.antiAlias,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(12, 8, 12, 2),
                  child: Text(
                    s.t(
                      '승인을 기다리는 일 (${pending.length})',
                      'Waiting for your approval (${pending.length})',
                    ),
                    key: const Key('manage-pending-approvals-title'),
                    style: TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700,
                      fontFeatures: const [FontFeature.tabularFigures()],
                      color: accent,
                    ),
                  ),
                ),
                for (final approval in pending.take(maxRows))
                  _row(
                    key: ValueKey('manage-pending-approval-${approval.id}'),
                    title: approval.title.trim().isNotEmpty
                        ? approval.title.trim()
                        : s.t(
                            '승인 요청 #${approval.id}',
                            'Approval #${approval.id}',
                          ),
                    subtitle: _requester(approval),
                    accent: accent,
                    isDark: isDark,
                    onTap: onOpen == null ? null : () => onOpen!(approval),
                  ),
                if (pending.length > maxRows)
                  _row(
                    key: const Key('manage-pending-approvals-all'),
                    title: s.t(
                      '나머지 ${pending.length - maxRows}건 모두 보기',
                      'See the other ${pending.length - maxRows}',
                    ),
                    subtitle: '',
                    accent: accent,
                    isDark: isDark,
                    onTap: onOpenAll,
                  ),
                if (ceoCount > 0)
                  _row(
                    key: const Key('manage-ceo-decisions-row'),
                    title: s.t(
                      '대표 결정 대기 $ceoCount건 · 공식 승인 ${pending.length}건',
                      'CEO decisions waiting: $ceoCount · Formal approvals: ${pending.length}',
                    ),
                    subtitle: s.t(
                      '인박스 결정 탭에서 확인',
                      'Review in Inbox Decide',
                    ),
                    accent: accent,
                    isDark: isDark,
                    onTap: onOpenAll,
                  ),
              ],
            ),
          ),
        );
      },
    );
  }

  String _requester(HumanApproval approval) {
    final alias = approval.requesterAlias.trim();
    final name = alias.isNotEmpty
        ? alias
        : controller.peerLabelById(approval.requesterId).trim();
    return name.isEmpty ? '' : '@$name';
  }

  Widget _row({
    required Key key,
    required String title,
    required String subtitle,
    required Color accent,
    required bool isDark,
    required VoidCallback? onTap,
  }) {
    return Semantics(
      button: true,
      child: InkWell(
        key: key,
        onTap: onTap,
        child: ConstrainedBox(
          constraints: const BoxConstraints(minHeight: 48),
          child: Padding(
            padding: const EdgeInsets.fromLTRB(12, 4, 8, 4),
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w600,
                          color: isDark
                              ? AppColors.darkText
                              : AppColors.lightText,
                        ),
                      ),
                      if (subtitle.isNotEmpty)
                        Text(
                          subtitle,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 11.5,
                            color: isDark
                                ? AppColors.darkSoft
                                : AppColors.lightMuted,
                          ),
                        ),
                    ],
                  ),
                ),
                Icon(Icons.chevron_right_rounded, size: 19, color: accent),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
