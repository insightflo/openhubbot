part of '../chat_room_screen.dart';

// ─────────────────────────────────────────────────────────────────────────
// Muse-style Bot Inspector: bottom sheet (Tasks & Schedules / Approvals /
// Ledger tabs), per-work step viewer, full-record detail sheet (tap-to-view
// on Approvals & Ledger cards, tolerant to both the live hub and legacy
// demo shared-state schemas), and the trace waterfall sheet.
//
// Entry points: the ChatRoomScreen AppBar bot title block
// (`chat-appbar-bot-inspector-trigger`), the wide-viewport icon button
// (`chat-bot-inspector-btn`), and the `⋯` room menu item
// (`chat-room-bot-inspector-item`). The message trace strip in
// `chat_room_timeline.dart` reuses `_openTraceWaterfallSheet`.
//
// All data comes from `HubController.fetchBotInspector`, which fails soft to
// the cached snapshot on older hubs (no `/api/peers/<id>/inspector` endpoint).
// ─────────────────────────────────────────────────────────────────────────

/// Tolerant int reader for trace/inspector payloads (num or numeric string).
int _traceNum(Map<String, dynamic> map, List<String> keys) {
  for (final key in keys) {
    final value = map[key];
    if (value is num) return value.toInt();
    if (value is String) {
      final parsed = double.tryParse(value.trim());
      if (parsed != null) return parsed.toInt();
    }
  }
  return 0;
}

/// Tolerant double reader for trace/inspector payloads.
double _traceDouble(Map<String, dynamic> map, List<String> keys) {
  for (final key in keys) {
    final value = map[key];
    if (value is num) return value.toDouble();
    if (value is String) {
      final parsed = double.tryParse(value.trim());
      if (parsed != null) return parsed;
    }
  }
  return 0;
}

/// Normalizes a `List<Map>`-shaped field (steps, spans, work items, …).
List<Map<String, dynamic>> _traceMapList(dynamic raw) {
  if (raw is! List) return const <Map<String, dynamic>>[];
  return raw
      .whereType<Map>()
      .map((m) => Map<String, dynamic>.from(m))
      .toList(growable: false);
}

/// Trace step list — prefers `steps`, falls back to `spans` so traces with
/// only waterfall spans still render a step count.
List<Map<String, dynamic>> _traceStepList(Map<String, dynamic> trace) {
  final steps = _traceMapList(trace['steps']);
  if (steps.isNotEmpty) return steps;
  return _traceMapList(trace['spans']);
}

/// Compact human duration label: `8.5초` / `1분 12초` (EN `8.5s` / `1m 12s`).
String _traceDurationLabel(int milliseconds, AppStrings s) {
  if (milliseconds <= 0) return '0${s.t('초', 's')}';
  final seconds = milliseconds / 1000;
  if (seconds < 60) {
    final fixed = seconds.toStringAsFixed(1);
    final trimmed = fixed.endsWith('.0')
        ? seconds.toStringAsFixed(0)
        : fixed;
    return '$trimmed${s.t('초', 's')}';
  }
  final minutes = seconds ~/ 60;
  final rem = (seconds - minutes * 60).round();
  return rem > 0
      ? s.t('$minutes분 $rem초', '${minutes}m ${rem}s')
      : s.t('$minutes분', '${minutes}m');
}

/// Safe text coercion for loosely typed trace payloads.
String _traceText(dynamic value) =>
    value == null ? '' : value.toString().trim();

/// Small single-line clip helper matching the web trace waterfall labels.
String _traceClipText(String value, int maxChars) {
  final clean = value.trim();
  if (clean.length <= maxChars) return clean;
  if (maxChars <= 1) return clean.substring(0, maxChars);
  return '${clean.substring(0, maxChars - 1).trimRight()}…';
}

/// Normalizes trace span kind aliases to the same small vocabulary as the
/// web dashboard (`llm`, `tool`, `wait`, `handoff`, `error`). Unknown but
/// non-empty kinds are rendered as tool spans, mirroring the web normalizer.
String _normalizeTraceKind(dynamic rawKind) {
  final kind = _traceText(rawKind).toLowerCase();
  if (kind == 'llm' ||
      kind == 'model' ||
      kind == 'ai' ||
      kind == 'llm_call' ||
      kind == 'model_call') {
    return 'llm';
  }
  if (kind == 'tool' ||
      kind == 'function' ||
      kind == 'tool_call' ||
      kind == 'action') {
    return 'tool';
  }
  if (kind == 'wait' ||
      kind == 'waiting' ||
      kind == 'sleep' ||
      kind == 'delay') {
    return 'wait';
  }
  if (kind == 'handoff' ||
      kind == 'transfer' ||
      kind == 'delegate' ||
      kind == 'hand_over') {
    return 'handoff';
  }
  if (kind == 'error' ||
      kind == 'fail' ||
      kind == 'failed' ||
      kind == 'retry') {
    return 'error';
  }
  return kind.isNotEmpty ? 'tool' : '';
}

String _traceKindLabel(String kind, AppStrings s) => switch (kind) {
  'llm' => s.t('LLM 추론', 'LLM inference'),
  'tool' => s.t('도구 실행', 'Tool run'),
  'wait' => s.t('대기', 'Wait'),
  'handoff' => s.t('인계', 'Handoff'),
  'error' => s.t('실패', 'Failed'),
  _ => s.t('단계', 'Step'),
};

const Map<String, List<String>> _traceToolPurposeLabels = {
  'list_peers': ['봇·사용자 목록 확인', 'Check peers'],
  'list_rooms': ['대화방 목록 확인', 'List rooms'],
  'read_room_messages': ['대화 기록 읽기', 'Read room messages'],
  'search_messages': ['메시지 검색', 'Search messages'],
  'todo_write': ['작업 계획 정리', 'Organize work plan'],
  'read_spill': ['이전 맥락 복원', 'Restore saved context'],
  'fleet_health_audit': ['플릿 상태 점검', 'Check fleet health'],
  'list_tasks': ['업무 목록 확인', 'List tasks'],
  'list_bot_schedules': ['봇 예약 확인', 'List bot schedules'],
  'upsert_bot_schedule': ['봇 예약 저장', 'Save bot schedule'],
  'update_bot_schedule_status': ['예약 상태 갱신', 'Update schedule status'],
  'delete_bot_schedule': ['봇 예약 삭제', 'Delete bot schedule'],
  'list_shared_states': ['공유 진척 확인', 'List shared states'],
  'record_shared_state': ['공유 진척 기록', 'Record shared state'],
  'list_routines': ['루틴 목록 확인', 'List routines'],
  'list_memories': ['기억·규칙 확인', 'List memories'],
  'list_pending_approvals': ['승인 요청 확인', 'List pending approvals'],
  'list_background_jobs': ['백그라운드 작업 확인', 'List background jobs'],
  'start_background_job': ['백그라운드 작업 시작', 'Start background job'],
  'message_background_job': ['백그라운드 작업에 지시', 'Message background job'],
  'cancel_background_job': ['백그라운드 작업 중단', 'Cancel background job'],
  'create_decision_card': ['결정 카드 작성', 'Create decision card'],
  'ask_bot_status': ['봇 상태 질문', 'Ask bot status'],
  'send_message_to_bot': ['봇에게 메시지 전달', 'Send message to bot'],
  'broadcast_message': ['여러 봇에게 메시지 전달', 'Broadcast message'],
  'create_and_assign_task': ['하위 업무 생성·배정', 'Create and assign task'],
  'update_task': ['업무 내용 갱신', 'Update task'],
  'reassign_task': ['업무 담당 재배정', 'Reassign task'],
  'hide_task_room': ['업무방 숨기기', 'Hide task room'],
  'hide_done_task_rooms': ['완료 업무방 정리', 'Hide completed task rooms'],
  'update_peer': ['피어 정보 갱신', 'Update peer'],
  'interrupt_peer': ['피어 작업 중단', 'Interrupt peer'],
  'reconnect_bot': ['봇 재연결', 'Reconnect bot'],
  'create_room': ['대화방 생성', 'Create room'],
  'create_routine': ['루틴 생성', 'Create routine'],
  'update_routine': ['루틴 수정', 'Update routine'],
  'delete_routine': ['루틴 삭제', 'Delete routine'],
  'run_routine_now': ['루틴 즉시 실행', 'Run routine now'],
  'cancel_mission': ['미션 취소', 'Cancel mission'],
  'list_missions': ['미션 목록 확인', 'List missions'],
  'diagnose_stuck_task': ['막힌 업무 진단', 'Diagnose stuck task'],
  'plan_mission': ['미션 계획 수립', 'Plan mission'],
  'launch_mission': ['미션 실행 시작', 'Launch mission'],
  'save_shared_memory': ['공유 기억 저장', 'Save shared memory'],
  'ops_self_audit': ['운영 상태 자가 점검', 'Run operations self-audit'],
  'upsert_dossier': ['봇 dossier 저장', 'Save dossier'],
  'suppress_false_positive': ['오탐 억제', 'Suppress false positive'],
  'update_hub_settings': ['허브 설정 변경', 'Update hub settings'],
  'list_host_capabilities': ['호스트 기능 확인', 'List host capabilities'],
  'register_host_agent': ['호스트 에이전트 등록', 'Register host agent'],
  'add_host_cli_bot': ['CLI 봇 연결', 'Add CLI bot'],
  'update_room': ['대화방 설정 수정', 'Update room'],
  'delete_room': ['대화방 삭제', 'Delete room'],
  'decide_approval': ['승인 요청 처리', 'Decide approval'],
  'propose_no_ask_rule': ['묻지 않는 규칙 제안', 'Propose a no-ask rule'],
  'stop_no_ask_rule': ['묻지 않는 규칙 끄기', 'Stop a no-ask rule'],
};

bool _isRawTraceSpanId(String value) {
  final clean = value.trim().toLowerCase();
  return RegExp(r'^(?:s|span)[-_]?\d+$').hasMatch(clean);
}

/// Humanizes broker tool names using the web dashboard parity map. Machine
/// IDs such as `s1` are deliberately never echoed back as user-facing labels.
String _humanizeTraceToolPurpose(String name, String summary, AppStrings s) {
  final rawName = name.trim();
  final key = rawName
      .toLowerCase()
      .replaceAll(RegExp(r'[^a-z0-9]+'), '_')
      .replaceAll(RegExp(r'^_+|_+$'), '');
  final known = _traceToolPurposeLabels[key];
  if (known != null) return s.t(known[0], known[1]);
  final words = key.split('_').where((part) => part.isNotEmpty).join(' ');
  if (words.isNotEmpty && !_isRawTraceSpanId(rawName)) {
    return s.t('도구 실행: ', 'Run tool: ') + words;
  }
  if (rawName.isNotEmpty && key.isEmpty && !_isRawTraceSpanId(rawName)) {
    return rawName;
  }
  final hint = _traceClipText(summary, 44);
  return hint.isNotEmpty ? hint : _traceKindLabel('tool', s);
}

String _traceFirstText(Map<String, dynamic> step, List<String> keys) {
  for (final key in keys) {
    final value = _traceText(step[key]);
    if (value.isNotEmpty) return value;
  }
  return '';
}

/// Resolves the user-facing trace step/span headline with web parity:
/// purpose/subtask first, then `label`/`name`/`title`, then summary, and
/// finally the kind label. Span IDs (`s1`, `span-2`, …) are never labels.
String _traceStepDisplayLabel(Map<String, dynamic> step, AppStrings s) {
  final purpose = _traceText(step['purpose']);
  final subtask = _traceText(step['subtask_title'] ?? step['subtaskTitle']);
  if (purpose.isNotEmpty && subtask.isNotEmpty && purpose != subtask) {
    return purpose.contains(subtask) ? purpose : '$purpose · $subtask';
  }
  if (purpose.isNotEmpty) return purpose;
  if (subtask.isNotEmpty) return subtask;

  final kind = _normalizeTraceKind(step['kind'] ?? step['type']);
  final resolvedName = _traceFirstText(step, const ['label', 'name', 'title']);
  final summary = _traceText(step['summary']);
  if (kind == 'tool') {
    return _humanizeTraceToolPurpose(resolvedName, summary, s);
  }
  if (resolvedName.isNotEmpty && !_isRawTraceSpanId(resolvedName)) {
    return resolvedName;
  }
  if (summary.isNotEmpty) return _traceClipText(summary, 52);
  return _traceKindLabel(kind, s);
}

/// Short clock label (`14:05` today, `12.24` otherwise) for step/work rows.
String _inspectorClockLabel(String iso) {
  final parsed = DateTime.tryParse(iso)?.toLocal();
  if (parsed == null) return '';
  final now = DateTime.now();
  final sameDay =
      parsed.year == now.year && parsed.month == now.month && parsed.day == now.day;
  String two(int v) => v.toString().padLeft(2, '0');
  if (sameDay) return '${two(parsed.hour)}:${two(parsed.minute)}';
  return '${parsed.month}.${two(parsed.day)}';
}

IconData _stepStatusIcon(String status) => switch (status) {
  'done' => Icons.check_circle_rounded,
  'active' => Icons.play_circle_fill_rounded,
  'error' => Icons.error_outline_rounded,
  _ => Icons.radio_button_unchecked_rounded,
};

Color _stepStatusColor(String status, bool isDark) => switch (status) {
  'done' => isDark ? AppColors.emerald : AppColors.emeraldLightText,
  'active' => isDark ? AppColors.cyan : AppColors.cyanLightText,
  'error' => isDark ? AppColors.rose : AppColors.roseLightText,
  _ => isDark ? AppColors.darkMuted : AppColors.lightMuted,
};

String _workStatusLabel(String status, AppStrings s) => switch (status) {
  'done' => s.t('완료', 'Done'),
  'in_progress' => s.t('진행 중', 'In progress'),
  'review' => s.t('확인 필요', 'Review'),
  'blocked' => s.t('막힘', 'Blocked'),
  'needs_decision' => s.t('결정 필요', 'Needs decision'),
  'queued' => s.t('대기 중', 'Queued'),
  'hold' => s.t('보류', 'Hold'),
  'deferred' => s.t('연기됨', 'Deferred'),
  'error' => s.t('오류', 'Error'),
  _ => s.t('예정', 'Pending'),
};

Color _workStatusColor(String status, bool isDark) => switch (status) {
  'done' => isDark ? AppColors.emerald : AppColors.emeraldLightText,
  'in_progress' => isDark ? AppColors.cyan : AppColors.cyanLightText,
  'review' => isDark ? AppColors.amber : AppColors.amberLightText,
  'blocked' => isDark ? AppColors.rose : AppColors.roseLightText,
  'needs_decision' => isDark ? AppColors.amber : AppColors.amberLightText,
  'queued' => isDark ? AppColors.amber : AppColors.amberLightText,
  'hold' => isDark ? AppColors.violet : AppColors.violetLightText,
  'deferred' => isDark ? AppColors.violet : AppColors.violetLightText,
  'error' => isDark ? AppColors.rose : AppColors.roseLightText,
  _ => isDark ? AppColors.darkSoft : AppColors.slateLightText,
};

/// Humanizes approval statuses for the 승인 tab (raw broker values such as
/// `pending`/`approved` never surface untranslated). Mirrors the chat
/// approval bubble vocabulary (승인 대기/승인됨/거절됨/수정 요청됨/취소됨).
String _inspectorApprovalStatusLabel(String status, AppStrings s) =>
    switch (status) {
      'pending' => s.t('승인 대기', 'Pending'),
      'approved' || 'approve' => s.t('승인됨', 'Approved'),
      'rejected' || 'reject' => s.t('거절됨', 'Rejected'),
      'revision_requested' || 'revise' || 'revised' => s.t(
        '수정 요청됨',
        'Revision requested',
      ),
      'cancelled' || 'canceled' || 'deleted' => s.t('취소됨', 'Cancelled'),
      _ => status,
    };

Color _inspectorApprovalStatusColor(String status, bool isDark) =>
    switch (status) {
      'pending' => isDark ? AppColors.amber : AppColors.amberLightText,
      'approved' || 'approve' => isDark
          ? AppColors.emerald
          : AppColors.emeraldLightText,
      'rejected' || 'reject' => isDark
          ? AppColors.rose
          : AppColors.roseLightText,
      'cancelled' || 'canceled' || 'deleted' => isDark
          ? AppColors.darkMuted
          : AppColors.lightMuted,
      _ => isDark ? AppColors.violet : AppColors.violetLightText,
    };

/// Tolerant multi-key text reader for inspector payloads so both the live
/// hub schema (`topic`, `summary`, `next_action`, …) and the legacy demo
/// schema (`key`, `value`, …) render fully populated cards.
String _inspectorText(Map<String, dynamic> map, List<String> keys) {
  for (final key in keys) {
    final value = _traceText(map[key]);
    if (value.isNotEmpty) return value;
  }
  return '';
}

/// Truthy reader for boolean-ish flags: `needs_ceo_decision` arrives as
/// bool, 0/1 or "true" depending on the hub.
bool _flagTruthy(dynamic value) =>
    value == true || value == 1 || value == '1' || value == 'true';

/// Converts a schedule map (`BotScheduleItem.toJson` shape) into the work
/// item contract consumed by `_WorkStepSheet`.
Map<String, dynamic> _scheduleAsWorkItem(
  Map<String, dynamic> schedule,
  AppStrings s,
) {
  final status = (schedule['status'] ?? 'pending').toString();
  final done = status == 'done';
  final why = (schedule['why'] ?? '').toString().trim();
  final details = (schedule['details'] ?? '').toString().trim();
  return <String, dynamic>{
    'id': 'schedule-${schedule['id']?.toString() ?? ''}',
    'kind': 'schedule',
    'title': (schedule['title'] ?? '').toString(),
    'status': status,
    'summary': details.isNotEmpty ? details : why,
    'room_id': schedule['room_id']?.toString() ?? '',
    'scheduled_at': schedule['scheduled_at']?.toString() ?? '',
    'created_at': schedule['created_at']?.toString() ?? '',
    'updated_at': schedule['updated_at']?.toString() ?? '',
    'steps': <Map<String, dynamic>>[
      {'name': s.t('예약 등록', 'Scheduled'), 'status': 'done'},
      {
        'name': status == 'hold'
            ? s.t('보류 중', 'On hold')
            : status == 'deferred'
            ? s.t('연기됨', 'Deferred')
            : s.t('작업 실행', 'Run work'),
        'status': done
            ? 'done'
            : (status == 'pending' ? 'pending' : 'active'),
      },
      {'name': s.t('결과 보고', 'Report results'), 'status': done ? 'done' : 'pending'},
    ],
  };
}

extension _ChatRoomInspectorSheet on _ChatRoomScreenState {
  /// Opens the Muse-style Bot Inspector bottom sheet for [botId].
  Future<void> _openBotInspectorSheet(String botId) async {
    final s = AppStrings.of(context, widget.controller);
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: Colors.transparent,
      builder: (_) => _BotInspectorSheet(
        controller: widget.controller,
        botId: botId,
        strings: s,
        onOpenWorkItem: _openWorkStepSheet,
      ),
    );
  }

  /// Opens the per-work step viewer (status pill + vertical step checklist +
  /// selected step detail + optional trace waterfall entry).
  Future<void> _openWorkStepSheet(Map<String, dynamic> workItem) async {
    final s = AppStrings.of(context, widget.controller);
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: Colors.transparent,
      builder: (_) => _WorkStepSheet(
        workItem: workItem,
        strings: s,
        onOpenTrace: _openTraceWaterfallSheet,
      ),
    );
  }

  /// Opens the trace waterfall sheet (KPI summary + proportional span bars +
  /// `가장 느림` badge + tap-to-expand span detail).
  Future<void> _openTraceWaterfallSheet(Map<String, dynamic> trace) async {
    final s = AppStrings.of(context, widget.controller);
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: Colors.transparent,
      builder: (_) => _TraceWaterfallSheet(trace: trace, strings: s),
    );
  }
}

/// The Bot Inspector bottom sheet: peer header with live status, three tabs
/// (작업·예약 / 승인 / 원장), and fail-soft cached data from
/// `HubController.fetchBotInspector`.
class _BotInspectorSheet extends StatefulWidget {
  const _BotInspectorSheet({
    required this.controller,
    required this.botId,
    required this.strings,
    required this.onOpenWorkItem,
  });

  final HubController controller;
  final String botId;
  final AppStrings strings;
  final Future<void> Function(Map<String, dynamic> workItem) onOpenWorkItem;

  @override
  State<_BotInspectorSheet> createState() => _BotInspectorSheetState();
}

class _BotInspectorSheetState extends State<_BotInspectorSheet> {
  Map<String, dynamic>? _data;
  Object? _error;
  bool _loading = true;
  int _tabIndex = 0;
  bool _schedulesExpanded = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    try {
      final data = await widget.controller.fetchBotInspector(widget.botId);
      if (!mounted) return;
      setState(() {
        _data = data;
        _error = null;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = e;
        _loading = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.strings;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final surface = isDark ? AppColors.darkPanel : AppColors.lightCard;
    final hairline = isDark ? AppColors.darkBorder : AppColors.lightBorder;

    return DraggableScrollableSheet(
      key: const ValueKey('chat-bot-inspector-sheet'),
      expand: false,
      initialChildSize: 0.82,
      minChildSize: 0.4,
      maxChildSize: 0.95,
      builder: (context, scrollController) => Container(
        clipBehavior: Clip.antiAlias,
        decoration: BoxDecoration(
          color: surface,
          borderRadius: const BorderRadius.vertical(
            top: Radius.circular(AppRadius.sheet),
          ),
          border: Border(top: BorderSide(color: hairline, width: 0.9)),
        ),
        child: AppSheetSafeArea(
          child: Column(
            children: [
              const SizedBox(height: 8),
              Container(
                width: 38,
                height: 4,
                decoration: BoxDecoration(
                  color: Theme.of(context).colorScheme.onSurface.withValues(
                    alpha: 0.2,
                  ),
                  borderRadius: BorderRadius.circular(999),
                ),
              ),
              _buildHeader(context, s, isDark),
              _buildTabs(context, s, isDark, hairline),
              Expanded(
                child: _loading
                    ? Center(
                        child: SizedBox(
                          width: 26,
                          height: 26,
                          child: CircularProgressIndicator(strokeWidth: 2.4),
                        ),
                      )
                    : _error != null
                    ? _buildErrorState(context, s, isDark)
                    : _buildTabContent(context, s, isDark, scrollController),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildHeader(BuildContext context, AppStrings s, bool isDark) {
    // Prefer the live controller peer (status updates in real time); the
    // payload `peer` map is the fallback for older-hub cached snapshots.
    final livePeer = widget.controller.peerById(widget.botId);
    final rawPeer = _data?['peer'];
    final peer = livePeer ??
        (rawPeer is Map ? PeerInfo.fromJson(Map<String, dynamic>.from(rawPeer)) : null);
    final name = peer?.label ?? widget.botId;
    final online = peer?.isOnline ?? false;
    final working = peer?.isWorking ?? false;
    final statusColor = working
        ? (isDark ? AppColors.cyan : AppColors.cyanLightText)
        : online
        ? (isDark ? AppColors.emerald : AppColors.emeraldLightText)
        : (isDark ? AppColors.darkMuted : AppColors.lightMuted);
    final activityDetail = (peer?.activityDetail ?? '').trim();
    final statusLine = activityDetail.isNotEmpty
        ? '${working ? s.t('작업 중', 'Working') : online ? s.t('온라인', 'Online') : s.t('오프라인', 'Offline')} · $activityDetail'
        : working
        ? s.t('작업 중', 'Working')
        : online
        ? s.t('온라인', 'Online')
        : s.t('오프라인', 'Offline');
    final summary = (peer?.summary ?? '').trim();
    final subtitleLine = summary.isNotEmpty
        ? '$statusLine · $summary'
        : statusLine;

    return Padding(
      padding: const EdgeInsets.fromLTRB(14, 10, 8, 6),
      child: Row(
        children: [
          BotAvatarWidget(
            key: ValueKey('chat-inspector-avatar-${widget.botId}'),
            peer: peer,
            size: 36,
            isOffline: !online,
            slimeState: resolveBotSlimeState(
              status: peer?.status ?? 'offline',
              activity: peer?.activity,
              isBusy: working,
            ),
            animate: false,
            semanticLabel: s.t('$name 아바타', '$name avatar'),
          ),
          const SizedBox(width: 10),
          Expanded(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  name,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 16.5,
                    fontWeight: FontWeight.w800,
                    letterSpacing: -0.2,
                  ),
                ),
                const SizedBox(height: 1.5),
                Text(
                  subtitleLine,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w600,
                    color: statusColor,
                  ),
                ),
              ],
            ),
          ),
          IconButton(
            key: const ValueKey('chat-inspector-close-btn'),
            style: IconButton.styleFrom(
              minimumSize: const Size(48, 48),
              visualDensity: VisualDensity.standard,
            ),
            tooltip: s.t('닫기', 'Close'),
            icon: const Icon(Icons.close_rounded),
            onPressed: () => Navigator.of(context).pop(),
          ),
        ],
      ),
    );
  }

  Widget _buildTabs(BuildContext context, AppStrings s, bool isDark, Color hairline) {
    final tabs = <(String, String)>[
      ('tasks', s.t('작업·예약', 'Tasks & Schedules')),
      ('approvals', s.t('승인', 'Approvals')),
      ('ledger', s.t('원장', 'Ledger')),
    ];
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    return Container(
      decoration: BoxDecoration(
        border: Border.symmetric(
          horizontal: BorderSide(color: hairline, width: 0.9),
        ),
      ),
      padding: const EdgeInsets.fromLTRB(10, 4, 10, 4),
      child: Row(
        children: [
          for (var i = 0; i < tabs.length; i++)
            Expanded(
              child: Semantics(
                button: true,
                selected: _tabIndex == i,
                label: tabs[i].$2,
                child: InkWell(
                  key: ValueKey('chat-inspector-tab-${tabs[i].$1}'),
                  onTap: () => setState(() => _tabIndex = i),
                  child: Container(
                    constraints: const BoxConstraints(minHeight: 48),
                    alignment: Alignment.center,
                    padding: const EdgeInsets.symmetric(horizontal: 2),
                    child: Text(
                      tabs[i].$2,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: _tabIndex == i
                            ? FontWeight.w800
                            : FontWeight.w600,
                        color: _tabIndex == i
                            ? accent
                            : (isDark
                                  ? AppColors.darkSoft
                                  : AppColors.slateLightText),
                      ),
                    ),
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildErrorState(BuildContext context, AppStrings s, bool isDark) {
    final error = _error;
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(
              Icons.cloud_off_rounded,
              size: 34,
              color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
            ),
            const SizedBox(height: 10),
            Text(
              error is HubApiException ? error.message : '$error',
              textAlign: TextAlign.center,
              maxLines: 3,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w600,
                color: isDark ? AppColors.darkSoft : AppColors.slateLightText,
              ),
            ),
            const SizedBox(height: 14),
            FilledButton(
              style: FilledButton.styleFrom(
                minimumSize: const Size(48, 48),
                visualDensity: VisualDensity.standard,
              ),
              onPressed: () {
                setState(() {
                  _loading = true;
                  _error = null;
                });
                _load();
              },
              child: Text(s.t('다시 시도', 'Retry')),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildTabContent(
    BuildContext context,
    AppStrings s,
    bool isDark,
    ScrollController scrollController,
  ) {
    final data = _data!;
    switch (_tabIndex) {
      case 1:
        return ListView(
          controller: scrollController,
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
          children: _buildApprovalsTab(s, isDark, data),
        );
      case 2:
        return ListView(
          controller: scrollController,
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 24),
          children: _buildLedgerTab(s, isDark, data),
        );
      default:
        return ListView(
          controller: scrollController,
          padding: const EdgeInsets.fromLTRB(16, 10, 16, 24),
          children: _buildTasksTab(s, isDark, data),
        );
    }
  }

  // ── Tab 1: 작업·예약 (Tasks & Schedules) ──────────────────────────────

  List<Widget> _buildTasksTab(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> data,
  ) {
    final children = <Widget>[];
    final schedules = _traceMapList(data['schedules']);
    final scheduledCount =
        schedules.isNotEmpty
        ? schedules.length
        : _traceNum(data, ['scheduled_count']);

    // Collapsible scheduled-tasks section.
    children.add(
      Semantics(
        button: true,
        expanded: _schedulesExpanded,
        label: s.t('예약된 작업 $scheduledCount개', 'Scheduled Tasks ($scheduledCount)'),
        child: InkWell(
          key: const ValueKey('chat-inspector-schedules-toggle'),
          onTap: () => setState(() => _schedulesExpanded = !_schedulesExpanded),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 2),
            child: Row(
              children: [
                Icon(
                  Icons.event_note_rounded,
                  size: 17,
                  color: isDark ? AppColors.teal : AppColors.chatUnreadLight,
                ),
                const SizedBox(width: 7),
                Expanded(
                  child: Text(
                    s.t(
                      '예약된 작업 $scheduledCount개',
                      'Scheduled Tasks ($scheduledCount)',
                    ),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 13.5,
                      fontWeight: FontWeight.w800,
                      letterSpacing: -0.15,
                    ),
                  ),
                ),
                Icon(
                  _schedulesExpanded
                      ? Icons.expand_less_rounded
                      : Icons.expand_more_rounded,
                  size: 20,
                  color: isDark ? AppColors.darkSoft : AppColors.slateLightText,
                ),
              ],
            ),
          ),
        ),
      ),
    );
    if (_schedulesExpanded) {
      if (schedules.isEmpty) {
        children.add(
          Padding(
            padding: const EdgeInsets.only(left: 26, bottom: 4),
            child: Text(
              s.t('예약된 작업이 없습니다.', 'No scheduled tasks.'),
              style: TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w600,
                color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
              ),
            ),
          ),
        );
      } else {
        children.add(
          Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              for (final schedule in schedules)
                _buildScheduleRow(s, isDark, schedule),
            ],
          ),
        );
      }
    }

    // Grouped work items: 오늘 / 어제 / 이전.
    final groups = data['work_groups'];
    final workGroups = groups is Map ? Map<String, dynamic>.from(groups) : const <String, dynamic>{};
    final today = _traceMapList(workGroups['today']);
    final yesterday = _traceMapList(workGroups['yesterday']);
    final earlier = _traceMapList(workGroups['earlier']);

    children.add(const SizedBox(height: 6));
    children.add(_buildWorkGroupHeader(
      keyId: 'chat-inspector-group-today',
      label: s.t('오늘', 'Today'),
      count: today.length,
      isDark: isDark,
    ));
    if (today.isEmpty) {
      children.add(_buildEmptyWorkNote(s, isDark));
    } else {
      children.add(_buildWorkRows(s, isDark, today));
    }

    if (yesterday.isNotEmpty) {
      children.add(const SizedBox(height: 8));
      children.add(_buildWorkGroupHeader(
        keyId: 'chat-inspector-group-yesterday',
        label: s.t('어제', 'Yesterday'),
        count: yesterday.length,
        isDark: isDark,
      ));
      children.add(_buildWorkRows(s, isDark, yesterday));
    }

    if (earlier.isNotEmpty) {
      children.add(const SizedBox(height: 8));
      children.add(_buildWorkGroupHeader(
        keyId: 'chat-inspector-group-earlier',
        label: s.t('이전', 'Earlier'),
        count: earlier.length,
        isDark: isDark,
      ));
      children.add(_buildWorkRows(s, isDark, earlier));
    }
    return children;
  }

  Widget _buildWorkGroupHeader({
    required String keyId,
    required String label,
    required int count,
    required bool isDark,
  }) {
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;
    return Padding(
      key: ValueKey(keyId),
      padding: const EdgeInsets.symmetric(vertical: 6, horizontal: 2),
      child: Row(
        children: [
          Text(
            label,
            style: const TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w800,
              letterSpacing: -0.1,
            ),
          ),
          const SizedBox(width: 6),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 1),
            decoration: BoxDecoration(
              color: accent.withValues(alpha: 0.14),
              borderRadius: BorderRadius.circular(999),
            ),
            child: Text(
              '$count',
              style: TextStyle(
                fontSize: 10.5,
                fontWeight: FontWeight.w800,
                fontFeatures: const [FontFeature.tabularFigures()],
                color: isDark ? AppColors.teal : AppColors.chatUnreadLight,
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildEmptyWorkNote(AppStrings s, bool isDark) {
    return Padding(
      padding: const EdgeInsets.only(left: 26, bottom: 4),
      child: Text(
        s.t('기록된 작업이 없습니다.', 'No work recorded.'),
        style: TextStyle(
          fontSize: 11.5,
          fontWeight: FontWeight.w600,
          color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
        ),
      ),
    );
  }

  Widget _buildWorkRows(
    AppStrings s,
    bool isDark,
    List<Map<String, dynamic>> items,
  ) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        for (final item in items) _buildWorkRow(s, isDark, item),
      ],
    );
  }

  Widget _buildWorkRow(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> item,
  ) {
    final cardColor = isDark ? AppColors.darkCard : Colors.white;
    final hairline = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final title = (item['title'] ?? '').toString();
    final status = (item['status'] ?? 'pending').toString();
    final summary = (item['summary'] ?? item['detail'] ?? '')
        .toString()
        .trim();
    final steps = _traceMapList(item['steps']);
    final updatedAt = (item['updated_at'] ?? item['scheduled_at'] ?? '')
        .toString();
    final clock = _inspectorClockLabel(updatedAt);
    final statusColor = _workStatusColor(status, isDark);
    final hasTrace = item['trace'] != null;

    return InkWell(
      key: ValueKey('chat-inspector-work-${item['id']}'),
      onTap: () => widget.onOpenWorkItem(item),
      child: Container(
        width: double.infinity,
        margin: const EdgeInsets.only(bottom: 8),
        padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
        decoration: BoxDecoration(
          color: cardColor,
          borderRadius: BorderRadius.circular(AppRadius.md),
          border: Border.all(color: hairline, width: 0.9),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                Expanded(
                  child: Text(
                    title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w700,
                      letterSpacing: -0.15,
                    ),
                  ),
                ),
                const SizedBox(width: 6),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 2,
                  ),
                  decoration: BoxDecoration(
                    color: statusColor.withValues(alpha: 0.14),
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Text(
                    _workStatusLabel(status, s),
                    style: TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w800,
                      color: statusColor,
                    ),
                  ),
                ),
              ],
            ),
            if (summary.isNotEmpty) ...[
              const SizedBox(height: 3),
              Text(
                summary,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w500,
                  height: 1.35,
                  color: isDark ? AppColors.darkSoft : AppColors.slateLightText,
                ),
              ),
            ],
            const SizedBox(height: 4),
            Row(
              children: [
                Icon(
                  Icons.history_rounded,
                  size: 12,
                  color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                ),
                const SizedBox(width: 4),
                Flexible(
                  child: Text(
                    clock.isNotEmpty
                        ? s.t(
                            '${steps.length}단계 · $clock',
                            '${steps.length} steps · $clock',
                          )
                        : s.t('${steps.length}단계', '${steps.length} steps'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w600,
                      fontFeatures: const [FontFeature.tabularFigures()],
                      color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                    ),
                  ),
                ),
                if (hasTrace) ...[
                  const SizedBox(width: 6),
                  Icon(
                    Icons.timeline_rounded,
                    size: 12,
                    color: isDark ? AppColors.teal : AppColors.lightTeal,
                  ),
                ],
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildScheduleRow(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> schedule,
  ) {
    final cardColor = isDark ? AppColors.darkCard : Colors.white;
    final hairline = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final title = (schedule['title'] ?? '').toString();
    final status = (schedule['status'] ?? 'pending').toString();
    final scheduledAt = (schedule['scheduled_at'] ?? '').toString();
    final clock = _inspectorClockLabel(scheduledAt);
    final statusColor = _workStatusColor(status, isDark);

    return InkWell(
      key: ValueKey('chat-inspector-schedule-${schedule['id']}'),
      onTap: () =>
          widget.onOpenWorkItem(_scheduleAsWorkItem(schedule, s)),
      child: Container(
        width: double.infinity,
        margin: const EdgeInsets.only(bottom: 6),
        padding: const EdgeInsets.fromLTRB(11, 8, 11, 8),
        decoration: BoxDecoration(
          color: cardColor,
          borderRadius: BorderRadius.circular(AppRadius.md),
          border: Border.all(color: hairline, width: 0.9),
        ),
        child: Row(
          children: [
            Container(
              width: 8,
              height: 8,
              decoration: BoxDecoration(
                color: statusColor,
                shape: BoxShape.circle,
              ),
            ),
            const SizedBox(width: 9),
            Expanded(
              child: Text(
                title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w600,
                  letterSpacing: -0.1,
                ),
              ),
            ),
            if (clock.isNotEmpty) ...[
              const SizedBox(width: 6),
              Text(
                clock,
                style: TextStyle(
                  fontSize: 10.5,
                  fontWeight: FontWeight.w600,
                  fontFeatures: const [FontFeature.tabularFigures()],
                  color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                ),
              ),
            ],
            const SizedBox(width: 2),
            Icon(
              Icons.chevron_right_rounded,
              size: 16,
              color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
            ),
          ],
        ),
      ),
    );
  }

  // ── Tab 2: 승인 (Approvals) ───────────────────────────────────────────

  List<Widget> _buildApprovalsTab(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> data,
  ) {
    final approvals = _traceMapList(data['approvals']);
    if (approvals.isEmpty) {
      return [
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 36),
          child: Column(
            children: [
              Icon(
                Icons.verified_user_outlined,
                size: 34,
                color: isDark ? AppColors.emerald : AppColors.emeraldLightText,
              ),
              const SizedBox(height: 10),
              Text(
                s.t('승인 요청이 없습니다.', 'No approval requests.'),
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w600,
                  color: isDark ? AppColors.darkSoft : AppColors.slateLightText,
                ),
              ),
            ],
          ),
        ),
      ];
    }
    return [
      for (final approval in approvals)
        _buildApprovalRow(s, isDark, approval),
    ];
  }

  /// Approval card tolerant of the live hub shape (`title`, `summary`,
  /// `decision_note`, `requester_alias`, `created_at`, `decided_at`) and the
  /// cached/demo shape. Tapping opens the full untruncated detail sheet.
  Widget _buildApprovalRow(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> approval,
  ) {
    final cardColor = isDark ? AppColors.darkCard : Colors.white;
    final hairline = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final title = _inspectorText(approval, const ['title']);
    final displayTitle = title.isNotEmpty
        ? title
        : s.t('제목 없음', 'Untitled');
    final status = _inspectorText(approval, const ['status'])
        .toLowerCase();
    final normalizedStatus = status.isEmpty ? 'pending' : status;
    final summary = _inspectorText(
      approval,
      const ['summary', 'body', 'description', 'prompt'],
    );
    final requester = _inspectorText(
      approval,
      const ['requester_alias', 'requester_id', 'updated_by'],
    );
    final clock = _inspectorClockLabel(
      _inspectorText(approval, const ['created_at', 'updated_at']),
    );
    final statusColor = _inspectorApprovalStatusColor(normalizedStatus, isDark);

    return InkWell(
      key: ValueKey('chat-inspector-approval-${approval['id']}'),
      onTap: () => _openApprovalDetail(s, isDark, approval),
      child: Container(
        width: double.infinity,
        margin: const EdgeInsets.only(bottom: 10),
        constraints: const BoxConstraints(minHeight: 48),
        padding: const EdgeInsets.all(12),
        decoration: BoxDecoration(
          color: cardColor,
          borderRadius: BorderRadius.circular(AppRadius.md),
          border: Border.all(color: hairline, width: 0.9),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                Expanded(
                  child: Text(
                    displayTitle,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w700,
                      letterSpacing: -0.15,
                    ),
                  ),
                ),
                const SizedBox(width: 6),
                Container(
                  key: ValueKey(
                    'chat-inspector-approval-status-${approval['id']}',
                  ),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 2,
                  ),
                  decoration: BoxDecoration(
                    color: statusColor.withValues(alpha: 0.14),
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Text(
                    _inspectorApprovalStatusLabel(normalizedStatus, s),
                    style: TextStyle(
                      fontSize: 10.5,
                      fontWeight: FontWeight.w800,
                      color: statusColor,
                    ),
                  ),
                ),
                const SizedBox(width: 2),
                Icon(
                  Icons.chevron_right_rounded,
                  size: 16,
                  color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                ),
              ],
            ),
            if (summary.isNotEmpty) ...[
              const SizedBox(height: 3),
              Text(
                summary,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w500,
                  height: 1.35,
                  color: isDark ? AppColors.darkSoft : AppColors.slateLightText,
                ),
              ),
            ],
            if (requester.isNotEmpty || clock.isNotEmpty) ...[
              const SizedBox(height: 4),
              Row(
                children: [
                  Icon(
                    Icons.smart_toy_rounded,
                    size: 12,
                    color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                  ),
                  const SizedBox(width: 4),
                  Flexible(
                    child: Text(
                      requester,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 10.5,
                        fontWeight: FontWeight.w600,
                        color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                      ),
                    ),
                  ),
                  if (clock.isNotEmpty) ...[
                    const SizedBox(width: 6),
                    Icon(
                      Icons.history_rounded,
                      size: 12,
                      color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                    ),
                    const SizedBox(width: 3),
                    Text(
                      s.t('요청: $clock', 'Asked: $clock'),
                      style: TextStyle(
                        fontSize: 10.5,
                        fontWeight: FontWeight.w600,
                        fontFeatures: const [FontFeature.tabularFigures()],
                        color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                      ),
                    ),
                  ],
                ],
              ),
            ],
          ],
        ),
      ),
    );
  }

  /// Opens the full-record detail sheet for an approval card.
  Future<void> _openApprovalDetail(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> approval,
  ) {
    final title = _inspectorText(approval, const ['title']);
    final displayTitle = title.isNotEmpty
        ? title
        : s.t('제목 없음', 'Untitled');
    final status = _inspectorText(approval, const ['status']).toLowerCase();
    final normalizedStatus = status.isEmpty ? 'pending' : status;
    final requesterAlias = _inspectorText(
      approval,
      const ['requester_alias', 'updated_by'],
    );
    final requesterId = _inspectorText(approval, const ['requester_id']);
    final requester = requesterAlias.isNotEmpty && requesterId.isNotEmpty
        ? '$requesterAlias ($requesterId)'
        : (requesterAlias.isNotEmpty ? requesterAlias : requesterId);
    final targetHuman = _inspectorText(approval, const ['target_human_id']);
    final summary = _inspectorText(
      approval,
      const ['summary', 'body', 'description', 'prompt'],
    );
    final decisionNote = _inspectorText(approval, const ['decision_note']);
    final createdAt = _inspectorText(approval, const ['created_at']);
    final decidedAt = _inspectorText(approval, const ['decided_at']);

    final fields = <_InspectorDetailField>[
      if (requester.isNotEmpty)
        _InspectorDetailField(s.t('요청자', 'Requester'), requester),
      if (targetHuman.isNotEmpty)
        _InspectorDetailField(s.t('요청 대상', 'Target'), targetHuman),
      if (summary.isNotEmpty)
        _InspectorDetailField(s.t('내용', 'Details'), summary),
      if (decisionNote.isNotEmpty)
        _InspectorDetailField(s.t('결정 메모', 'Decision note'), decisionNote),
      if (createdAt.isNotEmpty)
        _InspectorDetailField(s.t('요청 시각', 'Requested at'), createdAt),
      if (decidedAt.isNotEmpty)
        _InspectorDetailField(s.t('처리 시각', 'Decided at'), decidedAt),
    ];

    return showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: Colors.transparent,
      builder: (_) => _RecordDetailSheet(
        title: displayTitle,
        strings: s,
        pills: <_InspectorDetailPill>[
          _InspectorDetailPill(
            _inspectorApprovalStatusLabel(normalizedStatus, s),
            _inspectorApprovalStatusColor(normalizedStatus, isDark),
          ),
        ],
        fields: fields,
      ),
    );
  }

  // ── Tab 3: 원장 (Ledger / shared states) ──────────────────────────────

  List<Widget> _buildLedgerTab(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> data,
  ) {
    final states = _traceMapList(data['shared_states']);
    if (states.isEmpty) {
      return [
        Padding(
          padding: const EdgeInsets.symmetric(vertical: 36),
          child: Column(
            children: [
              Icon(
                Icons.storage_rounded,
                size: 34,
                color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
              ),
              const SizedBox(height: 10),
              Text(
                s.t('공유 상태가 없습니다.', 'No shared states.'),
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w600,
                  color: isDark ? AppColors.darkSoft : AppColors.slateLightText,
                ),
              ),
            ],
          ),
        ),
      ];
    }
    return [
      for (var i = 0; i < states.length; i++)
        _buildLedgerRow(s, isDark, states[i], i),
    ];
  }

  /// Ledger card tolerant of BOTH schemas:
  /// - live hub: `topic_key`, `topic`, `status`, `summary`, `next_action`,
  ///   `needs_ceo_decision`, `bot_alias`, `schedule_id`, `task_id`,
  ///   `created_at`, `updated_at`
  /// - legacy/demo: `key`, `value`, `room_id`, `updated_by`, `updated_at`
  /// Tapping opens the full untruncated detail sheet.
  Widget _buildLedgerRow(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> state,
    int index,
  ) {
    final cardColor = isDark ? AppColors.darkCard : Colors.white;
    final hairline = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final topic = _inspectorText(state, const ['topic']);
    final topicKey = _inspectorText(
      state,
      const ['topic_key', 'key', 'id'],
    );
    final title = topic.isNotEmpty
        ? topic
        : topicKey.isNotEmpty
        ? topicKey
        : s.t('제목 없음', 'Untitled');
    // topic_key becomes a subtle monospace-style chip only when a human
    // topic title is also present (otherwise it is already the title).
    final showKeyChip = topic.isNotEmpty &&
        topicKey.isNotEmpty &&
        topicKey != topic;
    final status = _inspectorText(state, const ['status']);
    final needsCeo = _flagTruthy(state['needs_ceo_decision']);
    final summary = _inspectorText(state, const ['summary', 'value']);
    final nextAction = _inspectorText(state, const ['next_action']);
    final clock = _inspectorClockLabel(
      _inspectorText(state, const ['updated_at', 'created_at']),
    );
    final statusColor = _workStatusColor(status, isDark);
    final accent = isDark ? AppColors.teal : AppColors.chatUnreadLight;

    return InkWell(
      key: ValueKey('chat-inspector-state-$index'),
      onTap: () => _openLedgerDetail(s, isDark, state),
      child: Container(
        width: double.infinity,
        margin: const EdgeInsets.only(bottom: 8),
        constraints: const BoxConstraints(minHeight: 48),
        padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
        decoration: BoxDecoration(
          color: cardColor,
          borderRadius: BorderRadius.circular(AppRadius.md),
          border: Border.all(color: hairline, width: 0.9),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                Expanded(
                  child: Text(
                    title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.w700,
                      letterSpacing: -0.15,
                    ),
                  ),
                ),
                const SizedBox(width: 6),
                if (status.isNotEmpty) ...[
                  Container(
                    key: ValueKey('chat-inspector-state-status-$index'),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 2,
                    ),
                    decoration: BoxDecoration(
                      color: statusColor.withValues(alpha: 0.14),
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text(
                      _workStatusLabel(status, s),
                      style: TextStyle(
                        fontSize: 10.5,
                        fontWeight: FontWeight.w800,
                        color: statusColor,
                      ),
                    ),
                  ),
                  const SizedBox(width: 4),
                ],
                if (needsCeo)
                  Container(
                    key: ValueKey('chat-inspector-state-ceo-$index'),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 8,
                      vertical: 2,
                    ),
                    decoration: BoxDecoration(
                      color: (isDark
                              ? AppColors.amber
                              : AppColors.amberLightText)
                          .withValues(alpha: 0.14),
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text(
                      s.t('확인 필요', 'Needs CEO'),
                      style: TextStyle(
                        fontSize: 10.5,
                        fontWeight: FontWeight.w800,
                        color: isDark
                            ? AppColors.amber
                            : AppColors.amberLightText,
                      ),
                    ),
                  ),
                const SizedBox(width: 2),
                Icon(
                  Icons.chevron_right_rounded,
                  size: 16,
                  color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                ),
              ],
            ),
            if (showKeyChip) ...[
              const SizedBox(height: 3),
              Text(
                topicKey,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 10.5,
                  fontWeight: FontWeight.w700,
                  letterSpacing: 0.2,
                  color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                ),
              ),
            ],
            if (summary.isNotEmpty) ...[
              const SizedBox(height: 3),
              Text(
                summary,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 11.5,
                  fontWeight: FontWeight.w500,
                  height: 1.35,
                  color: isDark ? AppColors.darkSoft : AppColors.slateLightText,
                ),
              ),
            ],
            if (nextAction.isNotEmpty) ...[
              const SizedBox(height: 3),
              Text(
                s.t('다음: $nextAction', 'Next: $nextAction'),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 11,
                  fontWeight: FontWeight.w600,
                  color: accent,
                ),
              ),
            ],
            if (clock.isNotEmpty) ...[
              const SizedBox(height: 3),
              Text(
                s.t('갱신: $clock', 'Updated $clock'),
                style: TextStyle(
                  fontSize: 10.5,
                  fontWeight: FontWeight.w600,
                  fontFeatures: const [FontFeature.tabularFigures()],
                  color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  /// Opens the full-record detail sheet for a ledger card.
  Future<void> _openLedgerDetail(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> state,
  ) {
    final topic = _inspectorText(state, const ['topic']);
    final topicKey = _inspectorText(
      state,
      const ['topic_key', 'key', 'id'],
    );
    final title = topic.isNotEmpty
        ? topic
        : topicKey.isNotEmpty
        ? topicKey
        : s.t('제목 없음', 'Untitled');
    final status = _inspectorText(state, const ['status']);
    final needsCeo = _flagTruthy(state['needs_ceo_decision']);
    final summary = _inspectorText(state, const ['summary', 'value']);
    final nextAction = _inspectorText(state, const ['next_action']);
    final botAlias = _inspectorText(state, const ['bot_alias']);
    final updatedBy = _inspectorText(state, const ['updated_by']);
    final scheduleId = _inspectorText(state, const ['schedule_id']);
    final taskId = _inspectorText(state, const ['task_id']);
    final createdAt = _inspectorText(state, const ['created_at']);
    final updatedAt = _inspectorText(state, const ['updated_at']);

    final fields = <_InspectorDetailField>[
      // topic_key already renders as the header subtitle (and joins the copy
      // digest), so it is not duplicated as a field row.
      if (summary.isNotEmpty)
        _InspectorDetailField(s.t('요약', 'Summary'), summary),
      if (nextAction.isNotEmpty)
        _InspectorDetailField(s.t('다음 조치', 'Next action'), nextAction),
      if (botAlias.isNotEmpty)
        _InspectorDetailField(s.t('담당 봇', 'Bot'), botAlias),
      if (updatedBy.isNotEmpty)
        _InspectorDetailField(s.t('마지막 갱신자', 'Updated by'), updatedBy),
      if (scheduleId.isNotEmpty)
        _InspectorDetailField(s.t('연결 예약', 'Linked schedule'), scheduleId),
      if (taskId.isNotEmpty)
        _InspectorDetailField(s.t('연결 업무', 'Linked task'), taskId),
      if (createdAt.isNotEmpty)
        _InspectorDetailField(s.t('생성 시각', 'Created at'), createdAt),
      if (updatedAt.isNotEmpty)
        _InspectorDetailField(s.t('갱신 시각', 'Updated at'), updatedAt),
    ];

    return showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: Colors.transparent,
      builder: (_) => _RecordDetailSheet(
        title: title,
        subtitle: topicKey.isNotEmpty && topicKey != title ? topicKey : null,
        strings: s,
        pills: <_InspectorDetailPill>[
          if (status.isNotEmpty)
            _InspectorDetailPill(
              _workStatusLabel(status, s),
              _workStatusColor(status, isDark),
            ),
          if (needsCeo)
            _InspectorDetailPill(
              s.t('확인 필요', 'Needs CEO decision'),
              isDark ? AppColors.amber : AppColors.amberLightText,
            ),
        ],
        fields: fields,
      ),
    );
  }
}

/// Per-work step viewer: status pill, vertical step checklist, selected step
/// detail, and the `트레이스 보기` entry when the work item carries a trace.
class _WorkStepSheet extends StatefulWidget {
  const _WorkStepSheet({
    required this.workItem,
    required this.strings,
    required this.onOpenTrace,
  });

  final Map<String, dynamic> workItem;
  final AppStrings strings;
  final Future<void> Function(Map<String, dynamic> trace) onOpenTrace;

  @override
  State<_WorkStepSheet> createState() => _WorkStepSheetState();
}

class _WorkStepSheetState extends State<_WorkStepSheet> {
  int? _selectedStep;

  @override
  Widget build(BuildContext context) {
    final s = widget.strings;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final item = widget.workItem;
    final title = (item['title'] ?? '').toString();
    final status = (item['status'] ?? 'pending').toString();
    final summary = (item['summary'] ?? item['detail'] ?? '')
        .toString()
        .trim();
    final steps = _traceMapList(item['steps']);
    final trace = item['trace'] is Map
        ? Map<String, dynamic>.from(item['trace'] as Map)
        : null;
    final statusColor = _workStatusColor(status, isDark);
    final surface = isDark ? AppColors.darkPanel : AppColors.lightCard;
    final cardColor = isDark ? AppColors.darkCard : Colors.white;
    final hairline = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final isSchedule = (item['kind'] ?? 'task') == 'schedule';
    final scheduledClock = _inspectorClockLabel(
      (item['scheduled_at'] ?? '').toString(),
    );

    return SafeArea(
      top: false,
      child: Container(
        key: const ValueKey('chat-work-step-sheet'),
        constraints: BoxConstraints(
          maxHeight: MediaQuery.of(context).size.height * 0.78,
        ),
        clipBehavior: Clip.antiAlias,
        decoration: BoxDecoration(
          color: surface,
          borderRadius: const BorderRadius.vertical(
            top: Radius.circular(AppRadius.sheet),
          ),
          border: Border(top: BorderSide(color: hairline, width: 0.9)),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(height: 8),
            Container(
              width: 38,
              height: 4,
              decoration: BoxDecoration(
                color: Theme.of(context).colorScheme.onSurface.withValues(
                  alpha: 0.2,
                ),
                borderRadius: BorderRadius.circular(999),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 10, 8, 4),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Flexible(
                              child: Text(
                                title,
                                maxLines: 2,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 16,
                                  fontWeight: FontWeight.w800,
                                  letterSpacing: -0.2,
                                ),
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 5),
                        Row(
                          children: [
                            Container(
                              key: const ValueKey('chat-work-status-pill'),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 9,
                                vertical: 2.5,
                              ),
                              decoration: BoxDecoration(
                                color: statusColor.withValues(alpha: 0.14),
                                borderRadius: BorderRadius.circular(999),
                              ),
                              child: Text(
                                _workStatusLabel(status, s),
                                style: TextStyle(
                                  fontSize: 11,
                                  fontWeight: FontWeight.w800,
                                  color: statusColor,
                                ),
                              ),
                            ),
                            if (isSchedule && scheduledClock.isNotEmpty) ...[
                              const SizedBox(width: 7),
                              Icon(
                                Icons.event_rounded,
                                size: 13,
                                color: isDark
                                    ? AppColors.darkMuted
                                    : AppColors.lightMuted,
                              ),
                              const SizedBox(width: 3),
                              Text(
                                scheduledClock,
                                style: TextStyle(
                                  fontSize: 11,
                                  fontWeight: FontWeight.w600,
                                  fontFeatures: const [
                                    FontFeature.tabularFigures(),
                                  ],
                                  color: isDark
                                      ? AppColors.darkSoft
                                      : AppColors.slateLightText,
                                ),
                              ),
                            ],
                          ],
                        ),
                      ],
                    ),
                  ),
                  IconButton(
                    key: const ValueKey('chat-work-close-btn'),
                    style: IconButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                    ),
                    tooltip: s.t('닫기', 'Close'),
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                ],
              ),
            ),
            Flexible(
              child: ListView(
                shrinkWrap: true,
                padding: const EdgeInsets.fromLTRB(16, 8, 16, 24),
                children: [
                  if (summary.isNotEmpty) ...[
                    Text(
                      summary,
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w500,
                        height: 1.45,
                        color: isDark
                            ? AppColors.darkSoft
                            : AppColors.slateLightText,
                      ),
                    ),
                    const SizedBox(height: 10),
                  ],
                  _buildStepChecklist(s, isDark, steps, hairline),
                  if (_selectedStep != null &&
                      _selectedStep! < steps.length) ...[
                    const SizedBox(height: 10),
                    _buildStepDetail(
                      s,
                      isDark,
                      steps[_selectedStep!],
                      _selectedStep!,
                      cardColor,
                      hairline,
                    ),
                  ],
                  if (trace != null) ...[
                    const SizedBox(height: 12),
                    SizedBox(
                      width: double.infinity,
                      child: FilledButton.tonal(
                        key: const ValueKey('chat-work-trace-btn'),
                        style: FilledButton.styleFrom(
                          minimumSize: const Size(48, 48),
                          visualDensity: VisualDensity.standard,
                        ),
                        onPressed: () => widget.onOpenTrace(trace),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            const Icon(Icons.timeline_rounded, size: 17),
                            const SizedBox(width: 7),
                            Text(s.t('트레이스 보기', 'View trace')),
                          ],
                        ),
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  /// Vertical step checklist with a left connector rail. Tapping a step
  /// toggles the selected-step detail card below.
  Widget _buildStepChecklist(
    AppStrings s,
    bool isDark,
    List<Map<String, dynamic>> steps,
    Color hairline,
  ) {
    if (steps.isEmpty) {
      return Padding(
        padding: const EdgeInsets.symmetric(vertical: 14),
        child: Text(
          s.t('기록된 단계가 없습니다.', 'No steps recorded.'),
          style: TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w600,
            color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
          ),
        ),
      );
    }
    final railColor = hairline.withValues(alpha: 0.9);
    return Stack(
      children: [
        Positioned(
          left: 12,
          top: 16,
          bottom: 16,
          child: Container(width: 1.4, color: railColor),
        ),
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            for (var i = 0; i < steps.length; i++)
              _buildStepRow(s, isDark, steps[i], i),
          ],
        ),
      ],
    );
  }

  Widget _buildStepRow(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> step,
    int index,
  ) {
    final status = (step['status'] ?? 'pending').toString();
    final name = (step['name'] ?? step['title'] ?? '').toString();
    final at = _inspectorClockLabel((step['at'] ?? '').toString());
    final selected = _selectedStep == index;
    final statusColor = _stepStatusColor(status, isDark);

    return InkWell(
      key: ValueKey('chat-work-step-$index'),
      onTap: () => setState(
        () => _selectedStep = selected ? null : index,
      ),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 2),
        child: Row(
          children: [
            SizedBox(
              width: 24,
              height: 24,
              child: Icon(_stepStatusIcon(status), size: 21, color: statusColor),
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                name,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: selected ? FontWeight.w800 : FontWeight.w600,
                  letterSpacing: -0.1,
                  color: selected
                      ? (isDark ? AppColors.darkText : AppColors.lightText)
                      : (isDark ? AppColors.darkSoft : AppColors.slateLightText),
                ),
              ),
            ),
            if (at.isNotEmpty) ...[
              const SizedBox(width: 6),
              Text(
                at,
                style: TextStyle(
                  fontSize: 10.5,
                  fontWeight: FontWeight.w600,
                  fontFeatures: const [FontFeature.tabularFigures()],
                  color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildStepDetail(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> step,
    int index,
    Color cardColor,
    Color hairline,
  ) {
    final status = (step['status'] ?? 'pending').toString();
    final name = (step['name'] ?? step['title'] ?? '').toString();
    final detail = (step['detail'] ?? step['summary'] ?? '')
        .toString()
        .trim();
    final at = (step['at'] ?? '').toString();
    final statusColor = _stepStatusColor(status, isDark);

    return Container(
      key: ValueKey('chat-work-step-detail-$index'),
      width: double.infinity,
      padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
      decoration: BoxDecoration(
        color: cardColor,
        borderRadius: BorderRadius.circular(AppRadius.md),
        border: Border.all(color: hairline, width: 0.9),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(_stepStatusIcon(status), size: 15, color: statusColor),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  name,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w800,
                    letterSpacing: -0.1,
                  ),
                ),
              ),
            ],
          ),
          if (detail.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              detail,
              style: TextStyle(
                fontSize: 11.5,
                fontWeight: FontWeight.w500,
                height: 1.4,
                color: isDark ? AppColors.darkSoft : AppColors.slateLightText,
              ),
            ),
          ],
          if (at.isNotEmpty) ...[
            const SizedBox(height: 4),
            Text(
              at,
              style: TextStyle(
                fontSize: 10.5,
                fontWeight: FontWeight.w600,
                color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

/// One label/value row inside the record detail sheet. Values render as
/// fully wrapped `SelectableText` (never truncated).
class _InspectorDetailField {
  const _InspectorDetailField(this.label, this.value);

  final String label;
  final String value;
}

/// Small status pill spec (resolved label + color) for detail sheet headers.
class _InspectorDetailPill {
  const _InspectorDetailPill(this.label, this.color);

  final String label;
  final Color color;
}

/// Full-record detail sheet opened from 승인/원장 card taps: untruncated
/// title, status pills, and every non-empty field as a SelectableText block
/// plus a 전체 복사 copy button (mirrors the 작업·예약 detail sheet pattern).
class _RecordDetailSheet extends StatefulWidget {
  const _RecordDetailSheet({
    required this.title,
    required this.strings,
    required this.pills,
    required this.fields,
    this.subtitle,
  });

  final String title;
  final String? subtitle;
  final AppStrings strings;
  final List<_InspectorDetailPill> pills;
  final List<_InspectorDetailField> fields;

  @override
  State<_RecordDetailSheet> createState() => _RecordDetailSheetState();
}

class _RecordDetailSheetState extends State<_RecordDetailSheet> {
  bool _copied = false;
  Timer? _copiedTimer;

  @override
  void dispose() {
    _copiedTimer?.cancel();
    super.dispose();
  }

  String get _copyText {
    final lines = <String>[
      widget.title,
      if (widget.subtitle != null && widget.subtitle!.isNotEmpty)
        widget.subtitle!,
      for (final field in widget.fields) '${field.label}: ${field.value}',
    ];
    return lines.join('\n');
  }

  Future<void> _copyAll() async {
    await Clipboard.setData(ClipboardData(text: _copyText));
    if (!mounted) return;
    _copiedTimer?.cancel();
    setState(() => _copied = true);
    _copiedTimer = Timer(const Duration(milliseconds: 1600), () {
      if (mounted) setState(() => _copied = false);
    });
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.strings;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final surface = isDark ? AppColors.darkPanel : AppColors.lightCard;
    final cardColor = isDark ? AppColors.darkCard : Colors.white;
    final hairline = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final subtitle = (widget.subtitle ?? '').trim();

    return SafeArea(
      top: false,
      child: Container(
        key: const ValueKey('chat-record-detail-sheet'),
        constraints: BoxConstraints(
          maxHeight: MediaQuery.of(context).size.height * 0.78,
        ),
        clipBehavior: Clip.antiAlias,
        decoration: BoxDecoration(
          color: surface,
          borderRadius: const BorderRadius.vertical(
            top: Radius.circular(AppRadius.sheet),
          ),
          border: Border(top: BorderSide(color: hairline, width: 0.9)),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(height: 8),
            Container(
              width: 38,
              height: 4,
              decoration: BoxDecoration(
                color: Theme.of(context).colorScheme.onSurface.withValues(
                  alpha: 0.2,
                ),
                borderRadius: BorderRadius.circular(999),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 10, 8, 4),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          widget.title,
                          key: const ValueKey('chat-record-detail-title'),
                          style: const TextStyle(
                            fontSize: 16,
                            fontWeight: FontWeight.w800,
                            letterSpacing: -0.2,
                            height: 1.3,
                          ),
                        ),
                        if (subtitle.isNotEmpty) ...[
                          const SizedBox(height: 3),
                          Text(
                            subtitle,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 11,
                              fontWeight: FontWeight.w700,
                              letterSpacing: 0.2,
                              color: isDark
                                  ? AppColors.darkMuted
                                  : AppColors.lightMuted,
                            ),
                          ),
                        ],
                        if (widget.pills.isNotEmpty) ...[
                          const SizedBox(height: 6),
                          Wrap(
                            spacing: 6,
                            runSpacing: 4,
                            children: [
                              for (var i = 0; i < widget.pills.length; i++)
                                Container(
                                  key: ValueKey('chat-record-detail-pill-$i'),
                                  padding: const EdgeInsets.symmetric(
                                    horizontal: 9,
                                    vertical: 2.5,
                                  ),
                                  decoration: BoxDecoration(
                                    color: widget.pills[i].color.withValues(
                                      alpha: 0.14,
                                    ),
                                    borderRadius: BorderRadius.circular(999),
                                  ),
                                  child: Text(
                                    widget.pills[i].label,
                                    style: TextStyle(
                                      fontSize: 11,
                                      fontWeight: FontWeight.w800,
                                      color: widget.pills[i].color,
                                    ),
                                  ),
                                ),
                            ],
                          ),
                        ],
                      ],
                    ),
                  ),
                  IconButton(
                    key: const ValueKey('chat-record-detail-close-btn'),
                    style: IconButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                    ),
                    tooltip: s.t('닫기', 'Close'),
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                ],
              ),
            ),
            Flexible(
              child: ListView(
                shrinkWrap: true,
                padding: const EdgeInsets.fromLTRB(16, 8, 16, 8),
                children: [
                  if (widget.fields.isEmpty)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 14),
                      child: Text(
                        s.t(
                          '추가 기록된 정보가 없습니다.',
                          'No extra details recorded.',
                        ),
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                          color: isDark
                              ? AppColors.darkMuted
                              : AppColors.lightMuted,
                        ),
                      ),
                    )
                  else
                    for (var i = 0; i < widget.fields.length; i++)
                      _buildField(
                        s,
                        isDark,
                        widget.fields[i],
                        i,
                        cardColor,
                        hairline,
                      ),
                ],
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 6, 16, 12),
              child: SizedBox(
                width: double.infinity,
                child: FilledButton.tonal(
                  key: const ValueKey('chat-record-detail-copy-btn'),
                  style: FilledButton.styleFrom(
                    minimumSize: const Size(48, 48),
                    visualDensity: VisualDensity.standard,
                  ),
                  onPressed: _copyAll,
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(
                        _copied
                            ? Icons.check_rounded
                            : Icons.content_copy_rounded,
                        size: 17,
                      ),
                      const SizedBox(width: 7),
                      Text(
                        _copied
                            ? s.t('복사됨', 'Copied')
                            : s.t('전체 복사', 'Copy all'),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildField(
    AppStrings s,
    bool isDark,
    _InspectorDetailField field,
    int index,
    Color cardColor,
    Color hairline,
  ) {
    return Container(
      key: ValueKey('chat-record-detail-field-$index'),
      width: double.infinity,
      margin: const EdgeInsets.only(bottom: 8),
      padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
      decoration: BoxDecoration(
        color: cardColor,
        borderRadius: BorderRadius.circular(AppRadius.md),
        border: Border.all(color: hairline, width: 0.9),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            field.label,
            style: TextStyle(
              fontSize: 10.5,
              fontWeight: FontWeight.w700,
              letterSpacing: 0.1,
              color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
            ),
          ),
          const SizedBox(height: 4),
          SelectableText(
            field.value,
            style: TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w500,
              height: 1.45,
              color: isDark ? AppColors.darkSoft : AppColors.slateLightText,
            ),
          ),
        ],
      ),
    );
  }
}

/// Trace waterfall sheet: KPI summary chips, proportional span bars with a
/// `가장 느림` badge on the slowest span, and tap-to-expand span detail.
class _TraceWaterfallSheet extends StatefulWidget {
  const _TraceWaterfallSheet({required this.trace, required this.strings});

  final Map<String, dynamic> trace;
  final AppStrings strings;

  @override
  State<_TraceWaterfallSheet> createState() => _TraceWaterfallSheetState();
}

class _TraceWaterfallSheetState extends State<_TraceWaterfallSheet> {
  final Set<int> _expandedSpans = <int>{};

  @override
  Widget build(BuildContext context) {
    final s = widget.strings;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final trace = widget.trace;
    final durationMs = _traceNum(trace, ['duration_ms', 'duration']);
    final cost = _traceDouble(trace, ['cost', 'total_cost']);
    final tokens = _traceNum(trace, ['tokens', 'total_tokens']);
    final cached = _traceNum(trace, ['cached_tokens', 'cache', 'cache_read']);
    final llmCalls = _traceNum(trace, ['llm_calls', 'llm']);
    final toolCalls = _traceNum(trace, ['tool_calls', 'tools']);
    final errors = _traceNum(trace, ['errors', 'error_count']);
    final spans = _traceMapList(trace['spans']);

    var slowestIndex = -1;
    var maxSpanMs = 0;
    for (var i = 0; i < spans.length; i++) {
      final d = _traceNum(spans[i], ['duration_ms', 'duration']);
      if (d > maxSpanMs) {
        maxSpanMs = d;
        slowestIndex = i;
      }
    }

    final surface = isDark ? AppColors.darkPanel : AppColors.lightCard;
    final hairline = isDark ? AppColors.darkBorder : AppColors.lightBorder;
    final nf = NumberFormat('#,###');

    return SafeArea(
      top: false,
      child: Container(
        key: const ValueKey('chat-trace-sheet'),
        constraints: BoxConstraints(
          maxHeight: MediaQuery.of(context).size.height * 0.82,
        ),
        clipBehavior: Clip.antiAlias,
        decoration: BoxDecoration(
          color: surface,
          borderRadius: const BorderRadius.vertical(
            top: Radius.circular(AppRadius.sheet),
          ),
          border: Border(top: BorderSide(color: hairline, width: 0.9)),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const SizedBox(height: 8),
            Container(
              width: 38,
              height: 4,
              decoration: BoxDecoration(
                color: Theme.of(context).colorScheme.onSurface.withValues(
                  alpha: 0.2,
                ),
                borderRadius: BorderRadius.circular(999),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(16, 10, 8, 4),
              child: Row(
                children: [
                  Icon(
                    Icons.timeline_rounded,
                    size: 19,
                    color: isDark ? AppColors.teal : AppColors.lightTeal,
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      s.t('실행 트레이스', 'Run Trace'),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 15.5,
                        fontWeight: FontWeight.w800,
                        letterSpacing: -0.2,
                      ),
                    ),
                  ),
                  IconButton(
                    key: const ValueKey('chat-trace-close-btn'),
                    style: IconButton.styleFrom(
                      minimumSize: const Size(48, 48),
                      visualDensity: VisualDensity.standard,
                    ),
                    tooltip: s.t('닫기', 'Close'),
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.of(context).pop(),
                  ),
                ],
              ),
            ),
            Flexible(
              child: ListView(
                shrinkWrap: true,
                padding: const EdgeInsets.fromLTRB(16, 6, 16, 24),
                children: [
                  // ── KPI summary ──
                  Wrap(
                    spacing: 6,
                    runSpacing: 6,
                    children: [
                      _kpiChip(
                        keyId: 'chat-trace-kpi-duration',
                        label: s.t('소요 시간', 'Duration'),
                        value: _traceDurationLabel(durationMs, s),
                        isDark: isDark,
                      ),
                      _kpiChip(
                        keyId: 'chat-trace-kpi-cost',
                        label: s.t('비용', 'Cost'),
                        value:
                            '\$${cost.toStringAsFixed(cost >= 1 ? 2 : 4)}',
                        isDark: isDark,
                      ),
                      _kpiChip(
                        keyId: 'chat-trace-kpi-tokens',
                        label: s.t('토큰', 'Tokens'),
                        value: nf.format(tokens),
                        isDark: isDark,
                      ),
                      _kpiChip(
                        keyId: 'chat-trace-kpi-cache',
                        label: s.t('캐시', 'Cache'),
                        value: nf.format(cached),
                        isDark: isDark,
                      ),
                      _kpiChip(
                        keyId: 'chat-trace-kpi-llm',
                        label: 'LLM',
                        value: nf.format(llmCalls),
                        isDark: isDark,
                      ),
                      _kpiChip(
                        keyId: 'chat-trace-kpi-tools',
                        label: s.t('도구', 'Tools'),
                        value: nf.format(toolCalls),
                        isDark: isDark,
                      ),
                      _kpiChip(
                        keyId: 'chat-trace-kpi-errors',
                        label: s.t('오류', 'Errors'),
                        value: nf.format(errors),
                        isDark: isDark,
                        alert: errors > 0,
                      ),
                    ],
                  ),
                  const SizedBox(height: 12),
                  // ── Span waterfall ──
                  if (spans.isEmpty)
                    Padding(
                      padding: const EdgeInsets.symmetric(vertical: 16),
                      child: Text(
                        s.t('기록된 스팬이 없습니다.', 'No spans recorded.'),
                        style: TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                          color: isDark
                              ? AppColors.darkMuted
                              : AppColors.lightMuted,
                        ),
                      ),
                    )
                  else
                    for (var i = 0; i < spans.length; i++)
                      _buildSpanRow(s, isDark, spans[i], i, maxSpanMs, i == slowestIndex),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _kpiChip({
    required String keyId,
    required String label,
    required String value,
    required bool isDark,
    bool alert = false,
  }) {
    final fg = alert
        ? (isDark ? AppColors.rose : AppColors.roseLightText)
        : (isDark ? AppColors.darkText : AppColors.lightText);
    final bg = alert
        ? AppColors.rose.withValues(alpha: 0.12)
        : (isDark ? AppColors.darkCard : Colors.white);
    final border = alert
        ? AppColors.rose.withValues(alpha: 0.45)
        : (isDark ? AppColors.darkBorder : AppColors.lightBorder);
    return Container(
      key: ValueKey(keyId),
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: bg,
        borderRadius: BorderRadius.circular(AppRadius.xs),
        border: Border.all(color: border, width: 0.9),
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            label,
            style: TextStyle(
              fontSize: 9.5,
              fontWeight: FontWeight.w700,
              letterSpacing: 0.1,
              color: isDark ? AppColors.darkMuted : AppColors.lightMuted,
            ),
          ),
          const SizedBox(height: 1),
          Text(
            value,
            style: TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w800,
              fontFeatures: const [FontFeature.tabularFigures()],
              color: fg,
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildSpanRow(
    AppStrings s,
    bool isDark,
    Map<String, dynamic> span,
    int index,
    int maxSpanMs,
    bool isSlowest,
  ) {
    final name = _traceStepDisplayLabel(span, s);
    final durationMs = _traceNum(span, ['duration_ms', 'duration']);
    final startMs = _traceNum(span, ['start_ms', 'start']);
    final detail = (span['detail'] ?? span['summary'] ?? '')
        .toString()
        .trim();
    final expanded = _expandedSpans.contains(index);
    final barColor = isSlowest
        ? (isDark ? AppColors.amber : AppColors.amberLightText)
        : (isDark ? AppColors.teal : AppColors.lightTeal);
    final fraction = maxSpanMs > 0
        ? (durationMs / maxSpanMs).clamp(0.02, 1.0)
        : 0.0;
    final roseFg = isDark ? AppColors.rose : AppColors.roseLightText;
    final cardColor = isDark ? AppColors.darkCard : Colors.white;
    final hairline = isDark ? AppColors.darkBorder : AppColors.lightBorder;

    return InkWell(
      key: ValueKey('chat-trace-span-$index'),
      onTap: () => setState(() {
        if (!_expandedSpans.remove(index)) {
          _expandedSpans.add(index);
        }
      }),
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 7, horizontal: 2),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    name,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w700,
                      letterSpacing: -0.1,
                      color: isDark
                          ? AppColors.darkText
                          : AppColors.lightText,
                    ),
                  ),
                ),
                const SizedBox(width: 6),
                Text(
                  _traceDurationLabel(durationMs, s),
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    fontFeatures: const [FontFeature.tabularFigures()],
                    color: isDark ? AppColors.darkSoft : AppColors.slateLightText,
                  ),
                ),
                if (isSlowest) ...[
                  const SizedBox(width: 6),
                  Container(
                    key: const ValueKey('chat-trace-slowest-badge'),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 6,
                      vertical: 1.5,
                    ),
                    decoration: BoxDecoration(
                      color: roseFg.withValues(alpha: 0.14),
                      borderRadius: BorderRadius.circular(999),
                    ),
                    child: Text(
                      s.t('가장 느림', 'Slowest'),
                      style: TextStyle(
                        fontSize: 9.5,
                        fontWeight: FontWeight.w800,
                        color: roseFg,
                      ),
                    ),
                  ),
                ],
              ],
            ),
            const SizedBox(height: 4),
            ClipRRect(
              borderRadius: BorderRadius.circular(4),
              child: Container(
                height: 7,
                width: double.infinity,
                color: Theme.of(context).colorScheme.onSurface.withValues(
                  alpha: isDark ? 0.10 : 0.08,
                ),
                child: FractionallySizedBox(
                  alignment: Alignment.centerLeft,
                  widthFactor: fraction,
                  child: Container(color: barColor),
                ),
              ),
            ),
            if (expanded) ...[
              const SizedBox(height: 6),
              Container(
                key: ValueKey('chat-trace-span-detail-$index'),
                width: double.infinity,
                padding: const EdgeInsets.fromLTRB(11, 8, 11, 8),
                decoration: BoxDecoration(
                  color: cardColor,
                  borderRadius: BorderRadius.circular(AppRadius.xs),
                  border: Border.all(color: hairline, width: 0.9),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      s.t(
                        '시작 +${_traceDurationLabel(startMs, s)} · ${_traceDurationLabel(durationMs, s)}',
                        'Start +${_traceDurationLabel(startMs, s)} · ${_traceDurationLabel(durationMs, s)}',
                      ),
                      style: TextStyle(
                        fontSize: 10.5,
                        fontWeight: FontWeight.w700,
                        fontFeatures: const [FontFeature.tabularFigures()],
                        color: isDark
                            ? AppColors.darkMuted
                            : AppColors.lightMuted,
                      ),
                    ),
                    if (detail.isNotEmpty) ...[
                      const SizedBox(height: 3),
                      Text(
                        detail,
                        style: TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w500,
                          height: 1.4,
                          color: isDark
                              ? AppColors.darkSoft
                              : AppColors.slateLightText,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
