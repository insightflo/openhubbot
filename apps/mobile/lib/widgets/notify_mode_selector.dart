import 'package:flutter/material.dart';

import '../models/notify_mode.dart';

/// Compact 4-tier inline segmented pill selector (`전체 | 집중 | 결정만 | 끔`).
///
/// Uses the single brand accent (`#0F766E`, WCAG AA contrast >= 4.5:1 with
/// white text in both dark and light themes) with zero dropdowns.
class NotifyModeSelector extends StatelessWidget {
  const NotifyModeSelector({
    super.key,
    required this.value,
    required this.onChanged,
    this.english = false,
    this.enabled = true,
  });

  final String value;
  final ValueChanged<String> onChanged;
  final bool english;
  final bool enabled;

  static const Color _kTealAccent = Color(0xFF0F766E);

  @override
  Widget build(BuildContext context) {
    final active = normalizeNotifyMode(value);
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final bg = isDark ? const Color(0xFF1E293B) : const Color(0xFFF1F5F9);
    final border = isDark ? const Color(0xFF334155) : const Color(0xFFCBD5E1);
    final idleFg = isDark ? const Color(0xFFCBD5E1) : const Color(0xFF334155);

    return Semantics(
      label: english ? 'Alert mode' : '알림 모드',
      child: Container(
        padding: const EdgeInsets.all(2),
        decoration: BoxDecoration(
          color: bg,
          borderRadius: BorderRadius.circular(999),
          border: Border.all(color: border),
        ),
        child: Row(
          mainAxisSize: MainAxisSize.min,
          children: [
            for (final mode in kNotifyModes)
              _buildPill(mode, mode == active, idleFg),
          ],
        ),
      ),
    );
  }

  Widget _buildPill(String mode, bool selected, Color idleFg) {
    return GestureDetector(
      key: ValueKey('notify-mode-pill-$mode'),
      behavior: HitTestBehavior.opaque,
      onTap: enabled ? () => onChanged(mode) : null,
      child: AnimatedContainer(
        duration: const Duration(milliseconds: 120),
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
        decoration: BoxDecoration(
          color: selected ? _kTealAccent : Colors.transparent,
          borderRadius: BorderRadius.circular(999),
        ),
        child: Text(
          notifyModeLabel(mode, english: english),
          style: TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w600,
            color: selected ? Colors.white : idleFg,
          ),
        ),
      ),
    );
  }
}

/// Shows a compact bottom sheet allowing 1-tap selection of the 4-tier
/// notification mode for a direct bot peer (including HubBot).
Future<String?> showNotifyModeSheet(
  BuildContext context, {
  required String peerLabel,
  required String currentMode,
  bool english = false,
}) {
  return showModalBottomSheet<String>(
    context: context,
    showDragHandle: true,
    builder: (ctx) {
      return SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 4, 20, 20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                english ? '$peerLabel alert mode' : '$peerLabel 알림 모드',
                style: Theme.of(ctx).textTheme.titleMedium,
              ),
              const SizedBox(height: 6),
              Text(
                english
                    ? 'Decisions: approvals, incidents, briefings. Focus: adds direct replies.'
                    : '결정만: 승인·장애·일일 브리핑. 집중: 나에게 온 직접 답장 포함.',
                style: Theme.of(ctx).textTheme.bodySmall,
              ),
              const SizedBox(height: 14),
              NotifyModeSelector(
                value: currentMode,
                english: english,
                onChanged: (mode) => Navigator.of(ctx).pop(mode),
              ),
            ],
          ),
        ),
      );
    },
  );
}
