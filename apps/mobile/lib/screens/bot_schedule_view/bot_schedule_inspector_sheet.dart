part of '../bot_schedule_view.dart';

/// Bottom-sheet inspector highlighting "왜 하는가 (배경/목적)" + 1-tap 4-status
/// switcher (with inline deferral picker) + Edit / Delete actions.
class _BotScheduleInspectorSheet extends StatefulWidget {
  const _BotScheduleInspectorSheet({
    required this.controller,
    required this.initialItem,
    required this.onEditRequested,
    required this.onDeleted,
  });

  final HubController controller;
  final BotScheduleItem initialItem;
  final ValueChanged<BotScheduleItem> onEditRequested;
  final VoidCallback onDeleted;

  @override
  State<_BotScheduleInspectorSheet> createState() =>
      _BotScheduleInspectorSheetState();
}

class _BotScheduleInspectorSheetState
    extends State<_BotScheduleInspectorSheet> {
  bool _saving = false;
  String? _error;
  bool _showDeferForm = false;
  late DateTime _deferDate;
  late TimeOfDay _deferTime;
  final TextEditingController _deferReasonCtrl = TextEditingController();

  @override
  void initState() {
    super.initState();
    final base =
        widget.initialItem.scheduledAtLocal ??
        DateTime.now().add(const Duration(hours: 1));
    final suggested = base.add(const Duration(hours: 2));
    _deferDate = DateTime(suggested.year, suggested.month, suggested.day);
    _deferTime = TimeOfDay(hour: suggested.hour, minute: suggested.minute);
    _deferReasonCtrl.text = widget.initialItem.deferReason;
  }

  @override
  void dispose() {
    _deferReasonCtrl.dispose();
    super.dispose();
  }

  BotScheduleItem _currentItem() {
    for (final s in widget.controller.botSchedules) {
      if (s.id == widget.initialItem.id) return s;
    }
    return widget.initialItem;
  }

  Future<void> _setStatus(BotScheduleItem item, String targetStatus) async {
    if (targetStatus == 'deferred') {
      setState(() {
        _showDeferForm = true;
        _error = null;
      });
      return;
    }
    setState(() {
      _saving = true;
      _error = null;
      _showDeferForm = false;
    });
    try {
      await widget.controller.updateBotSchedule(item.id, status: targetStatus);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e is HubApiException ? e.message : e.toString();
      });
    } finally {
      if (mounted) {
        setState(() => _saving = false);
      }
    }
  }

  Future<void> _submitDefer(BotScheduleItem item) async {
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      final newDt = DateTime(
        _deferDate.year,
        _deferDate.month,
        _deferDate.day,
        _deferTime.hour,
        _deferTime.minute,
      );
      await widget.controller.updateBotSchedule(
        item.id,
        status: 'deferred',
        scheduledAt: newDt.toUtc().toIso8601String(),
        deferReason: _deferReasonCtrl.text.trim(),
      );
      if (!mounted) return;
      setState(() => _showDeferForm = false);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e is HubApiException ? e.message : e.toString();
      });
    } finally {
      if (mounted) {
        setState(() => _saving = false);
      }
    }
  }

  Future<void> _applyQuickTimingUpdate(
    BotScheduleItem item, {
    int? shiftMinutes,
    int? durationMin,
  }) async {
    final startLocal = item.scheduledAtLocal;
    if (startLocal == null) return;
    final shifted = shiftMinutes == null
        ? startLocal
        : startLocal.add(Duration(minutes: shiftMinutes));
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await widget.controller.updateBotSchedule(
        item.id,
        scheduledAt: shifted.toUtc().toIso8601String(),
        durationMin: durationMin ?? item.durationMin,
      );
    } catch (e) {
      if (!mounted) return;
      final message = e is HubApiException ? e.message : e.toString();
      final s = AppStrings.of(context, widget.controller);
      setState(() => _error = message);
      ScaffoldMessenger.of(context)
        ..hideCurrentSnackBar()
        ..showSnackBar(
          SnackBar(
            content: Text(
              s.t(
                '일정 변경을 되돌렸습니다: $message',
                'Schedule change rolled back: $message',
              ),
            ),
          ),
        );
    } finally {
      if (mounted) setState(() => _saving = false);
    }
  }

  Widget _quickTimingChip({
    required Key key,
    required String label,
    required _KlicPalette p,
    required VoidCallback onPressed,
  }) {
    return SizedBox(
      height: 48,
      child: OutlinedButton(
        key: key,
        style: OutlinedButton.styleFrom(
          minimumSize: const Size(48, 48),
          foregroundColor: p.ink,
          side: BorderSide(color: p.border),
          padding: const EdgeInsets.symmetric(horizontal: 10),
        ),
        onPressed: _saving ? null : onPressed,
        child: Text(
          label,
          maxLines: 1,
          style: const TextStyle(
            fontSize: 12,
            fontFeatures: [FontFeature.tabularFigures()],
          ),
        ),
      ),
    );
  }

  Future<void> _confirmAndDelete(BotScheduleItem item) async {
    final s = AppStrings.of(context, widget.controller);
    final p = _KlicPalette.of(context);
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dlgCtx) => AlertDialog(
        title: Text(s.t('일정 삭제', 'Delete schedule')),
        content: Text(
          s.t(
            '"${item.title}" 일정을 삭제할까요? 이 작업은 되돌릴 수 없습니다.',
            'Delete "${item.title}"? This action cannot be undone.',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.of(dlgCtx).pop(false),
            child: Text(s.t('취소', 'Cancel')),
          ),
          FilledButton(
            key: const ValueKey('schedule-delete-confirm-btn'),
            style: FilledButton.styleFrom(backgroundColor: p.danger),
            onPressed: () => Navigator.of(dlgCtx).pop(true),
            child: Text(s.t('삭제', 'Delete')),
          ),
        ],
      ),
    );
    if (!mounted || confirmed != true) return;
    setState(() {
      _saving = true;
      _error = null;
    });
    try {
      await widget.controller.deleteBotSchedule(item.id);
      if (!mounted) return;
      Navigator.of(context).pop();
      widget.onDeleted();
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _error = e is HubApiException ? e.message : e.toString();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = _KlicPalette.of(context);
    final s = AppStrings.of(context, widget.controller);
    final bottomInset = MediaQuery.viewInsetsOf(context).bottom;

    return AnimatedBuilder(
      animation: widget.controller,
      builder: (context, _) {
        final item = _currentItem();
        final token = p.statusToken(item.status);
        final startLocal = item.scheduledAtLocal;
        final endLocal = item.endAtLocal;
        final deferredFromLocal = item.deferredFromLocal;
        final lastWakeupLocal = item.lastWakeupAtLocal;
        final hasWakeup = item.wakeupCount > 0 || lastWakeupLocal != null;
        final String wakeupValue;
        if (!hasWakeup) {
          wakeupValue = s.t('미발송', 'None');
        } else if (lastWakeupLocal != null && item.wakeupCount > 0) {
          final formatted = _formatDateTimeFull(s, lastWakeupLocal);
          wakeupValue = s.t(
            '마지막 $formatted · 총 ${item.wakeupCount}회',
            'Last $formatted · ${item.wakeupCount}x',
          );
        } else if (lastWakeupLocal != null) {
          final formatted = _formatDateTimeFull(s, lastWakeupLocal);
          wakeupValue = s.t('마지막 $formatted', 'Last $formatted');
        } else {
          wakeupValue = s.t('총 ${item.wakeupCount}회', '${item.wakeupCount}x');
        }

        return Align(
          alignment: Alignment.bottomCenter,
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 560),
            child: Container(
              key: const ValueKey('schedule-inspector-sheet'),
              decoration: BoxDecoration(
                color: p.panel,
                borderRadius: const BorderRadius.vertical(
                  top: Radius.circular(24),
                ),
                border: Border.all(color: p.border),
              ),
              child: SafeArea(
                top: false,
                child: SingleChildScrollView(
                  padding: EdgeInsets.fromLTRB(20, 12, 20, 20 + bottomInset),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Center(
                        child: Container(
                          width: 40,
                          height: 4,
                          margin: const EdgeInsets.only(bottom: 14),
                          decoration: BoxDecoration(
                            color: p.border,
                            borderRadius: BorderRadius.circular(999),
                          ),
                        ),
                      ),
                      // Status badge + theme pill + close
                      Row(
                        children: [
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 10,
                              vertical: 4,
                            ),
                            decoration: BoxDecoration(
                              color: token.bg,
                              borderRadius: BorderRadius.circular(999),
                              border: Border.all(color: token.border),
                            ),
                            child: Text(
                              '${item.isDeferred ? '↪ ' : ''}${_statusLabel(s, item.status)}',
                              style: TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w700,
                                color: token.fg,
                              ),
                            ),
                          ),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Align(
                              alignment: Alignment.centerLeft,
                              child: Container(
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 9,
                                  vertical: 4,
                                ),
                                decoration: BoxDecoration(
                                  color: p.soft,
                                  borderRadius: BorderRadius.circular(8),
                                  border: Border.all(color: p.border),
                                ),
                                child: Text(
                                  item.theme,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(
                                    fontSize: 12,
                                    fontWeight: FontWeight.w600,
                                    color: p.muted,
                                  ),
                                ),
                              ),
                            ),
                          ),
                          IconButton(
                            style: IconButton.styleFrom(
                              minimumSize: const Size(48, 48),
                            ),
                            tooltip: s.t('닫기', 'Close'),
                            onPressed: () => Navigator.of(context).pop(),
                            icon: Icon(Icons.close_rounded, color: p.muted),
                          ),
                        ],
                      ),
                      const SizedBox(height: 8),
                      // Bold title
                      Text(
                        item.title,
                        style: TextStyle(
                          fontSize: 19,
                          fontWeight: FontWeight.w800,
                          color: p.ink,
                          height: 1.25,
                        ),
                      ),
                      const SizedBox(height: 14),
                      // Prominent highlighted "왜 하는가 (배경/목적)" box
                      Container(
                        key: const ValueKey('schedule-inspector-why-box'),
                        padding: const EdgeInsets.all(14),
                        decoration: BoxDecoration(
                          color: p.selected,
                          borderRadius: BorderRadius.circular(14),
                          border: Border.all(
                            color: p.accent.withValues(alpha: 0.45),
                            width: 1.2,
                          ),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Row(
                              children: [
                                Icon(
                                  Icons.lightbulb_rounded,
                                  size: 16,
                                  color: p.accent,
                                ),
                                const SizedBox(width: 6),
                                Expanded(
                                  child: Text(
                                    s.t(
                                      '왜 하는가 (배경/목적)',
                                      'Why (Background / Goal)',
                                    ),
                                    style: TextStyle(
                                      fontSize: 12,
                                      fontWeight: FontWeight.w800,
                                      color: p.accent,
                                    ),
                                  ),
                                ),
                              ],
                            ),
                            const SizedBox(height: 6),
                            Text(
                              item.why,
                              style: TextStyle(
                                fontSize: 14,
                                fontWeight: FontWeight.w600,
                                color: p.ink,
                                height: 1.45,
                              ),
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(height: 16),
                      Text(
                        s.t('시작 시간 빠르게 조정', 'Quick start shift'),
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                          color: p.muted,
                        ),
                      ),
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 8,
                        runSpacing: 8,
                        children: [
                          for (final shift in const [-15, 15, 30, 60])
                            _quickTimingChip(
                              key: ValueKey(
                                'schedule-shift-${shift < 0 ? 'minus' : 'plus'}-${shift.abs()}',
                              ),
                              label: '${shift < 0 ? '-' : '+'}${shift.abs()}분',
                              p: p,
                              onPressed: () => unawaited(
                                _applyQuickTimingUpdate(
                                  item,
                                  shiftMinutes: shift,
                                ),
                              ),
                            ),
                        ],
                      ),
                      const SizedBox(height: 12),
                      Text(
                        s.t('소요 시간 빠르게 조정', 'Quick duration'),
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                          color: p.muted,
                        ),
                      ),
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 8,
                        runSpacing: 8,
                        children: [
                          for (final duration in const [30, 60, 90])
                            _quickTimingChip(
                              key: ValueKey(
                                'schedule-inspector-duration-$duration',
                              ),
                              label: '$duration분',
                              p: p,
                              onPressed: () => unawaited(
                                _applyQuickTimingUpdate(
                                  item,
                                  durationMin: duration,
                                ),
                              ),
                            ),
                        ],
                      ),
                      const SizedBox(height: 16),
                      // 1-tap 4-status switcher
                      Text(
                        s.t('상태 변경', 'Change status'),
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                          color: p.muted,
                        ),
                      ),
                      const SizedBox(height: 8),
                      Row(
                        children: [
                          for (final st in kBotScheduleStatuses) ...[
                            if (st != kBotScheduleStatuses.first)
                              const SizedBox(width: 6),
                            Expanded(
                              child: _buildStatusSwitchPill(
                                p: p,
                                s: s,
                                item: item,
                                status: st,
                              ),
                            ),
                          ],
                        ],
                      ),
                      // Inline deferral form when 이연 tapped
                      if (_showDeferForm) ...[
                        const SizedBox(height: 12),
                        Container(
                          key: const ValueKey('schedule-inspector-defer-form'),
                          padding: const EdgeInsets.all(12),
                          decoration: BoxDecoration(
                            color: p.soft,
                            borderRadius: BorderRadius.circular(12),
                            border: Border.all(
                              color: p.statusToken('deferred').border,
                            ),
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.stretch,
                            children: [
                              Text(
                                s.t('이연 일정 및 사유', 'Reschedule & defer reason'),
                                style: TextStyle(
                                  fontSize: 12.5,
                                  fontWeight: FontWeight.w700,
                                  color: p.statusToken('deferred').fg,
                                ),
                              ),
                              const SizedBox(height: 8),
                              Row(
                                children: [
                                  Expanded(
                                    child: OutlinedButton.icon(
                                      style: OutlinedButton.styleFrom(
                                        minimumSize: const Size(48, 48),
                                        foregroundColor: p.ink,
                                        side: BorderSide(color: p.border),
                                      ),
                                      onPressed: () async {
                                        final picked = await showDatePicker(
                                          context: context,
                                          initialDate: _deferDate,
                                          firstDate: DateTime(2024),
                                          lastDate: DateTime(2035),
                                        );
                                        if (!mounted || picked == null) return;
                                        setState(() => _deferDate = picked);
                                      },
                                      icon: const Icon(
                                        Icons.calendar_today_rounded,
                                        size: 16,
                                      ),
                                      label: Text(
                                        '${_deferDate.year}-${_pad2(_deferDate.month)}-${_pad2(_deferDate.day)}',
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: const TextStyle(
                                          fontFeatures: [
                                            FontFeature.tabularFigures(),
                                          ],
                                        ),
                                      ),
                                    ),
                                  ),
                                  const SizedBox(width: 8),
                                  Expanded(
                                    child: OutlinedButton.icon(
                                      style: OutlinedButton.styleFrom(
                                        minimumSize: const Size(48, 48),
                                        foregroundColor: p.ink,
                                        side: BorderSide(color: p.border),
                                      ),
                                      onPressed: () async {
                                        final picked = await showTimePicker(
                                          context: context,
                                          initialTime: _deferTime,
                                        );
                                        if (!mounted || picked == null) return;
                                        setState(() => _deferTime = picked);
                                      },
                                      icon: const Icon(
                                        Icons.schedule_rounded,
                                        size: 16,
                                      ),
                                      label: Text(
                                        '${_pad2(_deferTime.hour)}:${_pad2(_deferTime.minute)}',
                                        style: const TextStyle(
                                          fontFeatures: [
                                            FontFeature.tabularFigures(),
                                          ],
                                        ),
                                      ),
                                    ),
                                  ),
                                ],
                              ),
                              const SizedBox(height: 8),
                              TextField(
                                key: const ValueKey(
                                  'schedule-inspector-defer-reason-field',
                                ),
                                controller: _deferReasonCtrl,
                                style: TextStyle(color: p.ink, fontSize: 13),
                                decoration: InputDecoration(
                                  isDense: true,
                                  filled: true,
                                  fillColor: p.panel,
                                  labelText: s.t('이연 사유', 'Defer reason'),
                                  hintText: s.t(
                                    '예: 선행 PR 머지 대기',
                                    'e.g. Waiting for upstream PR',
                                  ),
                                  border: OutlineInputBorder(
                                    borderRadius: BorderRadius.circular(10),
                                  ),
                                ),
                              ),
                              const SizedBox(height: 10),
                              Row(
                                mainAxisAlignment: MainAxisAlignment.end,
                                children: [
                                  TextButton(
                                    onPressed: _saving
                                        ? null
                                        : () => setState(
                                            () => _showDeferForm = false,
                                          ),
                                    child: Text(s.t('취소', 'Cancel')),
                                  ),
                                  const SizedBox(width: 8),
                                  FilledButton(
                                    key: const ValueKey(
                                      'schedule-inspector-defer-confirm-btn',
                                    ),
                                    style: FilledButton.styleFrom(
                                      minimumSize: const Size(48, 48),
                                      backgroundColor: p
                                          .statusToken('deferred')
                                          .solidFill,
                                      foregroundColor: p
                                          .statusToken('deferred')
                                          .solidInk,
                                    ),
                                    onPressed: _saving
                                        ? null
                                        : () => _submitDefer(item),
                                    child: Text(s.t('이연 저장', 'Save deferral')),
                                  ),
                                ],
                              ),
                            ],
                          ),
                        ),
                      ],
                      if (_error != null) ...[
                        const SizedBox(height: 10),
                        Text(
                          _error!,
                          style: TextStyle(
                            fontSize: 12.5,
                            color: p.danger,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ],
                      const SizedBox(height: 16),
                      // Metadata block
                      Container(
                        padding: const EdgeInsets.all(14),
                        decoration: BoxDecoration(
                          color: p.soft,
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: p.border),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            _metaRow(
                              p: p,
                              icon: Icons.smart_toy_outlined,
                              label: s.t('담당 봇', 'Bot'),
                              value: item.botName,
                            ),
                            const SizedBox(height: 8),
                            _metaRow(
                              p: p,
                              icon: Icons.schedule_rounded,
                              label: s.t('일정 시간', 'Scheduled'),
                              value: startLocal != null
                                  ? '${_formatDateTimeFull(s, startLocal)} – ${endLocal != null ? _formatHm(endLocal) : ''} (${item.durationMin}${s.t('분', 'm')})'
                                  : item.scheduledAt,
                            ),
                            const SizedBox(height: 8),
                            _metaRow(
                              rowKey: const ValueKey(
                                'schedule-inspector-wakeup-row',
                              ),
                              valueKey: const ValueKey(
                                'schedule-inspector-wakeup-value',
                              ),
                              p: p,
                              icon: Icons.notifications_active_outlined,
                              label: s.t('자동 깨우기', 'Auto-wakeup'),
                              value: wakeupValue,
                              mutedValue: !hasWakeup,
                            ),
                            if (deferredFromLocal != null ||
                                item.deferReason.trim().isNotEmpty) ...[
                              const SizedBox(height: 8),
                              _metaRow(
                                p: p,
                                icon: Icons.subdirectory_arrow_right_rounded,
                                label: s.t('이연 이력', 'Deferral'),
                                value: [
                                  if (deferredFromLocal != null &&
                                      startLocal != null)
                                    '${_formatDateTimeFull(s, deferredFromLocal)} → ${_formatDateTimeFull(s, startLocal)}',
                                  if (item.deferReason.trim().isNotEmpty)
                                    item.deferReason.trim(),
                                ].join('\n'),
                              ),
                            ],
                            if (item.details.trim().isNotEmpty) ...[
                              const SizedBox(height: 8),
                              _metaRow(
                                p: p,
                                icon: Icons.notes_rounded,
                                label: s.t('세부 내용', 'Details'),
                                value: item.details.trim(),
                              ),
                            ],
                          ],
                        ),
                      ),
                      const SizedBox(height: 16),
                      // Edit / Delete actions
                      Row(
                        children: [
                          Expanded(
                            child: OutlinedButton.icon(
                              key: const ValueKey(
                                'schedule-inspector-edit-btn',
                              ),
                              style: OutlinedButton.styleFrom(
                                minimumSize: const Size(48, 48),
                                foregroundColor: p.ink,
                                side: BorderSide(color: p.border),
                              ),
                              onPressed: _saving
                                  ? null
                                  : () => widget.onEditRequested(item),
                              icon: const Icon(Icons.edit_outlined, size: 18),
                              label: Text(s.t('편집', 'Edit')),
                            ),
                          ),
                          const SizedBox(width: 10),
                          Expanded(
                            child: OutlinedButton.icon(
                              key: const ValueKey(
                                'schedule-inspector-delete-btn',
                              ),
                              style: OutlinedButton.styleFrom(
                                minimumSize: const Size(48, 48),
                                foregroundColor: p.danger,
                                side: BorderSide(
                                  color: p.danger.withValues(alpha: 0.45),
                                ),
                              ),
                              onPressed: _saving
                                  ? null
                                  : () => _confirmAndDelete(item),
                              icon: const Icon(
                                Icons.delete_outline_rounded,
                                size: 18,
                              ),
                              label: Text(s.t('삭제', 'Delete')),
                            ),
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        );
      },
    );
  }

  Widget _buildStatusSwitchPill({
    required _KlicPalette p,
    required AppStrings s,
    required BotScheduleItem item,
    required String status,
  }) {
    final token = p.statusToken(status);
    final selected =
        item.status == status && !(status != 'deferred' && _showDeferForm);
    final label = status == 'deferred'
        ? '↪ ${_statusLabel(s, status)}'
        : _statusLabel(s, status);
    return InkWell(
      key: ValueKey('schedule-inspector-status-$status'),
      borderRadius: BorderRadius.circular(10),
      onTap: _saving ? null : () => _setStatus(item, status),
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 48),
        child: Container(
          alignment: Alignment.center,
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 8),
          decoration: BoxDecoration(
            color: selected ? token.solidFill : token.bg,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(
              color: selected ? token.solidFill : token.border,
              width: 1.2,
            ),
          ),
          child: Text(
            label,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w700,
              color: selected ? token.solidInk : token.fg,
            ),
          ),
        ),
      ),
    );
  }

  Widget _metaRow({
    Key? rowKey,
    Key? valueKey,
    required _KlicPalette p,
    required IconData icon,
    required String label,
    required String value,
    bool mutedValue = false,
  }) {
    return Row(
      key: rowKey,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Icon(icon, size: 16, color: p.muted),
        const SizedBox(width: 8),
        SizedBox(
          width: 76,
          child: Text(
            label,
            style: TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w600,
              color: p.muted,
            ),
          ),
        ),
        const SizedBox(width: 4),
        Expanded(
          child: Text(
            value,
            key: valueKey,
            style: TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w600,
              color: mutedValue ? p.muted : p.ink,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
        ),
      ],
    );
  }
}
