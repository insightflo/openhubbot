// Stage 4 PR-1c: lightweight teal onboarding tour, the mobile counterpart of
// Web `09-onboarding-tour.js`. Stop order and KO/EN copy must stay identical to
// the Web file, so change both together.
//
// Flow: an entry point calls [showOnboardingSpotlightTour]; "Skip" persists
// [kTourDismissedPrefKey], "Done" closes and runs `onComplete` (the caller opens
// the add-bot picker), and back / barrier tap closes without persisting.
// The tour is never shown automatically on app launch.

import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../theme/app_theme.dart';

/// Shared with the Web dashboard. Independent of
/// `peers_bridge.onboardingDismissed`, which hides the setup checklist.
const String kTourDismissedPrefKey = 'peers_bridge.tourDismissed';

/// Whether the user skipped the tour. Storage failures count as "not skipped".
Future<bool> isOnboardingTourDismissed() async {
  try {
    final prefs = await SharedPreferences.getInstance();
    final value = prefs.get(kTourDismissedPrefKey);
    // '1' is the Web representation of the same flag.
    return value == true || value == '1';
  } catch (_) {
    return false;
  }
}

/// Persists or clears the skip flag. Storage failures are ignored so the tour
/// can always be closed.
Future<void> setOnboardingTourDismissed(bool dismissed) async {
  try {
    final prefs = await SharedPreferences.getInstance();
    if (dismissed) {
      await prefs.setBool(kTourDismissedPrefKey, true);
    } else {
      await prefs.remove(kTourDismissedPrefKey);
    }
  } catch (_) {}
}

typedef _TourStop = ({
  IconData icon,
  String koTitle,
  String koBody,
  String enTitle,
  String enBody,
});

const List<_TourStop> _kTourStops = [
  (
    icon: Icons.view_kanban_outlined,
    koTitle: '현황판에서 업무를 한눈에',
    koBody: '보드·리스트·일정으로 모든 업무 상태를 확인합니다.',
    enTitle: 'Track tasks on the Board',
    enBody: 'View all tasks across Board, List, and Schedule.',
  ),
  (
    icon: Icons.forum_outlined,
    koTitle: '대화방에서 봇과 협업',
    koBody: '허브봇과 1:1 또는 주제방에서 바로 지시하고 결과를 받습니다.',
    enTitle: 'Work with bots in Chat',
    enBody: 'Message HubBot directly or inside topic rooms.',
  ),
  (
    icon: Icons.inbox_outlined,
    koTitle: '인박스에서 승인·요약 모아보기',
    koBody: '승인·막힘·활동 피드·오늘 요약·공유 진척을 탭 4개로 한곳에서 확인합니다.',
    enTitle: 'Review approvals & summaries in Inbox',
    enBody:
        'Check approvals, activity feed, today summary, and shared progress in one 4-tab view.',
  ),
  (
    icon: Icons.smart_toy_outlined,
    koTitle: '첫 봇 추가하기',
    koBody: '봇 추가 마법사로 PC·클라우드·앱봇을 연결하세요. 연결 전에 허브봇이 로컬 환경을 먼저 확인합니다.',
    enTitle: 'Add your first bot',
    enBody:
        'Connect a PC, cloud, or app bot. HubBot checks your hub & local setup first.',
  ),
];

/// Shows the 4-stop tour. Unless [force] is true (explicit user request), does
/// nothing once the user has skipped it. [onComplete] runs only after "Done".
Future<void> showOnboardingSpotlightTour(
  BuildContext context, {
  required bool isKo,
  bool force = false,
  int initialStep = 0,
  VoidCallback? onComplete,
}) async {
  if (!force && await isOnboardingTourDismissed()) return;
  if (!context.mounted) return;
  final completed = await showDialog<bool>(
    context: context,
    builder: (_) => _SpotlightTourDialog(
      isKo: isKo,
      initialStep: initialStep.clamp(0, _kTourStops.length - 1),
    ),
  );
  if (completed == true) onComplete?.call();
}

class _SpotlightTourDialog extends StatefulWidget {
  const _SpotlightTourDialog({required this.isKo, required this.initialStep});

  final bool isKo;
  final int initialStep;

  @override
  State<_SpotlightTourDialog> createState() => _SpotlightTourDialogState();
}

class _SpotlightTourDialogState extends State<_SpotlightTourDialog> {
  late int _step = widget.initialStep;
  bool _closing = false;

  String _t(String ko, String en) => widget.isKo ? ko : en;

  Future<void> _close({required bool completed, bool skip = false}) async {
    // Guards against a double tap popping the route underneath the dialog.
    if (_closing) return;
    _closing = true;
    if (skip) await setOnboardingTourDismissed(true);
    // The dialog may already be gone (barrier tap) while the flag was saving.
    if (mounted && (ModalRoute.of(context)?.isCurrent ?? false)) {
      Navigator.of(context).pop(completed);
    }
  }

  @override
  Widget build(BuildContext context) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    final onAccent = isDark ? AppColors.darkOnTeal : Colors.white;
    final stop = _kTourStops[_step];
    final isLast = _step == _kTourStops.length - 1;
    final textButtonStyle = TextButton.styleFrom(
      foregroundColor: accent,
      minimumSize: const Size(48, 48),
      visualDensity: VisualDensity.standard,
      tapTargetSize: MaterialTapTargetSize.padded,
    );

    return Dialog(
      key: const ValueKey('onboarding-tour-dialog'),
      insetPadding: const EdgeInsets.all(16),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(AppRadius.md),
        side: BorderSide(color: accent, width: 1.4),
      ),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 420),
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Icon(stop.icon, size: 28, color: accent),
                  const Spacer(),
                  Text(
                    '${_step + 1} / ${_kTourStops.length}',
                    key: const ValueKey('onboarding-tour-progress'),
                    style: TextStyle(
                      color: accent,
                      fontWeight: FontWeight.w700,
                      fontFeatures: const [FontFeature.tabularFigures()],
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 12),
              Semantics(
                liveRegion: true,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Semantics(
                      header: true,
                      child: Text(
                        _t(stop.koTitle, stop.enTitle),
                        style: const TextStyle(
                          fontSize: 17,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                    const SizedBox(height: 8),
                    Text(
                      _t(stop.koBody, stop.enBody),
                      style: const TextStyle(fontSize: 13.5, height: 1.45),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 16),
              Wrap(
                alignment: WrapAlignment.end,
                spacing: 8,
                runSpacing: 4,
                children: [
                  TextButton(
                    key: const ValueKey('onboarding-tour-skip-btn'),
                    style: textButtonStyle,
                    onPressed: () => _close(completed: false, skip: true),
                    child: Text(_t('건너뛰기', 'Skip')),
                  ),
                  TextButton(
                    key: const ValueKey('onboarding-tour-prev-btn'),
                    style: textButtonStyle,
                    onPressed: _step == 0
                        ? null
                        : () => setState(() => _step--),
                    child: Text(_t('이전', 'Back')),
                  ),
                  FilledButton(
                    key: const ValueKey('onboarding-tour-next-btn'),
                    style: FilledButton.styleFrom(
                      backgroundColor: accent,
                      foregroundColor: onAccent,
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                      tapTargetSize: MaterialTapTargetSize.padded,
                    ),
                    onPressed: isLast
                        ? () => _close(completed: true)
                        : () => setState(() => _step++),
                    child: Text(
                      isLast ? _t('완료', 'Done') : _t('다음', 'Next'),
                    ),
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}
