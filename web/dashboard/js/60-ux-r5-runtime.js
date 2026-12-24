// --- R5 UX Runtime: Timeline View (#45), Activity Feed (#46), Task Templates (#47), Room Goal (#48) & Smart Catch-Up (#49) ---
let lastMessengerRoomEntries = [];
let activityFeedFilter = 'all';
let activityFeedReturnFocus = null;
let activityFeedSuppressFocusRestore = false;
const taskTemplatesStore = createTaskTemplatesStore(typeof localStorage !== 'undefined' ? localStorage : null, 'peers_bridge.taskTemplates');
const roomGoalsStore = createRoomGoalsStore(typeof localStorage !== 'undefined' ? localStorage : null, 'peers_bridge.roomGoals');

// #45: Timeline / Agenda Board View
function renderBoardTimeline(visibleTasks, peerById, allTasksLength) {
 const wrap = $('boardTimelineWrap');
 if (!wrap) return;
 wrap.replaceChildren();
 const list = Array.isArray(visibleTasks) ? visibleTasks : [];
 if (!list.length) {
  const hasActiveFilter = Boolean(boardAssigneeFilter || boardSearchQuery.trim() || boardHighOnly || boardUnassignedOnly || boardHideDone || boardStatusFilter);
  const emptyBox = el('div', 'empty-state');
  emptyBox.append(el('p', 'empty', hasActiveFilter && allTasksLength ? t('필터 조건에 맞는 업무가 없습니다.', 'No tasks match active filters.') : t('등록된 업무가 없습니다.', 'No tasks yet.')));
  const cta = el('button', 'empty-state-cta primary', hasActiveFilter && allTasksLength ? t('필터 초기화', 'Reset filters') : t('+ 새 업무 추가', '+ New task'));
  cta.type = 'button';
  cta.addEventListener('click', () => {
   if (hasActiveFilter && allTasksLength) resetBoardFilters();
   else openTaskDialog(null);
  });
  emptyBox.append(cta);
  wrap.append(emptyBox);
  return;
 }
 const nowMs = Date.now();
 const buckets = groupTasksByTimeline(list, nowMs);
 for (const bucket of buckets) {
  if (!bucket.tasks.length) continue;
  const sec = el('section', 'btl-bucket');
  sec.dataset.bucket = bucket.key;
  const head = el('header', 'btl-bucket-head');
  head.append(el('span', 'btl-bucket-title', t(bucket.labelKo, bucket.label)), el('span', 'btl-bucket-cnt', String(bucket.tasks.length)));
  sec.append(head);
  const rows = el('div', 'btl-list');
  for (const tk of bucket.tasks) {
   const row = el('div', 'btl-row');
   row.dataset.taskId = String(tk.id);
   row.tabIndex = 0;
   const stInfo = BOARD_STATUSES.find(s => s.id === tk.status) || BOARD_STATUSES[0];
   const nextSt = nextCycleTaskStatus(tk.status);
   const nextInfo = BOARD_STATUSES.find(s => s.id === nextSt) || BOARD_STATUSES[0];
   const stBtn = el('button', 'btl-status-btn st-' + text(stInfo.id), stInfo.icon + ' ' + t(stInfo.ko, stInfo.en));
   stBtn.type = 'button';
   stBtn.setAttribute('aria-label', t('상태 변경 → ' + nextInfo.ko, 'Cycle status → ' + nextInfo.en));
   stBtn.title = stBtn.getAttribute('aria-label');
   stBtn.addEventListener('click', ev => {
    ev.stopPropagation();
    void moveTaskStatus(tk.id, nextSt);
   });
   const main = el('div', 'btl-main');
   if (tk.priority === 'high') main.append(el('span', 'btl-prio-high', t('긴급', 'HIGH')));
   main.append(el('span', 'btl-title', '#' + tk.id + ' ' + text(tk.title)));
   const assignees = Array.isArray(tk.assignees) ? tk.assignees.filter(Boolean) : [];
   for (const aid of assignees.slice(0, 2)) {
    const p = peerById.get(aid);
    main.append(el('span', 'btl-assignee', p ? peerLabel(p) : displayName(aid)));
   }
   const ageEl = el('span', 'btl-age', formatRelativeAgeBadge(tk.updated_at || tk.created_at, nowMs));
   ageEl.title = text(tk.updated_at || tk.created_at);
   row.append(stBtn, main, ageEl);
   if (typeof decorateBoardTaskTopic === 'function') decorateBoardTaskTopic(row, tk);
   row.addEventListener('click', ev => {
    if (ev.target.closest('button')) return;
    openTaskInspector(tk.id, row);
   });
   row.addEventListener('keydown', ev => {
    if ((ev.key === 'Enter' || ev.key === ' ') && ev.target === row) {
     ev.preventDefault();
     openTaskInspector(tk.id, row);
    }
   });
   rows.append(row);
  }
  sec.append(rows);
  wrap.append(sec);
 }
}

// #46: Unified Workspace Activity & Audit Feed Dialog
function getDashboardDeviceId(storage = null) {
 const store = storage || (typeof localStorage !== 'undefined' ? localStorage : null);
 const storageKey = 'peers_bridge.deviceId';
 if (!store || typeof store.getItem !== 'function' || typeof store.setItem !== 'function') return 'web-ephemeral';
 try {
  const existing = String(store.getItem(storageKey) || '').trim();
  if (/^[A-Za-z0-9._:-]{1,128}$/.test(existing)) return existing;
  let suffix = '';
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
   suffix = crypto.randomUUID().replace(/-/g, '').slice(0, 20);
  } else {
   suffix = Math.random().toString(36).slice(2, 12) + Date.now().toString(36);
  }
  const deviceId = ('web-' + suffix).slice(0, 128);
  store.setItem(storageKey, deviceId);
  return deviceId;
 } catch {
  return 'web-ephemeral';
 }
}
const dashboardDeviceId = getDashboardDeviceId();
const activityFeedCatchupState = {
 events: [],
 cursorSeq: 0,
 nextSinceSeq: 0,
 latestSeq: 0,
 hasMore: false,
 upToDate: false,
 offline: false,
 loading: false,
 loaded: false,
 unreadCount: 0,
 inFlight: null,
};
function activityFeedAckEligibility() {
 const state = activityFeedCatchupState;
 if (activityFeedFilter !== 'all') return { ok: false, reason: 'filtered' };
 if (state.offline) return { ok: false, reason: 'offline' };
 if (state.loading || !state.loaded) return { ok: false, reason: 'partial' };
 const nextSeq = Number(state.nextSinceSeq) || 0;
 const latestSeq = Number(state.latestSeq) || 0;
 if (state.hasMore || nextSeq < latestSeq || !state.upToDate) return { ok: false, reason: 'partial' };
 return { ok: true, reason: '' };
}
function syncActivityFeedAckButton() {
 const btn = $('activityFeedAckBtn');
 if (!btn) return;
 const verdict = activityFeedAckEligibility();
 btn.disabled = !verdict.ok;
 btn.textContent = t('모두 읽음', 'Mark all read');
 let title = t('서버 활동 커서를 현재 위치까지 명시적으로 읽음 처리합니다.', 'Explicitly mark the server activity cursor as read up to the current position.');
 if (verdict.reason === 'filtered') title = t('필터가 적용된 보기에서는 읽음 처리할 수 없습니다. 전체 보기로 전환하세요.', 'Filtered views cannot be marked read. Switch to the unfiltered view.');
 else if (verdict.reason === 'offline') title = t('서버 활동 피드에 연결되지 않아 읽음 처리할 수 없습니다.', 'Cannot mark read while the server activity feed is unavailable.');
 else if (verdict.reason === 'partial') title = t('아직 전체 활동을 따라잡지 못해 읽음 처리할 수 없습니다.', 'Cannot mark read until the full activity backlog is caught up.');
 btn.title = title;
 btn.setAttribute('aria-label', title);
}
async function refreshActivityFeedCatchup() {
 const state = activityFeedCatchupState;
 if (state.inFlight) return state.inFlight;
 state.loading = true;
 state.offline = false;
 syncActivityFeedAckButton();
 const deviceId = getDashboardDeviceId();
 const flight = (async () => {
  try {
   const cursorResp = await api('/api/devices/' + encodeURIComponent(deviceId) + '/cursor');
   let since = Math.max(0, Number(cursorResp && cursorResp.last_seq) || 0);
   const cursorLatest = Math.max(0, Number(cursorResp && cursorResp.latest_seq) || 0);
   const events = [];
   const seenSeqs = new Set();
   let latestSeq = cursorLatest;
   let nextSinceSeq = since;
   let hasMore = false;
   for (let pageNo = 0; pageNo < 5; pageNo += 1) {
    const pageResp = await api('/api/activity?since_seq=' + encodeURIComponent(String(since)) + '&limit=200');
    const pageEvents = Array.isArray(pageResp && pageResp.events) ? pageResp.events : [];
    for (const ev of pageEvents) {
     const seq = Number(ev && ev.seq);
     if (!Number.isInteger(seq) || seq <= 0 || seenSeqs.has(seq)) continue;
     seenSeqs.add(seq);
     events.push(ev);
    }
    latestSeq = Math.max(0, Number(pageResp && pageResp.latest_seq) || latestSeq);
    nextSinceSeq = Math.max(0, Number(pageResp && pageResp.next_since_seq) || since);
    hasMore = Boolean(pageResp && pageResp.has_more);
    if (!hasMore || !pageEvents.length) break;
    if (nextSinceSeq <= since) break;
    since = nextSinceSeq;
   }
   state.events = events;
   state.cursorSeq = Math.max(0, Number(cursorResp && cursorResp.last_seq) || 0);
   state.nextSinceSeq = nextSinceSeq;
   state.latestSeq = latestSeq;
   state.hasMore = hasMore;
   state.upToDate = !hasMore && nextSinceSeq >= latestSeq;
   state.offline = false;
   state.loaded = true;
   state.unreadCount = Math.max(0, Number(cursorResp && cursorResp.unread_count) || 0);
  } catch {
   state.events = [];
   state.offline = true;
   state.upToDate = false;
   state.loaded = false;
   state.unreadCount = 0;
  } finally {
   state.loading = false;
   state.inFlight = null;
   syncActivityFeedAckButton();
   updateActivityFeedBadge();
   renderActivityFeedIfOpen();
  }
 })();
 state.inFlight = flight;
 return flight;
}
async function acknowledgeActivityFeedCursor() {
 const verdict = activityFeedAckEligibility();
 if (!verdict.ok) {
  syncActivityFeedAckButton();
  return false;
 }
 const btn = $('activityFeedAckBtn');
 if (btn) btn.disabled = true;
 try {
  const state = activityFeedCatchupState;
  const requestedSeq = Math.max(0, Math.min(Number(state.nextSinceSeq) || 0, Number(state.latestSeq) || 0));
  const resp = await api('/api/devices/' + encodeURIComponent(getDashboardDeviceId()) + '/cursor', {
   method: 'POST',
   body: JSON.stringify({ last_seq: requestedSeq }),
  });
  const ackedSeq = Math.max(0, Number(resp && resp.last_seq) || requestedSeq);
  const latestSeq = Math.max(0, Number(resp && resp.latest_seq) || state.latestSeq);
  state.cursorSeq = ackedSeq;
  state.latestSeq = latestSeq;
  state.upToDate = ackedSeq >= latestSeq && !state.hasMore;
  state.nextSinceSeq = Math.max(state.nextSinceSeq, ackedSeq);
  state.unreadCount = Math.max(0, Number(resp && resp.unread_count) || 0);
  if (typeof showToast === 'function') showToast(t('활동 피드를 모두 읽음 처리했습니다.', 'Activity feed marked as read.'), 'success');
  updateActivityFeedBadge();
  renderActivityFeedIfOpen();
  return true;
 } catch (err) {
  if (typeof showToast === 'function') showToast(String(err && err.message ? err.message : err), 'error');
  return false;
 } finally {
  syncActivityFeedAckButton();
 }
}
function updateActivityFeedBadge() {
 const badge = $('activityFeedBadge');
 if (!badge) return;
 const pendingCnt = (displayed && Array.isArray(displayed.approvals) ? displayed.approvals : []).filter(a => a && a.status === 'pending').length;
 const serverUnread = activityFeedCatchupState.loaded && !activityFeedCatchupState.offline ? Math.max(0, Number(activityFeedCatchupState.unreadCount) || 0) : 0;
 const badgeCount = Math.max(pendingCnt, serverUnread);
 badge.hidden = badgeCount <= 0;
 badge.textContent = badgeCount > 99 ? '99+' : String(badgeCount);
 if (typeof syncMoreToolsDot === 'function') syncMoreToolsDot();
}
function renderActivityFeed() {
 const listEl = $('activityFeedList'), cntEl = $('activityFeedCount');
 if (!listEl) return;
 const allMsgs = typeof collectSearchableMessages === 'function'
  ? collectSearchableMessages(displayed ? displayed.recent_messages : [], roomHistoryCache)
  : (displayed && Array.isArray(displayed.recent_messages) ? displayed.recent_messages : []);
 const rawItems = buildWorkspaceActivityFeed({
  messages: allMsgs,
  approvals: displayed && Array.isArray(displayed.approvals) ? displayed.approvals : [],
  tasks: boardTasks(),
  peers: peers(),
  activity_events: activityFeedCatchupState.events,
 }, {
  limit: 80,
  resolveName: displayName,
  resolveRoom: m => (typeof resolveSearchMessageRoomId === 'function' ? resolveSearchMessageRoomId(m) : (text(m && m.room_id) || 'all')),
 });
 const visible = filterWorkspaceActivityFeed(rawItems, activityFeedFilter);
 syncActivityFeedAckButton();
 if (cntEl) cntEl.textContent = String(visible.length);
 if ($('activityFeedTabs')) {
  for (const tabBtn of $('activityFeedTabs').querySelectorAll('[data-af-filter]')) {
   tabBtn.setAttribute('aria-selected', String(tabBtn.dataset.afFilter === activityFeedFilter));
  }
 }
 listEl.replaceChildren();
 if (activityFeedCatchupState.offline) {
  listEl.append(el('p', 'empty af-cursor-note', t('서버 활동 커서를 불러오지 못했습니다. 읽음 처리는 비활성화됩니다.', 'Could not load the server activity cursor. Mark-read is disabled.')));
 } else if (activityFeedCatchupState.loaded && !activityFeedCatchupState.upToDate) {
  listEl.append(el('p', 'empty af-cursor-note', t('서버 활동 백로그를 모두 가져오지 못했습니다. 읽음 처리는 비활성화됩니다.', 'The server activity backlog is only partially loaded. Mark-read is disabled.')));
 }
 if (!visible.length) {
  listEl.append(el('p', 'empty', t('표시할 최근 활동이 없습니다.', 'No recent activity for this filter.')));
  return;
 }
 const nowMs = Date.now();
 const kindKubIcon = { messages: 'chat', tasks: 'board', approvals: 'bell', peers: 'bot' };
 for (const it of visible) {
  const btn = el('button', 'af-item');
  btn.type = 'button';
  btn.dataset.afKind = it.kind;
  const main = el('div', 'af-item-main');
  const top = el('div', 'af-item-top');
  const titleSpan = el('span', 'af-item-title');
  titleSpan.append(createKubaiIcon(kindKubIcon[it.kind] || 'bolt', { size: 'sm' }), el('span', 'kub-lbl', it.title));
  top.append(titleSpan);
  if (it.badge) top.append(el('span', 'af-item-badge' + (it.urgent ? ' is-urgent' : ''), it.badge));
  main.append(top);
  if (it.detail) main.append(el('span', 'af-item-detail', it.detail));
  const age = el('span', 'af-item-age', formatRelativeAgeBadge(it.ts || it.iso, nowMs));
  btn.append(main, age);
  btn.addEventListener('click', () => jumpFromActivityFeed(it));
  listEl.append(btn);
 }
}
function renderActivityFeedIfOpen() {
 const dlg = $('activityFeedDialog');
 if (dlg && dlg.open) renderActivityFeed();
}
function openActivityFeedDialog(triggerEl = null) {
 const dlg = $('activityFeedDialog');
 if (!dlg) return;
 const rawAnchor = triggerEl || document.activeElement;
 activityFeedReturnFocus = typeof resolveHeaderFocusAnchor === 'function' ? resolveHeaderFocusAnchor(rawAnchor) : rawAnchor;
 activityFeedSuppressFocusRestore = false;
 renderActivityFeed();
 void refreshActivityFeedCatchup();
 if (!dlg.open) dlg.showModal();
 const closeBtn = $('activityFeedCloseBtn');
 if (closeBtn) closeBtn.focus();
}
function closeActivityFeedDialog(restoreFocus = true) {
 const dlg = $('activityFeedDialog');
 activityFeedSuppressFocusRestore = !restoreFocus;
 if (dlg && dlg.open) dlg.close();
}
function jumpFromActivityFeed(item) {
 if (!item || !item.target) return;
 closeActivityFeedDialog(false);
 if (typeof navigateToWorkspaceTarget === 'function') {
  navigateToWorkspaceTarget(item.target);
  return;
 }
 const target = item.target;
 if (target.type === 'object_thread') {
  void openObjectThread(target.objectKind, target.objectId);
  if (target.msgId != null && typeof jumpToMessageBubble === 'function') {
   setTimeout(() => jumpToMessageBubble(target.msgId), 360);
  }
 } else if (target.type === 'room') {
  openMessengerRoom(target.roomId || 'direct:hubbot', { explicitJump: target.msgId != null });
  if (target.msgId != null && typeof jumpToMessageBubble === 'function') {
   requestAnimationFrame(() => jumpToMessageBubble(target.msgId));
   setTimeout(() => jumpToMessageBubble(target.msgId), 260);
  }
 } else if (target.type === 'task') {
  closeMessengerIfOpenForNav();
  if (typeof focusBoardTask === 'function') focusBoardTask(target.taskId);
  else setBoardMode(true);
  requestAnimationFrame(() => openTaskInspector(target.taskId));
 } else if (target.type === 'peer') {
  closeMessengerIfOpenForNav();
  setBoardMode(false);
  if (target.peerId && typeof selectPeer === 'function') selectPeer(target.peerId);
 }
}
if ($('activityFeedBtn')) {
 $('activityFeedBtn').addEventListener('click', () => openActivityFeedDialog(typeof resolveHeaderFocusAnchor === 'function' ? resolveHeaderFocusAnchor($('activityFeedBtn')) : $('activityFeedBtn')));
}
if ($('activityFeedCloseBtn')) {
 $('activityFeedCloseBtn').addEventListener('click', () => closeActivityFeedDialog(true));
}
if ($('activityFeedAckBtn')) {
 $('activityFeedAckBtn').addEventListener('click', event => {
  event.preventDefault();
  event.stopPropagation();
  void acknowledgeActivityFeedCursor();
 });
}
if ($('activityFeedTabs')) {
 for (const tabBtn of $('activityFeedTabs').querySelectorAll('[data-af-filter]')) {
  tabBtn.addEventListener('click', () => {
   activityFeedFilter = tabBtn.dataset.afFilter || 'all';
   renderActivityFeed();
  });
 }
}
if ($('activityFeedDialog')) {
 $('activityFeedDialog').addEventListener('click', ev => {
  if (ev.target === $('activityFeedDialog')) closeActivityFeedDialog(true);
 });
 $('activityFeedDialog').addEventListener('cancel', ev => {
  ev.preventDefault();
  closeActivityFeedDialog(true);
 });
 $('activityFeedDialog').addEventListener('close', () => {
  const prev = activityFeedReturnFocus;
  const suppress = activityFeedSuppressFocusRestore;
  activityFeedReturnFocus = null;
  activityFeedSuppressFocusRestore = false;
  if (!suppress && prev && prev.isConnected && typeof prev.focus === 'function') {
   requestAnimationFrame(() => { try { prev.focus(); } catch {} });
  }
 });
}

// #47: Reusable Task Templates inside #taskDialog
function renderTaskTemplateSelect(selectedId = '') {
 const sel = $('taskTemplateSelect'), delBtn = $('taskTemplateDelBtn');
 if (!sel) return;
 sel.replaceChildren();
 const placeholder = el('option', '', t('템플릿 선택…', 'Choose template…'));
 placeholder.value = '';
 sel.append(placeholder);
 for (const tpl of taskTemplatesStore.list()) {
  const opt = el('option', '', (tpl.builtin ? '★ ' : '• ') + (lang === 'ko' && tpl.nameKo ? tpl.nameKo : tpl.name));
  opt.value = tpl.id;
  sel.append(opt);
 }
 sel.value = selectedId || '';
 if (delBtn) delBtn.hidden = !sel.value || sel.value.startsWith('builtin:');
}
function syncTaskTemplateDialogUi(existing) {
 const bar = $('taskTemplateBar'), saveRow = $('taskTemplateSaveRow'), nameInp = $('taskTemplateNameInput');
 if (bar) bar.hidden = Boolean(existing);
 if (saveRow) saveRow.hidden = true;
 if (nameInp) nameInp.value = '';
 renderTaskTemplateSelect('');
}
if ($('taskTemplateSelect')) {
 $('taskTemplateSelect').addEventListener('change', () => {
  const sel = $('taskTemplateSelect'), delBtn = $('taskTemplateDelBtn');
  const tpl = taskTemplatesStore.get(sel.value);
  if (delBtn) delBtn.hidden = !tpl || tpl.builtin;
  if (!tpl) return;
  const applied = applyTaskTemplateToFields(tpl, $('taskTitleInput') ? $('taskTitleInput').value : '');
  if (!applied) return;
  if ($('taskTitleInput')) $('taskTitleInput').value = applied.title;
  if ($('taskPrioritySelect')) $('taskPrioritySelect').value = applied.priority;
  if ($('taskDescInput')) $('taskDescInput').value = applied.description;
 });
}
if ($('taskTemplateSaveBtn')) {
 $('taskTemplateSaveBtn').addEventListener('click', () => {
  const saveRow = $('taskTemplateSaveRow'), nameInp = $('taskTemplateNameInput');
  if (!saveRow) return;
  saveRow.hidden = !saveRow.hidden;
  if (!saveRow.hidden && nameInp) { nameInp.value = ''; nameInp.focus(); }
 });
}
if ($('taskTemplateCancelSaveBtn')) {
 $('taskTemplateCancelSaveBtn').addEventListener('click', () => {
  if ($('taskTemplateSaveRow')) $('taskTemplateSaveRow').hidden = true;
 });
}
if ($('taskTemplateConfirmSaveBtn')) {
 $('taskTemplateConfirmSaveBtn').addEventListener('click', () => {
  const nameInp = $('taskTemplateNameInput');
  const rawName = nameInp ? nameInp.value.trim() : '';
  if (!rawName) { if (nameInp) nameInp.focus(); return; }
  const titleVal = $('taskTitleInput') ? $('taskTitleInput').value.trim() : '';
  const prefixMatch = titleVal.match(/^(\[[^\]]+\]\s*)/);
  const saved = taskTemplatesStore.save({
   name: rawName,
   titlePrefix: prefixMatch ? prefixMatch[1] : (titleVal ? titleVal.slice(0, 24) + ' ' : ''),
   priority: $('taskPrioritySelect') ? $('taskPrioritySelect').value : 'normal',
   description: $('taskDescInput') ? $('taskDescInput').value : '',
  });
  if (saved) {
   renderTaskTemplateSelect(saved.id);
   if ($('taskTemplateSaveRow')) $('taskTemplateSaveRow').hidden = true;
   showToast(t('템플릿 저장됨: ' + saved.name, 'Template saved: ' + saved.name), 'success');
  }
 });
}
if ($('taskTemplateDelBtn')) {
 $('taskTemplateDelBtn').addEventListener('click', () => {
  const sel = $('taskTemplateSelect');
  if (!sel || !sel.value) return;
  if (taskTemplatesStore.remove(sel.value)) {
   renderTaskTemplateSelect('');
   showToast(t('사용자 템플릿 삭제됨', 'Custom template deleted'), 'success');
  }
 });
}

// #48: Per-Room Goal / Pinned Announcement Bar
// Goal bar is hidden by default (CEO feedback); toggled via #ktmGoalToolbarBtn in the header acts.
let ktmGoalBarVisible = false;
function closeKtmGoalEditor(restoreFocus = false) {
 const form = $('ktmGoalEditForm'), view = $('ktmGoalView');
 if (form) form.hidden = true;
 if (view) view.hidden = false;
 if (restoreFocus && $('ktmGoalEditBtn')) $('ktmGoalEditBtn').focus();
}
function renderKtmGoalBar(roomId = activeRoomId) {
 const bar = $('ktmGoalBar'), txtEl = $('ktmGoalText'), toggleBtn = $('ktmGoalToggleBtn');
 const editBtn = $('ktmGoalEditBtn'), clearBtn = $('ktmGoalClearBtn');
 if (!bar || !txtEl) return;
 const rid = String(roomId || '');
 const entry = roomGoalsStore.get(rid);
 const goalToolbarBtn = $('ktmGoalToolbarBtn');
 if (!rid || rid === 'history') { bar.hidden = true; if (goalToolbarBtn) goalToolbarBtn.setAttribute('aria-expanded', 'false'); return; }
 bar.hidden = !ktmGoalBarVisible;
 if (goalToolbarBtn) {
  goalToolbarBtn.setAttribute('aria-expanded', String(ktmGoalBarVisible));
  goalToolbarBtn.setAttribute('data-has-goal', entry && entry.text ? 'true' : 'false');
 }
 const collapsed = Boolean(entry && entry.collapsed);
 bar.classList.toggle('is-collapsed', collapsed);
 if (toggleBtn) toggleBtn.setAttribute('aria-expanded', String(!collapsed));
 if (entry && entry.text) {
  txtEl.textContent = collapsed ? (entry.text.slice(0, 42) + (entry.text.length > 42 ? '…' : '')) : entry.text;
  txtEl.title = entry.text;
  txtEl.classList.remove('is-empty');
  if (editBtn) { setKubSlotIcon(editBtn, 'edit', 'sm'); setKubBtnLabel(editBtn, t('편집', 'Edit')); }
  if (clearBtn) clearBtn.hidden = false;
 } else {
  txtEl.textContent = t('대화방 목표 없음', 'No room goal pinned');
  txtEl.title = '';
  txtEl.classList.add('is-empty');
  if (editBtn) { setKubSlotIcon(editBtn, 'plus', 'sm'); setKubBtnLabel(editBtn, t('목표 설정', 'Set goal')); }
  if (clearBtn) clearBtn.hidden = true;
 }
}
if ($('ktmGoalToolbarBtn')) {
 $('ktmGoalToolbarBtn').addEventListener('click', () => {
  ktmGoalBarVisible = !ktmGoalBarVisible;
  renderKtmGoalBar(activeRoomId);
  if (ktmGoalBarVisible) {
   const entry = roomGoalsStore.get(activeRoomId);
   if ((!entry || !entry.text) && $('ktmGoalEditBtn')) $('ktmGoalEditBtn').focus();
  }
 });
}
if ($('ktmGoalToggleBtn')) {
 $('ktmGoalToggleBtn').addEventListener('click', () => {
  const entry = roomGoalsStore.get(activeRoomId);
  if (!entry) return;
  roomGoalsStore.setCollapsed(activeRoomId, !entry.collapsed);
  renderKtmGoalBar(activeRoomId);
 });
}
if ($('ktmGoalEditBtn')) {
 $('ktmGoalEditBtn').addEventListener('click', () => {
  const form = $('ktmGoalEditForm'), view = $('ktmGoalView'), inp = $('ktmGoalInput');
  if (!form || !view || !inp) return;
  const entry = roomGoalsStore.get(activeRoomId);
  inp.value = entry ? entry.text : '';
  view.hidden = true;
  form.hidden = false;
  inp.focus();
  inp.select();
 });
}
if ($('ktmGoalClearBtn')) {
 $('ktmGoalClearBtn').addEventListener('click', () => {
  roomGoalsStore.clear(activeRoomId);
  closeKtmGoalEditor(false);
  renderKtmGoalBar(activeRoomId);
  showToast(t('대화방 목표가 지워졌습니다', 'Room goal cleared'), 'success');
 });
}
if ($('ktmGoalCancelBtn')) {
 $('ktmGoalCancelBtn').addEventListener('click', () => closeKtmGoalEditor(true));
}
if ($('ktmGoalInput')) {
 $('ktmGoalInput').addEventListener('keydown', ev => {
  if (ev.key === 'Escape') { ev.preventDefault(); ev.stopPropagation(); closeKtmGoalEditor(true); }
 });
}
if ($('ktmGoalEditForm')) {
 $('ktmGoalEditForm').addEventListener('submit', ev => {
  ev.preventDefault();
  const inp = $('ktmGoalInput');
  roomGoalsStore.set(activeRoomId, inp ? inp.value : '');
  closeKtmGoalEditor(false);
  renderKtmGoalBar(activeRoomId);
 });
}

// #49: Smart Next Unread / Needs You Catch-Up Pill
function updateKtmNextUnreadPill() {
 const btn = $('ktmNextUnreadBtn'), lbl = $('ktmNextUnreadLabel'), cnt = $('ktmNextUnreadCount');
 if (!btn) return;
 const picked = pickNextNeedsYouRoom(lastMessengerRoomEntries, activeRoomId);
 if (!picked.room) {
  btn.hidden = true;
  return;
 }
 btn.hidden = false;
 if (lbl) lbl.textContent = t('다음 확인: ' + clipText(picked.room.name, 14), 'Next: ' + clipText(picked.room.name, 14));
 if (cnt) cnt.textContent = String(picked.remaining);
 btn.setAttribute('aria-label', t('다음 확인 필요 대화방으로 이동: ' + picked.room.name + ' (Alt+Shift+↓)', 'Jump to next unread room: ' + picked.room.name + ' (Alt+Shift+↓)'));
}
function jumpToNextNeedsYouRoom() {
 const picked = pickNextNeedsYouRoom(lastMessengerRoomEntries, activeRoomId);
 if (picked.roomId) {
  selectMessengerRoom(picked.roomId);
 } else {
  showToast(t('모든 확인 필요 대화를 확인했습니다', 'All caught up — no other unread rooms'), 'success');
 }
}
if ($('ktmNextUnreadBtn')) {
 $('ktmNextUnreadBtn').addEventListener('click', jumpToNextNeedsYouRoom);
}

function syncR5StaticLang() {
 const setNodeTxt = (id, ko, en) => { setKubBtnLabel(id, t(ko, en)); };
 const setNodeAria = (id, ko, en) => { const n = $(id); if (n) n.setAttribute('aria-label', t(ko, en)); };
 const setNodePh = (id, ko, en) => { const n = $(id); if (n) n.placeholder = t(ko, en); };
 setNodeTxt('boardViewTimeline', '일정', 'Schedule');
 setNodeAria('boardViewTimeline', '일정 보기', 'Schedule view');
 setNodeAria('boardTimelineWrap', '업무 타임라인', 'Task timeline');
 setNodeTxt('activityFeedBtnLabel', '활동', 'Activity');
 setNodeAria('activityFeedBtn', '워크스페이스 활동 피드 열기', 'Open workspace activity feed');
 setNodeTxt('activityFeedTitle', '워크스페이스 활동 피드', 'Workspace Activity Feed');
 setNodeAria('activityFeedCloseBtn', '활동 피드 닫기', 'Close activity feed');
 setNodeTxt('afTabAll', '전체', 'All');
 setNodeTxt('afTabMessages', '메시지', 'Messages');
 setNodeTxt('afTabTasks', '업무', 'Tasks');
 setNodeTxt('afTabApprovals', '승인', 'Approvals');
 setNodeTxt('taskTemplateLbl', '템플릿', 'Template');
 setNodeTxt('taskTemplateSaveBtn', '＋ 템플릿 저장', '+ Save template');
 setNodePh('taskTemplateNameInput', '템플릿 이름 (예: 주간 점검)', 'Template name (e.g. Weekly Check)');
 setNodeTxt('taskTemplateConfirmSaveBtn', '저장', 'Save');
 setNodeTxt('taskTemplateCancelSaveBtn', '취소', 'Cancel');
 setNodePh('ktmGoalInput', '이 대화방의 목표나 고정 공지를 입력하세요…', 'Pin a room goal or announcement…');
 setNodeTxt('ktmGoalSaveBtn', '저장', 'Save');
 setNodeTxt('ktmGoalCancelBtn', '취소', 'Cancel');
 setNodeTxt('ktmGoalClearBtn', '✕ 지우기', '✕ Clear');
 renderKtmGoalBar(activeRoomId);
 updateKtmNextUnreadPill();
 renderActivityFeedIfOpen();
}

