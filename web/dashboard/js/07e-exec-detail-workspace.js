// --- Full-Width Main-Content Executive Detail Workspace (Issue #494 Stage 2) ---
// Renders ALL multi-row and analytical drilldowns inside `<section id="execDetailSpace">`
// inside `<main class="workspace">` (NEVER inside a narrow right-side drawer):
//   1. Queue Detail (`#detail/queues?tab=human|bot|orphan&...`)
//   2. Org Detail (`#detail/org/:id?window=...&filter=...&section=...`)
//   3. Business Detail (`#detail/business/:id?window=...&section=...`)
//   4. Tasks / Matrix / KPI / Overview Detail (`#detail/tasks?...`, `#detail/overview/:kind?...`)
// Preserves Home window, focus, scrollTop/scrollY, and keyboard focus across
// `← 경영 홈`, `Alt+Left`, and browser Back (`history.pushState` / `popstate`).

var execDetailState = {
 open: false,
 routeType: '', // 'queues' | 'org' | 'business' | 'tasks' | 'overview'
 queueTab: 'bot', // 'human' | 'bot' | 'orphan'
 homeSnapshot: null,
 confirmTrigger: null,
 searchTimer: null,
 lastHash: '',
};

function execDwSafeSelector(el) {
 if (!el || el.nodeType !== 1) return '';
 if (el.id) return '#' + el.id.replace(/([^\w-])/g, '\\$1');
 if (el.dataset) {
  if (el.dataset.execKey) return 'button[data-exec-key="' + el.dataset.execKey.replace(/"/g, '\\"') + '"]';
  if (el.dataset.qpBotDetail) return 'button[data-qp-bot-detail="' + el.dataset.qpBotDetail.replace(/"/g, '\\"') + '"]';
  if (el.dataset.qpAction) return 'button[data-qp-action="' + el.dataset.qpAction.replace(/"/g, '\\"') + '"]';
 }
 return '';
}

function execDwBuildHash() {
 const dd = execDrawersState.drilldown;
 const activeWin = execStr((typeof execV4State !== 'undefined' && execV4State.window) || '7d');
 if (execDetailState.routeType === 'queues') {
  const tab = execDetailState.queueTab || 'bot';
  const qs = new URLSearchParams();
  qs.set('tab', tab);
  if (tab === 'human') {
   const st = execDrawersState.human;
   if (st.kind && st.kind !== 'all') qs.set('kind', st.kind);
   if (st.roomId) qs.set('room_id', st.roomId);
   if (st.ageBucket) qs.set('age_bucket', st.ageBucket);
   if (st.ageBucket && st.ageAsOf) qs.set('age_as_of', st.ageAsOf);
   if (execStr(st.searchQuery).trim()) qs.set('q', execStr(st.searchQuery).trim());
   if (st.sortDir === 'oldest') qs.set('sort', 'oldest');
   const page = Math.floor(execNum(st.offset) / Math.max(1, execNum(st.pageLimit || 50))) + 1;
   if (page > 1) qs.set('page', String(page));
  } else {
   const st = execDrawersState.bot;
   if (tab === 'bot') {
    if (st.botId) qs.set('bot_id', st.botId);
    if (st.statusFilter && st.statusFilter !== 'all') {
     qs.set('status', st.statusFilter === 'online' ? 'actionable_pending' : st.statusFilter === 'offline' ? 'offline_waiting' : st.statusFilter);
    }
    const page = Math.floor(execNum(st.offset) / Math.max(1, execNum(st.pageLimit || 50))) + 1;
    if (page > 1) qs.set('page', String(page));
   } else {
    const page = Math.floor(execNum(st.orphanOffset) / Math.max(1, execNum(st.orphanPageLimit || 15))) + 1;
    if (page > 1) qs.set('page', String(page));
   }
   if (st.ageBucket) qs.set('age_bucket', st.ageBucket);
   if (st.ageBucket && st.ageAsOf) qs.set('age_as_of', st.ageAsOf);
   if (execStr(st.searchQuery).trim()) qs.set('q', execStr(st.searchQuery).trim());
   if (st.sortDir === 'oldest') qs.set('sort', 'oldest');
  }
  return '#detail/queues?' + qs.toString();
 }
 if (execDetailState.routeType === 'org') {
  const ctx = execResolveDrilldownContext('org_detail', dd.payload, execActiveOverviewData());
  const oid = ctx.org && ctx.org.id != null ? String(ctx.org.id) : 'unassigned';
  const qs = new URLSearchParams();
  qs.set('window', activeWin);
  if (dd.taskFilter && dd.taskFilter !== 'all') qs.set('filter', dd.taskFilter);
  if (dd.focusSection) qs.set('section', dd.focusSection);
  if (execStr(dd.searchQuery).trim()) qs.set('q', execStr(dd.searchQuery).trim());
  if (dd.sortKey && dd.sortKey !== 'default') qs.set('sort', dd.sortKey);
  return '#detail/org/' + encodeURIComponent(oid) + '?' + qs.toString();
 }
 if (execDetailState.routeType === 'business') {
  const ctx = execResolveDrilldownContext('business_detail', dd.payload, execActiveOverviewData());
  const bid = ctx.biz && ctx.biz.id != null ? String(ctx.biz.id) : execStr(dd.payload && dd.payload.unitId);
  const qs = new URLSearchParams();
  qs.set('window', activeWin);
  if (dd.focusSection) qs.set('section', dd.focusSection);
  if (dd.taskFilter && dd.taskFilter !== 'all') qs.set('filter', dd.taskFilter);
  if (execStr(dd.searchQuery).trim()) qs.set('q', execStr(dd.searchQuery).trim());
  if (dd.sortKey && dd.sortKey !== 'default') qs.set('sort', dd.sortKey);
  return '#detail/business/' + encodeURIComponent(bid || '0') + '?' + qs.toString();
 }
 if (execDetailState.routeType === 'tasks') {
  const qs = new URLSearchParams();
  const scope = dd.kind === 'matrix_cell' ? 'matrix_cell' : dd.kind === 'matrix_unlinked' ? 'matrix_unlinked' : 'kpi_tasks';
  qs.set('scope', scope);
  qs.set('window', activeWin);
  if (dd.taskFilter) qs.set('task_filter', dd.taskFilter);
  if (dd.unconfirmedCompletedAt) qs.set('unconfirmed_completed_at', '1');
  if (dd.confirmedCompletedAt) qs.set('confirmed_completed_at', '1');
  if (dd.bucketStart) qs.set('bucket_start', dd.bucketStart);
  if (dd.bucketEnd) qs.set('bucket_end', dd.bucketEnd);
  if (dd.dateKst) qs.set('date_kst', dd.dateKst);
  if (dd.bucketLabel) qs.set('bucket_label', dd.bucketLabel);
  if (dd.payload && dd.payload.org_id != null) qs.set('org_id', String(dd.payload.org_id));
  if (dd.payload && dd.payload.business_id != null) qs.set('business_id', String(dd.payload.business_id));
  if (scope === 'matrix_unlinked' && dd.unlinkedCategory) qs.set('unlinked_category', dd.unlinkedCategory);
  if (execStr(dd.searchQuery).trim()) qs.set('q', execStr(dd.searchQuery).trim());
  if (dd.sortKey && dd.sortKey !== 'default') qs.set('sort', dd.sortKey);
  return '#detail/tasks?' + qs.toString();
 }
 if (execDetailState.routeType === 'decisions' && typeof execDecBuildHash === 'function') {
  return execDecBuildHash();
 }
 const qs = new URLSearchParams();
 qs.set('window', activeWin);
 if (dd.kind === 'activity_org' && dd.payload && dd.payload.orgActivity) {
  qs.set('org_id', dd.payload.orgActivity.org_id == null ? 'unassigned' : String(dd.payload.orgActivity.org_id));
 }
 if (dd.kind === 'activity_bot' && dd.payload && dd.payload.bot && dd.payload.bot.peer_id) {
  qs.set('peer_id', execStr(dd.payload.bot.peer_id));
 }
 if (dd.kind === 'kpi_bots' && dd.botFilter) {
  qs.set('bot_filter', execStr(dd.botFilter));
 }
 if (execStr(dd.searchQuery).trim()) qs.set('q', execStr(dd.searchQuery).trim());
 return '#detail/overview/' + encodeURIComponent(dd.kind || 'ops_failures') + '?' + qs.toString();
}

function execDwSyncHistory(mode) {
 if (mode === 'none' || typeof history === 'undefined' || typeof location === 'undefined') return;
 const hash = execDwBuildHash();
 execDetailState.lastHash = hash;
 const url = location.pathname + location.search + hash;
 try {
  if (mode === 'push' && typeof history.pushState === 'function') {
   if (location.hash !== hash) history.pushState({ execDetail: true, hash }, '', url);
  } else if (typeof history.replaceState === 'function') {
   history.replaceState({ execDetail: true, hash }, '', url);
  }
 } catch {}
}

function parseExecDetailRouteHash(hashValue) {
 const raw = execStr(hashValue).trim();
 if (!raw.startsWith('#detail')) return null;
 const qIdx = raw.indexOf('?');
 const pathPart = qIdx >= 0 ? raw.slice(1, qIdx) : raw.slice(1);
 const qs = new URLSearchParams(qIdx >= 0 ? raw.slice(qIdx + 1) : '');
 const segs = pathPart.split('/').filter(Boolean); // ['detail', ...]
 const sub = segs[1] || 'queues';

 if (sub === 'queues') {
  const tabRaw = execStr(qs.get('tab') || 'bot').toLowerCase();
  const tab = (tabRaw === 'human' || tabRaw === 'orphan') ? tabRaw : 'bot';
  const statusRaw = execStr(qs.get('status') || qs.get('reconciliation_class') || 'all').toLowerCase();
  const status = (statusRaw === 'online_stuck' || statusRaw === 'online' || statusRaw === 'actionable_pending')
   ? 'actionable_pending'
   : (statusRaw === 'offline_queued' || statusRaw === 'offline' || statusRaw === 'offline_waiting')
    ? 'offline_waiting'
    : (statusRaw === 'delivery_ack_unknown' || statusRaw === 'resolved_or_informational')
     ? statusRaw
     : 'all';
  const kindRaw = execStr(qs.get('kind') || 'all').toLowerCase();
  const kind = ['all', 'action', 'info', 'silent'].includes(kindRaw) ? kindRaw : 'all';
  const sort = qs.get('sort') === 'oldest' ? 'oldest' : 'newest';
  const page = Math.max(1, parseInt(qs.get('page') || '1', 10) || 1);
  const ageRaw = execStr(qs.get('age_bucket') || '').toLowerCase();
  const ageBucket = ['lt1h', '1_6h', '6_24h', '1_3d', 'gt3d'].includes(ageRaw) ? ageRaw : '';
  const ageAsOf = execStr(qs.get('age_as_of') || '').trim();
  return { mode: 'queues', params: { tab, botId: qs.get('bot_id') || '', roomId: qs.get('room_id') || '', ageBucket, ageAsOf, kind, status, q: qs.get('q') || '', sort, page } };
 }
 if (sub === 'org') {
  const idRaw = decodeURIComponent(segs[2] || 'unassigned');
  const orgId = idRaw === 'unassigned' ? null : (Number(idRaw) || null);
  return {
   mode: 'drilldown',
   window: qs.get('window') || '',
   params: {
    kind: 'org_detail',
    payload: { org: { id: orgId }, orgId: idRaw, initialTaskFilter: qs.get('filter') || 'all', focusSection: qs.get('section') || '' },
    q: qs.get('q') || '',
    sort: qs.get('sort') || 'default',
   },
  };
 }
 if (sub === 'business') {
  const idNum = Number(decodeURIComponent(segs[2] || '0')) || 0;
  return {
   mode: 'drilldown',
   window: qs.get('window') || '',
   params: {
    kind: 'business_detail',
    payload: { unitId: idNum, initialTaskFilter: qs.get('filter') || 'all', focusSection: qs.get('section') || '' },
    q: qs.get('q') || '',
    sort: qs.get('sort') || 'default',
   },
  };
 }
 if (sub === 'tasks') {
  const scope = execStr(qs.get('scope') || 'kpi_tasks');
  const kind = scope === 'matrix_cell' ? 'matrix_cell' : scope === 'matrix_unlinked' ? 'matrix_unlinked' : 'kpi_tasks';
  const payload = {
   initialTaskFilter: qs.get('task_filter') || (kind === 'kpi_tasks' ? 'open' : 'all'),
   unconfirmedCompletedAt: qs.get('unconfirmed_completed_at') === '1' || qs.get('unconfirmed_completed_at') === 'true',
   confirmedCompletedAt: qs.get('confirmed_completed_at') === '1' || qs.get('confirmed_completed_at') === 'true',
   bucketStart: qs.get('bucket_start') || '',
   bucketEnd: qs.get('bucket_end') || '',
   dateKst: qs.get('date_kst') || '',
   bucketLabel: qs.get('bucket_label') || '',
   org_id: qs.get('org_id') ? Number(qs.get('org_id')) : undefined,
   business_id: qs.get('business_id') ? Number(qs.get('business_id')) : undefined,
   unlinkedCategory: qs.get('unlinked_category') || 'all',
  };
  return { mode: 'drilldown', window: qs.get('window') || '', params: { kind, payload, q: qs.get('q') || '', sort: qs.get('sort') || 'default' } };
 }
 if (sub === 'decisions') {
  const rawId = segs.length > 2 ? decodeURIComponent(segs.slice(2).join('/')) : '';
  return {
   mode: 'decisions',
   params: {
    mode: rawId ? 'detail' : 'list',
    id: rawId,
    lane: qs.get('lane') || 'ceo',
    kind: qs.get('kind') || 'all',
    status: qs.get('status') || 'open',
    q: qs.get('q') || '',
    sort: qs.get('sort') || 'priority',
    dedup: qs.has('dedup') ? (qs.get('dedup') === '1') : true,
    page: Math.max(1, parseInt(qs.get('page') || '1', 10) || 1),
   },
  };
 }
 const overviewKind = decodeURIComponent(segs[2] || 'ops_failures');
 const ovPayload = {};
 if (overviewKind === 'activity_org' && qs.has('org_id')) {
  const rawOid = qs.get('org_id') || '';
  ovPayload.orgId = rawOid === 'unassigned' ? null : (Number(rawOid) || null);
 }
 if (overviewKind === 'activity_bot' && qs.get('peer_id')) {
  ovPayload.peerId = qs.get('peer_id') || '';
 }
 if (overviewKind === 'kpi_bots' && qs.get('bot_filter')) {
  ovPayload.botFilter = qs.get('bot_filter') || '';
 }
 return { mode: 'drilldown', window: qs.get('window') || '', params: { kind: overviewKind, payload: ovPayload, q: qs.get('q') || '', sort: qs.get('sort') || 'default' } };
}

function captureExecHomeSnapshot(triggerEl) {
 const homeEl = $('homeOverviewSpace');
 const data = execActiveOverviewData();
 const activeWin = execStr((typeof execV4State !== 'undefined' && execV4State.window) || data.window || '7d');
 const trig = triggerEl || document.activeElement || null;
 return {
  window: activeWin,
  focus: typeof execV4State !== 'undefined' ? execV4State.focus : 'all',
  activityMode: typeof execV4State !== 'undefined' ? execV4State.activityMode : 'org',
  homeScrollTop: homeEl ? homeEl.scrollTop : 0,
  windowScrollY: typeof window !== 'undefined' ? (window.scrollY || document.documentElement.scrollTop || 0) : 0,
  triggerEl: trig,
  triggerSelector: execDwSafeSelector(trig),
  rangeLabel: execStr(data.range_label_kst).replace(/\u2014/g, '-'),
  windowLabel: execWindowLabel(activeWin),
 };
}

function execDwRestoreHomeSnapshot(restoreFocus) {
 const snap = execDetailState.homeSnapshot;
 if (!snap) return;
 if (typeof execV4State !== 'undefined') {
  const winChanged = execV4State.window !== snap.window;
  execV4State.window = snap.window;
  execV4State.focus = snap.focus;
  execV4State.activityMode = snap.activityMode;
  execV4State.lastRenderSig = '';
  if (typeof renderExecDashboardV4 === 'function') renderExecDashboardV4(true, { skipFetch: !winChanged });
  if (winChanged && typeof fetchExecutiveOverviewV4 === 'function') void fetchExecutiveOverviewV4({ window: snap.window, force: true });
 }
 const applyScroll = () => {
  const homeEl = $('homeOverviewSpace');
  if (homeEl && snap.homeScrollTop > 0) homeEl.scrollTop = snap.homeScrollTop;
  if (typeof window !== 'undefined' && snap.windowScrollY > 0) {
   try { window.scrollTo(0, snap.windowScrollY); } catch {}
  }
 };
 applyScroll();
 requestAnimationFrame(() => {
  applyScroll();
  if (restoreFocus !== false) {
   let target = snap.triggerEl && snap.triggerEl.isConnected ? snap.triggerEl : null;
   if (!target && snap.triggerSelector) {
    try { target = document.querySelector(snap.triggerSelector); } catch {}
   }
   if (target && typeof target.focus === 'function') {
    try { target.focus({ preventScroll: true }); } catch { try { target.focus(); } catch {} }
   }
   applyScroll();
  }
 });
}

function execDwApplyFocusSectionAndTarget() {
 const host = $('execDetailSpace');
 if (!host || !execDetailState.open) return false;
 const active = document.activeElement;
 if (active && host.contains(active) && (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.tagName === 'SELECT')) {
  return false;
 }
 const targetRow = host.querySelector('[data-exec-focused-target="1"]');
 if (targetRow) {
  requestAnimationFrame(() => {
   if (!targetRow.isConnected) return;
   try { targetRow.scrollIntoView({ block: 'center', behavior: 'instant' }); } catch { try { targetRow.scrollIntoView({ block: 'center' }); } catch {} }
   const actBtn = targetRow.querySelector('button:not([disabled])');
   if (actBtn && typeof actBtn.focus === 'function') {
    try { actBtn.focus({ preventScroll: true }); } catch { try { actBtn.focus(); } catch {} }
   }
  });
  return true;
 }
 const targetSecName = execStr(execDrawersState && execDrawersState.drilldown && execDrawersState.drilldown.focusSection).trim();
 if (targetSecName) {
  const safeSec = targetSecName.replace(/"/g, '');
  const sec = host.querySelector('[data-exec-section="' + safeSec + '"]');
  if (sec) {
   requestAnimationFrame(() => {
    if (!sec.isConnected) return;
    try { sec.scrollIntoView({ block: 'start', behavior: 'instant' }); } catch { try { sec.scrollIntoView({ block: 'start' }); } catch {} }
    const heading = sec.querySelector('h2, h3');
    if (heading) {
     if (!heading.hasAttribute('tabindex')) heading.setAttribute('tabindex', '-1');
     try { heading.focus({ preventScroll: true }); } catch { try { heading.focus(); } catch {} }
    }
   });
   return true;
  }
 }
 return false;
}

function openExecDetailWorkspace(mode, params, triggerEl, navOpts) {
 const opts = navOpts || {};
 const p = params || {};
 const wasOpen = execDetailState.open;
 const prevHashBeforeNav = wasOpen ? execDwBuildHash() : '';
 if (!wasOpen) {
  execDetailState.homeSnapshot = captureExecHomeSnapshot(triggerEl);
 }
 closeAllExecDrawers(false);
 if (typeof closeQueuePopover === 'function') closeQueuePopover(false);
 // Keep narrow side inspector collapsed on detail entry so main workspace gets full width.
 if (!wasOpen && typeof setInspectorCollapsed === 'function') {
  setInspectorCollapsed(true);
 }

 if (mode === 'decisions') {
  execDetailState.routeType = 'decisions';
  if (typeof execDecisionState !== 'undefined') {
   if (p.mode === 'detail' && p.id) {
    execDecisionState.mode = 'detail';
    execDecisionState.selectedId = execStr(p.id);
   } else {
    execDecisionState.mode = 'list';
    if (p.lane !== undefined) execDecisionState.lane = execStr(p.lane || 'ceo');
    if (p.kind !== undefined) execDecisionState.kind = execStr(p.kind || 'all');
    if (p.status !== undefined) execDecisionState.status = execStr(p.status || 'open');
    if (p.q !== undefined) execDecisionState.q = execStr(p.q || '');
    if (p.sort !== undefined) execDecisionState.sort = execStr(p.sort || 'priority');
    if (p.dedup !== undefined) execDecisionState.dedup = Boolean(p.dedup);
    if (p.page !== undefined) {
     execDecisionState.offset = (Math.max(1, Number(p.page) || 1) - 1) * (execDecisionState.limit || 25);
    }
   }
  }
 } else if (mode === 'queues') {
  execDetailState.routeType = 'queues';
  execDetailState.queueTab = (p.tab === 'human' || p.tab === 'orphan') ? p.tab : 'bot';
  const page = Math.max(1, Number(p.page) || 1);
  if (execDetailState.queueTab === 'human') {
   const h = execDrawersState.human;
   Object.assign(h, {
    kind: p.kind || 'all',
    roomId: p.roomId || '',
    ageBucket: p.ageBucket || '',
    ageAsOf: p.ageAsOf || '',
    expectedBucketCount: p.expectedBucketCount != null ? Number(p.expectedBucketCount) : null,
    focusMessageId: p.focusMessageId != null ? Number(p.focusMessageId) : null,
    autoFocusSingle: Boolean(p.autoFocusSingle),
    searchQuery: p.q != null ? execStr(p.q) : '',
    sortDir: p.sort === 'oldest' ? 'oldest' : 'newest',
    offset: (page - 1) * Math.max(1, Number(h.pageLimit) || 50),
    items: [], total: 0, hasMore: false, selectedIds: new Set(), pendingConfirm: null, status: '', statusTone: '', error: '',
   });
  } else {
   const b = execDrawersState.bot;
   const lim = Math.max(1, Number(b.pageLimit) || 50);
   const oLim = Math.max(1, Number(b.orphanPageLimit) || 15);
   const rawSt = execStr(p.status || 'all').toLowerCase();
   const normSt = (rawSt === 'online' || rawSt === 'online_stuck' || rawSt === 'actionable_pending')
    ? 'actionable_pending'
    : (rawSt === 'offline' || rawSt === 'offline_queued' || rawSt === 'offline_waiting')
     ? 'offline_waiting'
     : (rawSt === 'delivery_ack_unknown' || rawSt === 'resolved_or_informational')
      ? rawSt
      : 'all';
   Object.assign(b, {
    statusFilter: normSt,
    botId: p.botId || '',
    ageBucket: p.ageBucket || '',
    ageAsOf: p.ageAsOf || '',
    expectedBucketCount: p.expectedBucketCount != null ? Number(p.expectedBucketCount) : null,
    focusOrphans: execDetailState.queueTab === 'orphan',
    focusMessageId: p.focusMessageId != null ? Number(p.focusMessageId) : null,
    autoFocusSingle: Boolean(p.autoFocusSingle),
    searchQuery: p.q != null ? execStr(p.q) : '',
    sortDir: p.sort === 'oldest' ? 'oldest' : 'newest',
    offset: execDetailState.queueTab === 'bot' ? (page - 1) * lim : 0,
    orphanOffset: execDetailState.queueTab === 'orphan' ? (page - 1) * oLim : 0,
    items: [], filteredTotal: 0, hasMore: false, orphans: [], orphanTotal: 0, orphanFilteredTotal: 0, orphanHasMore: false,
    pendingConfirm: null, status: '', statusTone: '', error: '',
   });
  }
 } else {
  const kind = execStr(p.kind);
  const payload = p.payload || {};
  execDetailState.routeType = kind === 'org_detail' ? 'org'
   : kind === 'business_detail' ? 'business'
   : (kind === 'matrix_cell' || kind === 'matrix_unlinked' || kind === 'kpi_tasks') ? 'tasks'
   : 'overview';
  const dd = execDrawersState.drilldown;
  const prevSeq = dd.tasks ? execNum(dd.tasks.seq) : 0;
  dd.kind = kind;
  dd.payload = payload;
  dd.taskFilter = execStr(payload.initialTaskFilter) || (kind === 'kpi_tasks' ? 'open' : 'all');
  dd.focusSection = execStr(payload.focusSection);
  dd.focusTaskId = payload.focusTaskId != null ? Number(payload.focusTaskId) : null;
  dd.focusBotId = execStr(payload.focusBotId);
  dd.botFilter = execStr(payload.botFilter);
  dd.unlinkedCategory = execStr(payload.unlinkedCategory) || 'all';
  dd.bucketStart = execStr(payload.bucketStart);
  dd.bucketEnd = execStr(payload.bucketEnd);
  dd.bucketLabel = execStr(payload.bucketLabel);
  dd.dateKst = execStr(payload.dateKst);
  dd.unconfirmedCompletedAt = Boolean(payload.unconfirmedCompletedAt);
  dd.confirmedCompletedAt = Boolean(payload.confirmedCompletedAt);
  dd.searchQuery = p.q != null ? execStr(p.q) : '';
  dd.sortKey = p.sort || 'default';
  dd.cache = new Map();
  dd.tasks = {
   key: '', items: [], taskIds: [], total: 0, offset: 0, limit: Math.max(1, Math.min(500, Number(dd.pageLimit) || 100)),
   hasMore: false, loading: false, loadingMore: false, error: '', fallbackUsed: false, seq: prevSeq + 1, inFlightKey: '', driftResets: 0,
  };
 }

 execDetailState.open = true;
 if (typeof syncHomeSurfaceNav === 'function') syncHomeSurfaceNav();
 else {
  if (document.body) {
   document.body.classList.remove('overview-mode');
   document.body.classList.add('exec-detail-mode');
  }
  const sp = $('execDetailSpace');
  if (sp) sp.hidden = false;
 }

 const nextHashAfterNav = execDwBuildHash();
 const isDistinctSubRoute = wasOpen && prevHashBeforeNav && nextHashAfterNav && prevHashBeforeNav.split('?')[0] !== nextHashAfterNav.split('?')[0];
 const histMode = opts.fromHistory ? 'none' : ((!wasOpen || isDistinctSubRoute) ? 'push' : 'replace');
 execDwSyncHistory(histMode);

 const host = $('execDetailSpace');
 if (host) host.scrollTop = 0;
 renderExecDetailWorkspace();

 if (mode === 'decisions') {
  if (!p.skipFetch) {
   if (execDecisionState.mode === 'detail' && execDecisionState.selectedId && typeof fetchExecDecisionDetail === 'function') {
    void fetchExecDecisionDetail(execDecisionState.selectedId);
   } else if (typeof fetchExecDecisionList === 'function') {
    void fetchExecDecisionList();
   }
  }
 } else if (mode === 'queues') {
  if (execDetailState.queueTab === 'human') {
   void loadExecHumanUnread({ offset: execDrawersState.human.offset });
   if (!execDrawersState.bot.data) void loadExecBotDelivery({ offset: 0, orphanOffset: 0 });
  } else {
   void loadExecBotDelivery({ offset: execDrawersState.bot.offset, orphanOffset: execDrawersState.bot.orphanOffset });
   if (!execDrawersState.human.data) void loadExecHumanUnread({ offset: 0 });
  }
 } else {
  execTriggerDrilldownTasksFetch(false);
 }

 const focusedTarget = execDwApplyFocusSectionAndTarget();
 if (!focusedTarget) {
  requestAnimationFrame(() => {
   const backBtn = $('execDetailBackBtn');
   if (backBtn && typeof backBtn.focus === 'function') {
    try { backBtn.focus({ preventScroll: true }); } catch { try { backBtn.focus(); } catch {} }
   }
  });
 }
}

function openExecDetailFromHash(hashValue, opts) {
 const parsed = parseExecDetailRouteHash(hashValue);
 if (!parsed) return false;
 if (parsed.window && typeof setExecV4Window === 'function' && typeof execV4State !== 'undefined' && execV4State.window !== parsed.window) {
  execV4State.window = parsed.window;
  if (typeof fetchExecutiveOverviewV4 === 'function') void fetchExecutiveOverviewV4({ window: parsed.window, force: true });
 }
 openExecDetailWorkspace(parsed.mode, parsed.params, null, { fromHistory: Boolean(opts && opts.fromHistory) });
 return true;
}

function closeExecDetailWorkspace(opts) {
 const o = opts || {};
 if (!execDetailState.open) return;
 execDetailState.open = false;
 if (execDetailState.searchTimer) { clearTimeout(execDetailState.searchTimer); execDetailState.searchTimer = null; }
 closeExecConfirmModal(false);

 if (o.syncHistory !== 'none' && typeof history !== 'undefined' && typeof location !== 'undefined') {
  if (/^#detail(?:\/|\?|$)/.test(location.hash || '')) {
   try {
    if (typeof history.replaceState === 'function') history.replaceState(null, '', location.pathname + location.search);
   } catch {}
  }
 }

 if (!o.skipSurfaceSync && typeof syncHomeSurfaceNav === 'function') {
  if (o.restoreHome !== false && typeof homeSurfaceMode !== 'undefined') homeSurfaceMode = 'overview';
  syncHomeSurfaceNav();
 } else if (!o.skipSurfaceSync) {
  if (document.body) {
   document.body.classList.remove('exec-detail-mode');
   if (o.restoreHome !== false) document.body.classList.add('overview-mode');
  }
  const sp = $('execDetailSpace');
  if (sp) sp.hidden = true;
 }

 if (o.restoreHome !== false) {
  execDwRestoreHomeSnapshot(o.restoreFocus !== false);
 }
}

function execJumpToBoardFromDetail(filterOpts) {
 const f = filterOpts || {};
 closeExecDetailWorkspace({ restoreHome: false, syncHistory: 'none', restoreFocus: false, skipSurfaceSync: true });
 if (typeof applyBoardFilterPreset === 'function') {
  const preset = {};
  if (f.status && ['queued', 'in_progress', 'review', 'done'].includes(f.status)) preset.status = f.status;
  if (f.assignee) preset.assignee = f.assignee;
  if (f.q) preset.q = f.q;
  if (Object.keys(preset).length) applyBoardFilterPreset(preset);
 }
 if (typeof setBoardMode === 'function') setBoardMode(true, true);
}

// --- Short Confirmation Modal (`#execConfirmModal`) ---
function execEnsureConfirmModal() {
 let dlg = $('execConfirmModal');
 if (dlg) return dlg;
 dlg = document.createElement('dialog');
 dlg.id = 'execConfirmModal';
 dlg.className = 'exec-confirm-modal';
 dlg.setAttribute('role', 'alertdialog');
 dlg.setAttribute('aria-modal', 'true');
 dlg.setAttribute('aria-labelledby', 'execConfirmModalTitle');
 dlg.addEventListener('cancel', ev => {
  ev.preventDefault();
  closeExecConfirmModal(true);
 });
 dlg.addEventListener('click', ev => {
  if (ev.target === dlg) closeExecConfirmModal(true);
 });
 document.body.append(dlg);
 return dlg;
}

function openExecConfirmModal(kind, cfg, triggerEl) {
 execDetailState.confirmTrigger = triggerEl || document.activeElement || null;
 if (kind === 'human_ack') {
  execDrawersState.human.pendingConfirm = cfg;
  execDrawersState.bot.pendingConfirm = null;
 } else if (kind === 'bot_retry') {
  execDrawersState.bot.pendingConfirm = cfg;
  execDrawersState.human.pendingConfirm = null;
 } else if (kind === 'orphan_dismiss') {
  execDrawersState.bot.pendingConfirm = { ...(cfg || {}), kind: 'orphan_dismiss' };
  execDrawersState.human.pendingConfirm = null;
 } else if (kind === 'quarantine_restore') {
  execDrawersState.bot.pendingConfirm = { ...(cfg || {}), kind: 'quarantine_restore' };
  execDrawersState.human.pendingConfirm = null;
 } else if (kind === 'quarantine_dismiss') {
  execDrawersState.bot.pendingConfirm = { ...(cfg || {}), kind: 'quarantine_dismiss' };
  execDrawersState.human.pendingConfirm = null;
 }
 const dlg = execEnsureConfirmModal();
 renderExecConfirmModal();
 if (!dlg.open) {
  if (typeof dlg.showModal === 'function') {
   try { dlg.showModal(); } catch { dlg.setAttribute('open', ''); }
  } else {
   dlg.setAttribute('open', '');
  }
 }
 requestAnimationFrame(() => {
  const focusBtn = dlg.querySelector('button[data-exec-confirm-cancel="1"]') || dlg.querySelector('button');
  if (focusBtn && typeof focusBtn.focus === 'function') focusBtn.focus();
 });
}

function closeExecConfirmModal(restoreFocus) {
 execDrawersState.human.pendingConfirm = null;
 execDrawersState.bot.pendingConfirm = null;
 const dlg = $('execConfirmModal');
 if (dlg && dlg.open) {
  if (typeof dlg.close === 'function') {
   try { dlg.close(); } catch { dlg.removeAttribute('open'); }
  } else {
   dlg.removeAttribute('open');
  }
 }
 const trig = execDetailState.confirmTrigger;
 execDetailState.confirmTrigger = null;
 if (restoreFocus && trig && trig.isConnected && typeof trig.focus === 'function') {
  requestAnimationFrame(() => { try { trig.focus(); } catch {} });
 }
}

function renderExecConfirmModal() {
 const dlg = $('execConfirmModal');
 if (!dlg) return;
 const hCfg = execDrawersState.human.pendingConfirm;
 const bCfg = execDrawersState.bot.pendingConfirm;
 if (!hCfg && !bCfg) return;

 const inner = execEl('div', 'exec-confirm-modal-inner');
 const head = execEl('header', 'exec-confirm-modal-head');
 const titleEl = execEl('h2', 'exec-confirm-modal-title');
 titleEl.id = 'execConfirmModalTitle';
 const closeX = execBtn('exec-drawer-close', '×', () => closeExecConfirmModal(true), { 'aria-label': execT('확인 창 닫기', 'Close confirmation dialog') });
 head.append(titleEl, closeX);

 const body = execEl('div', 'exec-confirm-modal-body');
 const foot = execEl('footer', 'exec-confirm-modal-foot');

 if (hCfg) {
  const st = execDrawersState.human;
  inner.id = 'execHumanAckConfirmBox';
  titleEl.textContent = execT('읽음 확인 최종 승인', 'Confirm Read Acknowledgement');
  const msg = hCfg.mode === 'room_id'
   ? execT('대화방 "' + hCfg.roomName + '"의 ' + (hCfg.scope === 'info_only' ? '단순 안내 ' : '전체 ') + hCfg.count + '건을 읽음 확인 처리할까요?', 'Mark ' + hCfg.count + (hCfg.scope === 'info_only' ? ' info-only' : '') + ' messages in "' + hCfg.roomName + '" as read?')
   : execT('선택한 ' + hCfg.count + '건을 읽음 확인 처리할까요?', 'Mark ' + hCfg.count + ' selected messages as read?');
  body.append(
   execEl('p', 'exec-confirm-modal-msg', msg),
   execEl('p', 'exec-confirm-modal-note', execT('원문 메시지는 보존되며 봇 전달 큐와 승인 요청은 변경되지 않습니다.', 'Original messages stay intact; bot delivery queues and pending approvals are untouched.')),
  );
  if (st.error) body.append(execEl('div', 'exec-dw-status is-error', st.error));
  const cancelBtn = execBtn('exec-mini-btn', execT('취소', 'Cancel'), () => closeExecConfirmModal(true), { 'data-exec-confirm-cancel': '1' });
  cancelBtn.disabled = st.busy;
  const okBtn = execBtn('exec-cta-btn', st.busy ? execT('처리 중…', 'Processing…') : execT('읽음 확인 실행', 'Confirm Read Ack'), () => { void executeExecHumanAck(); }, { id: 'execHumanAckConfirmSubmit' });
  okBtn.disabled = st.busy;
  foot.append(cancelBtn, okBtn);
 } else if (bCfg && bCfg.kind === 'orphan_dismiss') {
  const st = execDrawersState.bot;
  inner.id = 'execOrphanDismissConfirmBox';
  titleEl.textContent = execT('레거시 · 미등록 대상 정리 확인', 'Confirm Legacy Orphan Dismiss');
  const msg = bCfg.mode === 'ids' && Array.isArray(bCfg.ids) && bCfg.ids.length === 1
   ? execT('레거시 미전달 메시지 #' + bCfg.ids[0] + '을(를) 정리할까요?', 'Dismiss legacy undelivered message #' + bCfg.ids[0] + '?')
   : execT('레거시 · 미등록 대상 미전달 ' + execNum(bCfg.count) + '건을 전체 정리할까요?', 'Dismiss all ' + execNum(bCfg.count) + ' legacy / unregistered undelivered messages?');
  body.append(
   execEl('p', 'exec-confirm-modal-msg', msg),
   execEl('p', 'exec-confirm-modal-note', execT('대화 기록 원문은 삭제되지 않고 보존되며, 정상 봇 전달 큐와 사람 미확인 큐는 변경되지 않습니다.', 'Original chat history stays intact; active bot delivery and human unread queues are untouched.')),
  );
  if (st.error) body.append(execEl('div', 'exec-dw-status is-error', st.error));
  const cancelBtn = execBtn('exec-mini-btn', execT('취소', 'Cancel'), () => closeExecConfirmModal(true), { 'data-exec-confirm-cancel': '1' });
  cancelBtn.disabled = st.busy;
  const okBtn = execBtn('exec-cta-btn', st.busy ? execT('정리 중…', 'Dismissing…') : execT('정리 실행', 'Confirm Dismiss'), () => { void executeExecOrphanDismiss(); }, { id: 'execOrphanDismissConfirmSubmit' });
  okBtn.disabled = st.busy;
  foot.append(cancelBtn, okBtn);
 } else if (bCfg && bCfg.kind === 'quarantine_restore') {
  const st = execDrawersState.bot;
  inner.id = 'execQuarantineRestoreConfirmBox';
  titleEl.textContent = execT('격리 메시지 전달 큐 복구 확인', 'Confirm Quarantine Restore');
  const msg = bCfg.mode === 'ids' && Array.isArray(bCfg.ids) && bCfg.ids.length === 1
   ? execT('격리된 메시지 #' + bCfg.ids[0] + '을(를) 활성 봇 전달 큐로 복구할까요?', 'Restore quarantined message #' + bCfg.ids[0] + ' to active bot delivery queue?')
   : execT('격리된 비핵심 메시지 ' + execNum(bCfg.count) + '건을 전체 복구할까요?', 'Restore all ' + execNum(bCfg.count) + ' quarantined messages to active bot delivery queue?');
  body.append(
   execEl('p', 'exec-confirm-modal-msg', msg),
   execEl('p', 'exec-confirm-modal-note', execT('delivered=0 상태로 활성 전달 큐에 복귀하며, 봇 재연결 또는 다음 폴링 시 실제 전달됩니다.', 'Returns messages with delivered=0 to the active queue so the bot receives them on next poll.')),
  );
  if (st.error) body.append(execEl('div', 'exec-dw-status is-error', st.error));
  const cancelBtn = execBtn('exec-mini-btn', execT('취소', 'Cancel'), () => closeExecConfirmModal(true), { 'data-exec-confirm-cancel': '1' });
  cancelBtn.disabled = st.busy;
  const okBtn = execBtn('exec-cta-btn', st.busy ? execT('복구 중…', 'Restoring…') : execT('복구 실행', 'Confirm Restore'), () => { void executeExecQuarantineRestore(); }, { id: 'execQuarantineRestoreConfirmSubmit' });
  okBtn.disabled = st.busy;
  foot.append(cancelBtn, okBtn);
 } else if (bCfg && bCfg.kind === 'quarantine_dismiss') {
  const st = execDrawersState.bot;
  inner.id = 'execQuarantineDismissConfirmBox';
  titleEl.textContent = execT('격리 메시지 명시 취소 확인', 'Confirm Quarantine Dismiss');
  const msg = bCfg.mode === 'ids' && Array.isArray(bCfg.ids) && bCfg.ids.length === 1
   ? execT('격리된 메시지 #' + bCfg.ids[0] + '을(를) 전달 취소(dismissed)할까요?', 'Cancel quarantined message #' + bCfg.ids[0] + ' (mark dismissed)?')
   : execT('격리된 메시지 ' + execNum(bCfg.count) + '건을 전체 전달 취소(dismissed)할까요?', 'Cancel all ' + execNum(bCfg.count) + ' quarantined messages (mark dismissed)?');
  body.append(
   execEl('p', 'exec-confirm-modal-msg', msg),
   execEl('p', 'exec-confirm-modal-note', execT('봇 ACK 이벤트는 발생하지 않으며 대화 기록 원문은 보존됩니다.', 'Does not emit bot ACK events; original chat history stays preserved.')),
  );
  if (st.error) body.append(execEl('div', 'exec-dw-status is-error', st.error));
  const cancelBtn = execBtn('exec-mini-btn', execT('취소', 'Cancel'), () => closeExecConfirmModal(true), { 'data-exec-confirm-cancel': '1' });
  cancelBtn.disabled = st.busy;
  const okBtn = execBtn('exec-cta-btn', st.busy ? execT('취소 중…', 'Dismissing…') : execT('전달 취소 실행', 'Confirm Dismiss'), () => { void executeExecQuarantineDismiss(); }, { id: 'execQuarantineDismissConfirmSubmit' });
  okBtn.disabled = st.busy;
  foot.append(cancelBtn, okBtn);
 } else if (bCfg) {
  const st = execDrawersState.bot;
  inner.id = 'execBotRetryConfirmBox';
  titleEl.textContent = execT('봇 전달 재시도 확인', 'Confirm Bot Delivery Retry');
  body.append(
   execEl('p', 'exec-confirm-modal-msg', execT('"' + bCfg.botLabel + '" 봇 전달 재시도를 실행할까요? (대기 ' + bCfg.count + '건)', 'Retry delivery for "' + bCfg.botLabel + '" (' + bCfg.count + ' pending)?')),
   execEl('p', 'exec-confirm-modal-note', execStr(bCfg.policyNote).replace(/\u2014/g, '-') + ' · ' + execT('미전달 메시지를 삭제하거나 강제 완료(delivered=1) 처리하지 않습니다.', 'Never deletes messages or force-marks delivered=1.')),
  );
  if (st.error) body.append(execEl('div', 'exec-dw-status is-error', st.error));
  const cancelBtn = execBtn('exec-mini-btn', execT('취소', 'Cancel'), () => closeExecConfirmModal(true), { 'data-exec-confirm-cancel': '1' });
  cancelBtn.disabled = st.busy;
  const okBtn = execBtn('exec-cta-btn', st.busy ? execT('실행 중…', 'Retrying…') : execT('재전송 확인', 'Confirm Retry'), () => { void executeExecBotRetry(); }, { id: 'execBotRetryConfirmSubmit' });
  okBtn.disabled = st.busy;
  foot.append(cancelBtn, okBtn);
 }

 inner.append(head, body, foot);
 dlg.replaceChildren(inner);
}

function execDwEmptyBox(msg, ctaNodes) {
 const box = execEl('div', 'exec-dw-empty');
 box.append(execEl('p', 'exec-empty-msg', msg));
 if (Array.isArray(ctaNodes) && ctaNodes.length) {
  const row = execEl('div', 'exec-dw-row-acts');
  row.append(...ctaNodes.filter(Boolean));
  box.append(row);
 }
 return box;
}

// --- Shared Table & Controls Helpers ---
function execDwCell(label, content, cls) {
 const td = execEl('td', cls || '');
 td.setAttribute('data-label', label);
 if (typeof content === 'string' || typeof content === 'number') td.textContent = String(content);
 else if (Array.isArray(content)) td.append(...content.filter(Boolean));
 else if (content) td.append(content);
 return td;
}

function execDwMakeTopBar(opts) {
 const bar = execEl('header', 'exec-dw-topbar');
 const left = execEl('div', 'exec-dw-topbar-left');
 const backBtn = execBtn('exec-dw-back-btn', execT('← 경영 홈', '← Home'), () => {
  closeExecDetailWorkspace({ restoreHome: true, syncHistory: 'replace', restoreFocus: true });
 }, { id: 'execDetailBackBtn', 'data-exec-detail-back': '1', 'aria-label': execT('경영 홈으로 돌아가기', 'Return to executive home') });
 left.append(backBtn);

 const snap = execDetailState.homeSnapshot;
 const data = execActiveOverviewData();
 const ctxWin = (snap && snap.windowLabel) || execWindowLabel(data.window || execV4State.window);
 const ctxRange = (snap && snap.rangeLabel) || execStr(data.range_label_kst).replace(/\u2014/g, '-');
 if (ctxWin || ctxRange) {
  const ctxText = [ctxWin, ctxRange].filter(Boolean).join(' · ');
  const pill = execEl('span', 'exec-dw-context-pill', ctxText);
  pill.id = 'execDetailContextPill';
  left.append(execEl('span', 'exec-dw-crumb-sep', '/'), pill);
 }

 const titleGroup = execEl('div', 'exec-dw-title-group');
 const h1 = execEl('h1', 'exec-dw-title', opts.title);
 h1.id = 'execDetailTitle';
 titleGroup.append(h1);
 if (opts.badgeText) titleGroup.append(execEl('span', 'exec-tag ' + (opts.badgeCls || ''), opts.badgeText));
 left.append(execEl('span', 'exec-dw-crumb-sep', '/'), titleGroup);

 const right = execEl('div', 'exec-dw-topbar-right');
 if (Array.isArray(opts.rightNodes)) {
  for (const n of opts.rightNodes) if (n) right.append(n);
 }
 bar.append(left, right);
 return bar;
}

function execDwMakePaginationBar(opts) {
 const bar = execEl('nav', 'exec-dw-pagination');
 bar.setAttribute('aria-label', execT('페이지 이동', 'Pagination'));
 const total = execNum(opts.total);
 const offset = execNum(opts.offset);
 const count = execNum(opts.count);
 const limit = Math.max(1, execNum(opts.limit || 50));
 const start = total === 0 || count === 0 ? 0 : offset + 1;
 const end = total === 0 || count === 0 ? 0 : Math.min(total, offset + count);
 const curPage = Math.floor(offset / limit) + 1;
 const totalPages = Math.max(1, Math.ceil(total / limit));

 const info = execEl('span', 'exec-dw-page-info', total > 0
  ? execT(start + '-' + end + ' / 전체 ' + total + '건 (' + curPage + ' / ' + totalPages + ' 페이지)', start + '-' + end + ' of ' + total + ' (Page ' + curPage + '/' + totalPages + ')')
  : execT('0 / 전체 0건', '0 of 0'));
 info.dataset.execPageInfo = '1';

 const acts = execEl('div', 'exec-dw-page-acts');
 const prevBtn = execBtn('exec-mini-btn', execT('← 이전', '← Prev'), () => opts.onPage(Math.max(0, offset - limit)), { 'data-exec-page-prev': '1' });
 prevBtn.disabled = Boolean(opts.busy) || offset <= 0;
 const nextBtn = execBtn('exec-mini-btn', execT('다음 →', 'Next →'), () => opts.onPage(offset + limit), { 'data-exec-page-next': '1' });
 nextBtn.disabled = Boolean(opts.busy) || !opts.hasMore;
 acts.append(prevBtn, nextBtn);
 bar.append(info, acts);
 return bar;
}

// --- Shared Searchable/Filterable/Sortable SSOT Task Table ---
function execDwFilterAndSortTasks(items, q, sortKey) {
 const cleanQ = execStr(q).trim().toLowerCase();
 let list = Array.isArray(items) ? items.slice() : [];
 if (cleanQ) {
  list = list.filter(tk => {
   const assignees = Array.isArray(tk.assignee_labels) ? tk.assignee_labels.join(' ') : (Array.isArray(tk.assignees) ? tk.assignees.join(' ') : '');
   const hay = ['#' + tk.id, String(tk.id), execStr(tk.title), execStr(tk.status), assignees, execStr(tk.room_id)].join(' ').toLowerCase();
   return hay.includes(cleanQ);
  });
 }
 if (sortKey === 'due') {
  list.sort((a, b) => (Date.parse(a.due_at || '') || 9e15) - (Date.parse(b.due_at || '') || 9e15) || Number(a.id) - Number(b.id));
 } else if (sortKey === 'status') {
  const rank = { review: 0, in_progress: 1, queued: 2, done: 3 };
  list.sort((a, b) => ((rank[a.status] ?? 9) - (rank[b.status] ?? 9)) || Number(a.id) - Number(b.id));
 } else if (sortKey === 'id_desc') {
  list.sort((a, b) => Number(b.id) - Number(a.id));
 }
 return list;
}

function execDwRenderTasksSection(opts) {
 const dd = execDrawersState.drilldown;
 const st = dd.tasks;
 const sec = execEl('section', 'exec-dw-card' + (opts.focused ? ' is-focused' : ''));
 if (opts.sectionKey) sec.dataset.execSection = opts.sectionKey;
 sec.dataset.execTasksScope = execStr(opts.scope || '');
 sec.dataset.execTasksLoaded = st.loading ? 'false' : 'true';
 sec.setAttribute('aria-busy', st.loading || st.loadingMore ? 'true' : 'false');

 const displayTotal = st.loading && !st.items.length ? execNum(opts.expectedCount != null ? opts.expectedCount : st.total) : execNum(st.total);
 const head = execEl('div', 'exec-dw-card-head');
 const title = execEl('h2', 'exec-dw-card-title', opts.titlePrefix);
 title.append(execEl('span', 'exec-tag', execT('총 ' + displayTotal + '건', String(displayTotal))));
 head.append(title);
 if (opts.boardFilter) {
  head.append(execBtn('exec-mini-btn', execT('현황판에서 보기 →', 'Open on Board →'), () => execJumpToBoardFromDetail(opts.boardFilter), { 'data-exec-open-board': '1' }));
 }
 sec.append(head);

 // Controls: search + filter chips + sort
 const controls = execEl('div', 'exec-dw-controls');
 const cLeft = execEl('div', 'exec-dw-controls-left');
 const sWrap = execEl('div', 'exec-dw-search-wrap');
 const sInp = document.createElement('input');
 sInp.type = 'search';
 sInp.id = 'execDetailTaskSearchInput';
 sInp.className = 'exec-dw-search';
 sInp.value = execStr(dd.searchQuery);
 sInp.placeholder = execT('업무 제목, #ID, 담당 봇 검색…', 'Search task title, #ID, assignee…');
 sInp.setAttribute('aria-label', execT('업무 목록 검색', 'Search tasks'));
 sInp.addEventListener('input', () => {
  dd.searchQuery = sInp.value;
  execDwSyncHistory('replace');
  renderExecDetailWorkspace();
 });
 sWrap.append(sInp);
 cLeft.append(sWrap);

 if (Array.isArray(opts.chips) && opts.chips.length) {
  const chipRow = execEl('div', 'exec-dw-chip-row');
  for (const ch of opts.chips) {
   const attrs = { 'aria-pressed': String(ch.active) };
   if (ch.attrName) attrs[ch.attrName] = ch.id;
   chipRow.append(execBtn('exec-dw-chip', ch.label, () => ch.onSelect(ch.id), attrs));
  }
  cLeft.append(chipRow);
 }

 const cRight = execEl('div', 'exec-dw-controls-right');
 const sortSeg = execEl('div', 'exec-seg');
 sortSeg.setAttribute('role', 'group');
 sortSeg.setAttribute('aria-label', execT('업무 정렬', 'Sort tasks'));
 for (const [sk, lbl] of [
  ['default', execT('기본 순', 'Default')],
  ['due', execT('마감일 순', 'Due')],
  ['status', execT('상태 순', 'Status')],
  ['id_desc', execT('최신 ID', 'Newest ID')],
 ]) {
  sortSeg.append(execBtn('exec-seg-btn', lbl, () => {
   dd.sortKey = sk;
   execDwSyncHistory('replace');
   renderExecDetailWorkspace();
  }, { 'data-exec-task-sort': sk, 'aria-pressed': String((dd.sortKey || 'default') === sk) }));
 }
 cRight.append(sortSeg);
 controls.append(cLeft, cRight);
 sec.append(controls);

 if (st.error) {
  const errBox = execEl('div', 'exec-dw-status is-error');
  errBox.setAttribute('role', 'alert');
  errBox.append(document.createTextNode(st.error + ' '), execBtn('exec-mini-btn', execT('다시 시도', 'Retry'), () => {
   if (dd.cache) dd.cache.clear();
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

 const visibleItems = execDwFilterAndSortTasks(st.items, dd.searchQuery, dd.sortKey);
 if (!visibleItems.length) {
  const expectedCnt = opts.expectedCount != null ? execNum(opts.expectedCount) : 0;
  if (!dd.searchQuery && expectedCnt > 0 && st.total === 0) {
   const driftNotice = execEl('div', 'exec-dw-status is-warn', execT(
    '이미 해소된 항목입니다 (스냅샷 기준 ' + expectedCnt + '건 → 현재 0건). 홈 현황을 자동으로 다시 집계합니다.',
    'Already resolved (snapshot ' + expectedCnt + ' -> live 0). Refreshing overview automatically.',
   ));
   driftNotice.dataset.execLiveDeltaNotice = '1';
   driftNotice.setAttribute('role', 'status');
   sec.append(driftNotice);
   const driftKey = 'task-drift:' + execStr(st.key) + ':' + expectedCnt;
   if (execDetailState.lastDriftRefreshKey !== driftKey) {
    execDetailState.lastDriftRefreshKey = driftKey;
    if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4({ force: true });
   }
  }
  const emp = execEl('div', 'exec-dw-empty');
  emp.append(execEl('p', 'exec-empty-msg', dd.searchQuery ? execT('검색어와 일치하는 업무가 없습니다.', 'No tasks match your search.') : opts.emptyText));
  if (opts.emptyCtaNodes && opts.emptyCtaNodes.length && !dd.searchQuery) {
   const actRow = execEl('div', 'exec-dw-row-acts');
   actRow.append(...opts.emptyCtaNodes);
   emp.append(actRow);
  }
  sec.append(emp);
  return sec;
 }

 const statusLabels = { queued: execT('대기', 'Queued'), in_progress: execT('진행 중', 'In progress'), review: execT('검토 대기', 'Review'), done: execT('완료', 'Done') };
 const wrap = execEl('div', 'exec-dw-table-wrap');
 const table = execEl('table', 'exec-dw-table');
 const thead = document.createElement('thead');
 const hr = document.createElement('tr');
 for (const [col, cls] of [
  ['#ID', 'exec-dw-col-id'],
  [execT('상태', 'Status'), ''],
  [execT('업무 제목', 'Task Title'), 'exec-dw-col-body'],
  [execT('담당 봇', 'Assignee'), 'exec-dw-col-route'],
  [execT('마감 / 완료', 'Due / Done'), 'exec-dw-col-age'],
  [execT('조치', 'Actions'), 'exec-dw-col-acts'],
 ]) {
  const th = execEl('th', cls, col);
  th.scope = 'col';
  hr.append(th);
 }
 thead.append(hr);
 const tbody = document.createElement('tbody');
 for (const tk of visibleItems) {
  const tr = document.createElement('tr');
  tr.dataset.execTaskId = String(tk.id);
  const isTargetTask = (dd.focusTaskId != null && Number(dd.focusTaskId) === Number(tk.id))
   || (visibleItems.length === 1 && opts.focused);
  if (isTargetTask) {
   tr.classList.add('is-focused-target');
   tr.dataset.execFocusedTarget = '1';
  }

  const stWrap = execEl('div', 'exec-dw-body-tags');
  if (tk.status) {
   const tone = tk.status === 'review' ? 'is-amber' : tk.status === 'done' ? 'is-teal' : '';
   stWrap.append(execEl('span', 'exec-tag ' + tone, statusLabels[tk.status] || execStr(tk.status)));
  }
  if (tk.is_overdue) stWrap.append(execEl('span', 'exec-tag is-red', execT('기한 초과', 'Overdue')));

  const labels = Array.isArray(tk.assignee_labels) && tk.assignee_labels.length ? tk.assignee_labels : (Array.isArray(tk.assignees) ? tk.assignees.map(execPeerLabelById) : []);
  const dateParts = [];
  if (tk.due_at) dateParts.push(execT('마감 ', 'Due ') + execShortDateKst(tk.due_at));
  if (tk.status === 'done' && tk.completed_at) dateParts.push(execT('완료 ', 'Done ') + execShortDateKst(tk.completed_at));

  const acts = execEl('div', 'exec-dw-row-acts');
  acts.append(execBtn('exec-mini-btn', execT('업무 상세', 'Task Detail'), ev => execOpenTaskSafe(tk.id, ev.currentTarget)));
  if (tk.room_id) acts.append(execBtn('exec-mini-btn', execT('대화방', 'Room'), () => execOpenRoomSafe(tk.room_id), { 'data-open-room-id': execStr(tk.room_id) }));

  tr.append(
   execDwCell('#ID', '#' + tk.id, 'exec-dw-col-id'),
   execDwCell(execT('상태', 'Status'), stWrap),
   execDwCell(execT('업무 제목', 'Title'), execEl('p', 'exec-dw-body-text', execStr(tk.title || execT('업무 #' + tk.id, 'Task #' + tk.id))), 'exec-dw-col-body'),
   execDwCell(execT('담당 봇', 'Assignee'), labels.length ? labels.join(', ') : execT('담당 미지정', 'Unassigned'), 'exec-dw-col-route'),
   execDwCell(execT('마감 / 완료', 'Schedule'), dateParts.join(' · ') || '-', 'exec-dw-col-age'),
   execDwCell(execT('조치', 'Actions'), acts, 'exec-dw-col-acts'),
  );
  tbody.append(tr);
 }
 table.append(thead, tbody);
 wrap.append(table);
 sec.append(wrap);

 const foot = execEl('div', 'exec-dw-pagination');
 foot.append(execEl('span', 'exec-dw-page-info', execT('표시 ' + visibleItems.length + '건 (로드됨 ' + st.items.length + ' / 서버 전체 ' + st.total + '건)', 'Showing ' + visibleItems.length + ' (loaded ' + st.items.length + ' / ' + st.total + ')')));
 if (st.hasMore) {
  const rem = Math.max(0, st.total - st.items.length);
  const moreBtn = execBtn(
   'exec-cta-btn',
   st.loadingMore ? execT('불러오는 중…', 'Loading…') : execT('더 보기 (남은 ' + rem + '건)', 'Load more (' + rem + ' remaining)'),
   () => execTriggerDrilldownTasksFetch(true),
   { 'data-exec-load-more': '1' },
  );
  moreBtn.disabled = st.loadingMore;
  foot.append(moreBtn);
 }
 sec.append(foot);
 return sec;
}

// --- 2. Full-Width Org Detail Renderer (`#detail/org/:id`) ---
function execDwRenderOrgDetail(host) {
 const dd = execDrawersState.drilldown;
 const data = execActiveOverviewData();
 const org = execResolveDrilldownContext('org_detail', dd.payload, data).org || {};
 const stInfo = execOrgStatusTag(org);
 const blkBots = Array.isArray(org.blocked_bot_ids) ? org.blocked_bot_ids : [];
 const botIds = Array.isArray(org.bot_ids) ? org.bot_ids : [];

 const boardFilter = dd.taskFilter && ['in_progress', 'review', 'queued'].includes(dd.taskFilter) ? { status: dd.taskFilter } : {};
 const topBar = execDwMakeTopBar({
  title: execStr(org.name || execT('조직 상세', 'Org Detail')),
  badgeText: stInfo.text,
  badgeCls: stInfo.cls,
  rightNodes: [
   execBtn('exec-mini-btn', execT('현황판에서 보기 →', 'Open Board →'), () => execJumpToBoardFromDetail(boardFilter), { 'data-exec-open-board': '1' }),
   execBtn('exec-cta-btn', execT('조직 설정 편집', 'Edit Org'), () => execOpenCompanyUnitEditor(org.id)),
  ],
 });

 const shell = execEl('div', 'exec-dw-shell');

 // Header Summary & Status Cause Card
 const hdrCard = execEl('section', 'exec-dw-card' + (dd.focusSection === 'status' ? ' is-focused' : ''));
 hdrCard.dataset.execSection = 'status';
 const hdrTop = execEl('div', 'exec-dw-card-head');
 const hdrTitle = execEl('h2', 'exec-dw-card-title', execT('조직 요약 · 상태 원인', 'Org Summary & Status'));
 hdrTitle.append(execEl('span', 'exec-tag ' + stInfo.cls, stInfo.text));
 const hdrActs = execEl('div', 'exec-dw-row-acts');
 if (blkBots.length) {
  hdrActs.append(execBtn('exec-cta-btn', execT('봇 전달 큐 점검', 'Inspect Bot Queue'), ev => openExecBotDeliveryDrawer(blkBots.length === 1 ? { botId: blkBots[0] } : { status: 'actionable_pending' }, ev.currentTarget)));
 }
 if (org.room_id) hdrActs.append(execBtn('exec-mini-btn', execT('조직 대화방 열기', 'Open Org Room'), () => execOpenRoomSafe(org.room_id)));
 hdrTop.append(hdrTitle, hdrActs);

 const reasonText = org.status_badge === 'blocked'
  ? execT('막힘/어댑터 저하 봇: ' + (blkBots.length ? blkBots.map(execPeerLabelById).join(', ') : execNum(org.blocked) + '개') + ' · 지연 ' + execNum(org.overdue) + '건', 'Blocked/degraded bots: ' + (blkBots.length ? blkBots.map(execPeerLabelById).join(', ') : String(execNum(org.blocked))))
  : org.status_badge === 'delayed' ? execT('마감 기한을 초과한 업무가 ' + execNum(org.overdue) + '건 있습니다.', execNum(org.overdue) + ' overdue tasks in this org.')
  : org.status_badge === 'waiting' ? execT('대표님 완료 검토 대기 업무가 ' + execNum(org.review) + '건 있습니다.', execNum(org.review) + ' tasks awaiting review.')
  : org.status_badge === 'unassigned' ? execT('조직에 배정되지 않은 봇/업무입니다. 조직 설정에서 배정할 수 있습니다.', 'Bots/tasks not yet assigned to an org unit.')
  : execT('현재 막힘·지연·검토 대기 없이 정상 실행 중입니다.', 'Running normally with no blockers or overdue tasks.');

 const kpiGrid = execEl('div', 'exec-dw-kpi-grid');
 const mkKpi = (lbl, val, sub, cls) => {
  const b = execEl('div', 'exec-dw-kpi ' + (cls || ''));
  b.append(execEl('span', 'exec-dw-kpi-lbl', lbl), execEl('strong', 'exec-dw-kpi-val ' + (cls || ''), String(val)), execEl('span', 'exec-dw-kpi-sub', sub));
  return b;
 };
 kpiGrid.append(
  mkKpi(execT('소속 봇', 'Assigned Bots'), execNum(org.bot_count), execStr(org.lead_summary || execT('배정된 봇', 'Assigned')), ''),
  mkKpi(execT('완료 / 계획', 'Done / Plan'), execNum(org.window_done) + ' / ' + execNum(org.window_planned), execWindowLabel(data.window || execV4State.window), 'is-teal'),
  mkKpi(execT('진행 / 검토', 'Active / Review'), execNum(org.in_progress) + ' / ' + execNum(org.review), execT('활성 작업', 'Active work'), execNum(org.review) > 0 ? 'is-warn' : ''),
  mkKpi(execT('지연 / 막힘', 'Overdue / Blocked'), execNum(org.overdue) + ' / ' + execNum(org.blocked), execT('즉시 점검 대상', 'Attention items'), (execNum(org.overdue) + execNum(org.blocked)) > 0 ? 'is-danger' : ''),
 );
 hdrCard.append(hdrTop, execEl('p', 'exec-dw-card-sub', reasonText), kpiGrid);
 shell.append(hdrCard);

 // Full-Width SSOT Task Table
 const curFilter = dd.taskFilter || 'all';
 const orgChips = [
  ['all', execT('표시 합계 (' + execNum(org.display_total != null ? org.display_total : org.window_planned) + ')', 'Display Sum (' + execNum(org.display_total != null ? org.display_total : org.window_planned) + ')'), execNum(org.display_total != null ? org.display_total : org.window_planned)],
  ['in_progress', execT('진행 (' + execNum(org.in_progress) + ')', 'Active (' + execNum(org.in_progress) + ')'), execNum(org.in_progress)],
  ['review', execT('검토 (' + execNum(org.review) + ')', 'Review (' + execNum(org.review) + ')'), execNum(org.review)],
  ['queued', execT('대기 (' + execNum(org.queued) + ')', 'Queued (' + execNum(org.queued) + ')'), execNum(org.queued)],
  ['overdue', execT('지연 (' + execNum(org.overdue) + ')', 'Overdue (' + execNum(org.overdue) + ')'), execNum(org.overdue)],
  ['done_window', execT('기간 완료 (' + execNum(org.window_done) + ')', 'Done (' + execNum(org.window_done) + ')'), execNum(org.window_done)],
 ];
 shell.append(execDwRenderTasksSection({
  scope: 'org',
  sectionKey: 'tasks',
  focused: dd.focusSection === 'tasks',
  titlePrefix: execT('소속 업무 목록 (SSOT)', 'Organization Tasks (SSOT)'),
  expectedCount: (orgChips.find(c => c[0] === curFilter) || orgChips[0])[2],
  emptyText: execT('선택한 기간과 조건에 해당하는 조직 업무가 없습니다.', 'No tasks match this org and window filter.'),
  boardFilter,
  chips: orgChips.map(([id, label]) => ({
   id, label, attrName: 'data-exec-task-filter', active: curFilter === id,
   onSelect: next => { dd.taskFilter = next; execDwSyncHistory('replace'); execTriggerDrilldownTasksFetch(false); },
  })),
 }));

 // Full-Width 소속 봇 목록 Table
 const botSec = execEl('section', 'exec-dw-card' + (dd.focusSection === 'bots' ? ' is-focused' : ''));
 botSec.dataset.execSection = 'bots';
 botSec.append(execEl('h2', 'exec-dw-card-title', execT('소속 봇 목록 (' + botIds.length + ')', 'Assigned Bots (' + botIds.length + ')')));
 const actByBot = (data.activity_time && Array.isArray(data.activity_time.by_bot)) ? data.activity_time.by_bot : [];
 const hasHistory = Boolean(data.activity_time && data.activity_time.has_history);
 if (!botIds.length) {
  botSec.append(execEl('p', 'exec-empty-msg', execT('이 조직에 배정된 봇이 없습니다.', 'No bots assigned to this org.')));
 } else {
  const wrap = execEl('div', 'exec-dw-table-wrap');
  const table = execEl('table', 'exec-dw-table');
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  for (const col of [execT('봇 이름 / ID', 'Bot'), execT('가동률', 'Utilization'), execT('활동 분해 (작업/대기/유휴/오프라인)', 'Hours Breakdown'), execT('조치', 'Actions')]) {
   const th = execEl('th', '', col);
   th.scope = 'col';
   hr.append(th);
  }
  thead.append(hr);
  const tbody = document.createElement('tbody');
  for (const bid of botIds) {
   const ab = actByBot.find(x => x && x.peer_id === bid);
   const measured = Boolean(hasHistory && ab && ab.measured && ab.utilization_pct != null);
   const tr = document.createElement('tr');
   tr.dataset.execBotId = execStr(bid);
   if ((dd.focusBotId && dd.focusBotId === bid) || (botIds.length === 1 && dd.focusSection === 'bots')) {
    tr.classList.add('is-focused-target');
    tr.dataset.execFocusedTarget = '1';
   }
   const nameWrap = execEl('div', '');
   nameWrap.append(execEl('strong', '', execPeerLabelById(bid)), execEl('div', 'exec-dw-route-meta', bid));
   const utilTag = execEl('span', 'exec-tag ' + (measured ? 'is-teal' : ''), measured ? (Math.round(ab.utilization_pct) + '%') : execT('미측정', 'Unmeasured'));
   const hrs = ab ? execT(
    '작업 ' + execNum(ab.working_hours) + 'h · 대기 ' + execNum(ab.waiting_hours) + 'h · 유휴 ' + execNum(ab.idle_hours) + 'h · 오프라인 ' + execNum(ab.offline_hours) + 'h',
    'Work ' + execNum(ab.working_hours) + 'h · Wait ' + execNum(ab.waiting_hours) + 'h · Idle ' + execNum(ab.idle_hours) + 'h · Off ' + execNum(ab.offline_hours) + 'h',
   ) : execT('활동 이력 없음', 'No observed spans');
   const acts = execEl('div', 'exec-dw-row-acts');
   acts.append(
    execBtn('exec-mini-btn', execT('대화방', 'Chat'), () => execOpenRoomSafe('direct:' + bid), { 'data-open-room-id': 'direct:' + bid }),
    execBtn('exec-mini-btn', execT('봇 관리', 'Bot Manager'), () => execInspectBotSafe(bid), { 'data-inspect-bot-id': bid }),
   );
   tr.append(
    execDwCell(execT('봇', 'Bot'), nameWrap),
    execDwCell(execT('가동률', 'Util'), utilTag),
    execDwCell(execT('활동 분해', 'Hours'), hrs),
    execDwCell(execT('조치', 'Actions'), acts, 'exec-dw-col-acts'),
   );
   tbody.append(tr);
  }
  table.append(thead, tbody);
  wrap.append(table);
  botSec.append(wrap);
 }
 shell.append(botSec);

 // Activity Time Block
 const orgAct = (data.activity_time && Array.isArray(data.activity_time.by_org))
  ? data.activity_time.by_org.find(x => x && (org.id == null ? x.org_id == null : Number(x.org_id) === Number(org.id)))
  : null;
 if (orgAct) {
  const actSec = execEl('section', 'exec-dw-card');
  actSec.dataset.execSection = 'activity';
  actSec.append(
   execEl('h2', 'exec-dw-card-title', execT('활동 시간 분석', 'Activity Time Analysis')),
   execEl('p', 'exec-dw-card-sub', execT(
    '가동률 ' + (orgAct.measured && orgAct.utilization_pct != null ? Math.round(orgAct.utilization_pct) + '%' : '미측정') + ' · 관측률 ' + Math.round(execNum(orgAct.coverage_pct)) + '% · 작업 ' + execNum(orgAct.working_hours) + 'h · 대기 ' + execNum(orgAct.waiting_hours) + 'h · 유휴 ' + execNum(orgAct.idle_hours) + 'h · 오프라인 ' + execNum(orgAct.offline_hours) + 'h',
    'Util ' + (orgAct.measured && orgAct.utilization_pct != null ? Math.round(orgAct.utilization_pct) + '%' : 'Unmeasured') + ' · Cov ' + Math.round(execNum(orgAct.coverage_pct)) + '% · Work ' + execNum(orgAct.working_hours) + 'h · Wait ' + execNum(orgAct.waiting_hours) + 'h · Idle ' + execNum(orgAct.idle_hours) + 'h',
   )),
  );
  shell.append(actSec);
 }

 host.replaceChildren(topBar, shell);
}

// --- 3. Full-Width Business Detail Renderer (`#detail/business/:id`) ---
function execDwRenderBusinessDetail(host) {
 const dd = execDrawersState.drilldown;
 const data = execActiveOverviewData();
 const biz = execResolveDrilldownContext('business_detail', dd.payload, data).biz;
 const stInfo = biz ? execBizStatusTag(biz) : { text: execT('미확인', 'Unknown'), cls: '' };

 const topBar = execDwMakeTopBar({
  title: biz ? execStr(biz.name) : execT('사업 상세', 'Business Detail'),
  badgeText: stInfo.text,
  badgeCls: stInfo.cls,
  rightNodes: [
   execBtn('exec-mini-btn', execT('현황판에서 보기 →', 'Open Board →'), () => execJumpToBoardFromDetail({}), { 'data-exec-open-board': '1' }),
   execBtn('exec-cta-btn', execT('사업 목표 · 지표 편집', 'Edit Business'), () => execOpenCompanyUnitEditor(biz ? biz.id : null)),
  ],
 });

 const shell = execEl('div', 'exec-dw-shell');
 if (!biz) {
  shell.append(execDwEmptyBox(execT('선택한 사업 정보를 찾을 수 없습니다.', 'Business unit not found.')));
  host.replaceChildren(topBar, shell);
  return;
 }

 // Header + Status Reason Card
 const hdrCard = execEl('section', 'exec-dw-card' + (dd.focusSection === 'status' ? ' is-focused' : ''));
 hdrCard.dataset.execSection = 'status';
 hdrCard.append(
  execEl('h2', 'exec-dw-card-title', execT('사업 개요 · 상태 판정 근거', 'Business Overview & Status Reason')),
  execEl('p', 'exec-dw-card-sub', [execStr(biz.goal), execStr(biz.status_reason || biz.unmeasured_reason || execT('정상 추적 중', 'On track'))].filter(Boolean).join(' · ')),
 );
 shell.append(hdrCard);

 // Target & Review Schedule Card
 const schedCard = execEl('section', 'exec-dw-card' + (dd.focusSection === 'schedule' ? ' is-focused' : ''));
 schedCard.dataset.execSection = 'schedule';
 schedCard.append(execEl('h2', 'exec-dw-card-title', execT('기한 · 회차 평가 일정', 'Target & Review Schedule')));
 const kpiGrid = execEl('div', 'exec-dw-kpi-grid');
 const mkKpi = (lbl, val, sub, cls) => {
  const b = execEl('div', 'exec-dw-kpi ' + (cls || ''));
  b.append(execEl('span', 'exec-dw-kpi-lbl', lbl), execEl('strong', 'exec-dw-kpi-val ' + (cls || ''), String(val)), execEl('span', 'exec-dw-kpi-sub', sub));
  return b;
 };
 const cycleLabel = !biz.cycle_state || biz.cycle_state === 'none'
  ? execT('회차 미시작', 'No active cycle')
  : biz.cycle_state === 'active'
   ? execT('회차 진행 중', 'Active cycle')
   : biz.cycle_state === 'review_due'
    ? execT('회차 평가 예정', 'Review due')
    : execStr(biz.cycle_state);
 kpiGrid.append(
  mkKpi(execT('사업 상태', 'Status'), stInfo.text, cycleLabel, stInfo.cls),
  mkKpi(execT('목표 기한', 'Target By'), biz.target_by ? execStr(biz.target_by) : execT('미설정', 'Unset'), execT('목표 달성 기한', 'Target date'), ''),
  mkKpi(execT('차기 평가일', 'Review At'), biz.review_at ? execFormatTimeShort(biz.review_at) : execT('미예정', 'None'), execT('회차 평가 예정', 'Next review'), ''),
  mkKpi(execT('연결 업무', 'Linked Tasks'), execNum(biz.task_steps && biz.task_steps.linked_task_ids ? biz.task_steps.linked_task_ids.length : 0), execT('SSOT 연결 작업 단계', 'SSOT linked steps'), ''),
 );
 schedCard.append(kpiGrid);
 shell.append(schedCard);

 // Result Measures Table (preserving native window / unit / target / read_at)
 const measSec = execEl('section', 'exec-dw-card' + (dd.focusSection === 'measures' ? ' is-focused' : ''));
 measSec.dataset.execSection = 'measures';
 const measures = Array.isArray(biz.measures) ? biz.measures : [];
 measSec.append(execEl('h2', 'exec-dw-card-title', execT('성과 지표 · 측정 근거 (' + measures.length + ' · 자체 측정 기간 보존)', 'Performance Measures (' + measures.length + ' · Native Window Preserved)')));
 if (!measures.length) {
  measSec.append(execDwEmptyBox(
   execT('등록된 결과 지표가 없습니다. 사업 설정에서 지표와 목표값을 등록해 주세요.', 'No result measures configured yet.'),
   [execBtn('exec-cta-btn', execT('지표 등록하기', 'Configure Measures'), () => execOpenCompanyUnitEditor(biz.id))],
  ));
 } else {
  const wrap = execEl('div', 'exec-dw-table-wrap');
  const table = execEl('table', 'exec-dw-table');
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  for (const col of [execT('지표명', 'Measure'), execT('측정 기간', 'Window'), execT('현재값 / 목표값', 'Current / Target'), execT('출처 · 검증', 'Source'), execT('최근 측정 시각', 'Last Read'), execT('목표일', 'Target By')]) {
   const th = execEl('th', '', col);
   th.scope = 'col';
   hr.append(th);
  }
  thead.append(hr);
  const tbody = document.createElement('tbody');
  for (const m of measures) {
   const tr = document.createElement('tr');
   const curStr = execFormatNumber(m.current_value, m.unit_label);
   const tgtStr = m.target_value != null ? execFormatNumber(m.target_value, m.unit_label) : execT('목표 미설정', 'No target');
   const srcWrap = execEl('div', 'exec-dw-body-tags');
   if (m.source) srcWrap.append(execEl('span', '', execStr(m.source)));
   if (m.self_read) srcWrap.append(execEl('span', 'exec-tag is-amber', execT('자체 측정', 'Self-read')));
   tr.append(
    execDwCell(execT('지표명', 'Measure'), execEl('strong', '', execStr(m.name))),
    execDwCell(execT('측정 기간', 'Window'), execEl('span', 'exec-tag', execMeasureWindowLabel(m.window))),
    execDwCell(execT('현재 / 목표', 'Value'), curStr + ' / ' + tgtStr, 'exec-num'),
    execDwCell(execT('출처', 'Source'), srcWrap.childNodes.length ? srcWrap : '-'),
    execDwCell(execT('최근 측정', 'Read At'), m.read_at ? execFormatTimeShort(m.read_at) : execT('측정 기록 없음', 'None'), 'exec-dw-col-age'),
    execDwCell(execT('목표일', 'Target By'), m.target_by ? execStr(m.target_by) : '-', 'exec-dw-col-age'),
   );
   tbody.append(tr);
  }
  table.append(thead, tbody);
  wrap.append(table);
  measSec.append(wrap);
 }
 shell.append(measSec);

 // Linked Tasks Table
 const stepIds = (biz.task_steps && Array.isArray(biz.task_steps.linked_task_ids)) ? biz.task_steps.linked_task_ids : [];
 const curFilter = dd.taskFilter || 'all';
 shell.append(execDwRenderTasksSection({
  scope: 'business',
  sectionKey: 'steps',
  focused: dd.focusSection === 'steps',
  titlePrefix: execT('연결된 업무 (작업 단계)', 'Linked Tasks (Work Steps)'),
  expectedCount: stepIds.length,
  emptyText: execT('이 사업에 명시적으로 연결된 작업(business_unit_id 또는 회차 베팅)이 없습니다.', 'No tasks explicitly linked to this business yet.'),
  boardFilter: {},
  chips: [
   { id: 'all', label: execT('전체 (' + stepIds.length + ')', 'All (' + stepIds.length + ')'), attrName: 'data-exec-task-filter', active: curFilter === 'all', onSelect: next => { dd.taskFilter = next; execDwSyncHistory('replace'); execTriggerDrilldownTasksFetch(false); } },
   { id: 'open', label: execT('활성', 'Open'), attrName: 'data-exec-task-filter', active: curFilter === 'open', onSelect: next => { dd.taskFilter = next; execDwSyncHistory('replace'); execTriggerDrilldownTasksFetch(false); } },
   { id: 'done_all', label: execT('완료', 'Done'), attrName: 'data-exec-task-filter', active: curFilter === 'done_all', onSelect: next => { dd.taskFilter = next; execDwSyncHistory('replace'); execTriggerDrilldownTasksFetch(false); } },
  ],
  emptyCtaNodes: [
   execBtn('exec-cta-btn', execT('업무 현황판에서 연결', 'Link Tasks on Board'), () => execJumpToBoardFromDetail({})),
   execBtn('exec-mini-btn', execT('사업 설정 열기', 'Edit Business'), () => execOpenCompanyUnitEditor(biz.id)),
  ],
 }));

 host.replaceChildren(topBar, shell);
}

// --- 4. Full-Width Tasks / Matrix / Overview List Renderer ---
function execDwRenderTasksOrOverviewDetail(host) {
 const dd = execDrawersState.drilldown;
 const { kind, payload } = dd;
 const data = execActiveOverviewData();
 const shell = execEl('div', 'exec-dw-shell');
 let title = (payload && payload.title) || execT('상세 보기', 'Detail View');
 let badgeText = '';
 let badgeCls = '';
 const rightNodes = [];

 if (kind === 'matrix_cell') {
  const ctx = execResolveDrilldownContext('matrix_cell', payload, data);
  const cell = ctx.cell || {};
  const ids = Array.isArray(cell.task_ids) ? cell.task_ids : [];
  const orgName = execStr(payload.org_name || (ctx.row && ctx.row.org_name) || ('#' + ctx.orgId));
  const bizName = execStr(payload.business_name || ((data.businesses || []).find(b => b && Number(b.id) === Number(ctx.businessId)) || {}).name || ('#' + ctx.businessId));
  title = orgName + ' × ' + bizName;
  badgeText = execT('이중 연결 ' + ids.length + '건', ids.length + ' linked');
  badgeCls = cell.has_blocked ? 'is-red' : 'is-teal';
  rightNodes.push(execBtn('exec-mini-btn', execT('현황판에서 보기 →', 'Open Board →'), () => execJumpToBoardFromDetail({})));
  shell.append(execDwRenderTasksSection({
   scope: 'matrix_cell',
   titlePrefix: execT('조직 × 사업 이중 연결 활성 업무', 'Dual-Linked Active Tasks'),
   expectedCount: ids.length,
   emptyText: execT('이 조직과 사업에 양쪽 모두 연결된 활성 업무가 없습니다.', 'No active tasks are dual-linked to both this org and business yet.'),
   boardFilter: {},
  }));
 } else if (kind === 'matrix_unlinked') {
  const u = execResolveDrilldownContext('matrix_unlinked', payload, data).unlinked || {};
  title = execT('조직 × 사업 미연결 활성 업무', 'Unlinked Active Tasks');
  badgeText = execT('총 ' + execNum(u.total_unlinked_active) + '건', String(execNum(u.total_unlinked_active)));
  badgeCls = 'is-amber';
  rightNodes.push(execBtn('exec-mini-btn', execT('현황판에서 정리 →', 'Organize on Board →'), () => execJumpToBoardFromDetail({})));
  const curCat = dd.unlinkedCategory || 'all';
  const catChips = [
   ['all', execT('전체 (' + execNum(u.total_unlinked_active) + ')', 'All (' + execNum(u.total_unlinked_active) + ')'), execNum(u.total_unlinked_active)],
   ['missing_business', execT('사업 미연결 (' + execNum(u.missing_business_count) + ')', 'Missing Biz (' + execNum(u.missing_business_count) + ')'), execNum(u.missing_business_count)],
   ['missing_org', execT('조직 미연결 (' + execNum(u.missing_org_count) + ')', 'Missing Org (' + execNum(u.missing_org_count) + ')'), execNum(u.missing_org_count)],
   ['missing_both', execT('둘 다 미연결 (' + execNum(u.missing_both_count) + ')', 'Missing Both (' + execNum(u.missing_both_count) + ')'), execNum(u.missing_both_count)],
  ];
  shell.append(execDwRenderTasksSection({
   scope: 'matrix_unlinked',
   titlePrefix: execT('미연결 활성 업무 목록', 'Unlinked Active Tasks'),
   expectedCount: (catChips.find(c => c[0] === curCat) || catChips[0])[2],
   emptyText: execT('해당 분류의 미연결 활성 업무가 없습니다.', 'No unlinked active tasks in this category.'),
   boardFilter: {},
   chips: catChips.map(([id, label]) => ({
    id, label, attrName: 'data-exec-unlinked-cat', active: curCat === id,
    onSelect: next => { dd.unlinkedCategory = next; execDwSyncHistory('replace'); execTriggerDrilldownTasksFetch(false); },
   })),
  }));
 } else if (kind === 'kpi_tasks') {
  const kt = execResolveDrilldownContext('kpi_tasks', payload, data).kpiTasks || {};
  const isUnconfirmed = (dd.taskFilter === 'done_window') && Boolean(dd.unconfirmedCompletedAt);
  const isConfirmed = !isUnconfirmed && (dd.taskFilter === 'done_window') && Boolean(dd.confirmedCompletedAt);
  const hasBucket = !isUnconfirmed && !isConfirmed && (dd.taskFilter === 'done_window') && Boolean(dd.bucketStart || dd.bucketEnd || dd.dateKst);
  const bucketLbl = dd.bucketLabel || dd.dateKst || execT('KST 버킷', 'KST bucket');
  title = isUnconfirmed
   ? execT('전사 완료 업무 (완료일 미확정)', 'Completed Tasks (Unconfirmed completed_at)')
   : isConfirmed
    ? execT('전사 완료 업무 (실측 완료일 기준)', 'Completed Tasks (Confirmed completed_at)')
    : hasBucket
     ? execT('전사 완료 업무 (' + bucketLbl + ' KST)', 'Completed Tasks (' + bucketLbl + ' KST)')
     : execT('전사 업무 목록 (SSOT)', 'Company Tasks (SSOT)');
  const curFilter = dd.taskFilter || 'open';
  const boardFilter = ['in_progress', 'review', 'queued'].includes(curFilter) ? { status: curFilter } : {};
  rightNodes.push(execBtn('exec-mini-btn', execT('현황판에서 보기 →', 'Open Board →'), () => execJumpToBoardFromDetail(boardFilter)));
  const kpiChips = [
   ['open', execT('전체 활성 (' + execNum(kt.open) + ')', 'All Open (' + execNum(kt.open) + ')'), execNum(kt.open)],
   ['in_progress', execT('진행 중 (' + execNum(kt.in_progress) + ')', 'In Progress (' + execNum(kt.in_progress) + ')'), execNum(kt.in_progress)],
   ['review', execT('검토 대기 (' + execNum(kt.review) + ')', 'Review (' + execNum(kt.review) + ')'), execNum(kt.review)],
   ['queued', execT('대기 (' + execNum(kt.queued) + ')', 'Queued (' + execNum(kt.queued) + ')'), execNum(kt.queued)],
   ['overdue', execT('기한 초과 (' + execNum(kt.overdue) + ')', 'Overdue (' + execNum(kt.overdue) + ')'), execNum(kt.overdue)],
   ['done_window', execT('기간 완료 (' + execNum(kt.done_in_window) + ')', 'Window Done (' + execNum(kt.done_in_window) + ')'), execNum(kt.done_in_window)],
  ];
  const chipModels = kpiChips.map(([id, label]) => ({
   id, label, attrName: 'data-exec-task-filter', active: curFilter === id,
   onSelect: next => {
    dd.taskFilter = next;
    dd.unconfirmedCompletedAt = false;
    dd.confirmedCompletedAt = false;
    if (next !== 'done_window') { dd.bucketStart = ''; dd.bucketEnd = ''; dd.dateKst = ''; dd.bucketLabel = ''; }
    execDwSyncHistory('replace');
    execTriggerDrilldownTasksFetch(false);
   },
  }));
  if (isUnconfirmed) {
   chipModels.push({
    id: 'clear_unconfirmed',
    label: execT('완료일 미확정 ×', 'Unconfirmed completed_at ×'),
    attrName: 'data-exec-clear-unconfirmed',
    active: true,
    onSelect: () => {
     dd.unconfirmedCompletedAt = false;
     execDwSyncHistory('replace');
     execTriggerDrilldownTasksFetch(false);
    },
   });
  } else if (isConfirmed) {
   chipModels.push({
    id: 'clear_confirmed',
    label: execT('실측 완료일만 ×', 'Confirmed completed_at only ×'),
    attrName: 'data-exec-clear-confirmed',
    active: true,
    onSelect: () => {
     dd.confirmedCompletedAt = false;
     execDwSyncHistory('replace');
     execTriggerDrilldownTasksFetch(false);
    },
   });
  } else if (hasBucket) {
   chipModels.push({
    id: 'clear_bucket',
    label: execT('KST 버킷: ' + bucketLbl + ' ×', 'KST bucket: ' + bucketLbl + ' ×'),
    attrName: 'data-exec-clear-bucket',
    active: true,
    onSelect: () => {
     dd.bucketStart = ''; dd.bucketEnd = ''; dd.dateKst = ''; dd.bucketLabel = '';
     execDwSyncHistory('replace');
     execTriggerDrilldownTasksFetch(false);
    },
   });
  }
  shell.append(execDwRenderTasksSection({
   scope: 'kpi_tasks',
   sectionKey: 'tasks',
   focused: dd.focusSection === 'tasks',
   titlePrefix: isUnconfirmed
    ? execT('완료일 미확정 업무 (completed_at 없음)', 'Unconfirmed Completion Date (completed_at NULL)')
    : isConfirmed
     ? execT('실측 완료일 기준 완료 업무 (completed_at 확정)', 'Confirmed Completed Tasks (completed_at present)')
     : hasBucket
      ? execT('버킷 완료 업무 (' + bucketLbl + ' KST · 실측 완료일)', 'Bucket Tasks (' + bucketLbl + ' KST · Confirmed)')
      : execT('업무 목록', 'Tasks'),
   expectedCount: isUnconfirmed
    ? execNum(kt.completion_series && kt.completion_series.unconfirmed_count)
    : isConfirmed
     ? execNum(kt.completion_series && kt.completion_series.verified_total)
     : hasBucket
      ? (dd.tasks ? dd.tasks.total : 0)
      : (kpiChips.find(c => c[0] === curFilter) || kpiChips[0])[2],
   emptyText: isUnconfirmed
    ? execT('완료일 미확정 업무가 없습니다.', 'No completed tasks missing completed_at.')
    : isConfirmed
     ? execT('실측 완료일 기준 완료된 업무가 없습니다.', 'No tasks with confirmed completed_at in this window.')
     : hasBucket
      ? execT('이 KST 버킷에 실측 완료일 기준 완료된 업무는 0건입니다.', '0 confirmed tasks completed in this KST bucket.')
      : execT('해당 조건의 업무가 없습니다.', 'No tasks match this filter.'),
   boardFilter,
   chips: chipModels,
  }));
 } else if (kind === 'kpi_orgs') {
  const orgs = Array.isArray(data.orgs) ? data.orgs : [];
  title = execT('전체 조직 현황', 'All Organizations');
  badgeText = execT(orgs.length + '개 조직', String(orgs.length));
  rightNodes.push(execBtn('exec-cta-btn', execT('조직 설정 편집', 'Edit Orgs'), () => execOpenCompanyUnitEditor(null)));
  const card = execEl('section', 'exec-dw-card');
  const wrap = execEl('div', 'exec-dw-table-wrap');
  const table = execEl('table', 'exec-dw-table');
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  for (const c of [execT('조직', 'Org'), execT('배정 봇', 'Bots'), execT('완료 / 계획', 'Done / Plan'), execT('진행 / 검토 / 지연', 'Act / Rev / Late'), execT('상태', 'Status'), execT('조치', 'Actions')]) {
   const th = execEl('th', '', c); th.scope = 'col'; hr.append(th);
  }
  thead.append(hr);
  const tbody = document.createElement('tbody');
  for (const org of orgs) {
   const st = execOrgStatusTag(org);
   const tr = document.createElement('tr');
   tr.append(
    execDwCell(execT('조직', 'Org'), execEl('strong', '', execStr(org.name))),
    execDwCell(execT('봇', 'Bots'), execNum(org.bot_count), 'exec-num'),
    execDwCell(execT('완료/계획', 'Done/Plan'), execNum(org.window_done) + ' / ' + execNum(org.window_planned), 'exec-num'),
    execDwCell(execT('진행/검토/지연', 'Status'), execNum(org.in_progress) + ' / ' + execNum(org.review) + ' / ' + execNum(org.overdue), 'exec-num'),
    execDwCell(execT('상태', 'State'), execEl('span', 'exec-tag ' + st.cls, st.text)),
    execDwCell(execT('조치', 'Actions'), execBtn('exec-mini-btn', execT('조직 상세 →', 'Detail →'), ev => openExecDrilldown('org_detail', { org }, ev.currentTarget)), 'exec-dw-col-acts'),
   );
   tbody.append(tr);
  }
  table.append(thead, tbody); wrap.append(table); card.append(wrap); shell.append(card);
 } else if (kind === 'kpi_businesses') {
  const businesses = Array.isArray(data.businesses) ? data.businesses : [];
  title = execStr(payload.title) || execT('사업 포트폴리오', 'Business Portfolio');
  badgeText = execT(businesses.length + '개 사업', String(businesses.length));
  rightNodes.push(execBtn('exec-cta-btn', execT('사업 목표 편집', 'Edit Businesses'), () => execOpenCompanyUnitEditor(null)));
  if (payload.focusUnlinked) {
   const unlBanner = execEl('section', 'exec-dw-card is-focused');
   unlBanner.dataset.execSection = 'unlinked-financials';
   unlBanner.append(
    execEl('h2', 'exec-dw-card-title', execT('매출 · 비용 지표 미연결 안내', 'Revenue & Cost Metrics Unlinked')),
    execEl('p', 'exec-dw-card-sub', execT('현재 전사 매출/비용 자동 소스가 연결되지 않아 미측정으로 표시됩니다. 아래 사업 목표 편집에서 결과 지표(measure)를 등록하면 실제 수치를 추적합니다.', 'No automated revenue/cost source is linked yet. Configure outcome measures in Business settings to track real values.')),
    execBtn('exec-cta-btn', execT('사업 · 지표 연결 설정 열기', 'Configure Measures'), () => execOpenCompanyUnitEditor(null)),
   );
   shell.append(unlBanner);
  }
  const card = execEl('section', 'exec-dw-card');
  const wrap = execEl('div', 'exec-dw-table-wrap');
  const table = execEl('table', 'exec-dw-table');
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  for (const c of [execT('사업', 'Business'), execT('지표 · 기간', 'Measure'), execT('현재 / 목표', 'Value'), execT('상태', 'Status'), execT('조치', 'Actions')]) {
   const th = execEl('th', '', c); th.scope = 'col'; hr.append(th);
  }
  thead.append(hr);
  const tbody = document.createElement('tbody');
  for (const biz of businesses) {
   const st = execBizStatusTag(biz);
   const valLine = biz.current_value != null ? (execFormatNumber(biz.current_value, biz.unit_label) + (biz.target_value != null ? ' / ' + execFormatNumber(biz.target_value, biz.unit_label) : '')) : execT('미측정', 'Unmeasured');
   const tr = document.createElement('tr');
   tr.append(
    execDwCell(execT('사업', 'Business'), execEl('strong', '', execStr(biz.name))),
    execDwCell(execT('지표', 'Measure'), [execStr(biz.measure_name || biz.goal), biz.measure_window ? execMeasureWindowLabel(biz.measure_window) : ''].filter(Boolean).join(' · ')),
    execDwCell(execT('현재/목표', 'Value'), valLine, 'exec-num'),
    execDwCell(execT('상태', 'Status'), execEl('span', 'exec-tag ' + st.cls, st.text)),
    execDwCell(execT('조치', 'Actions'), execBtn('exec-mini-btn', execT('사업 상세 →', 'Detail →'), ev => openExecDrilldown('business_detail', { business: biz }, ev.currentTarget)), 'exec-dw-col-acts'),
   );
   tbody.append(tr);
  }
  table.append(thead, tbody); wrap.append(table); card.append(wrap); shell.append(card);
 } else if (kind === 'kpi_decisions') {
  if (typeof openExecDecisionList === 'function') { openExecDecisionList({ lane: payload.lane || 'ceo', dedup: true, fromHistory: true }); return; }
 } else if (kind === 'kpi_bots' || kind === 'activity_org' || kind === 'activity_bot') {
  const act = data.activity_time || {};
  let botsList = Array.isArray(act.by_bot) ? act.by_bot : [];
  title = execStr(payload.title) || execT('봇 활동 시간 · 가동 현황', 'Bot Activity & Utilization');
  if (kind === 'activity_org') {
   const oa = payload.orgActivity || (Array.isArray(act.by_org) ? act.by_org.find(x => x && (payload.orgId == null ? x.org_id == null : Number(x.org_id) === Number(payload.orgId))) : null);
   if (oa) {
    title = execStr(oa.org_name) + ' ' + execT('활동 시간', 'Activity Time');
    botsList = botsList.filter(b => b && b.org_id === oa.org_id && b.org_name === oa.org_name);
   }
  } else if (kind === 'activity_bot') {
   const botEntry = payload.bot || botsList.find(b => b && b.peer_id === payload.peerId) || null;
   if (botEntry) {
    title = execStr(botEntry.label || botEntry.peer_id) + ' ' + execT('활동 시간', 'Activity Time');
    botsList = [botEntry];
   }
  } else if (dd.botFilter === 'working') {
   const workIds = new Set(Array.isArray(data.operations && data.operations.snapshot && data.operations.snapshot.working_bot_ids) ? data.operations.snapshot.working_bot_ids : []);
   title = execT('현재 실행 중인 봇', 'Currently Working Bots');
   botsList = botsList.filter(b => b && workIds.has(b.peer_id));
   rightNodes.push(execBtn('exec-mini-btn', execT('전체 봇 보기', 'Show All Bots'), () => {
    dd.botFilter = '';
    execDwSyncHistory('replace');
    renderExecDetailWorkspace();
   }, { 'data-clear-bot-filter': '1' }));
  }
  badgeText = execT(botsList.length + '봇', botsList.length + ' bots');
  if (typeof execV4cBuildActivityHeatmapCard === 'function') {
   const hmCard = execV4cBuildActivityHeatmapCard(act);
   if (hmCard) shell.append(hmCard);
  }
  const card = execEl('section', 'exec-dw-card');
  const wrap = execEl('div', 'exec-dw-table-wrap');
  const table = execEl('table', 'exec-dw-table');
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  for (const c of [execT('봇', 'Bot'), execT('가동률', 'Util'), execT('관측률', 'Coverage'), execT('시간 분해 (작업/대기/유휴/오프라인/미측정)', 'Hours Breakdown'), execT('조치', 'Actions')]) {
   const th = execEl('th', '', c); th.scope = 'col'; hr.append(th);
  }
  thead.append(hr);
  const tbody = document.createElement('tbody');
  for (const b of botsList) {
   const measured = Boolean(act.has_history && b.measured && b.utilization_pct != null);
   const acts = execEl('div', 'exec-dw-row-acts');
   acts.append(
    execBtn('exec-mini-btn', execT('대화방', 'Chat'), () => execOpenRoomSafe('direct:' + b.peer_id)),
    execBtn('exec-mini-btn', execT('봇 관리', 'Bot Manager'), () => execInspectBotSafe(b.peer_id)),
   );
   const tr = document.createElement('tr');
   tr.dataset.execBotId = execStr(b.peer_id);
   if (botsList.length === 1) {
    tr.classList.add('is-focused-target');
    tr.dataset.execFocusedTarget = '1';
   }
   tr.append(
    execDwCell(execT('봇', 'Bot'), execEl('strong', '', execStr(b.label || b.peer_id))),
    execDwCell(execT('가동률', 'Util'), execEl('span', 'exec-tag ' + (measured ? 'is-teal' : ''), measured ? (Math.round(b.utilization_pct) + '%') : execT('미측정', 'Unmeasured'))),
    execDwCell(execT('관측률', 'Cov'), Math.round(execNum(b.coverage_pct)) + '%', 'exec-num'),
    execDwCell(execT('시간 분해', 'Hours'), execT('작업 ' + execNum(b.working_hours) + 'h · 대기 ' + execNum(b.waiting_hours) + 'h · 유휴 ' + execNum(b.idle_hours) + 'h · 오프라인 ' + execNum(b.offline_hours) + 'h · 미측정 ' + execNum(b.unknown_hours) + 'h', 'Work ' + execNum(b.working_hours) + 'h · Wait ' + execNum(b.waiting_hours) + 'h · Idle ' + execNum(b.idle_hours) + 'h · Off ' + execNum(b.offline_hours) + 'h')),
    execDwCell(execT('조치', 'Actions'), acts, 'exec-dw-col-acts'),
   );
   tbody.append(tr);
  }
  table.append(thead, tbody); wrap.append(table); card.append(wrap); shell.append(card);
 } else if (kind === 'decision_detail') {
  const dec = (payload && payload.decision) || {};
  if (dec.id && typeof openExecDecisionDetail === 'function') { openExecDecisionDetail(dec.id, null, { fromHistory: true }); return; }
  title = execStr(dec.title || execT('결정 상세', 'Decision Detail'));
  badgeText = execStr(dec.category_label || '');
  const card = execEl('section', 'exec-dw-card');
  card.append(execEl('p', 'exec-dw-card-sub', execStr(dec.detail || execT('세부 내용이 없습니다.', 'No additional details.'))));
  shell.append(card);
 } else {
  const ops = data.operations || {};
  const snap = ops.snapshot || {};
  const l24 = ops.last_24h || {};
  title = execStr(payload.title) || (kind === 'ops_failures' ? execT('24시간 지연 · 실패 · 장애', '24h Delays, Failures & Incidents') : execT('운영 상태 · 장애 및 큐 점검', 'Operations & Incident Detail'));
  const card = execEl('section', 'exec-dw-card');
  const kpiGrid = execEl('div', 'exec-dw-kpi-grid');
  const mkKpi = (lbl, val, cls) => {
   const b = execEl('div', 'exec-dw-kpi ' + (cls || ''));
   b.append(execEl('span', 'exec-dw-kpi-lbl', lbl), execEl('strong', 'exec-dw-kpi-val ' + (cls || ''), String(val)));
   return b;
  };
  const botActPending = execNum(snap.bot_actionable_pending_total != null ? snap.bot_actionable_pending_total : snap.bot_online_stuck_total);
  kpiGrid.append(
   mkKpi(execT('사람 확인 대기', 'Human Unread'), execNum(snap.human_unread_total), execNum(snap.human_unread_total) > 0 ? 'is-warn' : 'is-teal'),
   mkKpi(execT('봇 조치 대기 / 전체', 'Bot Action / Total'), botActPending + ' / ' + execNum(snap.bot_delivery_total), botActPending > 0 ? 'is-danger' : ''),
   mkKpi(execT('24h 지연/실패', '24h Delays/Fail'), execNum(l24.delayed_or_failed_count), execNum(l24.delayed_or_failed_count) > 0 ? 'is-danger' : ''),
   mkKpi(execT('24h 어댑터 오류', '24h Adapter Err'), execNum(l24.adapter_error_count), execNum(l24.adapter_error_count) > 0 ? 'is-danger' : ''),
  );
  const quickActs = execEl('div', 'exec-dw-row-acts');
  quickActs.append(
   execBtn('exec-cta-btn', execT('사람 확인 대기 큐 열기', 'Open Human Queue'), ev => openExecHumanUnreadDrawer({}, ev.currentTarget)),
   execBtn('exec-cta-btn', execT('봇 전달 대기 큐 열기', 'Open Bot Queue'), ev => openExecBotDeliveryDrawer({}, ev.currentTarget)),
   execBtn('exec-mini-btn', execT('봇 일정표 열기', 'Open Schedule'), () => { closeExecDetailWorkspace({ restoreHome: false, syncHistory: 'none', restoreFocus: false, skipSurfaceSync: true }); if (typeof setScheduleMode === 'function') setScheduleMode(true, true); }),
  );
  card.append(kpiGrid, quickActs);
  shell.append(card);

  // Actionable 24h Delayed / Failed Schedules list
  const delayedItems = Array.isArray(l24.delayed_or_failed_items) ? l24.delayed_or_failed_items : [];
  const delCard = execEl('section', 'exec-dw-card' + (kind === 'ops_failures' ? ' is-focused' : ''));
  delCard.dataset.execSection = 'delayed-schedules';
  delCard.append(execEl('h2', 'exec-dw-card-title', execT('24시간 지연 · 보류 · 실패 일정 (' + execNum(l24.delayed_or_failed_count) + '건)', '24h Delayed / Failed Schedules (' + execNum(l24.delayed_or_failed_count) + ')')));
  if (!delayedItems.length) {
   delCard.append(execEl('p', 'exec-empty-msg', execT('최근 24시간 지연·실패한 일정이 없습니다.', 'No delayed or failed schedules in the last 24 hours.')));
  } else {
   const wrap = execEl('div', 'exec-dw-table-wrap');
   const table = execEl('table', 'exec-dw-table');
   const thead = document.createElement('thead');
   const hr = document.createElement('tr');
   for (const col of ['#ID', execT('일정 제목', 'Schedule'), execT('담당 봇', 'Bot'), execT('상태 / 사유', 'Status / Reason'), execT('예정 시각', 'Scheduled'), execT('조치', 'Actions')]) {
    const th = execEl('th', '', col); th.scope = 'col'; hr.append(th);
   }
   thead.append(hr);
   const tbody = document.createElement('tbody');
   for (const it of delayedItems) {
    const tr = document.createElement('tr');
    tr.dataset.execScheduleId = String(it.id);
    const acts = execEl('div', 'exec-dw-row-acts');
    acts.append(execBtn('exec-mini-btn', execT('일정 상세', 'Open Schedule'), ev => { void execOpenScheduleSafe(it.id, ev.currentTarget); }, { 'data-open-schedule-id': String(it.id) }));
    if (it.bot_id) acts.append(execBtn('exec-mini-btn', execT('봇 관리', 'Bot'), () => execInspectBotSafe(it.bot_id)));
    tr.append(
     execDwCell('#ID', '#' + it.id, 'exec-dw-col-id'),
     execDwCell(execT('제목', 'Schedule'), execEl('strong', '', execStr(it.title)), 'exec-dw-col-body'),
     execDwCell(execT('봇', 'Bot'), execStr(it.bot_label || it.bot_id || '-')),
     execDwCell(execT('상태', 'Status'), [execStr(it.status), execStr(it.last_wakeup_skip_reason)].filter(Boolean).join(' · ')),
     execDwCell(execT('시각', 'Scheduled'), execFormatTimeShort(it.scheduled_at) || '-'),
     execDwCell(execT('조치', 'Actions'), acts, 'exec-dw-col-acts'),
    );
    tbody.append(tr);
   }
   table.append(thead, tbody); wrap.append(table); delCard.append(wrap);
  }
  shell.append(delCard);

  // Degraded bots & open incidents
  const degBots = Array.isArray(l24.degraded_bots) ? l24.degraded_bots : (Array.isArray(snap.degraded_bots) ? snap.degraded_bots : []);
  if (degBots.length) {
   const dbCard = execEl('section', 'exec-dw-card');
   dbCard.dataset.execSection = 'degraded-bots';
   dbCard.append(execEl('h2', 'exec-dw-card-title', execT('어댑터 오류 · 저하 봇 (' + degBots.length + '봇)', 'Degraded Bots (' + degBots.length + ')')));
   const grid = execEl('div', 'exec-dw-summary-grid');
   for (const b of degBots) {
    const item = execEl('div', 'exec-dw-summary-item');
    const main = execEl('div', 'exec-dw-summary-main');
    main.append(execEl('span', 'exec-dw-summary-name', execStr(b.label || b.id)), execEl('div', 'exec-dw-summary-meta', execStr(b.backend_error || b.backend_status)));
    const acts = execEl('div', 'exec-dw-summary-acts');
    acts.append(
     execBtn('exec-mini-btn', execT('전달 큐', 'Queue'), ev => openExecBotDeliveryDrawer({ botId: b.id }, ev.currentTarget)),
     execBtn('exec-mini-btn', execT('봇 관리', 'Inspect'), () => execInspectBotSafe(b.id)),
    );
    item.append(main, acts);
    grid.append(item);
   }
   dbCard.append(grid);
   shell.append(dbCard);
  }

  const incidents = Array.isArray(l24.open_incidents) ? l24.open_incidents : (Array.isArray(snap.open_incidents) ? snap.open_incidents : []);
  if (incidents.length) {
   const incCard = execEl('section', 'exec-dw-card');
   incCard.dataset.execSection = 'open-incidents';
   incCard.append(execEl('h2', 'exec-dw-card-title', execT('열린 운영 장애 (' + incidents.length + '건)', 'Open Incidents (' + incidents.length + ')')));
   const grid = execEl('div', 'exec-dw-summary-grid');
   for (const inc of incidents) {
    const item = execEl('div', 'exec-dw-summary-item');
    const main = execEl('div', 'exec-dw-summary-main');
    main.append(execEl('span', 'exec-dw-summary-name', execStr(inc.title || inc.target_key)), execEl('div', 'exec-dw-summary-meta', execStr(inc.target_key) + ' · ' + execFormatTimeShort(inc.opened_at)));
    const acts = execEl('div', 'exec-dw-summary-acts');
    acts.append(execBtn('exec-cta-btn', execT('장애 상세', 'Inspect'), ev => {
     if (typeof openExecDecisionDetail === 'function') openExecDecisionDetail('incident:' + inc.target_key, ev.currentTarget);
    }));
    item.append(main, acts);
    grid.append(item);
   }
   incCard.append(grid);
   shell.append(incCard);
  }
 }

 const topBar = execDwMakeTopBar({ title, badgeText, badgeCls, rightNodes });
 host.replaceChildren(topBar, shell);
}

// --- Master Render Entry (with input focus preservation) ---
function renderExecDetailWorkspace() {
 const host = $('execDetailSpace');
 if (!host || !execDetailState.open) return;

 const active = document.activeElement;
 let focusSnap = null;
 if (active && host.contains(active) && (active.id === 'execDetailSearchInput' || active.id === 'execDetailTaskSearchInput' || active.id === 'execDecisionSearchInput')) {
  focusSnap = { id: active.id, start: active.selectionStart, end: active.selectionEnd };
 }

 if (execDetailState.routeType === 'decisions' && typeof execDwRenderDecisionWorkspace === 'function') execDwRenderDecisionWorkspace(host);
 else if (execDetailState.routeType === 'queues') execDwRenderQueueDetail(host);
 else if (execDetailState.routeType === 'org') execDwRenderOrgDetail(host);
 else if (execDetailState.routeType === 'business') execDwRenderBusinessDetail(host);
 else execDwRenderTasksOrOverviewDetail(host);

 if (focusSnap) {
  const restored = $(focusSnap.id);
  if (restored && typeof restored.focus === 'function') {
   try {
    restored.focus({ preventScroll: true });
    if (typeof restored.setSelectionRange === 'function' && focusSnap.start != null) {
     restored.setSelectionRange(focusSnap.start, focusSnap.end);
    }
   } catch {}
  }
 }
}

// Keyboard shortcut: Alt+Left closes task inspector first if open, otherwise returns to Home cleanly
if (typeof document !== 'undefined') {
 document.addEventListener('keydown', ev => {
  if (ev.altKey && ev.key === 'ArrowLeft') {
   const tag = (document.activeElement && document.activeElement.tagName) || '';
   if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
   if ($('taskInspectorDrawer') && !$('taskInspectorDrawer').hidden) {
    ev.preventDefault();
    if (typeof closeTaskInspector === 'function') closeTaskInspector(true);
    return;
   }
   if (!execDetailState.open) return;
   ev.preventDefault();
   closeExecDetailWorkspace({ restoreHome: true, syncHistory: 'replace', restoreFocus: true });
  }
 });
}

if (typeof window !== 'undefined') {
 window.execDetailState = execDetailState;
 window.openExecDetailWorkspace = openExecDetailWorkspace;
 window.openExecDetailFromHash = openExecDetailFromHash;
 window.closeExecDetailWorkspace = closeExecDetailWorkspace;
 window.renderExecDetailWorkspace = renderExecDetailWorkspace;
 window.execDwApplyFocusSectionAndTarget = execDwApplyFocusSectionAndTarget;
 window.parseExecDetailRouteHash = parseExecDetailRouteHash;
 window.openExecConfirmModal = openExecConfirmModal;
 window.closeExecConfirmModal = closeExecConfirmModal;
}
