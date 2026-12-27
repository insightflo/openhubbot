import 'package:flutter/material.dart';

import '../../l10n/app_strings.dart';
import '../../models/hub_models.dart';
import '../../theme/app_theme.dart';
import '../hubbot_ops/needs_you_pane.dart';

/// "확인 필요" box of the chat's bell window.
///
/// A waiting approval comes first, with the same row and the same single filled
/// button as on the HubBot ops sheet. The two tools under it stay outlined.
class QuickToolsNeedsYou extends StatelessWidget {
  const QuickToolsNeedsYou({
    super.key,
    required this.strings,
    required this.needsYouCount,
    required this.approvals,
    required this.onOpenApproval,
    required this.onScan,
    required this.onOpenOps,
  });

  /// More approvals than this are one tap away, on the ops sheet.
  static const int maxRows = 2;

  final AppStrings strings;
  final int needsYouCount;
  final List<HumanApproval> approvals;
  final ValueChanged<HumanApproval> onOpenApproval;
  final VoidCallback onScan;
  final VoidCallback onOpenOps;

  @override
  Widget build(BuildContext context) {
    final s = strings;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    // The list of approvals may be newer than the counted number.
    final count = needsYouCount > approvals.length
        ? needsYouCount
        : approvals.length;
    final waiting = count > 0;
    final ink = isDark ? const Color(0xFFEBF1FA) : const Color(0xFF111827);
    final amberFg = isDark ? const Color(0xFFFBD28A) : const Color(0xFF8A5A00);
    final amberBody = isDark
        ? const Color(0xFFD9C7A6)
        : const Color(0xFF7A5210);
    final fg = waiting ? amberFg : ink;
    final rest = approvals.length - maxRows;
    return Container(
      width: double.infinity,
      padding: waiting
          ? const EdgeInsets.fromLTRB(10, 9, 10, 10)
          : const EdgeInsets.fromLTRB(2, 4, 2, 2),
      // Nothing waits: plain text, without the amber alert surface.
      decoration: waiting
          ? BoxDecoration(
              color: isDark ? const Color(0x29F59E0B) : const Color(0xFFFFF7E8),
              borderRadius: BorderRadius.circular(AppRadius.md),
              border: Border.all(
                color: AppColors.docAmber.withValues(
                  alpha: isDark ? 0.3 : 0.22,
                ),
              ),
            )
          : null,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(
                waiting
                    ? Icons.notifications_active_rounded
                    : Icons.check_circle_outline_rounded,
                size: 14,
                color: fg,
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  waiting
                      ? s.t('확인 필요 $count건', '$count need you')
                      : s.t('확인 필요 없음', 'Nothing needs you'),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 13,
                    height: 1.2,
                    fontWeight: FontWeight.w700,
                    fontFeatures: const [FontFeature.tabularFigures()],
                    color: fg,
                  ),
                ),
              ),
            ],
          ),
          if (approvals.isNotEmpty) ...[
            const SizedBox(height: 8),
            for (final approval in approvals.take(maxRows))
              HubBotActionRow(
                rowKey: ValueKey('chat-quick-tools-approval-${approval.id}'),
                title: approval.title.trim().isNotEmpty
                    ? approval.title.trim()
                    : approval.summary.trim(),
                subtitle: approval.requesterAlias,
                openLabel: s.t('열기', 'Open'),
                surface: isDark
                    ? AppColors.docSurfaceDark
                    : AppColors.docSurfaceLight,
                onTap: () => onOpenApproval(approval),
              ),
            if (rest > 0)
              TextButton(
                key: const ValueKey('chat-quick-tools-more-approvals-btn'),
                style: TextButton.styleFrom(
                  foregroundColor: amberFg,
                  minimumSize: const Size(48, 40),
                  padding: const EdgeInsets.symmetric(horizontal: 4),
                ),
                onPressed: onOpenOps,
                child: Text(
                  s.t('승인 $rest건 더 보기', '$rest more approvals'),
                ),
              ),
            const SizedBox(height: 2),
          ] else if (waiting) ...[
            const SizedBox(height: 3),
            Text(
              s.t(
                '승인·멈춤 작업이 기다리고 있습니다.',
                'Approvals and blocked tasks are waiting.',
              ),
              maxLines: 2,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 11.5,
                height: 1.35,
                fontWeight: FontWeight.w500,
                color: amberBody,
              ),
            ),
            const SizedBox(height: 9),
          ] else
            const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: _SmallButton(
                  buttonKey: const ValueKey('chat-quick-tools-scan-btn'),
                  label: s.t('지금 점검', 'Scan now'),
                  fg: fg,
                  waiting: waiting,
                  onTap: onScan,
                ),
              ),
              const SizedBox(width: 6),
              Expanded(
                child: _SmallButton(
                  buttonKey: const ValueKey('chat-quick-tools-ops-btn'),
                  label: s.t('규칙·미션', 'Rules'),
                  fg: fg,
                  waiting: waiting,
                  onTap: onOpenOps,
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}

class _SmallButton extends StatelessWidget {
  const _SmallButton({
    required this.buttonKey,
    required this.label,
    required this.fg,
    required this.waiting,
    required this.onTap,
  });

  final Key buttonKey;
  final String label;
  final Color fg;
  final bool waiting;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    return Material(
      color: isDark ? const Color(0x1FFFFFFF) : Colors.white,
      borderRadius: BorderRadius.circular(AppRadius.sm),
      child: InkWell(
        key: buttonKey,
        borderRadius: BorderRadius.circular(AppRadius.sm),
        onTap: onTap,
        child: Container(
          constraints: const BoxConstraints(minHeight: 34),
          alignment: Alignment.center,
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 7),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(AppRadius.sm),
            border: Border.all(
              color: waiting
                  ? AppColors.docAmber.withValues(alpha: isDark ? 0.38 : 0.3)
                  : (isDark
                        ? AppColors.docHairlineDark
                        : AppColors.docHairlineLight),
            ),
          ),
          child: Text(
            label,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: 11.5,
              height: 1.15,
              fontWeight: FontWeight.w700,
              letterSpacing: -0.1,
              color: fg,
            ),
          ),
        ),
      ),
    );
  }
}
