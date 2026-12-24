// Stage 4 PR-1c: lightweight teal onboarding tour, the mobile counterpart of
// Web `09-onboarding-tour.js`. Stop order and KO/EN copy follow the Web file,
// except stop 3: the mobile Inbox lives elsewhere and has its own lanes.
//
// Flow: an entry point calls [showOnboardingSpotlightTour]; "Skip" persists
// [kTourDismissedPrefKey], "Done" closes and runs `onComplete` (the caller opens
// the add-bot picker), and back / barrier tap closes without persisting.
// The tour is never shown automatically on app launch.
//
// When the entry point can see the real navigation tabs (explicit `targetKeys`
// or an [OnboardingTourTargets] ancestor), each stop dims the screen, cuts out
// the matching tab and anchors the card next to it. Otherwise the card is
// centered.

import 'dart:math' as math;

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
    koTitle: '인박스에서 결정할 일 모아보기',
    koBody: '봇·설정 탭의 빠른 동작 > 인박스에서 결정·막힘·회신·활동을 확인합니다.',
    enTitle: 'Handle decisions in Inbox',
    enBody:
        'Open Manage > Quick Actions > Inbox to check Decide, Unblock, Respond, and Activity.',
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

/// Per-stop spotlight targets (same order as the stops), provided by the shell
/// that owns the navigation tabs so replay buttons below it can anchor too.
class OnboardingTourTargets extends InheritedWidget {
  const OnboardingTourTargets({
    super.key,
    required this.targetKeys,
    required super.child,
  });

  final List<GlobalKey?> targetKeys;

  @override
  bool updateShouldNotify(OnboardingTourTargets oldWidget) => false;
}

const double _kEdgeMargin = 12;
const double _kCalloutMaxWidth = 420;
const Size _kCutoutSize = Size(56, 40);

/// Global rect to cut out around the widget behind [key], or null when it is
/// not mounted or laid out. The overlay is full screen, so global coordinates
/// are its local coordinates.
Rect? _cutoutRect(GlobalKey? key, Size viewport) {
  final box = key?.currentContext?.findRenderObject();
  if (box is! RenderBox || !box.attached || !box.hasSize || box.size.isEmpty) {
    return null;
  }
  final icon = box.localToGlobal(Offset.zero) & box.size;
  final rect = Rect.fromCenter(
    center: icon.center,
    width: _kCutoutSize.width,
    height: _kCutoutSize.height,
  ).intersect(Offset.zero & viewport);
  return rect.width > 0 && rect.height > 0 ? rect : null;
}

/// Dimmed backdrop with a rounded-rect hole and teal ring over [targetRect].
class OnboardingSpotlightPainter extends CustomPainter {
  const OnboardingSpotlightPainter({required this.targetRect});

  final Rect targetRect;

  @override
  void paint(Canvas canvas, Size size) {
    final hole = RRect.fromRectAndRadius(
      targetRect,
      const Radius.circular(AppRadius.md),
    );
    canvas.drawPath(
      Path()
        ..fillType = PathFillType.evenOdd
        ..addRect(Offset.zero & size)
        ..addRRect(hole),
      Paint()..color = Colors.black.withValues(alpha: 0.6),
    );
    canvas.drawRRect(
      // Deflated so the 2px ring stays on screen at the viewport edge.
      hole.deflate(1),
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2
        ..color = AppColors.teal,
    );
  }

  @override
  bool shouldRepaint(OnboardingSpotlightPainter oldDelegate) =>
      oldDelegate.targetRect != targetRect;
}

/// Places the callout above a bottom-bar target, or to the right of a rail
/// target, always inside [bounds].
class _CalloutLayout extends SingleChildLayoutDelegate {
  const _CalloutLayout({
    required this.target,
    required this.bounds,
    required this.beside,
  });

  final Rect target;
  final Rect bounds;
  final bool beside;

  Rect get _area => beside
      ? Rect.fromLTRB(
          math.max(bounds.left, target.right + _kEdgeMargin),
          bounds.top,
          bounds.right,
          bounds.bottom,
        )
      : Rect.fromLTRB(
          bounds.left,
          bounds.top,
          bounds.right,
          math.min(bounds.bottom, target.top - _kEdgeMargin),
        );

  @override
  BoxConstraints getConstraintsForChild(BoxConstraints constraints) {
    final area = _area;
    final width = math.max(0.0, math.min(area.width, _kCalloutMaxWidth));
    return BoxConstraints(
      minWidth: width,
      maxWidth: width,
      maxHeight: math.max(0.0, area.height),
    );
  }

  @override
  Offset getPositionForChild(Size size, Size childSize) {
    final area = _area;
    double fit(double value, double min, double max) =>
        value.clamp(min, math.max(min, max)).toDouble();
    if (beside) {
      return Offset(
        area.left,
        fit(
          target.center.dy - childSize.height / 2,
          area.top,
          area.bottom - childSize.height,
        ),
      );
    }
    return Offset(
      fit(
        target.center.dx - childSize.width / 2,
        area.left,
        area.right - childSize.width,
      ),
      math.max(area.top, area.bottom - childSize.height),
    );
  }

  @override
  bool shouldRelayout(_CalloutLayout oldDelegate) =>
      oldDelegate.target != target ||
      oldDelegate.bounds != bounds ||
      oldDelegate.beside != beside;
}

/// Shows the 4-stop tour. Unless [force] is true (explicit user request), does
/// nothing once the user has skipped it. [onComplete] runs only after "Done".
Future<void> showOnboardingSpotlightTour(
  BuildContext context, {
  required bool isKo,
  bool force = false,
  int initialStep = 0,
  VoidCallback? onComplete,
  List<GlobalKey?>? targetKeys,
}) async {
  // Read before the await, while [context] is certainly mounted.
  final keys =
      targetKeys ??
      context
          .getInheritedWidgetOfExactType<OnboardingTourTargets>()
          ?.targetKeys;
  if (!force && await isOnboardingTourDismissed()) return;
  if (!context.mounted) return;
  // Tabs hidden behind a sheet or pushed page must not be spotlighted.
  final anchorable =
      keys?.any((key) {
        final target = key?.currentContext;
        return target != null && (ModalRoute.of(target)?.isCurrent ?? false);
      }) ??
      false;
  final completed = await showDialog<bool>(
    context: context,
    // The anchored overlay paints its own backdrop in full-screen coordinates.
    barrierColor: anchorable ? Colors.transparent : null,
    useSafeArea: !anchorable,
    builder: (_) => _SpotlightTourDialog(
      isKo: isKo,
      initialStep: initialStep.clamp(0, _kTourStops.length - 1),
      targetKeys: anchorable ? keys : null,
    ),
  );
  if (completed == true) onComplete?.call();
}

class _SpotlightTourDialog extends StatefulWidget {
  const _SpotlightTourDialog({
    required this.isKo,
    required this.initialStep,
    this.targetKeys,
  });

  final bool isKo;
  final int initialStep;
  final List<GlobalKey?>? targetKeys;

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

    final card = SingleChildScrollView(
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
                onPressed: _step == 0 ? null : () => setState(() => _step--),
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
                child: Text(isLast ? _t('완료', 'Done') : _t('다음', 'Next')),
              ),
            ],
          ),
        ],
      ),
    );
    final shape = RoundedRectangleBorder(
      borderRadius: BorderRadius.circular(AppRadius.md),
      side: BorderSide(color: accent, width: 1.4),
    );

    final keys = widget.targetKeys;
    final key = keys != null && _step < keys.length ? keys[_step] : null;
    final viewport = MediaQuery.sizeOf(context);
    final target = _cutoutRect(key, viewport);
    if (keys != null) {
      // The tabs may move in this same frame (rotation, breakpoint change).
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && _cutoutRect(key, viewport) != target) setState(() {});
      });
    }

    if (target == null) {
      return Dialog(
        key: const ValueKey('onboarding-tour-dialog'),
        insetPadding: const EdgeInsets.all(16),
        shape: shape,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: _kCalloutMaxWidth),
          child: card,
        ),
      );
    }

    final padding = MediaQuery.paddingOf(context);
    return Stack(
      children: [
        Positioned.fill(
          child: GestureDetector(
            behavior: HitTestBehavior.opaque,
            onTap: () => _close(completed: false),
            child: CustomPaint(
              key: const ValueKey('onboarding-tour-spotlight'),
              painter: OnboardingSpotlightPainter(targetRect: target),
            ),
          ),
        ),
        Positioned.fill(
          child: CustomSingleChildLayout(
            delegate: _CalloutLayout(
              target: target,
              bounds: padding
                  .add(const EdgeInsets.all(_kEdgeMargin))
                  .resolve(Directionality.of(context))
                  .deflateRect(Offset.zero & viewport),
              beside:
                  key!.currentContext!
                      .findAncestorWidgetOfExactType<NavigationRail>() !=
                  null,
            ),
            child: Semantics(
              scopesRoute: true,
              explicitChildNodes: true,
              child: Material(
                key: const ValueKey('onboarding-tour-dialog'),
                color: Theme.of(context).colorScheme.surfaceContainerHigh,
                shape: shape,
                clipBehavior: Clip.antiAlias,
                child: card,
              ),
            ),
          ),
        ),
      ],
    );
  }
}
