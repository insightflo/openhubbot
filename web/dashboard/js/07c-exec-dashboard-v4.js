// --- Executive Company Dashboard v4 (Issue #478 Stage B) ---
// Renders the CEO-approved 1440x900 1-screen shared-grid Executive Dashboard
// inside `#homeOverviewSpace` backed by `GET /api/executive-overview?window=...`.
// Preserves `#ovCardDecisions` & `.ov-item` / `.ov-item-act[data-ov-key^="ap:"]`
// contracts for Wave 1-4 tests, degrades gracefully if the endpoint is absent
// (e.g. static gateway test harness), and delegates all drilldowns & separated
// queues to `07d-exec-drilldown-queues.js`.

var execV4State = {
 window: '7d',
 focus: 'all',
 activityMode: 'org',
 data: null,
 loading: false,
 error: '',
 fallbackOnly: false,
 lastFetchedAt: 0,
 lastFetchWindow: '',
 fetchSeq: 0,
 inFlightPromise: null,
 lastRenderSig: '',
};

function execIsEn() {
 try { return String((document.documentElement || {}).lang || '').toLowerCase() === 'en'; } catch { return false; }
}
function execT(ko, en) { return execIsEn() ? en : ko; }
function execStr(v) { return v == null ? '' : String(v); }
function execNum(v) { const n = Number(v); return Number.isFinite(n) ? n : 0; }
function execEl(tag, cls, txt) {
 const node = document.createElement(tag);
 if (cls) node.className = cls;
 if (txt !== undefined && txt !== null) node.textContent = String(txt);
 return node;
}
function execCellBtn(cls, ariaLabel, key, cellTag, onClick) {
 const b = execEl('button', cls);
 b.type = 'button';
 if (key) b.dataset.execKey = key;
 if (cellTag) b.dataset.execCell = cellTag;
 if (ariaLabel) b.setAttribute('aria-label', ariaLabel);
 b.addEventListener('click', ev => onClick(ev.currentTarget));
 return b;
}

function execShortDateKst(iso) {
 const ms = Date.parse(execStr(iso));
 if (!Number.isFinite(ms)) return '';
 try {
  const parts = new Intl.DateTimeFormat('en-US', {
   timeZone: 'Asia/Seoul',
   month: 'numeric',
   day: 'numeric',
  }).formatToParts(new Date(ms));
  const m = (parts.find(p => p.type === 'month') || {}).value || '';
  const d = (parts.find(p => p.type === 'day') || {}).value || '';
  return m && d ? (m + '/' + d) : '';
 } catch {
  return execStr(iso).slice(5, 10);
 }
}

function execWindowLabel(win) {
 if (win === '24h') return execT('최근 24시간', 'Last 24h');
 if (win === '30d') return execT('최근 30일', 'Last 30d');
 return execT('최근 7일', 'Last 7d');
}

function execMeasureWindowLabel(win) {
 const w = execStr(win).toLowerCase();
 if (w === 'now') return execT('현재값', 'Current');
 if (w === 'day') return execT('1일', '1d');
 if (w === '7d') return execT('7일', '7d');
 if (w === '28d') return execT('28일', '28d');
 if (w === 'total') return execT('누적', 'Total');
 return win ? execStr(win) : execT('지표 기간', 'Measure window');
}

function execFormatNumber(val, unitLabel) {
 if (val === null || val === undefined || !Number.isFinite(Number(val))) return execT('미측정', 'Unmeasured');
 const numStr = Number(val).toLocaleString(execIsEn() ? 'en-US' : 'ko-KR');
 return unitLabel ? (numStr + execStr(unitLabel)) : numStr;
}

function execVisibleSidebarUnreadCount() {
 const badge = $('messengerUnread');
 if (!badge || badge.hidden) return 0;
 const n = parseInt(execStr(badge.textContent).replace(/[^\d]/g, ''), 10);
 return Number.isFinite(n) ? n : 0;
}

// Synthesize an honest fallback payload from the live SSE snapshot while
// `/api/executive-overview` is loading or unavailable (e.g., mock gateway server).
function execBuildFallbackOverviewFromSnapshot(snap, winKey) {
 const nowMs = Date.now(), win = winKey || execV4State.window || '7d';
 const allPeers = snap && Array.isArray(snap.peers) ? snap.peers : [];
 const bots = allPeers.filter(p => p && String(p.role || '').toLowerCase() !== 'human' && p.kind !== 'openbot-host' && p.kind !== 'host');
 const tasks = snap && Array.isArray(snap.tasks) ? snap.tasks : [];
 const approvals = snap && Array.isArray(snap.approvals) ? snap.approvals : [];
 const pendingApprovals = approvals.filter(a => a && String(a.status || 'pending').toLowerCase() === 'pending');

 let workingNow = 0, waitingNow = 0, idleNow = 0, offlineBots = 0;
 for (const b of bots) {
  const isOn = b.online === true || b.status === 'online';
  if (!isOn) offlineBots += 1;
  else if (b.activity === 'working' || (typeof peerActivity === 'function' && peerActivity(b).state === 'working')) workingNow += 1;
  else if (b.activity === 'waiting' || (typeof peerActivity === 'function' && peerActivity(b).state === 'waiting')) waitingNow += 1;
  else idleNow += 1;
 }

 let openCount = 0, inProgCount = 0, reviewCount = 0, queuedCount = 0, overdueCount = 0, doneCount = 0;
 for (const tk of tasks) {
  if (!tk) continue;
  if (tk.status === 'done') { doneCount += 1; continue; }
  openCount += 1;
  if (tk.status === 'in_progress') inProgCount += 1;
  else if (tk.status === 'review') reviewCount += 1;
  else queuedCount += 1;
  if (tk.due_at && Date.parse(tk.due_at) < nowMs) overdueCount += 1;
 }
 const totalTasks = openCount + doneCount;
 const completionPct = totalTasks > 0 ? Math.round((doneCount / totalTasks) * 1000) / 10 : null;

 const decisions = [
  ...pendingApprovals.map(ap => ({
   id: 'approval:' + ap.id, source_kind: 'approval', source_id: ap.id, category: 'approval',
   category_label: execT('승인 대기', 'Approval'), title: execStr(ap.title || ap.action || execT('승인 요청', 'Approval request')),
   detail: execStr(ap.summary || ap.reason || ''), due_at: null, room_id: ap.room_id || ap.source_room_id || null,
   task_id: null, bot_id: ap.requester_id || null, unit_id: null, action_label: execT('결정 ›', 'Decide ›'),
   action_target: '/api/approvals/' + ap.id, _approval: ap,
  })),
  ...tasks.filter(tk => tk && tk.status === 'review').map(tk => ({
   id: 'task_review:' + tk.id, source_kind: 'task_review', source_id: tk.id, category: 'review_due',
   category_label: execT('완료 검토', 'Needs review'), title: execStr(tk.title || ('#' + tk.id)),
   detail: execStr(tk.latest_update || tk.description || execT('완료 승인 대기 중', 'Waiting for review')),
   due_at: tk.due_at || null, room_id: tk.room_id || null, task_id: Number(tk.id),
   bot_id: Array.isArray(tk.assignees) && tk.assignees[0] ? tk.assignees[0] : null, unit_id: null,
   action_label: execT('확인 ›', 'Review ›'), action_target: '/api/tasks/' + tk.id,
  })),
 ];

 const orgRows = (bots.length > 0 || openCount > 0) ? [{
  id: null, name: execT('미배정', 'Unassigned'), unit_kind: 'unassigned',
  lead_summary: execT('조직에 연결되지 않은 봇/업무', 'Bots and tasks without an org unit'),
  bot_ids: bots.map(b => b.id), bot_count: bots.length, window_done: doneCount, window_planned: totalTasks,
  in_progress: inProgCount, review: reviewCount, overdue: overdueCount, blocked: 0,
  status_badge: 'unassigned', room_id: null, review_days: null,
 }] : [];

 const startIso = new Date(nowMs - (win === '24h' ? 86400000 : win === '30d' ? 30 * 86400000 : 7 * 86400000)).toISOString();
 const endIso = new Date(nowMs).toISOString();
 const rangeLabel = execShortDateKst(startIso) + '-' + execShortDateKst(endIso) + ' KST';
 const botQueuedTotal = bots.reduce((s, b) => s + execNum(b.undelivered_count), 0);

 return {
  ok: true, _fallback: true, window: win, range_start_iso: startIso, range_end_iso: endIso,
  range_label_kst: rangeLabel, snapshot_at: endIso, prior_comparison_available: false,
  kpis: {
   orgs: { total: 0, active: 0, paused: 0, has_unassigned_bots: bots.length > 0 },
   businesses: { total: 0, on_track: 0, warning: 0, unmeasured: 0, unclassified_count: 0 },
   tasks: { open: openCount, in_progress: inProgCount, review: reviewCount, queued: queuedCount, overdue: overdueCount, done_total: doneCount, done_in_window: doneCount, completion_rate_pct: completionPct },
   ceo_decisions: { total: decisions.length, approvals_pending: pendingApprovals.length, questions_open: 0, org_problems: reviewCount, operational_alerts: 0 },
   bots: { online: workingNow + waitingNow + idleNow, total: bots.length, offline: offlineBots, working_now: workingNow, waiting_now: waitingNow, idle_now: idleNow },
   queues: { human_unread_total: execVisibleSidebarUnreadCount(), human_action_total: 0, bot_delivery_total: botQueuedTotal, bot_online_stuck_total: 0, orphan_total: 0 },
  },
  orgs: orgRows, businesses: [],
  financial_summary: { revenue_cost_profit: { status: 'unlinked' }, customer_funnel: { status: 'by_goal_measure', count: 0 } },
  operations: {
   snapshot: { at: endIso, working_now_bots: workingNow, waiting_now_bots: waitingNow, idle_now_bots: idleNow, offline_bots: offlineBots, human_unread_total: execVisibleSidebarUnreadCount(), bot_delivery_total: botQueuedTotal, bot_online_stuck_total: 0, orphan_total: 0, next_schedules_count: snap && snap.schedules_summary ? execNum(snap.schedules_summary.pending) : 0, company_mode: 'off', missing_reviews_count: 0, missing_measures_count: 0, open_incidents_count: 0 },
   last_24h: { window_hours: 24, delayed_or_failed_count: 0, adapter_error_count: 0, delivery_rate_pct: null, delivery_total_24h: 0, delivery_delivered_24h: 0, company_tokens_7d: 0, company_tokens_budget_7d: 0, cost_budget: { status: 'unmeasured' }, verified_cycles_7d: { completed: 0, total: 0 } },
  },
  matrix: { businesses: [], rows: [], unlinked_summary: { missing_business_count: 0, missing_org_count: 0, missing_both_count: openCount, total_unlinked_active: openCount }, unlinked_tasks_count: openCount },
  decisions,
  activity_time: {
   window: win, range_start_iso: startIso, range_end_iso: endIso, range_label_kst: rangeLabel,
   has_history: false, coverage_pct: 0, utilization_pct: null, idle_pct: null,
   working_hours: 0, waiting_hours: 0, idle_hours: 0, offline_hours: 0, unknown_hours: 0,
   prior_comparison_available: false, prior_period: { available: false, coverage_pct: 0, utilization_pct: null, idle_pct: null, delta_utilization_pp: null },
   by_org: [],
   by_bot: bots.map(b => ({ peer_id: b.id, label: execStr(b.alias || b.display_name || b.id), org_id: null, org_name: execT('미배정', 'Unassigned'), eff_duration_ms: 0, working_ms: 0, waiting_ms: 0, idle_ms: 0, offline_ms: 0, unknown_ms: 0, online_observable_ms: 0, observable_ms: 0, coverage_pct: 0, utilization_pct: null, idle_pct: null, working_hours: 0, waiting_hours: 0, idle_hours: 0, offline_hours: 0, unknown_hours: 0, measured: false, prior_utilization_pct: null, utilization_delta_pp: null })),
   long_idle_bots: [],
  },
 };
}

function execActiveOverviewData() {
 if (execV4State.data && !execV4State.fallbackOnly) return execV4State.data;
 const snap = typeof displayed !== 'undefined' ? displayed : null;
 return execBuildFallbackOverviewFromSnapshot(snap, execV4State.window);
}

async function fetchExecutiveOverviewV4(opts) {
 const options = opts || {};
 const win = options.window || execV4State.window || '7d';
 if (typeof api !== 'function' || execV4State.fallbackOnly) return null;
 if (!options.force && execV4State.inFlightPromise && execV4State.lastFetchWindow === win) {
  return execV4State.inFlightPromise;
 }
 const now = Date.now();
 if (!options.force && execV4State.data && execV4State.lastFetchWindow === win && (now - execV4State.lastFetchedAt) < 1200) {
  return execV4State.data;
 }
 const seq = ++execV4State.fetchSeq;
 execV4State.loading = true;
 execV4State.lastFetchWindow = win;
 execV4State.error = '';
 const run = (async () => {
  try {
   const payload = await api('/api/executive-overview?window=' + encodeURIComponent(win));
   if (seq !== execV4State.fetchSeq) return null;
   if (payload && payload.ok) {
    execV4State.data = payload;
    execV4State.fallbackOnly = false;
    execV4State.lastFetchedAt = Date.now();
    execV4State.lastFetchWindow = win;
    execV4State.error = '';
    renderExecDashboardV4(true, { skipFetch: true });
    if (typeof renderExecDetailWorkspace === 'function' && typeof execDetailState !== 'undefined' && execDetailState && execDetailState.open) {
     renderExecDetailWorkspace();
    }
    return payload;
   }
   execV4State.error = execT('경영 대시보드 응답 형식이 올바르지 않습니다.', 'Invalid executive overview response.');
   renderExecDashboardV4(true, { skipFetch: true });
   return null;
  } catch (err) {
   if (seq !== execV4State.fetchSeq) return null;
   if (err && (err.status === 404 || err.status === 501)) {
    execV4State.fallbackOnly = true;
    execV4State.error = '';
   } else {
    execV4State.error = (err && err.message) ? String(err.message) : execT('경영 현황을 불러오지 못했습니다.', 'Could not load executive overview.');
   }
   renderExecDashboardV4(true, { skipFetch: true });
   return null;
  } finally {
   if (seq === execV4State.fetchSeq) {
    execV4State.loading = false;
    execV4State.inFlightPromise = null;
   }
  }
 })();
 execV4State.inFlightPromise = run;
 return run;
}

function refreshExecutiveOverviewV4(opts) {
 return fetchExecutiveOverviewV4({ ...(opts || {}), force: true });
}

function setExecV4Window(nextWindow) {
 const clean = nextWindow === '24h' || nextWindow === '30d' ? nextWindow : '7d';
 if (execV4State.window === clean && execV4State.lastFetchWindow === clean) return;
 execV4State.window = clean;
 execV4State.lastRenderSig = '';
 renderExecDashboardV4(true, { skipFetch: true });
 void fetchExecutiveOverviewV4({ window: clean, force: true });
}

function setExecV4Focus(nextFocus) {
 const valid = nextFocus === 'org' || nextFocus === 'business' || nextFocus === 'ops' ? nextFocus : 'all';
 if (execV4State.focus === valid) return;
 execV4State.focus = valid;
 execV4State.lastRenderSig = '';
 renderExecDashboardV4(true, { skipFetch: true });
}

function setExecV4ActivityMode(nextMode) {
 const valid = nextMode === 'bot' ? 'bot' : 'org';
 if (execV4State.activityMode === valid) return;
 execV4State.activityMode = valid;
 execV4State.lastRenderSig = '';
 renderExecDashboardV4(true, { skipFetch: true });
}

function execDrill(kind, payload, triggerEl) {
 if (typeof openExecDrilldown === 'function') {
  openExecDrilldown(kind, payload || {}, triggerEl || document.activeElement);
 }
}

function execOpenHumanQueue(opts, triggerEl) {
 if (typeof openExecHumanUnreadDrawer === 'function') {
  openExecHumanUnreadDrawer(opts || {}, triggerEl || document.activeElement);
 }
}

function execOpenBotQueue(opts, triggerEl) {
 if (typeof openExecBotDeliveryDrawer === 'function') {
  openExecBotDeliveryDrawer(opts || {}, triggerEl || document.activeElement);
 }
}

function execDecisionKey(dec) {
 if (!dec) return 'dec:unknown';
 if (dec.source_kind === 'approval') return 'ap:' + execStr(dec.source_id);
 if (dec.source_kind === 'task_review') return 'rev:' + execStr(dec.source_id);
 if (dec.source_kind === 'person_question') return 'q:' + execStr(dec.source_id);
 if (dec.source_kind === 'org_case') return 'org:' + execStr(dec.source_id);
 if (dec.source_kind === 'incident') return 'inc:' + execStr(dec.source_id);
 if (dec.source_kind === 'bot_degraded') return 'deg:' + execStr(dec.source_id);
 if (dec.source_kind === 'business_review') return 'biz:' + execStr(dec.source_id);
 return execStr(dec.id || 'dec');
}

function execDecisionTagTone(dec) {
 const cat = execStr(dec && dec.category);
 if (cat === 'approval' || cat === 'ops_failure') return 'is-red';
 if (cat === 'blocked' || cat === 'business_impact') return 'is-amber';
 return '';
}

function execDecisionActionLabel(dec) {
 const sk = execStr(dec && dec.source_kind);
 if (sk === 'approval') return execT('결정 ›', 'Decide ›');
 if (sk === 'bot_degraded' || sk === 'incident') return execT('점검 ›', 'Inspect ›');
 if (sk === 'person_question' || sk === 'org_case' || sk === 'task_review') return execT('확인 ›', 'Review ›');
 if (sk === 'business_review') return execT('열기 ›', 'Open ›');
 return execStr(dec && dec.action_label) || execT('열기 ›', 'Open ›');
}

function execOrgStatusTag(org) {
 const st = execStr(org && org.status_badge);
 if (st === 'blocked') return { cls: 'is-red', text: execT('막힘 ' + Math.max(1, execNum(org.blocked)), 'Blocked ' + Math.max(1, execNum(org.blocked))) };
 if (st === 'delayed') return { cls: 'is-amber', text: execT('지연 ' + Math.max(1, execNum(org.overdue)), 'Delayed ' + Math.max(1, execNum(org.overdue))) };
 if (st === 'waiting') return { cls: 'is-amber', text: execT('대기 ' + Math.max(1, execNum(org.review)), 'Review ' + Math.max(1, execNum(org.review))) };
 if (st === 'unassigned') return { cls: '', text: execT('미배정', 'Unassigned') };
 return { cls: 'is-teal', text: execT('정상', 'On track') };
}

function execBizStatusTag(biz) {
 const st = execStr(biz && biz.status);
 if (st === 'on_track') return { cls: 'is-teal', text: execT('정상', 'On track') };
 if (st === 'warning') return { cls: 'is-amber', text: execT('주의', 'Warning') };
 if (st === 'draft') return { cls: '', text: execT('초안', 'Draft') };
 return { cls: '', text: execT('미측정', 'Unmeasured') };
}

function execBuildHeader(data) {
 const head = execEl('header', 'exec-head');
 const left = execEl('div', 'exec-head-left');
 const title = execEl('h1', 'exec-title', execT('회사 운영 현황', 'Company Operations'));
 const rangeStr = execStr(data.range_label_kst).replace(/\u2014/g, '-');
 const priorPart = data.prior_comparison_available
  ? (' · ' + execT('직전 기간 비교 가능', 'vs prior period'))
  : '';
 const subtitle = execEl('span', 'exec-subtitle', rangeStr + ' · ' + execWindowLabel(data.window || execV4State.window) + priorPart);
 left.append(title, subtitle);

 const right = execEl('div', 'exec-head-right');

 // Focus switcher: 전사 | 조직 | 사업 | 운영
 const focusGroup = execEl('div', 'exec-seg');
 focusGroup.id = 'execFocusSwitcher';
 focusGroup.setAttribute('role', 'group');
 focusGroup.setAttribute('aria-label', execT('관점 전환', 'Focus view'));
 const focusOpts = [
  ['all', execT('전사', 'Company')],
  ['org', execT('조직', 'Org')],
  ['business', execT('사업', 'Business')],
  ['ops', execT('운영', 'Ops')],
 ];
 for (const [id, label] of focusOpts) {
  const btn = execEl('button', 'exec-seg-btn', label);
  btn.type = 'button';
  btn.dataset.execFocus = id;
  btn.dataset.execKey = 'focus:' + id;
  btn.setAttribute('aria-pressed', String(execV4State.focus === id));
  btn.addEventListener('click', () => setExecV4Focus(id));
  focusGroup.append(btn);
 }

 // Period switcher: 24시간 | 최근 7일 | 30일
 const periodGroup = execEl('div', 'exec-seg');
 periodGroup.id = 'execPeriodSwitcher';
 periodGroup.setAttribute('role', 'group');
 periodGroup.setAttribute('aria-label', execT('조회 기간 선택', 'Period switcher'));
 const periodOpts = [
  ['24h', execT('24시간', '24h')],
  ['7d', execT('최근 7일', '7d')],
  ['30d', execT('30일', '30d')],
 ];
 for (const [id, label] of periodOpts) {
  const btn = execEl('button', 'exec-seg-btn', label);
  btn.type = 'button';
  btn.dataset.execWindow = id;
  btn.dataset.execKey = 'win:' + id;
  btn.setAttribute('aria-pressed', String(execV4State.window === id));
  btn.addEventListener('click', () => setExecV4Window(id));
  periodGroup.append(btn);
 }

 right.append(focusGroup, periodGroup);
 head.append(left, right);
 return head;
}

function execBuildKpiStrip(data) {
 const k = data.kpis || {};
 const orgs = k.orgs || {};
 const biz = k.businesses || {};
 const tasks = k.tasks || {};
 const decs = k.ceo_decisions || {};
 const bots = k.bots || {};
 const queues = k.queues || {};

 const strip = execEl('div', 'exec-kpi-strip');
 strip.id = 'execKpiStrip';
 strip.setAttribute('role', 'region');
 strip.setAttribute('aria-label', execT('전사 핵심 지표', 'Executive KPIs'));

 const makeTile = (cfg) => {
  const btn = execEl('button', 'exec-kpi-tile' + (cfg.tileTone ? ' ' + cfg.tileTone : ''));
  btn.type = 'button';
  btn.id = cfg.id;
  btn.dataset.execKey = cfg.id;
  btn.setAttribute('aria-label', cfg.ariaLabel);
  btn.append(execEl('span', 'exec-kpi-lbl', cfg.label));
  const valRow = execEl('strong', 'exec-kpi-val' + (cfg.valTone ? ' ' + cfg.valTone : ''));
  valRow.append(document.createTextNode(cfg.value));
  if (cfg.unit) valRow.append(execEl('span', 'exec-kpi-unit', cfg.unit));
  btn.append(valRow, execEl('small', 'exec-kpi-sub', cfg.sub));
  btn.addEventListener('click', ev => cfg.onClick(ev.currentTarget));
  return btn;
 };

 const orgTotal = execNum(orgs.total);
 const orgSub = orgTotal > 0
  ? execT('활동 조직 ' + execNum(orgs.active) + ' · 보류 ' + execNum(orgs.paused), 'Active ' + execNum(orgs.active) + ' · Paused ' + execNum(orgs.paused))
  : execT('조직 미등록 · 미배정 확인', 'No orgs registered');

 const bizTotal = execNum(biz.total);
 const bizSub = bizTotal > 0
  ? execT('정상 ' + execNum(biz.on_track) + ' · 주의 ' + execNum(biz.warning) + ' · 미측정 ' + execNum(biz.unmeasured), 'On track ' + execNum(biz.on_track) + ' · Warn ' + execNum(biz.warning) + ' · Unmeasured ' + execNum(biz.unmeasured))
  : execT('사업 목표 미등록', 'No business goals');

 const compRate = tasks.completion_rate_pct;
 const compStr = compRate === null || compRate === undefined ? execT('미측정', 'N/A') : String(Math.round(Number(compRate)));
 const compUnit = compRate === null || compRate === undefined ? '' : '%';
 const taskSub = execT(
  '진행 ' + execNum(tasks.in_progress) + ' · 검토 ' + execNum(tasks.review) + (execNum(tasks.overdue) > 0 ? ' · 지연 ' + execNum(tasks.overdue) : ''),
  'Active ' + execNum(tasks.in_progress) + ' · Review ' + execNum(tasks.review) + (execNum(tasks.overdue) > 0 ? ' · Overdue ' + execNum(tasks.overdue) : ''),
 );

 const decTotal = execNum(decs.total);
 const decSub = decTotal > 0
  ? execT('승인 ' + execNum(decs.approvals_pending) + ' · 확인/장애 ' + (decTotal - execNum(decs.approvals_pending)), 'Approvals ' + execNum(decs.approvals_pending) + ' · Other ' + (decTotal - execNum(decs.approvals_pending)))
  : execT('승인·결정·막힘 통합 큐', 'Unified decision queue');

 const botOnline = execNum(bots.online);
 const botTotal = execNum(bots.total);
 const botSub = execT('온라인 / 전체 · 오프라인 ' + execNum(bots.offline), 'Online / Total · Offline ' + execNum(bots.offline));

 const humanTotal = execNum(queues.human_unread_total);
 const humanSub = execT('사람 대상 미확인 · 봇 큐 분리', 'Human unread · bot queue split');

 strip.append(
  makeTile({
   id: 'execKpiOrgs',
   label: execT('조직 · 활동', 'Orgs · Activity'),
   value: String(orgTotal),
   unit: execT('개 조직', 'orgs'),
   sub: orgSub,
   ariaLabel: execT('조직 활동 상세 열기: ' + orgTotal + '개 조직', 'Open org details: ' + orgTotal + ' orgs'),
   onClick: trigger => execDrill('kpi_orgs', { title: execT('조직별 실행 현황', 'Organization Execution') }, trigger),
  }),
  makeTile({
   id: 'execKpiBusinesses',
   label: execT('사업 · 목표', 'Business · Goals'),
   value: String(bizTotal),
   unit: execT('개 사업', 'units'),
   sub: bizSub,
   valTone: execNum(biz.warning) > 0 ? 'is-warn' : '',
   ariaLabel: execT('사업 목표 상세 열기: ' + bizTotal + '개 사업', 'Open business details: ' + bizTotal + ' businesses'),
   onClick: trigger => execDrill('kpi_businesses', { title: execT('사업 포트폴리오 상세', 'Business Portfolio Details') }, trigger),
  }),
  makeTile({
   id: 'execKpiTasks',
   label: execT('업무 · 전체', 'Tasks · Overall'),
   value: compStr,
   unit: compUnit,
   sub: taskSub,
   valTone: execNum(tasks.overdue) > 0 ? 'is-warn' : '',
   ariaLabel: execT('업무 현황 상세 열기: 완료율 ' + compStr + compUnit, 'Open task breakdown'),
   onClick: trigger => execDrill('kpi_tasks', { title: execT('업무 현황 상세', 'Task Breakdown') }, trigger),
  }),
  makeTile({
   id: 'execKpiDecisions',
   label: execT('CEO 현재 결정 대기', 'CEO Pending Decisions'),
   value: String(decTotal),
   unit: execT('건', ''),
   sub: decSub,
   tileTone: decTotal > 0 ? 'is-warn' : '',
   valTone: decTotal > 0 ? 'is-warn' : '',
   ariaLabel: execT('CEO 결정 대기 ' + decTotal + '건 상세 열기', 'Open ' + decTotal + ' pending CEO decisions'),
   onClick: trigger => execDrill('kpi_decisions', { title: execT('대표님이 지금 결정할 일', 'CEO Decisions Needed') }, trigger),
  }),
  makeTile({
   id: 'execKpiBots',
   label: execT('봇 · 현재 실행 상태', 'Bots · Live Status'),
   value: String(botOnline),
   unit: '/ ' + botTotal,
   sub: botSub,
   valTone: botOnline > 0 ? 'is-teal' : '',
   ariaLabel: execT('봇 실행 상태 상세 열기: 온라인 ' + botOnline + ' / 전체 ' + botTotal, 'Open bot status details'),
   onClick: trigger => execDrill('kpi_bots', { title: execT('봇 실행 상태 · 활동 시간', 'Bot Execution & Activity') }, trigger),
  }),
  makeTile({
   id: 'execKpiHumanUnread',
   label: execT('운영 · 현재 확인 대기', 'Ops · Human Unread'),
   value: String(humanTotal),
   unit: execT('건', ''),
   sub: humanSub,
   tileTone: humanTotal > 0 ? 'is-warn' : '',
   valTone: humanTotal > 0 ? 'is-warn' : '',
   ariaLabel: execT('사람 대상 미확인 큐 열기: ' + humanTotal + '건', 'Open human unread queue: ' + humanTotal),
   onClick: trigger => execOpenHumanQueue({}, trigger),
  }),
 );

 return strip;
}

function execBuildOrgPanel(data, expanded) {
 const panel = execEl('section', 'exec-panel');
 panel.id = 'execPanelOrg';
 panel.setAttribute('aria-labelledby', 'execPanelOrgTitle');

 const head = execEl('div', 'exec-panel-head');
 const title = execEl('h2', 'exec-panel-title');
 title.id = 'execPanelOrgTitle';
 title.append(execEl('span', 'exec-kicker', execT('01 조직', '01 Org')), document.createTextNode(execT('조직별 실행력', 'Org Execution')));
 const detailBtn = execEl('button', 'exec-mini-btn', expanded ? execT('전사로 돌아가기', 'Back to All') : execT('조직 상세 ›', 'Org Detail ›'));
 detailBtn.type = 'button';
 detailBtn.dataset.execKey = 'panel-org-detail';
 detailBtn.addEventListener('click', ev => {
  if (expanded) setExecV4Focus('all');
  else execDrill('kpi_orgs', { title: execT('조직별 실행 현황', 'Organization Execution') }, ev.currentTarget);
 });
 head.append(title, detailBtn);

 const hint = execEl('div', 'exec-panel-hint', execT('누가 무슨 일을 맡고 있고, 어느 팀의 일이 막혀 있는가?', 'Who owns what, and which team is blocked?'));
 const body = execEl('div', 'exec-panel-body');
 const orgs = Array.isArray(data.orgs) ? data.orgs : [];

 if (!orgs.length) {
  const empty = execEl('div', 'exec-empty-box');
  empty.append(execEl('p', 'exec-empty-msg', execT('등록된 조직이나 미배정 업무가 아직 없습니다. 조직을 등록하면 팀별 실행력을 자동 집계합니다.', 'No org units or unassigned work yet. Register an org unit to track execution.')));
  const cta = execEl('button', 'exec-cta-btn', execT('조직 · 목표 등록 열기', 'Set up Org Units'));
  cta.type = 'button';
  cta.addEventListener('click', () => {
   if (typeof execOpenCompanyUnitEditor === 'function') execOpenCompanyUnitEditor(null);
  });
  empty.append(cta);
  body.append(empty);
 } else {
  const scroll = execEl('div', 'exec-table-scroll');
  const table = execEl('table', 'exec-table');
  const winTag = data.window === '24h' ? '24h' : data.window === '30d' ? '30일' : '7일';
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  const cols = [
   [execT('조직 / 핵심 책임', 'Org / Lead'), '33%'],
   [execT('봇', 'Bots'), '11%'],
   [execT(winTag + ' 완료/계획', winTag + ' Done/Plan'), '24%'],
   [execT('진행/검토', 'Act/Rev'), '15%'],
   [execT('상태', 'Status'), '17%'],
  ];
  for (const [lbl, w] of cols) {
   const th = execEl('th', '', lbl);
   th.style.width = w;
   hr.append(th);
  }
  thead.append(hr);
  const tbody = document.createElement('tbody');
  const rowsToShow = expanded ? orgs : orgs.slice(0, 6);
  for (const org of rowsToShow) {
   const tr = document.createElement('tr');
   const orgKey = org.id == null ? 'unassigned' : String(org.id);
   const tdName = document.createElement('td');
   const nameBtn = execCellBtn('exec-row-btn', org.name + ' ' + execT('조직 상세 보기', 'open org details'), 'org-row:' + orgKey, 'org-name', trig => execDrill('org_detail', { org }, trig));
   nameBtn.append(execEl('span', 'exec-cell-title', org.name), execEl('span', 'exec-cell-sub', org.lead_summary || execT('담당 리드 미지정', 'No lead assigned')));
   tdName.append(nameBtn);

   const tdBots = document.createElement('td');
   const botBtn = execCellBtn('exec-cell-btn exec-cell-btn--num exec-num', org.name + ' ' + execT('소속 봇 ' + execNum(org.bot_count) + '개 보기', 'open ' + execNum(org.bot_count) + ' bots'), 'org-bots:' + orgKey, 'org-bots', trig => execDrill('org_detail', { org, focusSection: 'bots' }, trig));
   botBtn.textContent = String(execNum(org.bot_count));
   tdBots.append(botBtn);

   const tdDone = document.createElement('td');
   const done = execNum(org.window_done), planned = execNum(org.window_planned);
   const pct = planned > 0 ? Math.min(100, Math.round((done / planned) * 100)) : 0;
   const doneFilter = done > 0 ? 'done_window' : 'all';
   const doneBtn = execCellBtn('exec-cell-btn exec-cell-btn--block', org.name + ' ' + execT(winTag + ' 완료 ' + done + '건 / 계획 ' + planned + '건 보기', winTag + ' done ' + done + ' / plan ' + planned), 'org-done:' + orgKey, 'org-done', trig => execDrill('org_detail', { org, initialTaskFilter: doneFilter, focusSection: 'tasks' }, trig));
   doneBtn.dataset.execFilter = doneFilter;
   doneBtn.append(execEl('span', 'exec-num', done + ' / ' + planned));
   const prog = execEl('div', 'exec-progress');
   const fill = execEl('i', 'exec-progress-fill' + (org.status_badge === 'delayed' || org.status_badge === 'blocked' ? ' is-warn' : ''));
   fill.style.width = pct + '%';
   prog.append(fill);
   doneBtn.append(prog);
   tdDone.append(doneBtn);

   const tdAct = document.createElement('td');
   const pair = execEl('div', 'exec-cell-pair');
   const inProgBtn = execCellBtn('exec-cell-pill exec-num', org.name + ' ' + execT('진행 중 업무 ' + execNum(org.in_progress) + '건 보기', 'in-progress tasks (' + execNum(org.in_progress) + ')'), 'org-inprog:' + orgKey, 'org-in-progress', trig => execDrill('org_detail', { org, initialTaskFilter: 'in_progress', focusSection: 'tasks' }, trig));
   inProgBtn.textContent = String(execNum(org.in_progress));
   const sep = execEl('span', 'exec-cell-sep', '/');
   sep.setAttribute('aria-hidden', 'true');
   const revBtn = execCellBtn('exec-cell-pill exec-num', org.name + ' ' + execT('검토 대기 업무 ' + execNum(org.review) + '건 보기', 'review tasks (' + execNum(org.review) + ')'), 'org-review:' + orgKey, 'org-review', trig => execDrill('org_detail', { org, initialTaskFilter: 'review', focusSection: 'tasks' }, trig));
   revBtn.textContent = String(execNum(org.review));
   pair.append(inProgBtn, sep, revBtn);
   tdAct.append(pair);

   const tdSt = document.createElement('td');
   const stInfo = execOrgStatusTag(org);
   const stFilter = org.status_badge === 'delayed' ? 'overdue' : org.status_badge === 'waiting' ? 'review' : (org.status_badge === 'blocked' && execNum(org.overdue) > 0 ? 'overdue' : 'all');
   const stBtn = execCellBtn('exec-tag exec-tag-btn' + (stInfo.cls ? ' ' + stInfo.cls : ''), org.name + ' ' + execT('상태 ' + stInfo.text + ' 원인 및 조치 보기', 'status ' + stInfo.text + ' cause & action'), 'org-status:' + orgKey, 'org-status', trig => execDrill('org_detail', { org, initialTaskFilter: stFilter, focusSection: 'status' }, trig));
   stBtn.textContent = stInfo.text;
   tdSt.append(stBtn);

   tr.append(tdName, tdBots, tdDone, tdAct, tdSt);
   tbody.append(tr);
  }
  table.append(thead, tbody);
  scroll.append(table);
  body.append(scroll);
 }

 const foot = execEl('div', 'exec-panel-foot', execT('조직 목표·책임자·주간 검토일·업무 연결 → 조직 클릭으로 상세 확인. 미배정 업무/봇은 별도 표시.', 'Click any org row for roles, bots, and filtered tasks. Unassigned bots/tasks are kept separate.'));
 panel.append(head, hint, body, foot);
 return panel;
}

function execBuildBusinessPanel(data, expanded) {
 const panel = execEl('section', 'exec-panel');
 panel.id = 'execPanelBusiness';
 panel.setAttribute('aria-labelledby', 'execPanelBusinessTitle');

 const head = execEl('div', 'exec-panel-head');
 const title = execEl('h2', 'exec-panel-title');
 title.id = 'execPanelBusinessTitle';
 title.append(execEl('span', 'exec-kicker', execT('02 사업', '02 Biz')), document.createTextNode(execT('사업 포트폴리오 · 성과', 'Business Portfolio')));
 const detailBtn = execEl('button', 'exec-mini-btn', expanded ? execT('전사로 돌아가기', 'Back to All') : execT('사업 상세 ›', 'Biz Detail ›'));
 detailBtn.type = 'button';
 detailBtn.dataset.execKey = 'panel-biz-detail';
 detailBtn.addEventListener('click', ev => {
  if (expanded) setExecV4Focus('all');
  else execDrill('kpi_businesses', { title: execT('사업 포트폴리오 상세', 'Business Portfolio Details') }, ev.currentTarget);
 });
 head.append(title, detailBtn);

 const hint = execEl('div', 'exec-panel-hint', execT('사업마다 성과지표와 목표가 다름. 실제 결과 ≠ 작업량.', 'Each business has its own outcome metric. Actual outcome ≠ task count.'));
 const body = execEl('div', 'exec-panel-body');
 const businesses = Array.isArray(data.businesses) ? data.businesses : [];

 if (!businesses.length) {
  const empty = execEl('div', 'exec-empty-box');
  empty.append(execEl('p', 'exec-empty-msg', execT('등록된 사업 목표가 아직 없습니다. 사업 단위와 결과 지표를 등록하면 실제 성과와 작업 단계를 분리 추적합니다.', 'No business units registered yet. Add a business unit and outcome measure to track results.')));
  const cta = execEl('button', 'exec-cta-btn', execT('사업 · 결과 지표 등록', 'Add Business Goal'));
  cta.type = 'button';
  cta.addEventListener('click', () => {
   if (typeof execOpenCompanyUnitEditor === 'function') execOpenCompanyUnitEditor(null);
  });
  empty.append(cta);
  body.append(empty);
 } else {
  const scroll = execEl('div', 'exec-table-scroll');
  const table = execEl('table', 'exec-table');
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  const cols = [
   [execT('사업 / 목표', 'Business / Goal'), '29%'],
   [execT('실제 결과 vs 목표', 'Result vs Target'), '28%'],
   [execT('작업 단계', 'Work Steps'), '18%'],
   [execT('기한', 'Due'), '13%'],
   [execT('상태', 'Status'), '12%'],
  ];
  for (const [lbl, w] of cols) {
   const th = execEl('th', '', lbl);
   th.style.width = w;
   hr.append(th);
  }
  thead.append(hr);
  const tbody = document.createElement('tbody');
  const rowsToShow = expanded ? businesses : businesses.slice(0, 4);
  for (const biz of rowsToShow) {
   const tr = document.createElement('tr');
   const tdName = document.createElement('td');
   const nameBtn = execCellBtn('exec-row-btn', biz.name + ' ' + execT('사업 상세 보기', 'open business details'), 'biz-row:' + biz.id, 'biz-name', trig => execDrill('business_detail', { business: biz }, trig));
   nameBtn.append(execEl('span', 'exec-cell-title', biz.name), execEl('span', 'exec-cell-sub', biz.measure_name || biz.goal || execT('목표 미입력', 'No goal text')));
   tdName.append(nameBtn);

   const tdRes = document.createElement('td');
   const hasVal = biz.current_value !== null && biz.current_value !== undefined;
   const hasTarget = biz.target_value !== null && biz.target_value !== undefined;
   const valText = hasVal
    ? (execFormatNumber(biz.current_value, biz.unit_label) + (hasTarget ? ' / ' + execFormatNumber(biz.target_value, biz.unit_label) : ''))
    : (execT('미측정', 'Unmeasured') + (hasTarget ? ' / ' + execFormatNumber(biz.target_value, biz.unit_label) : ''));
   const resBtn = execCellBtn('exec-cell-btn exec-cell-btn--block', biz.name + ' ' + execT('실제 결과 ' + valText + ' 측정 증빙 보기', 'result ' + valText + ' evidence'), 'biz-result:' + biz.id, 'biz-result', trig => execDrill('business_detail', { business: biz, focusSection: 'measures' }, trig));
   resBtn.append(execEl('span', 'exec-num', valText));
   if (hasVal && hasTarget && Number(biz.target_value) > 0) {
    const prog = execEl('div', 'exec-progress');
    const fill = execEl('i', 'exec-progress-fill' + (biz.status === 'warning' ? ' is-warn' : ''));
    fill.style.width = Math.min(100, Math.max(0, Math.round((Number(biz.current_value) / Number(biz.target_value)) * 100))) + '%';
    prog.append(fill);
    resBtn.append(prog);
   }
   const nativeWin = biz.measure_window ? execMeasureWindowLabel(biz.measure_window) : '';
   const readStr = biz.read_at ? (execT('측정 ', 'Read ') + execShortDateKst(biz.read_at)) : (biz.unmeasured_reason || execT('측정 증빙 없음', 'No reading yet'));
   resBtn.append(execEl('span', 'exec-cell-sub', [nativeWin, readStr].filter(Boolean).join(' · ')));
   tdRes.append(resBtn);

   const tdSteps = document.createElement('td');
   const steps = biz.task_steps || {};
   const stepsLinked = Boolean(steps.linked && execNum(steps.total) > 0);
   const stepsAria = stepsLinked
    ? (biz.name + ' ' + execT('연결 작업 단계 ' + execNum(steps.done) + '/' + execNum(steps.total) + ' 보기', 'linked steps ' + execNum(steps.done) + '/' + execNum(steps.total)))
    : (biz.name + ' ' + execT('작업 단계 미연결 · 연결 보기', 'unlinked work steps'));
   const stepsBtn = execCellBtn('exec-cell-btn exec-cell-btn--block', stepsAria, 'biz-steps:' + biz.id, 'biz-steps', trig => execDrill('business_detail', { business: biz, focusSection: 'steps' }, trig));
   if (stepsLinked) {
    const sd = execNum(steps.done), st = execNum(steps.total);
    stepsBtn.append(execEl('span', 'exec-num', sd + ' / ' + st));
    const prog = execEl('div', 'exec-progress');
    const fill = execEl('i', 'exec-progress-fill is-step');
    fill.style.width = Math.min(100, Math.round((sd / st) * 100)) + '%';
    prog.append(fill);
    stepsBtn.append(prog);
   } else {
    stepsBtn.append(execEl('span', 'exec-num', execT('미연결', 'Unlinked')), execEl('span', 'exec-cell-sub', execT('작업 연결 필요', 'Link tasks')));
   }
   tdSteps.append(stepsBtn);

   const tdDue = document.createElement('td');
   const dueTxt = execShortDateKst(biz.target_by || biz.review_at) || '-';
   const dueBtn = execCellBtn('exec-cell-btn exec-cell-btn--block', biz.name + ' ' + execT('기한 및 평가 일정 ' + dueTxt + ' 보기', 'due & review schedule ' + dueTxt), 'biz-due:' + biz.id, 'biz-due', trig => execDrill('business_detail', { business: biz, focusSection: 'schedule' }, trig));
   dueBtn.append(execEl('span', 'exec-num', dueTxt));
   if (biz.review_at) dueBtn.append(execEl('span', 'exec-cell-sub', execT('차기 리뷰', 'Review')));
   tdDue.append(dueBtn);

   const tdSt = document.createElement('td');
   const stInfo = execBizStatusTag(biz);
   const stBtn = execCellBtn('exec-tag exec-tag-btn' + (stInfo.cls ? ' ' + stInfo.cls : ''), biz.name + ' ' + execT('상태 ' + stInfo.text + ' 원인 및 조치 보기', 'status ' + stInfo.text + ' reason & action'), 'biz-status:' + biz.id, 'biz-status', trig => execDrill('business_detail', { business: biz, focusSection: 'status' }, trig));
   stBtn.textContent = stInfo.text;
   tdSt.append(stBtn);

   tr.append(tdName, tdRes, tdSteps, tdDue, tdSt);
   tbody.append(tr);
  }
  table.append(thead, tbody);
  scroll.append(table);
  body.append(scroll);
 }

 const fin = data.financial_summary || {};
 const finBox = execEl('div', 'exec-fin-box');
 finBox.append(execEl('div', 'exec-fin-title', execT('재무·시장 지표 (사업별 등록 시)', 'Financial & Market Metrics')));
 const finBtn1 = execEl('button', 'exec-ops-line');
 finBtn1.type = 'button';
 finBtn1.append(execEl('span', '', execT('매출 / 비용 / 손익', 'Revenue / Cost / PnL')), execEl('span', 'exec-tag', execT('미연결', 'Unlinked')));
 finBtn1.addEventListener('click', ev => execDrill('kpi_businesses', { title: execT('재무·시장 지표 연결 상태', 'Financial Metrics Status'), focusUnlinked: true }, ev.currentTarget));
 const finBtn2 = execEl('button', 'exec-ops-line');
 finBtn2.type = 'button';
 const funnelCnt = execNum(fin.customer_funnel && fin.customer_funnel.count);
 finBtn2.append(execEl('span', '', execT('고객·유입·전환', 'Customer · Funnel')), execEl('span', 'exec-tag', funnelCnt > 0 ? execT('목표별 측정 (' + funnelCnt + ')', 'By goal (' + funnelCnt + ')') : execT('목표별 측정', 'By goal')));
 finBtn2.addEventListener('click', ev => execDrill('kpi_businesses', { title: execT('사업별 목표·전환 지표', 'Goal & Funnel Measures') }, ev.currentTarget));
 finBox.append(finBtn1, finBtn2);
 body.append(finBox);

 const foot = execEl('div', 'exec-panel-foot', execT('결과 지표의 자체 기간·출처·측정 시점을 보존하며, 방향이 다른 지표를 단일 %로 합산하지 않습니다.', 'Preserves each measure native window and reading timestamp without blending incompatible metrics.'));
 panel.append(head, hint, body, foot);
 return panel;
}

function execBuildOpsPanel(data, expanded) {
 const panel = execEl('section', 'exec-panel');
 panel.id = 'execPanelOps';
 panel.setAttribute('aria-labelledby', 'execPanelOpsTitle');

 const ops = data.operations || {};
 const snap = ops.snapshot || {};
 const l24 = ops.last_24h || {};

 const head = execEl('div', 'exec-panel-head');
 const title = execEl('h2', 'exec-panel-title');
 title.id = 'execPanelOpsTitle';
 title.append(execEl('span', 'exec-kicker', execT('03 운영', '03 Ops')), document.createTextNode(execT('시스템 · 업무 연속성', 'Operations & Continuity')));
 const detailBtn = execEl('button', 'exec-mini-btn', expanded ? execT('전사로 돌아가기', 'Back to All') : execT('운영 상세 ›', 'Ops Detail ›'));
 detailBtn.type = 'button';
 detailBtn.dataset.execKey = 'panel-ops-detail';
 detailBtn.addEventListener('click', ev => {
  if (expanded) setExecV4Focus('all');
  else execDrill('ops_detail', { title: execT('시스템 · 업무 연속성 상세', 'Operations Detail') }, ev.currentTarget);
 });
 head.append(title, detailBtn);

 const hint = execEl('div', 'exec-panel-hint', execT('현재 스냅샷 + 최근 24시간 운영 지표 (상단 기간과 분리).', 'Live snapshot + rolling 24h metrics (separate from top period).'));
 const body = execEl('div', 'exec-panel-body');

 const miniGrid = execEl('div', 'exec-ops-mini-grid');

 const makeMini = (cfg) => {
  const btn = execEl('button', 'exec-ops-mini' + (cfg.boxTone ? ' ' + cfg.boxTone : ''));
  btn.type = 'button';
  btn.id = cfg.id;
  btn.dataset.execKey = cfg.id;
  btn.setAttribute('aria-label', cfg.ariaLabel);
  btn.append(
   execEl('span', 'exec-ops-mini-lbl', cfg.label),
   execEl('strong', 'exec-ops-mini-val' + (cfg.valTone ? ' ' + cfg.valTone : ''), cfg.value),
   execEl('span', 'exec-ops-mini-sub', cfg.sub),
  );
  btn.addEventListener('click', ev => cfg.onClick(ev.currentTarget));
  return btn;
 };

 const workingNow = execNum(snap.working_now_bots);
 const delayed24h = execNum(l24.delayed_or_failed_count);
 const humanTotal = execNum(snap.human_unread_total);
 const sidebarVisible = execVisibleSidebarUnreadCount();
 const humanSub = sidebarVisible !== humanTotal
  ? execT('사이드바 표시 ' + sidebarVisible + '건 · 서버 전체 기준', 'Sidebar ' + sidebarVisible + ' · server-wide')
  : execT('사람 대상 미확인 · 클릭해 정리', 'Human unread · click to review');
 const botTotal = execNum(snap.bot_delivery_total);
 const botSub = execT('온라인 정체 ' + execNum(snap.bot_online_stuck_total) + ' · 사람·고아 제외', 'Online stuck ' + execNum(snap.bot_online_stuck_total) + ' · bots only');

 miniGrid.append(
  makeMini({
   id: 'execOpsWorkingNow',
   label: execT('온라인 중 실제 실행', 'Working Now'),
   value: workingNow + execT(' 봇', ' bots'),
   sub: execT('대기 ' + execNum(snap.waiting_now_bots) + ' · 유휴 ' + execNum(snap.idle_now_bots), 'Wait ' + execNum(snap.waiting_now_bots) + ' · Idle ' + execNum(snap.idle_now_bots)),
   ariaLabel: execT('현재 작업 중인 봇 상세 열기', 'Open working bots detail'),
   onClick: trigger => execDrill('kpi_bots', { title: execT('실시간 봇 실행 상태', 'Live Bot Execution') }, trigger),
  }),
  makeMini({
   id: 'execOpsDelayed24h',
   label: execT('24h 지연 / 실패', '24h Delayed / Failed'),
   value: delayed24h + execT(' 건', ''),
   sub: execT('일정 지연·보류·스킵 원인', 'Schedule delays & skips'),
   boxTone: delayed24h > 0 ? 'is-danger' : '',
   valTone: delayed24h > 0 ? 'is-danger' : '',
   ariaLabel: execT('24시간 지연 및 실패 상세 열기', 'Open 24h delays and failures'),
   onClick: trigger => execDrill('ops_failures', { title: execT('24시간 지연 · 실패 · 장애', '24h Delays & Failures') }, trigger),
  }),
  makeMini({
   id: 'execOpsHumanUnread',
   label: execT('사람 확인 대기', 'Human Unread'),
   value: humanTotal + execT(' 건', ''),
   sub: humanSub,
   boxTone: humanTotal > 0 ? 'is-warn' : '',
   valTone: humanTotal > 0 ? 'is-warn' : '',
   ariaLabel: execT('사람 대상 미확인 큐 열기: ' + humanTotal + '건', 'Open human unread queue'),
   onClick: trigger => execOpenHumanQueue({}, trigger),
  }),
  makeMini({
   id: 'execOpsBotDelivery',
   label: execT('봇 전달 대기', 'Bot Delivery Queue'),
   value: botTotal + execT(' 건', ''),
   sub: botSub,
   boxTone: execNum(snap.bot_online_stuck_total) > 0 ? 'is-danger' : (botTotal > 0 ? 'is-warn' : ''),
   valTone: execNum(snap.bot_online_stuck_total) > 0 ? 'is-danger' : (botTotal > 0 ? 'is-warn' : ''),
   ariaLabel: execT('봇 전달 대기 큐 열기: ' + botTotal + '건', 'Open bot delivery queue'),
   onClick: trigger => execOpenBotQueue({}, trigger),
  }),
 );
 body.append(miniGrid);

 const list = execEl('div', 'exec-ops-list');
 const addLine = (lbl, rightNode, onClick, key) => {
  const row = execEl('button', 'exec-ops-line');
  row.type = 'button';
  row.dataset.execKey = key;
  row.append(execEl('span', '', lbl), rightNode);
  row.addEventListener('click', ev => onClick(ev.currentTarget));
  list.append(row);
 };

 const adapterErr = execNum(l24.adapter_error_count);
 const delRate = l24.delivery_rate_pct;
 const delRateText = delRate === null || delRate === undefined ? execT('미측정', 'N/A') : (Number(delRate).toFixed(1) + '%');
 const modeKo = snap.company_mode === 'act' ? execT('실행', 'Act') : snap.company_mode === 'record' ? execT('기록', 'Record') : execT('끔', 'Off');
 const cycles = l24.verified_cycles_7d || {};

 addLine(
  execT('다음 예정 실행', 'Upcoming Schedules'),
  execEl('span', 'exec-num', execNum(snap.next_schedules_count) + execT('건', '')),
  trigger => execDrill('ops_schedules', { title: execT('예정 실행 · 일정', 'Upcoming Schedules') }, trigger),
  'ops-schedules',
 );
 addLine(
  execT('24h API · 어댑터 장애', '24h API / Adapter Errors'),
  execEl('span', 'exec-tag' + (adapterErr > 0 ? ' is-red' : ' is-teal'), adapterErr + execT('건', '')),
  trigger => execDrill('ops_failures', { title: execT('API · 어댑터 장애 점검', 'Adapter Errors') }, trigger),
  'ops-adapter',
 );
 addLine(
  execT('24h 전달률', '24h Delivery Rate'),
  execEl('span', 'exec-num', delRateText),
  trigger => execOpenBotQueue({}, trigger),
  'ops-delivery-rate',
 );
 addLine(
  execT('비용 사용량 / 예산', 'Cost Usage / Budget'),
  execEl('span', 'exec-tag', execT('미측정', 'Unmeasured')),
  trigger => execDrill('ops_detail', { title: execT('비용 · 토큰 예산 현황', 'Cost & Token Budget') }, trigger),
  'ops-cost',
 );
 addLine(
  execT('운영 모드 · 리뷰/측정 누락', 'Mode · Missing Rev/Meas'),
  execEl('span', 'exec-num', modeKo + ' · ' + execNum(snap.missing_reviews_count) + ' / ' + execNum(snap.missing_measures_count)),
  trigger => execDrill('kpi_businesses', { title: execT('리뷰 · 측정 누락 사업 점검', 'Missing Reviews & Measures') }, trigger),
  'ops-mode',
 );
 addLine(
  execT('성과 검증 완료/진행(7일)', 'Verified Cycles (7d)'),
  execEl('span', 'exec-num', execNum(cycles.completed) + ' / ' + execNum(cycles.total)),
  trigger => execDrill('kpi_businesses', { title: execT('7일 성과 검증 회차', '7d Verified Cycles') }, trigger),
  'ops-cycles',
 );

 body.append(list);

 const orphanNote = execNum(snap.orphan_total) > 0
  ? execT(' 레거시 미등록 대상 ' + execNum(snap.orphan_total) + '건 별도 분리.', ' ' + execNum(snap.orphan_total) + ' legacy orphan items separated.')
  : '';
 const foot = execEl('div', 'exec-panel-foot', execT('관측값만 표시. 단순 오프라인 ≠ 장애. 각 항목 클릭 시 원인·원문·조치로 이동.', 'Observed values only. Offline ≠ error. Click any item to inspect & act.') + orphanNote);
 panel.append(head, hint, body, foot);
 return panel;
}

function execBuildMatrixPanel(data) {
 const panel = execEl('section', 'exec-panel');
 panel.id = 'execPanelMatrix';
 panel.setAttribute('aria-labelledby', 'execPanelMatrixTitle');

 const mat = data.matrix || {};
 const businesses = Array.isArray(mat.businesses) ? mat.businesses : [];
 const rows = Array.isArray(mat.rows) ? mat.rows : [];
 const unlinked = mat.unlinked_summary || {};
 const unlinkedTotal = execNum(unlinked.total_unlinked_active != null ? unlinked.total_unlinked_active : mat.unlinked_tasks_count);

 const head = execEl('div', 'exec-panel-head');
 const title = execEl('h2', 'exec-panel-title', execT('조직 × 사업 기여 관계', 'Org × Business Matrix'));
 title.id = 'execPanelMatrixTitle';
 head.append(title, execEl('span', 'exec-tag', execT('이중 연결 활성 업무', 'Dual-linked active')));

 const body = execEl('div', 'exec-panel-body');

 if (!businesses.length || !rows.length) {
  const empty = execEl('div', 'exec-empty-box');
  empty.append(execEl('p', 'exec-empty-msg', execT(
   '조직(unit_kind=org)과 사업(unit_kind=business)이 모두 등록되고 업무가 양쪽에 명시적으로 연결되면 교차 매트릭스가 표시됩니다.',
   'Register both org and business units and link tasks to populate the Org × Business matrix.',
  )));
  const acts = execEl('div', 'exec-head-controls');
  if (unlinkedTotal > 0) {
   const unlBtn = execEl('button', 'exec-cta-btn', execT('미연결 활성 업무 ' + unlinkedTotal + '건 보기', 'Inspect ' + unlinkedTotal + ' Unlinked Tasks'));
   unlBtn.type = 'button';
   unlBtn.addEventListener('click', ev => execDrill('matrix_unlinked', { matrix: mat }, ev.currentTarget));
   acts.append(unlBtn);
  } else {
   const setupBtn = execEl('button', 'exec-cta-btn', execT('조직·사업 구조 설정', 'Configure Units'));
   setupBtn.type = 'button';
   setupBtn.addEventListener('click', () => {
    if (typeof execOpenCompanyUnitEditor === 'function') execOpenCompanyUnitEditor(null);
   });
   acts.append(setupBtn);
  }
  empty.append(acts);
  body.append(empty);
 } else {
  const scroll = execEl('div', 'exec-table-scroll');
  const table = execEl('table', 'exec-table exec-matrix');
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  const thOrg = execEl('th', '', execT('조직', 'Org'));
  thOrg.style.width = '30%';
  hr.append(thOrg);
  for (const b of businesses) {
   hr.append(execEl('th', '', b.name));
  }
  thead.append(hr);

  const tbody = document.createElement('tbody');
  for (const row of rows) {
   const tr = document.createElement('tr');
   const tdOrg = document.createElement('td');
   const orgObj = (data.orgs || []).find(o => o && o.id === row.org_id) || { id: row.org_id, name: row.org_name };
   const orgBtn = execEl('button', 'exec-row-btn');
   orgBtn.type = 'button';
   orgBtn.append(execEl('span', 'exec-cell-title', row.org_name));
   orgBtn.addEventListener('click', ev => execDrill('org_detail', { org: orgObj }, ev.currentTarget));
   tdOrg.append(orgBtn);
   tr.append(tdOrg);

   for (let i = 0; i < businesses.length; i += 1) {
    const biz = businesses[i];
    const cell = (row.cells || []).find(c => c && c.business_id === biz.id) || { business_id: biz.id, active_tasks: 0, has_blocked: false, task_ids: [] };
    const td = document.createElement('td');
    const count = execNum(cell.active_tasks);
    const cellBtn = execEl(
     'button',
     'exec-matrix-cell' + (count === 0 ? ' is-none' : (cell.has_blocked ? ' is-hot' : '')),
     count > 0 ? String(count) : '-',
    );
    cellBtn.type = 'button';
    cellBtn.dataset.execKey = 'mat:' + row.org_id + ':' + biz.id;
    cellBtn.setAttribute('aria-label', row.org_name + ' × ' + biz.name + ': ' + (count > 0 ? execT('활성 업무 ' + count + '건', count + ' active tasks') : execT('활성 업무 없음', 'No active tasks')));
    cellBtn.addEventListener('click', ev => execDrill('matrix_cell', {
     org_id: row.org_id,
     org_name: row.org_name,
     business_id: biz.id,
     business_name: biz.name,
     cell,
    }, ev.currentTarget));
    td.append(cellBtn);
    tr.append(td);
   }
   tbody.append(tr);
  }
  table.append(thead, tbody);
  scroll.append(table);
  body.append(scroll);
 }

 const foot = execEl('div', 'exec-panel-foot');
 foot.append(execEl('span', 'exec-tag is-red', execT('막힘 포함', 'Has blocked')));
 foot.append(document.createTextNode(' · ' + execT('이중 연결만 집계. ', 'Dual-verified links only. ')));
 if (unlinkedTotal > 0) {
  const unlLink = execEl('button', 'exec-unlinked-btn', execT(
   '미연결 ' + unlinkedTotal + '건 (사업없음 ' + execNum(unlinked.missing_business_count) + ' · 조직없음 ' + execNum(unlinked.missing_org_count) + ' · 둘다없음 ' + execNum(unlinked.missing_both_count) + ')',
   'Unlinked ' + unlinkedTotal,
  ));
  unlLink.type = 'button';
  unlLink.addEventListener('click', ev => execDrill('matrix_unlinked', { matrix: mat }, ev.currentTarget));
  foot.append(unlLink);
 } else {
  foot.append(document.createTextNode(execT('미연결 활성 업무 0건.', '0 unlinked active tasks.')));
 }

 panel.append(head, body, foot);
 return panel;
}

function execBuildDecisionsPanel(data) {
 // Preserves #ovCardDecisions, #ovCardDecisionsTitle, .ov-item, .ov-item-act[data-ov-key^="ap:"]
 const panel = execEl('section', 'exec-panel');
 panel.id = 'ovCardDecisions';
 panel.setAttribute('aria-labelledby', 'ovCardDecisionsTitle');

 const decisions = Array.isArray(data.decisions) ? data.decisions : [];
 const head = execEl('div', 'exec-panel-head');
 const title = execEl('h2', 'exec-panel-title', execT('대표님이 지금 결정할 일', 'CEO Decisions Needed'));
 title.id = 'ovCardDecisionsTitle';
 const headRight = execEl('div', 'exec-head-controls');
 headRight.append(execEl('span', 'exec-tag' + (decisions.length > 0 ? ' is-amber' : ''), decisions.length + execT('건', '')));
 const allBtn = execEl('button', 'exec-mini-btn ov-card-link', execT('전체 ›', 'All ›'));
 allBtn.type = 'button';
 allBtn.dataset.ovKey = 'dec-all';
 allBtn.addEventListener('click', ev => execDrill('kpi_decisions', { title: execT('대표님이 지금 결정할 일', 'CEO Decisions Needed') }, ev.currentTarget));
 headRight.append(allBtn);
 head.append(title, headRight);

 const body = execEl('div', 'exec-panel-body');

 if (!decisions.length) {
  const empty = execEl('div', 'exec-empty-box');
  empty.append(execEl('p', 'exec-empty-msg', execT('지금 대표님의 승인이나 결정이 필요한 항목이 없습니다.', 'No pending approvals or decisions right now.')));
  const cta = execEl('button', 'exec-cta-btn ov-empty-cta', execT('업무 현황판 보기', 'Open Task Board'));
  cta.type = 'button';
  cta.addEventListener('click', () => { if (typeof setBoardMode === 'function') setBoardMode(true); });
  empty.append(cta);
  body.append(empty);
 } else {
  const ul = execEl('ul', 'exec-dec-list');
  // Always include all pending approvals + top remaining items (max 8 in card; rest in drawer)
  const approvals = decisions.filter(d => d && d.source_kind === 'approval');
  const others = decisions.filter(d => d && d.source_kind !== 'approval');
  const visible = approvals.length >= 6 ? approvals : [...approvals, ...others.slice(0, Math.max(0, 6 - approvals.length))];
  for (const dec of visible) {
   const li = execEl('li', 'exec-dec-row ov-item');
   const tag = execEl('span', 'exec-tag ' + execDecisionTagTone(dec), execStr(dec.category_label || dec.category));
   const main = execEl('div', 'exec-dec-main');
   main.append(execEl('span', 'exec-dec-title', execStr(dec.title)));
   let detailText = execStr(dec.detail);
   if (dec.due_at && /20\d{2}-\d{2}-\d{2}T/.test(detailText)) {
    const shortDue = execShortDateKst(dec.due_at);
    if (shortDue) detailText = detailText.replace(/20\d{2}-\d{2}-\d{2}T[0-9:.]+Z?/g, shortDue + ' KST');
   }
   if (detailText) main.append(execEl('span', 'exec-dec-detail', detailText));
   const btn = execEl('button', 'exec-dec-btn ov-item-act', execDecisionActionLabel(dec));
   btn.type = 'button';
   const key = execDecisionKey(dec);
   btn.dataset.ovKey = key;
   btn.dataset.execKey = 'dec:' + key;
   btn.setAttribute('aria-label', execStr(dec.title) + ' ' + execDecisionActionLabel(dec));
   btn.addEventListener('click', ev => {
    if (typeof execHandleDecisionAction === 'function') {
     execHandleDecisionAction(dec, ev.currentTarget);
    }
   });
   li.append(tag, main, btn);
   ul.append(li);
  }
  body.append(ul);
 }

 const foot = execEl('div', 'exec-panel-foot is-review', execT('결정할 일은 영향도·시급성순. 클릭 시 확인 화면으로 이동하며 1클릭 실행되지 않습니다.', 'Sorted by impact and urgency. Click opens a confirmation screen (zero 1-click mutations).'));
 panel.append(head, body, foot);
 return panel;
}

function execBuildActivityPanel(data, expanded) {
 const panel = execEl('section', 'exec-panel');
 panel.id = 'execPanelActivity';
 panel.setAttribute('aria-labelledby', 'execPanelActivityTitle');

 const act = data.activity_time || {};
 const mode = execV4State.activityMode === 'bot' ? 'bot' : 'org';

 const head = execEl('div', 'exec-panel-head');
 const title = execEl('h2', 'exec-panel-title', execT('봇·조직별 실제 활동 시간', 'Observed Activity Time'));
 title.id = 'execPanelActivityTitle';
 const ctrls = execEl('div', 'exec-head-controls');
 const orgToggle = execEl('button', 'exec-mini-btn', execT('조직', 'Org'));
 orgToggle.type = 'button';
 orgToggle.dataset.execKey = 'act-mode-org';
 orgToggle.setAttribute('aria-pressed', String(mode === 'org'));
 orgToggle.addEventListener('click', () => setExecV4ActivityMode('org'));
 const botToggle = execEl('button', 'exec-mini-btn', execT('봇별', 'Bots'));
 botToggle.type = 'button';
 botToggle.dataset.execKey = 'act-mode-bot';
 botToggle.setAttribute('aria-pressed', String(mode === 'bot'));
 botToggle.addEventListener('click', () => setExecV4ActivityMode('bot'));
 ctrls.append(orgToggle, botToggle, execEl('span', 'exec-tag', execWindowLabel(act.window || data.window || execV4State.window)));
 head.append(title, ctrls);

 const body = execEl('div', 'exec-panel-body');
 const wrap = execEl('div', 'exec-act-wrap');

 // 5-state legend
 const legend = execEl('div', 'exec-act-legend');
 const states = [
  ['s-work', execT('작업', 'Work')],
  ['s-wait', execT('입력/승인 대기', 'Wait')],
  ['s-idle', execT('유휴', 'Idle')],
  ['s-off', execT('오프라인', 'Offline')],
  ['s-unknown', execT('미측정', 'Unmeasured')],
 ];
 for (const [cls, lbl] of states) {
  const item = execEl('span', 'exec-act-legend-item');
  const sw = execEl('i', 'exec-swatch ' + cls);
  sw.setAttribute('aria-hidden', 'true');
  item.append(sw, document.createTextNode(lbl));
  legend.append(item);
 }
 wrap.append(legend);

 const rows = mode === 'bot'
  ? (Array.isArray(act.by_bot) ? act.by_bot : [])
  : (Array.isArray(act.by_org) ? act.by_org : []);

 if (!rows.length) {
  wrap.append(execEl('p', 'exec-empty-msg', execT('등록된 봇 활동 이력이 아직 없습니다. 봇이 연결되어 상태 전이가 기록되면 표시됩니다.', 'No bot activity history recorded yet.')));
 } else {
  const chHead = execEl('div', 'exec-act-head');
  chHead.append(
   execEl('span', '', mode === 'bot' ? execT('봇', 'Bot') : execT('조직', 'Org')),
   execEl('span', '', execT('등록기간의 상태별 시간 분포', 'Observed state share')),
   execEl('span', 'exec-act-dim', execT('가동률', 'Util')),
   execEl('span', 'exec-act-dim', execT('유휴', 'Idle')),
   execEl('span', 'exec-act-dim', execT('관측률', 'Cov')),
  );
  wrap.append(chHead);

  const visibleRows = expanded ? rows : rows.slice(0, 5);
  for (const r of visibleRows) {
   const rowBtn = execEl('button', 'exec-act-row');
   rowBtn.type = 'button';
   const name = mode === 'bot' ? execStr(r.label || r.peer_id) : execStr(r.org_name || execT('미배정', 'Unassigned'));
   rowBtn.dataset.execKey = 'act:' + mode + ':' + (mode === 'bot' ? execStr(r.peer_id) : String(r.org_id == null ? 'unassigned' : r.org_id));
   const measured = Boolean(act.has_history && r.measured && r.utilization_pct !== null && r.utilization_pct !== undefined);
   const utilTxt = measured ? (Math.round(Number(r.utilization_pct)) + '%') : execT('미측정', 'N/A');
   const idleTxt = (measured && r.idle_pct !== null && r.idle_pct !== undefined) ? (Math.round(Number(r.idle_pct)) + '%') : '-';
   const covTxt = Math.round(execNum(r.coverage_pct)) + '%';

   rowBtn.setAttribute('aria-label', name + ' ' + execT('가동률 ', 'utilization ') + utilTxt + ', ' + execT('관측률 ', 'coverage ') + covTxt);
   rowBtn.append(execEl('span', 'exec-act-name', name));

   const stack = execEl('div', 'exec-stack' + (measured ? '' : ' is-unmeasured'));
   stack.setAttribute('aria-hidden', 'true');
   const denom = execNum(r.eff_duration_ms);
   if (measured && denom > 0) {
    const segs = [
     ['s-work', execNum(r.working_ms)],
     ['s-wait', execNum(r.waiting_ms)],
     ['s-idle', execNum(r.idle_ms)],
     ['s-off', execNum(r.offline_ms)],
     ['s-unknown', execNum(r.unknown_ms)],
    ];
    for (const [sCls, ms] of segs) {
     if (ms <= 0) continue;
     const seg = execEl('i', 'exec-stack-seg ' + sCls);
     seg.style.width = ((ms / denom) * 100).toFixed(2) + '%';
     stack.append(seg);
    }
   } else {
    const seg = execEl('i', 'exec-stack-seg s-unknown');
    seg.style.width = '100%';
    stack.append(seg);
   }

   rowBtn.append(
    stack,
    execEl('span', measured ? 'exec-act-num' : 'exec-act-dim', utilTxt),
    execEl('span', 'exec-act-dim', idleTxt),
    execEl('span', 'exec-act-dim', covTxt),
   );
   rowBtn.addEventListener('click', ev => {
    if (mode === 'bot') execDrill('activity_bot', { bot: r }, ev.currentTarget);
    else execDrill('activity_org', { orgActivity: r }, ev.currentTarget);
   });
   wrap.append(rowBtn);
  }
 }

 const idleLine = execEl('div', 'exec-act-idle-line');
 const longIdle = Array.isArray(act.long_idle_bots) ? act.long_idle_bots.slice(0, 2) : [];
 const idleSpan = execEl('span', '');
 if (longIdle.length) {
  idleSpan.append(document.createTextNode(execT('장기 유휴 봇 · ', 'Long-idle bots · ')));
  longIdle.forEach((b, idx) => {
   if (idx > 0) idleSpan.append(document.createTextNode(' · '));
   idleSpan.append(execEl('strong', '', execStr(b.label || b.peer_id) + ' ' + execNum(b.idle_hours) + 'h'));
  });
 } else {
  idleSpan.textContent = act.has_history
   ? execT('장기 유휴 봇 없음', 'No long-idle bots')
   : execT('측정 이력 축적 전 (미측정)', 'Awaiting measured span history');
 }
 const botDetailBtn = execEl('button', 'exec-mini-btn', execT('봇별 상세 ›', 'By Bot ›'));
 botDetailBtn.type = 'button';
 botDetailBtn.dataset.execKey = 'act-bot-detail';
 botDetailBtn.addEventListener('click', ev => execDrill('kpi_bots', { title: execT('봇별 활동 시간 상세', 'Per-Bot Activity Time') }, ev.currentTarget));
 idleLine.append(idleSpan, botDetailBtn);
 wrap.append(idleLine);

 wrap.append(execEl('p', 'exec-act-note', execT(
  '가동률 = 작업시간 / 관측 온라인시간. 오프라인·미측정 별도, 유휴%는 등록기간 기준. 관측률 = 상태 확인 기간 비율.',
  'Util = working / observable online time. Offline & unmeasured shown separately. Coverage = observed span ratio.',
 )));

 body.append(wrap);
 const foot = execEl('div', 'exec-panel-foot is-review', execT('실제 기간 이력이 없으면 미측정. 현재 상태나 메시지 수로 과거 시간을 추정하지 않습니다.', 'Shown as Unmeasured when span history is absent. Never estimated from message counts.'));
 panel.append(head, body, foot);
 return panel;
}

function execBuildFooter(data) {
 const foot = execEl('footer', 'exec-footer');
 const left = execEl('span', '');
 left.append(
  execEl('b', 'exec-footer-mark', execT('관점 관계: ', 'Axis model: ')),
  document.createTextNode(execT('조직 = 역할과 실행 능력 · 사업 = 성과와 시장 목표 · 운영 = 연속성·비용·장애', 'Org = capability · Business = outcomes · Ops = continuity & health')),
 );
 const snapTime = execStr(data.snapshot_at) ? (execT('스냅샷 ', 'Snapshot ') + execShortDateKst(data.snapshot_at)) : '';
 const right = execEl('span', '', [snapTime, execT('항목 클릭 시 상세 드릴다운 · 액션은 확인 후 실행', 'Click any item to drill down · actions are confirmation-gated')].filter(Boolean).join(' · '));
 foot.append(left, right);
 return foot;
}

function execBuildSignature(data) {
 const k = data.kpis || {};
 const decs = Array.isArray(data.decisions) ? data.decisions : [];
 return [
  execIsEn() ? 'en' : 'ko',
  execV4State.window,
  execV4State.focus,
  execV4State.activityMode,
  execV4State.error,
  data._fallback ? 'fb' : 'api',
  data.range_label_kst || '',
  JSON.stringify(k),
  decs.map(d => execDecisionKey(d) + ':' + execStr(d.title)).join(','),
  (data.orgs || []).length,
  (data.businesses || []).length,
  execVisibleSidebarUnreadCount(),
 ].join('|');
}

function renderExecDashboardV4(force, opts) {
 if (typeof execV4State === 'undefined' || !execV4State) return;
 const host = $('homeOverviewSpace');
 if (!host) return;
 const options = opts || {};

 // Ensure mount container exists
 let root = $('execDashboardV4Root');
 if (!root) {
  root = execEl('div', 'exec-v4-root');
  root.id = 'execDashboardV4Root';
  host.replaceChildren(root);
 }

 // Trigger live fetch once the initial snapshot/session is ready (never blocking immediate render)
 const hasSnapshot = typeof displayed !== 'undefined' && Boolean(displayed);
 if (!options.skipFetch && !execV4State.fallbackOnly && hasSnapshot) {
  const needsFetch = Boolean(force) || !execV4State.data || execV4State.lastFetchWindow !== execV4State.window || (Date.now() - execV4State.lastFetchedAt) > 15000;
  if (needsFetch && !execV4State.loading) {
   void fetchExecutiveOverviewV4({ window: execV4State.window, force: Boolean(force) });
  }
 }

 const data = execActiveOverviewData();
 const sig = execBuildSignature(data);
 if (!force && sig === execV4State.lastRenderSig) return;
 execV4State.lastRenderSig = sig;

 const activeEl = document.activeElement;
 const focusedExecKey = activeEl && host.contains(activeEl) && activeEl.dataset ? (activeEl.dataset.execKey || activeEl.dataset.ovKey || '') : '';

 const frag = document.createDocumentFragment();
 frag.append(execBuildHeader(data));

 if (execV4State.error) {
  const errBar = execEl('div', 'exec-status-banner is-error');
  errBar.setAttribute('role', 'alert');
  errBar.append(execEl('span', '', execV4State.error));
  const retry = execEl('button', 'exec-mini-btn', execT('다시 시도', 'Retry'));
  retry.type = 'button';
  retry.addEventListener('click', () => { void fetchExecutiveOverviewV4({ window: execV4State.window, force: true }); });
  errBar.append(retry);
  frag.append(errBar);
 }

 frag.append(execBuildKpiStrip(data));

 if (execV4State.focus === 'all') {
  const mainRow = execEl('div', 'exec-main-row');
  mainRow.append(
   execBuildOrgPanel(data, false),
   execBuildBusinessPanel(data, false),
   execBuildOpsPanel(data, false),
  );
  const bottomRow = execEl('div', 'exec-bottom-row');
  bottomRow.append(
   execBuildMatrixPanel(data),
   execBuildDecisionsPanel(data),
   execBuildActivityPanel(data, false),
  );
  frag.append(mainRow, bottomRow);
 } else {
  const focusWrap = execEl('div', 'exec-focus-grid');
  const banner = execEl('div', 'exec-focus-banner');
  const focusTitles = {
   org: execT('조직 집중 보기 · 팀별 실행력, 기여 매트릭스 및 활동 시간', 'Org Focus · Team execution, matrix, and activity time'),
   business: execT('사업 집중 보기 · 사업 포트폴리오, 성과 지표 및 결정 대기', 'Business Focus · Portfolio, measures, and decisions'),
   ops: execT('운영 집중 보기 · 실시간 연속성, 분리 큐 및 봇 활동 시간', 'Ops Focus · Continuity, separated queues, and bot activity'),
  };
  banner.append(execEl('span', '', focusTitles[execV4State.focus] || ''));
  const backBtn = execEl('button', 'exec-mini-btn', execT('← 전사 화면으로', '← Back to Company'));
  backBtn.type = 'button';
  backBtn.dataset.execKey = 'focus-back-all';
  backBtn.addEventListener('click', () => setExecV4Focus('all'));
  banner.append(backBtn);
  focusWrap.append(banner);

  if (execV4State.focus === 'org') {
   focusWrap.append(execBuildOrgPanel(data, true));
   const subRow = execEl('div', 'exec-bottom-row');
   subRow.append(execBuildMatrixPanel(data), execBuildDecisionsPanel(data), execBuildActivityPanel(data, true));
   focusWrap.append(subRow);
  } else if (execV4State.focus === 'business') {
   focusWrap.append(execBuildBusinessPanel(data, true));
   const subRow = execEl('div', 'exec-bottom-row');
   subRow.append(execBuildMatrixPanel(data), execBuildDecisionsPanel(data), execBuildOrgPanel(data, false));
   focusWrap.append(subRow);
  } else {
   focusWrap.append(execBuildOpsPanel(data, true));
   const subRow = execEl('div', 'exec-bottom-row');
   subRow.append(execBuildDecisionsPanel(data), execBuildActivityPanel(data, true), execBuildOrgPanel(data, false));
   focusWrap.append(subRow);
  }
  frag.append(focusWrap);
 }

 frag.append(execBuildFooter(data));
 root.replaceChildren(frag);
 if (typeof syncHomeLiveOpsStrip === 'function') syncHomeLiveOpsStrip(data);
 if (typeof refreshQueuePopoverIfOpen === 'function') refreshQueuePopoverIfOpen();

 if (focusedExecKey) {
  const safeKey = focusedExecKey.replace(/"/g, '');
  const target = root.querySelector('[data-exec-key="' + safeKey + '"], [data-ov-key="' + safeKey + '"]');
  if (target && typeof target.focus === 'function') target.focus();
 }
}

if (typeof window !== 'undefined') {
 window.execV4State = execV4State;
 window.renderExecDashboardV4 = renderExecDashboardV4;
 window.refreshExecutiveOverviewV4 = refreshExecutiveOverviewV4;
 window.setExecV4Window = setExecV4Window;
 window.setExecV4Focus = setExecV4Focus;
}
if (document.body && document.body.classList.contains('overview-mode')) {
 renderExecDashboardV4(false);
}
