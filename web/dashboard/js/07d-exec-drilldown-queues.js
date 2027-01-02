// --- Executive Dashboard v4 Drilldown State, SSOT Loaders & Safe Action Routing ---
// Provides the authoritative data/state layer backing the Full-Width Main-Content
// Detail Workspace (`#execDetailSpace` in `07e-exec-detail-workspace.js`):
//   1. SSOT drilldown tasks loader (`/api/executive-overview/tasks` + mid-pagination drift reset)
//   2. `execHandleDecisionAction` (confirmation-gated routing; zero 1-click mutations)
//   3. Separated Human Unread Queue loader & confirmation-gated `POST /ack`
//   4. Separated Bot Delivery & Legacy Orphan Queue loader & confirmation-gated `POST /retry`

var execDrawersState = {
 activeDrawer: null,
 returnFocus: null,
 drilldown: {
  kind: '', payload: null, taskFilter: 'all', focusSection: '', focusTaskId: null, focusBotId: '', botFilter: '', unlinkedCategory: 'all', pageLimit: 100,
  bucketStart: '', bucketEnd: '', bucketLabel: '', dateKst: '', unconfirmedCompletedAt: false, confirmedCompletedAt: false,
  searchQuery: '', sortKey: 'default', cache: new Map(),
  tasks: { key: '', items: [], taskIds: [], total: 0, offset: 0, limit: 100, hasMore: false, loading: false, loadingMore: false, error: '', fallbackUsed: false, seq: 0, inFlightKey: '', driftResets: 0 },
 },
 human: {
  kind: 'all', roomId: '', ageBucket: '', ageAsOf: '', expectedBucketCount: null, focusMessageId: null, autoFocusSingle: false, searchQuery: '', sortDir: 'newest', pageLimit: 50, offset: 0,
  data: null, items: [], total: 0, hasMore: false, loading: false, loadingMore: false, error: '', status: '', statusTone: '',
  selectedIds: new Set(), pendingConfirm: null, busy: false, seq: 0,
 },
 bot: {
  statusFilter: 'all', botId: '', ageBucket: '', ageAsOf: '', expectedBucketCount: null, focusOrphans: false, focusMessageId: null, autoFocusSingle: false, searchQuery: '', sortDir: 'newest', pageLimit: 50, offset: 0,
  orphanPageLimit: 15, orphanOffset: 0, data: null, items: [], filteredTotal: 0, hasMore: false, loading: false, loadingMore: false,
  orphans: [], orphanTotal: 0, orphanFilteredTotal: 0, orphanHasMore: false, orphanLoadingMore: false,
  quarantined: [], quarantinedTotal: 0, quarantinedFilteredTotal: 0,
  error: '', status: '', statusTone: '', pendingConfirm: null, busy: false, seq: 0,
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
 for (const it of incoming) {
  if (it && !seen.has(Number(it.message_id))) {
   seen.add(Number(it.message_id));
   target.push(it);
  }
 }
}

function execMakeStatusBanner(id, st) {
 if (!st || (!st.error && !st.status)) return null;
 const node = execEl('div', 'exec-dw-status' + (st.error ? ' is-error' : (st.statusTone ? ' ' + st.statusTone : '')), st.error || st.status);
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
 if (typeof closeExecConfirmModal === 'function') closeExecConfirmModal(false);
 if (restoreFocus !== false && prevFocus && prevFocus.isConnected && typeof prevFocus.focus === 'function') {
  requestAnimationFrame(() => { try { prevFocus.focus(); } catch {} });
 }
}

function execOpenRoomSafe(roomId) {
 const clean = execStr(roomId).trim();
 if (!clean) return;
 closeAllExecDrawers(false);
 if (typeof openMessengerRoom === 'function') openMessengerRoom(clean);
}

function execOpenRoomAtMessageSafe(roomId, messageId, questionId, decisionId) {
 const clean = execStr(roomId).trim();
 if (!clean) return;
 closeAllExecDrawers(false);
 if (typeof openMessengerRoom === 'function') {
  openMessengerRoom(clean, {
   explicitJump: true,
   focusMessageId: messageId || null,
   focusQuestionId: questionId || null,
   focusDecisionId: decisionId || (questionId ? ('question:' + questionId) : null),
  });
 }
 const mid = Number(messageId);
 if (Number.isInteger(mid) && mid > 0 && typeof jumpToMessageBubble === 'function') {
  let tries = 0;
  const attempt = () => {
   tries += 1;
   try {
    if (document.querySelector('[data-msg-id="' + mid + '"]')) {
     jumpToMessageBubble(mid);
     return;
    }
   } catch {}
   if (tries < 12) setTimeout(attempt, 180);
  };
  setTimeout(attempt, 120);
 }
}

function execOpenTaskSafe(taskId, triggerEl) {
 const tid = Number(taskId);
 if (!Number.isInteger(tid) || tid <= 0) {
  const msg = execT('유효하지 않은 업무 번호입니다.', 'Invalid task ID.');
  if (typeof showToast === 'function') showToast(msg, 'error');
  if (typeof status === 'function') status('globalError', msg);
  return false;
 }
 closeAllExecDrawers(false);
 if (typeof openTaskInspector === 'function') return openTaskInspector(tid, triggerEl || null);
 if (typeof focusBoardTask === 'function') { focusBoardTask(tid, true); return true; }
 if (typeof setBoardMode === 'function') { setBoardMode(true); return true; }
 return false;
}

async function execOpenScheduleSafe(scheduleId, triggerEl) {
 const sid = Number(scheduleId);
 if (!Number.isInteger(sid) || sid <= 0) return false;
 if (typeof api !== 'function') return false;
 try {
  const resp = await api('/api/schedules/' + encodeURIComponent(String(sid)));
  const sched = resp && resp.schedule && Number(resp.schedule.id) === sid ? resp.schedule : null;
  if (!sched) {
   const msg = execT('일정 #' + sid + '을(를) 찾을 수 없습니다.', 'Schedule #' + sid + ' was not found.');
   if (typeof showToast === 'function') showToast(msg, 'warn');
   if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4({ force: true });
   return false;
  }
  if (typeof upsertScheduleRouteRow === 'function') upsertScheduleRouteRow(sched);
  if (typeof openScheduleInspector === 'function') {
   if (typeof closeExecDetailWorkspace === 'function' && typeof execDetailState !== 'undefined' && execDetailState && execDetailState.open) {
    closeExecDetailWorkspace({ restoreHome: false, syncHistory: 'none', restoreFocus: false, skipSurfaceSync: true });
   }
   if (typeof setScheduleMode === 'function') setScheduleMode(true, false);
   openScheduleInspector(sched, triggerEl || null);
   return true;
  }
 } catch (err) {
  const msg = execT('일정 #' + sid + '을(를) 불러오지 못했습니다.', 'Failed to load schedule #' + sid + '.');
  if (typeof showToast === 'function') showToast(msg, 'warn');
  if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4({ force: true });
 }
 return false;
}

function execNotifyAlreadyResolvedAndRefresh(reasonText) {
 const detail = execStr(reasonText).trim();
 const msg = detail
  ? execT('이미 해소된 항목입니다 (' + detail + '). 최신 대기 현황을 다시 집계합니다.', 'Already resolved (' + detail + '). Refreshing latest wait status.')
  : execT('이미 해소된 항목입니다. 최신 대기 현황을 다시 집계합니다.', 'Already resolved. Refreshing latest wait status.');
 if (typeof status === 'function') status('globalError', msg);
 if (typeof showToast === 'function') showToast(msg, 'warn');
 if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4({ force: true });
 if (typeof refresh === 'function') void refresh();
}

async function execOpenOldestWaitTarget(oldestWait, triggerEl) {
 const trig = triggerEl || document.activeElement;
 if (!oldestWait || typeof oldestWait !== 'object') {
  const msg = execT('현재 대기 중인 미처리 항목이 없습니다.', 'No pending wait items right now.');
  if (typeof showToast === 'function') showToast(msg, 'success');
  if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4({ force: true });
  return;
 }
 const srcKind = execStr(oldestWait.source_kind).trim();
 const decId = execStr(oldestWait.decision_id).trim();
 const msgId = oldestWait.message_id != null ? Number(oldestWait.message_id) : null;

 // 1. Canonical decision target (approval, person_question, task_review, org_case, incident)
 if (decId) {
  if (typeof api === 'function') {
   try {
    const res = await api('/api/executive-overview/decisions/' + encodeURIComponent(decId));
    const st = execStr(res && ((res.fence && res.fence.state) || res.status)).toLowerCase();
    const canDecide = res && res.fence ? res.fence.can_decide !== false : true;
    const isResolved = !res || !res.ok || !canDecide || (st && !['open', 'new', 'pending', 'review', 'person', 'needs_decision'].includes(st));
    if (isResolved) {
     const reasonMap = { done: execT('완료됨', 'done'), approved: execT('승인됨', 'approved'), rejected: execT('반려됨', 'rejected'), answered: execT('답변 완료', 'answered'), closed: execT('종결됨', 'closed'), cancelled: execT('취소됨', 'cancelled'), resolved: execT('해소됨', 'resolved') };
     execNotifyAlreadyResolvedAndRefresh(reasonMap[st] || st || execT('종결됨', 'resolved'));
     return;
    }
   } catch (err) {
    const httpSt = err && Number(err.status);
    if (httpSt === 404 || httpSt === 410) {
     execNotifyAlreadyResolvedAndRefresh(execT('대상 종결 또는 삭제됨', 'closed or removed'));
     return;
    }
   }
  }
  if (typeof openExecDecisionDetail === 'function') {
   openExecDecisionDetail(decId, trig);
   return;
  }
 }

 // 2. Bot delivery queue target (exact message_id in actionable_pending)
 if (srcKind === 'bot_delivery' || oldestWait.source === 'bot_stuck') {
  if (Number.isInteger(msgId) && msgId > 0 && typeof api === 'function') {
   try {
    const qs = new URLSearchParams({ status: 'actionable_pending', limit: '200', offset: '0' });
    if (oldestWait.bot_id) qs.set('bot_id', execStr(oldestWait.bot_id));
    const res = await api('/api/queues/bot-delivery?' + qs.toString());
    const ids = Array.isArray(res && res.ids) ? res.ids.map(Number) : [];
    if (!ids.includes(msgId)) {
     execNotifyAlreadyResolvedAndRefresh(execT('전달 완료 또는 종결됨', 'delivered or reconciled'));
     return;
    }
   } catch {}
  }
  if (typeof openExecBotDeliveryDrawer === 'function') {
   openExecBotDeliveryDrawer({
    status: 'actionable_pending',
    botId: execStr(oldestWait.bot_id),
    focusMessageId: Number.isInteger(msgId) && msgId > 0 ? msgId : null,
   }, trig);
   return;
  }
 }

 // 3. Human action-pending queue target (exact message_id)
 if (srcKind === 'human_unread' || oldestWait.source === 'human_action') {
  if (Number.isInteger(msgId) && msgId > 0 && typeof api === 'function') {
   try {
    const qs = new URLSearchParams({ kind: 'action', limit: '200', offset: '0' });
    if (oldestWait.room_id) qs.set('room_id', execStr(oldestWait.room_id));
    const res = await api('/api/queues/human-unread?' + qs.toString());
    const items = Array.isArray(res && res.items) ? res.items : [];
    const found = items.some(it => Number(it && it.message_id) === msgId);
    if (!found && (!res || !res.has_more)) {
     execNotifyAlreadyResolvedAndRefresh(execT('읽음 확인 완료', 'acknowledged'));
     return;
    }
   } catch {}
  }
  if (typeof openExecHumanUnreadDrawer === 'function') {
   openExecHumanUnreadDrawer({
    kind: 'action',
    roomId: execStr(oldestWait.room_id),
    focusMessageId: Number.isInteger(msgId) && msgId > 0 ? msgId : null,
   }, trig);
   return;
  }
 }

 if (typeof openExecDecisionList === 'function') {
  openExecDecisionList({ lane: 'ceo', dedup: true, status: 'open' }, trig);
 }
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
 if (sk === 'task_review' && (dec.id || dec.task_id != null)) {
  const decId = execStr(dec.id || (dec.task_id != null ? ('task_review:' + dec.task_id) : '')).trim();
  if (decId && typeof openExecDecisionDetail === 'function') {
   openExecDecisionDetail(decId, trig);
   return;
  }
  const tid = Number(dec.task_id != null ? dec.task_id : dec.source_id);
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
  if (dec.id && typeof openExecDecisionDetail === 'function') {
   openExecDecisionDetail(dec.id, trig);
   return;
  }
  openExecDrilldown('ops_failures', { title: execT('운영 장애 상세', 'Incident Detail'), focusDecision: dec }, trig);
  return;
 }
 if (sk === 'business_review' && dec.unit_id != null) {
  const data = execActiveOverviewData();
  const biz = (data.businesses || []).find(b => b && Number(b.id) === Number(dec.unit_id)) || null;
  openExecDrilldown('business_detail', { business: biz, unitId: dec.unit_id }, trig);
  return;
 }
 if (dec.id && typeof openExecDecisionDetail === 'function') {
  openExecDecisionDetail(dec.id, trig);
  return;
 }
 openExecDrilldown('decision_detail', { decision: dec }, trig);
}

// --- 1. SSOT Drilldown Task Context & Paginated Fetcher ---
function execResolveDrilldownContext(kind, payload, data) {
 const p = payload || {};
 if (kind === 'org_detail') {
  const raw = p.org || {};
  const list = Array.isArray(data.orgs) ? data.orgs : [];
  const rawId = raw.id !== undefined ? raw.id : p.orgId;
  const fresh = list.find(o => o && (rawId == null || rawId === 'unassigned' ? o.id == null : Number(o.id) === Number(rawId)));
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
  return { orgId: p.org_id, businessId: p.business_id, cell, row };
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
  const fb = { all: org.task_ids, open: org.open_task_ids, in_progress: org.in_progress_task_ids, review: org.review_task_ids, queued: org.queued_task_ids, overdue: org.overdue_task_ids, done_window: org.window_done_task_ids };
  return { window: activeWin, scope: 'org', org_id: org.id == null ? 'unassigned' : Number(org.id), task_filter: tf, limit, fallbackIds: Array.isArray(fb[tf]) ? fb[tf] : [] };
 }
 if (dd.kind === 'business_detail') {
  if (!ctx.biz || ctx.biz.id == null) return null;
  const ids = ctx.biz.task_steps && Array.isArray(ctx.biz.task_steps.linked_task_ids) ? ctx.biz.task_steps.linked_task_ids : [];
  return { window: activeWin, scope: 'business', business_id: Number(ctx.biz.id), task_filter: dd.taskFilter || 'all', limit, fallbackIds: ids };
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
  const isUnconfirmed = tf === 'done_window' && Boolean(dd.unconfirmedCompletedAt);
  const isConfirmed = !isUnconfirmed && tf === 'done_window' && Boolean(dd.confirmedCompletedAt);
  const hasBucket = !isUnconfirmed && !isConfirmed && tf === 'done_window' && Boolean(dd.bucketStart || dd.bucketEnd || dd.dateKst);
  const unconfirmedIds = isUnconfirmed && kt.completion_series && Array.isArray(kt.completion_series.unconfirmed_task_ids)
   ? kt.completion_series.unconfirmed_task_ids
   : null;
  const confirmedIds = isConfirmed && Array.isArray(kt.done_confirmed_task_ids)
   ? kt.done_confirmed_task_ids
   : null;
  const bucketIds = hasBucket && dd.payload && Array.isArray(dd.payload.bucketTaskIds) ? dd.payload.bucketTaskIds : null;
  return {
   window: activeWin,
   scope: 'kpi_tasks',
   task_filter: tf,
   unconfirmed_completed_at: isUnconfirmed,
   confirmed_completed_at: isConfirmed,
   bucket_start: hasBucket ? execStr(dd.bucketStart) : '',
   bucket_end: hasBucket ? execStr(dd.bucketEnd) : '',
   date_kst: hasBucket ? execStr(dd.dateKst) : '',
   limit,
   fallbackIds: unconfirmedIds !== null ? unconfirmedIds : (confirmedIds !== null ? confirmedIds : (bucketIds !== null ? bucketIds : (Array.isArray(fb[tf]) ? fb[tf] : []))),
  };
 }
 return null;
}

function execDrilldownCacheKey(p) {
 return [p.window || '7d', p.scope || '', p.org_id != null ? String(p.org_id) : '', p.business_id != null ? String(p.business_id) : '', p.unlinked_category || '', p.task_filter || '', p.unconfirmed_completed_at ? 'u1' : '', p.confirmed_completed_at ? 'c1' : '', p.bucket_start || '', p.bucket_end || '', p.date_kst || '', String(p.limit || 100)].join('|');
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
  if (params.unconfirmed_completed_at) qs.set('unconfirmed_completed_at', '1');
  if (params.confirmed_completed_at) qs.set('confirmed_completed_at', '1');
  if (params.bucket_start) qs.set('bucket_start', params.bucket_start);
  if (params.bucket_end) qs.set('bucket_end', params.bucket_end);
  if (params.date_kst && !params.bucket_start && !params.bucket_end) qs.set('date_kst', params.date_kst);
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
   if (typeof execDwApplyFocusSectionAndTarget === 'function') execDwApplyFocusSectionAndTarget();
  }
 }
}

function execTriggerDrilldownTasksFetch(append) {
 const params = execBuildDrilldownTaskParams();
 if (params) void fetchExecDrilldownTasks(params, Boolean(append));
}

// --- 2. Separated Human Unread Queue Loader & Confirmation-Gated Ack ---
async function loadExecHumanUnread(optsOrAppend) {
 const st = execDrawersState.human;
 if (typeof api !== 'function') return;
 const append = optsOrAppend === true;
 const opts = (optsOrAppend && typeof optsOrAppend === 'object') ? optsOrAppend : {};
 const limit = Math.max(1, Math.min(200, Number(st.pageLimit) || 50));
 const nextOffset = append ? st.items.length : (opts.offset != null ? Math.max(0, Number(opts.offset) || 0) : 0);
 const reqSeq = ++st.seq;
 if (append) st.loadingMore = true;
 else {
  st.offset = nextOffset;
  st.loading = true;
 }
 st.error = '';
 renderExecHumanUnreadDrawer();
 try {
  const qs = new URLSearchParams({
   kind: st.kind || 'all',
   limit: String(limit),
   offset: String(nextOffset),
   sort: st.sortDir === 'oldest' ? 'oldest' : 'newest',
  });
  if (st.roomId) qs.set('room_id', st.roomId);
  if (st.ageBucket) qs.set('age_bucket', st.ageBucket);
  if (st.ageBucket && st.ageAsOf) qs.set('age_as_of', st.ageAsOf);
  if (execStr(st.searchQuery).trim()) qs.set('q', execStr(st.searchQuery).trim());
  const res = await api('/api/queues/human-unread?' + qs.toString());
  if (reqSeq !== st.seq) return;
  const page = Array.isArray(res && res.items) ? res.items : [];
  st.data = res;
  if (append) {
   execAppendUniqueByMsgId(st.items, page);
  } else {
   st.items = page.slice();
   st.offset = execNum(res && res.offset != null ? res.offset : nextOffset);
  }
  st.total = execNum(res && res.total != null ? res.total : st.items.length);
  st.hasMore = Boolean(res && res.has_more && (append ? st.items.length < st.total : (st.offset + st.items.length) < st.total));
  st.error = '';
  if (!append && st.focusMessageId && !st.items.some(it => Number(it.message_id) === Number(st.focusMessageId)) && !execStr(st.searchQuery).trim()) {
   const targetId = Number(st.focusMessageId);
   const qsOne = new URLSearchParams({ kind: st.kind || 'all', limit: '50', offset: '0', q: '#' + targetId });
   if (st.roomId) qsOne.set('room_id', st.roomId);
   try {
    const resOne = await api('/api/queues/human-unread?' + qsOne.toString());
    if (reqSeq === st.seq && Array.isArray(resOne && resOne.items)) {
     const hit = resOne.items.find(it => Number(it.message_id) === targetId);
     if (hit) st.items = [hit, ...st.items.filter(it => Number(it.message_id) !== targetId)];
    }
   } catch {}
  }
  const present = new Set(st.items.map(it => Number(it.message_id)));
  for (const id of [...st.selectedIds]) if (!present.has(id)) st.selectedIds.delete(id);
 } catch (err) {
  if (reqSeq !== st.seq) return;
  st.error = (err && err.message) ? String(err.message) : execT('사람 미확인 큐를 불러오지 못했습니다.', 'Failed to load human unread queue.');
 } finally {
  if (reqSeq === st.seq) {
   st.loading = false;
   st.loadingMore = false;
   renderExecHumanUnreadDrawer();
   if (typeof execDwApplyFocusSectionAndTarget === 'function') execDwApplyFocusSectionAndTarget();
  }
 }
}

async function executeExecHumanAck() {
 const st = execDrawersState.human, cfg = st.pendingConfirm;
 if (!cfg || st.busy || typeof api !== 'function') return;
 st.busy = true; st.error = ''; st.status = '';
 if (typeof renderExecConfirmModal === 'function') renderExecConfirmModal();
 renderExecHumanUnreadDrawer();
 try {
  const body = cfg.mode === 'room_id' ? { confirm: true, room_id: cfg.roomId, scope: cfg.scope || 'info_only' } : { confirm: true, message_ids: cfg.messageIds };
  const res = await api('/api/queues/human-unread/ack', { method: 'POST', body: JSON.stringify(body) });
  st.pendingConfirm = null; st.selectedIds.clear();
  if (typeof closeExecConfirmModal === 'function') closeExecConfirmModal(false);
  st.status = execT('읽음 확인 완료: ' + execNum(res && res.acked_count) + '건 처리됨 (남은 사람 미확인 ' + execNum(res && res.remaining_total) + '건). 원문은 보존됩니다.', 'Acknowledged ' + execNum(res && res.acked_count) + ' messages (' + execNum(res && res.remaining_total) + ' remaining). Originals preserved.');
  st.statusTone = '';
  await loadExecHumanUnread({ offset: 0 });
  if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4();
  if (typeof refresh === 'function') void refresh();
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('읽음 확인 처리에 실패했습니다.', 'Failed to acknowledge messages.');
  if (typeof renderExecConfirmModal === 'function') renderExecConfirmModal();
 } finally {
  st.busy = false;
  renderExecHumanUnreadDrawer();
 }
}

// --- 3. Separated Bot Delivery & Orphan Queue Loader & Confirmation-Gated Retry ---
async function loadExecBotDelivery(optsOrAppend) {
 const st = execDrawersState.bot;
 if (typeof api !== 'function') return;
 const append = optsOrAppend === true;
 const opts = (optsOrAppend && typeof optsOrAppend === 'object') ? optsOrAppend : {};
 const limit = Math.max(1, Math.min(200, Number(st.pageLimit) || 50));
 const oLim = Math.max(1, Math.min(200, Number(st.orphanPageLimit) || 15));
 const nextOffset = append ? st.items.length : (opts.offset != null ? Math.max(0, Number(opts.offset) || 0) : st.offset);
 const nextOrphanOffset = opts.orphanOffset != null ? Math.max(0, Number(opts.orphanOffset) || 0) : (append ? st.orphanOffset : 0);
 const reqSeq = ++st.seq;
 if (append) st.loadingMore = true;
 else {
  st.offset = nextOffset;
  st.orphanOffset = nextOrphanOffset;
  st.loading = true;
 }
 st.error = '';
 renderExecBotDeliveryDrawer();
 try {
  const qs = new URLSearchParams({
   status: st.statusFilter || 'all',
   limit: String(limit),
   offset: String(nextOffset),
   orphan_limit: String(oLim),
   orphan_offset: String(nextOrphanOffset),
   sort: st.sortDir === 'oldest' ? 'oldest' : 'newest',
  });
  if (st.botId) qs.set('bot_id', st.botId);
  if (st.ageBucket) qs.set('age_bucket', st.ageBucket);
  if (st.ageBucket && st.ageAsOf) qs.set('age_as_of', st.ageAsOf);
  if (execStr(st.searchQuery).trim()) qs.set('q', execStr(st.searchQuery).trim());
  const res = await api('/api/queues/bot-delivery?' + qs.toString());
  if (reqSeq !== st.seq) return;
  const page = Array.isArray(res && res.items) ? res.items : [];
  st.data = res;
  if (append) {
   execAppendUniqueByMsgId(st.items, page);
  } else {
   st.items = page.slice();
   st.offset = execNum(res && res.offset != null ? res.offset : nextOffset);
   st.orphans = Array.isArray(res && res.orphans) ? res.orphans.slice() : [];
   st.orphanOffset = execNum(res && res.orphan_offset != null ? res.orphan_offset : nextOrphanOffset);
   st.orphanTotal = execNum(res && res.orphan_total);
   st.orphanFilteredTotal = execNum(res && res.orphan_filtered_total != null ? res.orphan_filtered_total : st.orphanTotal);
   st.orphanHasMore = Boolean(res && res.orphan_has_more && (st.orphanOffset + st.orphans.length) < st.orphanFilteredTotal);
   st.quarantined = Array.isArray(res && res.quarantined) ? res.quarantined.slice() : [];
   st.quarantinedTotal = execNum(res && res.quarantined_total);
   st.quarantinedFilteredTotal = execNum(res && res.quarantined_filtered_total != null ? res.quarantined_filtered_total : st.quarantinedTotal);
  }
  st.filteredTotal = execNum(res && res.filtered_total != null ? res.filtered_total : st.items.length);
  st.hasMore = Boolean(res && res.has_more && (append ? st.items.length < st.filteredTotal : (st.offset + st.items.length) < st.filteredTotal));
  st.error = '';
  if (!append && st.focusMessageId && !st.items.some(it => Number(it.message_id) === Number(st.focusMessageId))) {
   const targetId = Number(st.focusMessageId);
   const allIds = Array.isArray(res && res.ids) ? res.ids.map(Number) : [];
   const idx = allIds.indexOf(targetId);
   if (idx >= 0) {
    const pageOffset = Math.floor(idx / limit) * limit;
    if (pageOffset !== st.offset) {
     st.offset = pageOffset;
     st.loading = false;
     await loadExecBotDelivery({ offset: pageOffset, orphanOffset: st.orphanOffset });
     return;
    }
   }
  }
 } catch (err) {
  if (reqSeq !== st.seq) return;
  st.error = (err && err.message) ? String(err.message) : execT('봇 전달 대기 큐를 불러오지 못했습니다.', 'Failed to load bot delivery queue.');
 } finally {
  if (reqSeq === st.seq) {
   st.loading = false;
   st.loadingMore = false;
   renderExecBotDeliveryDrawer();
   if (typeof execDwApplyFocusSectionAndTarget === 'function') execDwApplyFocusSectionAndTarget();
  }
 }
}

async function loadMoreExecOrphans(opts) {
 const st = execDrawersState.bot;
 if (typeof api !== 'function' || st.orphanLoadingMore) return;
 const o = opts || {};
 const oLim = Math.max(1, Math.min(200, Number(st.orphanPageLimit) || 15));
 const paged = o.offset != null;
 const targetOffset = paged ? Math.max(0, Number(o.offset) || 0) : st.orphans.length;
 if (!paged && !st.orphanHasMore) return;
 const reqSeq = ++st.seq;
 st.orphanLoadingMore = true;
 renderExecBotDeliveryDrawer();
 try {
  const qs = new URLSearchParams({
   status: st.statusFilter || 'all',
   limit: '1',
   offset: '0',
   orphan_limit: String(oLim),
   orphan_offset: String(targetOffset),
   sort: st.sortDir === 'oldest' ? 'oldest' : 'newest',
  });
  if (st.botId) qs.set('bot_id', st.botId);
  if (st.ageBucket) qs.set('age_bucket', st.ageBucket);
  if (st.ageBucket && st.ageAsOf) qs.set('age_as_of', st.ageAsOf);
  if (execStr(st.searchQuery).trim()) qs.set('q', execStr(st.searchQuery).trim());
  const res = await api('/api/queues/bot-delivery?' + qs.toString());
  if (reqSeq !== st.seq) return;
  const incoming = Array.isArray(res && res.orphans) ? res.orphans : [];
  if (paged) {
   st.orphans = incoming.slice();
   st.orphanOffset = execNum(res && res.orphan_offset != null ? res.orphan_offset : targetOffset);
  } else {
   execAppendUniqueByMsgId(st.orphans, incoming);
  }
  st.orphanTotal = execNum(res && res.orphan_total != null ? res.orphan_total : st.orphans.length);
  st.orphanFilteredTotal = execNum(res && res.orphan_filtered_total != null ? res.orphan_filtered_total : st.orphanTotal);
  st.orphanHasMore = Boolean(res && res.orphan_has_more && (paged ? (st.orphanOffset + st.orphans.length) < st.orphanFilteredTotal : st.orphans.length < st.orphanFilteredTotal));
 } catch (err) {
  if (reqSeq !== st.seq) return;
  st.error = (err && err.message) ? String(err.message) : execT('고아 목록을 불러오지 못했습니다.', 'Failed to load orphan queue.');
 } finally {
  if (reqSeq === st.seq) {
   st.orphanLoadingMore = false;
   st.loading = false;
   renderExecBotDeliveryDrawer();
  }
 }
}

async function executeExecBotRetry() {
 const st = execDrawersState.bot, cfg = st.pendingConfirm;
 if (!cfg || st.busy || typeof api !== 'function') return;
 st.busy = true; st.error = ''; st.status = '';
 if (typeof renderExecConfirmModal === 'function') renderExecConfirmModal();
 renderExecBotDeliveryDrawer();
 try {
  const res = await api('/api/queues/bot-delivery/' + encodeURIComponent(cfg.botId) + '/retry', { method: 'POST', body: JSON.stringify({ confirm: true }) });
  st.pendingConfirm = null;
  if (typeof closeExecConfirmModal === 'function') closeExecConfirmModal(false);
  const actLabel = res && res.action === 'nudged' ? execT('SSE 재전송 알림 전송됨', 'SSE nudge dispatched') : res && res.action === 'wake_dispatched' ? execT('Wake 신호 전송됨', 'Wake hook dispatched') : execT('오프라인 보류', 'Offline deferred');
  st.status = '[' + actLabel + '] ' + execStr((res && res.detail) || '');
  st.statusTone = res && res.action === 'offline_deferred' ? 'is-warn' : '';
  await loadExecBotDelivery({ offset: st.offset, orphanOffset: st.orphanOffset });
  if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4();
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('봇 전달 재시도에 실패했습니다.', 'Bot delivery retry failed.');
  if (typeof renderExecConfirmModal === 'function') renderExecConfirmModal();
 } finally {
  st.busy = false;
  renderExecBotDeliveryDrawer();
 }
}

async function executeExecOrphanDismiss() {
 const st = execDrawersState.bot, cfg = st.pendingConfirm;
 if (!cfg || cfg.kind !== 'orphan_dismiss' || st.busy || typeof api !== 'function') return;
 st.busy = true; st.error = ''; st.status = '';
 if (typeof renderExecConfirmModal === 'function') renderExecConfirmModal();
 renderExecBotDeliveryDrawer();
 try {
  const payload = cfg.mode === 'ids' && Array.isArray(cfg.ids)
   ? { confirm: true, ids: cfg.ids }
   : { confirm: true };
  const res = await api('/api/queues/orphans/dismiss', { method: 'POST', body: JSON.stringify(payload) });
  st.pendingConfirm = null;
  if (typeof closeExecConfirmModal === 'function') closeExecConfirmModal(false);
  const dismissedCnt = execNum(res && res.dismissed);
  st.status = execT(
   '레거시 · 미등록 대상 정리 완료: ' + dismissedCnt + '건 처리됨. 대화 원문은 보존됩니다.',
   'Dismissed ' + dismissedCnt + ' legacy orphan messages. Chat history preserved.',
  );
  st.statusTone = '';
  const nextOrphanOffset = (cfg.mode === 'all' || st.orphans.length <= dismissedCnt) ? 0 : st.orphanOffset;
  await loadExecBotDelivery({ offset: st.offset, orphanOffset: nextOrphanOffset });
  if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4();
  if (typeof refresh === 'function') void refresh();
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('레거시 미전달 정리에 실패했습니다.', 'Failed to dismiss legacy orphan messages.');
  if (typeof renderExecConfirmModal === 'function') renderExecConfirmModal();
 } finally {
  st.busy = false;
  renderExecBotDeliveryDrawer();
 }
}

async function executeExecQuarantineRestore() {
 const st = execDrawersState.bot, cfg = st.pendingConfirm;
 if (!cfg || cfg.kind !== 'quarantine_restore' || st.busy || typeof api !== 'function') return;
 st.busy = true; st.error = ''; st.status = '';
 if (typeof renderExecConfirmModal === 'function') renderExecConfirmModal();
 renderExecBotDeliveryDrawer();
 try {
  const payload = cfg.mode === 'ids' && Array.isArray(cfg.ids)
   ? { confirm: true, ids: cfg.ids }
   : { confirm: true };
  const res = await api('/api/queues/bot-delivery/quarantine/restore', { method: 'POST', body: JSON.stringify(payload) });
  st.pendingConfirm = null;
  if (typeof closeExecConfirmModal === 'function') closeExecConfirmModal(false);
  const restoredCnt = execNum(res && res.restored);
  st.status = execT(
   '격리 메시지 복구 완료: ' + restoredCnt + '건이 활성 봇 전달 큐로 복귀했습니다.',
   'Restored ' + restoredCnt + ' quarantined messages back to active bot delivery queue.',
  );
  st.statusTone = '';
  await loadExecBotDelivery({ offset: 0, orphanOffset: st.orphanOffset });
  if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4();
  if (typeof refresh === 'function') void refresh();
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('격리 메시지 복구에 실패했습니다.', 'Failed to restore quarantined messages.');
  if (typeof renderExecConfirmModal === 'function') renderExecConfirmModal();
 } finally {
  st.busy = false;
  renderExecBotDeliveryDrawer();
 }
}

async function executeExecQuarantineDismiss() {
 const st = execDrawersState.bot, cfg = st.pendingConfirm;
 if (!cfg || cfg.kind !== 'quarantine_dismiss' || st.busy || typeof api !== 'function') return;
 st.busy = true; st.error = ''; st.status = '';
 if (typeof renderExecConfirmModal === 'function') renderExecConfirmModal();
 renderExecBotDeliveryDrawer();
 try {
  const payload = cfg.mode === 'ids' && Array.isArray(cfg.ids)
   ? { confirm: true, ids: cfg.ids }
   : { confirm: true };
  const res = await api('/api/queues/bot-delivery/quarantine/dismiss', { method: 'POST', body: JSON.stringify(payload) });
  st.pendingConfirm = null;
  if (typeof closeExecConfirmModal === 'function') closeExecConfirmModal(false);
  const dismissedCnt = execNum(res && res.dismissed);
  st.status = execT(
   '격리 메시지 명시 취소 완료: ' + dismissedCnt + '건 처리됨. 대화 원문은 보존됩니다.',
   'Dismissed ' + dismissedCnt + ' quarantined messages. Chat history preserved.',
  );
  st.statusTone = '';
  await loadExecBotDelivery({ offset: st.offset, orphanOffset: st.orphanOffset });
  if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4();
  if (typeof refresh === 'function') void refresh();
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('격리 메시지 취소에 실패했습니다.', 'Failed to dismiss quarantined messages.');
  if (typeof renderExecConfirmModal === 'function') renderExecConfirmModal();
 } finally {
  st.busy = false;
  renderExecBotDeliveryDrawer();
 }
}

// --- 4. Render & Entry Dispatchers (delegating to Full-Width `#execDetailSpace`) ---
function renderExecDrilldownDrawer() {
 if (typeof renderExecDetailWorkspace === 'function') renderExecDetailWorkspace();
}

function renderExecHumanUnreadDrawer() {
 if (typeof renderExecDetailWorkspace === 'function') renderExecDetailWorkspace();
}

function renderExecBotDeliveryDrawer() {
 if (typeof renderExecDetailWorkspace === 'function') renderExecDetailWorkspace();
}

function openExecDrilldown(kind, payload, triggerEl, navOpts) {
 if (typeof openExecDetailWorkspace === 'function') {
  openExecDetailWorkspace('drilldown', { kind: execStr(kind), payload: payload || {} }, triggerEl, navOpts);
 }
}

function openExecHumanUnreadDrawer(opts, triggerEl, navOpts) {
 const o = opts || {};
 if (typeof openExecDetailWorkspace === 'function') {
  openExecDetailWorkspace('queues', { tab: 'human', ...o }, triggerEl, navOpts);
 }
}

function openExecBotDeliveryDrawer(opts, triggerEl, navOpts) {
 const o = opts || {};
 if (typeof openExecDetailWorkspace === 'function') {
  openExecDetailWorkspace('queues', { tab: o.focusOrphans ? 'orphan' : 'bot', ...o }, triggerEl, navOpts);
 }
}

if (typeof window !== 'undefined') {
 window.execDrawersState = execDrawersState;
 window.openExecDrilldown = openExecDrilldown;
 window.openExecHumanUnreadDrawer = openExecHumanUnreadDrawer;
 window.openExecBotDeliveryDrawer = openExecBotDeliveryDrawer;
 window.closeAllExecDrawers = closeAllExecDrawers;
 window.execHandleDecisionAction = execHandleDecisionAction;
 window.execOpenTaskSafe = execOpenTaskSafe;
 window.execOpenScheduleSafe = execOpenScheduleSafe;
 window.execOpenOldestWaitTarget = execOpenOldestWaitTarget;
 window.fetchExecDrilldownTasks = fetchExecDrilldownTasks;
 window.execBuildDrilldownTaskParams = execBuildDrilldownTaskParams;
 window.execBuildDrilldownFallbackItems = execBuildDrilldownFallbackItems;
 window.executeExecOrphanDismiss = executeExecOrphanDismiss;
 window.executeExecQuarantineRestore = executeExecQuarantineRestore;
 window.executeExecQuarantineDismiss = executeExecQuarantineDismiss;
}
