import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../l10n/app_strings.dart';
import '../models/hub_models.dart';
import '../models/workspace_route.dart';
import '../services/hub_api_client.dart';
import '../state/hub_controller.dart';

/// Pure lane-packing result for a single bot's timeline row.
class PackedScheduleSlot {
  const PackedScheduleSlot({
    required this.item,
    required this.laneIndex,
    required this.startMs,
    required this.endMs,
  });

  final BotScheduleItem item;
  final int laneIndex;
  final int startMs;
  final int endMs;
}

class PackedScheduleResult {
  const PackedScheduleResult({required this.slots, required this.laneCount});

  final List<PackedScheduleSlot> slots;
  final int laneCount;
}

/// Deterministically packs overlapping [BotScheduleItem]s into collision-free
/// horizontal lanes sorted by `(startMs, endMs, id)`.
PackedScheduleResult packScheduleLanes(List<BotScheduleItem> items) {
  if (items.isEmpty) {
    return const PackedScheduleResult(
      slots: <PackedScheduleSlot>[],
      laneCount: 1,
    );
  }
  final normalized = <({BotScheduleItem item, int startMs, int endMs})>[];
  for (final item in items) {
    final start = DateTime.tryParse(item.scheduledAt)?.toUtc();
    if (start == null) continue;
    final startMs = start.millisecondsSinceEpoch;
    final durMin = item.durationMin.clamp(15, 1440);
    final parsedEnd = DateTime.tryParse(item.endAt)?.toUtc();
    final rawEndMs =
        parsedEnd?.millisecondsSinceEpoch ?? (startMs + durMin * 60000);
    final endMs = rawEndMs > startMs ? rawEndMs : (startMs + durMin * 60000);
    normalized.add((item: item, startMs: startMs, endMs: endMs));
  }
  if (normalized.isEmpty) {
    return const PackedScheduleResult(
      slots: <PackedScheduleSlot>[],
      laneCount: 1,
    );
  }
  normalized.sort((a, b) {
    final byStart = a.startMs.compareTo(b.startMs);
    if (byStart != 0) return byStart;
    final byEnd = a.endMs.compareTo(b.endMs);
    if (byEnd != 0) return byEnd;
    return a.item.id.compareTo(b.item.id);
  });

  final laneEndMs = <int>[];
  final slots = <PackedScheduleSlot>[];
  for (final entry in normalized) {
    var assignedLane = -1;
    for (var i = 0; i < laneEndMs.length; i++) {
      if (laneEndMs[i] <= entry.startMs) {
        assignedLane = i;
        laneEndMs[i] = entry.endMs;
        break;
      }
    }
    if (assignedLane < 0) {
      assignedLane = laneEndMs.length;
      laneEndMs.add(entry.endMs);
    }
    slots.add(
      PackedScheduleSlot(
        item: entry.item,
        laneIndex: assignedLane,
        startMs: entry.startMs,
        endMs: entry.endMs,
      ),
    );
  }
  return PackedScheduleResult(
    slots: List<PackedScheduleSlot>.unmodifiable(slots),
    laneCount: math.max(1, laneEndMs.length),
  );
}

List<BotScheduleBotLane> assignableScheduleBots(HubController controller) {
  final apiBots = controller.botScheduleBots;
  if (apiBots.isNotEmpty) return List<BotScheduleBotLane>.from(apiBots);
  final byId = <String, BotScheduleBotLane>{};
  for (final peer in controller.peers) {
    if (peer.isHuman || peer.kind == 'openbot-host') continue;
    byId[peer.id] = BotScheduleBotLane(
      id: peer.id,
      name: peer.label,
      status: peer.isOnline ? 'online' : 'offline',
      activity: peer.activity,
      role: peer.role ?? 'bot',
      hostId: peer.hostId,
    );
  }
  return byId.values.toList();
}

/// Public create-only timeblocking sheet used by both the schedule surface and
/// task detail actions. It keeps task-linked defaults separate from the generic
/// edit form contract and returns the saved schedule (or `null` when cancelled).
Future<BotScheduleItem?> showBotScheduleCreateSheet(
  BuildContext context, {
  required HubController controller,
  List<BotScheduleBotLane>? bots,
  int? initialTaskId,
  String? initialTitle,
  String? initialTheme,
  String? initialWhy,
  String? initialBotId,
  DateTime? initialDate,
  String? roomId,
}) {
  final effectiveBots = bots != null && bots.isNotEmpty
      ? bots
      : assignableScheduleBots(controller);
  final defaultStart =
      initialDate ?? DateTime.now().add(const Duration(hours: 1));
  return showModalBottomSheet<BotScheduleItem>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: Colors.transparent,
    builder: (_) => _BotScheduleFormSheet(
      controller: controller,
      bots: effectiveBots,
      existingThemes: controller.botScheduleThemes,
      initialDate: defaultStart,
      initialTaskId: initialTaskId,
      initialTitle: initialTitle,
      initialTheme: initialTheme,
      initialWhy: initialWhy,
      initialBotId: initialBotId,
      roomId: roomId,
    ),
  );
}

/// KLIC Design System palette scoped strictly to [BotScheduleView]
/// (without mutating global [AppColors]).
class _KlicPalette {
  const _KlicPalette({
    required this.isDark,
    required this.ground,
    required this.panel,
    required this.soft,
    required this.selected,
    required this.ink,
    required this.muted,
    required this.border,
    required this.accent,
    required this.accentInk,
    required this.selectedChipInk,
    required this.danger,
  });

  final bool isDark;
  final Color ground;
  final Color panel;
  final Color soft;
  final Color selected;
  final Color ink;
  final Color muted;
  final Color border;
  final Color accent;
  final Color accentInk;
  final Color selectedChipInk;
  final Color danger;

  static const _KlicPalette light = _KlicPalette(
    isDark: false,
    ground: Color(0xFFFBFCFE),
    panel: Color(0xFFFFFFFF),
    soft: Color(0xFFF5F7FB),
    selected: Color(0xFFEAF0FB),
    ink: Color(0xFF132C46),
    muted: Color(0xFF52657B),
    border: Color(0xFFDFE5EE),
    accent: Color(0xFF245FC2),
    accentInk: Color(0xFFFFFFFF),
    selectedChipInk: Color(0xFFFFFFFF),
    danger: Color(0xFFBE123C),
  );

  static const _KlicPalette dark = _KlicPalette(
    isDark: true,
    ground: Color(0xFF101722),
    panel: Color(0xFF172132),
    soft: Color(0xFF1D2B40),
    selected: Color(0xFF20365C),
    ink: Color(0xFFE8EEF8),
    muted: Color(0xFFA8B6CC),
    border: Color(0xFF31425C),
    accent: Color(0xFF91B6FF),
    accentInk: Color(0xFF132C46),
    selectedChipInk: Color(0xFF0B1524),
    danger: Color(0xFFFB7185),
  );

  factory _KlicPalette.of(BuildContext context) {
    return Theme.of(context).brightness == Brightness.dark ? dark : light;
  }

  _KlicStatusToken statusToken(String status) {
    if (isDark) {
      return switch (status) {
        'pending' => const _KlicStatusToken(
          accent: Color(0xFF60A5FA),
          fg: Color(0xFF93C5FD),
          bg: Color(0xFF162844),
          border: Color(0xFF2B4B7A),
          solidFill: Color(0xFF60A5FA),
          solidInk: Color(0xFF0B1524),
        ),
        'done' => const _KlicStatusToken(
          accent: Color(0xFF34D399),
          fg: Color(0xFF6EE7B7),
          bg: Color(0xFF112F29),
          border: Color(0xFF1F5C4D),
          solidFill: Color(0xFF34D399),
          solidInk: Color(0xFF0B1524),
        ),
        'hold' => const _KlicStatusToken(
          accent: Color(0xFFFBBF24),
          fg: Color(0xFFFCD34D),
          bg: Color(0xFF312611),
          border: Color(0xFF664C1E),
          solidFill: Color(0xFFFBBF24),
          solidInk: Color(0xFF0B1524),
        ),
        'deferred' => const _KlicStatusToken(
          accent: Color(0xFFA78BFA),
          fg: Color(0xFFC4B5FD),
          bg: Color(0xFF251D3E),
          border: Color(0xFF4E3D82),
          solidFill: Color(0xFFA78BFA),
          solidInk: Color(0xFF0B1524),
        ),
        _ => _KlicStatusToken(
          accent: accent,
          fg: ink,
          bg: soft,
          border: border,
          solidFill: accent,
          solidInk: selectedChipInk,
        ),
      };
    }
    return switch (status) {
      'pending' => const _KlicStatusToken(
        accent: Color(0xFF245FC2),
        fg: Color(0xFF1D4ED8),
        bg: Color(0xFFEFF6FF),
        border: Color(0xFFBFDBFE),
        solidFill: Color(0xFF245FC2),
        solidInk: Color(0xFFFFFFFF),
      ),
      'done' => const _KlicStatusToken(
        accent: Color(0xFF059669),
        fg: Color(0xFF047857),
        bg: Color(0xFFECFDF5),
        border: Color(0xFFA7F3D0),
        solidFill: Color(0xFF059669),
        solidInk: Color(0xFFFFFFFF),
      ),
      'hold' => const _KlicStatusToken(
        accent: Color(0xFFD97706),
        fg: Color(0xFFB45309),
        bg: Color(0xFFFFFBEB),
        border: Color(0xFFFDE68A),
        solidFill: Color(0xFFD97706),
        solidInk: Color(0xFFFFFFFF),
      ),
      'deferred' => const _KlicStatusToken(
        accent: Color(0xFF7C3AED),
        fg: Color(0xFF6D28D9),
        bg: Color(0xFFF5F3FF),
        border: Color(0xFFDDD6FE),
        solidFill: Color(0xFF7C3AED),
        solidInk: Color(0xFFFFFFFF),
      ),
      _ => _KlicStatusToken(
        accent: accent,
        fg: ink,
        bg: soft,
        border: border,
        solidFill: accent,
        solidInk: selectedChipInk,
      ),
    };
  }
}

class _KlicStatusToken {
  const _KlicStatusToken({
    required this.accent,
    required this.fg,
    required this.bg,
    required this.border,
    required this.solidFill,
    required this.solidInk,
  });

  final Color accent;
  final Color fg;
  final Color bg;
  final Color border;
  final Color solidFill;
  final Color solidInk;
}

const double _kChamferSize = 10.0;
const double _kChamferRadius = 7.0;
const double _kChamferStrokeWidth = 1.15;
const double _kChamferActiveStrokeWidth = 1.5;

/// Builds the Style 02 Chamfered Bot Module silhouette:
/// 10dp top-right diagonal chamfer + 7dp rounded other three corners, safely
/// clamped for narrow/short cards and optionally inset for crisp stroke draws.
Path _buildChamferCardPath(Size size, {double inset = 0.0}) {
  final left = inset;
  final top = inset;
  final right = math.max(left, size.width - inset);
  final bottom = math.max(top, size.height - inset);
  final w = right - left;
  final h = bottom - top;
  if (w <= 0 || h <= 0) {
    return Path();
  }
  final c = math.min(_kChamferSize, math.min(w / 2, h / 2));
  final r = math.min(_kChamferRadius, math.min(w / 2, h / 2));

  return Path()
    ..moveTo(left + r, top)
    ..lineTo(right - c, top)
    ..lineTo(right, top + c)
    ..lineTo(right, bottom - r)
    ..arcToPoint(Offset(right - r, bottom), radius: Radius.circular(r))
    ..lineTo(left + r, bottom)
    ..arcToPoint(Offset(left, bottom - r), radius: Radius.circular(r))
    ..lineTo(left, top + r)
    ..arcToPoint(Offset(left + r, top), radius: Radius.circular(r))
    ..close();
}

/// Clips card content and [InkWell] ripples to the Style 02 chamfered polygon.
class _ChamferCardClipper extends CustomClipper<Path> {
  const _ChamferCardClipper();

  @override
  Path getClip(Size size) => _buildChamferCardPath(size);

  @override
  bool shouldReclip(covariant _ChamferCardClipper oldClipper) => false;
}

enum _ChamferPaintLayer { background, foreground }

/// Paints Style 02 Chamfered Bot Module surfaces:
/// - [background]: subtle elevation shadow (outside [ClipPath]) + card fill
/// - [foreground]: inset chamfer border stroke + 3dp-gap top-right corner triangle
class _ChamferCardPainter extends CustomPainter {
  const _ChamferCardPainter({
    required this.fillColor,
    required this.strokeColor,
    required this.accentColor,
    required this.cornerColor,
    required this.shadowColor,
    required this.isActive,
    required this.layer,
  });

  final Color fillColor;
  final Color strokeColor;
  final Color accentColor;
  final Color cornerColor;
  final Color shadowColor;
  final bool isActive;
  final _ChamferPaintLayer layer;

  @override
  void paint(Canvas canvas, Size size) {
    if (size.width <= 0 || size.height <= 0) return;

    if (layer == _ChamferPaintLayer.background) {
      final outerPath = _buildChamferCardPath(size);
      canvas.drawShadow(outerPath, shadowColor, isActive ? 3.0 : 1.5, false);
      final fillPaint = Paint()
        ..color = fillColor
        ..style = PaintingStyle.fill
        ..isAntiAlias = true;
      canvas.drawPath(outerPath, fillPaint);
      return;
    }

    final effectiveStrokeWidth = isActive
        ? _kChamferActiveStrokeWidth
        : _kChamferStrokeWidth;
    final strokePath = _buildChamferCardPath(
      size,
      inset: effectiveStrokeWidth / 2,
    );
    final strokePaint = Paint()
      ..color = isActive ? accentColor : strokeColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = effectiveStrokeWidth
      ..strokeJoin = StrokeJoin.round
      ..isAntiAlias = true;
    canvas.drawPath(strokePath, strokePaint);

    // Top-right 3dp-gap corner triangle accent:
    // (w - 10 + 3, 0.75), (w - 0.75, 0.75), (w - 0.75, 10 - 3) for standard cards
    final c = math.min(
      _kChamferSize,
      math.min(size.width / 2, size.height / 2),
    );
    final gap = math.min(3.0, c * 0.35);
    const edgeInset = 0.75;
    final triLeft = size.width - c + gap;
    final triRight = size.width - edgeInset;
    final triTop = edgeInset;
    final triBottom = c - gap;
    if (triRight > triLeft && triBottom > triTop) {
      final triPath = Path()
        ..moveTo(triLeft, triTop)
        ..lineTo(triRight, triTop)
        ..lineTo(triRight, triBottom)
        ..close();
      final triPaint = Paint()
        ..color = isActive ? accentColor : cornerColor
        ..style = PaintingStyle.fill
        ..isAntiAlias = true;
      canvas.drawPath(triPath, triPaint);
    }
  }

  @override
  bool shouldRepaint(covariant _ChamferCardPainter oldDelegate) {
    return oldDelegate.fillColor != fillColor ||
        oldDelegate.strokeColor != strokeColor ||
        oldDelegate.accentColor != accentColor ||
        oldDelegate.cornerColor != cornerColor ||
        oldDelegate.shadowColor != shadowColor ||
        oldDelegate.isActive != isActive ||
        oldDelegate.layer != layer;
  }
}

String _statusLabel(AppStrings s, String status) => switch (status) {
  'pending' => s.t('미완료', 'Pending'),
  'done' => s.t('완료', 'Done'),
  'hold' => s.t('보류', 'Hold'),
  'deferred' => s.t('이연', 'Deferred'),
  _ => s.t('전체', 'All'),
};

String _pad2(int n) => n.toString().padLeft(2, '0');

String _formatHm(DateTime dt) => '${_pad2(dt.hour)}:${_pad2(dt.minute)}';

String _formatTimeRange(BotScheduleItem item) {
  final start = item.scheduledAtLocal;
  final end = item.endAtLocal;
  if (start == null) return '--:--';
  if (end == null) return _formatHm(start);
  return '${_formatHm(start)}–${_formatHm(end)}';
}

String _formatDateShort(AppStrings s, DateTime dt) {
  const koWeekdays = ['월', '화', '수', '목', '금', '토', '일'];
  const enWeekdays = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  final wd = s.isKorean
      ? koWeekdays[(dt.weekday - 1).clamp(0, 6)]
      : enWeekdays[(dt.weekday - 1).clamp(0, 6)];
  return '${_pad2(dt.month)}/${_pad2(dt.day)} ($wd)';
}

String _formatDateTimeFull(AppStrings s, DateTime dt) {
  return '${dt.year}-${_pad2(dt.month)}-${_pad2(dt.day)} ${_formatHm(dt)}';
}

bool _isSameCalendarDay(DateTime a, DateTime b) =>
    a.year == b.year && a.month == b.month && a.day == b.day;

DateTime _startOfDay(DateTime dt) => DateTime(dt.year, dt.month, dt.day);

/// Native Flutter Bot Schedule view styled with KLIC design tokens.
///
/// Hosted inside [BoardTab] when the user toggles into schedule mode.
class BotScheduleView extends StatefulWidget {
  const BotScheduleView({
    super.key,
    required this.controller,
    this.enableLiveNowTimer = true,
    this.leadingModeSwitch,
    this.routeDate,
    this.routeStatus,
    this.routeBotId,
    this.routeQuery,
    this.routeView,
    this.routeScheduleId,
    this.routeVersion = 0,
  });

  final HubController controller;

  /// When false (e.g. in widget tests), skips starting the 1-minute live `Now`
  /// indicator periodic timer so `pumpAndSettle` never encounters stray timers.
  final bool enableLiveNowTimer;

  /// Optional mode switcher (e.g. `[업무 | 일정]`) rendered inline in the
  /// compact top header bar so phone layouts avoid stacking an extra chrome row.
  final Widget? leadingModeSwitch;

  /// Optional one-shot workspace-route state. [routeVersion] changes even when
  /// the same link is opened repeatedly, forcing [didUpdateWidget] to reapply
  /// otherwise-identical scalar props.
  final String? routeDate;
  final String? routeStatus;
  final String? routeBotId;
  final String? routeQuery;
  final String? routeView;
  final int? routeScheduleId;
  final int routeVersion;

  @override
  State<BotScheduleView> createState() => _BotScheduleViewState();
}

class _BotScheduleViewState extends State<BotScheduleView> {
  DateTime _now = DateTime.now();
  late DateTime _anchorDay;
  DateTime? _selectedDay;
  String _statusFilter = 'all';
  String? _themeFilter;
  String? _botFilter;
  bool _onlyScheduledBots = true;
  String _searchQuery = '';
  String? _userViewOverride; // 'cards' | 'timeline' | null (adaptive default)
  int? _inspectedScheduleId;
  bool _pendingTimelineAutoScroll = true;
  bool _autoScrollCallbackScheduled = false;

  final TextEditingController _searchCtrl = TextEditingController();
  final ScrollController _timelineHorizontalCtrl = ScrollController();
  Timer? _nowTimer;

  int get _activeFilterCount =>
      (_statusFilter != 'all' ? 1 : 0) +
      (!_onlyScheduledBots ? 1 : 0) +
      (_themeFilter != null ? 1 : 0) +
      (_botFilter != null ? 1 : 0) +
      (_searchQuery.trim().isNotEmpty ? 1 : 0);

  @override
  void initState() {
    super.initState();
    _anchorDay = _startOfDay(_now);
    _applyRouteProps();
    if (widget.enableLiveNowTimer) {
      _nowTimer = Timer.periodic(const Duration(minutes: 1), (_) {
        if (!mounted) return;
        setState(() => _now = DateTime.now());
      });
    }
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      unawaited(() async {
        await _fetchWindow();
        await _openRouteScheduleObjectIfNeeded();
      }());
    });
  }

  @override
  void didUpdateWidget(covariant BotScheduleView oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.controller != widget.controller) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        _fetchWindow();
      });
    }
    if (oldWidget.routeVersion != widget.routeVersion ||
        oldWidget.routeDate != widget.routeDate ||
        oldWidget.routeStatus != widget.routeStatus ||
        oldWidget.routeBotId != widget.routeBotId ||
        oldWidget.routeQuery != widget.routeQuery ||
        oldWidget.routeView != widget.routeView ||
        oldWidget.routeScheduleId != widget.routeScheduleId) {
      setState(_applyRouteProps);
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        unawaited(() async {
          await _fetchWindow();
          await _openRouteScheduleObjectIfNeeded();
        }());
      });
    }
  }

  DateTime? _parseRouteDate(String raw) {
    final match = RegExp(r'^(\d{4})-(\d{2})-(\d{2})$').firstMatch(raw);
    if (match == null) return null;
    final year = int.tryParse(match.group(1)!);
    final month = int.tryParse(match.group(2)!);
    final day = int.tryParse(match.group(3)!);
    if (year == null || month == null || day == null) return null;
    final date = DateTime(year, month, day);
    if (date.year != year || date.month != month || date.day != day) {
      return null;
    }
    return date;
  }

  void _applyRouteProps() {
    final parsedDate = widget.routeDate == null
        ? null
        : _parseRouteDate(widget.routeDate!);
    if (parsedDate != null) {
      _anchorDay = _startOfDay(parsedDate);
      _selectedDay = _startOfDay(parsedDate);
    }
    if (widget.routeStatus != null) {
      _statusFilter = widget.routeStatus!;
    }
    if (widget.routeBotId != null) {
      _botFilter = widget.routeBotId;
    }
    if (widget.routeQuery != null) {
      _searchQuery = widget.routeQuery!;
      _searchCtrl.text = widget.routeQuery!;
    }
    if (widget.routeView != null &&
        const {'cards', 'timeline'}.contains(widget.routeView)) {
      _userViewOverride = widget.routeView;
    }
  }

  Future<void> _openRouteScheduleObjectIfNeeded() async {
    final scheduleId = widget.routeScheduleId;
    if (scheduleId == null || !mounted) return;
    BotScheduleItem? item;
    for (final existing in widget.controller.botSchedules) {
      if (existing.id == scheduleId) {
        item = existing;
        break;
      }
    }
    // Deep links can point outside the currently fetched ±1/+6 day window.
    // Resolve those directly through the object endpoint instead of treating
    // them as absent.
    if (item == null) {
      try {
        item = await widget.controller.client?.fetchBotSchedule(scheduleId);
      } catch (_) {
        item = null;
      }
    }
    if (!mounted || item == null) return;
    await _openInspector(item);
  }

  @override
  void dispose() {
    _nowTimer?.cancel();
    _nowTimer = null;
    _searchCtrl.dispose();
    _timelineHorizontalCtrl.dispose();
    super.dispose();
  }

  (String, String) _currentFetchRange() {
    final fromDt = _anchorDay.subtract(const Duration(days: 1)).toUtc();
    final toDt = _anchorDay.add(const Duration(days: 6)).toUtc();
    return (fromDt.toIso8601String(), toDt.toIso8601String());
  }

  Future<void> _fetchWindow({bool silent = false}) async {
    final (fromIso, toIso) = _currentFetchRange();
    await widget.controller.loadBotSchedules(
      from: fromIso,
      to: toIso,
      silent: silent,
    );
  }

  void _shiftAnchorDays(int deltaDays) {
    setState(() {
      _anchorDay = _anchorDay.add(Duration(days: deltaDays));
      if (_selectedDay != null) {
        _selectedDay = _selectedDay!.add(Duration(days: deltaDays));
      }
    });
    _fetchWindow();
  }

  void _jumpToToday() {
    final today = _startOfDay(DateTime.now());
    setState(() {
      _now = DateTime.now();
      _anchorDay = today;
      _selectedDay = null;
      _pendingTimelineAutoScroll = true;
    });
    _fetchWindow();
  }

  List<BotScheduleBotLane> _effectiveBots() {
    final apiBots = widget.controller.botScheduleBots;
    final byId = <String, BotScheduleBotLane>{for (final b in apiBots) b.id: b};
    if (byId.isEmpty) {
      for (final p in widget.controller.peers) {
        if (p.isHuman || p.kind == 'openbot-host') continue;
        byId[p.id] = BotScheduleBotLane(
          id: p.id,
          name: p.label,
          status: p.isOnline ? 'online' : 'offline',
          activity: p.activity,
          role: p.role ?? 'bot',
          hostId: p.hostId,
        );
      }
    }
    for (final s in widget.controller.botSchedules) {
      byId.putIfAbsent(
        s.botId,
        () => BotScheduleBotLane(
          id: s.botId,
          name: s.botName.isNotEmpty ? s.botName : s.botId,
          status: s.botStatus,
          activity: s.botActivity,
        ),
      );
    }
    final list = byId.values.toList();
    list.sort((a, b) {
      final onlineDelta = (a.isOnline ? 0 : 1) - (b.isOnline ? 0 : 1);
      if (onlineDelta != 0) return onlineDelta;
      return a.name.toLowerCase().compareTo(b.name.toLowerCase());
    });
    return list;
  }

  List<BotScheduleItem> _filteredBaseSchedules({required bool applyDayFilter}) {
    final q = _searchQuery.trim().toLowerCase();
    final themeNeedle = _themeFilter?.trim().toLowerCase() ?? '';
    return widget.controller.botSchedules.where((item) {
      if (_botFilter != null && item.botId != _botFilter) return false;
      if (themeNeedle.isNotEmpty && item.theme.toLowerCase() != themeNeedle) {
        return false;
      }
      if (q.isNotEmpty) {
        final hay =
            '${item.theme}\n${item.title}\n${item.why}\n${item.details}\n${item.botName}'
                .toLowerCase();
        if (!hay.contains(q)) return false;
      }
      if (applyDayFilter && _selectedDay != null) {
        final start = item.scheduledAtLocal;
        final end = item.endAtLocal;
        if (start != null) {
          final dayStart = _selectedDay!;
          final dayEnd = dayStart.add(const Duration(days: 1));
          final effectiveEnd = end ?? start.add(const Duration(minutes: 60));
          if (effectiveEnd.isBefore(dayStart) || !start.isBefore(dayEnd)) {
            return false;
          }
        }
      }
      return true;
    }).toList();
  }

  BotSchedulesSummary _countsFor(List<BotScheduleItem> items) {
    var pending = 0;
    var done = 0;
    var hold = 0;
    var deferred = 0;
    for (final item in items) {
      switch (item.status) {
        case 'done':
          done++;
        case 'hold':
          hold++;
        case 'deferred':
          deferred++;
        default:
          pending++;
      }
    }
    return BotSchedulesSummary(
      total: items.length,
      pending: pending,
      done: done,
      hold: hold,
      deferred: deferred,
    );
  }

  void _scheduleTimelineAutoScroll({
    required DateTime timelineStart,
    required int totalHours,
    required double hourWidth,
  }) {
    if (!_pendingTimelineAutoScroll || _autoScrollCallbackScheduled) return;
    _autoScrollCallbackScheduled = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _autoScrollCallbackScheduled = false;
      if (!mounted || !_pendingTimelineAutoScroll) return;
      if (!_timelineHorizontalCtrl.hasClients) return;
      final maxScroll = _timelineHorizontalCtrl.position.maxScrollExtent;
      final maxScrollHours = hourWidth > 0
          ? maxScroll / hourWidth
          : totalHours.toDouble();
      final rawHours = (_now.difference(timelineStart).inMinutes / 60.0) - 1.0;
      final target = (rawHours.clamp(0.0, maxScrollHours) * hourWidth).clamp(
        0.0,
        maxScroll,
      );
      _timelineHorizontalCtrl.jumpTo(target);
      _pendingTimelineAutoScroll = false;
    });
  }

  void _scrollTimelineToDay(
    DateTime day,
    DateTime timelineStart,
    double hourWidth,
  ) {
    if (!_timelineHorizontalCtrl.hasClients) return;
    final hoursDiff = day.difference(timelineStart).inHours;
    final target = (hoursDiff + 8) * hourWidth;
    final maxScroll = _timelineHorizontalCtrl.position.maxScrollExtent;
    _timelineHorizontalCtrl.animateTo(
      target.clamp(0.0, maxScroll),
      duration: const Duration(milliseconds: 260),
      curve: Curves.easeOutCubic,
    );
  }

  Future<void> _openFilterSheet(
    List<String> themes, {
    required bool isTimeline,
  }) async {
    final p = _KlicPalette.of(context);
    final s = AppStrings.of(context, widget.controller);
    const statuses = <String>['all', 'pending', 'done', 'hold', 'deferred'];
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: Colors.transparent,
      builder: (sheetCtx) {
        return StatefulBuilder(
          builder: (sheetCtx, setSheetState) {
            final activeCount = _activeFilterCount;
            final sheetCounts = _countsFor(
              _filteredBaseSchedules(applyDayFilter: !isTimeline),
            );
            void updateFilters(VoidCallback fn) {
              setState(fn);
              setSheetState(() {});
            }

            return Padding(
              padding: EdgeInsets.only(
                bottom: MediaQuery.of(sheetCtx).viewInsets.bottom,
              ),
              child: Container(
                key: const ValueKey('schedule-filter-sheet'),
                decoration: BoxDecoration(
                  color: p.panel,
                  borderRadius: const BorderRadius.vertical(
                    top: Radius.circular(20),
                  ),
                  border: Border(top: BorderSide(color: p.border)),
                ),
                child: SafeArea(
                  top: false,
                  child: SingleChildScrollView(
                    padding: const EdgeInsets.fromLTRB(16, 10, 16, 16),
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        Center(
                          child: Container(
                            width: 36,
                            height: 4,
                            decoration: BoxDecoration(
                              color: p.border,
                              borderRadius: BorderRadius.circular(999),
                            ),
                          ),
                        ),
                        const SizedBox(height: 10),
                        Row(
                          children: [
                            Expanded(
                              child: Text(
                                s.t('일정 필터 및 검색', 'Schedule filters & search'),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 16,
                                  fontWeight: FontWeight.w800,
                                  color: p.ink,
                                ),
                              ),
                            ),
                            if (activeCount > 0)
                              TextButton(
                                key: const ValueKey(
                                  'schedule-filter-reset-btn',
                                ),
                                style: TextButton.styleFrom(
                                  minimumSize: const Size(48, 40),
                                  foregroundColor: p.accent,
                                ),
                                onPressed: () {
                                  updateFilters(() {
                                    _statusFilter = 'all';
                                    _onlyScheduledBots = true;
                                    _themeFilter = null;
                                    _botFilter = null;
                                    _searchQuery = '';
                                    _searchCtrl.clear();
                                  });
                                },
                                child: Text(
                                  s.t('초기화', 'Reset'),
                                  style: const TextStyle(
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                              ),
                            IconButton(
                              tooltip: s.t('닫기', 'Close'),
                              onPressed: () => Navigator.of(sheetCtx).pop(),
                              icon: Icon(Icons.close_rounded, color: p.muted),
                            ),
                          ],
                        ),
                        const SizedBox(height: 10),
                        TextField(
                          key: const ValueKey('schedule-search-field'),
                          controller: _searchCtrl,
                          onChanged: (v) => updateFilters(() {
                            _searchQuery = v;
                          }),
                          style: TextStyle(color: p.ink, fontSize: 13.5),
                          decoration: InputDecoration(
                            isDense: true,
                            filled: true,
                            fillColor: p.soft,
                            hintText: s.t(
                              '주제·제목·왜 하는가·봇 검색…',
                              'Search theme, title, why, bot…',
                            ),
                            hintStyle: TextStyle(color: p.muted, fontSize: 13),
                            prefixIcon: Icon(
                              Icons.search_rounded,
                              size: 18,
                              color: p.muted,
                            ),
                            suffixIcon: _searchQuery.isNotEmpty
                                ? IconButton(
                                    tooltip: s.t('검색 지우기', 'Clear search'),
                                    onPressed: () {
                                      _searchCtrl.clear();
                                      updateFilters(() => _searchQuery = '');
                                    },
                                    icon: Icon(
                                      Icons.close_rounded,
                                      size: 18,
                                      color: p.muted,
                                    ),
                                  )
                                : null,
                            border: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(10),
                              borderSide: BorderSide(color: p.border),
                            ),
                            enabledBorder: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(10),
                              borderSide: BorderSide(color: p.border),
                            ),
                            focusedBorder: OutlineInputBorder(
                              borderRadius: BorderRadius.circular(10),
                              borderSide: BorderSide(
                                color: p.accent,
                                width: 1.4,
                              ),
                            ),
                          ),
                        ),
                        const SizedBox(height: 14),
                        Text(
                          s.t('상태 필터', 'Status filter'),
                          style: TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w700,
                            color: p.muted,
                          ),
                        ),
                        const SizedBox(height: 8),
                        Wrap(
                          spacing: 8,
                          runSpacing: 8,
                          children: [
                            for (final status in statuses)
                              Builder(
                                builder: (context) {
                                  final token = p.statusToken(status);
                                  final selected = _statusFilter == status;
                                  final count = sheetCounts.countForStatus(
                                    status,
                                  );
                                  final label = _statusLabel(s, status);
                                  final prefix = status == 'deferred'
                                      ? '↪ '
                                      : '';
                                  return Semantics(
                                    button: true,
                                    selected: selected,
                                    label: '$label $count',
                                    child: InkWell(
                                      key: ValueKey(
                                        'schedule-status-chip-$status',
                                      ),
                                      borderRadius: BorderRadius.circular(999),
                                      onTap: () => updateFilters(() {
                                        _statusFilter = status;
                                      }),
                                      child: Container(
                                        constraints: const BoxConstraints(
                                          minHeight: 36,
                                        ),
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: 11,
                                          vertical: 6,
                                        ),
                                        decoration: BoxDecoration(
                                          color: selected
                                              ? token.solidFill
                                              : token.bg,
                                          borderRadius: BorderRadius.circular(
                                            999,
                                          ),
                                          border: Border.all(
                                            color: selected
                                                ? token.solidFill
                                                : token.border,
                                            width: 1.0,
                                          ),
                                        ),
                                        child: Row(
                                          mainAxisSize: MainAxisSize.min,
                                          children: [
                                            if (status != 'all') ...[
                                              Container(
                                                width: 6,
                                                height: 6,
                                                decoration: BoxDecoration(
                                                  shape: BoxShape.circle,
                                                  color: selected
                                                      ? token.solidInk
                                                      : token.accent,
                                                ),
                                              ),
                                              const SizedBox(width: 5),
                                            ],
                                            Text(
                                              '$prefix$label',
                                              style: TextStyle(
                                                fontSize: 12,
                                                fontWeight: FontWeight.w700,
                                                color: selected
                                                    ? token.solidInk
                                                    : token.fg,
                                              ),
                                            ),
                                            const SizedBox(width: 4),
                                            Text(
                                              '$count',
                                              style: TextStyle(
                                                fontSize: 11.5,
                                                fontWeight: FontWeight.w800,
                                                color: selected
                                                    ? token.solidInk
                                                    : token.fg.withValues(
                                                        alpha: 0.9,
                                                      ),
                                                fontFeatures: const [
                                                  FontFeature.tabularFigures(),
                                                ],
                                              ),
                                            ),
                                          ],
                                        ),
                                      ),
                                    ),
                                  );
                                },
                              ),
                          ],
                        ),
                        const SizedBox(height: 12),
                        Material(
                          color: _onlyScheduledBots ? p.selected : p.soft,
                          borderRadius: BorderRadius.circular(12),
                          child: InkWell(
                            key: const ValueKey(
                              'schedule-active-bots-only-chip',
                            ),
                            borderRadius: BorderRadius.circular(12),
                            onTap: () => updateFilters(() {
                              _onlyScheduledBots = !_onlyScheduledBots;
                            }),
                            child: Container(
                              constraints: const BoxConstraints(minHeight: 48),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 12,
                                vertical: 8,
                              ),
                              decoration: BoxDecoration(
                                borderRadius: BorderRadius.circular(12),
                                border: Border.all(
                                  color: _onlyScheduledBots
                                      ? p.accent.withValues(alpha: 0.45)
                                      : p.border,
                                ),
                              ),
                              child: Row(
                                children: [
                                  Icon(
                                    _onlyScheduledBots
                                        ? Icons.check_circle_rounded
                                        : Icons.filter_list_rounded,
                                    size: 18,
                                    color: _onlyScheduledBots
                                        ? p.accent
                                        : p.muted,
                                  ),
                                  const SizedBox(width: 10),
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment:
                                          CrossAxisAlignment.start,
                                      mainAxisSize: MainAxisSize.min,
                                      children: [
                                        Text(
                                          s.t('일정 있는 봇만', 'Active bots only'),
                                          style: TextStyle(
                                            fontSize: 13.5,
                                            fontWeight: FontWeight.w700,
                                            color: _onlyScheduledBots
                                                ? p.accent
                                                : p.ink,
                                          ),
                                        ),
                                        Text(
                                          s.t(
                                            '타임라인에서 일정이 없는 빈 봇을 숨깁니다',
                                            'Hide bots with 0 schedules on timeline',
                                          ),
                                          style: TextStyle(
                                            fontSize: 11.5,
                                            color: p.muted,
                                          ),
                                        ),
                                      ],
                                    ),
                                  ),
                                  const SizedBox(width: 8),
                                  IgnorePointer(
                                    child: Switch.adaptive(
                                      value: _onlyScheduledBots,
                                      activeTrackColor: p.accent,
                                      onChanged: (_) {},
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        ),
                        const SizedBox(height: 14),
                        Text(
                          s.t('주제 필터', 'Theme filter'),
                          style: TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w700,
                            color: p.muted,
                          ),
                        ),
                        const SizedBox(height: 8),
                        Wrap(
                          key: const ValueKey('schedule-theme-filter-btn'),
                          spacing: 8,
                          runSpacing: 8,
                          children: [
                            ChoiceChip(
                              key: const ValueKey('schedule-theme-chip-all'),
                              label: Text(s.t('모든 주제', 'All themes')),
                              selected: _themeFilter == null,
                              selectedColor: p.accent,
                              backgroundColor: p.soft,
                              side: BorderSide(
                                color: _themeFilter == null
                                    ? p.accent
                                    : p.border,
                              ),
                              labelStyle: TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w700,
                                color: _themeFilter == null
                                    ? p.accentInk
                                    : p.ink,
                              ),
                              onSelected: (_) => updateFilters(() {
                                _themeFilter = null;
                              }),
                            ),
                            for (final th in themes)
                              ChoiceChip(
                                key: ValueKey('schedule-theme-chip-$th'),
                                label: Text(th),
                                selected: _themeFilter == th,
                                selectedColor: p.accent,
                                backgroundColor: p.soft,
                                side: BorderSide(
                                  color: _themeFilter == th
                                      ? p.accent
                                      : p.border,
                                ),
                                labelStyle: TextStyle(
                                  fontSize: 12,
                                  fontWeight: FontWeight.w700,
                                  color: _themeFilter == th
                                      ? p.accentInk
                                      : p.ink,
                                ),
                                onSelected: (_) => updateFilters(() {
                                  _themeFilter = _themeFilter == th ? null : th;
                                }),
                              ),
                          ],
                        ),
                        const SizedBox(height: 16),
                        FilledButton(
                          style: FilledButton.styleFrom(
                            minimumSize: const Size(double.infinity, 44),
                            backgroundColor: p.accent,
                            foregroundColor: p.accentInk,
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(10),
                            ),
                          ),
                          onPressed: () => Navigator.of(sheetCtx).pop(),
                          child: Text(
                            s.t('적용', 'Done'),
                            style: const TextStyle(fontWeight: FontWeight.w700),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            );
          },
        );
      },
    );
  }

  bool _isScheduleActive(BotScheduleItem item) {
    if (_inspectedScheduleId == item.id) return true;
    if (item.status != 'pending') return false;
    final start = DateTime.tryParse(item.scheduledAt)?.toUtc();
    if (start == null) return false;
    final durMin = item.durationMin.clamp(15, 1440);
    final parsedEnd = DateTime.tryParse(item.endAt)?.toUtc();
    final end = (parsedEnd != null && parsedEnd.isAfter(start))
        ? parsedEnd
        : start.add(Duration(minutes: durMin));
    final nowUtc = _now.toUtc();
    return !nowUtc.isBefore(start) && nowUtc.isBefore(end);
  }

  Widget _buildStatusRadarDot(Color accentColor, {required bool isActive}) {
    return SizedBox(
      width: 10,
      height: 10,
      child: DecoratedBox(
        decoration: BoxDecoration(
          shape: BoxShape.circle,
          color: accentColor.withValues(alpha: isActive ? 0.28 : 0.20),
          border: Border.all(
            color: accentColor.withValues(alpha: isActive ? 0.55 : 0.24),
            width: 1.0,
          ),
          boxShadow: isActive
              ? [
                  BoxShadow(
                    color: accentColor.withValues(alpha: 0.24),
                    spreadRadius: 1.5,
                    blurRadius: 2.5,
                  ),
                ]
              : null,
        ),
        child: Center(
          child: Container(
            width: 5,
            height: 5,
            decoration: BoxDecoration(
              shape: BoxShape.circle,
              color: accentColor,
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildChamferSurface({
    required Key chamferKey,
    required Key tapKey,
    required _KlicPalette p,
    required _KlicStatusToken token,
    required bool isActive,
    required VoidCallback onTap,
    required Widget child,
  }) {
    final fillColor = p.panel; // #FFFFFF Light / #172132 Dark
    final strokeColor = p.isDark
        ? const Color(0xFF31425C)
        : const Color(0xFFCBD5E1);
    final baseCorner = p.isDark
        ? const Color(0xFF475569)
        : const Color(0xFFCBD5E1);
    final cornerColor = Color.lerp(
      baseCorner,
      token.accent,
      p.isDark ? 0.55 : 0.45,
    )!;
    final shadowColor = p.isDark
        ? Colors.black.withValues(alpha: isActive ? 0.55 : 0.35)
        : const Color(0xFF0F172A).withValues(alpha: isActive ? 0.20 : 0.12);

    return CustomPaint(
      key: chamferKey,
      painter: _ChamferCardPainter(
        fillColor: fillColor,
        strokeColor: strokeColor,
        accentColor: token.accent,
        cornerColor: cornerColor,
        shadowColor: shadowColor,
        isActive: isActive,
        layer: _ChamferPaintLayer.background,
      ),
      foregroundPainter: _ChamferCardPainter(
        fillColor: fillColor,
        strokeColor: strokeColor,
        accentColor: token.accent,
        cornerColor: cornerColor,
        shadowColor: shadowColor,
        isActive: isActive,
        layer: _ChamferPaintLayer.foreground,
      ),
      child: ClipPath(
        clipper: const _ChamferCardClipper(),
        child: Material(
          type: MaterialType.transparency,
          child: InkWell(key: tapKey, onTap: onTap, child: child),
        ),
      ),
    );
  }

  Future<void> _openInspector(BotScheduleItem item) async {
    final s = AppStrings.of(context, widget.controller);
    setState(() => _inspectedScheduleId = item.id);
    try {
      await showModalBottomSheet<void>(
        context: context,
        isScrollControlled: true,
        useSafeArea: true,
        backgroundColor: Colors.transparent,
        builder: (sheetCtx) => _BotScheduleInspectorSheet(
          controller: widget.controller,
          initialItem: item,
          onEditRequested: (current) {
            Navigator.of(sheetCtx).pop();
            _openCreateEditSheet(existing: current);
          },
          onDeleted: () {
            if (!mounted) return;
            ScaffoldMessenger.of(context).showSnackBar(
              SnackBar(content: Text(s.t('일정을 삭제했습니다.', 'Schedule deleted.'))),
            );
          },
        ),
      );
    } finally {
      if (mounted && _inspectedScheduleId == item.id) {
        setState(() => _inspectedScheduleId = null);
      }
    }
  }

  Future<void> _openCreateEditSheet({BotScheduleItem? existing}) async {
    final s = AppStrings.of(context, widget.controller);
    final saved = await showModalBottomSheet<BotScheduleItem>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: Colors.transparent,
      builder: (_) => _BotScheduleFormSheet(
        controller: widget.controller,
        bots: _effectiveBots(),
        existingThemes: widget.controller.botScheduleThemes,
        initialDate: _selectedDay ?? _anchorDay,
        existing: existing,
      ),
    );
    if (!mounted || saved == null) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          existing == null
              ? s.t('새 일정을 추가했습니다.', 'Schedule added.')
              : s.t('일정을 저장했습니다.', 'Schedule updated.'),
        ),
      ),
    );
  }

  String _currentScheduleLink() {
    final date = _selectedDay ?? _anchorDay;
    final dateText =
        '${date.year.toString().padLeft(4, '0')}-${date.month.toString().padLeft(2, '0')}-${date.day.toString().padLeft(2, '0')}';
    return WorkspaceRoute.schedule(
      date: dateText,
      status: _statusFilter == 'all' ? null : _statusFilter,
      botId: _botFilter,
      query: _searchQuery.trim().isEmpty ? null : _searchQuery.trim(),
      view: _userViewOverride,
      scheduleId: _inspectedScheduleId,
    ).serialize();
  }

  Future<void> _copyScheduleLink(AppStrings s) async {
    await Clipboard.setData(ClipboardData(text: _currentScheduleLink()));
    if (!mounted) return;
    ScaffoldMessenger.of(context)
      ..hideCurrentSnackBar()
      ..showSnackBar(
        SnackBar(content: Text(s.t('일정 링크를 복사했습니다.', 'Schedule link copied.'))),
      );
  }

  @override
  Widget build(BuildContext context) {
    final p = _KlicPalette.of(context);
    final s = AppStrings.of(context, widget.controller);

    return AnimatedBuilder(
      animation: widget.controller,
      builder: (context, _) {
        return LayoutBuilder(
          builder: (context, constraints) {
            final isWide = constraints.maxWidth > 600;
            final activeView =
                _userViewOverride ?? (isWide ? 'timeline' : 'cards');
            final isTimeline = activeView == 'timeline';

            final baseItems = _filteredBaseSchedules(
              applyDayFilter: !isTimeline,
            );
            final counts = _countsFor(baseItems);
            final visibleItems = _statusFilter == 'all'
                ? baseItems
                : baseItems
                      .where((item) => item.status == _statusFilter)
                      .toList();

            final allBots = _botFilter == null
                ? _effectiveBots()
                : _effectiveBots()
                      .where((bot) => bot.id == _botFilter)
                      .toList();
            final scheduledBotIds = visibleItems.map((e) => e.botId).toSet();
            final filteredBots = _onlyScheduledBots
                ? allBots.where((b) => scheduledBotIds.contains(b.id)).toList()
                : allBots;
            final displayBots = filteredBots.isEmpty ? allBots : filteredBots;

            final timelineStart = _anchorDay.subtract(const Duration(days: 1));
            const timelineDays = 4;
            final hourWidth = isWide ? 180.0 : 140.0;
            final botColWidth = isWide ? 164.0 : 112.0;

            return Scaffold(
              key: const ValueKey('bot-schedule-view'),
              backgroundColor: p.ground,
              floatingActionButton: SizedBox(
                width: 48,
                height: 48,
                child: FloatingActionButton(
                  heroTag: 'schedule-add-fab',
                  key: const ValueKey('schedule-add-btn'),
                  tooltip: s.t('일정 추가', 'Add schedule'),
                  backgroundColor: p.accent,
                  foregroundColor: p.accentInk,
                  elevation: 3,
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(14),
                  ),
                  onPressed: () => _openCreateEditSheet(),
                  child: const Icon(Icons.add_rounded, size: 22),
                ),
              ),
              body: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  _buildTopRow(
                    p: p,
                    s: s,
                    isWide: isWide,
                    isTimeline: isTimeline,
                    themes: widget.controller.botScheduleThemes,
                  ),
                  _buildDateStripBar(
                    p: p,
                    s: s,
                    isTimeline: isTimeline,
                    timelineStart: timelineStart,
                    hourWidth: hourWidth,
                  ),
                  if (_statusFilter != 'all')
                    _buildActiveStatusBanner(p: p, s: s, counts: counts),
                  Divider(height: 1, thickness: 1, color: p.border),
                  Expanded(
                    child: _buildBody(
                      p: p,
                      s: s,
                      isWide: isWide,
                      isTimeline: isTimeline,
                      visibleItems: visibleItems,
                      displayBots: displayBots,
                      timelineStart: timelineStart,
                      timelineDays: timelineDays,
                      hourWidth: hourWidth,
                      botColWidth: botColWidth,
                    ),
                  ),
                ],
              ),
            );
          },
        );
      },
    );
  }

  Widget _buildTopRow({
    required _KlicPalette p,
    required AppStrings s,
    required bool isWide,
    required bool isTimeline,
    required List<String> themes,
  }) {
    final activeFilters = _activeFilterCount;
    final viewToggle = Container(
      padding: const EdgeInsets.all(2),
      decoration: BoxDecoration(
        color: p.soft,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          Semantics(
            button: true,
            selected: !isTimeline,
            label: s.t('일정 카드 보기', 'Schedule card view'),
            child: Tooltip(
              message: s.t('일정 카드 보기', 'Schedule card view'),
              child: Material(
                color: !isTimeline ? p.selected : Colors.transparent,
                borderRadius: BorderRadius.circular(8),
                child: InkWell(
                  key: const ValueKey('schedule-view-cards-btn'),
                  borderRadius: BorderRadius.circular(8),
                  onTap: () => setState(() => _userViewOverride = 'cards'),
                  child: ConstrainedBox(
                    constraints: BoxConstraints(
                      minWidth: isWide ? 68 : 34,
                      minHeight: 40,
                    ),
                    child: Padding(
                      padding: EdgeInsets.symmetric(
                        horizontal: isWide ? 10 : 7,
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Icon(
                            Icons.view_agenda_outlined,
                            size: 16,
                            color: !isTimeline ? p.accent : p.muted,
                          ),
                          if (isWide) ...[
                            const SizedBox(width: 4),
                            Text(
                              s.t('카드', 'Cards'),
                              style: TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w700,
                                color: !isTimeline ? p.accent : p.ink,
                              ),
                            ),
                          ],
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
          Semantics(
            button: true,
            selected: isTimeline,
            label: s.t('일정 타임라인 보기', 'Schedule timeline view'),
            child: Tooltip(
              message: s.t('일정 타임라인 보기', 'Schedule timeline view'),
              child: Material(
                color: isTimeline ? p.selected : Colors.transparent,
                borderRadius: BorderRadius.circular(8),
                child: InkWell(
                  key: const ValueKey('schedule-view-timeline-btn'),
                  borderRadius: BorderRadius.circular(8),
                  onTap: () {
                    setState(() {
                      final wasTimeline = isTimeline;
                      _userViewOverride = 'timeline';
                      if (!wasTimeline) {
                        _pendingTimelineAutoScroll = true;
                      }
                    });
                  },
                  child: ConstrainedBox(
                    constraints: BoxConstraints(
                      minWidth: isWide ? 82 : 34,
                      minHeight: 40,
                    ),
                    child: Padding(
                      padding: EdgeInsets.symmetric(
                        horizontal: isWide ? 10 : 7,
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Icon(
                            Icons.view_timeline_outlined,
                            size: 16,
                            color: isTimeline ? p.accent : p.muted,
                          ),
                          if (isWide) ...[
                            const SizedBox(width: 4),
                            Text(
                              s.t('타임라인', 'Timeline'),
                              style: TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.w700,
                                color: isTimeline ? p.accent : p.ink,
                              ),
                            ),
                          ],
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );

    final filterBtn = Semantics(
      button: true,
      label: activeFilters > 0
          ? s.t(
              '필터 및 검색 ($activeFilters개 적용됨)',
              'Filters & search ($activeFilters active)',
            )
          : s.t('필터 및 검색', 'Filters & search'),
      child: Tooltip(
        message: s.t('필터 및 검색', 'Filters & search'),
        child: Material(
          color: activeFilters > 0 ? p.selected : Colors.transparent,
          borderRadius: BorderRadius.circular(10),
          child: InkWell(
            key: const ValueKey('schedule-filter-sheet-btn'),
            borderRadius: BorderRadius.circular(10),
            onTap: () => _openFilterSheet(themes, isTimeline: isTimeline),
            child: SizedBox(
              width: 42,
              height: 44,
              child: Stack(
                alignment: Alignment.center,
                children: [
                  Icon(
                    Icons.tune_rounded,
                    size: 19,
                    color: activeFilters > 0 ? p.accent : p.ink,
                  ),
                  if (activeFilters > 0)
                    Positioned(
                      top: 4,
                      right: 4,
                      child: Container(
                        key: const ValueKey('schedule-filter-badge'),
                        constraints: const BoxConstraints(
                          minWidth: 15,
                          minHeight: 15,
                        ),
                        padding: const EdgeInsets.symmetric(horizontal: 3),
                        alignment: Alignment.center,
                        decoration: BoxDecoration(
                          color: p.accent,
                          borderRadius: BorderRadius.circular(999),
                        ),
                        child: Text(
                          '$activeFilters',
                          textScaler: TextScaler.noScaling,
                          style: TextStyle(
                            fontSize: 9.5,
                            fontWeight: FontWeight.w800,
                            color: p.accentInk,
                            height: 1.0,
                            fontFeatures: const [FontFeature.tabularFigures()],
                          ),
                        ),
                      ),
                    ),
                ],
              ),
            ),
          ),
        ),
      ),
    );

    return Container(
      color: p.panel,
      padding: const EdgeInsets.fromLTRB(10, 4, 10, 2),
      child: Row(
        children: [
          if (widget.leadingModeSwitch != null) ...[
            if (isWide) ...[
              SizedBox(width: 220, child: widget.leadingModeSwitch!),
              const Spacer(),
            ] else ...[
              Expanded(child: widget.leadingModeSwitch!),
              const SizedBox(width: 6),
            ],
          ] else
            const Spacer(),
          viewToggle,
          const SizedBox(width: 6),
          filterBtn,
          const SizedBox(width: 4),
          PopupMenuButton<String>(
            key: const ValueKey('schedule-overflow-menu'),
            tooltip: s.t('일정 더보기', 'Schedule options'),
            onSelected: (value) {
              if (value == 'copy-link') unawaited(_copyScheduleLink(s));
            },
            itemBuilder: (_) => [
              PopupMenuItem<String>(
                key: const ValueKey('schedule-copy-link-item'),
                value: 'copy-link',
                child: Row(
                  children: [
                    Icon(Icons.link_rounded, size: 18, color: p.accent),
                    const SizedBox(width: 10),
                    Expanded(child: Text(s.t('링크 복사', 'Copy link'))),
                  ],
                ),
              ),
            ],
            child: ConstrainedBox(
              constraints: const BoxConstraints(minWidth: 48, minHeight: 48),
              child: Icon(Icons.more_vert_rounded, size: 20, color: p.ink),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildDateStripBar({
    required _KlicPalette p,
    required AppStrings s,
    required bool isTimeline,
    required DateTime timelineStart,
    required double hourWidth,
  }) {
    final today = _startOfDay(_now);
    final days = List<DateTime>.generate(
      7,
      (i) =>
          _anchorDay.subtract(const Duration(days: 1)).add(Duration(days: i)),
    );
    final daysWithItems = <String>{};
    for (final item in widget.controller.botSchedules) {
      final dt = item.scheduledAtLocal;
      if (dt != null) {
        daysWithItems.add('${dt.year}-${dt.month}-${dt.day}');
      }
    }

    final isViewingToday =
        _isSameCalendarDay(_anchorDay, today) &&
        (_selectedDay == null || _isSameCalendarDay(_selectedDay!, today));

    return Container(
      color: p.panel,
      padding: const EdgeInsets.fromLTRB(4, 2, 4, 4),
      child: SizedBox(
        height: 32,
        child: Row(
          children: [
            Semantics(
              button: true,
              label: s.t('이전 날짜로 이동', 'Previous day'),
              child: IconButton(
                key: const ValueKey('schedule-date-prev-btn'),
                style: IconButton.styleFrom(
                  minimumSize: const Size(30, 32),
                  fixedSize: const Size(30, 32),
                  padding: EdgeInsets.zero,
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                ),
                tooltip: s.t('이전 날', 'Previous day'),
                onPressed: () => _shiftAnchorDays(-1),
                icon: Icon(Icons.chevron_left_rounded, color: p.ink, size: 19),
              ),
            ),
            Expanded(
              child: ListView.separated(
                scrollDirection: Axis.horizontal,
                itemCount: days.length,
                separatorBuilder: (_, _) => const SizedBox(width: 4),
                itemBuilder: (context, index) {
                  final day = days[index];
                  final isToday = _isSameCalendarDay(day, today);
                  final isSelected =
                      _selectedDay != null &&
                      _isSameCalendarDay(day, _selectedDay!);
                  final dayKey = '${day.year}-${day.month}-${day.day}';
                  final hasItems = daysWithItems.contains(dayKey);
                  final diffToday = day.difference(today).inDays;
                  final pillLabel = switch (diffToday) {
                    -1 => s.t('어제 ${day.day}', 'Yest ${day.day}'),
                    0 => s.t('오늘 ${day.day}', 'Today ${day.day}'),
                    1 => s.t('내일 ${day.day}', 'Tmrw ${day.day}'),
                    _ => '${day.month}/${day.day}',
                  };

                  return Center(
                    child: InkWell(
                      key: ValueKey(
                        'schedule-day-pill-${day.year}-${_pad2(day.month)}-${_pad2(day.day)}',
                      ),
                      borderRadius: BorderRadius.circular(999),
                      onTap: () {
                        setState(() {
                          if (_selectedDay != null &&
                              _isSameCalendarDay(_selectedDay!, day)) {
                            _selectedDay = null;
                          } else {
                            _selectedDay = day;
                          }
                        });
                        if (isTimeline) {
                          _scrollTimelineToDay(day, timelineStart, hourWidth);
                        }
                      },
                      child: Container(
                        height: 30,
                        padding: const EdgeInsets.symmetric(horizontal: 10),
                        alignment: Alignment.center,
                        decoration: BoxDecoration(
                          color: isSelected
                              ? p.accent
                              : (isToday ? p.selected : Colors.transparent),
                          borderRadius: BorderRadius.circular(999),
                        ),
                        child: FittedBox(
                          fit: BoxFit.scaleDown,
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Text(
                                pillLabel,
                                maxLines: 1,
                                style: TextStyle(
                                  fontSize: 12,
                                  fontWeight: isSelected || isToday
                                      ? FontWeight.w700
                                      : FontWeight.w600,
                                  height: 1.1,
                                  color: isSelected
                                      ? p.accentInk
                                      : (isToday ? p.accent : p.muted),
                                  fontFeatures: const [
                                    FontFeature.tabularFigures(),
                                  ],
                                ),
                              ),
                              if (hasItems) ...[
                                const SizedBox(width: 4),
                                Container(
                                  width: 5,
                                  height: 5,
                                  decoration: BoxDecoration(
                                    shape: BoxShape.circle,
                                    color: isSelected ? p.accentInk : p.accent,
                                  ),
                                ),
                              ],
                            ],
                          ),
                        ),
                      ),
                    ),
                  );
                },
              ),
            ),
            if (!isViewingToday) ...[
              const SizedBox(width: 4),
              Semantics(
                button: true,
                label: s.t('오늘로 이동', 'Jump to today'),
                child: TextButton(
                  key: const ValueKey('schedule-date-today-btn'),
                  style: TextButton.styleFrom(
                    minimumSize: const Size(38, 30),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 0,
                    ),
                    tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                    foregroundColor: p.accent,
                    backgroundColor: p.selected,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(999),
                    ),
                  ),
                  onPressed: _jumpToToday,
                  child: FittedBox(
                    fit: BoxFit.scaleDown,
                    child: Text(
                      s.t('오늘', 'Today'),
                      maxLines: 1,
                      style: const TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                ),
              ),
            ],
            Semantics(
              button: true,
              label: s.t('다음 날짜로 이동', 'Next day'),
              child: IconButton(
                key: const ValueKey('schedule-date-next-btn'),
                style: IconButton.styleFrom(
                  minimumSize: const Size(30, 32),
                  fixedSize: const Size(30, 32),
                  padding: EdgeInsets.zero,
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                ),
                tooltip: s.t('다음 날', 'Next day'),
                onPressed: () => _shiftAnchorDays(1),
                icon: Icon(Icons.chevron_right_rounded, color: p.ink, size: 19),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildActiveStatusBanner({
    required _KlicPalette p,
    required AppStrings s,
    required BotSchedulesSummary counts,
  }) {
    final token = p.statusToken(_statusFilter);
    final label = _statusLabel(s, _statusFilter);
    final count = counts.countForStatus(_statusFilter);
    final prefix = _statusFilter == 'deferred' ? '↪ ' : '';
    return Container(
      color: p.panel,
      padding: const EdgeInsets.fromLTRB(10, 0, 10, 5),
      alignment: Alignment.centerLeft,
      child: Semantics(
        button: true,
        label: s.t(
          '$label $count 필터 해제',
          'Clear $label $count status filter',
        ),
        child: InkWell(
          key: const ValueKey('schedule-active-status-pill'),
          borderRadius: BorderRadius.circular(999),
          onTap: () => setState(() => _statusFilter = 'all'),
          child: Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
            decoration: BoxDecoration(
              color: token.bg,
              borderRadius: BorderRadius.circular(999),
              border: Border.all(color: token.border),
            ),
            child: Row(
              mainAxisSize: MainAxisSize.min,
              children: [
                Container(
                  width: 6,
                  height: 6,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: token.accent,
                  ),
                ),
                const SizedBox(width: 5),
                Text(
                  '$prefix$label $count',
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    color: token.fg,
                    fontFeatures: const [FontFeature.tabularFigures()],
                  ),
                ),
                const SizedBox(width: 4),
                Icon(Icons.close_rounded, size: 14, color: token.fg),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildBody({
    required _KlicPalette p,
    required AppStrings s,
    required bool isWide,
    required bool isTimeline,
    required List<BotScheduleItem> visibleItems,
    required List<BotScheduleBotLane> displayBots,
    required DateTime timelineStart,
    required int timelineDays,
    required double hourWidth,
    required double botColWidth,
  }) {
    if (widget.controller.botSchedulesLoading &&
        !widget.controller.botSchedulesLoaded) {
      return Center(child: CircularProgressIndicator(color: p.accent));
    }

    final error = widget.controller.botSchedulesError;
    if (error != null &&
        error.trim().isNotEmpty &&
        widget.controller.botSchedules.isEmpty) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 420),
            child: Container(
              padding: const EdgeInsets.all(20),
              decoration: BoxDecoration(
                color: p.panel,
                borderRadius: BorderRadius.circular(16),
                border: Border.all(color: p.border),
              ),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.error_outline_rounded, color: p.danger, size: 32),
                  const SizedBox(height: 10),
                  Text(
                    s.t('일정을 불러오지 못했습니다', 'Could not load schedules'),
                    style: TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w700,
                      color: p.ink,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    error,
                    textAlign: TextAlign.center,
                    style: TextStyle(fontSize: 12.5, color: p.muted),
                  ),
                  const SizedBox(height: 14),
                  FilledButton.icon(
                    style: FilledButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      backgroundColor: p.accent,
                      foregroundColor: p.accentInk,
                    ),
                    onPressed: () => _fetchWindow(),
                    icon: const Icon(Icons.refresh_rounded, size: 18),
                    label: Text(s.t('다시 시도', 'Retry')),
                  ),
                ],
              ),
            ),
          ),
        ),
      );
    }

    if (visibleItems.isEmpty && (!isTimeline || displayBots.isEmpty)) {
      return _buildEmptyState(p: p, s: s);
    }

    if (isTimeline) {
      return _buildTimelineView(
        p: p,
        s: s,
        visibleItems: visibleItems,
        displayBots: displayBots,
        timelineStart: timelineStart,
        timelineDays: timelineDays,
        hourWidth: hourWidth,
        botColWidth: botColWidth,
      );
    }

    return _buildCardListView(p: p, s: s, visibleItems: visibleItems);
  }

  Widget _buildEmptyState({required _KlicPalette p, required AppStrings s}) {
    final hasFilters =
        _statusFilter != 'all' ||
        _themeFilter != null ||
        _botFilter != null ||
        _searchQuery.trim().isNotEmpty ||
        _selectedDay != null;
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(24, 24, 24, 88),
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 420),
          child: Container(
            key: const ValueKey('schedule-empty-state'),
            padding: const EdgeInsets.all(24),
            decoration: BoxDecoration(
              color: p.panel,
              borderRadius: BorderRadius.circular(18),
              border: Border.all(color: p.border),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Icon(Icons.event_note_rounded, size: 36, color: p.accent),
                const SizedBox(height: 12),
                Text(
                  hasFilters
                      ? s.t(
                          '조건에 맞는 봇 일정이 없습니다',
                          'No bot schedules match your filters',
                        )
                      : s.t('등록된 봇 일정이 아직 없습니다', 'No bot schedules yet'),
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                    color: p.ink,
                  ),
                ),
                const SizedBox(height: 6),
                Text(
                  s.t(
                    '봇이 언제 무엇을 왜 하는지 한눈에 관리해 보세요.',
                    'Track what each bot will do, when, and why in one place.',
                  ),
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 13, color: p.muted),
                ),
                const SizedBox(height: 16),
                Wrap(
                  spacing: 8,
                  runSpacing: 8,
                  alignment: WrapAlignment.center,
                  children: [
                    if (hasFilters)
                      OutlinedButton(
                        style: OutlinedButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          foregroundColor: p.ink,
                          side: BorderSide(color: p.border),
                        ),
                        onPressed: () {
                          setState(() {
                            _statusFilter = 'all';
                            _themeFilter = null;
                            _botFilter = null;
                            _selectedDay = null;
                            _onlyScheduledBots = true;
                            _searchQuery = '';
                            _searchCtrl.clear();
                          });
                        },
                        child: Text(s.t('필터 초기화', 'Reset filters')),
                      ),
                    FilledButton.icon(
                      key: const ValueKey('schedule-empty-add-btn'),
                      style: FilledButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        backgroundColor: p.accent,
                        foregroundColor: p.accentInk,
                      ),
                      onPressed: () => _openCreateEditSheet(),
                      icon: const Icon(Icons.add_rounded, size: 18),
                      label: Text(s.t('+ 직접 일정 추가', '+ Add schedule')),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildCardListView({
    required _KlicPalette p,
    required AppStrings s,
    required List<BotScheduleItem> visibleItems,
  }) {
    if (visibleItems.isEmpty) {
      return _buildEmptyState(p: p, s: s);
    }
    return RefreshIndicator(
      color: p.accent,
      onRefresh: () => _fetchWindow(),
      child: ListView.separated(
        key: const ValueKey('schedule-card-list'),
        padding: const EdgeInsets.fromLTRB(12, 10, 12, 76),
        itemCount: visibleItems.length,
        separatorBuilder: (_, _) => const SizedBox(height: 10),
        itemBuilder: (context, index) {
          return _buildAgendaCard(p: p, s: s, item: visibleItems[index]);
        },
      ),
    );
  }

  Widget _buildAgendaCard({
    required _KlicPalette p,
    required AppStrings s,
    required BotScheduleItem item,
  }) {
    final token = p.statusToken(item.status);
    final isActive = _isScheduleActive(item);
    final startLocal = item.scheduledAtLocal;
    final today = _startOfDay(_now);
    final showDateTag =
        startLocal != null && !_isSameCalendarDay(startLocal, today);

    return _buildChamferSurface(
      chamferKey: ValueKey('schedule-card-chamfer-${item.id}'),
      tapKey: ValueKey('schedule-card-${item.id}'),
      p: p,
      token: token,
      isActive: isActive,
      onTap: () => _openInspector(item),
      child: IntrinsicHeight(
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Container(width: 3.5, color: token.accent),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(12, 11, 12, 11),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Padding(
                      padding: const EdgeInsets.only(right: 12),
                      child: Row(
                        children: [
                          _buildStatusRadarDot(
                            token.accent,
                            isActive: isActive,
                          ),
                          const SizedBox(width: 6),
                          Expanded(
                            child: Row(
                              children: [
                                Flexible(
                                  child: Text(
                                    _formatTimeRange(item),
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: TextStyle(
                                      fontSize: 12,
                                      fontWeight: FontWeight.w700,
                                      color: p.ink,
                                      fontFeatures: const [
                                        FontFeature.tabularFigures(),
                                      ],
                                    ),
                                  ),
                                ),
                                if (showDateTag) ...[
                                  const SizedBox(width: 6),
                                  Flexible(
                                    child: Container(
                                      padding: const EdgeInsets.symmetric(
                                        horizontal: 6,
                                        vertical: 2,
                                      ),
                                      decoration: BoxDecoration(
                                        color: p.soft,
                                        borderRadius: BorderRadius.circular(6),
                                        border: Border.all(color: p.border),
                                      ),
                                      child: Text(
                                        _formatDateShort(s, startLocal),
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                        style: TextStyle(
                                          fontSize: 10.5,
                                          fontWeight: FontWeight.w600,
                                          color: p.muted,
                                          fontFeatures: const [
                                            FontFeature.tabularFigures(),
                                          ],
                                        ),
                                      ),
                                    ),
                                  ),
                                ],
                              ],
                            ),
                          ),
                          const SizedBox(width: 6),
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 8,
                              vertical: 2,
                            ),
                            decoration: BoxDecoration(
                              color: token.bg,
                              borderRadius: BorderRadius.circular(999),
                              border: Border.all(color: token.border),
                            ),
                            child: Text(
                              '${item.isDeferred ? '↪ ' : ''}${_statusLabel(s, item.status)}',
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 10.5,
                                fontWeight: FontWeight.w700,
                                color: token.fg,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 6),
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            item.theme,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 11.5,
                              fontWeight: FontWeight.w600,
                              color: p.muted,
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 7,
                            vertical: 2,
                          ),
                          decoration: BoxDecoration(
                            color: p.soft,
                            borderRadius: BorderRadius.circular(6),
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Container(
                                width: 6,
                                height: 6,
                                decoration: BoxDecoration(
                                  shape: BoxShape.circle,
                                  color: item.botStatus == 'online'
                                      ? const Color(0xFF10B981)
                                      : p.muted.withValues(alpha: 0.5),
                                ),
                              ),
                              const SizedBox(width: 4),
                              Text(
                                item.botName,
                                style: TextStyle(
                                  fontSize: 11,
                                  fontWeight: FontWeight.w600,
                                  color: p.ink,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 4),
                    Text(
                      item.title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 14.5,
                        fontWeight: FontWeight.w800,
                        color: p.ink,
                        height: 1.25,
                      ),
                    ),
                    if (item.why.trim().isNotEmpty) ...[
                      const SizedBox(height: 6),
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.center,
                        children: [
                          Icon(
                            Icons.lightbulb_outline_rounded,
                            size: 13.5,
                            color: p.accent,
                          ),
                          const SizedBox(width: 4),
                          Expanded(
                            child: Text(
                              item.why,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 12,
                                color: p.muted,
                                height: 1.3,
                              ),
                            ),
                          ),
                        ],
                      ),
                    ],
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildTimelineView({
    required _KlicPalette p,
    required AppStrings s,
    required List<BotScheduleItem> visibleItems,
    required List<BotScheduleBotLane> displayBots,
    required DateTime timelineStart,
    required int timelineDays,
    required double hourWidth,
    required double botColWidth,
  }) {
    if (displayBots.isEmpty) {
      return _buildEmptyState(p: p, s: s);
    }

    final totalHours = timelineDays * 24;
    final totalTimelineWidth = totalHours * hourWidth;
    const double headerHeight = 34;
    const double cardHeight = 64;
    const double laneGap = 6;
    const double rowVertPad = 6;

    _scheduleTimelineAutoScroll(
      timelineStart: timelineStart,
      totalHours: totalHours,
      hourWidth: hourWidth,
    );

    final startEpochMs = timelineStart.toUtc().millisecondsSinceEpoch;
    final endEpochMs = timelineStart
        .add(Duration(hours: totalHours))
        .toUtc()
        .millisecondsSinceEpoch;

    final packedByBot = <String, PackedScheduleResult>{};
    final rowHeights = <String, double>{};
    for (final bot in displayBots) {
      final botItems = visibleItems.where((it) {
        if (it.botId != bot.id) return false;
        final st = DateTime.tryParse(it.scheduledAt)?.toUtc();
        if (st == null) return false;
        final sMs = st.millisecondsSinceEpoch;
        final eMs = sMs + it.durationMin.clamp(15, 1440) * 60000;
        return eMs >= startEpochMs && sMs <= endEpochMs;
      }).toList();
      final packed = packScheduleLanes(botItems);
      packedByBot[bot.id] = packed;
      final computed =
          rowVertPad * 2 +
          packed.laneCount * cardHeight +
          (packed.laneCount - 1) * laneGap;
      rowHeights[bot.id] = math.max(76.0, computed);
    }

    final nowMs = _now.toUtc().millisecondsSinceEpoch;
    final double? nowX = (nowMs >= startEpochMs && nowMs <= endEpochMs)
        ? ((nowMs - startEpochMs) / 3600000.0) * hourWidth
        : null;

    // Gate 1 Condition #5: single vertical scroll wrapping sticky bot col +
    // horizontal timeline inside Expanded (zero unbounded-height errors).
    return SingleChildScrollView(
      key: const ValueKey('schedule-timeline-view'),
      padding: const EdgeInsets.only(bottom: 76),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // Sticky left bot column
          SizedBox(
            width: botColWidth,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Container(
                  height: headerHeight,
                  padding: const EdgeInsets.symmetric(horizontal: 8),
                  alignment: Alignment.centerLeft,
                  decoration: BoxDecoration(
                    color: p.soft,
                    border: Border(
                      right: BorderSide(color: p.border),
                      bottom: BorderSide(color: p.border),
                    ),
                  ),
                  child: Text(
                    s.t(
                      '봇 (${displayBots.length})',
                      'Bots (${displayBots.length})',
                    ),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 11.5,
                      fontWeight: FontWeight.w700,
                      color: p.muted,
                      fontFeatures: const [FontFeature.tabularFigures()],
                    ),
                  ),
                ),
                for (final bot in displayBots)
                  Container(
                    key: ValueKey('schedule-timeline-bot-${bot.id}'),
                    height: rowHeights[bot.id]!,
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 6,
                    ),
                    decoration: BoxDecoration(
                      color: p.panel,
                      border: Border(
                        right: BorderSide(color: p.border),
                        bottom: BorderSide(color: p.border),
                      ),
                    ),
                    child: Column(
                      mainAxisAlignment: MainAxisAlignment.center,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Container(
                              width: 7,
                              height: 7,
                              decoration: BoxDecoration(
                                shape: BoxShape.circle,
                                color: bot.isOnline
                                    ? const Color(0xFF10B981)
                                    : p.muted.withValues(alpha: 0.45),
                              ),
                            ),
                            const SizedBox(width: 5),
                            Expanded(
                              child: Text(
                                bot.name,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 12,
                                  fontWeight: FontWeight.w700,
                                  height: 1.15,
                                  color: p.ink,
                                ),
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 3),
                        Text(
                          s.t(
                            '${packedByBot[bot.id]!.slots.length}건',
                            '${packedByBot[bot.id]!.slots.length} items',
                          ),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 10.5,
                            height: 1.15,
                            color: p.muted,
                            fontFeatures: const [FontFeature.tabularFigures()],
                          ),
                        ),
                      ],
                    ),
                  ),
              ],
            ),
          ),
          // Horizontally scrollable hourly strip
          Expanded(
            child: SingleChildScrollView(
              key: const ValueKey('schedule-timeline-horizontal-scroll'),
              controller: _timelineHorizontalCtrl,
              scrollDirection: Axis.horizontal,
              child: SizedBox(
                width: totalTimelineWidth,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    // Hourly ruler + midnight day dividers
                    SizedBox(
                      height: headerHeight,
                      width: totalTimelineWidth,
                      child: Stack(
                        children: [
                          Container(
                            color: p.soft,
                            child: Row(
                              children: [
                                for (var h = 0; h < totalHours; h++)
                                  _buildHourHeaderCell(
                                    p: p,
                                    s: s,
                                    dt: timelineStart.add(Duration(hours: h)),
                                    hourWidth: hourWidth,
                                    isMidnight: h % 24 == 0,
                                  ),
                              ],
                            ),
                          ),
                          if (nowX != null)
                            Positioned(
                              left: math.max(0, nowX - 4),
                              top: 0,
                              bottom: 0,
                              child: Column(
                                children: [
                                  Container(
                                    width: 8,
                                    height: 8,
                                    decoration: BoxDecoration(
                                      shape: BoxShape.circle,
                                      color: p.danger,
                                    ),
                                  ),
                                  Expanded(
                                    child: Container(
                                      width: 1.5,
                                      color: p.danger,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                        ],
                      ),
                    ),
                    // Bot lanes
                    for (final bot in displayBots)
                      _buildTimelineBotLaneRow(
                        p: p,
                        s: s,
                        bot: bot,
                        packed: packedByBot[bot.id]!,
                        rowHeight: rowHeights[bot.id]!,
                        totalHours: totalHours,
                        totalWidth: totalTimelineWidth,
                        hourWidth: hourWidth,
                        startEpochMs: startEpochMs,
                        cardHeight: cardHeight,
                        laneGap: laneGap,
                        rowVertPad: rowVertPad,
                        nowX: nowX,
                      ),
                  ],
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildHourHeaderCell({
    required _KlicPalette p,
    required AppStrings s,
    required DateTime dt,
    required double hourWidth,
    required bool isMidnight,
  }) {
    return Container(
      width: hourWidth,
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      alignment: Alignment.centerLeft,
      decoration: BoxDecoration(
        border: Border(
          left: BorderSide(
            color: isMidnight
                ? p.accent.withValues(alpha: 0.55)
                : p.border.withValues(alpha: 0.75),
            width: isMidnight ? 1.5 : 1,
          ),
          bottom: BorderSide(color: p.border),
        ),
      ),
      child: Row(
        children: [
          if (isMidnight) ...[
            Flexible(
              child: Text(
                _formatDateShort(s, dt),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 10.5,
                  fontWeight: FontWeight.w800,
                  height: 1.1,
                  color: p.accent,
                  fontFeatures: const [FontFeature.tabularFigures()],
                ),
              ),
            ),
            const SizedBox(width: 4),
          ],
          Text(
            '${_pad2(dt.hour)}:00',
            maxLines: 1,
            style: TextStyle(
              fontSize: 10.5,
              fontWeight: FontWeight.w600,
              height: 1.1,
              color: p.muted,
              fontFeatures: const [FontFeature.tabularFigures()],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildTimelineBotLaneRow({
    required _KlicPalette p,
    required AppStrings s,
    required BotScheduleBotLane bot,
    required PackedScheduleResult packed,
    required double rowHeight,
    required int totalHours,
    required double totalWidth,
    required double hourWidth,
    required int startEpochMs,
    required double cardHeight,
    required double laneGap,
    required double rowVertPad,
    required double? nowX,
  }) {
    return SizedBox(
      height: rowHeight,
      width: totalWidth,
      child: Stack(
        children: [
          // Hourly grid background
          Row(
            children: [
              for (var h = 0; h < totalHours; h++)
                Container(
                  width: hourWidth,
                  height: rowHeight,
                  decoration: BoxDecoration(
                    color: (h ~/ 24).isEven
                        ? p.ground
                        : p.soft.withValues(alpha: 0.5),
                    border: Border(
                      left: BorderSide(
                        color: h % 24 == 0
                            ? p.accent.withValues(alpha: 0.4)
                            : p.border.withValues(alpha: 0.55),
                        width: h % 24 == 0 ? 1.4 : 0.8,
                      ),
                      bottom: BorderSide(color: p.border),
                    ),
                  ),
                ),
            ],
          ),
          // Now indicator vertical line
          if (nowX != null)
            Positioned(
              left: nowX,
              top: 0,
              bottom: 0,
              child: Container(
                width: 1.5,
                color: p.danger.withValues(alpha: 0.85),
              ),
            ),
          // Packed schedule cards
          for (final slot in packed.slots)
            _buildTimelineCard(
              p: p,
              s: s,
              slot: slot,
              startEpochMs: startEpochMs,
              hourWidth: hourWidth,
              totalWidth: totalWidth,
              cardHeight: cardHeight,
              laneGap: laneGap,
              rowVertPad: rowVertPad,
            ),
        ],
      ),
    );
  }

  Widget _buildTimelineCard({
    required _KlicPalette p,
    required AppStrings s,
    required PackedScheduleSlot slot,
    required int startEpochMs,
    required double hourWidth,
    required double totalWidth,
    required double cardHeight,
    required double laneGap,
    required double rowVertPad,
  }) {
    final item = slot.item;
    final token = p.statusToken(item.status);
    final isActive = _isScheduleActive(item);
    final rawLeft = ((slot.startMs - startEpochMs) / 3600000.0) * hourWidth;
    final rawRight = ((slot.endMs - startEpochMs) / 3600000.0) * hourWidth;
    final clampedLeft = rawLeft
        .clamp(0.0, math.max(0.0, totalWidth - 96.0))
        .toDouble();
    final desiredWidth = math.max(96.0, rawRight - clampedLeft);
    final maxWidth = math.max(96.0, totalWidth - clampedLeft);
    final cardWidth = desiredWidth.clamp(96.0, maxWidth).toDouble();
    final top = rowVertPad + slot.laneIndex * (cardHeight + laneGap);

    return Positioned(
      left: clampedLeft,
      top: top,
      width: cardWidth,
      height: cardHeight,
      child: _buildChamferSurface(
        chamferKey: ValueKey('schedule-timeline-chamfer-${item.id}'),
        tapKey: ValueKey('schedule-timeline-card-${item.id}'),
        p: p,
        token: token,
        isActive: isActive,
        onTap: () => _openInspector(item),
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Container(width: 3, color: token.accent),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(7, 4, 7, 4),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Padding(
                      padding: const EdgeInsets.only(right: 5),
                      child: Row(
                        children: [
                          _buildStatusRadarDot(
                            token.accent,
                            isActive: isActive,
                          ),
                          const SizedBox(width: 4),
                          Expanded(
                            child: Text(
                              item.theme,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: TextStyle(
                                fontSize: 9.5,
                                fontWeight: FontWeight.w600,
                                height: 1.1,
                                color: p.muted,
                              ),
                            ),
                          ),
                          if (item.isDeferred)
                            Text(
                              '↪',
                              style: TextStyle(
                                fontSize: 10,
                                fontWeight: FontWeight.w800,
                                height: 1.1,
                                color: token.fg,
                              ),
                            ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 1.5),
                    Flexible(
                      child: Text(
                        item.title,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w700,
                          color: p.ink,
                          height: 1.12,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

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

/// Create / Edit Bot Schedule bottom sheet with required `why` validation.
class _BotScheduleFormSheet extends StatefulWidget {
  const _BotScheduleFormSheet({
    required this.controller,
    required this.bots,
    required this.existingThemes,
    required this.initialDate,
    this.existing,
    this.initialTaskId,
    this.initialTitle,
    this.initialTheme,
    this.initialWhy,
    this.initialBotId,
    this.roomId,
  });

  final HubController controller;
  final List<BotScheduleBotLane> bots;
  final List<String> existingThemes;
  final DateTime initialDate;
  final BotScheduleItem? existing;
  final int? initialTaskId;
  final String? initialTitle;
  final String? initialTheme;
  final String? initialWhy;
  final String? initialBotId;
  final String? roomId;

  @override
  State<_BotScheduleFormSheet> createState() => _BotScheduleFormSheetState();
}

class _BotScheduleFormSheetState extends State<_BotScheduleFormSheet> {
  final _formKey = GlobalKey<FormState>();
  late String _botId;
  late TextEditingController _themeCtrl;
  late TextEditingController _titleCtrl;
  late TextEditingController _whyCtrl;
  late TextEditingController _durationCtrl;
  late TextEditingController _deferReasonCtrl;
  late TextEditingController _detailsCtrl;
  late DateTime _date;
  late TimeOfDay _time;
  late String _status;
  bool _saving = false;
  String? _submitError;

  @override
  void initState() {
    super.initState();
    final existing = widget.existing;
    final requestedBotId = widget.initialBotId?.trim();
    _botId =
        existing?.botId ??
        (requestedBotId != null && requestedBotId.isNotEmpty
            ? requestedBotId
            : (widget.bots.isNotEmpty ? widget.bots.first.id : ''));
    _themeCtrl = TextEditingController(
      text: existing?.theme ?? widget.initialTheme ?? '',
    );
    _titleCtrl = TextEditingController(
      text: existing?.title ?? widget.initialTitle ?? '',
    );
    _whyCtrl = TextEditingController(
      text: existing?.why ?? widget.initialWhy ?? '',
    );
    _durationCtrl = TextEditingController(
      text: (existing?.durationMin ?? 60).toString(),
    );
    _deferReasonCtrl = TextEditingController(text: existing?.deferReason ?? '');
    _detailsCtrl = TextEditingController(text: existing?.details ?? '');

    final baseDt = existing?.scheduledAtLocal ?? widget.initialDate;
    _date = DateTime(baseDt.year, baseDt.month, baseDt.day);
    _time = TimeOfDay(hour: baseDt.hour, minute: baseDt.minute);
    _status = existing?.status ?? 'pending';
  }

  @override
  void dispose() {
    _themeCtrl.dispose();
    _titleCtrl.dispose();
    _whyCtrl.dispose();
    _durationCtrl.dispose();
    _deferReasonCtrl.dispose();
    _detailsCtrl.dispose();
    super.dispose();
  }

  void _setStartDateTime(DateTime value) {
    setState(() {
      _date = DateTime(value.year, value.month, value.day);
      _time = TimeOfDay(hour: value.hour, minute: value.minute);
    });
  }

  Widget _formQuickChip({
    required Key key,
    required String label,
    required VoidCallback onPressed,
    required _KlicPalette p,
  }) {
    return SizedBox(
      height: 48,
      child: OutlinedButton(
        key: key,
        style: OutlinedButton.styleFrom(
          minimumSize: const Size(48, 48),
          foregroundColor: p.ink,
          side: BorderSide(color: p.border),
          padding: const EdgeInsets.symmetric(horizontal: 12),
        ),
        onPressed: onPressed,
        child: Text(label, maxLines: 1),
      ),
    );
  }

  Future<void> _submit() async {
    final s = AppStrings.of(context, widget.controller);
    if (!(_formKey.currentState?.validate() ?? false)) return;
    if (_botId.trim().isEmpty) {
      setState(() {
        _submitError = s.t('담당 봇을 선택해 주세요.', 'Please select a bot.');
      });
      return;
    }
    final duration = int.tryParse(_durationCtrl.text.trim()) ?? 60;
    if (duration < 15 || duration > 1440) {
      setState(() {
        _submitError = s.t(
          '소요 시간은 15~1440분 사이로 입력해 주세요.',
          'Duration must be between 15 and 1440 minutes.',
        );
      });
      return;
    }
    final scheduledLocal = DateTime(
      _date.year,
      _date.month,
      _date.day,
      _time.hour,
      _time.minute,
    );
    final scheduledIso = scheduledLocal.toUtc().toIso8601String();

    setState(() {
      _saving = true;
      _submitError = null;
    });
    try {
      final BotScheduleItem saved;
      if (widget.existing == null) {
        saved = await widget.controller.createBotSchedule(
          botId: _botId,
          theme: _themeCtrl.text.trim(),
          title: _titleCtrl.text.trim(),
          why: _whyCtrl.text.trim(),
          scheduledAt: scheduledIso,
          durationMin: duration,
          status: _status,
          deferReason: _status == 'deferred'
              ? _deferReasonCtrl.text.trim()
              : '',
          details: _detailsCtrl.text.trim(),
          taskId: widget.initialTaskId,
          roomId: widget.roomId,
        );
      } else {
        saved = await widget.controller.updateBotSchedule(
          widget.existing!.id,
          botId: _botId,
          theme: _themeCtrl.text.trim(),
          title: _titleCtrl.text.trim(),
          why: _whyCtrl.text.trim(),
          scheduledAt: scheduledIso,
          durationMin: duration,
          status: _status,
          deferReason: _status == 'deferred'
              ? _deferReasonCtrl.text.trim()
              : '',
          details: _detailsCtrl.text.trim(),
        );
      }
      if (!mounted) return;
      Navigator.of(context).pop(saved);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _saving = false;
        _submitError = e is HubApiException ? e.message : e.toString();
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final p = _KlicPalette.of(context);
    final s = AppStrings.of(context, widget.controller);
    final bottomInset = MediaQuery.viewInsetsOf(context).bottom;
    final botChoices = List<BotScheduleBotLane>.from(widget.bots);
    if (_botId.isNotEmpty && !botChoices.any((b) => b.id == _botId)) {
      botChoices.insert(
        0,
        BotScheduleBotLane(
          id: _botId,
          name: widget.existing?.botName ?? _botId,
        ),
      );
    }

    return Align(
      alignment: Alignment.bottomCenter,
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 560),
        child: Container(
          key: const ValueKey('schedule-form-sheet'),
          decoration: BoxDecoration(
            color: p.panel,
            borderRadius: const BorderRadius.vertical(top: Radius.circular(24)),
            border: Border.all(color: p.border),
          ),
          child: SafeArea(
            top: false,
            child: SingleChildScrollView(
              padding: EdgeInsets.fromLTRB(20, 12, 20, 20 + bottomInset),
              child: Form(
                key: _formKey,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Center(
                      child: Container(
                        width: 40,
                        height: 4,
                        margin: const EdgeInsets.only(bottom: 12),
                        decoration: BoxDecoration(
                          color: p.border,
                          borderRadius: BorderRadius.circular(999),
                        ),
                      ),
                    ),
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            widget.existing == null
                                ? s.t('봇 일정 추가', 'New bot schedule')
                                : s.t('봇 일정 편집', 'Edit bot schedule'),
                            style: TextStyle(
                              fontSize: 17,
                              fontWeight: FontWeight.w800,
                              color: p.ink,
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
                    const SizedBox(height: 10),
                    // Bot dropdown
                    DropdownButtonFormField<String>(
                      key: const ValueKey('schedule-form-bot-dropdown'),
                      initialValue: botChoices.any((b) => b.id == _botId)
                          ? _botId
                          : null,
                      decoration: InputDecoration(
                        labelText: s.t('담당 봇', 'Assigned bot'),
                        filled: true,
                        fillColor: p.soft,
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                      ),
                      items: [
                        for (final bot in botChoices)
                          DropdownMenuItem<String>(
                            value: bot.id,
                            child: Text(bot.name),
                          ),
                      ],
                      onChanged: (value) {
                        if (value != null) setState(() => _botId = value);
                      },
                      validator: (v) => (v == null || v.trim().isEmpty)
                          ? s.t('담당 봇을 선택해 주세요.', 'Select a bot.')
                          : null,
                    ),
                    const SizedBox(height: 12),
                    // Theme
                    TextFormField(
                      key: const ValueKey('schedule-form-theme-field'),
                      controller: _themeCtrl,
                      decoration: InputDecoration(
                        labelText: s.t('주제 (테마)', 'Theme'),
                        hintText: s.t('예: Shipmas 해커톤', 'e.g. Q2 Launch'),
                        filled: true,
                        fillColor: p.soft,
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                      ),
                      validator: (v) => (v == null || v.trim().isEmpty)
                          ? s.t('주제를 입력해 주세요.', 'Theme is required.')
                          : null,
                    ),
                    if (widget.existingThemes.isNotEmpty) ...[
                      const SizedBox(height: 6),
                      Wrap(
                        spacing: 6,
                        runSpacing: 4,
                        children: [
                          for (final th in widget.existingThemes.take(6))
                            ActionChip(
                              label: Text(
                                th,
                                style: TextStyle(fontSize: 11.5, color: p.ink),
                              ),
                              backgroundColor: p.soft,
                              side: BorderSide(color: p.border),
                              onPressed: () =>
                                  setState(() => _themeCtrl.text = th),
                            ),
                        ],
                      ),
                    ],
                    const SizedBox(height: 12),
                    // Title
                    TextFormField(
                      key: const ValueKey('schedule-form-title-field'),
                      controller: _titleCtrl,
                      decoration: InputDecoration(
                        labelText: s.t('제목', 'Title'),
                        hintText: s.t('예: API Key 수령', 'e.g. Collect API keys'),
                        filled: true,
                        fillColor: p.soft,
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                      ),
                      validator: (v) => (v == null || v.trim().isEmpty)
                          ? s.t('제목을 입력해 주세요.', 'Title is required.')
                          : null,
                    ),
                    const SizedBox(height: 12),
                    // Required Why
                    TextFormField(
                      key: const ValueKey('schedule-form-why-field'),
                      controller: _whyCtrl,
                      minLines: 2,
                      maxLines: 4,
                      decoration: InputDecoration(
                        labelText: s.t('왜 하는가 (필수)', 'Why (required)'),
                        hintText: s.t(
                          '이 일정이 필요한 배경과 목적을 적어 주세요',
                          'Explain why this schedule is needed',
                        ),
                        filled: true,
                        fillColor: p.selected,
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                      ),
                      validator: (v) => (v == null || v.trim().isEmpty)
                          ? s.t(
                              '왜 하는가를 입력해 주세요.',
                              'Please enter why this is scheduled.',
                            )
                          : null,
                    ),
                    const SizedBox(height: 12),
                    if (widget.existing == null) ...[
                      Text(
                        s.t('빠른 시작 시간', 'Quick start time'),
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                          color: p.muted,
                        ),
                      ),
                      const SizedBox(height: 6),
                      Wrap(
                        spacing: 8,
                        runSpacing: 8,
                        children: [
                          _formQuickChip(
                            key: const ValueKey('schedule-preset-plus-30m'),
                            label: s.t('+30분', '+30 min'),
                            p: p,
                            onPressed: () => _setStartDateTime(
                              DateTime.now().add(const Duration(minutes: 30)),
                            ),
                          ),
                          _formQuickChip(
                            key: const ValueKey('schedule-preset-plus-1h'),
                            label: s.t('+1시간', '+1 hour'),
                            p: p,
                            onPressed: () => _setStartDateTime(
                              DateTime.now().add(const Duration(hours: 1)),
                            ),
                          ),
                          _formQuickChip(
                            key: const ValueKey('schedule-preset-tomorrow-9am'),
                            label: s.t('내일 09:00', 'Tomorrow 09:00'),
                            p: p,
                            onPressed: () {
                              final tomorrow = DateTime.now().add(
                                const Duration(days: 1),
                              );
                              _setStartDateTime(
                                DateTime(
                                  tomorrow.year,
                                  tomorrow.month,
                                  tomorrow.day,
                                  9,
                                ),
                              );
                            },
                          ),
                        ],
                      ),
                      const SizedBox(height: 12),
                    ],
                    // Date & Time pickers
                    Row(
                      children: [
                        Expanded(
                          child: OutlinedButton.icon(
                            key: const ValueKey('schedule-form-date-btn'),
                            style: OutlinedButton.styleFrom(
                              minimumSize: const Size(48, 48),
                              foregroundColor: p.ink,
                              side: BorderSide(color: p.border),
                            ),
                            onPressed: () async {
                              final picked = await showDatePicker(
                                context: context,
                                initialDate: _date,
                                firstDate: DateTime(2024),
                                lastDate: DateTime(2035),
                              );
                              if (!mounted || picked == null) return;
                              setState(() => _date = picked);
                            },
                            icon: const Icon(
                              Icons.calendar_today_rounded,
                              size: 16,
                            ),
                            label: Text(
                              '${_date.year}-${_pad2(_date.month)}-${_pad2(_date.day)}',
                              style: const TextStyle(
                                fontFeatures: [FontFeature.tabularFigures()],
                              ),
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: OutlinedButton.icon(
                            key: const ValueKey('schedule-form-time-btn'),
                            style: OutlinedButton.styleFrom(
                              minimumSize: const Size(48, 48),
                              foregroundColor: p.ink,
                              side: BorderSide(color: p.border),
                            ),
                            onPressed: () async {
                              final picked = await showTimePicker(
                                context: context,
                                initialTime: _time,
                              );
                              if (!mounted || picked == null) return;
                              setState(() => _time = picked);
                            },
                            icon: const Icon(Icons.schedule_rounded, size: 16),
                            label: Text(
                              '${_pad2(_time.hour)}:${_pad2(_time.minute)}',
                              style: const TextStyle(
                                fontFeatures: [FontFeature.tabularFigures()],
                              ),
                            ),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    // Duration
                    TextFormField(
                      key: const ValueKey('schedule-form-duration-field'),
                      controller: _durationCtrl,
                      keyboardType: TextInputType.number,
                      inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                      decoration: InputDecoration(
                        labelText: s.t('소요 시간(분)', 'Duration (minutes)'),
                        filled: true,
                        fillColor: p.soft,
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                      ),
                      validator: (v) {
                        final n = int.tryParse((v ?? '').trim());
                        if (n == null || n < 15 || n > 1440) {
                          return '15–1440';
                        }
                        return null;
                      },
                    ),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        for (final mins in const [15, 30, 60, 90, 120])
                          SizedBox(
                            height: 48,
                            child: ChoiceChip(
                              key: ValueKey('schedule-duration-$mins'),
                              label: Text(
                                '$mins분',
                                style: const TextStyle(
                                  fontSize: 12,
                                  fontFeatures: [FontFeature.tabularFigures()],
                                ),
                              ),
                              selected: _durationCtrl.text.trim() == '$mins',
                              onSelected: (_) =>
                                  setState(() => _durationCtrl.text = '$mins'),
                            ),
                          ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    // Status selector
                    Text(
                      s.t('상태', 'Status'),
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                        color: p.muted,
                      ),
                    ),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        for (final st in kBotScheduleStatuses)
                          ChoiceChip(
                            label: Text(
                              st == 'deferred'
                                  ? '↪ ${_statusLabel(s, st)}'
                                  : _statusLabel(s, st),
                            ),
                            selected: _status == st,
                            onSelected: (_) => setState(() => _status = st),
                          ),
                      ],
                    ),
                    if (_status == 'deferred') ...[
                      const SizedBox(height: 12),
                      TextFormField(
                        key: const ValueKey('schedule-form-defer-reason-field'),
                        controller: _deferReasonCtrl,
                        decoration: InputDecoration(
                          labelText: s.t('이연 사유', 'Defer reason'),
                          filled: true,
                          fillColor: p.soft,
                          border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(12),
                          ),
                        ),
                      ),
                    ],
                    const SizedBox(height: 12),
                    // Details
                    TextFormField(
                      key: const ValueKey('schedule-form-details-field'),
                      controller: _detailsCtrl,
                      minLines: 2,
                      maxLines: 4,
                      decoration: InputDecoration(
                        labelText: s.t('세부 메모 (선택)', 'Details (optional)'),
                        filled: true,
                        fillColor: p.soft,
                        border: OutlineInputBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                      ),
                    ),
                    if (_submitError != null) ...[
                      const SizedBox(height: 10),
                      Text(
                        _submitError!,
                        style: TextStyle(
                          fontSize: 12.5,
                          color: p.danger,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ],
                    const SizedBox(height: 16),
                    FilledButton(
                      key: const ValueKey('schedule-form-save-btn'),
                      style: FilledButton.styleFrom(
                        minimumSize: const Size(48, 48),
                        backgroundColor: p.accent,
                        foregroundColor: p.accentInk,
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(12),
                        ),
                      ),
                      onPressed: _saving ? null : _submit,
                      child: _saving
                          ? SizedBox(
                              width: 20,
                              height: 20,
                              child: CircularProgressIndicator(
                                strokeWidth: 2,
                                color: p.accentInk,
                              ),
                            )
                          : Text(
                              widget.existing == null
                                  ? s.t('일정 추가', 'Add schedule')
                                  : s.t('변경 사항 저장', 'Save changes'),
                              style: const TextStyle(
                                fontSize: 14,
                                fontWeight: FontWeight.w700,
                              ),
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
