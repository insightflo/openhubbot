import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../state/job_cards_feed.dart';
import '../theme/app_theme.dart';
import '../widgets/app_sheet.dart';
import '../widgets/job_card.dart';
import '../widgets/kubai_icon.dart';

/// Opens one job: the request, its steps, and what the person can do about it.
///
/// [onShowReply] jumps to the answer in chat; leave it out where that message
/// is not at hand.
Future<void> showJobProgressSheet(
  BuildContext context, {
  required JobCardsFeed feed,
  required HubBotJobCard card,
  required AppStrings strings,
  void Function(int messageId)? onShowReply,
}) => showAppModalBottomSheet<void>(
  context: context,
  showDragHandle: true,
  builder: (_) => _JobProgressSheet(
    feed: feed,
    initial: card,
    strings: strings,
    onShowReply: onShowReply,
  ),
);

class _JobProgressSheet extends StatefulWidget {
  const _JobProgressSheet({
    required this.feed,
    required this.initial,
    required this.strings,
    this.onShowReply,
  });

  final JobCardsFeed feed;
  final HubBotJobCard initial;
  final AppStrings strings;
  final void Function(int messageId)? onShowReply;

  @override
  State<_JobProgressSheet> createState() => _JobProgressSheetState();
}

class _JobProgressSheetState extends State<_JobProgressSheet> {
  late HubBotJobCard _card = widget.initial;
  late final TextEditingController _input = TextEditingController(
    text: widget.feed.drafts[widget.initial.id] ?? '',
  );

  /// What the last action was, to word its error.
  bool _stopping = false;

  AppStrings get _s => widget.strings;

  @override
  void initState() {
    super.initState();
    _input.addListener(() => widget.feed.drafts[_card.id] = _input.text);
  }

  @override
  void dispose() {
    _input.dispose();
    super.dispose();
  }

  Future<void> _send() async {
    final sent = _input.text;
    if (sent.trim().isEmpty) return;
    _stopping = false;
    final result = await widget.feed.sendInstruction(_card, sent.trim());
    if (!mounted || result != JobActionResult.ok) return;
    if (_input.text == sent) _input.clear();
  }

  void _accept() {
    _stopping = false;
    unawaited(
      widget.feed.sendInstruction(
        _card,
        _s.t(
              '방향이 달라졌다고 한 부분은 괜찮아요. 그대로 진행해 주세요: ',
              'The part flagged as off my request is fine. Please continue: ',
            ) +
            _card.directionNote,
        acceptDirection: true,
      ),
    );
  }

  Future<void> _confirmStop() async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(AppRadius.dialog),
        ),
        title: Text(_s.t('이 작업을 멈출까요?', 'Stop this job?')),
        content: Text(
          _s.t('지금까지 한 일은 되돌리지 않아요.', 'Work already done is not undone.'),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(context).pop(false),
            child: Text(_s.t('계속하기', 'Keep going')),
          ),
          TextButton(
            key: const ValueKey('job-stop-confirm-btn'),
            onPressed: () => Navigator.of(context).pop(true),
            child: Text(
              _s.t('멈추기', 'Stop'),
              style: TextStyle(color: JobColors.of(context).error),
            ),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    _stopping = true;
    await widget.feed.stop(_card);
  }

  String _failureText(JobActionResult failure) {
    if (failure == JobActionResult.alreadyFinishing) {
      return _s.t(
        '작업이 이미 마무리 중이라 더 받을 수 없어요.',
        'This job is already finishing and takes no more input.',
      );
    }
    return _stopping
        ? _s.t(
            '멈추지 못했어요. 잠시 뒤에 다시 해 주세요.',
            'Could not stop it. Please try again shortly.',
          )
        : _s.t(
            '전하지 못했어요. 잠시 뒤에 다시 해 주세요.',
            'Could not send it. Please try again shortly.',
          );
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: widget.feed,
      builder: (context, _) {
        _card = widget.feed.cardById(_card.id) ?? _card;
        final colors = JobColors.of(context);
        return ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: MediaQuery.sizeOf(context).height * 0.88,
          ),
          child: Column(
            key: ValueKey('job-sheet-${_card.id}'),
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              _buildHeader(colors),
              Divider(height: 1, color: colors.border),
              Flexible(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(20, 16, 20, 20),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: _buildBody(colors),
                  ),
                ),
              ),
              if (_card.isActive || widget.feed.failureOf(_card.id) != null)
                _buildFooter(colors),
            ],
          ),
        );
      },
    );
  }

  Widget _buildHeader(JobColors colors) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(20, 0, 8, 10),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Semantics(
                  header: true,
                  child: Text(
                    _card.titleText(_s),
                    style: TextStyle(
                      fontSize: 18,
                      height: 1.3,
                      fontWeight: FontWeight.w700,
                      color: colors.text,
                    ),
                  ),
                ),
                const SizedBox(height: 3),
                Text(
                  _card.summaryText(_s),
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                    color: _card.isFailed
                        ? colors.error
                        : (_card.isActive || _card.isCompleted
                              ? colors.accentText
                              : colors.muted),
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
              ],
            ),
          ),
          if (_card.isActive)
            TextButton(
              key: const ValueKey('job-stop-btn'),
              onPressed: widget.feed.isBusy ? null : _confirmStop,
              style: TextButton.styleFrom(
                foregroundColor: colors.error,
                minimumSize: const Size(48, 48),
              ),
              child: Text(_s.t('멈추기', 'Stop')),
            ),
        ],
      ),
    );
  }

  List<Widget> _buildBody(JobColors colors) {
    final active = _card.isActive;
    final showNow =
        active &&
        (_card.steps.isEmpty ||
            _card.waitingOn.isNotEmpty ||
            _card.blockedReason.isNotEmpty);
    final ending = _card.isCompleted
        ? _card.resultSummary
        : (_card.error.isNotEmpty ? _card.error : _card.resultSummary);
    final canJump = _card.replyMessageId > 0 && widget.onShowReply != null;
    final sections = <Widget>[
      _section(colors, _s.t('처음 부탁', 'Your request'), [
        Text(
          _card.request,
          style: TextStyle(
            fontSize: 15,
            height: 1.45,
            fontWeight: FontWeight.w500,
            color: colors.text,
          ),
        ),
      ]),
      if (showNow)
        Text(
          _card.nowText(_s),
          style: TextStyle(fontSize: 14, height: 1.45, color: colors.soft),
        ),
      if (_card.steps.isNotEmpty || _card.directionText(_s).isNotEmpty)
        _buildSteps(colors),
      if (_card.notes.isNotEmpty) _buildNotes(colors),
      if (!active && ending.isNotEmpty)
        _section(
          colors,
          _card.isCompleted
              ? _s.t('결과', 'Result')
              : _s.t('멈춘 이유', 'Why it stopped'),
          [
            Text(
              ending,
              style: TextStyle(fontSize: 14, height: 1.5, color: colors.soft),
            ),
            if (canJump)
              _JobTextLink(
                key: const ValueKey('job-show-reply-btn'),
                label: _s.t('대화에서 보기', 'Show in chat'),
                color: colors.accentText,
                onPressed: () {
                  final messageId = _card.replyMessageId;
                  Navigator.of(context).pop();
                  widget.onShowReply?.call(messageId);
                },
              ),
          ],
        ),
    ];
    return <Widget>[
      for (var index = 0; index < sections.length; index++) ...[
        if (index > 0) const SizedBox(height: 20),
        sections[index],
      ],
    ];
  }

  Widget _section(JobColors colors, String title, List<Widget> children) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          title,
          style: TextStyle(
            fontSize: 12.5,
            fontWeight: FontWeight.w600,
            color: colors.muted,
          ),
        ),
        const SizedBox(height: 5),
        ...children,
      ],
    );
  }

  Widget _buildSteps(JobColors colors) {
    final steps = _card.steps;
    final now = _card.currentStep;
    final detourAt = math.min(now, steps.length - 1);
    final label = _card.directionText(_s);
    final detour = <Widget>[
      if (label.isNotEmpty)
        _JobStepRow(
          kind: _JobStepKind.detour,
          isLast: steps.isEmpty,
          title: label,
          detail: _card.directionNote,
          extra: _card.isActive && _card.isOffRequest
              ? _buildDetourActions(colors)
              : const <Widget>[],
        ),
    ];
    _JobStepRow stepRow(int index) {
      final step = steps[index];
      final isNow = index == now && _card.isActive;
      return _JobStepRow(
        key: ValueKey('job-step-$index'),
        kind: step.isDone
            ? _JobStepKind.done
            : (isNow ? _JobStepKind.now : _JobStepKind.todo),
        isLast: index == steps.length - 1,
        title: step.title,
        detail: step.detail,
        stateLabel: step.isDone
            ? _s.t('끝남', 'Done')
            : (isNow
                  ? (_card.isWaiting
                        ? _s.t('진행 대기', 'Waiting')
                        : _s.t('지금 하는 중', 'In progress'))
                  : ''),
      );
    }

    return Column(
      children: [
        if (steps.isEmpty) ...detour,
        for (var index = 0; index < steps.length; index++) ...[
          if (index == detourAt) ...detour,
          stepRow(index),
        ],
      ],
    );
  }

  List<Widget> _buildDetourActions(JobColors colors) => <Widget>[
    const SizedBox(height: 2),
    Text(
      _s.t('허브봇에게 되돌리라고 알렸어요.', 'HubBot was told to return to it.'),
      style: TextStyle(fontSize: 13, height: 1.4, color: colors.soft),
    ),
    _JobTextLink(
      key: const ValueKey('job-accept-direction-btn'),
      label: _s.t('이대로 괜찮아요', 'This is fine'),
      color: colors.detourText,
      onPressed: widget.feed.isBusy ? null : _accept,
    ),
  ];

  Widget _buildNotes(JobColors colors) {
    final dark = Theme.of(context).brightness == Brightness.dark;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.end,
      children: [
        Text(
          _s.t('도중에 전한 말', 'What you added'),
          style: TextStyle(
            fontSize: 12.5,
            fontWeight: FontWeight.w600,
            color: colors.muted,
          ),
        ),
        for (final note in _card.notes)
          Container(
            margin: const EdgeInsets.only(top: 6, left: 32),
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            decoration: BoxDecoration(
              color: dark ? AppColors.myBubbleDark : AppColors.myBubbleLight,
              borderRadius: BorderRadius.circular(AppRadius.md),
            ),
            child: Text(
              note,
              style: TextStyle(
                fontSize: 14,
                height: 1.4,
                color: dark
                    ? AppColors.myBubbleTextDark
                    : AppColors.myBubbleText,
              ),
            ),
          ),
      ],
    );
  }

  Widget _buildFooter(JobColors colors) {
    final failure = widget.feed.failureOf(_card.id);
    return Container(
      padding: const EdgeInsets.fromLTRB(16, 10, 16, 12),
      decoration: BoxDecoration(
        border: Border(top: BorderSide(color: colors.border)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          if (failure != null)
            Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Semantics(
                liveRegion: true,
                child: Text(
                  _failureText(failure),
                  key: const ValueKey('job-action-error'),
                  style: TextStyle(fontSize: 13, color: colors.error),
                ),
              ),
            ),
          if (_card.isActive)
            Row(
              children: [
                Expanded(
                  child: TextField(
                    key: const ValueKey('job-instruction-input'),
                    controller: _input,
                    maxLength: 500,
                    minLines: 1,
                    maxLines: 3,
                    textInputAction: TextInputAction.send,
                    onSubmitted: (_) => unawaited(_send()),
                    decoration: InputDecoration(
                      counterText: '',
                      isDense: true,
                      hintText: _s.t('이 작업에 전할 말…', 'Tell this job…'),
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                FilledButton(
                  key: const ValueKey('job-instruction-send-btn'),
                  onPressed: widget.feed.isBusy
                      ? null
                      : () => unawaited(_send()),
                  child: Text(_s.t('전하기', 'Send')),
                ),
              ],
            ),
        ],
      ),
    );
  }
}

class _JobTextLink extends StatelessWidget {
  const _JobTextLink({
    super.key,
    required this.label,
    required this.color,
    required this.onPressed,
  });

  final String label;
  final Color color;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) => TextButton(
    onPressed: onPressed,
    style: TextButton.styleFrom(
      foregroundColor: color,
      padding: EdgeInsets.zero,
      minimumSize: const Size(48, 44),
      alignment: Alignment.centerLeft,
    ),
    child: Text(
      label,
      style: TextStyle(
        fontSize: 14,
        fontWeight: FontWeight.w700,
        decoration: TextDecoration.underline,
        decorationColor: color,
      ),
    ),
  );
}

enum _JobStepKind { done, now, todo, detour }

class _JobStepRow extends StatelessWidget {
  const _JobStepRow({
    super.key,
    required this.kind,
    required this.isLast,
    required this.title,
    this.detail = '',
    this.stateLabel = '',
    this.extra = const <Widget>[],
  });

  final _JobStepKind kind;
  final bool isLast;
  final String title;
  final String detail;

  /// Read by screen readers only; the mark shows it to everyone else.
  final String stateLabel;
  final List<Widget> extra;

  @override
  Widget build(BuildContext context) {
    final colors = JobColors.of(context);
    final lineColor = switch (kind) {
      _JobStepKind.done => colors.line,
      _JobStepKind.detour => colors.detour,
      _ => colors.border,
    };
    return Stack(
      children: [
        if (!isLast)
          Positioned(
            left: 10,
            top: 24,
            bottom: 0,
            child: Container(width: 2, color: lineColor),
          ),
        Padding(
          padding: EdgeInsets.only(bottom: isLast ? 0 : 16),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _buildMark(colors),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      title,
                      semanticsLabel: stateLabel.isEmpty
                          ? null
                          : '$title, $stateLabel',
                      style: TextStyle(
                        fontSize: 14.5,
                        height: 1.45,
                        fontWeight:
                            kind == _JobStepKind.now ||
                                kind == _JobStepKind.detour
                            ? FontWeight.w700
                            : FontWeight.w500,
                        color: switch (kind) {
                          _JobStepKind.detour => colors.detourText,
                          _JobStepKind.todo => colors.muted,
                          _ => colors.text,
                        },
                      ),
                    ),
                    if (detail.isNotEmpty)
                      Text(
                        detail,
                        style: TextStyle(
                          fontSize: 13,
                          height: 1.4,
                          color: colors.soft,
                        ),
                      ),
                    ...extra,
                  ],
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildMark(JobColors colors) {
    if (kind == _JobStepKind.done) {
      return SizedBox.square(
        dimension: 22,
        child: KubaiDuoIcon(
          KubaiIconName.check,
          size: 20,
          color: colors.accentText,
        ),
      );
    }
    final (color, width) = switch (kind) {
      _JobStepKind.now => (colors.line, 5.0),
      _JobStepKind.detour => (colors.detour, 5.0),
      _ => (colors.muted, 2.0),
    };
    return Container(
      width: 22,
      height: 22,
      decoration: BoxDecoration(
        shape: BoxShape.circle,
        color: colors.surface,
        border: Border.all(color: color, width: width),
      ),
    );
  }
}
