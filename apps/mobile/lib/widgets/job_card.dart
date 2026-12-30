import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../theme/app_theme.dart';
import 'kubai_icon.dart';

/// Colors shared by the job card and the job sheet, per brightness.
class JobColors {
  const JobColors._({
    required this.surface,
    required this.border,
    required this.text,
    required this.soft,
    required this.muted,
    required this.line,
    required this.accentText,
    required this.badge,
    required this.detour,
    required this.detourText,
    required this.detourBadge,
    required this.error,
  });

  factory JobColors.of(BuildContext context) =>
      Theme.of(context).brightness == Brightness.dark ? _dark : _light;

  static const _dark = JobColors._(
    surface: AppColors.darkCard,
    border: AppColors.darkBorder,
    text: AppColors.darkText,
    soft: AppColors.darkSoft,
    muted: AppColors.darkMuted,
    line: AppColors.teal,
    accentText: AppColors.primaryText,
    badge: AppColors.primaryBg,
    detour: AppColors.amber,
    detourText: AppColors.amber,
    detourBadge: AppColors.alertStripDark,
    error: AppColors.rose,
  );

  static const _light = JobColors._(
    surface: AppColors.lightCard,
    border: AppColors.lightBorder,
    text: AppColors.lightText,
    soft: AppColors.slateLightText,
    muted: AppColors.lightMuted,
    line: AppColors.lightTeal,
    accentText: AppColors.lightTeal,
    badge: AppColors.myBubbleLight,
    detour: AppColors.amberLightText,
    detourText: AppColors.amberLightText,
    detourBadge: AppColors.alertStripLight,
    error: AppColors.roseLightText,
  );

  final Color surface;
  final Color border;
  final Color text;
  final Color soft;
  final Color muted;

  /// Finished stretch, current step and the card's outline.
  final Color line;
  final Color accentText;
  final Color badge;

  /// The stretch that left the request.
  final Color detour;
  final Color detourText;
  final Color detourBadge;
  final Color error;
}

/// Everyday wording for a job, shared by the card, the sheet and the board.
extension JobCardText on HubBotJobCard {
  String titleText(AppStrings s) =>
      title.isNotEmpty ? title : s.t('작업 #$id', 'Job #$id');

  String statusText(AppStrings s) => switch (status) {
    'queued' => s.t('곧 시작해요', 'Starting soon'),
    'waiting' =>
      blockedReason.isNotEmpty
          ? s.t('막혔어요', 'Blocked')
          : s.t('진행 대기', 'Waiting'),
    'completed' => s.t('끝났어요', 'Done'),
    'failed' => s.t('끝내지 못했어요', 'Not finished'),
    'cancelled' => s.t('멈췄어요', 'Stopped'),
    _ =>
      blockedReason.isNotEmpty
          ? s.t('막혔어요', 'Blocked')
          : s.t('진행 중', 'In progress'),
  };

  String stepCountText(AppStrings s) {
    final total = steps.length;
    if (total == 0) return '';
    if (!isActive) return s.t('$total단계', total == 1 ? '1 step' : '$total steps');
    final now = math.min(currentStep + 1, total);
    return s.t('$total단계 중 $now단계', 'Step $now of $total');
  }

  String durationText(AppStrings s) {
    final start = startedAt > 0 ? startedAt : createdAt;
    if (start <= 0 || finishedAt < start) return '';
    final minutes = ((finishedAt - start) / 60000).round();
    if (minutes < 1) return s.t('1분 안에 끝남', 'under a minute');
    if (minutes < 60) return s.t('$minutes분 걸림', 'took $minutes min');
    final hours = minutes ~/ 60;
    final rest = minutes % 60;
    return s.t('$hours시간 $rest분 걸림', 'took $hours h $rest min');
  }

  /// Status, steps and duration in one line.
  String summaryText(AppStrings s) => <String>[
    statusText(s),
    stepCountText(s),
    durationText(s),
  ].where((part) => part.isNotEmpty).join(' · ');

  /// What the job is doing now, most specific source first.
  String nowText(AppStrings s) {
    if (isQueued) {
      return s.t('앞선 작업이 끝나면 시작해요', 'Starts when earlier work ends');
    }
    if (blockedReason.isNotEmpty) return blockedReason;
    if (waitingOn.isNotEmpty) {
      final minutes = waitingSeconds ~/ 60;
      return minutes > 0
          ? s.t(
              '$waitingOn의 답을 $minutes분째 기다려요',
              'Waiting $minutes min for $waitingOn',
            )
          : s.t('$waitingOn의 답을 기다려요', 'Waiting for $waitingOn');
    }
    if (currentStep < steps.length) {
      final step = steps[currentStep];
      if (step.detail.isNotEmpty) return step.detail;
      if (isWaiting && progressDetail.isNotEmpty) return progressDetail;
      return step.title;
    }
    if (progressDetail.isNotEmpty) return progressDetail;
    if (isWaiting) {
      return s.t('다음 단계를 기다리고 있어요', 'Waiting for the next step');
    }
    return switch (activity) {
      'thinking' => s.t('다음 할 일을 정하고 있어요', 'Deciding what to do next'),
      'planning' => s.t('단계를 정리하고 있어요', 'Organizing the steps'),
      'reports' => s.t('보고서를 살펴보고 있어요', 'Reading reports'),
      'history' => s.t('지난 대화를 찾아보고 있어요', 'Searching past chats'),
      'ledger' => s.t('함께 쓰는 기록을 확인하고 있어요', 'Checking shared records'),
      'bot' => s.t('다른 봇에게 확인하고 있어요', 'Checking with another bot'),
      'web' => s.t('웹에서 찾아보고 있어요', 'Looking it up on the web'),
      _ => s.t('작업하고 있어요', 'Working on it'),
    };
  }

  /// Empty while the job follows the request, or the person said it is fine.
  String directionText(AppStrings s) => switch (direction) {
    HubBotJobDirection.offRequest => s.t(
      '부탁에서 벗어난 것 같아요',
      'This may be off your request',
    ),
    HubBotJobDirection.backOnTrack => s.t(
      '부탁에서 벗어났다가 되돌아왔어요',
      'Drifted, then came back to your request',
    ),
    _ => '',
  };
}

/// One job in the chat: steps and the current activity while it runs, a
/// single quiet line once it is over.
class JobCardTile extends StatelessWidget {
  const JobCardTile({
    super.key,
    required this.card,
    required this.strings,
    required this.onTap,
  });

  final HubBotJobCard card;
  final AppStrings strings;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final colors = JobColors.of(context);
    final active = card.isActive;
    final outline = !active
        ? colors.border
        : (card.blockedReason.isNotEmpty ? colors.detour : colors.line);
    final radius = BorderRadius.circular(
      active ? AppRadius.card : AppRadius.sm,
    );
    return Semantics(
      button: true,
      child: Material(
        color: colors.surface,
        shape: RoundedRectangleBorder(
          borderRadius: radius,
          side: BorderSide(color: outline),
        ),
        child: InkWell(
          borderRadius: radius,
          onTap: onTap,
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 44),
            child: active
                ? _buildActive(colors)
                : _buildFinished(colors),
          ),
        ),
      ),
    );
  }

  Widget _buildActive(JobColors colors) {
    final s = strings;
    final count = card.stepCountText(s);
    final direction = card.directionText(s);
    return Padding(
      padding: const EdgeInsets.fromLTRB(14, 12, 14, 13),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 4,
            crossAxisAlignment: WrapCrossAlignment.center,
            children: [
              _JobStatusBadge(card: card, strings: s),
              if (count.isNotEmpty)
                Text(
                  count,
                  style: TextStyle(
                    fontSize: 12.5,
                    color: colors.muted,
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
            ],
          ),
          const SizedBox(height: 7),
          Text(
            card.titleText(s),
            style: TextStyle(
              fontSize: 15,
              height: 1.35,
              fontWeight: FontWeight.w700,
              color: colors.text,
            ),
          ),
          if (card.steps.length > 1) ...[
            const SizedBox(height: 9),
            JobRail(card: card, strings: s),
          ],
          const SizedBox(height: 6),
          Text(
            card.nowText(s),
            maxLines: 3,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(fontSize: 13.5, height: 1.4, color: colors.soft),
          ),
          if (direction.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              card.isOffRequest && card.directionNote.isNotEmpty
                  ? '$direction: ${card.directionNote}'
                  : direction,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 13.5,
                height: 1.4,
                fontWeight: FontWeight.w600,
                color: colors.detourText,
              ),
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildFinished(JobColors colors) {
    final s = strings;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
      child: Row(
        children: [
          _JobEndIcon(card: card, colors: colors),
          const SizedBox(width: 9),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  card.titleText(s),
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 13.5,
                    height: 1.35,
                    fontWeight: FontWeight.w600,
                    color: colors.text,
                  ),
                ),
                Text(
                  card.summaryText(s),
                  style: TextStyle(
                    fontSize: 12,
                    height: 1.35,
                    color: colors.muted,
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
                if (card.isOffRequest)
                  Text(
                    card.directionText(s),
                    style: TextStyle(
                      fontSize: 12,
                      height: 1.35,
                      fontWeight: FontWeight.w600,
                      color: colors.detourText,
                    ),
                  ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}

class _JobStatusBadge extends StatelessWidget {
  const _JobStatusBadge({required this.card, required this.strings});

  final HubBotJobCard card;
  final AppStrings strings;

  @override
  Widget build(BuildContext context) {
    final colors = JobColors.of(context);
    final blocked = card.blockedReason.isNotEmpty && !card.isQueued;
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 2),
      decoration: BoxDecoration(
        color: blocked ? colors.detourBadge : colors.badge,
        borderRadius: BorderRadius.circular(AppRadius.pill),
      ),
      child: Text(
        card.statusText(strings),
        style: TextStyle(
          fontSize: 12,
          height: 1.35,
          fontWeight: FontWeight.w700,
          color: blocked ? colors.detourText : colors.accentText,
        ),
      ),
    );
  }
}

class _JobEndIcon extends StatelessWidget {
  const _JobEndIcon({required this.card, required this.colors});

  final HubBotJobCard card;
  final JobColors colors;

  @override
  Widget build(BuildContext context) {
    if (card.isCompleted) {
      return KubaiDuoIcon(
        KubaiIconName.check,
        size: 18,
        color: colors.accentText,
      );
    }
    if (card.isFailed) {
      return KubaiDuoIcon(
        KubaiIconName.warning,
        size: 18,
        color: colors.error,
      );
    }
    return Icon(Icons.stop_circle_outlined, size: 18, color: colors.muted);
  }
}

/// Steps as dots on a line. A detour bends the stretch before the current step.
class JobRail extends StatelessWidget {
  const JobRail({super.key, required this.card, required this.strings});

  final HubBotJobCard card;
  final AppStrings strings;

  @override
  Widget build(BuildContext context) {
    final direction = card.directionText(strings);
    return Semantics(
      image: true,
      label: <String>[
        card.stepCountText(strings),
        direction,
      ].where((part) => part.isNotEmpty).join(', '),
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 320),
        child: CustomPaint(
          key: ValueKey('job-rail-${card.id}'),
          size: Size(double.infinity, direction.isEmpty ? 16 : 28),
          painter: _JobRailPainter(
            total: card.steps.length,
            current: card.currentStep,
            detour: direction.isNotEmpty,
            colors: JobColors.of(context),
          ),
        ),
      ),
    );
  }
}

class _JobRailPainter extends CustomPainter {
  const _JobRailPainter({
    required this.total,
    required this.current,
    required this.detour,
    required this.colors,
  });

  final int total;
  final int current;
  final bool detour;
  final JobColors colors;

  @override
  void paint(Canvas canvas, Size size) {
    if (total < 2) return;
    const y = 8.0;
    const inset = 8.0;
    double x(int index) =>
        inset + (size.width - inset * 2) * index / (total - 1);
    Paint stroke(Color color, double width) => Paint()
      ..color = color
      ..style = PaintingStyle.stroke
      ..strokeWidth = width
      ..strokeCap = StrokeCap.round;

    final bent = detour ? current.clamp(1, total - 1) : -1;
    for (var index = 1; index < total; index++) {
      final from = x(index - 1);
      final to = x(index);
      if (index != bent) {
        canvas.drawLine(
          Offset(from, y),
          Offset(to, y),
          index <= current
              ? stroke(colors.line, 3)
              : stroke(colors.muted, 2),
        );
        continue;
      }
      final dots = Paint()..color = colors.muted;
      for (var at = from + 9; at < to - 7; at += 6) {
        canvas.drawCircle(Offset(at, y), 1, dots);
      }
      final bend = (to - from) * 0.28;
      final low = size.height - 4;
      canvas.drawPath(
        Path()
          ..moveTo(from, y)
          ..cubicTo(from + bend, y, from + bend / 2, low, from + bend * 1.6, low)
          ..lineTo(to - bend * 1.6, low)
          ..cubicTo(to - bend / 2, low, to - bend, y, to, y),
        stroke(colors.detour, 3),
      );
    }
    for (var index = 0; index < total; index++) {
      final center = Offset(x(index), y);
      if (index < current) {
        canvas.drawCircle(center, 4.5, Paint()..color = colors.line);
        continue;
      }
      final isNow = index == current;
      canvas.drawCircle(center, isNow ? 6 : 4.5, Paint()..color = colors.surface);
      canvas.drawCircle(
        center,
        isNow ? 5.5 : 4,
        isNow ? stroke(colors.line, 3.5) : stroke(colors.muted, 2),
      );
    }
  }

  @override
  bool shouldRepaint(_JobRailPainter old) =>
      old.total != total ||
      old.current != current ||
      old.detour != detour ||
      old.colors != colors;
}
