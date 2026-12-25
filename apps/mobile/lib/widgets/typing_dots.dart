import 'dart:math' as math;

import 'package:flutter/material.dart';

/// Smooth bouncing 3-dot indicator used for typing/working/delivering status
/// in both the room list preview and the live chat room timeline.
class TypingDots extends StatefulWidget {
  const TypingDots({super.key, required this.color, this.size = 4.5});

  final Color color;
  final double size;

  @override
  State<TypingDots> createState() => _TypingDotsState();
}

class _TypingDotsState extends State<TypingDots>
    with SingleTickerProviderStateMixin, WidgetsBindingObserver {
  late final AnimationController _ctrl;
  bool _tickerRunning = false;
  bool _tickerModeEnabled = true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _ctrl = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1100),
    );
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _tickerModeEnabled = TickerMode.of(context);
    _syncTicker();
  }

  @override
  void didUpdateWidget(covariant TypingDots oldWidget) {
    super.didUpdateWidget(oldWidget);
    _syncTicker();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _syncTicker();
  }

  @override
  void didChangeAccessibilityFeatures() => _syncTicker();

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _ctrl.dispose();
    super.dispose();
  }

  /// True while the app is visible: paused, hidden, and detached states stop
  /// the ticker; `resumed` restarts it while still mounted.
  bool get _lifecycleAllowsTicker {
    switch (WidgetsBinding.instance.lifecycleState) {
      case AppLifecycleState.paused:
      case AppLifecycleState.hidden:
      case AppLifecycleState.detached:
        return false;
      case AppLifecycleState.inactive:
      case AppLifecycleState.resumed:
      case null:
        return true;
    }
  }

  /// Battery gate: the bouncing dots only need frames while actually visible
  /// (TickerMode, e.g. covered routes) and while the app is in the
  /// foreground, and never for someone who asked their phone for less motion.
  /// The gates stop the 60fps repeat cleanly and restart it afterwards.
  void _syncTicker() {
    if (!mounted) return;
    final wantsStillness = WidgetsBinding
        .instance
        .platformDispatcher
        .accessibilityFeatures
        .disableAnimations;
    final shouldRun =
        _tickerModeEnabled && _lifecycleAllowsTicker && !wantsStillness;
    if (shouldRun) {
      if (!_tickerRunning) {
        _tickerRunning = true;
        _ctrl.repeat();
      }
    } else if (_tickerRunning || _ctrl.isAnimating) {
      _tickerRunning = false;
      _ctrl.stop();
      _ctrl.value = 0.0;
    }
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: _ctrl,
      builder: (_, _) {
        return Row(
          mainAxisSize: MainAxisSize.min,
          children: List.generate(3, (i) {
            final phase = (_ctrl.value * 2 * math.pi) - (i * 0.85);
            final wave = (math.sin(phase) + 1) / 2; // 0..1
            return Padding(
              padding: EdgeInsets.only(right: i < 2 ? 2.5 : 0),
              child: Transform.translate(
                offset: Offset(0, -2.2 * wave),
                child: Opacity(
                  opacity: 0.35 + (0.65 * wave),
                  child: Container(
                    width: widget.size,
                    height: widget.size,
                    decoration: BoxDecoration(
                      color: widget.color,
                      shape: BoxShape.circle,
                    ),
                  ),
                ),
              ),
            );
          }),
        );
      },
    );
  }
}
