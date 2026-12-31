// --- Executive Dashboard v4 Drilldown, Safe Action Routing & Separated Queue Drawers ---
// Provides:
//   1. `#execDrilldownDrawer` (universal click-to-drilldown backed by `/api/executive-overview/tasks` SSOT)
//   2. `execHandleDecisionAction` (confirmation-gated routing; zero 1-click mutations)
//   3. `#execHumanUnreadDrawer` (`GET /api/queues/human-unread`, confirmation-gated `POST /ack`)
//   4. `#execBotDeliveryDrawer` (`GET /api/queues/bot-delivery`, confirmation-gated `POST /retry`)

var execDrawersState = {
 activeDrawer: null, // 'drilldown' | 'human_unread' | 'bot_delivery' | null
 returnFocus: null,
 drilldown: {
  kind: '', payload: null, taskFilter: 'all', focusSection: '', unlinkedCategory: 'all', pageLimit: 100, cache: new Map(),
  tasks: { key: '', items: [], taskIds: [], total: 0, offset: 0, limit: 100, hasMore: false, loading: false, loadingMore: false, error: '', fallbackUsed: false, seq: 0, inFlightKey: '', driftResets: 0 },
 },
 human: {
  kind: 'all', roomId: '', data: null, items: [], total: 0, hasMore: false, loading: false, loadingMore: false, error: '', status: '', statusTone: '',
  selectedIds: new Set(), pendingConfirm: null, busy: false,
 },
 bot: {
  statusFilter: 'all', botId: '', focusOrphans: false, orphanPageLimit: 15, data: null, items: [], filteredTotal: 0, hasMore: false, loading: false, loadingMore: false,
  orphans: [], orphanTotal: 0, orphanHasMore: false, orphanLoadingMore: false, error: '', status: '', statusTone: '', pendingConfirm: null, busy: false,
 },
};

function execFormatAgeSec(sec) {
 const s = Math.max(0, Math.floor(execNum(sec)));
 if (s < 60) return execT(s + '초 전', s + 's ago');
 const m = Math.floor(s / 60);
 if (m < 60) return execT(m + '분 전', m + 'm ago');
 const h = Math.floor(m / 60);
 return h < 24 ? execT(h + '시간 ' + (m % 60) + '분 전', h + 'h ' + (m % 60) + 'm ago') : execT(Math.floor(h / 24) + '일 ' + (h % 24) + '시간 전', Math.floor(h / 24) + 'd ' + (h % 24) + 'h ago');
}
function execAppendUniqueByMsgId(target, incoming) {
 const seen = new Set(target.map(it => Number(it.message_id)));
 for (const it of incoming) { if (it && !seen.has(Number(it.message_id))) { seen.add(Number(it.message_id)); target.push(it); } }
}
function execMakeStatusBanner(id, st) {
 if (!st.error && !st.status) return null;
 const node = execEl('div', 'exec-drawer-status' + (st.error ? ' is-error' : (st.statusTone ? ' ' + st.statusTone : '')), st.error || st.status);
 node.id = id;
 node.setAttribute('role', st.error ? 'alert' : 'status');
 return node;
}

function execBtn(cls, text, onClick, attrs) {
 const b = execEl('button', cls, text);
 b.type = 'button';
 if (attrs) {
  for (const [k, v] of Object.entries(attrs)) {
   if (v !== undefined && v !== null) b.setAttribute(k, String(v));
  }
 }
 if (typeof onClick === 'function') b.addEventListener('click', onClick);
 return b;
}

function execMiniKpiBox(label, value) {
 const box = execEl('div', 'exec-kpi-mini-box');
 box.append(execEl('span', '', label), execEl('strong', '', String(value)));
 return box;
}

function execMakeDrawerHead(titleId, closeId, closeAriaLabel) {
 const head = execEl('header', 'exec-drawer-head');
 const headMain = execEl('div', 'exec-drawer-head-main');
 const titleEl = execEl('h2', 'exec-drawer-title');
 titleEl.id = titleId;
 const subEl = execEl('p', 'exec-drawer-sub');
 headMain.append(titleEl, subEl);
 const closeBtn = execBtn('exec-drawer-close', '×', () => closeAllExecDrawers(true), { id: closeId, 'aria-label': closeAriaLabel });
 head.append(headMain, closeBtn);
 return { head, titleEl, subEl };
}

function execOpenCompanyUnitEditor(unitId) {
 if (typeof openHubBotCompanyModal === 'function') {
  openHubBotCompanyModal(unitId);
  return;
 }
 closeAllExecDrawers(false);
 if (typeof openMessengerRoom === 'function') openMessengerRoom('direct:hubbot');
 setTimeout(() => {
  if (typeof openHubBotCompany === 'function') {
   openHubBotCompany();
   if (unitId != null && typeof hubBotCompany !== 'undefined') {
    const tryFocusUnit = (attempt) => {
     const units = hubBotCompany && hubBotCompany.data && Array.isArray(hubBotCompany.data.units) ? hubBotCompany.data.units : [];
     const found = units.find(u => u && Number(u.id) === Number(unitId));
     if (found && typeof hbcEdit === 'function') hbcEdit(found);
     else if (attempt < 8) setTimeout(() => tryFocusUnit(attempt + 1), 120);
    };
    setTimeout(() => tryFocusUnit(0), 120);
   }
  }
 }, 60);
}

function execEnsureBackdrop() {
 let bd = $('execDrawerBackdrop');
 if (!bd) {
  bd = execEl('div', 'exec-drawer-backdrop');
  bd.id = 'execDrawerBackdrop';
  bd.hidden = true;
  bd.addEventListener('click', () => closeAllExecDrawers(true));
  document.body.append(bd);
 }
 return bd;
}

function execEnsureDrawerNode(id, titleId) {
 let node = $(id);
 if (node) return node;
 node = execEl('aside', 'exec-drawer');
 node.id = id;
 node.setAttribute('role', 'dialog');
 node.setAttribute('aria-modal', 'true');
 node.setAttribute('aria-labelledby', titleId);
 node.hidden = true;
 node.addEventListener('keydown', ev => {
  if (ev.key === 'Escape') {
   ev.preventDefault();
   ev.stopPropagation();
   closeAllExecDrawers(true);
   return;
  }
  if (ev.key !== 'Tab') return;
  const focusables = [...node.querySelectorAll('button:not([disabled]), input:not([disabled]), a[href], summary, [tabindex]:not([tabindex="-1"])')]
   .filter(el => !el.hidden && !(typeof el.closest === 'function' && el.closest('[hidden]')));
  if (focusables.length < 2) return;
  const first = focusables[0];
  const last = focusables[focusables.length - 1];
  if (ev.shiftKey && document.activeElement === first) {
   ev.preventDefault();
   last.focus();
  } else if (!ev.shiftKey && document.activeElement === last) {
   ev.preventDefault();
   first.focus();
  }
 });
 document.body.append(node);
 return node;
}

function closeAllExecDrawers(restoreFocus) {
 const prevFocus = execDrawersState.returnFocus;
 execDrawersState.activeDrawer = null;
 execDrawersState.returnFocus = null;
 execDrawersState.human.pendingConfirm = null;
 execDrawersState.bot.pendingConfirm = null;
 for (const id of ['execDrilldownDrawer', 'execHumanUnreadDrawer', 'execBotDeliveryDrawer']) {
  const node = $(id);
  if (node) node.hidden = true;
 }
 const bd = $('execDrawerBackdrop');
 if (bd) bd.hidden = true;
 if (restoreFocus !== false && prevFocus && prevFocus.isConnected && typeof prevFocus.focus === 'function') {
  requestAnimationFrame(() => { try { prevFocus.focus(); } catch {} });
 }
}

function execShowDrawer(kind, drawerNode, triggerEl) {
 for (const id of ['execDrilldownDrawer', 'execHumanUnreadDrawer', 'execBotDeliveryDrawer']) {
  const node = $(id);
  if (node && node !== drawerNode) node.hidden = true;
 }
 if (!execDrawersState.returnFocus || !execDrawersState.activeDrawer) {
  execDrawersState.returnFocus = triggerEl || document.activeElement || null;
 }
 execDrawersState.activeDrawer = kind;
 const bd = execEnsureBackdrop();
 bd.hidden = false;
 drawerNode.hidden = false;
 requestAnimationFrame(() => {
  const closeBtn = drawerNode.querySelector('.exec-drawer-close');
  if (closeBtn && typeof closeBtn.focus === 'function') closeBtn.focus();
 });
}

function execOpenRoomSafe(roomId) {
 const clean = execStr(roomId).trim();
 if (!clean) return;
 closeAllExecDrawers(false);
 if (typeof openMessengerRoom === 'function') openMessengerRoom(clean);
}

function execOpenTaskSafe(taskId, triggerEl) {
 const tid = Number(taskId);
 if (!Number.isInteger(tid) || tid <= 0) return;
 closeAllExecDrawers(false);
 if (typeof openTaskInspector === 'function') openTaskInspector(tid, triggerEl || null);
 else if (typeof focusBoardTask === 'function') focusBoardTask(tid, true);
 else if (typeof setBoardMode === 'function') setBoardMode(true);
}

function execInspectBotSafe(peerId) {
 const clean = execStr(peerId).trim();
 if (!clean) return;
 closeAllExecDrawers(false);
 if (typeof selectPeer === 'function') selectPeer(clean, { switchTab: true });
 if (typeof setInspectorCollapsed === 'function') setInspectorCollapsed(false);
}

function execAllSnapshotTasks() {
 const snap = typeof displayed !== 'undefined' ? displayed : null;
 return snap && Array.isArray(snap.tasks) ? snap.tasks : [];
}

function execPeerLabelById(peerId) {
 const clean = execStr(peerId).trim();
 if (!clean) return '';
 if (typeof displayName === 'function') return displayName(clean);
 const snap = typeof displayed !== 'undefined' ? displayed : null;
 const peersList = snap && Array.isArray(snap.peers) ? snap.peers : [];
 const found = peersList.find(p => p && p.id === clean);
 return found ? execStr(found.display_name || found.alias || found.id) : clean;
}

function execFormatTimeShort(iso) {
 const ms = Date.parse(execStr(iso));
 if (!Number.isFinite(ms)) return '';
 try {
  return new Date(ms).toLocaleString(execIsEn() ? 'en-US' : 'ko-KR', {
   timeZone: 'Asia/Seoul', month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false,
  });
 } catch {
  return execStr(iso).slice(0, 16);
 }
}

// --- Safe Action Router (ZERO 1-click server mutations!) ---
function execHandleDecisionAction(dec, triggerEl) {
 if (!dec) return;
 const sk = execStr(dec.source_kind);
 const trig = triggerEl || document.activeElement;

 if (sk === 'approval') {
  const aid = Number(dec.source_id);
  const snap = typeof displayed !== 'undefined' ? displayed : null;
  const approvals = snap && Array.isArray(snap.approvals) ? snap.approvals : [];
  const ap = dec._approval || approvals.find(a => a && Number(a.id) === aid) || {
   id: aid, title: dec.title, summary: dec.detail, requester_id: dec.bot_id || '', room_id: dec.room_id || '', status: 'pending',
  };
  if (typeof openReviewDecisionModal === 'function') {
   openReviewDecisionModal({ kind: 'approval', approval: ap, title: ap.title || dec.title, detail: ap.summary || dec.detail }, trig);
   return;
  }
 }
 if (sk === 'task_review' && dec.task_id != null) {
  const tid = Number(dec.task_id);
  const tk = execAllSnapshotTasks().find(t => t && Number(t.id) === tid) || { id: tid, title: dec.title, description: dec.detail, room_id: dec.room_id };
  if (typeof openReviewDecisionModal === 'function') {
   openReviewDecisionModal({ kind: 'review_task', taskId: tid, task: tk, title: dec.title, detail: dec.detail }, trig);
   return;
  }
  execOpenTaskSafe(tid, trig);
  return;
 }
 if (sk === 'bot_degraded') {
  openExecBotDeliveryDrawer({ botId: execStr(dec.bot_id || dec.source_id) }, trig);
  return;
 }
 if (sk === 'incident') {
  openExecDrilldown('ops_failures', { title: execT('운영 장애 상세', 'Incident Detail'), focusDecision: dec }, trig);
  return;
 }
 if (sk === 'business_review' && dec.unit_id != null) {
  const data = execActiveOverviewData();
  const biz = (data.businesses || []).find(b => b && Number(b.id) === Number(dec.unit_id)) || null;
  openExecDrilldown('business_detail', { business: biz, unitId: dec.unit_id }, trig);
  return;
 }
 openExecDrilldown('decision_detail', { decision: dec }, trig);
}

// --- 1. Universal Drilldown Drawer (`#execDrilldownDrawer`) ---
function execResolveDrilldownContext(kind, payload, data) {
 const p = payload || {};
 if (kind === 'org_detail') {
  const raw = p.org || {};
  const list = Array.isArray(data.orgs) ? data.orgs : [];
  const fresh = list.find(o => o && (raw.id == null ? o.id == null : Number(o.id) === Number(raw.id)));
  return { org: fresh || raw };
 }
 if (kind === 'business_detail') {
  const list = Array.isArray(data.businesses) ? data.businesses : [];
  const rawId = p.business && p.business.id != null ? p.business.id : p.unitId;
  const fresh = rawId != null ? list.find(b => b && Number(b.id) === Number(rawId)) : null;
  return { biz: fresh || p.business || null };
 }
 if (kind === 'matrix_cell') {
  const rows = (data.matrix && Array.isArray(data.matrix.rows)) ? data.matrix.rows : [];
  const row = rows.find(r => r && Number(r.org_id) === Number(p.org_id));
  const cell = (row && Array.isArray(row.cells) ? row.cells.find(c => c && Number(c.business_id) === Number(p.business_id)) : null) || p.cell || {};
  return { orgId: p.org_id, businessId: p.business_id, cell };
 }
 if (kind === 'matrix_unlinked') {
  const mat = (data && data.matrix) || p.matrix || {};
  return { matrix: mat, unlinked: mat.unlinked_summary || {} };
 }
 if (kind === 'kpi_tasks') return { kpiTasks: (data && data.kpis && data.kpis.tasks) || {} };
 return {};
}

function execBuildDrilldownTaskParams() {
 const dd = execDrawersState.drilldown;
 const data = execActiveOverviewData();
 const activeWin = execStr(data.window || (typeof execV4State !== 'undefined' && execV4State.window) || '7d');
 const limit = Math.max(1, Math.min(500, Number(dd.pageLimit) || 100));
 const ctx = execResolveDrilldownContext(dd.kind, dd.payload, data);

 if (dd.kind === 'org_detail') {
  const org = ctx.org || {};
  const tf = dd.taskFilter || 'all';
  const fb = { all: org.task_ids, open: org.open_task_ids, in_progress: org.in_progress_task_ids, review: org.review_task_ids, overdue: org.overdue_task_ids, done_window: org.window_done_task_ids };
  return { window: activeWin, scope: 'org', org_id: org.id == null ? 'unassigned' : Number(org.id), task_filter: tf, limit, fallbackIds: Array.isArray(fb[tf]) ? fb[tf] : [] };
 }
 if (dd.kind === 'business_detail') {
  if (!ctx.biz || ctx.biz.id == null) return null;
  const ids = ctx.biz.task_steps && Array.isArray(ctx.biz.task_steps.linked_task_ids) ? ctx.biz.task_steps.linked_task_ids : [];
  return { window: activeWin, scope: 'business', business_id: Number(ctx.biz.id), task_filter: 'all', limit, fallbackIds: ids };
 }
 if (dd.kind === 'matrix_cell') {
  if (ctx.orgId == null || ctx.businessId == null) return null;
  return { window: activeWin, scope: 'matrix_cell', org_id: Number(ctx.orgId), business_id: Number(ctx.businessId), task_filter: 'open', limit, fallbackIds: Array.isArray(ctx.cell && ctx.cell.task_ids) ? ctx.cell.task_ids : [] };
 }
 if (dd.kind === 'matrix_unlinked') {
  const cat = dd.unlinkedCategory || 'all';
  const u = ctx.unlinked || {};
  const fb = { all: u.total_unlinked_task_ids, missing_business: u.missing_business_task_ids, missing_org: u.missing_org_task_ids, missing_both: u.missing_both_task_ids };
  return { window: activeWin, scope: 'matrix_unlinked', unlinked_category: cat, task_filter: 'open', limit, fallbackIds: Array.isArray(fb[cat]) ? fb[cat] : [] };
 }
 if (dd.kind === 'kpi_tasks') {
  const tf = dd.taskFilter || 'open';
  const kt = ctx.kpiTasks || {};
  const fb = { open: kt.open_task_ids, in_progress: kt.in_progress_task_ids, review: kt.review_task_ids, queued: kt.queued_task_ids, overdue: kt.overdue_task_ids, done_window: kt.done_in_window_task_ids };
  return { window: activeWin, scope: 'kpi_tasks', task_filter: tf, limit, fallbackIds: Array.isArray(fb[tf]) ? fb[tf] : [] };
 }
 return null;
}

function execDrilldownCacheKey(p) {
 return [p.window || '7d', p.scope || '', p.org_id != null ? String(p.org_id) : '', p.business_id != null ? String(p.business_id) : '', p.unlinked_category || '', p.task_filter || '', String(p.limit || 100)].join('|');
}

function execBuildDrilldownFallbackItems(ids) {
 const snapById = new Map();
 for (const tk of execAllSnapshotTasks()) {
  if (tk && tk.id != null) snapById.set(Number(tk.id), tk);
 }
 const seen = new Set();
 const out = [];
 for (const rawId of (Array.isArray(ids) ? ids : [])) {
  const tid = Number(rawId);
  if (!Number.isInteger(tid) || tid <= 0 || seen.has(tid)) continue;
  seen.add(tid);
  out.push(snapById.get(tid) || { id: tid, title: execT('업무 #' + tid, 'Task #' + tid), status: '', assignees: [], _fallbackOnly: true });
 }
 return out;
}

const EXEC_MAX_DRIFT_RESETS = 2;

function execTaskIdArraysEqual(a, b) {
 if (!Array.isArray(a) || !Array.isArray(b) || a.length !== b.length) return false;
 for (let i = 0; i < a.length; i += 1) {
  if (Number(a[i]) !== Number(b[i])) return false;
 }
 return true;
}

async function fetchExecDrilldownTasks(params, append, _driftResetDepth) {
 const dd = execDrawersState.drilldown;
 const st = dd.tasks;
 if (!params) return;
 const key = execDrilldownCacheKey(params);
 const resetDepth = Math.max(0, Number(_driftResetDepth) || 0);

 if (!append && resetDepth === 0 && dd.cache && dd.cache.has(key)) {
  Object.assign(st, dd.cache.get(key), { key, loading: false, loadingMore: false, error: '', inFlightKey: '', driftResets: 0 });
  renderExecDrilldownDrawer();
  return;
 }
 if (resetDepth === 0 && st.inFlightKey === key && ((append && st.loadingMore) || (!append && st.loading))) return;

 const offset = append ? st.items.length : 0;
 const prevTaskIds = append && offset > 0 && Array.isArray(st.taskIds) ? st.taskIds.map(Number) : null;
 const reqSeq = ++st.seq;
 st.key = key;
 st.inFlightKey = key;
 st.error = '';
 st.fallbackUsed = false;
 if (append) {
  st.loadingMore = true;
 } else {
  if (resetDepth === 0) st.driftResets = 0;
  const lim = params.limit || 100;
  if (resetDepth > 0) {
   st.items = [];
   st.taskIds = [];
   st.total = 0;
   st.hasMore = false;
  } else {
   const seedIds = Array.isArray(params.fallbackIds) ? params.fallbackIds.map(Number).filter(n => Number.isInteger(n) && n > 0) : [];
   st.items = seedIds.length ? execBuildDrilldownFallbackItems(seedIds.slice(0, lim)) : [];
   st.taskIds = seedIds;
   st.total = seedIds.length;
   st.hasMore = seedIds.length > st.items.length;
  }
  st.offset = 0;
  st.limit = lim;
  st.loading = true;
  st.loadingMore = false;
 }
 renderExecDrilldownDrawer();

 const applyFallback = () => {
  const ids = Array.isArray(params.fallbackIds) ? params.fallbackIds.map(Number).filter(n => Number.isInteger(n) && n > 0) : [];
  const items = execBuildDrilldownFallbackItems(ids);
  st.items = items;
  st.taskIds = ids;
  st.total = items.length;
  st.offset = 0;
  st.hasMore = false;
  st.fallbackUsed = true;
  st.error = '';
 };

 if (typeof api !== 'function') {
  applyFallback();
  st.loading = false;
  st.loadingMore = false;
  st.inFlightKey = '';
  renderExecDrilldownDrawer();
  return;
 }

 try {
  const qs = new URLSearchParams();
  qs.set('window', params.window || '7d');
  qs.set('scope', params.scope);
  if (params.org_id != null) qs.set('org_id', String(params.org_id));
  if (params.business_id != null) qs.set('business_id', String(params.business_id));
  if (params.unlinked_category) qs.set('unlinked_category', params.unlinked_category);
  if (params.task_filter) qs.set('task_filter', params.task_filter);
  qs.set('limit', String(params.limit || 100));
  qs.set('offset', String(offset));

  const res = await api('/api/executive-overview/tasks?' + qs.toString());
  if (reqSeq !== st.seq || st.key !== key) return;
  const pageItems = Array.isArray(res && res.items) ? res.items : [];
  const nextTaskIds = Array.isArray(res && res.task_ids) ? res.task_ids.map(Number) : null;
  if (append && offset > 0 && prevTaskIds !== null && nextTaskIds !== null && !execTaskIdArraysEqual(prevTaskIds, nextTaskIds)) {
   if (dd.cache) dd.cache.delete(key);
   if (execNum(st.driftResets) < EXEC_MAX_DRIFT_RESETS && resetDepth < EXEC_MAX_DRIFT_RESETS) {
    st.driftResets = execNum(st.driftResets) + 1;
    st.inFlightKey = '';
    st.loadingMore = false;
    await fetchExecDrilldownTasks(params, false, resetDepth + 1);
    return;
   }
   st.error = execT('목록이 연속 변경되어 자동 재조회를 중단했습니다. 다시 시도해 주세요.', 'Task list kept changing during pagination. Please retry.');
   return;
  }
  if (append) {
   st.driftResets = 0;
   const seen = new Set(st.items.map(it => Number(it.id)));
   for (const it of pageItems) {
    if (it && !seen.has(Number(it.id))) {
     seen.add(Number(it.id));
     st.items.push(it);
    }
   }
  } else {
   st.items = pageItems;
  }
  st.taskIds = nextTaskIds !== null ? nextTaskIds : st.items.map(it => Number(it.id));
  st.total = execNum(res && res.total != null ? res.total : st.taskIds.length);
  st.offset = execNum(res && res.offset != null ? res.offset : offset);
  st.limit = execNum(res && res.limit != null ? res.limit : (params.limit || 100));
  st.hasMore = Boolean(res && res.has_more && st.items.length < st.total);
  st.error = '';
  if (dd.cache) {
   dd.cache.set(key, { items: st.items.slice(), taskIds: st.taskIds.slice(), total: st.total, offset: st.offset, limit: st.limit, hasMore: st.hasMore, fallbackUsed: false });
  }
 } catch (err) {
  if (reqSeq !== st.seq || st.key !== key) return;
  const status = err && Number(err.status);
  if (status === 404) {
   applyFallback();
  } else {
   st.error = (err && err.message) ? String(err.message) : execT('업무 목록을 불러오지 못했습니다.', 'Failed to load drilldown tasks.');
  }
 } finally {
  if (reqSeq === st.seq) {
   st.loading = false;
   st.loadingMore = false;
   st.inFlightKey = '';
   renderExecDrilldownDrawer();
  }
 }
}

function execTriggerDrilldownTasksFetch(append) {
 const params = execBuildDrilldownTaskParams();
 if (params) void fetchExecDrilldownTasks(params, Boolean(append));
}

function openExecDrilldown(kind, payload, triggerEl) {
 const dd = execDrawersState.drilldown;
 const prevSeq = dd.tasks ? execNum(dd.tasks.seq) : 0;
 dd.kind = execStr(kind);
 dd.payload = payload || {};
 dd.taskFilter = execStr(dd.payload.initialTaskFilter) || (dd.kind === 'kpi_tasks' ? 'open' : 'all');
 dd.focusSection = execStr(dd.payload.focusSection);
 dd.unlinkedCategory = 'all';
 dd.cache = new Map();
 dd.tasks = {
  key: '', items: [], taskIds: [], total: 0, offset: 0, limit: Math.max(1, Math.min(500, Number(dd.pageLimit) || 100)),
  hasMore: false, loading: false, loadingMore: false, error: '', fallbackUsed: false, seq: prevSeq + 1, inFlightKey: '', driftResets: 0,
 };
 const drawer = execEnsureDrawerNode('execDrilldownDrawer', 'execDrilldownTitle');
 renderExecDrilldownDrawer();
 execShowDrawer('drilldown', drawer, triggerEl);
 if (dd.focusSection) {
  requestAnimationFrame(() => {
   const sec = drawer.querySelector('[data-exec-section="' + dd.focusSection.replace(/"/g, '') + '"]');
   if (sec && typeof sec.scrollIntoView === 'function') { try { sec.scrollIntoView({ block: 'nearest' }); } catch {} }
  });
 }
 execTriggerDrilldownTasksFetch(false);
}

function execRenderTaskRowItem(tk) {
 const li = execEl('li', 'exec-d-item');
 li.dataset.execTaskId = String(tk.id);
 const main = execEl('div', 'exec-d-item-main');
 const top = execEl('div', 'exec-d-item-top');
 const statusLabels = { queued: execT('대기', 'Queued'), in_progress: execT('진행 중', 'In progress'), review: execT('검토 대기', 'Review'), done: execT('완료', 'Done') };
 if (tk.status) {
  const tone = tk.status === 'review' ? 'is-amber' : tk.status === 'done' ? 'is-teal' : '';
  top.append(execEl('span', 'exec-tag ' + tone, statusLabels[tk.status] || execStr(tk.status)));
 }
 if (tk.is_overdue) top.append(execEl('span', 'exec-tag is-red', execT('기한 초과', 'Overdue')));
 const titleText = tk._fallbackOnly ? execStr(tk.title || execT('업무 #' + tk.id, 'Task #' + tk.id)) : ('#' + tk.id + ' ' + execStr(tk.title || execT('제목 없음', 'Untitled')));
 top.append(execEl('span', 'exec-d-item-title', titleText));
 main.append(top);
 if (!tk._fallbackOnly) {
  const labels = Array.isArray(tk.assignee_labels) && tk.assignee_labels.length ? tk.assignee_labels : (Array.isArray(tk.assignees) ? tk.assignees.map(execPeerLabelById) : []);
  const metaParts = [labels.length ? labels.join(', ') : execT('담당 미지정', 'Unassigned')];
  if (tk.due_at) metaParts.push(execT('마감 ', 'Due ') + execShortDateKst(tk.due_at));
  if (tk.status === 'done' && tk.completed_at) metaParts.push(execT('완료 ', 'Done ') + execShortDateKst(tk.completed_at));
  main.append(execEl('div', 'exec-d-item-meta', metaParts.join(' · ')));
 }
 const acts = execEl('div', 'exec-d-item-acts');
 acts.append(execBtn('exec-mini-btn', execT('업무 상세', 'Task Detail'), ev => execOpenTaskSafe(tk.id, ev.currentTarget)));
 if (tk.room_id) acts.append(execBtn('exec-mini-btn', execT('대화방', 'Room'), () => execOpenRoomSafe(tk.room_id)));
 li.append(main, acts);
 return li;
}

function execRenderDrilldownTaskSection(opts) {
 const st = execDrawersState.drilldown.tasks;
 const sec = execEl('section', 'exec-d-section');
 sec.dataset.execTasksScope = execStr(opts.scope || '');
 sec.dataset.execTasksLoaded = st.loading ? 'false' : 'true';
 sec.setAttribute('aria-busy', st.loading || st.loadingMore ? 'true' : 'false');

 const displayTotal = st.loading && !st.items.length ? execNum(opts.expectedCount != null ? opts.expectedCount : st.total) : execNum(st.total);
 sec.append(execEl('h3', 'exec-d-section-title', opts.titlePrefix + ' (' + displayTotal + ')'));

 if (Array.isArray(opts.chips) && opts.chips.length) {
  const bar = execEl('div', 'exec-room-chips');
  for (const ch of opts.chips) {
   const attrs = { 'aria-pressed': String(ch.active) };
   if (ch.attrName) attrs[ch.attrName] = ch.id;
   bar.append(execBtn('exec-room-chip', ch.label, () => ch.onSelect(ch.id), attrs));
  }
  sec.append(bar);
 }

 if (st.error) {
  const errBox = execEl('div', 'exec-drawer-status is-error');
  errBox.setAttribute('role', 'alert');
  errBox.append(document.createTextNode(st.error + ' '), execBtn('exec-mini-btn', execT('다시 시도', 'Retry'), () => {
   if (execDrawersState.drilldown.cache) execDrawersState.drilldown.cache.clear();
   st.driftResets = 0;
   execTriggerDrilldownTasksFetch(false);
  }));
  sec.append(errBox);
  return sec;
 }
 if (st.loading && !st.items.length) {
  sec.append(execEl('p', 'exec-empty-msg', execT('서버 SSOT 업무 목록을 불러오는 중…', 'Loading authoritative tasks…')));
  return sec;
 }
 if (!st.items.length) {
  sec.append(execEl('p', 'exec-empty-msg', opts.emptyText));
  return sec;
 }

 const ul = execEl('ul', 'exec-d-list');
 for (const tk of st.items) ul.append(execRenderTaskRowItem(tk));
 sec.append(ul);

 if (st.hasMore) {
  const rem = Math.max(0, st.total - st.items.length);
  const moreBtn = execBtn(
   'exec-mini-btn',
   st.loadingMore ? execT('불러오는 중…', 'Loading…') : execT('더 보기 (남은 ' + rem + '건)', 'Load more (' + rem + ' remaining)'),
   () => execTriggerDrilldownTasksFetch(true),
   { 'data-exec-load-more': '1' },
  );
  moreBtn.disabled = st.loadingMore;
  sec.append(moreBtn);
 }
 return sec;
}

function renderExecDrilldownDrawer() {
 const drawer = $('execDrilldownDrawer');
 if (!drawer) return;
 const dd = execDrawersState.drilldown;
 const { kind, payload } = dd;
 const data = execActiveOverviewData();
 const winLabel = execWindowLabel(data.window || execV4State.window);

 let heading = (payload && payload.title) || execT('상세 보기', 'Detail View');
 let subtitle = execStr(data.range_label_kst).replace(/\u2014/g, '-') + ' · ' + winLabel;

 const { head, titleEl, subEl } = execMakeDrawerHead('execDrilldownTitle', 'execDrilldownClose', execT('상세 패널 닫기', 'Close detail drawer'));
 const body = execEl('div', 'exec-drawer-body');
 const foot = execEl('footer', 'exec-drawer-foot');

 if (kind === 'org_detail') {
  const org = execResolveDrilldownContext('org_detail', payload, data).org || {};
  heading = execStr(org.name || execT('조직 상세', 'Org Detail'));
  subtitle = (org.lead_summary || '') + ' · ' + winLabel;

  const summary = execEl('section', 'exec-d-section');
  const kpiRow = execEl('div', 'exec-kpi-mini-row');
  kpiRow.append(
   execMiniKpiBox(execT('배정 봇', 'Assigned Bots'), execNum(org.bot_count)),
   execMiniKpiBox(execT('완료 / 계획', 'Done / Plan'), execNum(org.window_done) + ' / ' + execNum(org.window_planned)),
   execMiniKpiBox(execT('진행 / 검토 / 지연', 'Act / Rev / Late'), execNum(org.in_progress) + ' / ' + execNum(org.review) + ' / ' + execNum(org.overdue)),
  );
  summary.append(kpiRow);
  body.append(summary);

  if (dd.focusSection === 'status' || (org.status_badge && org.status_badge !== 'normal')) {
   const stSec = execEl('section', 'exec-d-section' + (dd.focusSection === 'status' ? ' is-focused' : ''));
   stSec.dataset.execSection = 'status';
   const stInfo = execOrgStatusTag(org);
   const stHead = execEl('div', 'exec-d-section-head');
   stHead.append(execEl('h3', 'exec-d-section-title', execT('상태 원인 · 조치', 'Status Cause & Action')), execEl('span', 'exec-tag ' + stInfo.cls, stInfo.text));
   const blkBots = Array.isArray(org.blocked_bot_ids) ? org.blocked_bot_ids : [];
   const reasonText = org.status_badge === 'blocked'
    ? execT('막힘/어댑터 저하 봇: ' + (blkBots.length ? blkBots.map(execPeerLabelById).join(', ') : execNum(org.blocked) + '개') + ' · 지연 ' + execNum(org.overdue) + '건', 'Blocked/degraded bots: ' + (blkBots.length ? blkBots.map(execPeerLabelById).join(', ') : String(execNum(org.blocked))))
    : org.status_badge === 'delayed' ? execT('마감 기한을 초과한 업무가 ' + execNum(org.overdue) + '건 있습니다.', execNum(org.overdue) + ' overdue tasks in this org.')
    : org.status_badge === 'waiting' ? execT('대표님 완료 검토 대기 업무가 ' + execNum(org.review) + '건 있습니다.', execNum(org.review) + ' tasks awaiting review.')
    : org.status_badge === 'unassigned' ? execT('조직에 배정되지 않은 봇/업무입니다. 조직 설정에서 배정할 수 있습니다.', 'Bots/tasks not yet assigned to an org unit.')
    : execT('현재 막힘·지연·검토 대기 없이 정상 실행 중입니다.', 'Running normally with no blockers or overdue tasks.');
   stSec.append(stHead, execEl('p', 'exec-d-item-preview', reasonText));
   const stActs = execEl('div', 'exec-d-item-acts');
   if (blkBots.length) stActs.append(execBtn('exec-mini-btn', execT('봇 전달 큐 점검', 'Inspect Bot Queue'), ev => openExecBotDeliveryDrawer({ botId: blkBots[0] }, ev.currentTarget)));
   if (org.room_id) stActs.append(execBtn('exec-mini-btn', execT('조직 대화방 열기', 'Open Org Room'), () => execOpenRoomSafe(org.room_id)));
   stActs.append(execBtn('exec-mini-btn', execT('조직 설정 편집', 'Edit Org'), () => execOpenCompanyUnitEditor(org.id)));
   stSec.append(stActs);
   body.append(stSec);
  }

  const botIds = Array.isArray(org.bot_ids) ? org.bot_ids : [];
  const botSec = execEl('section', 'exec-d-section' + (dd.focusSection === 'bots' ? ' is-focused' : ''));
  botSec.dataset.execSection = 'bots';
  botSec.append(execEl('h3', 'exec-d-section-title', execT('소속 봇 (' + botIds.length + ')', 'Bots (' + botIds.length + ')')));
  if (!botIds.length) {
   botSec.append(execEl('p', 'exec-empty-msg', execT('이 조직에 배정된 봇이 없습니다.', 'No bots assigned to this org.')));
  } else {
   const ul = execEl('ul', 'exec-d-list');
   const actByBot = (data.activity_time && Array.isArray(data.activity_time.by_bot)) ? data.activity_time.by_bot : [];
   for (const bid of botIds) {
    const ab = actByBot.find(x => x && x.peer_id === bid);
    const li = execEl('li', 'exec-d-item');
    const main = execEl('div', 'exec-d-item-main');
    const utilStr = ab && ab.measured && ab.utilization_pct != null ? (Math.round(ab.utilization_pct) + '%') : execT('미측정', 'Unmeasured');
    main.append(execEl('span', 'exec-d-item-title', execPeerLabelById(bid)), execEl('div', 'exec-d-item-meta', bid + ' · ' + execT('가동률 ', 'Util ') + utilStr));
    const acts = execEl('div', 'exec-d-item-acts');
    acts.append(
     execBtn('exec-mini-btn', execT('대화방', 'Chat'), () => execOpenRoomSafe('direct:' + bid)),
     execBtn('exec-mini-btn', execT('봇 관리', 'Inspect'), () => execInspectBotSafe(bid)),
    );
    li.append(main, acts);
    ul.append(li);
   }
   botSec.append(ul);
  }
  body.append(botSec);

  const curFilter = dd.taskFilter || 'all';
  const orgChips = [
   ['all', execT('기간 전체 (' + execNum(org.window_planned) + ')', 'Window All (' + execNum(org.window_planned) + ')'), execNum(org.window_planned)],
   ['in_progress', execT('진행 (' + execNum(org.in_progress) + ')', 'Active (' + execNum(org.in_progress) + ')'), execNum(org.in_progress)],
   ['review', execT('검토 (' + execNum(org.review) + ')', 'Review (' + execNum(org.review) + ')'), execNum(org.review)],
   ['overdue', execT('지연 (' + execNum(org.overdue) + ')', 'Overdue (' + execNum(org.overdue) + ')'), execNum(org.overdue)],
   ['done_window', execT('기간 완료 (' + execNum(org.window_done) + ')', 'Done (' + execNum(org.window_done) + ')'), execNum(org.window_done)],
  ];
  const taskSec = execRenderDrilldownTaskSection({
   scope: 'org',
   titlePrefix: execT('연결된 업무', 'Linked Tasks'),
   expectedCount: (orgChips.find(c => c[0] === curFilter) || orgChips[0])[2],
   emptyText: execT('선택한 기간과 조건에 해당하는 조직 업무가 없습니다.', 'No tasks match this org and window filter.'),
   chips: orgChips.map(([id, label]) => ({
    id, label, attrName: 'data-exec-task-filter', active: curFilter === id,
    onSelect: next => { dd.taskFilter = next; execTriggerDrilldownTasksFetch(false); },
   })),
  });
  taskSec.dataset.execSection = 'tasks';
  if (dd.focusSection === 'tasks') taskSec.classList.add('is-focused');
  body.append(taskSec);

  foot.append(execEl('span', 'exec-d-item-meta', winLabel), execBtn('exec-cta-btn', execT('회사 조직 · 역할 편집', 'Edit Org Unit'), () => execOpenCompanyUnitEditor(org.id)));
 } else if (kind === 'kpi_orgs') {
  const orgs = Array.isArray(data.orgs) ? data.orgs : [];
  const sec = execEl('section', 'exec-d-section');
  sec.append(execEl('h3', 'exec-d-section-title', execT('전체 조직 목록 (' + orgs.length + ')', 'All Organizations (' + orgs.length + ')')));
  if (!orgs.length) {
   sec.append(execEl('p', 'exec-empty-msg', execT('등록된 조직이 없습니다. 회사 설정에서 첫 조직을 등록하세요.', 'No org units registered yet.')));
  } else {
   const ul = execEl('ul', 'exec-d-list');
   for (const org of orgs) {
    const li = execEl('li', 'exec-d-item');
    const main = execEl('div', 'exec-d-item-main');
    const top = execEl('div', 'exec-d-item-top');
    const st = execOrgStatusTag(org);
    top.append(execEl('span', 'exec-d-item-title', org.name), execEl('span', 'exec-tag ' + st.cls, st.text));
    main.append(top, execEl('div', 'exec-d-item-meta', execT('봇 ' + execNum(org.bot_count) + ' · 완료/계획 ' + execNum(org.window_done) + '/' + execNum(org.window_planned) + ' · 진행 ' + execNum(org.in_progress) + ' · 검토 ' + execNum(org.review), 'Bots ' + execNum(org.bot_count) + ' · Done ' + execNum(org.window_done) + '/' + execNum(org.window_planned))));
    li.append(main, execBtn('exec-mini-btn', execT('상세 ›', 'Detail ›'), ev => openExecDrilldown('org_detail', { org }, ev.currentTarget)));
    ul.append(li);
   }
   sec.append(ul);
  }
  body.append(sec);
  foot.append(execEl('span', 'exec-d-item-meta', winLabel), execBtn('exec-cta-btn', execT('회사 조직 설정 열기', 'Open Org Settings'), () => execOpenCompanyUnitEditor(null)));
 } else if (kind === 'business_detail') {
  const biz = execResolveDrilldownContext('business_detail', payload, data).biz;
  heading = biz ? execStr(biz.name) : execT('사업 상세', 'Business Detail');
  subtitle = biz && biz.goal ? execStr(biz.goal) : execT('사업 성과 지표 · 연결 작업', 'Business measures & linked tasks');

  if (!biz) {
   const sec = execEl('section', 'exec-d-section');
   sec.append(execEl('p', 'exec-empty-msg', execT('선택한 사업 정보를 찾을 수 없습니다.', 'Business unit not found.')));
   body.append(sec);
  } else {
   if (dd.focusSection === 'status' || biz.status === 'warning' || biz.status === 'unmeasured') {
    const stSec = execEl('section', 'exec-d-section' + (dd.focusSection === 'status' ? ' is-focused' : ''));
    stSec.dataset.execSection = 'status';
    const stInfo = execBizStatusTag(biz);
    const stHead = execEl('div', 'exec-d-section-head');
    stHead.append(execEl('h3', 'exec-d-section-title', execT('상태 판정 근거 · 조치', 'Status Reason & Action')), execEl('span', 'exec-tag ' + stInfo.cls, stInfo.text));
    stSec.append(stHead, execEl('p', 'exec-d-item-preview', execStr(biz.status_reason || biz.unmeasured_reason || execT('정상 추적 중', 'On track'))));
    stSec.append(execBtn('exec-mini-btn', execT('사업 목표 · 지표 편집', 'Edit Business Goal'), () => execOpenCompanyUnitEditor(biz.id)));
    body.append(stSec);
   }

   const measSec = execEl('section', 'exec-d-section' + (dd.focusSection === 'measures' ? ' is-focused' : ''));
   measSec.dataset.execSection = 'measures';
   measSec.append(execEl('h3', 'exec-d-section-title', execT('결과 지표 (자체 측정 기간 보존)', 'Result Measures (Native Window Preserved)')));
   const measures = Array.isArray(biz.measures) && biz.measures.length ? biz.measures : [];
   if (!measures.length) {
    measSec.append(execEl('p', 'exec-empty-msg', execT('등록된 결과 지표가 없습니다. 사업 설정에서 지표와 목표값을 등록해 주세요.', 'No result measures configured yet.')));
   } else {
    const ul = execEl('ul', 'exec-d-list');
    for (const m of measures) {
     const li = execEl('li', 'exec-d-item');
     const main = execEl('div', 'exec-d-item-main');
     const top = execEl('div', 'exec-d-item-top');
     top.append(execEl('span', 'exec-d-item-title', execStr(m.name)), execEl('span', 'exec-tag', execMeasureWindowLabel(m.window)));
     if (m.self_read) top.append(execEl('span', 'exec-tag is-amber', execT('자체 측정', 'Self-read')));
     const curStr = execFormatNumber(m.current_value, m.unit_label);
     const tgtStr = m.target_value != null ? execFormatNumber(m.target_value, m.unit_label) : execT('목표 미설정', 'No target');
     main.append(
      top,
      execEl('p', 'exec-d-item-preview', execT('현재 ', 'Current ') + curStr + ' / ' + execT('목표 ', 'Target ') + tgtStr),
      execEl('div', 'exec-d-item-meta', [
       m.source ? (execT('출처: ', 'Source: ') + execStr(m.source)) : '',
       m.read_at ? (execT('최근 측정: ', 'Last read: ') + execFormatTimeShort(m.read_at)) : execT('측정 기록 없음', 'No reading yet'),
       m.target_by ? (execT('목표일: ', 'Target by: ') + execStr(m.target_by)) : '',
      ].filter(Boolean).join(' · ')),
     );
     li.append(main);
     ul.append(li);
    }
    measSec.append(ul);
   }
   body.append(measSec);

   const schedSec = execEl('section', 'exec-d-section' + (dd.focusSection === 'schedule' ? ' is-focused' : ''));
   schedSec.dataset.execSection = 'schedule';
   schedSec.append(execEl('h3', 'exec-d-section-title', execT('기한 · 회차 평가 일정', 'Target & Review Schedule')));
   const sRow = execEl('div', 'exec-kpi-mini-row');
   sRow.append(
    execMiniKpiBox(execT('목표 기한', 'Target By'), biz.target_by ? execStr(biz.target_by) : execT('미설정', 'Unset')),
    execMiniKpiBox(execT('차기 평가일', 'Review At'), biz.review_at ? execFormatTimeShort(biz.review_at) : execT('미예정', 'None')),
    execMiniKpiBox(execT('회차 상태', 'Cycle'), execStr(biz.cycle_state || 'none')),
   );
   schedSec.append(sRow);
   body.append(schedSec);

   const stepIds = (biz.task_steps && Array.isArray(biz.task_steps.linked_task_ids)) ? biz.task_steps.linked_task_ids : [];
   const stepsSec = execRenderDrilldownTaskSection({
    scope: 'business',
    titlePrefix: execT('연결된 작업 단계', 'Linked Work Steps'),
    expectedCount: stepIds.length,
    emptyText: execT('이 사업에 명시적으로 연결된 작업(business_unit_id 또는 회차 베팅)이 없습니다.', 'No tasks explicitly linked to this business yet.'),
   });
   stepsSec.dataset.execSection = 'steps';
   if (dd.focusSection === 'steps') stepsSec.classList.add('is-focused');
   if (!stepIds.length) {
    const linkActs = execEl('div', 'exec-d-item-acts');
    linkActs.append(
     execBtn('exec-cta-btn', execT('업무 현황판에서 연결', 'Link Tasks on Board'), () => { closeAllExecDrawers(false); if (typeof setBoardMode === 'function') setBoardMode(true); }),
     execBtn('exec-mini-btn', execT('사업 설정 열기', 'Edit Business'), () => execOpenCompanyUnitEditor(biz.id)),
    );
    stepsSec.append(linkActs);
   }
   body.append(stepsSec);
  }

  foot.append(
   execEl('span', 'exec-d-item-meta', biz && biz.measure_window ? execMeasureWindowLabel(biz.measure_window) : ''),
   execBtn('exec-cta-btn', execT('사업 목표 · 지표 편집', 'Edit Business Goal'), () => execOpenCompanyUnitEditor(biz ? biz.id : null)),
  );
 } else if (kind === 'kpi_businesses') {
  const businesses = Array.isArray(data.businesses) ? data.businesses : [];
  const sec = execEl('section', 'exec-d-section');
  sec.append(execEl('h3', 'exec-d-section-title', execT('사업 포트폴리오 (' + businesses.length + ')', 'Businesses (' + businesses.length + ')')));
  if (!businesses.length) {
   sec.append(execEl('p', 'exec-empty-msg', execT('등록된 사업이 없습니다. 회사 설정에서 사업 목표와 결과 지표를 추가하세요.', 'No business units registered yet.')));
  } else {
   const ul = execEl('ul', 'exec-d-list');
   for (const biz of businesses) {
    const li = execEl('li', 'exec-d-item');
    const main = execEl('div', 'exec-d-item-main');
    const top = execEl('div', 'exec-d-item-top');
    const st = execBizStatusTag(biz);
    top.append(execEl('span', 'exec-d-item-title', biz.name), execEl('span', 'exec-tag ' + st.cls, st.text));
    if (biz.measure_window) top.append(execEl('span', 'exec-tag', execMeasureWindowLabel(biz.measure_window)));
    const valLine = biz.current_value != null
     ? (execFormatNumber(biz.current_value, biz.unit_label) + (biz.target_value != null ? ' / ' + execFormatNumber(biz.target_value, biz.unit_label) : ''))
     : execT('미측정', 'Unmeasured');
    main.append(top, execEl('div', 'exec-d-item-meta', [biz.measure_name || biz.goal, valLine, biz.read_at ? execShortDateKst(biz.read_at) : ''].filter(Boolean).join(' · ')));
    li.append(main, execBtn('exec-mini-btn', execT('상세 ›', 'Detail ›'), ev => openExecDrilldown('business_detail', { business: biz }, ev.currentTarget)));
    ul.append(li);
   }
   sec.append(ul);
  }
  body.append(sec);
  foot.append(execEl('span', 'exec-d-item-meta', execT('재무 지표: 미연결', 'Financials: Unlinked')), execBtn('exec-cta-btn', execT('회사 목표 · 지표 편집', 'Configure Businesses'), () => execOpenCompanyUnitEditor(null)));
 } else if (kind === 'matrix_cell') {
  const ctx = execResolveDrilldownContext('matrix_cell', payload, data);
  const cell = ctx.cell || {};
  const ids = Array.isArray(cell.task_ids) ? cell.task_ids : [];
  heading = execStr(payload.org_name) + ' × ' + execStr(payload.business_name);
  subtitle = execT('이중 연결된 활성 업무 ' + ids.length + '건', ids.length + ' dual-linked active tasks');

  body.append(execRenderDrilldownTaskSection({
   scope: 'matrix_cell',
   titlePrefix: execT('해당 셀 활성 업무', 'Matching Active Tasks'),
   expectedCount: ids.length,
   emptyText: execT('이 조직과 사업에 양쪽 모두 연결된 활성 업무가 없습니다. 업무 상세에서 조직과 사업을 연결하면 이곳에 자동 집계됩니다.', 'No active tasks are dual-linked to both this org and business yet.'),
  }));

  foot.append(
   execEl('span', 'exec-d-item-meta', cell.has_blocked ? execT('지연 또는 막힘 포함', 'Includes blocked/overdue') : execT('정상 진행 중', 'Active')),
   execBtn('exec-cta-btn', execT('업무 현황판으로 이동', 'Open Task Board'), () => { closeAllExecDrawers(false); if (typeof setBoardMode === 'function') setBoardMode(true); }),
  );
 } else if (kind === 'matrix_unlinked') {
  const u = execResolveDrilldownContext('matrix_unlinked', payload, data).unlinked || {};
  heading = execT('조직 × 사업 미연결 활성 업무', 'Unlinked Active Tasks');
  subtitle = execT('양쪽 연결이 확인되지 않아 매트릭스에서 제외된 활성 업무', 'Excluded from matrix until both org and business links are verified');

  const summarySec = execEl('section', 'exec-d-section');
  const row = execEl('div', 'exec-kpi-mini-row');
  row.append(
   execMiniKpiBox(execT('사업 미연결', 'Missing Biz'), execNum(u.missing_business_count)),
   execMiniKpiBox(execT('조직 미연결', 'Missing Org'), execNum(u.missing_org_count)),
   execMiniKpiBox(execT('둘 다 미연결', 'Missing Both'), execNum(u.missing_both_count)),
  );
  summarySec.append(row);
  body.append(summarySec);

  const curCat = dd.unlinkedCategory || 'all';
  const catChips = [
   ['all', execT('전체 (' + execNum(u.total_unlinked_active) + ')', 'All (' + execNum(u.total_unlinked_active) + ')'), execNum(u.total_unlinked_active)],
   ['missing_business', execT('사업 미연결 (' + execNum(u.missing_business_count) + ')', 'Missing Biz (' + execNum(u.missing_business_count) + ')'), execNum(u.missing_business_count)],
   ['missing_org', execT('조직 미연결 (' + execNum(u.missing_org_count) + ')', 'Missing Org (' + execNum(u.missing_org_count) + ')'), execNum(u.missing_org_count)],
   ['missing_both', execT('둘 다 미연결 (' + execNum(u.missing_both_count) + ')', 'Missing Both (' + execNum(u.missing_both_count) + ')'), execNum(u.missing_both_count)],
  ];
  body.append(execRenderDrilldownTaskSection({
   scope: 'matrix_unlinked',
   titlePrefix: execT('미연결 활성 업무 목록', 'Unlinked Active Tasks'),
   expectedCount: (catChips.find(c => c[0] === curCat) || catChips[0])[2],
   emptyText: execT('해당 분류의 미연결 활성 업무가 없습니다.', 'No unlinked active tasks in this category.'),
   chips: catChips.map(([id, label]) => ({
    id, label, attrName: 'data-exec-unlinked-cat', active: curCat === id,
    onSelect: next => { dd.unlinkedCategory = next; execTriggerDrilldownTasksFetch(false); },
   })),
  }));

  foot.append(
   execEl('span', 'exec-d-item-meta', execT('총 미연결 ' + execNum(u.total_unlinked_active) + '건', 'Total unlinked: ' + execNum(u.total_unlinked_active))),
   execBtn('exec-cta-btn', execT('업무 현황판에서 정리', 'Organize on Board'), () => { closeAllExecDrawers(false); if (typeof setBoardMode === 'function') setBoardMode(true); }),
  );
 } else if (kind === 'kpi_tasks') {
  const kt = execResolveDrilldownContext('kpi_tasks', payload, data).kpiTasks || {};
  const curFilter = dd.taskFilter || 'open';
  const kpiChips = [
   ['open', execT('전체 활성 (' + execNum(kt.open) + ')', 'All Open (' + execNum(kt.open) + ')'), execNum(kt.open)],
   ['in_progress', execT('진행 중 (' + execNum(kt.in_progress) + ')', 'In Progress (' + execNum(kt.in_progress) + ')'), execNum(kt.in_progress)],
   ['review', execT('검토 대기 (' + execNum(kt.review) + ')', 'Review (' + execNum(kt.review) + ')'), execNum(kt.review)],
   ['queued', execT('대기 (' + execNum(kt.queued) + ')', 'Queued (' + execNum(kt.queued) + ')'), execNum(kt.queued)],
   ['overdue', execT('기한 초과 (' + execNum(kt.overdue) + ')', 'Overdue (' + execNum(kt.overdue) + ')'), execNum(kt.overdue)],
   ['done_window', execT('기간 완료 (' + execNum(kt.done_in_window) + ')', 'Window Done (' + execNum(kt.done_in_window) + ')'), execNum(kt.done_in_window)],
  ];
  body.append(execRenderDrilldownTaskSection({
   scope: 'kpi_tasks',
   titlePrefix: execT('업무 목록', 'Tasks'),
   expectedCount: (kpiChips.find(c => c[0] === curFilter) || kpiChips[0])[2],
   emptyText: execT('해당 조건의 업무가 없습니다.', 'No tasks match this filter.'),
   chips: kpiChips.map(([id, label]) => ({
    id, label, attrName: 'data-exec-task-filter', active: curFilter === id,
    onSelect: next => { dd.taskFilter = next; execTriggerDrilldownTasksFetch(false); },
   })),
  }));

  foot.append(
   execEl('span', 'exec-d-item-meta', winLabel),
   execBtn('exec-cta-btn', execT('업무 현황판 열기', 'Open Task Board'), () => { closeAllExecDrawers(false); if (typeof setBoardMode === 'function') setBoardMode(true); }),
  );
 } else if (kind === 'kpi_decisions') {
  const decisions = Array.isArray(data.decisions) ? data.decisions : [];
  const sec = execEl('section', 'exec-d-section');
  sec.append(execEl('h3', 'exec-d-section-title', execT('결정 대기 전체 (' + decisions.length + '건)', 'All Pending Decisions (' + decisions.length + ')')));
  if (!decisions.length) {
   sec.append(execEl('p', 'exec-empty-msg', execT('현재 결정 대기 중인 항목이 없습니다.', 'No pending decisions.')));
  } else {
   const ul = execEl('ul', 'exec-d-list');
   for (const dec of decisions) {
    const li = execEl('li', 'exec-d-item');
    const main = execEl('div', 'exec-d-item-main');
    const top = execEl('div', 'exec-d-item-top');
    top.append(execEl('span', 'exec-tag ' + execDecisionTagTone(dec), execStr(dec.category_label || dec.category)), execEl('span', 'exec-d-item-title', execStr(dec.title)));
    main.append(top);
    if (dec.detail) main.append(execEl('p', 'exec-d-item-preview', execStr(dec.detail)));
    li.append(main, execBtn('exec-mini-btn', execDecisionActionLabel(dec), ev => { closeAllExecDrawers(false); execHandleDecisionAction(dec, ev.currentTarget); }));
    ul.append(li);
   }
   sec.append(ul);
  }
  body.append(sec);
  foot.append(execEl('span', 'exec-d-item-meta', execT('모든 결정은 확인 모달에서 실행됩니다.', 'All actions open a confirmation modal.')));
 } else if (kind === 'decision_detail') {
  const dec = payload.decision || {};
  heading = execStr(dec.title || execT('결정 상세', 'Decision Detail'));
  subtitle = execStr(dec.category_label || '');
  const sec = execEl('section', 'exec-d-section');
  sec.append(execEl('p', 'exec-d-item-preview', execStr(dec.detail || execT('세부 내용이 없습니다.', 'No additional details.'))));
  const acts = execEl('div', 'exec-d-item-acts');
  const roomTarget = dec.room_id || (dec.bot_id ? 'direct:' + dec.bot_id : 'direct:hubbot');
  acts.append(execBtn('exec-cta-btn', execT('대화방 열기', 'Open Room'), () => execOpenRoomSafe(roomTarget)));
  if (dec.task_id) acts.append(execBtn('exec-mini-btn', execT('업무 상세 열기', 'Open Task Detail'), ev => execOpenTaskSafe(dec.task_id, ev.currentTarget)));
  sec.append(acts);
  body.append(sec);
  foot.append(execEl('span', 'exec-d-item-meta', execT('원문 대화방 또는 업무 화면에서 처리할 수 있습니다.', 'Act from the source room or task view.')));
 } else if (kind === 'kpi_bots' || kind === 'activity_org' || kind === 'activity_bot') {
  const act = data.activity_time || {};
  let botsList = Array.isArray(act.by_bot) ? act.by_bot : [];
  if (kind === 'activity_org' && payload.orgActivity) {
   const oa = payload.orgActivity;
   heading = execStr(oa.org_name) + ' ' + execT('활동 시간', 'Activity Time');
   botsList = botsList.filter(b => b && b.org_id === oa.org_id && b.org_name === oa.org_name);
  } else if (kind === 'activity_bot' && payload.bot) {
   heading = execStr(payload.bot.label || payload.bot.peer_id) + ' ' + execT('활동 시간', 'Activity Time');
   botsList = [payload.bot];
  }
  const sec = execEl('section', 'exec-d-section');
  sec.append(execEl('h3', 'exec-d-section-title', execT('봇별 실측 활동 내역 (' + botsList.length + ')', 'Observed Bot Activity (' + botsList.length + ')')));
  if (!botsList.length) {
   sec.append(execEl('p', 'exec-empty-msg', execT('표시할 봇이 없습니다.', 'No bots to display.')));
  } else {
   const ul = execEl('ul', 'exec-d-list');
   for (const b of botsList) {
    const li = execEl('li', 'exec-d-item');
    const main = execEl('div', 'exec-d-item-main');
    const top = execEl('div', 'exec-d-item-top');
    const measured = Boolean(act.has_history && b.measured && b.utilization_pct != null);
    top.append(
     execEl('span', 'exec-d-item-title', execStr(b.label || b.peer_id)),
     execEl('span', 'exec-tag ' + (measured ? 'is-teal' : ''), measured ? (execT('가동률 ', 'Util ') + Math.round(b.utilization_pct) + '%') : execT('미측정', 'Unmeasured')),
     execEl('span', 'exec-tag', execT('관측 ', 'Cov ') + Math.round(execNum(b.coverage_pct)) + '%'),
    );
    main.append(top, execEl('div', 'exec-d-item-meta', execT(
     '작업 ' + execNum(b.working_hours) + 'h · 대기 ' + execNum(b.waiting_hours) + 'h · 유휴 ' + execNum(b.idle_hours) + 'h · 오프라인 ' + execNum(b.offline_hours) + 'h · 미측정 ' + execNum(b.unknown_hours) + 'h',
     'Work ' + execNum(b.working_hours) + 'h · Wait ' + execNum(b.waiting_hours) + 'h · Idle ' + execNum(b.idle_hours) + 'h · Off ' + execNum(b.offline_hours) + 'h · Unk ' + execNum(b.unknown_hours) + 'h',
    )));
    const acts = execEl('div', 'exec-d-item-acts');
    acts.append(
     execBtn('exec-mini-btn', execT('대화방', 'Chat'), () => execOpenRoomSafe('direct:' + b.peer_id)),
     execBtn('exec-mini-btn', execT('봇 관리', 'Inspect'), () => execInspectBotSafe(b.peer_id)),
    );
    li.append(main, acts);
    ul.append(li);
   }
   sec.append(ul);
  }
  body.append(sec);
  foot.append(execEl('span', 'exec-d-item-meta', execT('실측 상태 전이 스팬 기반 집계 · 과거 이력 없으면 미측정', 'Based on observed state-transition spans only.')));
 } else {
  const ops = data.operations || {};
  const snap = ops.snapshot || {};
  const l24 = ops.last_24h || {};
  const sec = execEl('section', 'exec-d-section');
  sec.append(execEl('h3', 'exec-d-section-title', execT('실시간 스냅샷 vs 최근 24시간', 'Live Snapshot vs Last 24h')));
  const row = execEl('div', 'exec-kpi-mini-row');
  row.append(
   execMiniKpiBox(execT('사람 확인 대기', 'Human Unread'), execNum(snap.human_unread_total)),
   execMiniKpiBox(execT('봇 전달 대기', 'Bot Delivery'), execNum(snap.bot_delivery_total)),
   execMiniKpiBox(execT('24h 지연/장애', '24h Delays/Err'), execNum(l24.delayed_or_failed_count) + ' / ' + execNum(l24.adapter_error_count)),
  );
  sec.append(row);

  const quickActs = execEl('div', 'exec-d-item-acts');
  quickActs.append(
   execBtn('exec-cta-btn', execT('사람 미확인 큐 열기', 'Open Human Queue'), ev => openExecHumanUnreadDrawer({}, ev.currentTarget)),
   execBtn('exec-cta-btn', execT('봇 전달 대기 큐 열기', 'Open Bot Queue'), ev => openExecBotDeliveryDrawer({}, ev.currentTarget)),
   execBtn('exec-mini-btn', execT('봇 일정표 열기', 'Open Schedule'), () => { closeAllExecDrawers(false); if (typeof setScheduleMode === 'function') setScheduleMode(true); }),
  );
  sec.append(quickActs);
  body.append(sec);

  const opsAlerts = (data.decisions || []).filter(d => d && d.category === 'ops_failure');
  const alertSec = execEl('section', 'exec-d-section');
  alertSec.append(execEl('h3', 'exec-d-section-title', execT('감지된 운영 장애 · 어댑터 이상 (' + opsAlerts.length + ')', 'Operational Alerts (' + opsAlerts.length + ')')));
  if (!opsAlerts.length) {
   alertSec.append(execEl('p', 'exec-empty-msg', execT('감지된 운영 장애나 어댑터 저하가 없습니다.', 'No open incidents or degraded adapters.')));
  } else {
   const ul = execEl('ul', 'exec-d-list');
   for (const al of opsAlerts) {
    const li = execEl('li', 'exec-d-item');
    const main = execEl('div', 'exec-d-item-main');
    main.append(execEl('span', 'exec-d-item-title', execStr(al.title)), execEl('p', 'exec-d-item-preview', execStr(al.detail)));
    const acts = execEl('div', 'exec-d-item-acts');
    if (al.bot_id) acts.append(execBtn('exec-mini-btn', execT('봇 큐 점검', 'Inspect Queue'), ev => openExecBotDeliveryDrawer({ botId: al.bot_id }, ev.currentTarget)));
    if (al.room_id) acts.append(execBtn('exec-mini-btn', execT('대화방', 'Room'), () => execOpenRoomSafe(al.room_id)));
    li.append(main, acts);
    ul.append(li);
   }
   alertSec.append(ul);
  }
  body.append(alertSec);
  foot.append(execEl('span', 'exec-d-item-meta', execT('비용 예산: 미측정 · 7일 토큰 ' + execNum(l24.company_tokens_7d).toLocaleString(), 'Cost: Unmeasured · 7d tokens ' + execNum(l24.company_tokens_7d).toLocaleString())));
 }

 titleEl.textContent = heading;
 subEl.textContent = subtitle;
 drawer.replaceChildren(head, body, foot);
}

// --- 2. Separated Human Unread Drawer (`#execHumanUnreadDrawer`) ---
async function loadExecHumanUnread(append) {
 const st = execDrawersState.human;
 if (typeof api !== 'function') return;
 const offset = append ? st.items.length : 0;
 if (append) st.loadingMore = true; else st.loading = true;
 st.error = '';
 renderExecHumanUnreadDrawer();
 try {
  const qs = new URLSearchParams({ kind: st.kind || 'all', limit: '50', offset: String(offset) });
  if (st.roomId) qs.set('room_id', st.roomId);
  const res = await api('/api/queues/human-unread?' + qs.toString());
  const page = Array.isArray(res && res.items) ? res.items : [];
  st.data = res;
  if (append) execAppendUniqueByMsgId(st.items, page);
  else st.items = page.slice();
  st.total = execNum(res && res.total != null ? res.total : st.items.length);
  st.hasMore = Boolean(res && res.has_more && st.items.length < st.total);
  st.error = '';
  const present = new Set(st.items.map(it => Number(it.message_id)));
  for (const id of [...st.selectedIds]) if (!present.has(id)) st.selectedIds.delete(id);
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('사람 미확인 큐를 불러오지 못했습니다.', 'Failed to load human unread queue.');
 } finally {
  st.loading = false; st.loadingMore = false; renderExecHumanUnreadDrawer();
 }
}

function openExecHumanUnreadDrawer(opts, triggerEl) {
 const o = opts || {};
 Object.assign(execDrawersState.human, { kind: o.kind || 'all', roomId: o.roomId || '', items: [], total: 0, hasMore: false, selectedIds: new Set(), pendingConfirm: null, status: '', statusTone: '', error: '' });
 const drawer = execEnsureDrawerNode('execHumanUnreadDrawer', 'execHumanUnreadTitle');
 renderExecHumanUnreadDrawer();
 execShowDrawer('human_unread', drawer, triggerEl);
 void loadExecHumanUnread(false);
}

async function executeExecHumanAck() {
 const st = execDrawersState.human, cfg = st.pendingConfirm;
 if (!cfg || st.busy || typeof api !== 'function') return;
 st.busy = true; st.error = ''; st.status = ''; renderExecHumanUnreadDrawer();
 try {
  const body = cfg.mode === 'room_id' ? { confirm: true, room_id: cfg.roomId, scope: cfg.scope || 'info_only' } : { confirm: true, message_ids: cfg.messageIds };
  const res = await api('/api/queues/human-unread/ack', { method: 'POST', body: JSON.stringify(body) });
  st.pendingConfirm = null; st.selectedIds.clear();
  st.status = execT('읽음 확인 완료: ' + execNum(res && res.acked_count) + '건 처리됨 (남은 사람 미확인 ' + execNum(res && res.remaining_total) + '건). 원문은 보존됩니다.', 'Acknowledged ' + execNum(res && res.acked_count) + ' messages (' + execNum(res && res.remaining_total) + ' remaining). Originals preserved.');
  st.statusTone = '';
  await loadExecHumanUnread(false);
  if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4();
  if (typeof refresh === 'function') void refresh();
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('읽음 확인 처리에 실패했습니다.', 'Failed to acknowledge messages.');
 } finally {
  st.busy = false; renderExecHumanUnreadDrawer();
 }
}

function renderExecHumanUnreadDrawer() {
 const drawer = $('execHumanUnreadDrawer');
 if (!drawer) return;
 const st = execDrawersState.human, data = st.data || {};
 const serverTotal = execNum(data.server_total != null ? data.server_total : data.total), actionCount = execNum(data.action_count), infoCount = execNum(data.info_count), silentCount = execNum(data.silent_routine_count);
 const byRoom = Array.isArray(data.by_room) ? data.by_room : [], items = st.items;

 const { head, titleEl, subEl } = execMakeDrawerHead('execHumanUnreadTitle', 'execHumanUnreadClose', execT('사람 미확인 큐 닫기', 'Close human unread drawer'));
 titleEl.append(document.createTextNode(execT('사람 대상 미확인 큐', 'Human Unread Queue')), execEl('span', 'exec-tag' + (serverTotal > 0 ? ' is-amber' : ' is-teal'), execT('서버 전체 ' + serverTotal + '건', 'Server total ' + serverTotal)));
 subEl.textContent = execT('봇 전달 큐·승인·무음 루틴과 분리 집계 · 원문 메시지는 삭제되지 않습니다.', 'Strictly separated from bot delivery, approvals & silent routines · originals preserved.');

 const toolbar = execEl('div', 'exec-drawer-toolbar'), kindSeg = execEl('div', 'exec-seg');
 kindSeg.setAttribute('role', 'group'); kindSeg.setAttribute('aria-label', execT('메시지 유형 필터', 'Message kind filter'));
 const kindOpts = [['all', execT('전체 (' + serverTotal + ')', 'All (' + serverTotal + ')')], ['action', execT('확인 필요 (' + actionCount + ')', 'Action (' + actionCount + ')')], ['info', execT('단순 안내 (' + infoCount + ')', 'Info (' + infoCount + ')')]];
 if (silentCount > 0 || st.kind === 'silent') kindOpts.push(['silent', execT('무음 루틴 (' + silentCount + ')', 'Silent (' + silentCount + ')')]);
 for (const [k, lbl] of kindOpts) kindSeg.append(execBtn('exec-seg-btn', lbl, () => { st.kind = k; st.pendingConfirm = null; void loadExecHumanUnread(false); }, { 'data-human-kind': k, 'aria-pressed': String(st.kind === k) }));
 toolbar.append(kindSeg);

 let confirmBox = null;
 if (st.pendingConfirm) {
  const cfg = st.pendingConfirm;
  confirmBox = execEl('div', 'exec-confirm-box'); confirmBox.id = 'execHumanAckConfirmBox'; confirmBox.setAttribute('role', 'region'); confirmBox.setAttribute('aria-label', execT('읽음 확인 최종 승인', 'Confirm read acknowledgement'));
  const msg = cfg.mode === 'room_id' ? execT('대화방 "' + cfg.roomName + '"의 ' + (cfg.scope === 'info_only' ? '단순 안내 ' : '전체 ') + cfg.count + '건을 읽음 확인 처리할까요?', 'Mark ' + cfg.count + (cfg.scope === 'info_only' ? ' info-only' : '') + ' messages in "' + cfg.roomName + '" as read?') : execT('선택한 ' + cfg.count + '건을 읽음 확인 처리할까요?', 'Mark ' + cfg.count + ' selected messages as read?');
  confirmBox.append(execEl('p', 'exec-confirm-title', msg), execEl('p', 'exec-confirm-note', execT('원문 메시지는 보존되며 봇 전달 큐와 승인 요청은 변경되지 않습니다.', 'Original messages stay intact; bot delivery queues and pending approvals are untouched.')));
  const acts = execEl('div', 'exec-confirm-acts'), cancelBtn = execBtn('exec-mini-btn', execT('취소', 'Cancel'), () => { st.pendingConfirm = null; renderExecHumanUnreadDrawer(); });
  cancelBtn.disabled = st.busy;
  const okBtn = execBtn('exec-cta-btn', st.busy ? execT('처리 중…', 'Processing…') : execT('읽음 확인 실행', 'Confirm Read Ack'), () => { void executeExecHumanAck(); }, { id: 'execHumanAckConfirmSubmit' });
  okBtn.disabled = st.busy; acts.append(cancelBtn, okBtn); confirmBox.append(acts);
 }
 const statusNode = execMakeStatusBanner('execHumanQueueStatus', st);
 const body = execEl('div', 'exec-drawer-body');

 if (byRoom.length) {
  const roomWrap = execEl('div', 'exec-room-chips');
  roomWrap.append(execBtn('exec-room-chip', execT('전체 방', 'All rooms'), () => { st.roomId = ''; st.pendingConfirm = null; void loadExecHumanUnread(false); }, { 'aria-pressed': String(!st.roomId) }));
  for (const rm of byRoom.slice(0, 10)) roomWrap.append(execBtn('exec-room-chip', execStr(rm.room_name) + ' (' + execNum(rm.count) + ')', () => { st.roomId = st.roomId === rm.room_id ? '' : rm.room_id; st.pendingConfirm = null; void loadExecHumanUnread(false); }, { 'data-room-filter': execStr(rm.room_id), 'aria-pressed': String(st.roomId === rm.room_id) }));
  body.append(roomWrap);
 }
 if (byRoom.length && !st.roomId) {
  const rmSec = execEl('section', 'exec-d-section'), ul = execEl('ul', 'exec-d-list');
  rmSec.append(execEl('h3', 'exec-d-section-title', execT('대화방별 미확인 현황', 'Unread by Room')));
  for (const rm of byRoom.slice(0, 8)) {
   const infoOnlyCount = Math.max(0, execNum(rm.count) - execNum(rm.action_count)), li = execEl('li', 'exec-d-item'), main = execEl('div', 'exec-d-item-main'), top = execEl('div', 'exec-d-item-top');
   top.append(execEl('span', 'exec-d-item-title', execStr(rm.room_name)), execEl('span', 'exec-tag is-amber', execNum(rm.count) + execT('건', '')));
   if (execNum(rm.action_count) > 0) top.append(execEl('span', 'exec-tag is-red', execT('확인 필요 ' + execNum(rm.action_count), 'Action ' + execNum(rm.action_count))));
   main.append(top, execEl('div', 'exec-d-item-meta', execStr(rm.room_id) + ' · ' + execT('최근 ', 'Latest ') + execFormatTimeShort(rm.latest_at)));
   const acts = execEl('div', 'exec-d-item-acts');
   acts.append(execBtn('exec-mini-btn', execT('대화방 열기', 'Open Room'), () => execOpenRoomSafe(rm.room_id)));
   if (infoOnlyCount > 0) acts.append(execBtn('exec-mini-btn', execT('안내 일괄 확인 (' + infoOnlyCount + ')', 'Ack Info (' + infoOnlyCount + ')'), () => { st.pendingConfirm = { mode: 'room_id', roomId: rm.room_id, roomName: rm.room_name, scope: 'info_only', count: infoOnlyCount }; renderExecHumanUnreadDrawer(); }, { 'data-ack-room-id': execStr(rm.room_id) }));
   li.append(main, acts); ul.append(li);
  }
  rmSec.append(ul); body.append(rmSec);
 }

 const msgSec = execEl('section', 'exec-d-section');
 msgSec.append(execEl('h3', 'exec-d-section-title', execT('미확인 원문 메시지 (' + items.length + ' / 전체 ' + execNum(st.total || data.total) + ')', 'Unread Messages (' + items.length + ' / ' + execNum(st.total || data.total) + ')')));
 if (st.loading && !items.length) msgSec.append(execEl('p', 'exec-empty-msg', execT('사람 대상 미확인 메시지를 불러오는 중…', 'Loading human unread messages…')));
 else if (!items.length) msgSec.append(execEl('p', 'exec-empty-msg', execT('해당 조건의 사람 대상 미확인 메시지가 없습니다.', 'No human unread messages match this filter.')));
 else {
  const ul = execEl('ul', 'exec-d-list');
  for (const it of items) {
   const mid = Number(it.message_id), rawRoom = execStr(it.room_id).trim(), effectiveRoom = rawRoom || ('direct:' + execStr(it.from_id));
   const li = execEl('li', 'exec-d-item'); li.dataset.execHumanMsgId = String(mid);
   const chkWrap = execEl('label', 'exec-d-check'), cb = document.createElement('input');
   cb.type = 'checkbox'; cb.checked = st.selectedIds.has(mid); cb.dataset.msgId = String(mid); cb.setAttribute('aria-label', execT('메시지 #' + mid + ' 선택', 'Select message #' + mid));
   cb.addEventListener('change', () => { if (cb.checked) st.selectedIds.add(mid); else st.selectedIds.delete(mid); renderExecHumanUnreadDrawer(); });
   chkWrap.append(cb);
   const main = execEl('div', 'exec-d-item-main'), top = execEl('div', 'exec-d-item-top');
   top.append(execEl('span', 'exec-tag ' + (it.requires_action ? 'is-red' : ''), it.requires_action ? execT('확인 필요', 'Action') : (it.is_silent_routine ? execT('무음 루틴', 'Silent') : execT('단순 안내', 'Info'))), execEl('span', 'exec-d-item-title', execStr(it.from_label || it.from_id)), execEl('span', 'exec-d-item-meta', execStr(it.room_name) + ' · #' + mid));
   const agePart = it.age_sec != null ? (' · ' + execFormatAgeSec(it.age_sec)) : '';
   main.append(top, execEl('p', 'exec-d-item-preview', execStr(it.preview || it.body)), execEl('div', 'exec-d-item-meta', (rawRoom || execT('원본 방 없음 (1:1 폴백)', 'No room_id')) + ' · ' + execFormatTimeShort(it.sent_at || it.created_at) + agePart));
   const acts = execEl('div', 'exec-d-item-acts');
   acts.append(execBtn('exec-mini-btn', execT('대화방 열기', 'Open Room'), () => execOpenRoomSafe(effectiveRoom), { 'data-open-room-id': effectiveRoom }));
   li.append(chkWrap, main, acts); ul.append(li);
  }
  msgSec.append(ul);
  if (st.hasMore) {
   const rem = Math.max(0, st.total - items.length);
   const moreBtn = execBtn('exec-mini-btn', st.loadingMore ? execT('불러오는 중…', 'Loading…') : execT('더 보기 (남은 ' + rem + '건)', 'Load more (' + rem + ' remaining)'), () => { void loadExecHumanUnread(true); }, { 'data-exec-human-load-more': '1' });
   moreBtn.disabled = st.loadingMore; msgSec.append(moreBtn);
  }
 }
 body.append(msgSec);

 const foot = execEl('footer', 'exec-drawer-foot'), selCount = st.selectedIds.size, footActs = execEl('div', 'exec-d-item-acts');
 const ackSelBtn = execBtn('exec-cta-btn', execT('선택 항목 읽음 확인 (' + selCount + ')', 'Ack Selected (' + selCount + ')'), () => { st.pendingConfirm = { mode: 'message_ids', messageIds: [...st.selectedIds], count: st.selectedIds.size }; renderExecHumanUnreadDrawer(); }, { id: 'execHumanAckSelectedBtn' });
 ackSelBtn.disabled = selCount === 0 || st.busy; footActs.append(ackSelBtn);
 foot.append(execEl('span', 'exec-d-item-meta', selCount > 0 ? execT(selCount + '건 선택됨', selCount + ' selected') : execT('항목 선택 후 읽음 확인 가능', 'Select items or use room ack')), footActs);
 const nodes = [head, toolbar]; if (confirmBox) nodes.push(confirmBox); if (statusNode) nodes.push(statusNode); nodes.push(body, foot);
 drawer.replaceChildren(...nodes);
}

// --- 3. Separated Bot Delivery Drawer (`#execBotDeliveryDrawer`) ---
async function loadExecBotDelivery(append) {
 const st = execDrawersState.bot;
 if (typeof api !== 'function') return;
 const offset = append ? st.items.length : 0, oLim = String(Math.max(1, Number(st.orphanPageLimit) || 15));
 if (append) st.loadingMore = true; else st.loading = true;
 st.error = ''; renderExecBotDeliveryDrawer();
 try {
  const qs = new URLSearchParams({ status: st.statusFilter || 'all', limit: '50', offset: String(offset), orphan_limit: oLim, orphan_offset: '0' });
  if (st.botId) qs.set('bot_id', st.botId);
  const res = await api('/api/queues/bot-delivery?' + qs.toString());
  const page = Array.isArray(res && res.items) ? res.items : [];
  st.data = res;
  if (append) execAppendUniqueByMsgId(st.items, page);
  else {
   st.items = page.slice();
   st.orphans = Array.isArray(res && res.orphans) ? res.orphans.slice() : [];
   st.orphanTotal = execNum(res && res.orphan_total);
   st.orphanHasMore = Boolean(res && res.orphan_has_more && st.orphans.length < st.orphanTotal);
  }
  st.filteredTotal = execNum(res && res.filtered_total != null ? res.filtered_total : st.items.length);
  st.hasMore = Boolean(res && res.has_more && st.items.length < st.filteredTotal);
  st.error = '';
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('봇 전달 대기 큐를 불러오지 못했습니다.', 'Failed to load bot delivery queue.');
 } finally {
  st.loading = false; st.loadingMore = false; renderExecBotDeliveryDrawer();
 }
}

async function loadMoreExecOrphans() {
 const st = execDrawersState.bot;
 if (typeof api !== 'function' || st.orphanLoadingMore || !st.orphanHasMore) return;
 const oLim = String(Math.max(1, Number(st.orphanPageLimit) || 15));
 st.orphanLoadingMore = true; renderExecBotDeliveryDrawer();
 try {
  const qs = new URLSearchParams({ status: st.statusFilter || 'all', limit: '1', offset: '0', orphan_limit: oLim, orphan_offset: String(st.orphans.length) });
  if (st.botId) qs.set('bot_id', st.botId);
  const res = await api('/api/queues/bot-delivery?' + qs.toString());
  execAppendUniqueByMsgId(st.orphans, Array.isArray(res && res.orphans) ? res.orphans : []);
  st.orphanTotal = execNum(res && res.orphan_total != null ? res.orphan_total : st.orphans.length);
  st.orphanHasMore = Boolean(res && res.orphan_has_more && st.orphans.length < st.orphanTotal);
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('고아 목록을 더 불러오지 못했습니다.', 'Failed to load more orphans.');
 } finally {
  st.orphanLoadingMore = false; renderExecBotDeliveryDrawer();
 }
}

function openExecBotDeliveryDrawer(opts, triggerEl) {
 const o = opts || {};
 Object.assign(execDrawersState.bot, { statusFilter: o.status || 'all', botId: o.botId || '', focusOrphans: Boolean(o.focusOrphans), items: [], filteredTotal: 0, hasMore: false, orphans: [], orphanTotal: 0, orphanHasMore: false, pendingConfirm: null, status: '', statusTone: '', error: '' });
 const drawer = execEnsureDrawerNode('execBotDeliveryDrawer', 'execBotDeliveryTitle');
 renderExecBotDeliveryDrawer(); execShowDrawer('bot_delivery', drawer, triggerEl);
 void loadExecBotDelivery(false);
}

async function executeExecBotRetry() {
 const st = execDrawersState.bot, cfg = st.pendingConfirm;
 if (!cfg || st.busy || typeof api !== 'function') return;
 st.busy = true; st.error = ''; st.status = ''; renderExecBotDeliveryDrawer();
 try {
  const res = await api('/api/queues/bot-delivery/' + encodeURIComponent(cfg.botId) + '/retry', { method: 'POST', body: JSON.stringify({ confirm: true }) });
  st.pendingConfirm = null;
  const actLabel = res && res.action === 'nudged' ? execT('SSE 재전송 알림 전송됨', 'SSE nudge dispatched') : res && res.action === 'wake_dispatched' ? execT('Wake 신호 전송됨', 'Wake hook dispatched') : execT('오프라인 보류', 'Offline deferred');
  st.status = '[' + actLabel + '] ' + execStr((res && res.detail) || '');
  st.statusTone = res && res.action === 'offline_deferred' ? 'is-warn' : '';
  await loadExecBotDelivery(false);
  if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4();
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('봇 전달 재시도에 실패했습니다.', 'Bot delivery retry failed.');
 } finally {
  st.busy = false; renderExecBotDeliveryDrawer();
 }
}

function renderExecBotDeliveryDrawer() {
 const drawer = $('execBotDeliveryDrawer');
 if (!drawer) return;
 const st = execDrawersState.bot, data = st.data || {};
 const total = execNum(data.total), stuck = execNum(data.online_bot_stuck_total), offlineQ = execNum(data.offline_bot_queued_total), orphanTotal = execNum(st.orphanTotal || data.orphan_total);
 const byBot = Array.isArray(data.by_bot) ? data.by_bot : [], items = st.items, orphans = st.orphans;

 const { head, titleEl, subEl } = execMakeDrawerHead('execBotDeliveryTitle', 'execBotDeliveryClose', execT('봇 전달 대기 큐 닫기', 'Close bot delivery drawer'));
 titleEl.append(document.createTextNode(execT('봇 전달 대기 큐', 'Bot Delivery Queue')), execEl('span', 'exec-tag' + (stuck > 0 ? ' is-red' : total > 0 ? ' is-amber' : ' is-teal'), (st.botId ? st.filteredTotal : total) + execT('건', '')));
 subEl.textContent = execT('온라인 정체 ' + stuck + '건 · 오프라인 대기 ' + offlineQ + '건 (사람 미확인·고아 항목 제외)', 'Online stuck ' + stuck + ' · Offline queued ' + offlineQ + ' (excludes humans & orphans)');

 const toolbar = execEl('div', 'exec-drawer-toolbar'), statusSeg = execEl('div', 'exec-seg');
 statusSeg.setAttribute('role', 'group'); statusSeg.setAttribute('aria-label', execT('봇 상태 필터', 'Bot status filter'));
 for (const [k, lbl] of [['all', execT('전체 (' + total + ')', 'All (' + total + ')')], ['online', execT('온라인 정체 (' + stuck + ')', 'Online Stuck (' + stuck + ')')], ['offline', execT('오프라인 대기 (' + offlineQ + ')', 'Offline (' + offlineQ + ')')]]) {
  statusSeg.append(execBtn('exec-seg-btn', lbl, () => { st.statusFilter = k; st.pendingConfirm = null; void loadExecBotDelivery(false); }, { 'data-bot-status': k, 'aria-pressed': String(st.statusFilter === k) }));
 }
 toolbar.append(statusSeg);
 if (st.botId) toolbar.append(execBtn('exec-mini-btn', execT('봇 필터 해제: ' + execPeerLabelById(st.botId) + ' ×', 'Clear bot: ' + st.botId + ' ×'), () => { st.botId = ''; void loadExecBotDelivery(false); }));

 let confirmBox = null;
 if (st.pendingConfirm) {
  const cfg = st.pendingConfirm;
  confirmBox = execEl('div', 'exec-confirm-box'); confirmBox.id = 'execBotRetryConfirmBox'; confirmBox.setAttribute('role', 'region'); confirmBox.setAttribute('aria-label', execT('봇 전달 재시도 확인', 'Confirm bot delivery retry'));
  confirmBox.append(execEl('p', 'exec-confirm-title', execT('"' + cfg.botLabel + '" 봇 전달 재시도를 실행할까요? (대기 ' + cfg.count + '건)', 'Retry delivery for "' + cfg.botLabel + '" (' + cfg.count + ' pending)?')), execEl('p', 'exec-confirm-note', execStr(cfg.policyNote).replace(/\u2014/g, '-') + ' · ' + execT('미전달 메시지를 삭제하거나 강제 완료(delivered=1) 처리하지 않습니다.', 'Never deletes messages or force-marks delivered=1.')));
  const acts = execEl('div', 'exec-confirm-acts'), cancelBtn = execBtn('exec-mini-btn', execT('취소', 'Cancel'), () => { st.pendingConfirm = null; renderExecBotDeliveryDrawer(); });
  cancelBtn.disabled = st.busy;
  const okBtn = execBtn('exec-cta-btn', st.busy ? execT('실행 중…', 'Retrying…') : execT('재전송 확인', 'Confirm Retry'), () => { void executeExecBotRetry(); }, { id: 'execBotRetryConfirmSubmit' });
  okBtn.disabled = st.busy; acts.append(cancelBtn, okBtn); confirmBox.append(acts);
 }
 const statusNode = execMakeStatusBanner('execBotQueueStatus', st);
 const body = execEl('div', 'exec-drawer-body'), botSec = execEl('section', 'exec-d-section');
 botSec.append(execEl('h3', 'exec-d-section-title', execT('봇별 미전달 대기 (' + byBot.length + '봇)', 'Pending by Bot (' + byBot.length + ')')));

 if (st.loading && !byBot.length) botSec.append(execEl('p', 'exec-empty-msg', execT('봇 전달 대기 큐를 불러오는 중…', 'Loading bot delivery queue…')));
 else if (!byBot.length) botSec.append(execEl('p', 'exec-empty-msg', execT('대기 중인 봇 미전달 메시지가 없습니다.', 'No pending bot delivery messages.')));
 else {
  const ul = execEl('ul', 'exec-d-list');
  for (const bot of byBot) {
   const isOnline = bot.status === 'online', li = execEl('li', 'exec-d-item'), main = execEl('div', 'exec-d-item-main'), top = execEl('div', 'exec-d-item-top');
   top.append(execEl('span', 'exec-d-item-title', execStr(bot.bot_label || bot.bot_id)), execEl('span', 'exec-tag ' + (isOnline ? 'is-teal' : ''), isOnline ? execT('온라인', 'Online') : execT('오프라인', 'Offline')), execEl('span', 'exec-tag ' + (isOnline ? 'is-red' : 'is-amber'), execNum(bot.count) + execT('건 대기', ' pending')));
   if (bot.backend_status === 'degraded') top.append(execEl('span', 'exec-tag is-red', execT('어댑터 저하', 'Degraded')));
   const metaParts = [execT('최초 대기: ', 'Oldest: ') + execFormatTimeShort(bot.oldest_at)];
   if (!isOnline && bot.offline_since) metaParts.push(execT('오프라인 시작: ', 'Offline since: ') + execFormatTimeShort(bot.offline_since));
   main.append(top, execEl('div', 'exec-d-item-meta', metaParts.join(' · ')));
   if (bot.backend_error) main.append(execEl('p', 'exec-d-item-preview', execT('오류: ', 'Error: ') + execStr(bot.backend_error)));
   main.append(execEl('div', 'exec-d-item-meta', execStr(bot.retry_policy_note).replace(/\u2014/g, '-')));
   const acts = execEl('div', 'exec-d-item-acts');
   acts.append(execBtn('exec-cta-btn', execT('재전송 시도', 'Retry Delivery'), () => { st.pendingConfirm = { botId: bot.bot_id, botLabel: bot.bot_label || bot.bot_id, count: execNum(bot.count), status: bot.status, policyNote: bot.retry_policy_note || '' }; renderExecBotDeliveryDrawer(); }, { 'data-retry-bot-id': execStr(bot.bot_id) }));
   if (!st.botId) acts.append(execBtn('exec-mini-btn', execT('원문 목록 (' + execNum(bot.count) + ')', 'Messages (' + execNum(bot.count) + ')'), () => { st.botId = bot.bot_id; void loadExecBotDelivery(false); }, { 'data-bot-msgs-id': execStr(bot.bot_id) }));
   acts.append(execBtn('exec-mini-btn', execT('봇 관리', 'Bot Manager'), () => execInspectBotSafe(bot.bot_id), { 'data-inspect-bot-id': execStr(bot.bot_id) }));
   li.append(main, acts); ul.append(li);
  }
  botSec.append(ul);
 }
 body.append(botSec);

 if (st.botId || items.length) {
  const msgSec = execEl('section', 'exec-d-section' + (st.botId ? ' is-focused' : ''));
  msgSec.dataset.execBotMessagesScope = st.botId || 'all';
  msgSec.append(execEl('h3', 'exec-d-section-title', execT((st.botId ? execPeerLabelById(st.botId) + ' 미전달 메시지' : '봇 미전달 원문 메시지') + ' (' + items.length + ' / 전체 ' + st.filteredTotal + ')', (st.botId ? execPeerLabelById(st.botId) + ' Undelivered' : 'Bot Undelivered Messages') + ' (' + items.length + ' / ' + st.filteredTotal + ')')));
  if (st.loading && !items.length) msgSec.append(execEl('p', 'exec-empty-msg', execT('미전달 원문 목록을 불러오는 중…', 'Loading undelivered messages…')));
  else if (!items.length) msgSec.append(execEl('p', 'exec-empty-msg', execT('해당 조건의 미전달 메시지가 없습니다.', 'No undelivered messages match this filter.')));
  else {
   const mUl = execEl('ul', 'exec-d-list');
   for (const msg of items) {
    const mLi = execEl('li', 'exec-d-item'), mMain = execEl('div', 'exec-d-item-main'), origRoom = execStr(msg.room_id).trim();
    mLi.dataset.execBotMsgId = String(msg.message_id);
    const roomLabel = origRoom ? (execStr(msg.room_name || origRoom) + ' (' + origRoom + ')') : execT('원본 방 없음 (room_id=null)', 'No room_id');
    const ageStr = msg.age_sec != null ? (' · ' + execFormatAgeSec(msg.age_sec)) : '', errStr = msg.error ? (' · ' + execT('오류: ', 'Err: ') + execStr(msg.error)) : '';
    mMain.append(execEl('div', 'exec-d-item-meta', '#' + msg.message_id + ' · ' + execStr(msg.from_label || msg.from_id) + ' -> ' + execStr(msg.to_label || msg.to_id) + ' · ' + execFormatTimeShort(msg.sent_at || msg.created_at) + ageStr), execEl('div', 'exec-d-item-meta', execT('원본 방: ', 'Room: ') + roomLabel + errStr), execEl('p', 'exec-d-item-preview', execStr(msg.body || msg.preview)));
    const mActs = execEl('div', 'exec-d-item-acts');
    const targetRoom = origRoom || ('direct:' + msg.to_id);
    mActs.append(execBtn('exec-mini-btn', origRoom ? execT('대화방/원문 열기', 'Open Room') : execT('1:1 대화방', 'Direct Room'), () => execOpenRoomSafe(targetRoom), { 'data-open-room-id': targetRoom }));
    mLi.append(mMain, mActs); mUl.append(mLi);
   }
   msgSec.append(mUl);
   if (st.hasMore) {
    const rem = Math.max(0, st.filteredTotal - items.length);
    const moreBtn = execBtn('exec-mini-btn', st.loadingMore ? execT('불러오는 중…', 'Loading…') : execT('더 보기 (남은 ' + rem + '건)', 'Load more (' + rem + ' remaining)'), () => { void loadExecBotDelivery(true); }, { 'data-exec-bot-load-more': '1' });
    moreBtn.disabled = st.loadingMore; msgSec.append(moreBtn);
   }
  }
  body.append(msgSec);
 }

 if (orphanTotal > 0) {
  const details = execEl('details', 'exec-orphan-details'), oUl = execEl('ul', 'exec-d-list');
  if (st.focusOrphans) details.open = true;
  details.append(execEl('summary', '', execT('레거시 · 미등록 대상 미전달 (' + orphans.length + ' / 전체 ' + orphanTotal + '건 · 봇 큐 집계 제외)', 'Legacy / Orphan undelivered (' + orphans.length + ' / ' + orphanTotal + ' · excluded from bot queue)')));
  for (const orp of orphans) {
   const oLi = execEl('li', 'exec-d-item'), oMain = execEl('div', 'exec-d-item-main'), oRoom = execStr(orp.room_id).trim();
   oLi.dataset.execOrphanMsgId = String(orp.message_id);
   oMain.append(execEl('div', 'exec-d-item-meta', '#' + orp.message_id + ' · to=' + execStr(orp.to_id) + (oRoom ? (' · ' + oRoom) : '') + ' · ' + execFormatTimeShort(orp.sent_at || orp.created_at)), execEl('p', 'exec-d-item-preview', execStr(orp.body || orp.preview)));
   oLi.append(oMain); oUl.append(oLi);
  }
  details.append(oUl);
  if (st.orphanHasMore) {
   const rem = Math.max(0, orphanTotal - orphans.length);
   const oMore = execBtn('exec-mini-btn', st.orphanLoadingMore ? execT('불러오는 중…', 'Loading…') : execT('고아 목록 더 보기 (남은 ' + rem + '건)', 'Load more orphans (' + rem + ')'), () => { void loadMoreExecOrphans(); }, { 'data-exec-orphan-load-more': '1' });
   oMore.disabled = st.orphanLoadingMore; details.append(oMore);
  }
  body.append(details);
 }

 const foot = execEl('footer', 'exec-drawer-foot');
 foot.append(execEl('span', 'exec-d-item-meta', execT('단순 오프라인은 장애가 아니며 재연결 시 자동 전달됩니다.', 'Offline bots auto-receive queued messages on reconnect.')), execBtn('exec-mini-btn', execT('새로고침', 'Refresh'), () => { void loadExecBotDelivery(false); }));
 const nodes = [head, toolbar]; if (confirmBox) nodes.push(confirmBox); if (statusNode) nodes.push(statusNode); nodes.push(body, foot);
 drawer.replaceChildren(...nodes);
}

if (typeof window !== 'undefined') {
 window.execDrawersState = execDrawersState;
 window.openExecDrilldown = openExecDrilldown;
 window.openExecHumanUnreadDrawer = openExecHumanUnreadDrawer;
 window.openExecBotDeliveryDrawer = openExecBotDeliveryDrawer;
 window.closeAllExecDrawers = closeAllExecDrawers;
 window.execHandleDecisionAction = execHandleDecisionAction;
 window.execOpenCompanyUnitEditor = execOpenCompanyUnitEditor;
 window.fetchExecDrilldownTasks = fetchExecDrilldownTasks;
}
