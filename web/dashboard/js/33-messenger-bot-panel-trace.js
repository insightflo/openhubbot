// --- Track 3: Muse-style Bot Inspector Panel, Work Step Modal, Trace Waterfall & Bubble Trace Bar (start) ---
// Right bot inspector panel (#ktmBotPanel) inside #messengerDialog, the sibling
// #ktmWorkStepDialog / #ktmTraceDialog modals, and the per-message collapsible
// trace summary bar rendered above .kt-bubble-wrap. All DOM is built with
// createElement/textContent (zero HTML-string sinks) and every label runs
// through t() for full KO/EN parity.
let botPanelTraceUidSeq = 0;
const botPanelState = {
 open: false,
 activeTab: 'work',
 roomId: '',
 peerId: '',
 mode: '',
 loading: false,
 gen: 0,
 model: null,
 serverSnapshot: null,
 schedOpen: true,
 returnFocus: null,
};
const botPanelScheduleCache = { rows: [], loaded: false, promise: null };
const botPanelRoomCache = { schedulesByRoom: new Map(), tasksByRoom: new Map(), promises: new Map() };
const ktmWorkStepState = {
 taskId: 0,
 title: '',
 status: '',
 steps: [],
 selectedIdx: -1,
 trace: null,
 returnFocus: null,
 suppressFocusRestore: false,
};
const ktmTraceState = {
 trace: null,
 steps: [],
 kpis: null,
 query: '',
 expandedIdx: -1,
 contextLabel: '',
 goal: '',
 splitReason: '',
 returnFocus: null,
 suppressFocusRestore: false,
};

// ---- pure helpers (column-0, unit-testable) ----
function normalizeTraceKind(rawKind) {
 const k = text(rawKind).trim().toLowerCase();
 if (k === 'llm' || k === 'model' || k === 'ai' || k === 'llm_call' || k === 'model_call') return 'llm';
 if (k === 'tool' || k === 'function' || k === 'tool_call' || k === 'action') return 'tool';
 if (k === 'wait' || k === 'waiting' || k === 'sleep' || k === 'delay') return 'wait';
 if (k === 'handoff' || k === 'transfer' || k === 'delegate' || k === 'hand_over') return 'handoff';
 if (k === 'error' || k === 'fail' || k === 'failed' || k === 'retry') return 'error';
 return k ? 'tool' : '';
}
function traceFiniteNumber(value) {
 if (value == null || value === '') return null;
 const n = Number(value);
 return Number.isFinite(n) && n >= 0 ? n : null;
}
function normalizeTraceSteps(rawTrace) {
 const src = Array.isArray(rawTrace)
  ? rawTrace
  : (rawTrace && typeof rawTrace === 'object'
   ? (Array.isArray(rawTrace.spans) ? rawTrace.spans : (Array.isArray(rawTrace.steps) ? rawTrace.steps : []))
   : []);
 const traceGoal = !Array.isArray(rawTrace) && rawTrace && typeof rawTrace === 'object' ? text(rawTrace.goal).trim() : '';
 const traceSplitReason = !Array.isArray(rawTrace) && rawTrace && typeof rawTrace === 'object' ? text(rawTrace.split_reason).trim() : '';
 const out = [];
 for (const s of src) {
  if (!s || typeof s !== 'object') continue;
  const kind = normalizeTraceKind(s.kind != null ? s.kind : s.type);
  if (!kind) continue;
  const startMs = traceFiniteNumber(s.start_ms != null ? s.start_ms : (s.startAt != null ? s.startAt : s.start));
  const durA = traceFiniteNumber(s.dur_ms != null ? s.dur_ms : (s.duration_ms != null ? s.duration_ms : (s.ms != null ? s.ms : s.duration)));
  const endA = traceFiniteNumber(s.end_ms != null ? s.end_ms : s.end);
  const durMs = durA != null ? durA : (endA != null && startMs != null ? Math.max(0, endA - startMs) : null);
  out.push({
   kind,
   name: text(s.label != null ? s.label : (s.name != null ? s.name : s.title)).trim() || text(s.summary).trim().slice(0, 40),
   status: (text(s.status).trim().toLowerCase() || (kind === 'error' ? 'error' : 'ok')),
   summary: text(s.summary != null ? s.summary : s.detail).trim(),
   startMs,
   durMs,
   tokensIn: traceFiniteNumber(s.input_tokens != null ? s.input_tokens : s.tokens_in),
   tokensOut: traceFiniteNumber(s.output_tokens != null ? s.output_tokens : s.tokens_out),
   cachedIn: traceFiniteNumber(s.cached_tokens != null ? s.cached_tokens : (s.cached_in != null ? s.cached_in : s.cached_input_tokens)),
   costUsd: traceFiniteNumber(s.cost_usd),
   error: text(s.error != null ? s.error : s.error_message).trim(),
   purpose: text(s.purpose).trim(),
   reason: text(s.reason).trim(),
   targetPeer: text(s.target_peer != null ? s.target_peer : s.targetPeer).trim(),
   subtaskTitle: text(s.subtask_title != null ? s.subtask_title : s.subtaskTitle).trim(),
   traceGoal,
   traceSplitReason,
  });
 }
 // Without explicit offsets, lay steps out sequentially (100ms each) so the
 // waterfall still renders a meaningful shape.
 let cursor = 0;
 let anyStart = false;
 for (const st of out) {
  if (st.startMs != null) { anyStart = true; break; }
 }
 if (!anyStart) {
  for (const st of out) {
   if (st.startMs == null) st.startMs = cursor;
   if (st.durMs == null) st.durMs = 100;
   cursor = st.startMs + st.durMs;
  }
 } else {
  for (const st of out) {
   if (st.startMs == null) st.startMs = cursor;
   if (st.durMs == null) st.durMs = 100;
   cursor = Math.max(cursor, st.startMs + st.durMs);
  }
 }
 return out;
}
function computeTraceKpis(steps, rawTrace) {
 const list = Array.isArray(steps) ? steps : [];
 const kpis = {
  totalMs: 0,
  costUsd: null,
  tokensIn: null,
  tokensOut: null,
  cachedIn: null,
  totalTokens: null,
  llmCalls: 0,
  toolCalls: 0,
  errors: 0,
 };
 for (const st of list) {
  if (st.startMs != null) kpis.totalMs = Math.max(kpis.totalMs, st.startMs + (st.durMs != null ? st.durMs : 0));
  if (st.costUsd != null) kpis.costUsd = (kpis.costUsd || 0) + st.costUsd;
  if (st.tokensIn != null) kpis.tokensIn = (kpis.tokensIn || 0) + st.tokensIn;
  if (st.tokensOut != null) kpis.tokensOut = (kpis.tokensOut || 0) + st.tokensOut;
  if (st.cachedIn != null) kpis.cachedIn = (kpis.cachedIn || 0) + st.cachedIn;
  if (st.kind === 'llm') kpis.llmCalls += 1;
  if (st.kind === 'tool') kpis.toolCalls += 1;
  if (st.status === 'error' || st.kind === 'error' || st.error) kpis.errors += 1;
 }
 if (rawTrace && typeof rawTrace === 'object') {
  const total = traceFiniteNumber(rawTrace.total_ms != null ? rawTrace.total_ms : rawTrace.duration_ms);
  if (total != null) kpis.totalMs = Math.max(kpis.totalMs, total);
  const cost = traceFiniteNumber(rawTrace.cost_usd);
  if (cost != null) kpis.costUsd = cost;
  const tin = traceFiniteNumber(rawTrace.input_tokens != null ? rawTrace.input_tokens : rawTrace.tokens_in);
  if (tin != null) kpis.tokensIn = tin;
  const tout = traceFiniteNumber(rawTrace.output_tokens != null ? rawTrace.output_tokens : rawTrace.tokens_out);
  if (tout != null) kpis.tokensOut = tout;
  const cached = traceFiniteNumber(rawTrace.cached_tokens != null ? rawTrace.cached_tokens : (rawTrace.cached_in != null ? rawTrace.cached_in : rawTrace.cached_input_tokens));
  if (cached != null) kpis.cachedIn = cached;
  const totalTokens = traceFiniteNumber(rawTrace.total_tokens);
  if (totalTokens != null) kpis.totalTokens = totalTokens;
  const llmCalls = traceFiniteNumber(rawTrace.llm_calls);
  if (llmCalls != null) kpis.llmCalls = llmCalls;
  const toolCalls = traceFiniteNumber(rawTrace.tool_calls);
  if (toolCalls != null) kpis.toolCalls = toolCalls;
  const errorCount = traceFiniteNumber(rawTrace.error_count);
  if (errorCount != null) kpis.errors = errorCount;
 }
 return kpis;
}
function formatTraceDuration(ms) {
 const v = traceFiniteNumber(ms);
 if (v == null) return '—';
 if (v < 1000) return t(Math.round(v) + 'ms', Math.round(v) + 'ms');
 if (v < 60000) return t((v / 1000).toFixed(1) + '초', (v / 1000).toFixed(1) + 's');
 const minutes = Math.floor(v / 60000);
 const seconds = Math.round((v % 60000) / 1000);
 return t(minutes + '분 ' + seconds + '초', minutes + 'm ' + seconds + 's');
}
function formatTraceTokens(n) {
 const v = traceFiniteNumber(n);
 if (v == null) return '—';
 if (v >= 1000000) return (v / 1000000).toFixed(1) + 'M';
 if (v >= 1000) return (v / 1000).toFixed(1) + 'k';
 return String(Math.round(v));
}
function formatTraceCost(usd) {
 const v = traceFiniteNumber(usd);
 if (v == null) return '—';
 if (v === 0) return '$0';
 if (v < 0.01) return '$' + v.toFixed(4);
 return '$' + v.toFixed(2);
}
function traceKindLabel(kind) {
 if (kind === 'llm') return t('모델 호출', 'Model call');
 if (kind === 'tool') return t('도구 호출', 'Tool call');
 if (kind === 'wait') return t('대기', 'Wait');
 if (kind === 'handoff') return t('인계', 'Handoff');
 if (kind === 'error') return t('실패', 'Failed');
 return t('단계', 'Step');
}
function humanizeTraceToolPurpose(name, summary) {
 const rawName = text(name).trim();
 const key = rawName.toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '');
 const labels = {
  list_peers: ['봇·사용자 목록 확인', 'Check peers'],
  list_rooms: ['대화방 목록 확인', 'List rooms'],
  read_room_messages: ['대화 기록 읽기', 'Read room messages'],
  search_messages: ['메시지 검색', 'Search messages'],
  todo_write: ['작업 계획 정리', 'Organize work plan'],
  read_spill: ['이전 맥락 복원', 'Restore saved context'],
  fleet_health_audit: ['플릿 상태 점검', 'Check fleet health'],
  list_tasks: ['업무 목록 확인', 'List tasks'],
  list_bot_schedules: ['봇 예약 확인', 'List bot schedules'],
  upsert_bot_schedule: ['봇 예약 저장', 'Save bot schedule'],
  update_bot_schedule_status: ['예약 상태 갱신', 'Update schedule status'],
  delete_bot_schedule: ['봇 예약 삭제', 'Delete bot schedule'],
  list_shared_states: ['공유 진척 확인', 'List shared states'],
  record_shared_state: ['공유 진척 기록', 'Record shared state'],
  list_routines: ['루틴 목록 확인', 'List routines'],
  list_memories: ['기억·규칙 확인', 'List memories'],
  list_pending_approvals: ['승인 요청 확인', 'List pending approvals'],
  list_background_jobs: ['백그라운드 작업 확인', 'List background jobs'],
  start_background_job: ['백그라운드 작업 시작', 'Start background job'],
  message_background_job: ['백그라운드 작업에 지시', 'Message background job'],
  cancel_background_job: ['백그라운드 작업 중단', 'Cancel background job'],
  create_decision_card: ['결정 카드 작성', 'Create decision card'],
  ask_bot_status: ['봇 상태 질문', 'Ask bot status'],
  send_message_to_bot: ['봇에게 메시지 전달', 'Send message to bot'],
  broadcast_message: ['여러 봇에게 메시지 전달', 'Broadcast message'],
  create_and_assign_task: ['하위 업무 생성·배정', 'Create and assign task'],
  update_task: ['업무 내용 갱신', 'Update task'],
  reassign_task: ['업무 담당 재배정', 'Reassign task'],
  hide_task_room: ['주제방 숨기기', 'Hide topic room'],
  hide_done_task_rooms: ['완료 주제방 정리', 'Hide completed topic rooms'],
  update_peer: ['봇 정보 갱신', 'Update bot'],
  interrupt_peer: ['봇 작업 중단', 'Interrupt bot'],
  reconnect_bot: ['봇 재연결', 'Reconnect bot'],
  create_room: ['대화방 생성', 'Create room'],
  create_routine: ['루틴 생성', 'Create routine'],
  update_routine: ['루틴 수정', 'Update routine'],
  delete_routine: ['루틴 삭제', 'Delete routine'],
  run_routine_now: ['루틴 즉시 실행', 'Run routine now'],
  cancel_mission: ['미션 취소', 'Cancel mission'],
  list_missions: ['미션 목록 확인', 'List missions'],
  diagnose_stuck_task: ['막힌 업무 진단', 'Diagnose stuck task'],
  plan_mission: ['미션 계획 수립', 'Plan mission'],
  launch_mission: ['미션 실행 시작', 'Launch mission'],
  save_shared_memory: ['공유 기억 저장', 'Save shared memory'],
  ops_self_audit: ['운영 상태 자가 점검', 'Run operations self-audit'],
  upsert_dossier: ['봇 dossier 저장', 'Save dossier'],
  suppress_false_positive: ['오탐 억제', 'Suppress false positive'],
  update_hub_settings: ['허브 설정 변경', 'Update hub settings'],
  list_host_capabilities: ['호스트 기능 확인', 'List host capabilities'],
  bot_setup_guide: ['봇 연결 방법 찾기', 'Find how to connect a bot'],
  register_host_agent: ['호스트 에이전트 등록', 'Register host agent'],
  add_host_cli_bot: ['CLI 봇 연결', 'Add CLI bot'],
  update_room: ['대화방 설정 수정', 'Update room'],
  delete_room: ['대화방 삭제', 'Delete room'],
  decide_approval: ['승인 요청 처리', 'Decide approval'],
  propose_no_ask_rule: ['묻지 않는 규칙 제안', 'Propose a no-ask rule'],
  stop_no_ask_rule: ['묻지 않는 규칙 끄기', 'Stop a no-ask rule'],
  vault_proxy_fetch: ['볼트 프록시 조회', 'Fetch via vault proxy'],
  request_vault_lease: ['볼트 임시 임대 요청', 'Request vault lease'],
 };
 const known = labels[key];
 if (known) return t(known[0], known[1]);
 const words = key.split('_').filter(Boolean).join(' ');
 if (words) return t('도구 실행: ', 'Run tool: ') + words;
 const hint = clipText(summary, 44);
 return hint || traceKindLabel('tool');
}
function traceStepHeadline(st) {
 const purpose = text(st && st.purpose).trim();
 const subtask = text(st && st.subtaskTitle).trim();
 if (purpose && subtask && purpose !== subtask) return purpose.includes(subtask) ? purpose : purpose + ' · ' + subtask;
 if (purpose) return purpose;
 if (subtask) return subtask;
 if (st && st.kind === 'tool') return humanizeTraceToolPurpose(st.name, st.summary);
 return text(st && (st.name || st.summary)).trim() || traceKindLabel(st && st.kind);
}
function deriveTraceSplitReason(steps) {
 const list = Array.isArray(steps) ? steps : [];
 const targets = [];
 const subtasks = new Set();
 for (const st of list) {
  const target = text(st && st.targetPeer).trim();
  if (target && !targets.includes(target)) targets.push(target);
  const subtask = text(st && st.subtaskTitle).trim();
  if (subtask) subtasks.add(subtask);
 }
 const parts = [];
 if (subtasks.size === 1) parts.push(t('1개 하위 업무 생성', '1 subtask created'));
 else if (subtasks.size > 1) parts.push(t(subtasks.size + '개 작업으로 분해', subtasks.size + '-way split'));
 if (targets.length) parts.push(t(targets.join(', ') + '에 위임', 'Delegated to ' + targets.join(', ')));
 return parts.join(' · ');
}
function findSlowestTraceStepIndex(steps) {
 const list = Array.isArray(steps) ? steps : [];
 let best = -1;
 for (let i = 0; i < list.length; i++) {
  const d = list[i].durMs != null ? list[i].durMs : 0;
  if (best < 0 || d > (list[best].durMs != null ? list[best].durMs : 0)) best = i;
 }
 return list.length ? best : -1;
}
function filterTraceStepsByQuery(steps, query) {
 const list = Array.isArray(steps) ? steps : [];
 const q = text(query).trim().toLowerCase();
 if (!q) return list.map((_, i) => i);
 const hits = [];
 for (let i = 0; i < list.length; i++) {
  const hay = (list[i].name + ' ' + list[i].summary + ' ' + list[i].purpose + ' ' + list[i].reason + ' ' + list[i].targetPeer + ' ' + list[i].subtaskTitle + ' ' + traceKindLabel(list[i].kind)).toLowerCase();
  if (hay.includes(q)) hits.push(i);
 }
 return hits;
}
function computeTraceAxisTicks(totalMs) {
 const total = traceFiniteNumber(totalMs);
 const base = total != null && total > 0 ? total : 0;
 const ticks = [];
 for (let i = 0; i <= 4; i++) {
  const pct = i * 25;
  const ms = (base * i) / 4;
  ticks.push({ pct, label: i === 0 ? '0' : formatTraceDuration(ms) });
 }
 return ticks;
}
function classifyWorkDayBucket(iso, nowMs) {
 const stamp = Date.parse(iso);
 if (!Number.isFinite(stamp)) return 'older';
 const dayMs = 86400000;
 const diff = nowMs - stamp;
 if (diff < 0) return 'today';
 const dayStart = Math.floor(nowMs / dayMs) * dayMs;
 if (stamp >= dayStart) return 'today';
 if (stamp >= dayStart - dayMs) return 'yesterday';
 return 'older';
}
function groupTasksByWorkDay(tasks, nowMs) {
 const now = Number.isFinite(nowMs) ? nowMs : Date.now();
 const buckets = { today: [], yesterday: [], older: [] };
 for (const tk of (Array.isArray(tasks) ? tasks : [])) {
  if (!tk) continue;
  const bucket = classifyWorkDayBucket(tk.updated_at || tk.created_at, now);
  buckets[bucket].push(tk);
 }
 return buckets;
}
function botOwnsTask(task, peerId) {
 if (!task || !peerId) return false;
 const pid = text(peerId);
 if (text(task.room_id).trim() === 'direct:' + pid) return true;
 const assignees = Array.isArray(task.assignees) ? task.assignees.filter(Boolean) : [];
 if (assignees.length === 1 && text(assignees[0]) === pid) return true;
 return false;
}
function sortBotPanelWorkTasks(tasks) {
 return (Array.isArray(tasks) ? tasks : []).slice().sort((a, b) => {
  const ta = Date.parse(a && (a.updated_at || a.created_at)) || 0;
  const tb = Date.parse(b && (b.updated_at || b.created_at)) || 0;
  if (ta !== tb) return tb - ta;
  return (num(b && b.id) || 0) - (num(a && a.id) || 0);
 });
}
function buildWorkStepsForTask(task) {
 const steps = [];
 const status = text(task && task.status).trim().toLowerCase();
 const isDone = status === 'done' || status === 'completed';
 // Broker tasks ship explicit step arrays ({id, label/name/title, status,
 // summary, detail}) — map them directly instead of synthesizing placeholders.
 const rawSteps = task && Array.isArray(task.steps) ? task.steps : null;
 if (rawSteps && rawSteps.length) {
  for (const s of rawSteps) {
   if (!s || typeof s !== 'object') continue;
   const label = text(s.label != null ? s.label : (s.name != null ? s.name : s.title)).trim() || text(s.summary).trim().slice(0, 60);
   if (!label) continue;
   const st = text(s.status).trim().toLowerCase();
   const state = (st === 'done' || st === 'completed') ? 'done'
    : ((st === 'error' || st === 'failed' || st === 'fail') ? 'error'
    : ((st === 'running' || st === 'in_progress') ? 'running'
    : ((st === 'review' || st === 'doing') ? 'doing' : 'todo')));
   steps.push({
    id: s.id,
    label,
    status: st,
    summary: text(s.summary).trim(),
    detail: text(s.detail).trim() || text(s.summary).trim(),
    state,
   });
  }
  if (steps.length) return steps;
 }
 const parsed = typeof parseMarkdownChecklist === 'function' ? parseMarkdownChecklist(task && task.description) : null;
 if (parsed && parsed.items && parsed.items.length) {
  for (const it of parsed.items) {
   steps.push({
    label: it.text || t(('#' + (it.index + 1)), ('#' + (it.index + 1))),
    detail: '',
    state: it.checked ? 'done' : (isDone ? 'done' : 'todo'),
   });
  }
 } else {
  const title = text(task && task.title).trim();
  const upd = text(task && task.latest_update).trim();
  const desc = text(task && task.summary).trim() || text(task && task.description).trim() || text(task && task.preview).trim();
  steps.push({ label: t('업무 접수', 'Task received'), detail: title, state: 'done' });
  if (status === 'in_progress' || status === 'review') {
   steps.push({ label: t('진행 중', 'Working'), detail: upd || desc, state: status === 'review' ? 'doing' : 'running' });
   steps.push({ label: t('완료 확인', 'Confirm done'), detail: '', state: 'todo' });
  } else if (isDone) {
   steps.push({ label: t('완료', 'Done'), detail: upd, state: 'done' });
  } else {
   steps.push({ label: t('진행 대기', 'Waiting to start'), detail: desc, state: 'todo' });
  }
 }
 return steps;
}
function findLatestTraceForRoomId(roomId) {
 const rid = text(roomId).trim();
 if (!rid) return null;
 let pool = [];
 try { pool = typeof messengerMessagePool === 'function' ? messengerMessagePool() : []; } catch { pool = []; }
 let best = null;
 let bestStamp = -Infinity;
 for (const m of (Array.isArray(pool) ? pool : [])) {
  if (!m || !m.trace || text(m.room_id).trim() !== rid) continue;
  const stamp = Date.parse(m.sent_at) || 0;
  if (stamp >= bestStamp) { bestStamp = stamp; best = m.trace; }
 }
 return best;
}
function botPanelTaskNumericId(task) {
 const taskTid = num(task && task.task_id);
 if (taskTid) return taskTid;
 const rawId = task && task.id;
 if (typeof rawId === 'string') {
  const m = rawId.trim().match(/^task:\s*(\d+)\s*$/);
  if (m) return num(m[1]);
 }
 return num(rawId);
}
function resolveBotPanelTraceForTask(task) {
 if (task && task.trace && (Array.isArray(task.trace.spans) || Array.isArray(task.trace.steps) || Array.isArray(task.trace))) return task.trace;
 const tid = botPanelTaskNumericId(task);
 if (!tid) return null;
 return findLatestTraceForRoomId('task:' + tid);
}

// ---- bot inspector data ----
function botPanelBotPeerForRoom(roomId) {
 const rid = text(roomId || activeRoomId).trim();
 if (!rid.startsWith('direct:')) return null;
 const pid = rid.slice(7);
 const peer = botPeers().find(p => p.id === pid);
 if (peer) return peer;
 if (pid === 'hubbot') {
  const hubPeer = typeof peerOrHubBotById === 'function' ? peerOrHubBotById('hubbot') : { id: 'hubbot', name: '허브봇', isHubBot: true };
  return hubPeer || { id: 'hubbot', name: '허브봇', isHubBot: true };
 }
 return null;
}
function botPanelTargetForRoom(roomId) {
 const rid = text(roomId || activeRoomId).trim();
 const peer = botPanelBotPeerForRoom(rid);
 if (peer) return { kind: 'bot', roomId: rid, peer };
 if (rid.startsWith('task:') || rid.startsWith('grp:')) return { kind: 'room', roomId: rid, peer: null };
 return null;
}
function botPanelTargetKey(target) {
 if (!target) return '';
 return target.kind === 'room' ? 'room:' + target.roomId : 'bot:' + text(target.peer && target.peer.id);
}
function botPanelRoomConfig(roomId) {
 const rid = text(roomId).trim();
 let cfg = null;
 try { cfg = typeof roomConfig === 'function' ? roomConfig(rid) : null; } catch { cfg = null; }
 if (!cfg || text(cfg.id).trim() !== rid) {
  cfg = { id: rid, type: 'group', name: rid, members: [], sendTargets: [] };
 }
 return cfg;
}
function collectBotPanelApprovals(peerId) {
 const pid = text(peerId);
 const pending = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending');
 const directRoom = 'direct:' + pid;
 const taskRoomPrefix = 'task:';
 const related = pending.filter(a => {
  const req = text(a.requester_id || a.requester_peer_id || a.from_id).trim();
  const src = text(a.source_room_id).trim();
  if (req === pid || src === directRoom) return true;
  if (src.startsWith(taskRoomPrefix)) {
   const tk = typeof taskForRoomId === 'function' ? taskForRoomId(src) : null;
   if (tk && botOwnsTask(tk, pid)) return true;
  }
  return false;
 });
 return related;
}
function collectBotPanelSchedules(peerId) {
 const pid = text(peerId);
 const rows = [];
 try {
  const st = typeof getScheduleState === 'function' ? getScheduleState() : null;
  if (st && Array.isArray(st.schedules)) rows.push(...st.schedules);
 } catch {}
 const seen = new Set();
 const out = [];
 for (const row of rows) {
  if (!row || text(row.bot_id).trim() !== pid) continue;
  const key = text(row.id);
  if (key && seen.has(key)) continue;
  if (key) seen.add(key);
  out.push(row);
 }
 out.sort((a, b) => (Date.parse(a.scheduled_at) || 0) - (Date.parse(b.scheduled_at) || 0));
 return out;
}
function collectBotPanelLedger(peerId) {
 const pid = text(peerId);
 let rows = [];
 try { rows = Array.isArray(sharedStatesState.rows) ? sharedStatesState.rows : []; } catch { rows = []; }
 return rows.filter(row => row && text(row.bot_id).trim() === pid);
}
function collectRoomPanelTasks(roomId) {
 const rid = text(roomId).trim();
 const isTaskRoom = rid.startsWith('task:');
 const parsedTaskId = typeof taskIdFromRoomId === 'function' ? taskIdFromRoomId(rid) : num(rid.slice(5));
 const taskId = isTaskRoom && parsedTaskId ? String(parsedTaskId) : '';
 const pool = [];
 const boardList = typeof boardTasks === 'function' ? boardTasks() : [];
 if (Array.isArray(boardList)) pool.push(...boardList);
 const cached = rid && botPanelRoomCache.tasksByRoom.has(rid) ? botPanelRoomCache.tasksByRoom.get(rid) : [];
 if (Array.isArray(cached)) pool.push(...cached);
 const matched = pool.filter(tk => tk && (tk.room_id === roomId || (isTaskRoom && String(tk.id) === taskId)));
 const seen = new Set();
 const deduped = [];
 for (const tk of matched) {
  const key = text(tk && tk.id).trim();
  if (key && seen.has(key)) continue;
  if (key) seen.add(key);
  deduped.push(tk);
 }
 return sortBotPanelWorkTasks(deduped);
}
function botPanelScheduleRowKey(row) {
 const idKey = row && row.id != null ? text(row.id).trim() : '';
 if (idKey) return 'id:' + idKey;
 const occKey = text(row && row.occurrence_key).trim();
 if (occKey) return 'occ:' + occKey;
 return [text(row && row.series_id), text(row && row.task_id), text(row && row.scheduled_at), text(row && row.bot_id), text(row && row.title)].join('|');
}
function collectRoomPanelSchedules(roomId, linkedTaskIds = new Set()) {
 const rid = text(roomId).trim();
 const rows = [];
 if (rid && botPanelRoomCache.schedulesByRoom.has(rid)) {
  rows.push(...botPanelRoomCache.schedulesByRoom.get(rid));
 }
 try {
  const st = typeof getScheduleState === 'function' ? getScheduleState() : null;
  if (st && Array.isArray(st.schedules)) rows.push(...st.schedules);
 } catch {}
 rows.push(...botPanelScheduleCache.rows);
 const matched = rows.filter(s => s && (s.room_id === roomId || linkedTaskIds.has(String(s.task_id || ''))));
 const seen = new Set();
 const out = [];
 for (const row of matched) {
  const key = botPanelScheduleRowKey(row);
  if (key && seen.has(key)) continue;
  if (key) seen.add(key);
  out.push(row);
 }
 out.sort((a, b) => (Date.parse(a.scheduled_at) || 0) - (Date.parse(b.scheduled_at) || 0));
 return out;
}
function collectRoomPanelApprovals(roomId, linkedTaskIds = new Set()) {
 const rows = typeof displayed !== 'undefined' && displayed && Array.isArray(displayed.approvals) ? displayed.approvals : [];
 return rows.filter(a => {
  if (!a || a.status !== 'pending') return false;
  const src = text(a.source_room_id).trim();
  if (src === roomId) return true;
  if (src.startsWith('task:')) {
   const srcTaskId = typeof taskIdFromRoomId === 'function' ? taskIdFromRoomId(src) : num(src.slice(5));
   if (srcTaskId && linkedTaskIds.has(String(srcTaskId))) return true;
  }
  const taskId = num(a.task_id);
  return Boolean(taskId && linkedTaskIds.has(String(taskId)));
 });
}
function collectRoomPanelLedger(roomId, linkedTasks = []) {
 const list = Array.isArray(linkedTasks) ? linkedTasks.filter(Boolean) : [];
 const taskIds = new Set(list.map(tk => String(tk.id)));
 const messageIds = new Set();
 for (const tk of list) {
  for (const mid of [tk.source_message_id, tk.latest_message_id]) {
   const clean = num(mid);
   if (clean) messageIds.add(clean);
  }
 }
 let rows = [];
 try { rows = Array.isArray(sharedStatesState.rows) ? sharedStatesState.rows : []; } catch { rows = []; }
 return rows.filter(row => {
  if (!row) return false;
  if (text(row.room_id).trim() === roomId) return true;
  if (linkedTaskIdsHas(row.task_id, taskIds)) return true;
  const sourceMid = num(row.source_message_id);
  return Boolean(sourceMid && messageIds.has(sourceMid));
 });
}
function linkedTaskIdsHas(rawTaskId, taskIds) {
 const clean = text(rawTaskId).trim();
 if (clean && taskIds.has(clean)) return true;
 const numeric = num(rawTaskId);
 return Boolean(numeric && taskIds.has(String(numeric)));
}
function snapshotTaskList(snapshot, keys) {
 for (const key of (Array.isArray(keys) ? keys : [])) {
  const v = snapshot && snapshot[key];
  if (Array.isArray(v)) return v.filter(x => x && typeof x === 'object');
 }
 return [];
}
function buildRoomPanelModel(roomId) {
 const rid = text(roomId).trim();
 const cfg = botPanelRoomConfig(rid);
 const roomTasks = collectRoomPanelTasks(rid);
 const linkedTaskIds = new Set(roomTasks.map(tk => String(tk.id)));
 const schedules = collectRoomPanelSchedules(rid, linkedTaskIds);
 return {
  peerId: rid,
  peer: null,
  name: text(cfg.name || cfg.rawName || rid).trim() || rid,
  role: 'room',
  online: true,
  degraded: false,
  activity: null,
  tasks: groupTasksByWorkDay(roomTasks, Date.now()),
  schedules,
  scheduledCount: schedules.length,
  approvals: collectRoomPanelApprovals(rid, linkedTaskIds),
  ledger: collectRoomPanelLedger(rid, roomTasks),
  source: 'room',
  mode: 'room',
  roomId: rid,
  roomKind: rid.startsWith('task:') ? 'task' : 'group',
 };
}
function buildBotInspectorModel(peerId, snapshot, opts = {}) {
 const targetId = text(peerId).trim();
 if ((opts && opts.mode === 'room') || targetId.startsWith('task:') || targetId.startsWith('grp:')) return buildRoomPanelModel(targetId);
 const peer = botPeers().find(p => p.id === peerId)
  || (typeof peerOrHubBotById === 'function' ? peerOrHubBotById(peerId) : null)
  || (targetId === 'hubbot' ? { id: 'hubbot', name: '허브봇', isHubBot: true } : null);
 const model = {
  peerId: text(peerId),
  peer,
  name: peer ? (targetId === 'hubbot' && text(peer.name).trim() ? text(peer.name).trim() : peerLabel(peer)) : text(peerId),
  role: peer ? text(peer.role) : '',
  online: peer ? (targetId === 'hubbot' ? true : online(peer)) : false,
  degraded: peer && targetId !== 'hubbot' ? Boolean(peerDegraded(peer)) : false,
  activity: peer && typeof peerActivity === 'function' ? peerActivity(peer) : null,
  tasks: { today: [], yesterday: [], older: [] },
  schedules: [],
  scheduledCount: 0,
  approvals: [],
  ledger: [],
  source: 'client',
 };
 if (snapshot && typeof snapshot === 'object') {
  model.source = 'server';
  const workGroups = snapshot.work_groups && typeof snapshot.work_groups === 'object' ? snapshot.work_groups : null;
  const hasWorkGroups = Boolean(workGroups && (Array.isArray(workGroups.today) || Array.isArray(workGroups.yesterday) || Array.isArray(workGroups.earlier) || Array.isArray(workGroups.older)));
  if (hasWorkGroups) {
   const groupList = value => (Array.isArray(value) ? value.filter(x => x && typeof x === 'object') : []);
   model.tasks = {
    today: sortBotPanelWorkTasks(groupList(workGroups.today)),
    yesterday: sortBotPanelWorkTasks(groupList(workGroups.yesterday)),
    older: sortBotPanelWorkTasks(groupList(Array.isArray(workGroups.earlier) ? workGroups.earlier : workGroups.older)),
   };
  } else {
   const rawTasks = snapshotTaskList(snapshot, ['tasks', 'work', 'work_tasks']);
   model.tasks = groupTasksByWorkDay(sortBotPanelWorkTasks(rawTasks), Date.now());
  }
  const schedRows = snapshotTaskList(snapshot, ['schedules', 'bot_schedules']);
  model.schedules = schedRows.slice().sort((a, b) => (Date.parse(a.scheduled_at) || 0) - (Date.parse(b.scheduled_at) || 0));
  const schedCount = traceFiniteNumber(snapshot.scheduled_count);
  model.scheduledCount = schedCount != null ? schedCount : model.schedules.length;
  model.approvals = snapshotTaskList(snapshot, ['approvals', 'pending_approvals']).filter(a => a && text(a.status).trim() !== 'done');
  model.ledger = snapshotTaskList(snapshot, ['ledger', 'shared_states', 'memos']);
  return model;
 }
 const ownTasks = sortBotPanelWorkTasks((typeof boardTasks === 'function' ? boardTasks() : []).filter(tk => botOwnsTask(tk, peerId)));
 model.tasks = groupTasksByWorkDay(ownTasks, Date.now());
 model.schedules = collectBotPanelSchedules(peerId);
 model.scheduledCount = model.schedules.length;
 model.approvals = collectBotPanelApprovals(peerId);
 model.ledger = collectBotPanelLedger(peerId);
 return model;
}
async function fetchBotInspectorSnapshot(peerId) {
 try {
  const data = await api('/api/peers/' + encodeURIComponent(text(peerId)) + '/inspector');
  if (data && typeof data === 'object' && (Array.isArray(data.tasks) || Array.isArray(data.schedules) || Array.isArray(data.approvals) || Array.isArray(data.ledger) || Boolean(data.work_groups && typeof data.work_groups === 'object') || Array.isArray(data.shared_states))) {
   return data;
  }
  if (data && typeof data === 'object' && data.inspector && typeof data.inspector === 'object') return data.inspector;
 } catch {}
 return null;
}
function mergeBotPanelScheduleRows(rows) {
 const seen = new Set(botPanelScheduleCache.rows.map(botPanelScheduleRowKey).filter(Boolean));
 let added = 0;
 for (const row of (Array.isArray(rows) ? rows : [])) {
  if (!row || typeof row !== 'object') continue;
  const key = botPanelScheduleRowKey(row);
  if (key && seen.has(key)) continue;
  if (key) seen.add(key);
  botPanelScheduleCache.rows.push(row);
  added += 1;
 }
 return added;
}
function botPanelSeriesAsScheduleRows(rows) {
 return (Array.isArray(rows) ? rows : []).filter(row => row && typeof row === 'object').map(row => {
  const date = text(row.start_date).trim();
  const time = text(row.time_of_day).trim() || '09:00';
  const clock = time.length === 5 ? time + ':00' : time;
  return Object.assign({}, row, {
   id: 'series-def:' + text(row.id),
   series_id: row.id,
   scheduled_at: date ? date + 'T' + clock : text(row.created_at),
   status: row.active === false ? 'done' : 'pending',
   source: text(row.source) || 'series',
  });
 });
}
async function fetchRoomPanelScopedData(roomId) {
 const rid = text(roomId).trim();
 if (!rid || typeof api !== 'function') return false;
 if (botPanelRoomCache.promises.has(rid)) return botPanelRoomCache.promises.get(rid);
 const p = (async () => {
  let ok = false;
  const [schedRes, taskRes] = await Promise.all([
   api('/api/schedules?room_id=' + encodeURIComponent(rid) + '&limit=200').catch(() => null),
   api('/api/tasks?room_id=' + encodeURIComponent(rid) + '&limit=100').catch(() => null),
  ]);
  if (schedRes && schedRes.ok !== false && Array.isArray(schedRes.schedules)) {
   botPanelRoomCache.schedulesByRoom.set(rid, schedRes.schedules);
   mergeBotPanelScheduleRows(schedRes.schedules);
   ok = true;
  }
  if (taskRes && taskRes.ok !== false && Array.isArray(taskRes.tasks)) {
   botPanelRoomCache.tasksByRoom.set(rid, taskRes.tasks);
   ok = true;
  }
  return ok;
 })().catch(() => false).finally(() => { botPanelRoomCache.promises.delete(rid); });
 botPanelRoomCache.promises.set(rid, p);
 return p;
}
async function ensureRoomPanelSchedulesLoaded() {
 const rid = text(botPanelState.roomId || activeRoomId).trim();
 if (rid && (rid.startsWith('task:') || rid.startsWith('grp:'))) {
  const scopedOk = await fetchRoomPanelScopedData(rid);
  if (scopedOk) return true;
 }
 if (botPanelScheduleCache.loaded) return true;
 if (botPanelScheduleCache.promise) return botPanelScheduleCache.promise;
 botPanelScheduleCache.promise = (async () => {
  if (typeof api !== 'function') return false;
  let complete = false;
  let cursor = null;
  for (let page = 0; page < 200; page++) {
   const qs = new URLSearchParams({ paginate: '1', limit: '500' });
   if (cursor) {
    qs.set('after_scheduled_at', cursor.after_scheduled_at);
    qs.set('after_id', String(cursor.after_id));
   }
   const resp = await api('/api/schedules?' + qs.toString());
   if (!resp || resp.ok === false || !Array.isArray(resp.schedules)) break;
   complete = true;
   mergeBotPanelScheduleRows(resp.schedules);
   if (resp.has_more !== true || !resp.next_cursor) break;
   cursor = resp.next_cursor;
  }
  if (complete) {
   try {
    const seriesResp = await api('/api/schedule-series');
    if (seriesResp && Array.isArray(seriesResp.series)) mergeBotPanelScheduleRows(botPanelSeriesAsScheduleRows(seriesResp.series));
   } catch {}
   botPanelScheduleCache.loaded = true;
  }
  return complete;
 })().catch(() => false).finally(() => { botPanelScheduleCache.promise = null; });
 return botPanelScheduleCache.promise;
}
async function refreshKtmBotPanelData(force = false) {
 const roomId = text(activeRoomId).trim();
 const target = botPanelTargetForRoom(roomId);
 if (!target) return;
 const targetKey = botPanelTargetKey(target);
 if (!force && botPanelState.roomId === roomId && botPanelState.peerId === targetKey && botPanelState.model) {
  renderKtmBotPanel();
  return;
 }
 botPanelState.roomId = roomId;
 botPanelState.peerId = targetKey;
 botPanelState.mode = target.kind;
 botPanelState.serverSnapshot = null;
 const gen = ++botPanelState.gen;
 if (target.kind === 'room') {
  botPanelState.loading = false;
  botPanelState.model = buildBotInspectorModel(roomId, null, { mode: 'room' });
  renderKtmBotPanel();
  await ensureRoomPanelSchedulesLoaded();
  if (gen !== botPanelState.gen || !botPanelState.open || botPanelState.peerId !== targetKey) return;
  botPanelState.model = buildBotInspectorModel(roomId, null, { mode: 'room' });
  renderKtmBotPanel();
  return;
 }
 const peer = target.peer;
 botPanelState.loading = true;
 botPanelState.model = buildBotInspectorModel(peer.id, null);
 renderKtmBotPanel();
 const snapshot = await fetchBotInspectorSnapshot(peer.id);
 if (gen !== botPanelState.gen || !botPanelState.open || botPanelState.peerId !== targetKey) return;
 botPanelState.loading = false;
 botPanelState.serverSnapshot = snapshot;
 botPanelState.model = buildBotInspectorModel(peer.id, snapshot);
 renderKtmBotPanel();
}

// ---- bot inspector panel rendering ----
function syncKtmBotPanelLayout() {
 const dlg = $('messengerDialog');
 const pane = $('ktmBotPanel');
 const btn = $('ktmBotPanelBtn');
 const isActive = botPanelState.open && Boolean(dlg && dlg.open) && Boolean(botPanelTargetForRoom(activeRoomId));
 if (dlg) dlg.classList.toggle('bot-panel-open', isActive);
 if (pane) pane.hidden = !isActive;
 if (btn) {
  btn.setAttribute('aria-expanded', String(isActive));
  btn.setAttribute('aria-pressed', String(isActive));
 }
}
function renderKtmBotPanelIfOpen() {
 if (!botPanelState.open) return;
 syncKtmBotPanelLayout();
 if (!botPanelState.open) return;
 const target = botPanelTargetForRoom(activeRoomId);
 if (!target) return;
 const targetKey = botPanelTargetKey(target);
 if (botPanelState.roomId !== text(activeRoomId).trim() || botPanelState.peerId !== targetKey || !botPanelState.model) {
  void refreshKtmBotPanelData(true);
  return;
 }
 renderKtmBotPanel();
}
function botPanelTabDefs(model) {
 return [
  { id: 'work', icon: 'board', label: t('작업·예약', 'Work'), count: (model ? (model.tasks.today.length + model.tasks.yesterday.length + model.tasks.older.length + model.scheduledCount) : 0) },
  { id: 'approvals', icon: 'bell', label: t('승인·확인', 'Approvals'), count: (model ? model.approvals.length : 0) },
  { id: 'ledger', icon: 'doc', label: t('원장·메모', 'Ledger'), count: (model ? model.ledger.length : 0) },
 ];
}
function renderKtmBotPanel() {
 const pane = $('ktmBotPanel');
 if (!pane || pane.hidden || !botPanelState.open) return;
 const model = botPanelState.model;
 pane.replaceChildren();
 const peer = model ? model.peer : null;
 const isRoomModel = Boolean(model && model.mode === 'room');
 const head = el('header', 'ktm-bot-panel-head');
 const av = el('div', 'ktm-bp-av', peer ? peerInitials(model.name) : (isRoomModel ? (model.roomKind === 'task' ? '📋' : '👥') : '🤖'));
 if (peer && !isHuman(peer)) {
  const botAv = createBotAvatarEl(peer, 'md', (model.online && model.activity && model.activity.state === 'working') ? { state: 'busy' } : {});
  if (botAv) av.replaceChildren(botAv);
 } else {
  const color = colorForEndpoint(botPanelState.peerId);
  if (color) { av.style.background = color; av.style.color = contrastTextForHex(color); }
 }
 const title = el('div', 'ktm-bp-title');
 title.append(el('span', 'ktm-bp-name', model ? model.name : '—'));
 const statusTxt = model
  ? (isRoomModel
   ? t('방 업무 보드', 'Room task board')
   : (model.degraded
    ? t('API 연결 끊김', 'API degraded')
    : (model.online
     ? (model.activity && (model.activity.state === 'working' || model.activity.state === 'waiting')
      ? (model.activity.state === 'working' ? t('작업 중', 'Working') : t('승인 대기', 'Waiting'))
      : t('온라인', 'Online'))
     : t('오프라인', 'Offline'))))
  : '';
 const statusEl = el('span', 'ktm-bp-status', statusTxt);
 title.append(statusEl);
 head.append(av, title);
 const closeBtn = el('button', 'ktm-bp-close', '×');
 closeBtn.type = 'button';
 const closeLbl = t('봇 관리 패널 닫기', 'Close bot manager panel');
 closeBtn.setAttribute('aria-label', closeLbl);
 closeBtn.title = closeLbl;
 closeBtn.addEventListener('click', () => closeKtmBotPanel(true));
 head.append(closeBtn);
 pane.append(head);
 const tabs = el('div', 'ktm-bot-panel-tabs');
 tabs.setAttribute('role', 'tablist');
 tabs.setAttribute('aria-label', t('봇 관리 탭', 'Bot Manager tabs'));
 for (const def of botPanelTabDefs(model)) {
  const tab = el('button', 'ktm-bp-tab' + (botPanelState.activeTab === def.id ? ' is-active' : ''));
  tab.type = 'button';
  tab.setAttribute('role', 'tab');
  tab.setAttribute('aria-selected', String(botPanelState.activeTab === def.id));
  const tabLbl = def.label + (def.count > 0 ? (' ' + def.count) : '');
  tab.setAttribute('aria-label', tabLbl);
  tab.title = tabLbl;
  tab.append(createKubaiIcon(def.icon, { size: 'sm' }), el('span', 'ktm-bp-tab-cnt', def.count > 0 ? String(def.count) : ''));
  tab.addEventListener('click', () => {
   botPanelState.activeTab = def.id;
   renderKtmBotPanel();
  });
  tabs.append(tab);
 }
 pane.append(tabs);
 const body = el('div', 'ktm-bot-panel-body');
 body.setAttribute('role', 'tabpanel');
 body.setAttribute('aria-label', t('봇 관리 내용', 'Bot Manager content'));
 pane.append(body);
 if (botPanelState.loading) {
  body.append(el('div', 'ktm-bp-empty', t('봇 관리 정보를 불러오는 중…', 'Loading bot manager data…')));
  return;
 }
 if (!model) {
  body.append(el('div', 'ktm-bp-empty', t('이 대화방에는 봇 관리 대상 봇이 없습니다.', 'No bot to manage in this room.')));
  return;
 }
 if (botPanelState.activeTab === 'work') renderBotPanelWorkTab(body, model);
 else if (botPanelState.activeTab === 'approvals') renderBotPanelApprovalsTab(body, model);
 else renderBotPanelLedgerTab(body, model);
}
function botPanelPlanProgressForTask(tk) {
 if (typeof collectTaskWorkingPlanSteps === 'function') return collectTaskWorkingPlanSteps(tk);
 const wp = tk && ((tk.working_plan && typeof tk.working_plan === 'object') ? tk.working_plan : (tk.workingPlan && typeof tk.workingPlan === 'object' ? tk.workingPlan : null));
 const raw = wp ? (Array.isArray(wp) ? wp : (Array.isArray(wp.steps) ? wp.steps : [])) : (tk && Array.isArray(tk.steps) ? tk.steps : []);
 if (!raw.length) return { steps: [], doneCount: 0, totalCount: 0, goal: '', phase: '' };
 const steps = [];
 let doneCount = 0;
 for (const item of raw) {
  if (!item || typeof item !== 'object') continue;
  const title = text(item.content != null ? item.content : (item.title != null ? item.title : (item.label != null ? item.label : item.name))).trim();
  if (!title) continue;
  const stRaw = text(item.status || item.state).trim().toLowerCase();
  const status = (stRaw === 'completed' || stRaw === 'done' || stRaw === 'ok' || stRaw === 'succeeded' || stRaw === 'success') ? 'done'
   : ((stRaw === 'in_progress' || stRaw === 'running' || stRaw === 'active' || stRaw === 'working' || stRaw === 'doing') ? 'in_progress'
   : ((stRaw === 'waiting' || stRaw === 'blocked' || stRaw === 'review' || stRaw === 'hold' || stRaw === 'paused') ? 'waiting' : 'pending'));
  if (status === 'done') doneCount += 1;
  steps.push({ number: steps.length + 1, title, status, assignee: text(item.owner_bot_id || item.assignee || item.owner).trim(), detail: text(item.evidence || item.detail || item.summary).trim() });
 }
 return { steps, doneCount, totalCount: steps.length, goal: text(wp && wp.goal).trim(), phase: text(wp && wp.phase).trim() };
}
function buildRoomUnifiedTaskTree(roomTasks, roomSchedules) {
 const tasks = Array.isArray(roomTasks) ? roomTasks.filter(Boolean) : [];
 const schedules = Array.isArray(roomSchedules) ? roomSchedules.filter(Boolean) : [];
 const taskIdSet = new Set(tasks.map(tk => text(tk.id).trim()).filter(Boolean));
 const schedulesByTaskId = new Map();
 const unlinkedSchedules = [];
 const seenSched = new Set();
 for (const scd of schedules) {
  const key = botPanelScheduleRowKey(scd);
  if (key && seenSched.has(key)) continue;
  if (key) seenSched.add(key);
  const tidKey = scd.task_id != null && text(scd.task_id).trim() !== '' ? text(scd.task_id).trim() : '';
  if (tidKey && taskIdSet.has(tidKey)) {
   if (!schedulesByTaskId.has(tidKey)) schedulesByTaskId.set(tidKey, []);
   schedulesByTaskId.get(tidKey).push(scd);
  } else {
   unlinkedSchedules.push(scd);
  }
 }
 return { schedulesByTaskId, unlinkedSchedules };
}
function openBotPanelTaskDetail(tk, triggerEl = null) {
 if (!tk || typeof tk !== 'object') return;
 const tid = Number(tk.id);
 if (Number.isInteger(tid) && tid > 0 && typeof openTaskInspector === 'function') {
  if (typeof closeKtmBotPanel === 'function') closeKtmBotPanel(false);
  if (typeof closeMessengerIfOpenForNav === 'function') closeMessengerIfOpenForNav();
  if (typeof ceoInboxPinnedTask !== 'undefined') ceoInboxPinnedTask = tk;
  if (typeof focusBoardTask === 'function') focusBoardTask(tid);
  else if (typeof setBoardMode === 'function') setBoardMode(true);
  requestAnimationFrame(() => openTaskInspector(tid, null));
  return;
 }
 openKtmWorkStepDialog(tk, triggerEl);
}
function openBotPanelScheduleItem(scd, triggerEl = null) {
 if (typeof closeKtmBotPanel === 'function') closeKtmBotPanel(false);
 if (typeof closeMessengerIfOpenForNav === 'function') closeMessengerIfOpenForNav();
 if (scd && typeof openTaskScheduleFromChip === 'function') {
  openTaskScheduleFromChip(scd, triggerEl);
  return;
 }
 if (scd && scd.id != null && typeof openSchedLedgerSchedule === 'function') {
  void openSchedLedgerSchedule(scd.id, triggerEl);
  return;
 }
 if (typeof setScheduleMode === 'function') setScheduleMode(true);
 if (scd && typeof openScheduleInspector === 'function') {
  requestAnimationFrame(() => openScheduleInspector(scd, triggerEl));
 }
}
function botPanelScheduleRowStatus(scd) {
 if (typeof scheduleLinkageStatusMeta === 'function') return scheduleLinkageStatusMeta(scd && scd.status);
 const st = text(scd && scd.status).trim().toLowerCase();
 if (st === 'done' || st === 'completed') return { label: t('완료', 'Done'), cls: 'st-done' };
 if (st === 'in_progress' || st === 'running') return { label: t('진행 중', 'In progress'), cls: 'st-running' };
 if (st === 'hold') return { label: t('보류', 'On hold'), cls: 'st-wait' };
 if (st === 'deferred') return { label: t('이연', 'Deferred'), cls: 'st-wait' };
 if (st === 'cancelled' || st === 'canceled' || st === 'missed' || st === 'failed') return { label: t('취소', 'Cancelled'), cls: 'st-error' };
 return { label: t('예정', 'Pending'), cls: 'st-pending' };
}
function botPanelScheduleTimeLabel(scd) {
 if (typeof formatScheduleKstLocal === 'function') return formatScheduleKstLocal(scd && scd.scheduled_at);
 return localHourMinute(scd && scd.scheduled_at) || relative(scd && scd.scheduled_at);
}
function botPanelNestedScheduleRow(scd) {
 const btn = el('button', 'ktm-bp-nested-sched');
 btn.type = 'button';
 btn.dataset.scheduleId = text(scd.id);
 const titleTxt = text(scd.title || ('#' + scd.id)).trim();
 btn.setAttribute('aria-label', t('예약 ' + titleTxt + ' 열기', 'Open schedule ' + titleTxt));
 const stMeta = botPanelScheduleRowStatus(scd);
 btn.append(el('span', 'ktm-bp-pill ' + stMeta.cls, stMeta.label));
 const main = el('span', 'ktm-bp-nested-sched-main');
 main.append(el('span', 'ktm-bp-nested-sched-title', clipText(titleTxt, 36)));
 const metaBits = [];
 const timeTxt = botPanelScheduleTimeLabel(scd);
 if (timeTxt) metaBits.push(timeTxt);
 const botId = text(scd.bot_id).trim();
 const botTxt = text(scd.bot_alias).trim() || (botId && typeof displayName === 'function' ? displayName(botId) : botId);
 if (botTxt) metaBits.push(botTxt);
 if (metaBits.length) main.append(el('span', 'ktm-bp-nested-sched-meta', metaBits.join(' · ')));
 btn.append(main);
 btn.addEventListener('click', () => openBotPanelScheduleItem(scd, btn));
 return btn;
}
function botPanelRoomTaskCard(tk, linkedSchedules) {
 const card = el('div', 'ktm-bp-task-card');
 card.dataset.taskId = text(tk.id);
 const plan = botPanelPlanProgressForTask(tk);
 const row = el('button', 'ktm-bp-row ktm-bp-task-btn');
 row.type = 'button';
 const st = text(tk.status).trim();
 row.setAttribute('aria-label', t('업무 #' + tk.id + ' ' + tk.title + ' 상세 열기', 'Open task #' + tk.id + ' ' + tk.title + ' details'));
 const main = el('span', 'ktm-bp-row-main');
 main.append(el('span', 'ktm-bp-row-title', '#' + tk.id + ' ' + clipText(tk.title, 38)));
 main.append(el('span', 'ktm-bp-row-sub', clipText(tk.latest_update || tk.description || taskRoomStatusLabel(st), 42)));
 row.append(main);
 if (plan.totalCount > 0) {
  const isAllDone = plan.doneCount === plan.totalCount;
  const planBadge = el(
   'span',
   'ktm-bp-plan-badge' + (isAllDone ? ' is-complete' : ''),
   t(plan.doneCount + '/' + plan.totalCount + ' 완료', plan.doneCount + '/' + plan.totalCount + ' done')
  );
  row.append(planBadge);
 }
 row.append(el('span', 'ktm-bp-pill st-' + st, taskRoomStatusLabel(st)));
 row.append(el('span', 'ktm-bp-row-time', relative(tk.updated_at || tk.created_at)));
 row.addEventListener('click', () => openBotPanelTaskDetail(tk, row));
 card.append(row);
 if (plan.totalCount > 0) {
  const activeStep = plan.steps.find(s => s.status === 'in_progress' || s.status === 'waiting')
   || plan.steps.find(s => s.status !== 'done')
   || plan.steps[plan.steps.length - 1];
  if (activeStep) {
   const mini = el('div', 'ktm-bp-plan-mini');
   mini.append(
    el('span', '', t('단계 ' + activeStep.number + '/' + plan.totalCount, 'Step ' + activeStep.number + '/' + plan.totalCount)),
    el('span', 'ktm-bp-plan-mini-step', clipText(activeStep.title, 38))
   );
   card.append(mini);
  }
 }
 if (Array.isArray(linkedSchedules) && linkedSchedules.length) {
  const nested = el('div', 'ktm-bp-nested-scheds');
  nested.setAttribute('aria-label', t('연결된 예약 일정', 'Linked schedules'));
  for (const scd of linkedSchedules.slice(0, 6)) nested.append(botPanelNestedScheduleRow(scd));
  card.append(nested);
 }
 return card;
}
function botPanelTaskRow(tk) {
 const row = el('button', 'ktm-bp-row');
 row.type = 'button';
 const st = text(tk.status).trim();
 row.setAttribute('aria-label', t('업무 #' + tk.id + ' ' + tk.title + ' 단계 보기', 'View steps for task #' + tk.id + ' ' + tk.title));
 const main = el('span', 'ktm-bp-row-main');
 main.append(el('span', 'ktm-bp-row-title', '#' + tk.id + ' ' + clipText(tk.title, 40)));
 main.append(el('span', 'ktm-bp-row-sub', clipText(tk.latest_update || tk.description || taskRoomStatusLabel(st), 44)));
 row.append(main);
 const plan = botPanelPlanProgressForTask(tk);
 if (plan.totalCount > 0) {
  const isAllDone = plan.doneCount === plan.totalCount;
  row.append(el(
   'span',
   'ktm-bp-plan-badge' + (isAllDone ? ' is-complete' : ''),
   t(plan.doneCount + '/' + plan.totalCount + ' 완료', plan.doneCount + '/' + plan.totalCount + ' done')
  ));
 }
 const pill = el('span', 'ktm-bp-pill st-' + st, taskRoomStatusLabel(st));
 row.append(pill);
 row.append(el('span', 'ktm-bp-row-time', relative(tk.updated_at || tk.created_at)));
 row.addEventListener('click', () => {
  openKtmWorkStepDialog(tk, row);
 });
 return row;
}
function renderBotPanelWorkTab(body, model) {
 const activity = model.activity;
 if (activity && activity.state && activity.detail) {
  const line = el('div', 'ktm-bp-status-line');
  line.append(el('span', '', activity.state === 'working' ? t('작업 중', 'Working') : (activity.state === 'waiting' ? t('승인 대기', 'Waiting') : t('상태', 'Status'))), el('span', '', clipText(activity.detail, 60)));
  body.append(line);
 }
 const buckets = [
  { key: 'today', label: t('오늘', 'Today') },
  { key: 'yesterday', label: t('어제', 'Yesterday') },
  { key: 'older', label: t('이전', 'Earlier') },
 ];
 if (model.mode === 'room') {
  const allRoomTasks = [...(model.tasks.today || []), ...(model.tasks.yesterday || []), ...(model.tasks.older || [])];
  const tree = buildRoomUnifiedTaskTree(allRoomTasks, model.schedules || []);
  const summary = el('div', 'ktm-bp-room-summary');
  summary.append(
   el('strong', '', t('주제방 -> 업무·일정', 'Topic Room -> Tasks & Schedules')),
   el('span', 'ktm-bp-room-summary-counts', t('업무 ' + allRoomTasks.length + ' · 예약 ' + model.scheduledCount, allRoomTasks.length + ' tasks · ' + model.scheduledCount + ' schedules'))
  );
  body.append(summary);
  let anyRoomWork = false;
  for (const bucket of buckets) {
   const items = model.tasks[bucket.key] || [];
   if (!items.length) continue;
   anyRoomWork = true;
   const sec = el('div', 'ktm-bp-sec');
   const head = el('div', 'ktm-bp-sec-head');
   head.append(el('span', 'ktm-bp-sec-title', bucket.label), el('span', 'ktm-bp-sec-cnt', String(items.length)));
   sec.append(head);
   const list = el('div', 'ktm-bp-list');
   for (const tk of items.slice(0, 12)) {
    const linked = tree.schedulesByTaskId.get(text(tk.id).trim()) || [];
    list.append(botPanelRoomTaskCard(tk, linked));
   }
   sec.append(list);
   body.append(sec);
  }
  if (tree.unlinkedSchedules.length || !anyRoomWork) {
   const schedSec = el('div', 'ktm-bp-sec');
   const schedHead = el('div', 'ktm-bp-sec-head');
   const schedToggle = el('button', 'ktm-bp-sec-toggle');
   schedToggle.type = 'button';
   const schedOpen = botPanelState.schedOpen !== false;
   schedToggle.setAttribute('aria-expanded', String(schedOpen));
   schedToggle.setAttribute('aria-controls', 'ktmBpSchedList');
   schedToggle.append(el('span', 'ktm-bp-caret', schedOpen ? '▾' : '▸'));
   const schedTitle = anyRoomWork ? t('업무 미연결 방 예약', 'Room schedules without task') : t('예약된 작업', 'Scheduled work');
   schedToggle.append(el('span', 'ktm-bp-sec-title', schedTitle), el('span', 'ktm-bp-sec-cnt', String(tree.unlinkedSchedules.length)));
   schedToggle.addEventListener('click', () => {
    botPanelState.schedOpen = !schedOpen;
    renderKtmBotPanel();
   });
   schedHead.append(schedToggle);
   schedSec.append(schedHead);
   const schedList = el('div', 'ktm-bp-list');
   schedList.id = 'ktmBpSchedList';
   schedList.hidden = !schedOpen;
   if (!tree.unlinkedSchedules.length) {
    schedList.append(el('div', 'ktm-bp-empty', t('이 주제방에 연결된 업무나 예약이 없습니다.', 'No linked tasks or schedules in this topic room.')));
   } else {
    for (const scd of tree.unlinkedSchedules.slice(0, 12)) {
     schedList.append(botPanelNestedScheduleRow(scd));
    }
   }
   schedSec.append(schedList);
   body.append(schedSec);
  }
  const allBtn = el('button', 'ktm-bp-sched-all');
  allBtn.type = 'button';
  allBtn.setAttribute('aria-label', t('예약된 작업 모두 보기 (일정표 열기)', 'View all scheduled work (open Schedule view)'));
  allBtn.append(createKubaiIcon('calendar', { size: 'sm' }), el('span', '', t('예약된 작업 모두 보기', 'View all scheduled work')));
  allBtn.addEventListener('click', () => openBotPanelScheduleView());
  body.append(allBtn);
  return;
 }
 const schedSec = el('div', 'ktm-bp-sec');
 const schedHead = el('div', 'ktm-bp-sec-head');
 const schedToggle = el('button', 'ktm-bp-sec-toggle');
 schedToggle.type = 'button';
 const schedOpen = botPanelState.schedOpen !== false;
 schedToggle.setAttribute('aria-expanded', String(schedOpen));
 schedToggle.setAttribute('aria-controls', 'ktmBpSchedList');
 schedToggle.append(el('span', 'ktm-bp-caret', schedOpen ? '▾' : '▸'));
 schedToggle.append(el('span', 'ktm-bp-sec-title', t('예약된 작업', 'Scheduled work')), el('span', 'ktm-bp-sec-cnt', String(model.scheduledCount)));
 schedToggle.addEventListener('click', () => {
  botPanelState.schedOpen = !schedOpen;
  renderKtmBotPanel();
 });
 schedHead.append(schedToggle);
 schedSec.append(schedHead);
 const schedList = el('div', 'ktm-bp-list');
 schedList.id = 'ktmBpSchedList';
 schedList.hidden = !schedOpen;
 if (!model.schedules.length) {
  schedList.append(el('div', 'ktm-bp-empty', t('예약된 작업이 없습니다.', 'No scheduled work.')));
 } else {
  for (const scd of model.schedules.slice(0, 12)) {
   const row = el('button', 'ktm-bp-row');
   row.type = 'button';
   row.setAttribute('aria-label', t('예약 ' + (scd.title || '#' + scd.id) + ' 일정표에서 보기', 'View schedule ' + (scd.title || '#' + scd.id) + ' on the Schedule view'));
   const main = el('span', 'ktm-bp-row-main');
   main.append(el('span', 'ktm-bp-row-title', clipText(scd.title || ('#' + scd.id), 40)));
   const stMeta = botPanelScheduleRowStatus(scd);
   main.append(el('span', 'ktm-bp-row-sub', clipText(scd.theme || scd.why || stMeta.label, 44)));
   row.append(main);
   row.append(el('span', 'ktm-bp-pill ' + stMeta.cls, stMeta.label));
   row.append(el('span', 'ktm-bp-row-time', botPanelScheduleTimeLabel(scd)));
   row.addEventListener('click', () => openBotPanelScheduleItem(scd, row));
   schedList.append(row);
  }
 }
 schedSec.append(schedList);
 const allBtn = el('button', 'ktm-bp-sched-all');
 allBtn.type = 'button';
 allBtn.setAttribute('aria-label', t('예약된 작업 모두 보기 (일정표 열기)', 'View all scheduled work (open Schedule view)'));
 allBtn.append(createKubaiIcon('calendar', { size: 'sm' }), el('span', '', t('예약된 작업 모두 보기', 'View all scheduled work')));
 allBtn.addEventListener('click', () => openBotPanelScheduleView());
 schedSec.append(allBtn);
 body.append(schedSec);
 let anyWork = false;
 for (const bucket of buckets) {
  const items = model.tasks[bucket.key] || [];
  if (!items.length) continue;
  anyWork = true;
  const sec = el('div', 'ktm-bp-sec');
  const head = el('div', 'ktm-bp-sec-head');
  head.append(el('span', 'ktm-bp-sec-title', bucket.label), el('span', 'ktm-bp-sec-cnt', String(items.length)));
  sec.append(head);
  const list = el('div', 'ktm-bp-list');
  for (const tk of items.slice(0, 10)) list.append(botPanelTaskRow(tk));
  sec.append(list);
  body.append(sec);
 }
 if (!anyWork && !model.schedules.length) {
  body.append(el('div', 'ktm-bp-empty', t('이 봇에게 배정된 업무가 없습니다.', 'No tasks assigned to this bot.')));
 }
}
function openBotPanelScheduleView() {
 if (typeof closeKtmBotPanel === 'function') closeKtmBotPanel(false);
 if (typeof closeMessengerIfOpenForNav === 'function') closeMessengerIfOpenForNav();
 if (typeof setScheduleMode === 'function') setScheduleMode(true);
}
function renderBotPanelApprovalsTab(body, model) {
 if (!model.approvals.length) {
  body.append(el('div', 'ktm-bp-empty', t('이 봇에 대한 승인 요청이 없습니다.', 'No pending approvals for this bot.')));
  return;
 }
 const sec = el('div', 'ktm-bp-sec');
 const head = el('div', 'ktm-bp-sec-head');
 head.append(el('span', 'ktm-bp-sec-title', t('승인 대기', 'Pending approvals')), el('span', 'ktm-bp-sec-cnt', String(model.approvals.length)));
 sec.append(head);
 const list = el('div', 'ktm-bp-list');
 list.style.display = 'flex';
 list.style.flexDirection = 'column';
 list.style.gap = '6px';
 for (const ap of model.approvals) {
  const card = typeof renderApprovalCard === 'function' ? renderApprovalCard(ap, 'trace') : null;
  if (card) list.append(card);
  else {
   const row = el('button', 'ktm-bp-row');
   row.type = 'button';
   row.append(el('span', 'ktm-bp-row-title', '#' + ap.id + ' ' + clipText(ap.title || ap.summary, 40)));
   row.addEventListener('click', () => openMessengerRoom(text(ap.source_room_id) || activeRoomId));
   list.append(row);
  }
 }
 sec.append(list);
 body.append(sec);
}
function renderBotPanelLedgerTab(body, model) {
 if (!model.ledger.length) {
  body.append(el('div', 'ktm-bp-empty', t('이 봇의 공유 진척·결정 기록이 없습니다.', 'No shared progress or decisions for this bot.')));
  return;
 }
 for (const row of model.ledger.slice(0, 20)) {
  const sec = el('div', 'ktm-bp-sec');
  const head = el('div', 'ktm-bp-sec-head');
  const chips = [];
  if (row.status) chips.push(taskRoomStatusLabel(text(row.status)));
  if (row.needs_ceo_decision) chips.push(t('CEO 결정 필요', 'Needs CEO decision'));
  head.append(el('span', 'ktm-bp-sec-title', clipText(row.topic || row.summary, 36)));
  if (chips.length) head.append(el('span', 'ktm-bp-pill', chips.join(' · ')));
  sec.append(head);
  const txt = [row.summary, row.next_action ? (t('다음 행동: ', 'Next: ') + row.next_action) : ''].filter(Boolean).join(' · ');
  if (txt) sec.append(el('span', 'ktm-bp-row-sub', clipText(txt, 90)));
  sec.append(el('span', 'ktm-bp-row-time', relative(row.updated_at || row.created_at)));
  body.append(sec);
 }
}
function openKtmBotPanel(triggerEl = null) {
 const target = botPanelTargetForRoom(activeRoomId);
 if (!target) {
  showToast(t('봇 1:1·주제방·그룹 대화방에서만 봇 관리 패널을 열 수 있습니다.', 'The bot manager panel is available in bot, topic room, and group rooms.'), 'warn');
  return;
 }
 if (typeof closeJobPanel === 'function') closeJobPanel(false);
 botPanelState.open = true;
 botPanelState.returnFocus = triggerEl || document.activeElement;
 if (typeof setMessengerSplitMode === 'function') setMessengerSplitMode('off', true);
 syncKtmBotPanelLayout();
 void refreshKtmBotPanelData(true);
}
function closeKtmBotPanel(restoreFocus = true) {
 const wasOpen = botPanelState.open;
 const prevFocus = botPanelState.returnFocus;
 botPanelState.open = false;
 botPanelState.roomId = '';
 botPanelState.peerId = '';
 botPanelState.gen += 1;
 botPanelState.model = null;
 botPanelState.serverSnapshot = null;
 syncKtmBotPanelLayout();
 if (restoreFocus && wasOpen && prevFocus && prevFocus.isConnected && typeof prevFocus.focus === 'function') {
  requestAnimationFrame(() => { try { prevFocus.focus(); } catch {} });
 } else if (restoreFocus && wasOpen) {
  const btn = $('ktmBotPanelBtn');
  if (btn) { try { btn.focus(); } catch {} }
 }
}
function toggleKtmBotPanel() {
 const btn = $('ktmBotPanelBtn');
 if (botPanelState.open) closeKtmBotPanel(true);
 else openKtmBotPanel(btn || document.activeElement);
}
if ($('ktmBotPanelBtn')) {
 $('ktmBotPanelBtn').addEventListener('click', () => toggleKtmBotPanel());
}

// ---- message bubble trace summary bar ----
function buildKtTraceSummaryBar(item, cfg) {
 const rawTrace = item && item.raw ? item.raw.trace : (item ? item.trace : null);
 const steps = normalizeTraceSteps(rawTrace);
 if (!steps.length) return null;
 const kpis = computeTraceKpis(steps, rawTrace);
 const uid = 'ktTraceSteps' + (++botPanelTraceUidSeq);
 const wrap = el('div', 'kt-trace-wrap');
 const bar = el('div', 'kt-trace-bar');
 const toggle = el('button', 'kt-trace-toggle');
 toggle.type = 'button';
 toggle.setAttribute('aria-expanded', 'false');
 toggle.setAttribute('aria-controls', uid);
 const totalSec = kpis.totalMs >= 1000 ? (kpis.totalMs / 1000).toFixed(1) : String(Math.round(kpis.totalMs / 100) / 10);
 const summaryLbl = t(steps.length + '단계 · ' + totalSec + '초', steps.length + ' steps · ' + totalSec + 's');
 toggle.setAttribute('aria-label', t(summaryLbl + ' — 단계 목록 펼치기', summaryLbl + ' — expand step list'));
 toggle.append(document.createTextNode(summaryLbl), el('span', 'kt-trace-caret', '⌄'));
 const openBtn = el('button', 'kt-trace-open-btn', t('트레이스', 'Trace'));
 openBtn.type = 'button';
 const openLbl = t('트레이스 폭포수 보기', 'View trace waterfall');
 openBtn.setAttribute('aria-label', openLbl);
 openBtn.title = openLbl;
 bar.append(toggle, openBtn);
 wrap.append(bar);
 const stepList = el('div', 'kt-trace-steps');
 stepList.id = uid;
 stepList.hidden = true;
 for (const st of steps) {
  const stepRow = el('div', 'kt-trace-step');
  stepRow.append(el('span', 'kt-trace-dot k-' + st.kind));
  stepRow.append(el('span', 'kt-trace-step-lbl', traceKindLabel(st.kind)));
  stepRow.append(el('span', 'kt-trace-step-sum', clipText(st.name || st.summary, 46)));
  stepRow.append(el('span', 'kt-trace-step-dur', st.durMs != null ? formatTraceDuration(st.durMs) : ''));
  stepList.append(stepRow);
 }
 wrap.append(stepList);
 toggle.addEventListener('click', () => {
  const expanded = !stepList.hidden;
  stepList.hidden = expanded;
  toggle.setAttribute('aria-expanded', String(!expanded));
  toggle.setAttribute('aria-label', t(summaryLbl + (!expanded ? ' — 단계 목록 펼치기' : ' — 단계 목록 접기'), summaryLbl + (!expanded ? ' — expand step list' : ' — collapse step list')));
 });
 openBtn.addEventListener('click', () => {
  const ctx = item && item.fromId ? displayName(item.fromId, item.fromAlias) : (cfg ? cfg.name : '');
  openKtmTraceDialog(rawTrace, { contextLabel: ctx, msgId: item ? item.id : null }, openBtn);
 });
 return wrap;
}

// ---- 2-pane work step modal ----
function openKtmWorkStepDialog(task, triggerEl = null) {
 const dlg = $('ktmWorkStepDialog');
 if (!dlg || !task) return;
 ktmWorkStepState.taskId = num(task.id);
 ktmWorkStepState.title = text(task.title);
 ktmWorkStepState.status = text(task.status).trim() || 'queued';
 ktmWorkStepState.steps = buildWorkStepsForTask(task);
 ktmWorkStepState.selectedIdx = ktmWorkStepState.steps.length ? 0 : -1;
 ktmWorkStepState.trace = resolveBotPanelTraceForTask(task);
 ktmWorkStepState.returnFocus = triggerEl || document.activeElement;
 ktmWorkStepState.suppressFocusRestore = false;
 if (!dlg.open) dlg.showModal();
 renderKtmWorkStepDialog();
 const closeBtn = $('ktmWorkStepCloseBtn');
 if (closeBtn) closeBtn.focus();
}
function renderKtmWorkStepDialog() {
 const dlg = $('ktmWorkStepDialog');
 if (!dlg || !dlg.open) return;
 const statusEl = $('ktmWorkStepStatus');
 if (statusEl) {
  statusEl.hidden = false;
  statusEl.className = 'ktm-step-status st-' + ktmWorkStepState.status;
  statusEl.textContent = taskRoomStatusLabel(ktmWorkStepState.status);
 }
 const titleEl = $('ktmWorkStepTitle');
 if (titleEl) titleEl.textContent = ktmWorkStepState.title || t('업무 단계', 'Work Steps');
 const traceBtn = $('ktmWorkStepTraceBtn');
 if (traceBtn) {
  traceBtn.hidden = !ktmWorkStepState.trace;
  const lbl = t('트레이스 보기', 'View trace');
  setKubBtnLabel(traceBtn, lbl);
  traceBtn.setAttribute('aria-label', t((ktmWorkStepState.title || '') + ' 트레이스 폭포수 보기', 'View trace waterfall for ' + (ktmWorkStepState.title || '')));
 }
 const listEl = $('ktmWorkStepList');
 if (listEl) {
  listEl.replaceChildren();
  if (!ktmWorkStepState.steps.length) {
   listEl.append(el('div', 'ktm-step-empty', t('표시할 단계가 없습니다.', 'No steps to show.')));
  } else {
   ktmWorkStepState.steps.forEach((step, idx) => {
    const item = el('button', 'ktm-step-item');
    item.type = 'button';
    item.dataset.stepIndex = String(idx);
    if (idx === ktmWorkStepState.selectedIdx) item.setAttribute('aria-current', 'step');
    const lbl = clipText(step.label, 60);
    item.setAttribute('aria-label', t('단계: ' + lbl, 'Step: ' + lbl));
    const dot = el('span', 'kt-step-dot ' + (step.state === 'done' ? 'done' : (step.state === 'running' ? 'running' : (step.state === 'doing' ? 'running' : (step.state === 'error' ? 'error' : '')))));
    item.append(dot, el('span', 'kt-step-lbl', lbl));
    item.addEventListener('click', () => {
     ktmWorkStepState.selectedIdx = idx;
     renderKtmWorkStepDialog();
    });
    listEl.append(item);
   });
  }
 }
 renderKtmWorkStepDetail();
}
function renderKtmWorkStepDetail() {
 const detail = $('ktmWorkStepDetail');
 if (!detail) return;
 detail.replaceChildren();
 const step = ktmWorkStepState.steps[ktmWorkStepState.selectedIdx];
 if (!step) {
  detail.append(el('div', 'ktm-step-empty', t('왼쪽 목록에서 단계를 선택하세요.', 'Select a step from the list.')));
  return;
 }
 detail.append(el('h3', '', clipText(step.label, 80)));
 const meta = el('div', 'kt-step-meta');
 if (ktmWorkStepState.taskId) {
  meta.append(el('span', 'kt-step-ts', t('업무 #' + ktmWorkStepState.taskId, 'Task #' + ktmWorkStepState.taskId)));
 }
 meta.append(el('span', 'kt-step-dur', taskRoomStatusLabel(ktmWorkStepState.status)));
 detail.append(meta);
 const bodyText = text(step.detail).trim();
 if (bodyText) {
  detail.append(el('p', 'kt-step-summary', bodyText));
 } else {
  detail.append(el('p', 'kt-step-summary', t('이 단계에는 상세 내용이 없습니다.', 'No details for this step.')));
 }
}
function closeKtmWorkStepDialog(restoreFocus = true) {
 const dlg = $('ktmWorkStepDialog');
 if (!dlg || !dlg.open) return;
 if (!restoreFocus) ktmWorkStepState.suppressFocusRestore = true;
 dlg.close();
}
if ($('ktmWorkStepCloseBtn')) {
 $('ktmWorkStepCloseBtn').addEventListener('click', () => closeKtmWorkStepDialog(true));
}
if ($('ktmWorkStepTraceBtn')) {
 $('ktmWorkStepTraceBtn').addEventListener('click', () => {
  if (!ktmWorkStepState.trace) return;
  openKtmTraceDialog(ktmWorkStepState.trace, {
   contextLabel: ktmWorkStepState.title,
   taskId: ktmWorkStepState.taskId,
  }, $('ktmWorkStepTraceBtn'));
 });
}
if ($('ktmWorkStepDialog')) {
 $('ktmWorkStepDialog').addEventListener('click', ev => {
  if (ev.target === $('ktmWorkStepDialog')) closeKtmWorkStepDialog(true);
 });
 $('ktmWorkStepDialog').addEventListener('cancel', ev => {
  ev.preventDefault();
  closeKtmWorkStepDialog(true);
 });
 $('ktmWorkStepDialog').addEventListener('close', () => {
  const prev = ktmWorkStepState.returnFocus;
  const suppress = ktmWorkStepState.suppressFocusRestore;
  ktmWorkStepState.returnFocus = null;
  ktmWorkStepState.suppressFocusRestore = false;
  if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
   requestAnimationFrame(() => { try { prev.focus(); } catch {} });
  }
 });
}

// ---- trace waterfall modal ----
function openKtmTraceDialog(rawTrace, opts = {}, triggerEl = null) {
 const dlg = $('ktmTraceDialog');
 if (!dlg) return;
 const steps = normalizeTraceSteps(rawTrace);
 if (!steps.length) {
  showToast(t('이 항목에는 트레이스 단계가 없습니다.', 'No trace steps for this item.'), 'warn');
  return;
 }
 ktmTraceState.trace = rawTrace;
 ktmTraceState.steps = steps;
 ktmTraceState.kpis = computeTraceKpis(steps, rawTrace);
 ktmTraceState.query = '';
 ktmTraceState.expandedIdx = -1;
 ktmTraceState.contextLabel = text(opts.contextLabel).trim();
 const traceObj = rawTrace && typeof rawTrace === 'object' && !Array.isArray(rawTrace) ? rawTrace : null;
 ktmTraceState.goal = text((traceObj && traceObj.goal) || (steps[0] && steps[0].traceGoal)).trim();
 ktmTraceState.splitReason = text((traceObj && traceObj.split_reason) || (steps[0] && steps[0].traceSplitReason)).trim() || deriveTraceSplitReason(steps);
 ktmTraceState.returnFocus = triggerEl || document.activeElement;
 ktmTraceState.suppressFocusRestore = false;
 if (!dlg.open) dlg.showModal();
 renderKtmTraceDialog();
 const closeBtn = $('ktmTraceCloseBtn');
 if (closeBtn) closeBtn.focus();
}
function renderKtmTraceDialogKpis() {
 const kpisEl = $('ktmTraceKpis');
 if (!kpisEl) return;
 kpisEl.replaceChildren();
 const k = ktmTraceState.kpis;
 const tokenTotal = k.totalTokens != null ? k.totalTokens : ((k.tokensIn != null || k.tokensOut != null) ? ((k.tokensIn || 0) + (k.tokensOut || 0)) : null);
 const parts = [
  { label: t('소요', 'Elapsed'), value: formatTraceDuration(k.totalMs) },
  { label: t('LLM', 'LLM'), value: String(k.llmCalls) },
  { label: t('도구', 'Tools'), value: String(k.toolCalls) },
 ];
 if (tokenTotal != null) {
  const cachedSuffix = k.cachedIn != null ? ' (' + t('캐시', 'cached') + ' ' + formatTraceTokens(k.cachedIn) + ')' : '';
  parts.push({ label: t('토큰', 'Tokens'), value: formatTraceTokens(tokenTotal) + cachedSuffix });
 }
 if (k.costUsd != null) {
  parts.push({ label: t('비용', 'Cost'), value: formatTraceCost(k.costUsd) });
 }
 if (k.errors > 0) {
  parts.push({ label: t('오류', 'Errors'), value: String(k.errors) });
 }
 for (const part of parts) {
  const item = el('span', 'kt-kpi-item');
  item.append(el('span', 'kt-kpi-label', part.label), el('span', 'kt-kpi-value', part.value));
  kpisEl.append(item);
 }
}
function renderKtmTraceDialog() {
 const dlg = $('ktmTraceDialog');
 if (!dlg || !dlg.open) return;
 renderKtmTraceDialogKpis();
 const waterfall = $('ktmTraceWaterfall');
 if (!waterfall) return;
 waterfall.replaceChildren();
 const goalText = text(ktmTraceState.goal).trim();
 const splitText = text(ktmTraceState.splitReason).trim() || deriveTraceSplitReason(ktmTraceState.steps);
 if (goalText || splitText) {
  const intent = el('div', 'kt-trace-intent-card');
  if (goalText) {
   const row = el('div', 'kt-trace-intent-row');
   row.append(el('span', 'kt-trace-intent-label', t('요청 목적', 'Request goal')), el('span', 'kt-trace-intent-text', goalText));
   intent.append(row);
  }
  if (splitText) {
   const row = el('div', 'kt-trace-intent-row');
   row.append(el('span', 'kt-trace-intent-label', t('분해 이유', 'Split reason')), el('span', 'kt-trace-intent-text', splitText));
   intent.append(row);
  }
  waterfall.append(intent);
 }
 const k = ktmTraceState.kpis;
 const totalMs = k.totalMs > 0 ? k.totalMs : 1;
 const slowestIdx = findSlowestTraceStepIndex(ktmTraceState.steps);
 const visibleIdx = filterTraceStepsByQuery(ktmTraceState.steps, ktmTraceState.query);
 const context = ktmTraceState.contextLabel ? clipText(ktmTraceState.contextLabel, 40) : t('전체 실행', 'Full run');
 const gantt = el('div', 'kt-trace-gantt');
 gantt.setAttribute('role', 'presentation');
 // Time axis row: same 2-column grid as every step row so 0 -> totalMs aligns with each .kt-trace-track.
 const axisRow = el('div', 'kt-trace-gantt-row kt-trace-axis-row');
 axisRow.setAttribute('aria-hidden', 'true');
 axisRow.append(el('span', 'kt-trace-step-label'));
 const axisTrack = el('div', 'kt-trace-track kt-trace-axis-track');
 for (const tick of computeTraceAxisTicks(totalMs)) {
  const tickEl = el('span', 'kt-trace-axis-tick', tick.label);
  tickEl.style.left = tick.pct + '%';
  axisTrack.append(tickEl);
 }
 axisTrack.append(el('span', 'kt-trace-axis-line'));
 axisRow.append(axisTrack);
 gantt.append(axisRow);
 // Root bar row: full 0 -> totalMs span in the same aligned track column.
 const rootRow = el('div', 'kt-trace-gantt-row kt-trace-root-row');
 const rootLabel = el('span', 'kt-trace-step-label');
 rootLabel.append(el('span', 'kt-trace-root-text', context), el('span', 'kt-trace-root-dur', formatTraceDuration(totalMs)));
 rootRow.append(rootLabel);
 const rootTrack = el('div', 'kt-trace-track');
 const rootBar = el('div', 'kt-trace-bar k-step');
 rootBar.style.left = '0%';
 rootBar.style.width = '100%';
 rootTrack.append(rootBar);
 rootRow.append(rootTrack);
 gantt.append(rootRow);
 if (!visibleIdx.length) {
  waterfall.append(gantt);
  waterfall.append(el('div', 'kt-trace-no-match', t('검색어와 일치하는 단계가 없습니다.', 'No steps match the search.')));
 } else {
  visibleIdx.forEach((idx, pos) => {
   const st = ktmTraceState.steps[idx];
   const row = el('button', 'kt-trace-gantt-row kt-trace-row');
   row.type = 'button';
   row.dataset.traceIndex = String(idx);
   const label = el('span', 'kt-trace-step-label');
   label.append(el('span', 'kt-trace-kind k-' + st.kind, traceKindLabel(st.kind)));
   const headlineText = traceStepHeadline(st);
   const labelMain = el('span', 'kt-trace-label-main');
   const headline = el('span', 'kt-trace-headline');
   headline.append(el('span', 'kt-trace-purpose kt-trace-name', clipText(headlineText, 52)));
   if (st.targetPeer) {
    const target = el('span', 'kt-trace-target-pill', '→ ' + clipText(st.targetPeer, 18));
    target.title = t('위임 대상: ' + st.targetPeer, 'Delegated to: ' + st.targetPeer);
    headline.append(target);
   }
   labelMain.append(headline);
   if (st.reason) labelMain.append(el('span', 'kt-trace-reason', t('왜: ', 'Why: ') + clipText(st.reason, 56)));
   label.append(labelMain);
   if (idx === slowestIdx) {
    const slow = el('span', 'kt-trace-slow-badge', t('가장 느림', 'Slowest'));
    slow.title = t('가장 오래 걸린 단계', 'The slowest step');
    label.append(slow);
   }
   row.append(label);
   const track = el('div', 'kt-trace-track');
   const bar = el('div', 'kt-trace-bar k-' + st.kind + (st.status === 'error' ? ' k-error' : ''));
   const startPct = Math.max(0, Math.min(100, ((st.startMs || 0) / totalMs) * 100));
   const durPct = Math.max(1.5, Math.min(100 - startPct, ((st.durMs || 0) / totalMs) * 100));
   bar.style.left = startPct + '%';
   bar.style.width = durPct + '%';
   if (st.durMs != null) {
    const durLbl = el('span', 'kt-trace-bar-dur' + (startPct + durPct > 82 ? ' k-inside' : ''), formatTraceDuration(st.durMs));
    bar.append(durLbl);
   }
   track.append(bar);
   row.append(track);
   row.setAttribute('aria-expanded', String(ktmTraceState.expandedIdx === idx));
   const rowLbl = clipText(headlineText + (st.targetPeer ? ' → ' + st.targetPeer : ''), 80);
   row.setAttribute('aria-label', t('트레이스 단계: ' + rowLbl, 'Trace step: ' + rowLbl));
   row.addEventListener('click', () => {
    ktmTraceState.expandedIdx = ktmTraceState.expandedIdx === idx ? -1 : idx;
    renderKtmTraceDialog();
   });
   gantt.append(row);
   if (ktmTraceState.expandedIdx === idx) {
    const detail = el('div', 'kt-trace-gantt-row kt-trace-row-detail');
    const head = el('div', 'kt-trace-detail-head');
    head.append(el('span', 'kt-trace-detail-title', clipText(headlineText, 80)));
    const metaBits = [traceKindLabel(st.kind)];
    if (st.status === 'error') metaBits.push(traceKindLabel('error'));
    head.append(el('span', 'kt-trace-detail-meta', metaBits.join(' · ')));
    detail.append(head);
    const detailText = [st.summary, st.error].filter(Boolean).join('\n') || t('이 단계에는 상세 내용이 없습니다.', 'No details for this step.');
    detail.append(el('p', '', detailText));
    const footer = el('div', 'kt-trace-detail-footer');
    const rawName = text(st.name).trim() || traceKindLabel(st.kind);
    const techBits = [st.kind === 'tool'
     ? t('도구 호출: ', 'Tool call: ') + clipText(rawName, 90)
     : t('원본 단계: ', 'Raw step: ') + clipText(rawName, 90)];
    if (st.startMs != null) techBits.push(t('시작 ' + Math.round(st.startMs) + 'ms', 'start ' + Math.round(st.startMs) + 'ms'));
    if (st.durMs != null) techBits.push(formatTraceDuration(st.durMs));
    if (st.tokensIn != null) techBits.push(t('입력 ', 'in ') + formatTraceTokens(st.tokensIn));
    if (st.tokensOut != null) techBits.push(t('출력 ', 'out ') + formatTraceTokens(st.tokensOut));
    if (st.cachedIn != null) techBits.push(t('캐시 ', 'cached ') + formatTraceTokens(st.cachedIn));
    if (st.costUsd != null) techBits.push(formatTraceCost(st.costUsd));
    footer.append(el('span', 'kt-trace-detail-tech', techBits.join(' · ')));
    detail.append(footer);
    gantt.append(detail);
   }
  });
  waterfall.append(gantt);
 }
 const legend = $('ktmTraceLegend');
 if (legend) {
  legend.replaceChildren();
  for (const kind of ['llm', 'tool', 'wait', 'handoff', 'error']) {
   const item = el('span', 'kt-trace-legend-item');
   item.append(el('span', 'kt-trace-legend-dot k-' + kind), el('span', '', traceKindLabel(kind)));
   legend.append(item);
  }
 }
}
function closeKtmTraceDialog(restoreFocus = true) {
 const dlg = $('ktmTraceDialog');
 if (!dlg || !dlg.open) return;
 if (!restoreFocus) ktmTraceState.suppressFocusRestore = true;
 dlg.close();
}
if ($('ktmTraceCloseBtn')) {
 $('ktmTraceCloseBtn').addEventListener('click', () => closeKtmTraceDialog(true));
}
if ($('ktmTraceDialog')) {
 $('ktmTraceDialog').addEventListener('click', ev => {
  if (ev.target === $('ktmTraceDialog')) closeKtmTraceDialog(true);
 });
 $('ktmTraceDialog').addEventListener('cancel', ev => {
  ev.preventDefault();
  closeKtmTraceDialog(true);
 });
 $('ktmTraceDialog').addEventListener('close', () => {
  const prev = ktmTraceState.returnFocus;
  const suppress = ktmTraceState.suppressFocusRestore;
  ktmTraceState.returnFocus = null;
  ktmTraceState.suppressFocusRestore = false;
  if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
   requestAnimationFrame(() => { try { prev.focus(); } catch {} });
  }
 });
}

// ---- i18n sync for static markup texts ----
function syncBotPanelTraceStaticLang() {
 const setNodeTxt = (id, ko, en) => { const n = $(id); if (n) n.textContent = t(ko, en); };
 const setNodeAria = (id, ko, en) => { const n = $(id); if (n) { n.setAttribute('aria-label', t(ko, en)); n.title = t(ko, en); } };
 const btn = $('ktmBotPanelBtn');
 if (btn) {
  const lbl = t('봇 관리 패널', 'Bot manager panel');
  btn.setAttribute('aria-label', lbl);
  btn.title = t('봇 관리 패널 (작업·예약·승인·원장)', 'Bot manager panel (work · schedules · approvals · ledger)');
 }
 const panel = $('ktmBotPanel');
 if (panel) panel.setAttribute('aria-label', t('봇 관리', 'Bot manager'));
 setNodeTxt('ktmWorkStepTitle', '업무 단계', 'Work Steps');
 setNodeAria('ktmWorkStepCloseBtn', '업무 단계 창 닫기', 'Close work steps dialog');
 setNodeTxt('ktmWorkStepTraceBtn', '트레이스 보기', 'View trace');
 const stepList = $('ktmWorkStepList');
 if (stepList) stepList.setAttribute('aria-label', t('업무 단계 목록', 'Work step list'));
 setNodeTxt('ktmTraceTitle', '트레이스', 'Trace');
 setNodeAria('ktmTraceCloseBtn', '트레이스 창 닫기', 'Close trace dialog');
 const stepDialog = $('ktmWorkStepDialog');
 if (stepDialog) stepDialog.setAttribute('aria-label', t('업무 단계 상세', 'Work step details'));
 const traceDialog = $('ktmTraceDialog');
 if (traceDialog) traceDialog.setAttribute('aria-label', t('트레이스 폭포수', 'Trace waterfall'));
}
syncBotPanelTraceStaticLang();
// --- Track 3: Muse-style Bot Inspector Panel, Work Step Modal, Trace Waterfall & Bubble Trace Bar (end) ---
