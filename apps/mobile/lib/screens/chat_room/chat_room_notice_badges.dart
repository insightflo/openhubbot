import 'package:flutter/material.dart';

import '../../l10n/app_strings.dart';
import '../../theme/app_theme.dart';
import '../../widgets/app_sheet.dart';

/// Compact AppBar notice indicator badge(s) for `확인 필요` and `승인 대기`.
///
/// Replaces the two full-width stacked banners below the chat room AppBar so
/// the message viewport keeps its full height. Tapping a badge opens the
/// corresponding detail sheet or jumps directly to the pending approval.
class ChatRoomNoticeBadges extends StatelessWidget {
  const ChatRoomNoticeBadges({
    super.key,
    required this.strings,
    required this.needsYouCount,
    required this.pendingApprovalsCount,
    this.compact = false,
    this.onOpenNeedsYou,
    this.onOpenPendingApprovals,
  });

  static const Key needsYouBadgeKey = ValueKey('chat-appbar-needs-you-badge');
  static const Key pendingApprovalsBadgeKey = ValueKey(
    'chat-appbar-pending-approvals-badge',
  );
  static const Key summaryBadgeKey = ValueKey('chat-appbar-notice-summary-badge');

  final AppStrings strings;
  final int needsYouCount;
  final int pendingApprovalsCount;

  /// When `true` and both counts are positive, collapses the two pills into a
  /// single combined pill that opens [showChatRoomNoticeSummarySheet].
  final bool compact;

  final VoidCallback? onOpenNeedsYou;
  final VoidCallback? onOpenPendingApprovals;

  static String _formatBadgeCount(int count) => count > 99 ? '99+' : '$count';

  /// Estimates the horizontal width needed to render both individual pills
  /// side-by-side at the active [TextScaler], including the gap between them.
  static double estimateDualWidth({
    required TextScaler textScaler,
    required int needsYouCount,
    required int pendingApprovalsCount,
    TextDirection textDirection = TextDirection.ltr,
  }) {
    final first = _estimateSinglePillWidth(
      text: _formatBadgeCount(needsYouCount),
      textScaler: textScaler,
      textDirection: textDirection,
    );
    final second = _estimateSinglePillWidth(
      text: _formatBadgeCount(pendingApprovalsCount),
      textScaler: textScaler,
      textDirection: textDirection,
    );
    return first + 4 + second;
  }

  /// Returns `true` when [maxWidth] cannot comfortably fit both individual
  /// notice pills beside [title] without truncating the title.
  static bool shouldCompactForTitle({
    required BuildContext context,
    required double maxWidth,
    required String title,
    required TextStyle titleStyle,
    required double leadingExtrasWidth,
    required int needsYouCount,
    required int pendingApprovalsCount,
  }) {
    final textScaler = MediaQuery.textScalerOf(context);
    final textDir = Directionality.of(context);
    final titlePainter = TextPainter(
      text: TextSpan(text: title, style: titleStyle),
      maxLines: 1,
      textScaler: textScaler,
      textDirection: textDir,
    )..layout();
    final dualWidth = estimateDualWidth(
      textScaler: textScaler,
      needsYouCount: needsYouCount,
      pendingApprovalsCount: pendingApprovalsCount,
      textDirection: textDir,
    );
    final needed = leadingExtrasWidth + titlePainter.width + 6 + dualWidth;
    titlePainter.dispose();
    return needed > maxWidth;
  }

  static double _estimateSinglePillWidth({
    required String text,
    required TextScaler textScaler,
    required TextDirection textDirection,
  }) {
    final painter = TextPainter(
      text: TextSpan(
        text: text,
        style: const TextStyle(
          fontSize: 11,
          fontWeight: FontWeight.w700,
          height: 1.0,
          fontFeatures: [FontFeature.tabularFigures()],
        ),
      ),
      maxLines: 1,
      textScaler: textScaler,
      textDirection: textDirection,
    )..layout();
    // horizontal padding (6*2) + border (0.9*2) + icon (12) + gap (2.5) + safety (2)
    final width = painter.width + 30.3;
    painter.dispose();
    return width;
  }

  @override
  Widget build(BuildContext context) {
    final hasNeedsYou = needsYouCount > 0 && onOpenNeedsYou != null;
    final hasApprovals =
        pendingApprovalsCount > 0 && onOpenPendingApprovals != null;
    if (!hasNeedsYou && !hasApprovals) return const SizedBox.shrink();

    final isDark = Theme.of(context).brightness == Brightness.dark;
    final bgColor = isDark
        ? AppColors.alertStripDark
        : AppColors.alertStripLight;
    final borderColor = AppColors.docAmber.withValues(
      alpha: isDark ? 0.50 : 0.45,
    );
    final fgColor = isDark ? const Color(0xFFFDE68A) : const Color(0xFF92400E);
    final iconColor = isDark ? AppColors.docAmber : const Color(0xFF92400E);

    if (hasNeedsYou && hasApprovals && compact) {
      final total = needsYouCount + pendingApprovalsCount;
      final label = strings.t(
        '확인 필요 $needsYouCount건, 승인 대기 $pendingApprovalsCount건',
        '$needsYouCount need you, $pendingApprovalsCount pending approvals',
      );
      return _NoticePill(
        pillKey: summaryBadgeKey,
        icon: Icons.notifications_active_rounded,
        countText: _formatBadgeCount(total),
        semanticLabel: label,
        tooltip: label,
        bgColor: bgColor,
        borderColor: borderColor,
        fgColor: fgColor,
        iconColor: iconColor,
        onTap: () => showChatRoomNoticeSummarySheet(
          context,
          strings: strings,
          needsYouCount: needsYouCount,
          pendingApprovalsCount: pendingApprovalsCount,
          onOpenNeedsYou: onOpenNeedsYou!,
          onOpenPendingApprovals: onOpenPendingApprovals!,
        ),
      );
    }

    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        if (hasNeedsYou)
          _NoticePill(
            pillKey: needsYouBadgeKey,
            icon: Icons.notifications_active_rounded,
            countText: _formatBadgeCount(needsYouCount),
            semanticLabel: strings.t(
              '확인 필요 $needsYouCount건',
              '$needsYouCount need you',
            ),
            tooltip: strings.t(
              '확인 필요 $needsYouCount건 · 확인하기',
              '$needsYouCount need you · Review',
            ),
            bgColor: bgColor,
            borderColor: borderColor,
            fgColor: fgColor,
            iconColor: iconColor,
            onTap: onOpenNeedsYou!,
          ),
        if (hasNeedsYou && hasApprovals) const SizedBox(width: 4),
        if (hasApprovals)
          _NoticePill(
            pillKey: pendingApprovalsBadgeKey,
            icon: Icons.verified_user_outlined,
            countText: _formatBadgeCount(pendingApprovalsCount),
            semanticLabel: strings.t(
              '승인 대기 $pendingApprovalsCount건',
              pendingApprovalsCount == 1
                  ? '1 pending approval'
                  : '$pendingApprovalsCount pending approvals',
            ),
            tooltip: strings.t(
              '승인 대기 $pendingApprovalsCount건 · 바로 보기',
              pendingApprovalsCount == 1
                  ? '1 pending approval · Jump'
                  : '$pendingApprovalsCount pending approvals · Jump',
            ),
            bgColor: bgColor,
            borderColor: borderColor,
            fgColor: fgColor,
            iconColor: iconColor,
            onTap: onOpenPendingApprovals!,
          ),
      ],
    );
  }
}

class _NoticePill extends StatelessWidget {
  const _NoticePill({
    required this.pillKey,
    required this.icon,
    required this.countText,
    required this.semanticLabel,
    required this.tooltip,
    required this.bgColor,
    required this.borderColor,
    required this.fgColor,
    required this.iconColor,
    required this.onTap,
  });

  final Key pillKey;
  final IconData icon;
  final String countText;
  final String semanticLabel;
  final String tooltip;
  final Color bgColor;
  final Color borderColor;
  final Color fgColor;
  final Color iconColor;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: semanticLabel,
      excludeSemantics: true,
      child: Tooltip(
        message: tooltip,
        child: Material(
          color: Colors.transparent,
          child: InkWell(
            key: pillKey,
            borderRadius: BorderRadius.circular(999),
            onTap: onTap,
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: 2),
              child: Container(
                constraints: const BoxConstraints(minHeight: 22),
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 3),
                decoration: BoxDecoration(
                  color: bgColor,
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(color: borderColor, width: 0.9),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(icon, size: 12, color: iconColor),
                    const SizedBox(width: 2.5),
                    Text(
                      countText,
                      maxLines: 1,
                      softWrap: false,
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w700,
                        height: 1.0,
                        fontFeatures: const [FontFeature.tabularFigures()],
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
    );
  }
}

/// Compact bottom sheet opened from the combined AppBar notice badge when a
/// narrow screen has both `확인 필요` and `승인 대기` items at the same time.
Future<void> showChatRoomNoticeSummarySheet(
  BuildContext context, {
  required AppStrings strings,
  required int needsYouCount,
  required int pendingApprovalsCount,
  required VoidCallback onOpenNeedsYou,
  required VoidCallback onOpenPendingApprovals,
}) {
  return showAppModalBottomSheet<void>(
    context: context,
    showDragHandle: true,
    builder: (sheetContext) {
      final isDark = Theme.of(sheetContext).brightness == Brightness.dark;
      final ink = isDark ? AppColors.darkText : AppColors.lightText;
      final hairline = isDark
          ? AppColors.docHairlineDark
          : AppColors.docHairlineLight;
      final amberBg = isDark
          ? AppColors.alertStripDark
          : AppColors.alertStripLight;
      final amberBorder = AppColors.docAmber.withValues(
        alpha: isDark ? 0.35 : 0.28,
      );
      final amberFg = isDark
          ? const Color(0xFFFDE68A)
          : const Color(0xFF92400E);
      final amberIcon = isDark ? AppColors.docAmber : const Color(0xFF92400E);

      return Padding(
        key: const ValueKey('chat-notice-summary-sheet'),
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 16),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Text(
              strings.t('확인·승인 안내', 'Notices'),
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 16,
                fontWeight: FontWeight.w700,
                color: ink,
              ),
            ),
            const SizedBox(height: 12),
            if (needsYouCount > 0)
              _SummaryRow(
                rowKey: const ValueKey('chat-notice-summary-needs-you-row'),
                icon: Icons.notifications_active_rounded,
                title: strings.t(
                  '확인 필요 $needsYouCount건',
                  '$needsYouCount need you',
                ),
                actionLabel: strings.t('확인하기', 'Review'),
                bgColor: amberBg,
                borderColor: amberBorder,
                fgColor: amberFg,
                iconColor: amberIcon,
                onTap: () {
                  Navigator.of(sheetContext).pop();
                  onOpenNeedsYou();
                },
              ),
            if (needsYouCount > 0 && pendingApprovalsCount > 0)
              Divider(height: 10, thickness: 0, color: hairline.withValues(alpha: 0)),
            if (pendingApprovalsCount > 0)
              _SummaryRow(
                rowKey: const ValueKey('chat-notice-summary-approvals-row'),
                icon: Icons.verified_user_outlined,
                title: strings.t(
                  '승인 대기 $pendingApprovalsCount건',
                  pendingApprovalsCount == 1
                      ? '1 pending approval'
                      : '$pendingApprovalsCount pending approvals',
                ),
                actionLabel: strings.t('바로 보기', 'Jump'),
                bgColor: amberBg,
                borderColor: amberBorder,
                fgColor: amberFg,
                iconColor: amberIcon,
                onTap: () {
                  Navigator.of(sheetContext).pop();
                  onOpenPendingApprovals();
                },
              ),
          ],
        ),
      );
    },
  );
}

class _SummaryRow extends StatelessWidget {
  const _SummaryRow({
    required this.rowKey,
    required this.icon,
    required this.title,
    required this.actionLabel,
    required this.bgColor,
    required this.borderColor,
    required this.fgColor,
    required this.iconColor,
    required this.onTap,
  });

  final Key rowKey;
  final IconData icon;
  final String title;
  final String actionLabel;
  final Color bgColor;
  final Color borderColor;
  final Color fgColor;
  final Color iconColor;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return Semantics(
      button: true,
      label: '$title · $actionLabel',
      excludeSemantics: true,
      child: Material(
        color: bgColor,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AppRadius.md),
          side: BorderSide(color: borderColor, width: 1),
        ),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          key: rowKey,
          onTap: onTap,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 56),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
              child: Row(
                children: [
                  Container(
                    width: 28,
                    height: 28,
                    alignment: Alignment.center,
                    decoration: BoxDecoration(
                      color: AppColors.docAmber.withValues(alpha: 0.16),
                      shape: BoxShape.circle,
                    ),
                    child: Icon(icon, size: 15, color: iconColor),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: Text(
                      title,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w700,
                        fontFeatures: const [FontFeature.tabularFigures()],
                        color: fgColor,
                      ),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Text(
                    actionLabel,
                    maxLines: 1,
                    softWrap: false,
                    style: TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700,
                      color: fgColor,
                    ),
                  ),
                  const SizedBox(width: 2),
                  Icon(Icons.chevron_right_rounded, size: 18, color: fgColor),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
