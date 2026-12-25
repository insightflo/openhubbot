import 'package:flutter/material.dart';

import '../state/notify_policy.dart';
import '../theme/app_theme.dart';

/// Displays the real live connection state of the Android background alert
/// service under the toggle in [HubsTab]. Never claims "연결됨" unless the
/// native service actually holds an HTTP 2xx SSE stream.
class BackgroundAlertStatusLine extends StatelessWidget {
  const BackgroundAlertStatusLine({
    super.key,
    required this.enabled,
    required this.status,
    required this.isEnglish,
  });

  final bool enabled;
  final BackgroundAlertStatus status;
  final bool isEnglish;

  @override
  Widget build(BuildContext context) {
    if (!enabled) {
      return Text(
        isEnglish
            ? 'Keep SSE connected so push arrives while closed'
            : '앱을 닫아도 SSE 연결을 유지해 푸시 수신',
        style: const TextStyle(fontSize: 12),
      );
    }

    final brightness = Theme.of(context).brightness;
    final isDark = brightness == Brightness.dark;
    final dotColor = switch (status.state) {
      BackgroundAlertState.connected =>
        isDark ? AppColors.teal : AppColors.lightTeal,
      BackgroundAlertState.connecting ||
      BackgroundAlertState.reconnecting ||
      BackgroundAlertState.pausedForeground => AppColors.amberTextFor(
        brightness,
      ),
      BackgroundAlertState.authError ||
      BackgroundAlertState.timedOut ||
      BackgroundAlertState.disconnected =>
        isDark ? AppColors.rose : AppColors.roseLightText,
      BackgroundAlertState.stopped =>
        isDark ? AppColors.darkMuted : AppColors.lightMuted,
    };

    final label = status.label(en: isEnglish);
    final detail = status.detail(en: isEnglish);
    final text = detail.isNotEmpty ? '$label · $detail' : label;

    return Row(
      key: const ValueKey('background-alert-status-line'),
      crossAxisAlignment: CrossAxisAlignment.center,
      children: [
        Container(
          width: 7,
          height: 7,
          margin: const EdgeInsets.only(right: 6),
          decoration: BoxDecoration(color: dotColor, shape: BoxShape.circle),
        ),
        Expanded(
          child: Text(
            text,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w500,
              color: status.state.isError
                  ? (isDark ? AppColors.rose : AppColors.roseLightText)
                  : (isDark ? AppColors.darkSoft : AppColors.lightMuted),
            ),
          ),
        ),
      ],
    );
  }
}
