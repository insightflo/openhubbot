part of '../chat_room_screen.dart';

/// Splits a chat message into low-latency speech chunks: the first chunk stays
/// short (<= [firstMax] chars) so cloud TTS begins audible playback quickly,
/// while remaining sentences are grouped into smooth ~[chunkMax]-char segments.
List<String> splitChatTextForTts(
  String rawText, {
  int firstMax = 110,
  int chunkMax = 240,
}) {
  var s = stripVisualBlocksForTts(rawText).replaceAll(RegExp(r'```[\s\S]*?```'), ' ');
  s = s
      .split(RegExp(r'\n\s*\[(?:선택지|Choices)\]\s*\n', caseSensitive: false))
      .first;
  s = s.replaceAllMapped(
    RegExp(r'\[([^\]]+)\]\((?:https?|file)://[^)]+\)'),
    (m) => m.group(1) ?? '',
  );
  s = s.replaceAll(RegExp(r'https?://\S+'), '');
  s = s.replaceAll(RegExp(r'[`*_~#>|]+'), ' ');
  s = s.replaceAll(RegExp(r'\s+'), ' ').trim();
  if (s.isEmpty) return const [];
  if (s.length > 1500) s = s.substring(0, 1500);
  if (s.length <= firstMax) return [s];

  final rawParts = s
      .split(RegExp(r'(?<=[.!?。！？])\s+'))
      .map((p) => p.trim())
      .where((p) => p.isNotEmpty)
      .toList();
  final units = <String>[];
  for (final part in rawParts) {
    final limit = units.isEmpty ? firstMax : chunkMax;
    if (part.length <= limit) {
      units.add(part);
      continue;
    }
    final subs = part
        .split(RegExp(r'(?<=[,;·:])\s+'))
        .map((p) => p.trim())
        .where((p) => p.isNotEmpty);
    var buf = '';
    for (final sp in subs) {
      final curLimit = (units.isEmpty && buf.isEmpty) ? firstMax : chunkMax;
      if (buf.isNotEmpty && buf.length + 1 + sp.length > curLimit) {
        units.add(buf);
        buf = sp;
      } else {
        buf = buf.isEmpty ? sp : '$buf $sp';
      }
    }
    if (buf.isNotEmpty) units.add(buf);
  }

  final chunks = <String>[];
  var cur = '';
  for (final u in units) {
    final limit = chunks.isEmpty ? firstMax : chunkMax;
    if (cur.isEmpty) {
      cur = u;
    } else if (cur.length + 1 + u.length <= limit) {
      cur = '$cur $u';
    } else {
      chunks.add(cur);
      cur = u;
    }
  }
  if (cur.isNotEmpty) chunks.add(cur);
  return chunks;
}

/// Parsed GFM Markdown table extracted from a chat message.
class ExtractedMarkdownTable {
  const ExtractedMarkdownTable({
    required this.headers,
    required this.rows,
  });

  final List<String> headers;
  final List<List<String>> rows;
}

final RegExp _kMdTableSepCellRe = RegExp(r'^:?-{2,}:?$');
final RegExp _kMdFenceLineRe = RegExp(r'^```([^\s`]*)\s*$');

List<String>? _parseMdTablePipeCells(String rawLine) {
  final trimmed = rawLine.trim();
  if (!trimmed.contains('|')) return null;
  var inner = trimmed;
  if (inner.startsWith('|')) inner = inner.substring(1);
  if (inner.endsWith('|') && !inner.endsWith(r'\|')) {
    inner = inner.substring(0, inner.length - 1);
  }
  final cells = <String>[];
  final buf = StringBuffer();
  for (var i = 0; i < inner.length; i++) {
    final ch = inner[i];
    if (ch == r'\' && i + 1 < inner.length && inner[i + 1] == '|') {
      buf.write('|');
      i++;
      continue;
    }
    if (ch == '|') {
      cells.add(buf.toString().trim());
      buf.clear();
      continue;
    }
    buf.write(ch);
  }
  cells.add(buf.toString().trim());
  if (cells.length < 2) return null;
  return cells;
}

List<String>? _parseMdTableSeparatorCells(String rawLine) {
  final cells = _parseMdTablePipeCells(rawLine);
  if (cells == null || cells.length < 2) return null;
  for (final cell in cells) {
    final cleaned = cell.replaceAll(' ', '');
    if (!_kMdTableSepCellRe.hasMatch(cleaned)) return null;
  }
  return cells;
}

/// Extracts all GFM Markdown pipe tables from [text], ignoring fenced code blocks.
List<ExtractedMarkdownTable> extractMarkdownTables(String text) {
  final lines = text
      .replaceAll('\r\n', '\n')
      .replaceAll('\r', '\n')
      .split('\n');
  final tables = <ExtractedMarkdownTable>[];
  var inFence = false;
  var i = 0;
  while (i < lines.length) {
    final trimmed = lines[i].trim();
    if (_kMdFenceLineRe.hasMatch(trimmed)) {
      inFence = !inFence;
      i++;
      continue;
    }
    if (!inFence && i + 1 < lines.length) {
      final headerCells = _parseMdTablePipeCells(lines[i]);
      final sepCells = headerCells != null
          ? _parseMdTableSeparatorCells(lines[i + 1])
          : null;
      if (headerCells != null && sepCells != null) {
        final colCount = math.max(headerCells.length, sepCells.length);
        final paddedHeaders = List<String>.generate(
          colCount,
          (idx) => idx < headerCells.length ? headerCells[idx] : '',
        );
        final rows = <List<String>>[];
        i += 2;
        while (i < lines.length) {
          final rowLine = lines[i];
          if (rowLine.trim().isEmpty) break;
          final cells = _parseMdTablePipeCells(rowLine);
          if (cells == null) break;
          rows.add(
            List<String>.generate(
              colCount,
              (idx) => idx < cells.length ? cells[idx] : '',
            ),
          );
          i++;
        }
        tables.add(ExtractedMarkdownTable(headers: paddedHeaders, rows: rows));
        continue;
      }
    }
    i++;
  }
  return tables;
}

/// Serializes [headers] and [rows] to RFC 4180 CSV text.
String tableToCsv(List<String> headers, List<List<String>> rows) {
  if (headers.isEmpty && rows.isEmpty) return '';
  String escapeCell(String cell) {
    if (cell.contains(',') ||
        cell.contains('"') ||
        cell.contains('\n') ||
        cell.contains('\r')) {
      return '"${cell.replaceAll('"', '""')}"';
    }
    return cell;
  }

  final lines = <String>[];
  if (headers.isNotEmpty) {
    lines.add(headers.map(escapeCell).join(','));
  }
  for (final row in rows) {
    lines.add(row.map(escapeCell).join(','));
  }
  return lines.join('\n');
}

/// Pretty-prints valid JSON with 2-space indentation; returns `null` for malformed input.
String? tryFormatPrettyJson(String raw) {
  final trimmed = raw.trim();
  if (trimmed.isEmpty) return null;
  try {
    final decoded = jsonDecode(trimmed);
    return const JsonEncoder.withIndent('  ').convert(decoded);
  } catch (_) {
    return null;
  }
}

/// Returns the latest [limit] items from [items] in chronological order.
List<T> sliceChatWindow<T>(List<T> items, [int limit = 120]) {
  if (limit <= 0) return const [];
  if (items.length <= limit) return items;
  return items.sublist(items.length - limit);
}

/// Estimates reading duration in minutes for long chat messages.
int estimateReadingMinutes(String text) {
  final len = text.trim().length;
  if (len <= 0) return 1;
  return math.max(1, (len / 500).ceil());
}

/// Stands in for the typing rows that did not fit.
class _MoreTypingPill extends StatelessWidget {
  const _MoreTypingPill({required this.s, required this.count});

  final AppStrings s;
  final int count;

  @override
  Widget build(BuildContext context) {
    final cs = Theme.of(context).colorScheme;
    final isDark = Theme.of(context).brightness == Brightness.dark;
    return Center(
      child: Container(
        margin: const EdgeInsets.only(top: 8),
        padding: const EdgeInsets.symmetric(horizontal: 11, vertical: 4),
        decoration: BoxDecoration(
          color: isDark
              ? AppColors.darkCard
              : Colors.black.withValues(alpha: 0.06),
          borderRadius: BorderRadius.circular(999),
          border: isDark ? Border.all(color: AppColors.darkBorder) : null,
        ),
        child: Text(
          s.t('외 $count명 답변 준비 중…', '+$count more preparing replies…'),
          style: TextStyle(
            fontSize: 11,
            color: cs.onSurface.withValues(alpha: isDark ? 0.80 : 0.78),
          ),
        ),
      ),
    );
  }
}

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
  'bot_setup_guide': ['봇 연결 방법 찾기', 'Find how to connect a bot'],
  'register_host_agent': ['호스트 에이전트 등록', 'Register host agent'],
  'add_host_cli_bot': ['CLI 봇 연결', 'Add CLI bot'],
  'update_room': ['대화방 설정 수정', 'Update room'],
  'delete_room': ['대화방 삭제', 'Delete room'],
  'decide_approval': ['승인 요청 처리', 'Decide approval'],
};
