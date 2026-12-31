function scheduleRowsForTask(taskId) {
 const id = Number(taskId);
 if (!Number.isInteger(id) || id <= 0) return [];
 const idx = getTaskScheduleIndexState();
 const rows = idx.status === 'ready' && idx.byTaskId instanceof Map ? idx.byTaskId.get(id) : null;
 if (Array.isArray(rows)) return rows;
 const st = getScheduleState();
 return (Array.isArray(st.schedules) ? st.schedules : []).filter(row => Number(row && row.task_id) === id);
}
function unscheduledTimeblockTasks() {
 return boardTasks().filter(task => {
  if (!task || task.id == null || task.status === 'done') return false;
  return scheduleRowsForTask(task.id).length === 0;
 });
}
// schedUnscheduledTrayOpenOverride is hoisted (var) in 40-board-routing.js so
// the 78-hubbot-jobs #schedule boot restore cannot hit a temporal dead zone.
function schedUnscheduledTrayMobileViewport() {
 return typeof window !== 'undefined' && window.innerWidth <= 760;
}
function schedUnscheduledTrayExpanded() {
 if (schedUnscheduledTrayOpenOverride !== null) return schedUnscheduledTrayOpenOverride;
 return !schedUnscheduledTrayMobileViewport();
}
function renderUnscheduledTimeblockTray() {
 const list = $('schedUnscheduledList');
 if (!list) return;
 const st = getScheduleState();
 const idx = getTaskScheduleIndexState();
 if (idx.status === 'idle' && displayed && displayed.schedules_summary && typeof syncTaskScheduleIndex === 'function') {
  void syncTaskScheduleIndex(displayed.schedules_summary);
 }
 list.replaceChildren();
 const items = unscheduledTimeblockTasks();
 const expanded = schedUnscheduledTrayExpanded();
 const tray = $('schedUnscheduledTray');
 if (tray) tray.hidden = Boolean(schedUnscheduledTrayMobileViewport() && idx.status !== 'loading' && items.length === 0);
 list.hidden = !expanded;
 const toggleBtn = $('schedUnscheduledToggleBtn');
 if (toggleBtn) {
  toggleBtn.setAttribute('aria-expanded', String(expanded));
  const toggleLbl = $('schedUnscheduledToggleLbl');
  if (toggleLbl) toggleLbl.textContent = t('미배정 업무 ' + items.length + '건', 'Unscheduled: ' + items.length);
  const toggleChev = $('schedUnscheduledToggleChev');
  if (toggleChev) toggleChev.textContent = expanded ? '▾' : '▸';
 }
 if (!items.length) {
  const empty = document.createElement('span');
  empty.className = 'sched-unscheduled-empty';
  empty.textContent = idx.status === 'loading'
   ? t('일정 연결 상태를 확인하는 중…', 'Checking linked schedules…')
   : t('일정이 없는 업무가 없습니다.', 'No unscheduled tasks.');
  list.appendChild(empty);
  return;
 }
 for (const task of items.slice(0, 80)) {
  const pill = document.createElement('button');
  pill.type = 'button';
  pill.className = 'sched-task-pill';
  pill.draggable = true;
  pill.dataset.taskId = String(task.id);
  pill.setAttribute('role', 'listitem');
  pill.setAttribute('aria-pressed', String(Number(st.selectedTimeblockTaskId) === Number(task.id)));
  pill.setAttribute('aria-label', t('업무 #' + task.id + ' 일정 만들기: ' + text(task.title), 'Create schedule for task #' + task.id + ': ' + text(task.title)));
  const title = document.createElement('span');
  title.className = 'sched-task-pill-title';
  title.textContent = '#' + task.id + ' ' + (text(task.title) || t('제목 없음', 'Untitled'));
  const meta = document.createElement('span');
  meta.className = 'sched-task-pill-meta';
  meta.textContent = task.priority === 'high' ? t('긴급', 'HIGH') : taskStatusLabel(task.status);
  pill.appendChild(title);
  pill.appendChild(meta);
  pill.addEventListener('click', () => {
   st.selectedTimeblockTaskId = Number(st.selectedTimeblockTaskId) === Number(task.id) ? null : Number(task.id);
   if (typeof renderUnscheduledTimeblockTray === 'function') renderUnscheduledTimeblockTray();
   if (st.selectedTimeblockTaskId) {
    if (typeof announceSr === 'function') announceSr(t('시간 칸을 선택하면 업무 #' + task.id + ' 일정을 만듭니다.', 'Choose a time slot to schedule task #' + task.id + '.'));
   }
  });
  pill.addEventListener('keydown', ev => {
   if (ev.key !== 'Enter' && ev.key !== ' ') return;
   ev.preventDefault();
   pill.click();
  });
  pill.addEventListener('dragstart', ev => {
   st.selectedTimeblockTaskId = Number(task.id);
   if (ev.dataTransfer) {
    ev.dataTransfer.effectAllowed = 'copy';
    ev.dataTransfer.setData('application/x-peers-task', String(task.id));
    ev.dataTransfer.setData('text/plain', String(task.id));
   }
  });
  list.appendChild(pill);
 }
}
function scheduleBotChoices() {
 const st = getScheduleState();
 const rows = Array.isArray(st.bots) && st.bots.length ? st.bots : botPeers();
 const out = [];
 const seen = new Set();
 for (const bot of rows) {
  const id = text(bot && bot.id).trim();
  if (!id || seen.has(id)) continue;
  seen.add(id);
  out.push({ id, name: text(bot.alias || bot.name || bot.id) || id, online: online(bot) || text(bot.status) === 'online' });
 }
 out.sort((a, b) => (Number(b.online) - Number(a.online)) || a.name.localeCompare(b.name));
 return out;
}
function renderBoardScheduleQuickSlots() {
 const box = $('boardScheduleQuickSlots');
 if (!box) return;
 box.replaceChildren();
 const now = new Date();
 now.setMinutes(0, 0, 0);
 now.setHours(now.getHours() + 1);
 for (let idx = 0; idx < 4; idx += 1) {
  const at = new Date(now.getTime() + idx * 3600000);
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'board-schedule-quick-slot';
  btn.dataset.slotIso = at.toISOString();
  btn.textContent = at.toLocaleTimeString(lang === 'en' ? 'en-US' : 'ko-KR', { hour: '2-digit', minute: '2-digit', hour12: false });
  btn.addEventListener('dragover', ev => {
   ev.preventDefault();
   if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'copy';
   btn.classList.add('is-drop-target');
  });
  btn.addEventListener('dragleave', () => btn.classList.remove('is-drop-target'));
  btn.addEventListener('drop', ev => {
   ev.preventDefault();
   btn.classList.remove('is-drop-target');
   const rawTask = ev.dataTransfer ? (ev.dataTransfer.getData('application/x-peers-task') || ev.dataTransfer.getData('text/plain')) : '';
   const botId = $('boardScheduleDropBot') ? $('boardScheduleDropBot').value : '';
   void createScheduleTimeblockFromTask(rawTask, botId, btn.dataset.slotIso);
  });
  btn.addEventListener('click', () => {
   const st = getScheduleState();
   const botId = $('boardScheduleDropBot') ? $('boardScheduleDropBot').value : '';
   if (st.selectedTimeblockTaskId) {
    void createScheduleTimeblockFromTask(st.selectedTimeblockTaskId, botId, btn.dataset.slotIso);
   }
  });
  box.appendChild(btn);
 }
}
function populateBoardScheduleDropStrip() {
 const select = $('boardScheduleDropBot');
 if (!select) return;
 const prev = select.value;
 select.replaceChildren();
 for (const bot of scheduleBotChoices()) {
  const opt = document.createElement('option');
  opt.value = bot.id;
  opt.textContent = bot.name + (bot.online ? '' : ' · offline');
  select.appendChild(opt);
 }
 if (prev && Array.from(select.options).some(opt => opt.value === prev)) select.value = prev;
 renderBoardScheduleQuickSlots();
}
function setBoardScheduleDropStripVisible(visible) {
 const strip = $('boardScheduleDropStrip');
 if (!strip) return;
 if (visible) populateBoardScheduleDropStrip();
 strip.hidden = !visible;
}
function handleTimeblockSlotActivate(botId, slotIso) {
 const st = getScheduleState();
 const taskId = Number(st.selectedTimeblockTaskId);
 if (!Number.isInteger(taskId) || taskId <= 0) return;
 st.selectedTimeblockTaskId = null;
 void createScheduleTimeblockFromTask(taskId, botId, slotIso);
}
function timeblockPayloadFromTask(task, botId, slotIso) {
 const title = text(task && task.title).trim() || t('업무 시간', 'Task timeblock');
 const desc = text(task && task.description).trim();
 return {
  bot_id: String(botId || ''),
  theme: t('업무', 'Task'),
  title: title.slice(0, 200),
  why: (desc || t('업무 #' + task.id + ' 집중 작업 시간을 확보합니다.', 'Reserve focused time for task #' + task.id + '.')).slice(0, 1000),
  details: desc ? desc.slice(0, 1000) : '',
  scheduled_at: new Date(Date.parse(slotIso)).toISOString(),
  duration_min: 60,
  status: 'pending',
  task_id: Number(task.id),
  source: 'dashboard-timeblock',
  created_by: 'human',
  updated_by: 'human',
  create_only: true,
  mutation_id: createTimeblockMutationId('timeblock-create'),
 };
}
function replaceScheduleRowInState(row) {
 if (!row || row.id == null) return;
 const st = getScheduleState();
 if (!Array.isArray(st.schedules)) st.schedules = [];
 const key = String(row.id);
 const idx = st.schedules.findIndex(item => String(item && item.id) === key);
 if (idx >= 0) {
  const existing = st.schedules[idx];
  const existingVersion = Number(existing && existing.version);
  const incomingVersion = Number(row.version);
  if (Number.isSafeInteger(existingVersion) && existingVersion > 0 && Number.isSafeInteger(incomingVersion) && incomingVersion > 0 && incomingVersion < existingVersion) return;
  st.schedules[idx] = row;
 } else st.schedules.push(row);
 if (typeof compareScheduleDisplayRows === 'function') st.schedules.sort(compareScheduleDisplayRows);
}
async function createScheduleTimeblockFromTask(rawTaskId, botId, slotIso) {
 const task = timeblockTaskById(rawTaskId);
 const bot = String(botId || '').trim();
 const startMs = Date.parse(slotIso);
 if (!task || !bot || !Number.isFinite(startMs)) {
  if (typeof showToast === 'function') showToast(t('업무, 봇, 시간을 확인해 주세요.', 'Check the task, bot, and time slot.'), 'warn');
  return null;
 }
 const payload = timeblockPayloadFromTask(task, bot, new Date(startMs).toISOString());
 const st = getScheduleState();
 const tempId = 'timeblock-temp-' + payload.mutation_id;
 const tempRow = {
  id: tempId,
  bot_id: payload.bot_id,
  theme: payload.theme,
  title: payload.title,
  why: payload.why,
  details: payload.details,
  scheduled_at: payload.scheduled_at,
  duration_min: payload.duration_min,
  status: payload.status,
  task_id: payload.task_id,
  source: payload.source,
  created_by: payload.created_by,
  updated_by: payload.updated_by,
  created_at: new Date().toISOString(),
  updated_at: new Date().toISOString(),
 };
 if (Array.isArray(st.schedules)) {
  st.schedules.push(tempRow);
  if (typeof compareScheduleDisplayRows === 'function') st.schedules.sort(compareScheduleDisplayRows);
  if (scheduleOpen) renderScheduleView();
 }
 try {
  const resp = await api('/api/schedules', { method: 'POST', body: JSON.stringify(payload) });
  const created = resp && resp.schedule && typeof resp.schedule === 'object' ? resp.schedule : null;
  if (!created) throw new Error(t('일정 응답이 올바르지 않습니다.', 'Invalid schedule response.'));
  if (typeof noteDeltaMutationEffect === 'function') noteDeltaMutationEffect(payload.mutation_id, 0);
  if (Array.isArray(st.schedules)) {
   st.schedules = st.schedules.filter(row => String(row && row.id) !== tempId && String(row && row.id) !== String(created.id));
   replaceScheduleRowInState(created);
  }
  if (typeof requestScheduleWindowReload === 'function') requestScheduleWindowReload('timeblock-created');
  if (scheduleOpen) renderScheduleView();
  if (typeof showToast === 'function') showToast(t('업무 #' + task.id + ' 타임블록을 만들었습니다.', 'Created a timeblock for task #' + task.id + '.'), 'success');
  return created;
 } catch (err) {
  if (Array.isArray(st.schedules)) st.schedules = st.schedules.filter(row => String(row && row.id) !== tempId);
  if (scheduleOpen) renderScheduleView();
  if (typeof showToast === 'function') showToast(err && err.message ? err.message : t('타임블록을 만들지 못했습니다.', 'Could not create the timeblock.'), 'warn');
  return null;
 }
}
function updateScheduleCardChamferGeometry(card, widthPx, heightPx) {
 if (!card || typeof card.querySelector !== 'function') return;
 const svg = card.querySelector('.sched-chamfer-svg');
 if (!svg) return;
 const cardW = Math.max(24, Number(widthPx) || 180);
 const cardH = Math.max(24, Number(heightPx) || 56);
 const c = 10, r = 7, pad = 0.75, gap = 3;
 const fmt = n => String(Math.round(n * 100) / 100);
 const d = [
  'M ' + fmt(pad + r) + ' ' + fmt(pad),
  'L ' + fmt(cardW - pad - c) + ' ' + fmt(pad),
  'L ' + fmt(cardW - pad) + ' ' + fmt(pad + c),
  'L ' + fmt(cardW - pad) + ' ' + fmt(cardH - pad - r),
  'Q ' + fmt(cardW - pad) + ' ' + fmt(cardH - pad) + ' ' + fmt(cardW - pad - r) + ' ' + fmt(cardH - pad),
  'L ' + fmt(pad + r) + ' ' + fmt(cardH - pad),
  'Q ' + fmt(pad) + ' ' + fmt(cardH - pad) + ' ' + fmt(pad) + ' ' + fmt(cardH - pad - r),
  'L ' + fmt(pad) + ' ' + fmt(pad + r),
  'Q ' + fmt(pad) + ' ' + fmt(pad) + ' ' + fmt(pad + r) + ' ' + fmt(pad),
  'Z',
 ].join(' ');
 const triPts = fmt(cardW - c + gap) + ',' + fmt(pad) + ' ' + fmt(cardW - pad) + ',' + fmt(pad) + ' ' + fmt(cardW - pad) + ',' + fmt(c - gap);
 svg.setAttribute('viewBox', '0 0 ' + fmt(cardW) + ' ' + fmt(cardH));
 for (const path of svg.querySelectorAll('path')) path.setAttribute('d', d);
 for (const poly of svg.querySelectorAll('polygon')) poly.setAttribute('points', triPts);
}
function formatScheduleTimeblockHm(ms) {
 const st = getScheduleState();
 try {
  return new Intl.DateTimeFormat(lang === 'en' ? 'en-US' : 'ko-KR', { timeZone: st.timezone || 'Asia/Seoul', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(ms));
 } catch {
  return new Date(ms).toISOString().slice(11, 16);
 }
}
function scheduleGestureItem(id) {
 const st = getScheduleState();
 return (Array.isArray(st.schedules) ? st.schedules : []).find(row => String(row && row.id) === String(id)) || null;
}
function scheduleRowAtClientY(clientY, fallbackRow) {
 const rows = Array.from(document.querySelectorAll('#schedGrid .sched-grid-row'));
 for (const row of rows) {
  const rect = row.getBoundingClientRect();
  if (clientY >= rect.top && clientY <= rect.bottom) return row;
 }
 return fallbackRow || null;
}
function upsertScheduleOperationOverlay(rowEl, leftPx, widthPx, label) {
 if (!rowEl) return null;
 let overlay = null;
 for (const node of rowEl.querySelectorAll('.sched-card-op-overlay')) {
  if (node.dataset && node.dataset.timeblockGesture === '1') overlay = node;
 }
 if (!overlay) {
  overlay = document.createElement('span');
  overlay.className = 'sched-card-op-overlay';
  overlay.dataset.timeblockGesture = '1';
  rowEl.appendChild(overlay);
 }
 overlay.style.left = Math.max(0, Math.round(leftPx || 0)) + 'px';
 overlay.style.width = Math.max(48, Math.round(widthPx || 48)) + 'px';
 overlay.textContent = label;
 return overlay;
}
function removeScheduleGestureOverlay() {
 for (const node of document.querySelectorAll('.sched-card-op-overlay[data-timeblock-gesture="1"]')) node.remove();
}
function clearScheduleGesturePreview(gesture) {
 const g = gesture || schedulePointerGesture;
 if (!g) return;
 if (g.card) {
  g.card.classList.remove('is-gesture-preview');
  g.card.style.transform = '';
  if (g.originalWidthPx) {
   g.card.style.width = Math.round(g.originalWidthPx) + 'px';
   updateScheduleCardChamferGeometry(g.card, g.originalWidthPx, g.originalHeightPx || 56);
  }
  const timeEl = g.card.querySelector('.sched-card-time');
  if (timeEl) timeEl.textContent = g.originalTimeLabel || timeEl.textContent;
 }
 removeScheduleGestureOverlay();
}
function cancelSchedulePointerGesture() {
 if (!schedulePointerGesture) return;
 const g = schedulePointerGesture;
 try { g.card.releasePointerCapture(g.pointerId); } catch {}
 clearScheduleGesturePreview(g);
 schedulePointerGesture = null;
 if (scheduleRenderDeferred) {
  scheduleRenderDeferred = false;
  if (scheduleOpen) renderScheduleView();
 }
}
function gestureScrollAdjustedDx(ev, g) {
 const scroller = $('schedTimelineScroll');
 const scrollNow = scroller ? Number(scroller.scrollLeft) || 0 : g.startScrollLeft;
 return ((Number(ev.clientX) || 0) - g.startClientX) + (scrollNow - g.startScrollLeft);
}
function updateScheduleGesturePreview(ev) {
 const g = schedulePointerGesture;
 if (!g || !ev || ev.pointerId !== g.pointerId) return;
 const dxRaw = (Number(ev.clientX) || 0) - g.startClientX;
 const dyRaw = (Number(ev.clientY) || 0) - g.startClientY;
 if (!g.active) {
  if (Math.max(Math.abs(dxRaw), Math.abs(dyRaw)) < 5) return;
  g.active = true;
  g.card.classList.add('is-gesture-preview');
  try { g.card.setPointerCapture(g.pointerId); } catch {}
 }
 const dx = gestureScrollAdjustedDx(ev, g);
 const minuteDelta = Math.round((dx / 3) / 15) * 15;
 const row = scheduleRowAtClientY(Number(ev.clientY) || 0, g.rowEl);
 const targetBot = row && row.getAttribute('data-bot-id') ? row.getAttribute('data-bot-id') : g.item.bot_id;
 g.targetBotId = targetBot;
 if (g.type === 'resize') {
  const duration = Math.max(15, Math.min(720, g.originalDurationMin + minuteDelta));
  g.nextDurationMin = duration;
  g.nextStartMs = g.originalStartMs;
  const width = Math.max(40, (duration / 60) * 180 - 6);
  g.card.style.width = Math.round(width) + 'px';
  updateScheduleCardChamferGeometry(g.card, width, g.originalHeightPx || 56);
  g.nextWidthPx = width;
 } else {
  g.nextDurationMin = g.originalDurationMin;
  g.nextStartMs = g.originalStartMs + minuteDelta * 60000;
  const originalRect = g.rowRect;
  const rowRect = row && typeof row.getBoundingClientRect === 'function' ? row.getBoundingClientRect() : originalRect;
  const dy = rowRect && originalRect ? rowRect.top - originalRect.top : 0;
  g.card.style.transform = 'translate(' + Math.round(dx) + 'px,' + Math.round(dy) + 'px)';
 }
 const timeEl = g.card.querySelector('.sched-card-time');
 if (timeEl) timeEl.textContent = formatScheduleTimeblockHm(g.nextStartMs);
 const meta = getScheduleState().lastGridMeta;
 let left = 8;
 if (meta && Number.isFinite(meta.rangeStartMs)) left = ((g.nextStartMs - meta.rangeStartMs) / 3600000) * 180;
 if (row) upsertScheduleOperationOverlay(row, left, ((g.nextDurationMin / 60) * 180) - 6, t('놓으면 저장', 'Release to save'));
 if (typeof ev.preventDefault === 'function') ev.preventDefault();
}
function finishSchedulePointerGesture(ev, cancelled) {
 const g = schedulePointerGesture;
 if (!g || (ev && ev.pointerId !== g.pointerId)) return;
 if (!g.active || cancelled) {
  cancelSchedulePointerGesture();
  return;
 }
 schedulePointerGesture = null;
 try { g.card.releasePointerCapture(g.pointerId); } catch {}
 const changed = g.nextStartMs !== g.originalStartMs || g.nextDurationMin !== g.originalDurationMin || String(g.targetBotId || g.item.bot_id) !== String(g.item.bot_id);
 if (!changed) {
  clearScheduleGesturePreview(g);
  if (scheduleRenderDeferred) {
   scheduleRenderDeferred = false;
   if (scheduleOpen) renderScheduleView();
  }
  return;
 }
 scheduleRenderDeferred = false;
 const st = getScheduleState();
 st.suppressScheduleClickUntil = Date.now() + 350;
 void commitScheduleGestureEdit(g);
}
async function commitScheduleGestureEdit(g) {
 const overlayRow = scheduleRowAtClientY(g.lastClientY || 0, g.rowEl) || g.rowEl;
 if (overlayRow) upsertScheduleOperationOverlay(overlayRow, 8, 120, t('저장 중…', 'Saving…'));
 const mutationId = createTimeblockMutationId('timeblock-edit');
 let expectedVersion = Number(g.item.version);
 if (!Number.isSafeInteger(expectedVersion) || expectedVersion <= 0) {
  try {
   const exact = await api('/api/schedules/' + encodeURIComponent(String(g.item.id)));
   expectedVersion = Number(exact && exact.schedule && exact.schedule.version);
  } catch {}
 }
 const payload = {
  scheduled_at: new Date(g.nextStartMs).toISOString(),
  duration_min: g.nextDurationMin,
  bot_id: String(g.targetBotId || g.item.bot_id),
  updated_by: 'human',
  mutation_id: mutationId,
 };
 if (Number.isSafeInteger(expectedVersion) && expectedVersion > 0) payload.expected_version = expectedVersion;
 try {
  const resp = await api('/api/schedules/' + encodeURIComponent(String(g.item.id)), { method: 'PATCH', body: JSON.stringify(payload) });
  if (typeof noteDeltaMutationEffect === 'function') noteDeltaMutationEffect(mutationId, 0);
  if (resp && resp.schedule) replaceScheduleRowInState(resp.schedule);
  removeScheduleGestureOverlay();
  if (scheduleOpen) renderScheduleView();
  if (typeof showToast === 'function') showToast(t('일정 시간을 조정했습니다.', 'Schedule time updated.'), 'success');
 } catch (err) {
  removeScheduleGestureOverlay();
  if (err && err.status === 409 && err.current && typeof err.current === 'object') {
   replaceScheduleRowInState(err.current);
   if (typeof showToast === 'function') showToast(t('다른 변경이 먼저 저장되어 최신 일정으로 맞췄습니다.', 'A newer edit won; refreshed to the latest schedule.'), 'warn');
  } else {
   const current = scheduleGestureItem(g.item.id);
   if (current && Number(current.version || 0) === Number(g.item.version || 0) && String(current.updated_at || '') === String(g.item.updated_at || '')) {
    replaceScheduleRowInState(g.item);
   } else if (current) {
    replaceScheduleRowInState(current);
   }
   if (typeof showToast === 'function') showToast(err && err.message ? err.message : t('일정 시간을 저장하지 못했습니다.', 'Could not save the schedule time.'), 'warn');
  }
  if (scheduleOpen) renderScheduleView();
 }
}
function wireScheduleTimeblockGestures() {
 document.addEventListener('pointerdown', ev => {
  if (!ev || (ev.button != null && ev.button !== 0)) return;
  const grip = ev.target && typeof ev.target.closest === 'function' ? ev.target.closest('.sched-card-move-grip, .sched-card-resize-grip') : null;
  if (!grip) return;
  const card = grip.closest('.sched-card');
  if (!card || !card.getAttribute('data-schedule-id')) return;
  const st = getScheduleState();
  if (st.viewMode !== 'day') return;
  const item = scheduleGestureItem(card.getAttribute('data-schedule-id'));
  if (!item || String(item.id || '').startsWith('series:') || String(item.id || '').startsWith('timeblock-temp-')) return;
  const startMs = Date.parse(item.scheduled_at);
  if (!Number.isFinite(startMs)) return;
  cancelSchedulePointerGesture();
  const liveCard = card.isConnected ? card : Array.from(document.querySelectorAll('#schedGrid .sched-card')).find(el => el.getAttribute('data-schedule-id') === String(item.id));
  if (!liveCard) return;
  const rowEl = liveCard.closest('.sched-grid-row');
  const rect = liveCard.getBoundingClientRect();
  const scroller = $('schedTimelineScroll');
  const timeEl = liveCard.querySelector('.sched-card-time');
  schedulePointerGesture = {
   type: grip.hasAttribute('data-resize') ? 'resize' : 'move',
   pointerId: ev.pointerId,
   card: liveCard,
   rowEl,
   rowRect: rowEl && typeof rowEl.getBoundingClientRect === 'function' ? rowEl.getBoundingClientRect() : null,
   item: {...item},
   originalStartMs: startMs,
   originalDurationMin: Math.max(15, Number(item.duration_min) || 60),
   nextStartMs: startMs,
   nextDurationMin: Math.max(15, Number(item.duration_min) || 60),
   targetBotId: String(item.bot_id || ''),
   startClientX: Number(ev.clientX) || 0,
   startClientY: Number(ev.clientY) || 0,
   lastClientY: Number(ev.clientY) || 0,
   startScrollLeft: scroller ? Number(scroller.scrollLeft) || 0 : 0,
   originalWidthPx: rect && rect.width ? rect.width : parseFloat(card.style.width) || 180,
   originalHeightPx: rect && rect.height ? rect.height : parseFloat(card.style.height) || 56,
   originalTimeLabel: timeEl ? timeEl.textContent : '',
   active: false,
  };
 });
 document.addEventListener('pointermove', ev => {
  if (!schedulePointerGesture || ev.pointerId !== schedulePointerGesture.pointerId) return;
  schedulePointerGesture.lastClientY = Number(ev.clientY) || 0;
  updateScheduleGesturePreview(ev);
 }, { passive: false });
 document.addEventListener('pointerup', ev => finishSchedulePointerGesture(ev, false));
 document.addEventListener('pointercancel', ev => finishSchedulePointerGesture(ev, true));
 window.addEventListener('blur', () => cancelSchedulePointerGesture());
 document.addEventListener('keydown', ev => {
  if (ev.key === 'Escape' && schedulePointerGesture) {
   ev.preventDefault();
   cancelSchedulePointerGesture();
  }
 }, true);
}

function renderScheduleView() {
 if (typeof schedulePointerGesture !== 'undefined' && schedulePointerGesture) {
  scheduleRenderDeferred = true;
  return;
 }
 const scheduleSpaceEl = $('scheduleSpace');
 const activeScheduleEl = typeof document !== 'undefined' ? document.activeElement : null;
 const scheduleActiveSelect = activeScheduleEl && String(activeScheduleEl.tagName || '').toUpperCase() === 'SELECT' && scheduleSpaceEl && typeof scheduleSpaceEl.contains === 'function' && scheduleSpaceEl.contains(activeScheduleEl) ? activeScheduleEl : null;
 const scheduleSelectDeferState = globalThis.__scheduleSelectRenderDefer || (globalThis.__scheduleSelectRenderDefer = {});
 if (scheduleActiveSelect && !scheduleSelectDeferState.flushing) {
  scheduleRenderDeferred = true;
  const deferTarget = scheduleSpaceEl || scheduleActiveSelect;
  if (!scheduleSelectDeferState.bound && deferTarget && typeof deferTarget.addEventListener === 'function') {
   const flushScheduleSelectDefer = ev => {
    scheduleSelectDeferState.bound = false;
    if (typeof deferTarget.removeEventListener === 'function') {
     deferTarget.removeEventListener('change', flushScheduleSelectDefer);
     deferTarget.removeEventListener('focusout', flushScheduleSelectDefer);
    }
    if (!scheduleRenderDeferred) return;
    const run = () => {
     if (!scheduleRenderDeferred) return;
     scheduleRenderDeferred = false;
     scheduleSelectDeferState.flushing = !ev || ev.type !== 'focusout';
     try { if (scheduleOpen) renderScheduleView(); } finally { scheduleSelectDeferState.flushing = false; }
    };
    if (ev && ev.type === 'focusout' && typeof setTimeout === 'function') setTimeout(run, 0);
    else run();
   };
   scheduleSelectDeferState.bound = true;
   deferTarget.addEventListener('change', flushScheduleSelectDefer, { once: true });
   deferTarget.addEventListener('focusout', flushScheduleSelectDefer, { once: true });
  }
  return;
 }
 const st = getScheduleState();
 updateScheduleToolbarUi();
 if (typeof renderUnscheduledTimeblockTray === 'function') renderUnscheduledTimeblockTray();
 const filteredItems = filterScheduleItems(st.schedules, {
  status: st.statusFilter,
  theme: st.themeFilter,
  query: st.searchQuery,
  bot_id: st.botFilter,
 });
 const routeVisibleBots = st.botFilter
  ? (Array.isArray(st.bots) ? st.bots.filter(bot => String(bot && bot.id) === String(st.botFilter)) : [])
  : st.bots;
 const timelineScroll = $('schedTimelineScroll');
 const nowLine = $('schedNowLine');
 const agendaRail = $('schedAgendaRail');
 const agendaView = $('schedAgendaView');
 const askHubbotSyncPrompt = '허브봇, 현재 진행 중인 업무와 대화 맥락을 바탕으로 봇별 일정표를 정리하고 누락된 일정을 등록해 주세요.';
 let meta;
 if (st.viewMode === 'agenda') {
  if (timelineScroll) timelineScroll.hidden = true;
  if (nowLine) nowLine.hidden = true;
  if (agendaRail) agendaRail.hidden = false;
  if (agendaView) agendaView.hidden = false;
  const railSchedules = filterScheduleItems(st.schedules, {
   status: st.statusFilter,
   theme: st.themeFilter,
   query: st.searchQuery,
  });
  const computeAgendaWindowEndMs = () => {
   if (typeof scheduleQueryWindow === 'function') {
    const qWin = scheduleQueryWindow(st.timezone);
    const parsed = qWin && qWin.to ? Date.parse(qWin.to) : NaN;
    if (Number.isFinite(parsed)) return parsed;
   }
   const tz = st.timezone || 'Asia/Seoul';
   const baseMs = st.anchorDate instanceof Date ? st.anchorDate.getTime() : (Date.parse(st.anchorDate) || Date.now());
   const partsOf = ms => {
    try {
     const parts = new Intl.DateTimeFormat('en-CA', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23' }).formatToParts(new Date(ms));
     const m = {};
     for (const p of parts) if (p.type !== 'literal') m[p.type] = Number(p.value);
     return { year: m.year || 2026, month: m.month || 1, day: m.day || 1, hour: m.hour || 0, minute: m.minute || 0, second: m.second || 0 };
    } catch {
     const d = new Date(ms);
     return { year: d.getUTCFullYear(), month: d.getUTCMonth() + 1, day: d.getUTCDate(), hour: d.getUTCHours(), minute: d.getUTCMinutes(), second: d.getUTCSeconds() };
    }
   };
   const p = partsOf(baseMs);
   const nextEndDay = new Date(Date.UTC(p.year, p.month - 1, p.day + 2));
   const guess = Date.UTC(nextEndDay.getUTCFullYear(), nextEndDay.getUTCMonth(), nextEndDay.getUTCDate(), 0, 0, 0, 0);
   const p1 = partsOf(guess);
   const s1 = guess - (Date.UTC(p1.year, p1.month - 1, p1.day, p1.hour, p1.minute, p1.second, 0) - guess);
   const p2 = partsOf(s1);
   return s1 - (Date.UTC(p2.year, p2.month - 1, p2.day, p2.hour, p2.minute, p2.second, 0) - guess);
  };
  const windowEndMs = computeAgendaWindowEndMs();
  const primaryIds = new Set();
  for (const row of (Array.isArray(st.schedules) ? st.schedules : [])) {
   if (row && row.id != null) primaryIds.add(String(row.id));
  }
  const statusFilterNorm = String(st.statusFilter || 'all').trim().toLowerCase() || 'all';
  const filteredUpcoming = filterScheduleItems(Array.isArray(st.upcomingSchedules) ? st.upcomingSchedules : [], {
   status: statusFilterNorm === 'all' ? '' : statusFilterNorm,
   theme: st.themeFilter,
   query: st.searchQuery,
   bot_id: st.botFilter,
  });
  const seenUpcomingIds = new Set();
  const upcomingItems = filteredUpcoming
   .filter(item => {
    if (!item || typeof item !== 'object') return false;
    const itemId = item.id != null ? String(item.id) : '';
    if (itemId && (primaryIds.has(itemId) || seenUpcomingIds.has(itemId))) return false;
    const startMs = Date.parse(item.scheduled_at);
    if (!Number.isFinite(startMs) || (Number.isFinite(windowEndMs) && startMs < windowEndMs)) return false;
    const itemStatus = String(item.status || 'pending').trim().toLowerCase();
    if (statusFilterNorm === 'all' && itemStatus === 'done') return false;
    if (itemId) seenUpcomingIds.add(itemId);
    return true;
   })
   .sort((a, b) => (Date.parse(a.scheduled_at) - Date.parse(b.scheduled_at)) || String(a.id == null ? '' : a.id).localeCompare(String(b.id == null ? '' : b.id)));
  meta = renderScheduleAgendaList(
   agendaView || $('scheduleSpace'),
   {
    schedules: filteredItems,
    upcomingSchedules: upcomingItems,
    bots: routeVisibleBots,
    allBots: st.bots,
    railSchedules,
    timezone: st.timezone,
   },
   {
    anchorDate: st.anchorDate,
    selectedId: st.selectedId,
    tz: st.timezone,
    isComplete: st.isComplete,
    botFilter: st.botFilter,
    activeBotsOnly: st.activeBotsOnly,
   },
   {
    onSelect: (item, btn) => {
     openScheduleInspector(item, btn);
    },
    onBotFilterChange: nextBotId => {
     if (typeof cancelSchedulePointerGesture === 'function') cancelSchedulePointerGesture();
     st.botFilter = nextBotId || '';
     const botSel = $('schedBotFilter');
     if (botSel) {
      try { botSel.value = st.botFilter; } catch {}
      const botOpts = (botSel.options && botSel.options.length)
       ? Array.from(botSel.options)
       : (typeof botSel.querySelectorAll === 'function' ? Array.from(botSel.querySelectorAll('option')) : []);
      for (const opt of botOpts) {
       const optVal = opt.getAttribute('value') != null ? opt.getAttribute('value') : String(opt.value || '');
       if (String(optVal) !== String(st.botFilter) && opt.selected) opt.selected = false;
      }
      for (const opt of botOpts) {
       const optVal = opt.getAttribute('value') != null ? opt.getAttribute('value') : String(opt.value || '');
       if (String(optVal) === String(st.botFilter)) opt.selected = true;
      }
     }
     if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');
     renderScheduleView();
    },
    onEmptyFill: () => openHubBotWithSchedulePrompt(askHubbotSyncPrompt),
    onEmptyAdd: () => openScheduleEditDialog(null),
   }
  );
 } else {
  if (agendaRail) agendaRail.hidden = true;
  if (agendaView) agendaView.hidden = true;
  if (timelineScroll) timelineScroll.hidden = false;
  meta = renderScheduleTimelineGrid(
   $('scheduleSpace'),
   {
    schedules: filteredItems,
    bots: routeVisibleBots,
    timezone: st.timezone,
   },
   {
    viewMode: st.viewMode,
    anchorDate: st.anchorDate,
    selectedId: st.selectedId,
    activeBotsOnly: st.activeBotsOnly,
    tz: st.timezone,
    isComplete: st.isComplete,
   },
   {
    onSelect: (item, btn) => {
     if (st.panHandler && st.panHandler.isClickSuppressed()) return;
     if (Date.now() < (Number(st.suppressScheduleClickUntil) || 0)) return;
     openScheduleInspector(item, btn);
    },
    onSlotDblClick: (botId, slotIso) => {
     if (st.panHandler && st.panHandler.isClickSuppressed()) return;
     if (Date.now() < (Number(st.suppressScheduleClickUntil) || 0)) return;
     openScheduleEditDialog(null, { bot_id: botId, scheduled_at: slotIso });
    },
    onSlotActivate: (botId, slotIso) => {
     if (st.panHandler && st.panHandler.isClickSuppressed()) return;
     handleTimeblockSlotActivate(botId, slotIso);
    },
    onTaskDrop: (botId, slotIso, rawTaskId) => {
     void createScheduleTimeblockFromTask(rawTaskId, botId, slotIso);
    },
   }
  );
 }
 st.lastGridMeta = meta;
 updateScheduleActiveBotsToggle(meta);
 if (st.inspectorOpen && st.selectedId) {
  const fresh = [...(st.schedules || []), ...(st.upcomingSchedules || [])].find(s => String(s.id) === String(st.selectedId));
  if (fresh) {
   renderScheduleInspectorContent(
    fresh,
    st.bots,
    st.timezone,
    buildScheduleInspectorCallbacks(Boolean($('schedDeferForm') && !$('schedDeferForm').hidden))
   );
  }
 }
}

function isVirtualSeriesSchedule(item) {
 if (!item || typeof item !== 'object') return false;
 return item.virtual === true || item.calendar_only === true || String(item.id || '').startsWith('series:');
}

function seriesOccurrenceKeyParts(item) {
 const raw = String(item && (item.occurrence_key || item.id) || '');
 const match = /^series:(\d+):(.+)$/.exec(raw);
 if (!match) return null;
 return { series_id: Number(match[1]), original_occurrence_utc: String(item.original_occurrence_utc || match[2]) };
}

function scheduleDisplaySortValue(item) {
 const ms = Date.parse(String(item && item.scheduled_at || ''));
 return Number.isFinite(ms) ? ms : 0;
}

function compareScheduleDisplayRows(a, b) {
 const timeDiff = scheduleDisplaySortValue(a) - scheduleDisplaySortValue(b);
 if (timeDiff) return timeDiff;
 const aVirtual = isVirtualSeriesSchedule(a) ? 1 : 0;
 const bVirtual = isVirtualSeriesSchedule(b) ? 1 : 0;
 if (aVirtual !== bVirtual) return aVirtual - bVirtual;
 if (!aVirtual) return (Number(a && a.id) || 0) - (Number(b && b.id) || 0);
 return String((a && (a.occurrence_key || a.id)) || '').localeCompare(String((b && (b.occurrence_key || b.id)) || ''));
}

function mergeSeriesWindowIntoScheduleDisplay(realRows, firstResp) {
 const rows = Array.isArray(realRows) ? realRows.slice() : [];
 const counts = { ...(firstResp && firstResp.counts && typeof firstResp.counts === 'object' ? firstResp.counts : {}) };
 const themes = new Set(Array.isArray(firstResp && firstResp.themes) ? firstResp.themes.map(String) : []);
 const sidecar = firstResp && firstResp.series_window && typeof firstResp.series_window === 'object' ? firstResp.series_window : null;
 if (!sidecar) {
  return { schedules: rows.sort(compareScheduleDisplayRows), counts, themes: Array.from(themes).sort() };
 }
 if (!Array.isArray(sidecar.occurrences) || !sidecar.counts || typeof sidecar.counts !== 'object' || !Array.isArray(sidecar.themes)) {
  throw new Error('series window payload invalid');
 }
 const seenReal = new Set();
 const seenVirtual = new Set();
 const merged = [];
 for (const row of rows) {
  const id = Number(row && row.id);
  const key = Number.isInteger(id) ? ('real:' + id) : ('real-row:' + merged.length);
  if (seenReal.has(key)) throw new Error('duplicate real schedule row in merged window');
  seenReal.add(key);
  merged.push(row);
 }
 for (const row of sidecar.occurrences) {
  if (!row || row.virtual !== true || !String(row.occurrence_key || row.id || '').startsWith('series:')) {
   throw new Error('series window occurrence shape invalid');
  }
  const key = String(row.occurrence_key || row.id);
  if (seenVirtual.has(key)) throw new Error('duplicate virtual series occurrence');
  seenVirtual.add(key);
  merged.push(row);
 }
 for (const key of ['total','pending','done','hold','deferred']) {
  const base = Number(counts[key]) || 0;
  const extra = Number(sidecar.counts[key]) || 0;
  counts[key] = base + extra;
 }
 const mergedTotalRaw = counts.total != null && counts.total !== '' ? Number(counts.total) : NaN;
 counts.all = Number.isFinite(mergedTotalRaw)
  ? mergedTotalRaw
  : ((Number(counts.pending) || 0) + (Number(counts.done) || 0) + (Number(counts.hold) || 0) + (Number(counts.deferred) || 0));
 for (const theme of sidecar.themes) themes.add(String(theme));
 merged.sort(compareScheduleDisplayRows);
 return { schedules: merged, counts, themes: Array.from(themes).sort() };
}

function requestScheduleWindowReload(reason) {
 const st = getScheduleState();
 if (!scheduleOpen) return;
 if (st.loading) {
  st.reloadQueued = true;
  st.reloadQueuedReason = String(reason || 'schedule-window');
  return;
 }
 void loadSchedules({ silent: true });
}

async function loadSchedules(opts = {}) {
 const st = getScheduleState();
 const statusKeyOf = value => String(value || 'all').trim().toLowerCase() || 'all';
 const reqStatus = statusKeyOf(st.statusFilter);
 st.loading = true;
 st.isComplete = false;
 st.loadRequestGen = (Number(st.loadRequestGen) || 0) + 1;
 const gen = st.loadRequestGen;
 if (scheduleOpen) renderScheduleView();
 try {
  const drainWindow = async win => {
   const allRows = [];
   const collected = new Set();
   let firstResp = null;
   let expectedCount = NaN;
   let cursor = null;
   let hasMore = true;
   let pages = 0;
   while (hasMore && pages < 200) {
    pages += 1;
    const qs = new URLSearchParams({ from: win.from, to: win.to, paginate: '1', limit: '500' });
    if (!cursor) qs.set('include_series', '1');
    if (reqStatus !== 'all') qs.set('status', reqStatus);
    if (cursor) {
     qs.set('after_scheduled_at', cursor.after_scheduled_at);
     qs.set('after_id', String(cursor.after_id));
    }
    const resp = await api('/api/schedules?' + qs.toString());
    if (st.loadRequestGen !== gen || statusKeyOf(st.statusFilter) !== reqStatus) return null;
    if (!resp || resp.ok === false || !Array.isArray(resp.schedules)) throw new Error('schedule window response invalid');
    if (typeof resp.has_more !== 'boolean') throw new Error('schedule window has_more invalid');
    if (firstResp && resp.series_window) throw new Error('series sidecar leaked into continuation page');
    if (!firstResp) firstResp = resp;
    const pageRelevantCount = reqStatus !== 'all' ? Number(resp.counts && resp.counts[reqStatus]) : Number(resp.counts && resp.counts.total);
    if (!Number.isFinite(pageRelevantCount)) throw new Error('schedule window count invalid');
    if (!Number.isFinite(expectedCount)) expectedCount = pageRelevantCount;
    else if (pageRelevantCount !== expectedCount) throw new Error('schedule window count drift');
    allRows.push(...resp.schedules);
    for (const row of resp.schedules) {
     const scheduleId = Number(row && row.id);
     if (Number.isInteger(scheduleId) && scheduleId > 0) {
      if (collected.has(scheduleId)) throw new Error('schedule window duplicate row id');
      collected.add(scheduleId);
     }
    }
    hasMore = resp.has_more;
    cursor = resp.next_cursor && typeof resp.next_cursor === 'object' ? resp.next_cursor : null;
    if (hasMore && (!cursor || !cursor.after_scheduled_at || !Number.isInteger(Number(cursor.after_id)) || Number(cursor.after_id) <= 0)) {
     throw new Error('schedule window cursor invalid');
    }
   }
   if (hasMore) throw new Error('schedule window pagination limit exceeded');
   return { allRows, firstResp, collected, expectedCount };
  };
  let windowTz = st.timezone || 'Asia/Seoul';
  let win = scheduleQueryWindow(windowTz);
  let tzRetried = false;
  let drained = null;
  for (;;) {
   drained = await drainWindow(win);
   if (!drained || st.loadRequestGen !== gen || statusKeyOf(st.statusFilter) !== reqStatus) return;
   const responseTz = drained.firstResp && typeof drained.firstResp.timezone === 'string' && drained.firstResp.timezone.trim()
    ? drained.firstResp.timezone
    : '';
   if (responseTz && responseTz !== windowTz) {
    if (!tzRetried) {
     tzRetried = true;
     windowTz = responseTz;
     win = scheduleQueryWindow(responseTz);
     continue;
    }
    throw new Error('schedule window timezone mismatch after retry');
   }
   break;
  }
  const resp = drained.firstResp || { ok: true, schedules: [], bots: [], counts: null, themes: [] };
  const counts = resp.counts && typeof resp.counts === 'object' ? resp.counts : null;
  if (!counts) throw new Error('schedule window counts invalid');
  if (st.loadRequestGen !== gen || statusKeyOf(st.statusFilter) !== reqStatus) return;
  const expectedWindowCount = reqStatus !== 'all' ? Number(counts[reqStatus]) : Number(counts.total);
  if (!Number.isInteger(expectedWindowCount) || expectedWindowCount < 0 || drained.collected.size !== expectedWindowCount) {
   throw new Error('schedule window row count mismatch');
  }
  st.timezone = resp.timezone || windowTz || st.timezone || 'Asia/Seoul';
  // The series sidecar exists only when the hub supports include_series=1; older hubs
  // (and series-free responses) take the exact legacy passthrough, so the merge helper
  // is only referenced when a series window is actually present.
  const mergedWindow = resp.series_window && typeof resp.series_window === 'object'
   ? mergeSeriesWindowIntoScheduleDisplay(drained.allRows, resp)
   : {
    schedules: drained.allRows,
    counts,
    themes: Array.isArray(resp.themes) ? resp.themes.map(String) : [],
   };
  st.schedules = mergedWindow.schedules;
  st.bots = Array.isArray(resp.bots) ? resp.bots : [];
  st.counts = mergedWindow.counts;
  st.themes = mergedWindow.themes;
  st.isComplete = true;
  updateSchedulePendingBadge(st.counts.pending);
  if (scheduleOpen) {
   renderScheduleView();
   const scroller = $('schedTimelineScroll');
   if (opts && Number.isFinite(opts.preserveScrollTo) && scroller) {
    setScheduleScrollLeft(scroller, opts.preserveScrollTo);
    updateScheduleRangeLabelFromScroll(scroller);
   } else if (!st.didAutoScrollDay) {
    st.didAutoScrollDay = true;
    requestAnimationFrame(autoScrollScheduleDayView);
   }
  }
  if (scheduleOpen && st.viewMode === 'agenda' && typeof loadUpcomingSchedules === 'function') void loadUpcomingSchedules(win, gen);
 } catch (err) {
  if (st.loadRequestGen === gen) {
   st.isComplete = false;
   if (scheduleOpen) renderScheduleView();
  }
  if (!opts.silent && typeof showToast === 'function') {
   showToast(t('일정을 불러오지 못했습니다: ', 'Failed to load schedules: ') + String(err && err.message ? err.message : err), 'error');
  }
 } finally {
  if (st.loadRequestGen === gen) {
   st.loading = false;
   if (st.reloadQueued) {
    st.reloadQueued = false;
    st.reloadQueuedReason = '';
    setTimeout(() => { if (scheduleOpen) void loadSchedules({ silent: true }); }, 0);
   }
  }
 }
}

async function loadUpcomingSchedules(win, gen) {
 const st = getScheduleState();
 const fromMs = win && win.to ? Date.parse(win.to) : NaN;
 if (!Number.isFinite(fromMs)) {
  if (gen === st.loadRequestGen) st.upcomingSchedules = [];
  return;
 }
 const fromIso = String(win.to);
 const toIso = new Date(fromMs + 30 * 86400000).toISOString();
 try {
  const resp = await api('/api/schedules?from=' + encodeURIComponent(fromIso) + '&to=' + encodeURIComponent(toIso) + '&limit=100');
  if (gen !== st.loadRequestGen) return;
  st.upcomingSchedules = (resp && resp.ok !== false && Array.isArray(resp.schedules)) ? resp.schedules : [];
 } catch {
  if (gen !== st.loadRequestGen) return;
  st.upcomingSchedules = [];
 }
 if (scheduleOpen && st.viewMode === 'agenda') renderScheduleView();
}

function jumpScheduleToToday() {
 cancelSchedulePointerGesture();
 const st = getScheduleState();
 st.anchorDate = new Date();
 st.didAutoScrollDay = false;
 if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule'); void loadSchedules();
}

function setScheduleMode(open, pushUrl = true) {
 const st = getScheduleState();
 const next = Boolean(open);
 if (next && boardOpen && typeof setBoardMode === 'function') {
  setBoardMode(false, false);
 }
 scheduleOpen = next;
 cancelSchedulePointerGesture();
 if (!scheduleOpen) scheduleRenderDeferred = false;
 if (scheduleOpen && typeof closeExecDetailWorkspace === 'function' && typeof execDetailState !== 'undefined' && execDetailState && execDetailState.open) {
  closeExecDetailWorkspace({ restoreHome: false, syncHistory: 'none', restoreFocus: false, skipSurfaceSync: true });
 }
 document.body.classList.toggle('schedule-mode', scheduleOpen);
 if (typeof syncHomeSurfaceNav === 'function') syncHomeSurfaceNav();
 const space = $('scheduleSpace');
 if (space) space.classList.toggle('hidden', !scheduleOpen);
 const btn = $('toggleSchedule');
 if (btn) {
  btn.setAttribute('aria-pressed', String(scheduleOpen));
  const lbl = scheduleOpen ? t('토폴로지로 돌아가기', 'Back to Topology') : t('봇 일정표 열기', 'Open Bot Schedule');
  btn.setAttribute('aria-label', lbl);
  btn.title = lbl;
 }
 if (pushUrl) {
  if (typeof writeWorkspaceRouteHash === 'function') {
   if (scheduleOpen) writeWorkspaceRouteHash('schedule', { push: true });
   else writeWorkspaceRouteHash('schedule', { clear: true, push: true });
  } else if (typeof history !== 'undefined' && history.replaceState) {
   try {
    if (scheduleOpen && location.hash !== '#schedule') {
     history.replaceState(null, '', location.pathname + location.search + '#schedule');
    } else if (!scheduleOpen && location.hash === '#schedule') {
     history.replaceState(null, '', location.pathname + location.search);
    }
   } catch {}
  }
 }
 if (scheduleOpen) {
  if (!st.userPickedView && typeof window !== 'undefined' && window.innerWidth <= 760) {
   st.viewMode = 'agenda';
  }
  st.didAutoScrollDay = false;
  renderScheduleView();
  void loadSchedules();
  void refreshSharedStates();
  if (!st.nowTimer) {
   st.nowTimer = setInterval(() => {
    if (!scheduleOpen) return;
    if (st.panHandler && st.panHandler.isDragging()) return;
    renderScheduleView();
   }, 60000);
  }
 } else {
  closeScheduleInspector(false);
  if (st.nowTimer) {
   clearInterval(st.nowTimer);
   st.nowTimer = null;
  }
  if (!boardOpen) {
   requestAnimationFrame(() => {
    if (atFit && topologyBounds) { camera = fitCameraForBounds(topologyBounds, topologySize); fitRefWidth = camera.w; applyCamera(); }
    else renderTopology();
   });
  }
 }
}

function onScheduleSnapshotUpdate(snap) {
 const st = getScheduleState();
 if (typeof boardTopicColorSig === 'function') {
  const csig = boardTopicColorSig();
  if (csig !== st.lastTopicColorSig) {
   st.lastTopicColorSig = csig;
   if (scheduleOpen) renderScheduleView();
  }
 }
 const summary = snap && snap.schedules_summary && typeof snap.schedules_summary === 'object' ? snap.schedules_summary : null;
 if (!summary) return;
 updateSchedulePendingBadge(summary.pending);
 const sig = [
  summary.total,
  summary.pending,
  summary.done,
  summary.hold,
  summary.deferred,
  summary.updated_at || summary.latest_updated_at || '',
 ].join('|');
 if (typeof syncTaskScheduleIndex === 'function') void syncTaskScheduleIndex(summary);
 if (sig !== st.lastSummarySig) {
  st.lastSummarySig = sig;
  if (scheduleOpen) void loadSchedules({ silent: true });
 }
}

function wireScheduleDashboard() {
 const st = getScheduleState();
 if (typeof wireScheduleTimeblockGestures === 'function') wireScheduleTimeblockGestures();
 const toggleBtn = $('toggleSchedule');
 if (toggleBtn) toggleBtn.addEventListener('click', () => setScheduleMode(!scheduleOpen));
 const backBtn = $('schedBackBtn');
 if (backBtn) {
  backBtn.addEventListener('click', () => {
   cancelSchedulePointerGesture();
   setScheduleMode(false);
   if (typeof setBoardMode === 'function') setBoardMode(false);
  });
 }
 for (const navBtn of document.querySelectorAll('#schedBoardViewSwitcher [data-sched-nav]')) {
  navBtn.addEventListener('click', () => {
   const navTarget = navBtn.getAttribute('data-sched-nav') || 'schedule';
   cancelSchedulePointerGesture();
   if (navTarget === 'schedule') {
    if (!scheduleOpen) setScheduleMode(true);
    return;
   }
   if (navTarget !== 'board' && navTarget !== 'list') return;
   setScheduleMode(false);
   if (typeof setBoardMode === 'function') setBoardMode(true);
   if (typeof setBoardViewMode === 'function') setBoardViewMode(navTarget);
  });
 }
 if ($('schedPrevBtn')) {
  $('schedPrevBtn').addEventListener('click', () => {
   cancelSchedulePointerGesture();
   const deltaDays = st.viewMode === 'week' ? -7 : -1;
   st.anchorDate = new Date(st.anchorDate.getTime() + deltaDays * 86400000);
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');   void loadSchedules();
  });
 }
 if ($('schedNextBtn')) {
  $('schedNextBtn').addEventListener('click', () => {
   cancelSchedulePointerGesture();
   const deltaDays = st.viewMode === 'week' ? 7 : 1;
   st.anchorDate = new Date(st.anchorDate.getTime() + deltaDays * 86400000);
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');   void loadSchedules();
  });
 }
 if ($('schedTodayBtn')) $('schedTodayBtn').addEventListener('click', () => jumpScheduleToToday());
 if ($('schedViewDayBtn')) {
  $('schedViewDayBtn').addEventListener('click', () => {
   cancelSchedulePointerGesture();
   st.userPickedView = true;
   st.viewMode = 'day';
   st.didAutoScrollDay = false;
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');   void loadSchedules();
  });
 }
 if ($('schedViewWeekBtn')) {
  $('schedViewWeekBtn').addEventListener('click', () => {
   cancelSchedulePointerGesture();
   st.userPickedView = true;
   st.viewMode = 'week';
   st.didAutoScrollDay = false;
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');   void loadSchedules();
  });
 }
 if ($('schedViewAgendaBtn')) {
  $('schedViewAgendaBtn').addEventListener('click', () => {
   cancelSchedulePointerGesture();
   st.userPickedView = true;
   st.viewMode = 'agenda';
   st.didAutoScrollDay = false;
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');   void loadSchedules();
  });
 }
 if ($('schedActiveBotsToggle')) {
  $('schedActiveBotsToggle').addEventListener('click', () => {
   cancelSchedulePointerGesture();
   st.activeBotsOnly = !st.activeBotsOnly;
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');   renderScheduleView();
  });
 }
 const scroller = $('schedTimelineScroll');
 if (scroller) {
  const scheduleEdgeCheck = () => {
   if (st.edgeShiftTimer) clearTimeout(st.edgeShiftTimer);
   st.edgeShiftTimer = setTimeout(() => {
    st.edgeShiftTimer = null;
    void maybeShiftScheduleEdge(scroller);
   }, 180);
  };
  st.panHandler = createSchedulePanHandler(scroller, {
   isInteractiveTarget: target => Boolean(target && typeof target.closest === 'function' && target.closest('.sched-card, [data-resize], input, textarea, select, option')),
   onPanEnd: () => {
    updateScheduleRangeLabelFromScroll(scroller);
    scheduleEdgeCheck();
   },
  });
  scroller.addEventListener('scroll', () => {
   if (st.scrollLabelTimer) clearTimeout(st.scrollLabelTimer);
   st.scrollLabelTimer = setTimeout(() => {
    st.scrollLabelTimer = null;
    updateScheduleRangeLabelFromScroll(scroller);
   }, 90);
   if (!st.isProgrammaticScroll) scheduleEdgeCheck();
  }, { passive: true });
 }
 for (const chip of document.querySelectorAll('.sched-filter-chip[data-sched-status-filter]')) {
  chip.addEventListener('click', () => {
   if (typeof cancelSchedulePointerGesture === 'function') cancelSchedulePointerGesture();
   st.statusFilter = chip.getAttribute('data-sched-status-filter') || 'all';
   st.isComplete = false;
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');   renderScheduleView();
   void loadSchedules({ silent: false });
  });
 }
 if ($('schedBotFilter')) {
  $('schedBotFilter').addEventListener('change', () => {
   cancelSchedulePointerGesture();
   st.botFilter = $('schedBotFilter').value || '';
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');   renderScheduleView();
  });
 }
 if ($('schedThemeFilter')) {
  $('schedThemeFilter').addEventListener('change', () => {
   cancelSchedulePointerGesture();
   st.themeFilter = $('schedThemeFilter').value || '';
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');   renderScheduleView();
  });
 }
 if ($('schedSearchInput')) {
  const applySchedSearch = () => {
   st.searchQuery = $('schedSearchInput').value || '';
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');   renderScheduleView();
  };
  const schedSearchDebounce = typeof createDebouncedInputHandler === 'function' ? createDebouncedInputHandler(applySchedSearch, 120) : { trigger: applySchedSearch, flush() {}, cancel() {} };
  $('schedSearchInput').addEventListener('input', () => {
   cancelSchedulePointerGesture();
   schedSearchDebounce.trigger(!$('schedSearchInput').value);
  });
  $('schedSearchInput').addEventListener('keydown', event => {
   if (event.key === 'Enter' || event.key === 'Escape') schedSearchDebounce.flush();
  });
 }
 st.mobileFilterToggle = wireScheduleMobileFilterToggle($('scheduleSpace'), $('schedMobileFilterBtn'), st);
 if ($('schedCopyLinkBtn')) $('schedCopyLinkBtn').addEventListener('click', () => { void copyWorkspaceShareLink('schedule', $('schedCopyLinkBtn')); });
 if ($('schedAddBtn')) $('schedAddBtn').addEventListener('click', () => openScheduleEditDialog(null));
 if ($('schedEmptyAddBtn')) $('schedEmptyAddBtn').addEventListener('click', () => openScheduleEditDialog(null));
 const askHubbotSyncPrompt = '허브봇, 현재 진행 중인 업무와 대화 맥락을 바탕으로 봇별 일정표를 정리하고 누락된 일정을 등록해 주세요.';
 if ($('schedAskHubbotBtn')) $('schedAskHubbotBtn').addEventListener('click', () => openHubBotWithSchedulePrompt(askHubbotSyncPrompt));
 if ($('schedEmptyFillBtn')) $('schedEmptyFillBtn').addEventListener('click', () => openHubBotWithSchedulePrompt(askHubbotSyncPrompt));
 if ($('schedInspCloseBtn')) $('schedInspCloseBtn').addEventListener('click', () => closeScheduleInspector(true));
 if ($('scheduleInspectorBackdrop')) $('scheduleInspectorBackdrop').addEventListener('click', () => closeScheduleInspector(true));
 if ($('scheduleInspectorDrawer')) {
  $('scheduleInspectorDrawer').addEventListener('keydown', ev => {
   if (ev.key !== 'Tab' || $('scheduleInspectorDrawer').hidden) return;
   const focusables = [...$('scheduleInspectorDrawer').querySelectorAll('button:not([disabled]), input:not([disabled]):not([type="hidden"]), textarea:not([disabled]), select:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])')]
    .filter(node => !node.hidden && !(typeof node.closest === 'function' && node.closest('[hidden]')));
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
 }
 if ($('schedEditCloseBtn')) $('schedEditCloseBtn').addEventListener('click', () => { if ($('scheduleEditDialog') && $('scheduleEditDialog').open) $('scheduleEditDialog').close(); });
 if ($('schedEditCancelBtn')) $('schedEditCancelBtn').addEventListener('click', () => { if ($('scheduleEditDialog') && $('scheduleEditDialog').open) $('scheduleEditDialog').close(); });
 if ($('schedEditStatus')) $('schedEditStatus').addEventListener('change', syncScheduleEditDeferField);
 if ($('schedEditRecurring')) $('schedEditRecurring').addEventListener('change', () => syncScheduleRecurrenceFields());
 if ($('schedSeriesKind')) $('schedSeriesKind').addEventListener('change', () => syncScheduleRecurrenceFields());
 if ($('schedEditForm')) {
  $('schedEditForm').addEventListener('submit', async event => {
   event.preventDefault();
   const errEl = $('schedEditError');
   const formEl = $('schedEditForm');
   const linkedTaskId = formEl && formEl.dataset ? String(formEl.dataset.taskId || '').trim() : '';
   const draft = {
    bot_id: $('schedEditBot') ? $('schedEditBot').value : '',
    theme: $('schedEditTheme') ? $('schedEditTheme').value : '',
    title: $('schedEditTitleInput') ? $('schedEditTitleInput').value : '',
    why: $('schedEditWhy') ? $('schedEditWhy').value : '',
    scheduled_at: $('schedEditScheduledAt') ? $('schedEditScheduledAt').value : '',
    duration_min: $('schedEditDuration') ? $('schedEditDuration').value : '60',
    status: $('schedEditStatus') ? $('schedEditStatus').value : 'pending',
    defer_reason: $('schedEditDeferReason') ? $('schedEditDeferReason').value : '',
    details: $('schedEditDetails') ? $('schedEditDetails').value : '',
    ...(linkedTaskId ? { task_id: linkedTaskId } : {}),
   };
   const check = validateScheduleDraft(draft, st.bots);
   if (!check.ok) {
    if (errEl) {
     errEl.textContent = check.errors[0] || t('입력 값을 확인해 주세요.', 'Please check the form fields.');
     errEl.hidden = false;
    }
    return;
   }
   if (errEl) { errEl.hidden = true; errEl.textContent = ''; }
   const submitBtn = $('schedEditSubmitBtn');
   if (submitBtn) submitBtn.disabled = true;
   try {
    const seriesRuleId = Number(st.editingSeriesId) || 0;
    const occurrenceEdit = st.editingSeriesOccurrence && typeof st.editingSeriesOccurrence === 'object' ? st.editingSeriesOccurrence : null;
    const wantsSeriesCreate = !st.editingId && !seriesRuleId && !occurrenceEdit && Boolean($('schedEditRecurring') && $('schedEditRecurring').checked);
    if (seriesRuleId || wantsSeriesCreate) {
     const seriesCheck = validateScheduleSeriesFormPayload();
     if (!seriesCheck.ok) throw new Error(seriesCheck.error || t('반복 규칙을 확인해 주세요.', 'Please check the recurrence rule.'));
     const basePayload = scheduleSeriesBasePayload();
     const baseError = validateScheduleSeriesBase(basePayload);
     if (baseError) throw new Error(baseError);
     const payload = { ...basePayload, ...seriesCheck.payload, updated_by: 'human' };
     await api(
      seriesRuleId ? ('/api/schedule-series/' + encodeURIComponent(String(seriesRuleId))) : '/api/schedule-series',
      { method: seriesRuleId ? 'PATCH' : 'POST', body: JSON.stringify(payload) }
     );
     if ($('scheduleEditDialog') && $('scheduleEditDialog').open) $('scheduleEditDialog').close();
     if (typeof showToast === 'function') showToast(seriesRuleId ? t('반복 규칙을 수정했습니다.', 'Recurrence rule updated.') : t('반복 일정을 만들었습니다.', 'Recurring series created.'), 'success');
     await loadSchedules({ silent: true });
     return;
    }
    if (occurrenceEdit) {
     const exceptionPayload = {
      action: 'override',
      original_occurrence_utc: occurrenceEdit.original_occurrence_utc,
      override_scheduled_at: check.normalized.scheduled_at,
      override_duration_min: check.normalized.duration_min,
      override_title: check.normalized.title,
      override_why: check.normalized.why,
      override_status: check.normalized.status,
      created_by: 'human',
     };
     await api('/api/schedule-series/' + encodeURIComponent(String(occurrenceEdit.series_id)) + '/exceptions', {
      method: 'POST',
      body: JSON.stringify(exceptionPayload),
     });
     if ($('scheduleEditDialog') && $('scheduleEditDialog').open) $('scheduleEditDialog').close();
     if (typeof showToast === 'function') showToast(t('이 발생만 조정했습니다.', 'Occurrence adjusted.'), 'success');
     await loadSchedules({ silent: true });
     return;
    }
    const isEdit = Boolean(st.editingId);
    const resp = await api(
     isEdit ? ('/api/schedules/' + encodeURIComponent(st.editingId)) : '/api/schedules',
     {
      method: isEdit ? 'PATCH' : 'POST',
      body: JSON.stringify(check.normalized),
     }
    );
    if ($('scheduleEditDialog') && $('scheduleEditDialog').open) $('scheduleEditDialog').close();
    if (typeof showToast === 'function') showToast(isEdit ? t('일정을 수정했습니다.', 'Schedule updated.') : t('일정을 추가했습니다.', 'Schedule created.'), 'success');
    await loadSchedules({ silent: true });
    if (resp && resp.schedule && st.inspectorOpen) openScheduleInspector(resp.schedule);
   } catch (err) {
    if (errEl) {
     errEl.textContent = String(err && err.message ? err.message : err);
     errEl.hidden = false;
    }
   } finally {
    if (submitBtn) submitBtn.disabled = false;
   }
  });
 }
 document.addEventListener('keydown', event => {
  if (event.key !== 'Escape' && event.key !== 'Esc') return;
  if (!st.inspectorOpen) return;
  if ($('scheduleEditDialog') && $('scheduleEditDialog').open) return;
  if ($('messengerDialog') && $('messengerDialog').open) return;
  event.preventDefault();
  closeScheduleInspector(true);
 });
 window.addEventListener('hashchange', () => { void dispatchWorkspaceRoute('hashchange'); });
 window.addEventListener('popstate', () => { void dispatchWorkspaceRoute('popstate'); });
}
wireScheduleDashboard();
void dispatchWorkspaceRoute('boot');
var schedLedgerState;
function getSchedLedgerState() {
 if (!schedLedgerState) schedLedgerState = { filter: 'active', expanded: null };
 return schedLedgerState;
}
function schedLedgerExpanded() {
 const state = getSchedLedgerState();
 if (state.expanded !== null) return state.expanded;
 try { const saved = localStorage.getItem('schedLedgerExpanded'); if (saved !== null) return saved === '1'; } catch {}
 if (typeof window !== 'undefined' && window.innerWidth <= 760) return false;
 return typeof getUiMode === 'function' ? getUiMode() === 'advanced' : false;
}
function renderSchedLedgerStrip() {
 const state = getSchedLedgerState();
 const list = $('schedLedgerList'), count = $('schedLedgerCount'), ceoBadge = $('schedLedgerCeoBadge'), toggle = $('schedLedgerToggleBtn');
 if (!list || typeof sharedStatesState === 'undefined') return;
 const heading = $('schedLedgerTitle'); if (heading) heading.textContent = t('확정 결정 · 공용 진척','Decisions · Shared progress');
 const addButton = $('schedLedgerAddBtn'); if (addButton) addButton.textContent = t('+ 기록','+ Record');
 const ledgerForm = $('schedLedgerForm');
 const filters = document.querySelector('.sched-ledger-filters'); if (filters) filters.setAttribute('aria-label', t('공유 진척 필터','Shared progress filters'));
 if (ledgerForm) {
  const names = [['주제','Topic'],['상태','Status'],['요약','Summary'],['다음 행동','Next action'],['CEO 결정 필요','CEO decision needed'],['일정 시각','Schedule time']];
  ledgerForm.querySelectorAll('label').forEach((label,index) => { const pair = names[index], node = label.firstChild; if (pair && node && node.nodeType === 3) node.textContent = t(pair[0],pair[1]); });
  const ceoLabel = $('schedLedgerCeoLabel'); if (ceoLabel) ceoLabel.textContent = t('CEO 결정 필요','CEO decision needed');
  const botLabel = $('schedLedgerBotLabel'); if (botLabel) botLabel.textContent = t('담당 봇','Bot');
  const botSelect = ledgerForm.elements.namedItem('bot_id');
  if (botSelect) {
   const selectedBot = String(botSelect.value || '');
   const filterBot = String(($('schedBotFilter') && $('schedBotFilter').value) || '');
   botSelect.replaceChildren();
   const hubOption = document.createElement('option'); hubOption.value = ''; hubOption.textContent = t('허브/공통','Hub (general)'); botSelect.appendChild(hubOption);
   for (const bot of (getScheduleState().bots || [])) {
    if (!bot || !bot.id) continue;
    const option = document.createElement('option'); option.value = String(bot.id); option.textContent = typeof peerLabel === 'function' ? peerLabel(bot) : String(bot.alias || bot.id); botSelect.appendChild(option);
   }
   const available = [...botSelect.options].some(option => option.value === selectedBot);
   botSelect.value = available && selectedBot ? selectedBot : (filterBot && [...botSelect.options].some(option => option.value === filterBot) ? filterBot : '');
  }
  const statuses = [['in_progress','진행중','In Progress'],['decided','확정','Decided'],['blocked','막힘','Blocked'],['done','완료','Done'],['dropped','중단','Dropped']];
  for (const [value, ko, en] of statuses) { const option = ledgerForm.querySelector('option[value="' + value + '"]'); if (option) option.textContent = t(ko,en); }
  const submit = $('schedLedgerSubmitBtn'); if (submit) submit.textContent = t('저장','Save');
  const topic = ledgerForm.elements.namedItem('topic'), summary = ledgerForm.elements.namedItem('summary'), next = ledgerForm.elements.namedItem('next_action');
  if (topic) topic.placeholder = t('주제','Topic'); if (summary) summary.placeholder = t('배경과 현재 상황','Context and current status'); if (next) next.placeholder = t('다음 행동 (선택)','Next action (optional)');
 }
 const all = Array.isArray(sharedStatesState.rows) ? sharedStatesState.rows : [];
 const active = all.filter(row => row && !['done','dropped'].includes(String(row.status)));
 if (count) count.textContent = String(active.length);
 const ceoCount = all.filter(row => row && row.needs_ceo_decision).length;
 if (ceoBadge) { ceoBadge.hidden = ceoCount < 1; ceoBadge.textContent = t('CEO 결정 ' + ceoCount, 'CEO decision ' + ceoCount); }
 const expanded = schedLedgerExpanded();
 list.hidden = !expanded;
 const strip = $('schedLedgerStrip');
 if (strip) strip.classList.toggle('is-collapsed', !expanded);
 const form = $('schedLedgerForm');
 if (!expanded && form) form.hidden = true;
 if (toggle) { toggle.setAttribute('aria-expanded', String(expanded)); toggle.textContent = expanded ? t('접기','Collapse') : t('펼치기','Expand'); }
 for (const button of document.querySelectorAll('[data-sched-ledger-filter]')) {
  const id = button.getAttribute('data-sched-ledger-filter');
  const labels = {active:['진행·확정','Active'],in_progress:['진행중','In progress'],decided:['확정','Decided'],blocked:['막힘','Blocked'],ceo:['CEO결정','CEO decisions'],done:['완료','Done'],all:['전체','All']};
  const pair = labels[id]; if (pair) button.textContent = t(pair[0], pair[1]);
  button.setAttribute('aria-pressed', String(state.filter === id));
 }
 list.replaceChildren();
 const rows = all.filter(row => {
  const status = String(row.status || '');
  if (state.filter === 'active') return !['done','dropped'].includes(status);
  if (state.filter === 'ceo') return Boolean(row.needs_ceo_decision);
  if (state.filter === 'all') return true;
  return status === state.filter;
 });
 for (const row of rows) {
  const card = document.createElement('article'); card.className = 'sched-ledger-card';
  const top = document.createElement('div'); top.className = 'sched-ledger-card-top';
  const statusLabels = {in_progress:['진행중','In progress'],decided:['확정','Decided'],blocked:['막힘','Blocked'],done:['완료','Done'],dropped:['중단','Dropped']};
  const pair = statusLabels[row.status] || [String(row.status || ''),String(row.status || '')];
  const badge = document.createElement('span'); badge.textContent = t(pair[0],pair[1]); top.append(badge);
  const bot = document.createElement('span'); bot.textContent = String(row.bot_alias || row.bot_id || t('공용','Shared')); top.append(bot);
  if (row.needs_ceo_decision) { const ceo = document.createElement('span'); ceo.textContent = t('CEO 결정','CEO decision'); ceo.className = 'sched-ledger-ceo-badge'; top.append(ceo); }
  card.append(top);
  const title = document.createElement('h3'); title.textContent = String(row.topic || ''); card.append(title);
  const summary = document.createElement('p'); summary.className = 'summary'; summary.textContent = String(row.summary || ''); card.append(summary);
  if (row.next_action) { const next = document.createElement('p'); next.textContent = t('다음: ','Next: ') + String(row.next_action); card.append(next); }
  const meta = document.createElement('div'); meta.className = 'sched-ledger-card-meta';
  const stamp = String(row.updated_at || row.created_at || ''); const parsed = new Date(stamp); const time = document.createElement('time');
  if (stamp && Number.isFinite(parsed.getTime())) { time.dateTime = parsed.toISOString(); time.textContent = parsed.toLocaleString(lang === 'en' ? 'en-US' : 'ko-KR', {timeZone:'Asia/Seoul',month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'}); }
  meta.append(time);
  if (row.schedule_id != null) { const chip = document.createElement('button'); chip.type = 'button'; chip.textContent = t('#일정 ','#Sched ') + String(row.schedule_id); chip.addEventListener('click', () => void openSchedLedgerSchedule(row.schedule_id, chip)); meta.append(chip); }
  card.append(meta); list.append(card);
 }
}
async function openSchedLedgerSchedule(id, chipBtn) {
 if (!scheduleOpen) setScheduleMode(true, false);
 const st = getScheduleState();
 const local = (st.schedules || []).find(schedule => String(schedule.id) === String(id));
 if (local) {
  const selector = '.sched-card[data-schedule-id="' + CSS.escape(String(id)) + '"], .sched-agenda-card[data-schedule-id="' + CSS.escape(String(id)) + '"]';
  const card = document.querySelector(selector); if (card) card.scrollIntoView({block:'center',inline:'center'});
  openScheduleInspector(local, chipBtn); return;
 }
 try {
  const resp = await api('/api/schedules/' + encodeURIComponent(String(id)));
  if (!resp || !resp.schedule) throw new Error('Schedule not found');
  upsertScheduleRouteRow(resp.schedule);
  const date = Date.parse(resp.schedule.scheduled_at); if (Number.isFinite(date)) st.anchorDate = new Date(date);
  openScheduleInspector(resp.schedule, chipBtn);
  await loadSchedules({ silent: true });
 } catch (error) { showToast(t('일정을 열지 못했습니다.','Could not open schedule.'), 'error'); }
}
function wireSchedLedgerStrip() {
 const add = $('schedLedgerAddBtn'), toggle = $('schedLedgerToggleBtn'), form = $('schedLedgerForm');
 if (add) add.addEventListener('click', () => { const state = getSchedLedgerState(); if (!schedLedgerExpanded()) { state.expanded = true; try { localStorage.setItem('schedLedgerExpanded','1'); } catch {} renderSchedLedgerStrip(); } if (form) { form.hidden = !form.hidden; if (!form.hidden) { renderSchedLedgerStrip(); form.elements.namedItem('topic').focus(); } } });
 if (toggle) toggle.addEventListener('click', () => { const state = getSchedLedgerState(); state.expanded = !schedLedgerExpanded(); try { localStorage.setItem('schedLedgerExpanded', state.expanded ? '1' : '0'); } catch {} renderSchedLedgerStrip(); });
 for (const button of document.querySelectorAll('[data-sched-ledger-filter]')) button.addEventListener('click', () => { getSchedLedgerState().filter = button.getAttribute('data-sched-ledger-filter') || 'active'; renderSchedLedgerStrip(); });
 if (form) form.addEventListener('submit', async event => {
  event.preventDefault(); const values = new FormData(form); const payload = {topic:String(values.get('topic') || '').trim(),status:String(values.get('status') || 'in_progress'),summary:String(values.get('summary') || '').trim(),next_action:String(values.get('next_action') || '').trim() || null,needs_ceo_decision:values.get('needs_ceo_decision') === 'on'};
  const scheduledAt = String(values.get('scheduled_at') || '');
  let botId = String(form.elements.bot_id?.value || '').trim();
  if (scheduledAt && !botId) { const workerOption = [...form.elements.bot_id.options].find(option => String(option.value || '').trim()); if (workerOption) botId = String(workerOption.value).trim(); }
  if (botId) payload.bot_id = botId;
  if (scheduledAt) payload.scheduled_at = new Date(scheduledAt).toISOString();
  const errorNode = form.querySelector('.sched-ledger-error'); if (errorNode) errorNode.textContent = '';
  try { await api('/api/shared-states', {method:'POST',body:JSON.stringify(payload)}); form.reset(); form.hidden = true; await Promise.all([refreshSharedStates(),loadSchedules({silent:true})]); }
  catch (error) { if (errorNode) errorNode.textContent = t('기록을 저장하지 못했습니다.','Could not save record.'); }
 });
}
function wireSchedUnscheduledTrayToggle() {
 const btn = $('schedUnscheduledToggleBtn');
 if (!btn) return;
 btn.addEventListener('click', () => {
  schedUnscheduledTrayOpenOverride = !schedUnscheduledTrayExpanded();
  renderUnscheduledTimeblockTray();
 });
}
wireSchedLedgerStrip();
wireSchedUnscheduledTrayToggle();
applyStaticLang();
// --- Bot Schedule Timeline Dashboard (end) ---
