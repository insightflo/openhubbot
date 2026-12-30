// --- Bot Schedule Timeline Dashboard (start) ---
function packScheduleLanes(items, opts) {
 if (!Array.isArray(items) || !items.length) return [];
 const cfg = opts && typeof opts === 'object' ? opts : {};
 const minVisualMin = Math.max(0, Number(cfg.minVisualMin) || 0);
 const byBot = new Map();
 for (const raw of items) {
  if (!raw || typeof raw !== 'object') continue;
  const botKey = String(raw.bot_id == null ? '' : raw.bot_id);
  if (!byBot.has(botKey)) byBot.set(botKey, []);
  byBot.get(botKey).push(raw);
 }
 const out = [];
 for (const list of byBot.values()) {
  const prepared = list.map((raw, idx) => {
   const parsed = Date.parse(raw.scheduled_at);
   const startMs = Number.isFinite(parsed) ? parsed : 0;
   const dur = Number(raw.duration_min);
   const durationMin = Number.isFinite(dur) && dur >= 15 ? Math.min(1440, Math.round(dur)) : 60;
   const endMs = startMs + durationMin * 60000;
   const visualEndMs = startMs + Math.max(durationMin, minVisualMin) * 60000;
   return { raw, idx, startMs, endMs, visualEndMs, durationMin };
  });
  prepared.sort((a, b) => (a.startMs - b.startMs) || (a.endMs - b.endMs) || String(a.raw.id || '').localeCompare(String(b.raw.id || '')) || (a.idx - b.idx));
  const laneEnds = [];
  const placed = [];
  for (const entry of prepared) {
   let assigned = -1;
   for (let i = 0; i < laneEnds.length; i += 1) {
    if (laneEnds[i] <= entry.startMs) {
     assigned = i;
     break;
    }
   }
   if (assigned < 0) {
    assigned = laneEnds.length;
    laneEnds.push(entry.visualEndMs);
   } else {
    laneEnds[assigned] = entry.visualEndMs;
   }
   placed.push({ entry, lane: assigned });
  }
  const laneCount = Math.max(1, laneEnds.length);
  for (const p of placed) {
   out.push({
    ...p.entry.raw,
    startMs: p.entry.startMs,
    endMs: p.entry.endMs,
    duration_min: p.entry.durationMin,
    lane: p.lane,
    laneCount,
   });
  }
 }
 return out;
}

function filterScheduleItems(items, opts) {
 if (!Array.isArray(items) || !items.length) return [];
 const cfg = opts && typeof opts === 'object' ? opts : {};
 const statusFilter = String(cfg.status || 'all').trim().toLowerCase();
 const themeFilter = String(cfg.theme || '').trim();
 const botFilter = String(cfg.bot_id || '').trim();
 const query = String(cfg.query || '').trim().toLowerCase();
 return items.filter(item => {
  if (!item || typeof item !== 'object') return false;
  const st = String(item.status || 'pending').trim().toLowerCase();
  if (statusFilter && statusFilter !== 'all' && st !== statusFilter) return false;
  if (themeFilter && String(item.theme || '').trim() !== themeFilter) return false;
  if (botFilter && String(item.bot_id || '').trim() !== botFilter) return false;
  if (query) {
   const haystack = [
    item.title,
    item.theme,
    item.why,
    item.details,
    item.defer_reason,
    item.bot_id,
   ].map(v => String(v == null ? '' : v).toLowerCase()).join('\n');
   if (!haystack.includes(query)) return false;
  }
  return true;
 });
}

function computeBotScheduleLoad(filteredRawSchedules, rangeStartMs, rangeEndMs) {
 const startBound = Number(rangeStartMs);
 const endBound = Number(rangeEndMs);
 const emptyTotals = () => ({ doneMin: 0, scheduledMin: 0, totalMin: 0, overlapMin: 0, conflictCount: 0 });
 const result = { byBot: {}, overall: emptyTotals() };
 if (!Array.isArray(filteredRawSchedules) || !Number.isFinite(startBound) || !Number.isFinite(endBound) || endBound <= startBound) return result;
 const entries = new Map();
 const ensureBot = key => {
  if (!entries.has(key)) entries.set(key, { doneMs: 0, scheduledMs: 0, events: [] });
  return entries.get(key);
 };
 for (const item of filteredRawSchedules) {
  if (!item || typeof item !== 'object') continue;
  const startMs = Date.parse(item.scheduled_at);
  const durationMin = Number(item.duration_min);
  if (!Number.isFinite(startMs) || !Number.isFinite(durationMin) || durationMin <= 0) continue;
  const rawEndMs = startMs + durationMin * 60000;
  const clipStartMs = Math.max(startMs, startBound);
  const clipEndMs = Math.min(rawEndMs, endBound);
  if (!Number.isFinite(clipEndMs) || clipEndMs <= clipStartMs) continue;
  const botKey = String(item.bot_id == null ? '' : item.bot_id);
  const entry = ensureBot(botKey);
  const status = String(item.status || 'pending').trim().toLowerCase();
  const clippedMs = clipEndMs - clipStartMs;
  if (status === 'done') entry.doneMs += clippedMs;
  else if (status === 'pending' || status === 'hold' || status === 'deferred') entry.scheduledMs += clippedMs;
  if (status !== 'deferred') {
   entry.events.push({ atMs: clipStartMs, delta: 1 });
   entry.events.push({ atMs: clipEndMs, delta: -1 });
  }
 }
 for (const [botKey, entry] of entries.entries()) {
  entry.events.sort((a, b) => (a.atMs - b.atMs) || (a.delta - b.delta));
  let activeCount = 0;
  let conflictCount = 0;
  let overlapMs = 0;
  let prevMs = null;
  let i = 0;
  while (i < entry.events.length) {
   const atMs = entry.events[i].atMs;
   if (prevMs !== null && activeCount >= 2 && atMs > prevMs) overlapMs += atMs - prevMs;
   let endCount = 0;
   while (i < entry.events.length && entry.events[i].atMs === atMs && entry.events[i].delta < 0) {
    endCount += 1;
    i += 1;
   }
   activeCount = Math.max(0, activeCount - endCount);
   while (i < entry.events.length && entry.events[i].atMs === atMs && entry.events[i].delta > 0) {
    conflictCount += activeCount;
    activeCount += 1;
    i += 1;
   }
   prevMs = atMs;
  }
  const doneMin = entry.doneMs / 60000;
  const scheduledMin = entry.scheduledMs / 60000;
  const botTotals = {
   doneMin,
   scheduledMin,
   totalMin: doneMin + scheduledMin,
   overlapMin: Math.round(overlapMs / 60000),
   conflictCount,
  };
  result.byBot[botKey] = botTotals;
  result.overall.doneMin += botTotals.doneMin;
  result.overall.scheduledMin += botTotals.scheduledMin;
  result.overall.totalMin += botTotals.totalMin;
  result.overall.overlapMin += botTotals.overlapMin;
  result.overall.conflictCount += botTotals.conflictCount;
 }
 return result;
}

function computeTaskScheduleChip(task, linkedSchedules, indexStatus, nowMs, isKo) {
 if (!task || typeof task !== 'object') return null;
 const taskStatus = String(task.status || '').trim().toLowerCase();
 if (taskStatus === 'done' || taskStatus === 'cancelled') return null;
 if (indexStatus !== 'ready') return null;
 const taskId = Number(task.id);
 const now = Number.isFinite(Number(nowMs)) ? Number(nowMs) : Date.now();
 const active = (Array.isArray(linkedSchedules) ? linkedSchedules : []).filter(item => {
  if (!item || typeof item !== 'object') return false;
  if (Number(item.task_id) !== taskId) return false;
  return String(item.status || 'pending').trim().toLowerCase() !== 'done';
 });
 if (!active.length) {
  return { kind: 'unscheduled', label_ko: '일정 미배정', label_en: 'Unscheduled' };
 }
 const withTimes = active.map(item => {
  const startMs = Date.parse(item.scheduled_at);
  const durationMin = Number.isFinite(Number(item.duration_min)) && Number(item.duration_min) > 0 ? Number(item.duration_min) : 60;
  return { item, startMs, durationMin, endMs: startMs + durationMin * 60000 };
 }).filter(entry => Number.isFinite(entry.startMs));
 if (!withTimes.length) {
  return { kind: 'unscheduled', label_ko: '일정 미배정', label_en: 'Unscheduled' };
 }
 const pending = withTimes.filter(entry => String(entry.item.status || 'pending').trim().toLowerCase() === 'pending');
 const pool = pending.length ? pending : withTimes;
 const upcoming = pool.filter(entry => entry.endMs >= now).sort((a, b) => (a.startMs - b.startMs) || (Number(a.item.id) - Number(b.item.id)));
 const overduePool = pool.filter(entry => entry.endMs < now).sort((a, b) => (b.endMs - a.endMs) || (Number(b.item.id) - Number(a.item.id)));
 const chosen = upcoming[0] || overduePool[0];
 if (!chosen) {
  return { kind: 'unscheduled', label_ko: '일정 미배정', label_en: 'Unscheduled' };
 }
 const item = chosen.item;
 const overdue = chosen.endMs < now;
 const date = new Date(chosen.startMs);
 const nowDate = new Date(now);
 const pad = n => String(n).padStart(2, '0');
 const hm = pad(date.getHours()) + ':' + pad(date.getMinutes());
 const startDay = new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
 const nowDay = new Date(nowDate.getFullYear(), nowDate.getMonth(), nowDate.getDate()).getTime();
 const dayDelta = Math.round((startDay - nowDay) / 86400000);
 let labelKo;
 let labelEn;
 if (overdue) {
  labelKo = '기한 지남 ' + hm;
  labelEn = 'Overdue ' + hm;
 } else if (dayDelta === 0) {
  labelKo = '오늘 ' + hm;
  labelEn = 'Today ' + hm;
 } else if (dayDelta === 1) {
  labelKo = '내일 ' + hm;
  labelEn = 'Tomorrow ' + hm;
 } else {
  labelKo = pad(date.getMonth() + 1) + '/' + pad(date.getDate()) + ' ' + hm;
  labelEn = pad(date.getMonth() + 1) + '/' + pad(date.getDate()) + ' ' + hm;
 }
 return {
  kind: 'scheduled',
  schedule: item,
  scheduleId: item.id,
  scheduledAt: item.scheduled_at,
  durationMin: chosen.durationMin,
  status: String(item.status || 'pending'),
  overdue,
  label_ko: labelKo,
  label_en: labelEn,
 };
}

function validateScheduleDraft(draft, bots) {
 const src = draft && typeof draft === 'object' ? draft : {};
 const _t = typeof t === 'function' ? t : (ko) => ko;
 const errors = [];
 const fieldErrors = {};
 const addErr = (field, msg) => {
  errors.push(msg);
  if (!fieldErrors[field]) fieldErrors[field] = msg;
 };
 const botId = String(src.bot_id == null ? '' : src.bot_id).trim();
 const botList = Array.isArray(bots) ? bots.filter(b => b && b.id != null) : [];
 if (!botId) {
  addErr('bot_id', _t('담당 봇을 선택해 주세요.', 'Please choose an assigned bot.'));
 } else if (botList.length > 0 && !botList.some(b => String(b.id) === botId)) {
  addErr('bot_id', _t('유효한 담당 봇을 선택해 주세요.', 'Please choose a valid assignable bot.'));
 }
 const theme = String(src.theme == null ? '' : src.theme).trim();
 if (!theme) {
  addErr('theme', _t('메인 주제를 입력해 주세요.', 'Please enter a main theme.'));
 } else if (theme.length > 120) {
  addErr('theme', _t('메인 주제는 120자 이하로 입력해 주세요.', 'Main theme must be 120 characters or fewer.'));
 }
 const title = String(src.title == null ? '' : src.title).trim();
 if (!title) {
  addErr('title', _t('할 일 제목을 입력해 주세요.', 'Please enter a schedule title.'));
 } else if (title.length > 160) {
  addErr('title', _t('할 일 제목은 160자 이하로 입력해 주세요.', 'Title must be 160 characters or fewer.'));
 }
 const why = String(src.why == null ? '' : src.why).trim();
 if (!why) {
  addErr('why', _t('왜 하는지(배경/목적)를 반드시 입력해 주세요.', 'Please explain why this schedule is needed.'));
 } else if (why.length > 1200) {
  addErr('why', _t('배경/목적은 1200자 이하로 입력해 주세요.', 'Why must be 1200 characters or fewer.'));
 }
 const rawScheduledAt = String(src.scheduled_at == null ? '' : src.scheduled_at).trim();
 const parsedMs = rawScheduledAt ? Date.parse(rawScheduledAt) : NaN;
 let normalizedIso = '';
 if (!rawScheduledAt || !Number.isFinite(parsedMs)) {
  addErr('scheduled_at', _t('올바른 예정 시각을 입력해 주세요.', 'Please enter a valid scheduled time.'));
 } else {
  normalizedIso = new Date(parsedMs).toISOString();
 }
 let durationMin = 60;
 if (src.duration_min !== undefined && src.duration_min !== null && String(src.duration_min).trim() !== '') {
  const numDur = Number(src.duration_min);
  if (!Number.isFinite(numDur) || !Number.isInteger(numDur) || numDur < 15 || numDur > 1440) {
   addErr('duration_min', _t('소요 시간은 15분~1440분 사이의 정수로 입력해 주세요.', 'Duration must be an integer between 15 and 1440 minutes.'));
  } else {
   durationMin = numDur;
  }
 }
 const allowedStatuses = ['pending', 'done', 'hold', 'deferred'];
 const statusRaw = String(src.status == null || src.status === '' ? 'pending' : src.status).trim().toLowerCase();
 const status = allowedStatuses.includes(statusRaw) ? statusRaw : '';
 if (!status) {
  addErr('status', _t('올바른 상태를 선택해 주세요.', 'Please select a valid status.'));
 }
 const details = String(src.details == null ? '' : src.details).trim();
 const deferReason = String(src.defer_reason == null ? '' : src.defer_reason).trim();
 const normalized = {
  bot_id: botId,
  theme,
  title,
  why,
  scheduled_at: normalizedIso,
  duration_min: durationMin,
  status: status || 'pending',
  details,
  defer_reason: deferReason,
  updated_by: 'human',
 };
 if (src.task_id != null && String(src.task_id).trim() !== '') normalized.task_id = src.task_id;
 if (src.room_id != null && String(src.room_id).trim() !== '') normalized.room_id = String(src.room_id).trim();
 return { ok: errors.length === 0, errors, fieldErrors, normalized };
}

function formatScheduleDisplayTitle(titleText, themeText) {
 let out = String(titleText || '').trim();
 const theme = String(themeText || '').trim();
 if (!out) return '';
 if (theme) {
  const lowerOut = out.toLowerCase();
  const lowerTheme = theme.toLowerCase();
  if (lowerOut.endsWith(lowerTheme) && out.length > theme.length) {
   const prefix = out.slice(0, out.length - theme.length).replace(/[\s:·—–-]+$/, '').trim();
   if (prefix) out = prefix;
  } else if (lowerOut.startsWith(lowerTheme) && out.length > theme.length) {
   const sep = out.slice(theme.length).match(/^\s*[:·—–-]+\s*(.+)$/);
   if (sep && sep[1] && sep[1].trim()) out = sep[1].trim();
  }
 }
 // Collapse consecutive duplicate colon-separated prefixes (e.g. "마감: 마감: Foo" -> "마감: Foo").
 const colonParts = out.split(/:\s+/);
 if (colonParts.length >= 2) {
  const deduped = [colonParts[0].trim()];
  for (let i = 1; i < colonParts.length; i += 1) {
   const part = colonParts[i].trim();
   if (part.toLowerCase() !== deduped[deduped.length - 1].toLowerCase()) {
    deduped.push(part);
   }
  }
  out = deduped.join(': ');
 }
 return out || String(titleText || '').trim();
}

function buildScheduleCardElement(item, layout, selectedId, onSelect) {
 const doc = typeof document !== 'undefined' ? document : null;
 if (!doc || !item) return null;
 const statusRaw = String(item.status || 'pending').trim().toLowerCase();
 const status = (statusRaw === 'done' || statusRaw === 'hold' || statusRaw === 'deferred') ? statusRaw : 'pending';
 const statusLabels = { pending: '미완료', done: '완료', hold: '보류', deferred: '이연' };
 const isSelected = selectedId != null && String(selectedId) !== '' && String(item.id) === String(selectedId);
 const btn = doc.createElement('button');
 btn.type = 'button';
 btn.className = 'sched-card sched-st-' + status + (isSelected ? ' is-selected' : '');
 btn.setAttribute('data-schedule-id', String(item.id == null ? '' : item.id));
 btn.setAttribute('data-schedule-status', status);
 btn.setAttribute('data-schedule-bot', String(item.bot_id == null ? '' : item.bot_id));
 btn.setAttribute('aria-pressed', String(isSelected));
 const themeText = String(item.theme || '').trim();
 const titleText = String(item.title || '').trim();
 const timeLabel = layout && layout.timeLabel ? String(layout.timeLabel).trim() : '';
 const ariaParts = [];
 if (themeText) ariaParts.push('[' + themeText + ']');
 if (titleText) ariaParts.push(titleText);
 if (timeLabel) ariaParts.push(timeLabel);
 ariaParts.push(statusLabels[status] || status);
 btn.setAttribute('aria-label', ariaParts.join(' · '));
 btn.title = (layout && layout.tooltip) ? String(layout.tooltip) : ariaParts.join(' · ');
 if (layout && typeof layout === 'object') {
  if (layout.left != null) btn.style.left = typeof layout.left === 'number' ? (layout.left + '%') : String(layout.left);
  if (layout.width != null) btn.style.width = typeof layout.width === 'number' ? (layout.width + '%') : String(layout.width);
  if (layout.top != null) btn.style.top = typeof layout.top === 'number' ? (layout.top + 'px') : String(layout.top);
  if (layout.height != null) btn.style.height = typeof layout.height === 'number' ? (layout.height + 'px') : String(layout.height);
 }
 btn.style.zIndex = '2';
 const svgNs = 'http://www.w3.org/2000/svg';
 const parsedW = layout && typeof layout === 'object'
  ? (Number.isFinite(Number(layout.widthPx)) ? Number(layout.widthPx) : (typeof layout.width === 'string' && layout.width.endsWith('px') ? parseFloat(layout.width) : NaN))
  : NaN;
 const parsedH = layout && typeof layout === 'object'
  ? (Number.isFinite(Number(layout.heightPx)) ? Number(layout.heightPx) : (typeof layout.height === 'string' && layout.height.endsWith('px') ? parseFloat(layout.height) : (typeof layout.height === 'number' ? layout.height : NaN)))
  : NaN;
 const cardW = Number.isFinite(parsedW) && parsedW >= 24 ? Math.round(parsedW * 100) / 100 : 180;
 const cardH = Number.isFinite(parsedH) && parsedH >= 24 ? Math.round(parsedH * 100) / 100 : 56;
 const c = 10;
 const r = 7;
 const pad = 0.75;
 const gap = 3;
 const fmt = n => String(Math.round(n * 100) / 100);
 const chamferD = [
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
 const chamferSvg = doc.createElementNS(svgNs, 'svg');
 chamferSvg.setAttribute('class', 'sched-chamfer-svg');
 chamferSvg.setAttribute('aria-hidden', 'true');
 chamferSvg.setAttribute('viewBox', '0 0 ' + fmt(cardW) + ' ' + fmt(cardH));
 chamferSvg.setAttribute('preserveAspectRatio', 'none');
 const bgPath = doc.createElementNS(svgNs, 'path');
 bgPath.setAttribute('class', 'sched-chamfer-bg');
 bgPath.setAttribute('d', chamferD);
 const hoverPath = doc.createElementNS(svgNs, 'path');
 hoverPath.setAttribute('class', 'sched-chamfer-hover');
 hoverPath.setAttribute('d', chamferD);
 const triIdle = doc.createElementNS(svgNs, 'polygon');
 triIdle.setAttribute('class', 'sched-chamfer-tri');
 triIdle.setAttribute('points', triPts);
 const triActive = doc.createElementNS(svgNs, 'polygon');
 triActive.setAttribute('class', 'sched-chamfer-tri-active');
 triActive.setAttribute('points', triPts);
 chamferSvg.appendChild(bgPath);
 chamferSvg.appendChild(hoverPath);
 chamferSvg.appendChild(triIdle);
 chamferSvg.appendChild(triActive);
 btn.appendChild(chamferSvg);
 const moveGrip = doc.createElement('span');
 moveGrip.className = 'sched-card-move-grip';
 moveGrip.setAttribute('data-sched-move', '1');
 moveGrip.setAttribute('aria-hidden', 'true');
 btn.appendChild(moveGrip);
 const resizeGrip = doc.createElement('span');
 resizeGrip.className = 'sched-card-resize-grip';
 resizeGrip.setAttribute('data-resize', 'e');
 resizeGrip.setAttribute('aria-hidden', 'true');
 btn.appendChild(resizeGrip);
 const head = doc.createElement('span');
 head.className = 'sched-card-head';
 const dot = doc.createElement('span');
 dot.className = 'sched-card-status-dot';
 dot.setAttribute('aria-hidden', 'true');
 const radar = doc.createElement('span');
 radar.className = 'sched-radar-ring';
 radar.setAttribute('aria-hidden', 'true');
 dot.appendChild(radar);
 head.appendChild(dot);
 if (themeText) {
  const themeSpan = doc.createElement('span');
  themeSpan.className = 'sched-card-theme';
  themeSpan.textContent = themeText;
  head.appendChild(themeSpan);
 }
 if (timeLabel) {
  const timeSpan = doc.createElement('span');
  timeSpan.className = 'sched-card-time sched-time';
  timeSpan.textContent = timeLabel;
  head.appendChild(timeSpan);
 }
 if (status === 'deferred') {
  const defMark = doc.createElement('span');
  defMark.className = 'sched-card-deferred';
  defMark.setAttribute('aria-hidden', 'true');
  defMark.textContent = '↪';
  head.appendChild(defMark);
 }
 btn.appendChild(head);
 const titleSpan = doc.createElement('span');
 titleSpan.className = 'sched-card-title';
 titleSpan.textContent = (typeof formatScheduleDisplayTitle === 'function' ? formatScheduleDisplayTitle(titleText, themeText) : titleText) || '—';
 btn.appendChild(titleSpan);
 if (typeof decorateScheduleTopicElement === 'function') decorateScheduleTopicElement(btn, item);
 btn.addEventListener('click', event => {
  if (event && typeof event.stopPropagation === 'function') event.stopPropagation();
  if (typeof onSelect === 'function') onSelect(item, btn);
 });
 return btn;
}

function createSchedulePanHandler(scroller, opts) {
 const cfg = opts && typeof opts === 'object' ? opts : {};
 const thresholdPx = Number.isFinite(Number(cfg.thresholdPx)) ? Math.max(0, Number(cfg.thresholdPx)) : 5;
 const suppressClickMs = Number.isFinite(Number(cfg.suppressClickMs)) ? Math.max(0, Number(cfg.suppressClickMs)) : 220;
 const nowFn = typeof cfg.nowFn === 'function' ? cfg.nowFn : () => Date.now();
 const isInteractive = typeof cfg.isInteractiveTarget === 'function'
  ? cfg.isInteractiveTarget
  : target => {
     if (!target || typeof target !== 'object') return false;
     const tag = String(target.tagName || '').toUpperCase();
     return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'OPTION';
    };
 if (!scroller || typeof scroller.addEventListener !== 'function') {
  return { isDragging: () => false, isClickSuppressed: () => false, destroy: () => {} };
 }
 const win = (scroller.ownerDocument && scroller.ownerDocument.defaultView) || (typeof window !== 'undefined' ? window : null);
 let active = false;
 let dragging = false;
 let startX = 0;
 let startScrollLeft = 0;
 let suppressUntil = 0;
 const onPointerDown = ev => {
  if (!ev) return;
  if (ev.button != null && ev.button !== 0) return;
  if (ev.pointerType === 'touch') return;
  if (isInteractive(ev.target)) return;
  active = true;
  dragging = false;
  startX = Number(ev.clientX) || 0;
  startScrollLeft = Number(scroller.scrollLeft) || 0;
 };
 const applyMove = ev => {
  if (!active || !ev) return;
  const dx = (Number(ev.clientX) || 0) - startX;
  if (!dragging && Math.abs(dx) > thresholdPx) {
   dragging = true;
   if (scroller.classList) scroller.classList.add('is-panning');
   if (typeof cfg.onPanStart === 'function') cfg.onPanStart();
  }
  if (dragging) {
   scroller.scrollLeft = Math.max(0, startScrollLeft - dx);
   if (typeof ev.preventDefault === 'function') ev.preventDefault();
  }
 };
 const applyEnd = () => {
  if (!active) return;
  const wasDragging = dragging;
  active = false;
  dragging = false;
  if (scroller.classList) scroller.classList.remove('is-panning');
  if (wasDragging) {
   suppressUntil = nowFn() + suppressClickMs;
   if (typeof cfg.onPanEnd === 'function') cfg.onPanEnd();
  }
 };
 const isFromScroller = ev => {
  if (!ev || !ev.target) return false;
  if (ev.target === scroller) return true;
  return typeof scroller.contains === 'function' && scroller.contains(ev.target);
 };
 const onWinMove = ev => { if (!isFromScroller(ev)) applyMove(ev); };
 const onWinEnd = ev => { if (!isFromScroller(ev)) applyEnd(); };
 const onSuppressEvent = ev => {
  if (nowFn() < suppressUntil) {
   if (ev && typeof ev.preventDefault === 'function') ev.preventDefault();
   if (ev && typeof ev.stopPropagation === 'function') ev.stopPropagation();
   if (ev && typeof ev.stopImmediatePropagation === 'function') ev.stopImmediatePropagation();
  }
 };
 const onWheel = ev => {
  if (!ev || !ev.shiftKey) return;
  const dy = Number(ev.deltaY) || 0;
  const dx = Number(ev.deltaX) || 0;
  if (Math.abs(dy) > 0 && Math.abs(dx) === 0) {
   scroller.scrollLeft = Math.max(0, (Number(scroller.scrollLeft) || 0) + dy);
   if (typeof ev.preventDefault === 'function') ev.preventDefault();
  }
 };
 scroller.addEventListener('pointerdown', onPointerDown);
 scroller.addEventListener('pointermove', applyMove);
 scroller.addEventListener('pointerup', applyEnd);
 scroller.addEventListener('pointercancel', applyEnd);
 scroller.addEventListener('click', onSuppressEvent, true);
 scroller.addEventListener('dblclick', onSuppressEvent, true);
 scroller.addEventListener('wheel', onWheel, { passive: false });
 if (win && win !== scroller && typeof win.addEventListener === 'function') {
  win.addEventListener('pointermove', onWinMove);
  win.addEventListener('pointerup', onWinEnd);
  win.addEventListener('pointercancel', onWinEnd);
 }
 return {
  isDragging: () => dragging,
  isClickSuppressed: () => nowFn() < suppressUntil,
  destroy: () => {
   scroller.removeEventListener('pointerdown', onPointerDown);
   scroller.removeEventListener('pointermove', applyMove);
   scroller.removeEventListener('pointerup', applyEnd);
   scroller.removeEventListener('pointercancel', applyEnd);
   scroller.removeEventListener('click', onSuppressEvent, true);
   scroller.removeEventListener('dblclick', onSuppressEvent, true);
   scroller.removeEventListener('wheel', onWheel);
   if (win && win !== scroller && typeof win.removeEventListener === 'function') {
    win.removeEventListener('pointermove', onWinMove);
    win.removeEventListener('pointerup', onWinEnd);
    win.removeEventListener('pointercancel', onWinEnd);
   }
  },
 };
}

function renderScheduleInspectorContent(item, bots, tz, callbacks) {
 const cb = callbacks && typeof callbacks === 'object' ? callbacks : {};
 const root = cb.root || (typeof document !== 'undefined' ? document : null);
 if (!root || !item) return { status: 'pending', hasDeferHistory: false, wakeupCount: 0, hasWakeup: false };
 const _t = typeof t === 'function' ? t : (ko) => ko;
 const byId = id => (typeof root.getElementById === 'function' ? root.getElementById(id) : root.querySelector('#' + id));
 const safeTz = tz || 'Asia/Seoul';
 const formatDateTime = iso => {
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return '—';
  try {
   return new Intl.DateTimeFormat(_t('ko-KR', 'en-US'), {
    timeZone: safeTz,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    weekday: 'short',
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
   }).format(new Date(ms));
  } catch {
   return new Date(ms).toISOString();
  }
 };
 const formatHm = ms => {
  if (!Number.isFinite(ms)) return '';
  try {
   return new Intl.DateTimeFormat('ko-KR', {
    timeZone: safeTz,
    hour: '2-digit',
    minute: '2-digit',
    hourCycle: 'h23',
   }).format(new Date(ms));
  } catch {
   return '';
  }
 };
 const toLocalInputValue = iso => {
  const ms = Date.parse(iso);
  if (!Number.isFinite(ms)) return '';
  const d = new Date(ms);
  const pad = n => String(n).padStart(2, '0');
  return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + 'T' + pad(d.getHours()) + ':' + pad(d.getMinutes());
 };
 const statusRaw = String(item.status || 'pending').trim().toLowerCase();
 const status = (statusRaw === 'done' || statusRaw === 'hold' || statusRaw === 'deferred') ? statusRaw : 'pending';
 const statusLabels = { pending: '미완료', done: '완료', hold: '보류', deferred: '↪ 이연' };
 const isVirtualSeries = typeof isVirtualSeriesSchedule === 'function' && isVirtualSeriesSchedule(item);
 const statusEl = byId('schedInspStatus');
 const statusLbl = byId('schedInspStatusLabel');
 if (statusEl) statusEl.className = 'sched-insp-status st-' + status;
 if (statusLbl) statusLbl.textContent = statusLabels[status] || status;
 const themeEl = byId('schedInspTheme');
 if (themeEl) themeEl.textContent = String(item.theme || '—');
 const titleEl = byId('schedInspTitle');
 if (titleEl) titleEl.textContent = String(item.title || '—');
 const whyBox = byId('schedInspWhyBox');
 const whyEl = byId('schedInspWhy');
 if (whyBox) whyBox.hidden = false;
 if (whyEl) whyEl.textContent = String(item.why || '—');
 const botList = Array.isArray(bots) ? bots : [];
 const matchedBot = botList.find(b => b && String(b.id) === String(item.bot_id));
 const botLabel = matchedBot ? String(matchedBot.alias || matchedBot.name || matchedBot.id) : String(item.bot_id || '—');
 const botEl = byId('schedInspBot');
 if (botEl) botEl.textContent = botLabel;
 const timeEl = byId('schedInspTime');
 if (timeEl) {
  const startMs = Date.parse(item.scheduled_at);
  const dur = Math.max(15, Number(item.duration_min) || 60);
  if (Number.isFinite(startMs)) {
   const endHm = formatHm(startMs + dur * 60000);
   timeEl.textContent = formatDateTime(item.scheduled_at) + (endHm ? (' ~ ' + endHm) : '') + ' (' + dur + '분)';
  } else {
   timeEl.textContent = '—';
  }
 }
 const taskEl = byId('schedInspTaskId');
 const taskJumpBtn = byId('schedInspTaskJumpBtn');
 const hasTask = item.task_id != null && String(item.task_id).trim() !== '';
 if (taskEl) taskEl.textContent = hasTask ? ('#' + String(item.task_id)) : '—';
 if (taskJumpBtn) {
  taskJumpBtn.hidden = !hasTask;
  taskJumpBtn.onclick = () => { if (typeof cb.onTaskJump === 'function') cb.onTaskJump(item); };
 }
 const roomEl = byId('schedInspRoomId');
 const roomJumpBtn = byId('schedInspRoomJumpBtn');
 const hasRoom = item.room_id != null && String(item.room_id).trim() !== '';
 if (roomEl) roomEl.textContent = hasRoom ? String(item.room_id) : '—';
 if (roomJumpBtn) {
  roomJumpBtn.hidden = !hasRoom;
  roomJumpBtn.onclick = () => { if (typeof cb.onRoomJump === 'function') cb.onRoomJump(item); };
 }
 const botChatBtn = byId('schedInspBotChatBtn');
 if (botChatBtn) {
  botChatBtn.hidden = !item.bot_id;
  botChatBtn.onclick = () => { if (typeof cb.onBotChat === 'function') cb.onBotChat(item); };
 }
 const threadBtn = byId('schedInspThreadBtn');
 if (threadBtn) {
  threadBtn.hidden = item.id == null;
  threadBtn.textContent = _t('스레드 열기', 'Open Thread');
  threadBtn.setAttribute('aria-label', _t('일정 스레드 열기', 'Open schedule thread'));
  threadBtn.onclick = () => { if (typeof cb.onObjectThread === 'function') cb.onObjectThread(item); };
 }
 const managedEl = byId('schedInspManagedBy');
 if (managedEl) {
  const parts = [];
  if (item.managed_by) parts.push(String(item.managed_by));
  if (item.updated_by) parts.push('수정: ' + String(item.updated_by));
  managedEl.textContent = parts.length ? parts.join(' · ') : '—';
 }
 const updatedEl = byId('schedInspUpdatedAt');
 if (updatedEl) updatedEl.textContent = item.updated_at ? formatDateTime(item.updated_at) : '—';
 const wakeupLabelEl = byId('schedInspWakeupLabel');
 if (wakeupLabelEl) wakeupLabelEl.textContent = isVirtualSeries ? _t('반복 발생 범위', 'Recurrence scope') : _t('자동 깨우기', 'Auto-wakeup');
 const wakeupEl = byId('schedInspWakeup');
 const wakeupRawCount = Number(item.wakeup_count);
 const wakeupCount = Number.isFinite(wakeupRawCount) && wakeupRawCount > 0 ? Math.floor(wakeupRawCount) : 0;
 const lastWakeupRaw = item.last_wakeup_at == null ? '' : String(item.last_wakeup_at).trim();
 const hasLastWakeup = Boolean(lastWakeupRaw && Number.isFinite(Date.parse(lastWakeupRaw)));
 const hasWakeup = wakeupCount > 0 || hasLastWakeup;
 if (wakeupEl) {
  if (isVirtualSeries) {
   wakeupEl.textContent = _t('캘린더 전용 · 깨우기 없음', 'Calendar-only · no wakeup');
   if (wakeupEl.classList) wakeupEl.classList.add('is-muted');
  } else if (hasWakeup) {
   const formattedWakeup = hasLastWakeup ? formatDateTime(lastWakeupRaw) : '';
   if (formattedWakeup && wakeupCount > 0) {
    wakeupEl.textContent = _t('마지막 ' + formattedWakeup + ' · 총 ' + wakeupCount + '회', 'Last ' + formattedWakeup + ' · ' + wakeupCount + 'x');
   } else if (formattedWakeup) {
    wakeupEl.textContent = _t('마지막 ' + formattedWakeup, 'Last ' + formattedWakeup);
   } else {
    wakeupEl.textContent = _t('총 ' + wakeupCount + '회', wakeupCount + 'x');
   }
   if (wakeupEl.classList) wakeupEl.classList.remove('is-muted');
  } else {
   wakeupEl.textContent = _t('미발송', 'None');
   if (wakeupEl.classList) wakeupEl.classList.add('is-muted');
  }
 }
 const wakeupSkipEl = byId('schedInspWakeupSkip');
 if (wakeupSkipEl) {
  const skipDoc = wakeupSkipEl.ownerDocument || (typeof document !== 'undefined' ? document : null);
  if (typeof wakeupSkipEl.replaceChildren === 'function') wakeupSkipEl.replaceChildren();
  else wakeupSkipEl.textContent = '';
  const skipReasonRaw = item.last_wakeup_skip_reason == null ? '' : String(item.last_wakeup_skip_reason).trim();
  const skipAtRaw = item.last_wakeup_skip_at == null ? '' : String(item.last_wakeup_skip_at).trim();
  const replyMessageId = Number(item.last_wakeup_reply_message_id);
  const hasReplyBadge = Number.isInteger(replyMessageId) && replyMessageId > 0;
  const skipReasonLabel = reason => {
   if (reason.indexOf('send_failed:') === 0) {
    return _t('전송 실패', 'Send failed') + ': ' + reason.slice('send_failed:'.length);
   }
   const labels = {
    bot_not_assignable: _t('배정 불가 봇', 'Bot not assignable'),
    bot_offline: _t('봇 오프라인', 'Bot offline'),
    bot_busy: _t('봇 작업 중', 'Bot busy'),
    parent_done: _t('연결 작업 종료', 'Parent task finished'),
    max_wakeups_reached: _t('최대 깨우기 도달', 'Max wakeups reached'),
    already_replied: _t('이미 응답함', 'Already replied'),
    schedule_cooldown: _t('일정 쿨다운', 'Schedule cooldown'),
    duplicate_topic_cooldown: _t('중복 주제 쿨다운', 'Duplicate topic cooldown'),
    bot_cooldown: _t('봇 쿨다운', 'Bot cooldown'),
   };
   return labels[reason] || (_t('알 수 없는 사유', 'Unknown reason') + (reason ? ': ' + reason : ''));
  };
  if (!skipReasonRaw && !hasReplyBadge) {
   wakeupSkipEl.hidden = true;
   if (wakeupSkipEl.classList) wakeupSkipEl.classList.add('is-muted');
  } else {
   wakeupSkipEl.hidden = false;
   if (wakeupSkipEl.classList) wakeupSkipEl.classList.remove('is-muted');
   if (skipReasonRaw && skipDoc) {
    let skipText = _t('건너뜀: ', 'Skipped: ') + skipReasonLabel(skipReasonRaw);
    if (skipAtRaw && Number.isFinite(Date.parse(skipAtRaw))) skipText += ' · ' + formatDateTime(skipAtRaw);
    const reasonNode = skipDoc.createElement('span');
    reasonNode.textContent = skipText;
    wakeupSkipEl.appendChild(reasonNode);
   }
   if (hasReplyBadge && skipDoc) {
    const badge = skipDoc.createElement('span');
    badge.className = 'sched-wakeup-reply-badge';
    badge.textContent = '#' + String(replyMessageId);
    wakeupSkipEl.appendChild(badge);
   }
  }
 }
 const detailsEl = byId('schedInspDetails');
 if (detailsEl) {
  const det = String(item.details == null ? '' : item.details).trim();
  detailsEl.textContent = det || '—';
 }
 const seriesBox = byId('schedSeriesBox');
 if (seriesBox) {
  seriesBox.hidden = !isVirtualSeries;
  if (isVirtualSeries) {
   const parts = typeof seriesOccurrenceKeyParts === 'function' ? seriesOccurrenceKeyParts(item) : null;
   const note = byId('schedSeriesNote');
   if (note) {
    const ruleBits = [];
    if (item.recurrence_kind) ruleBits.push(String(item.recurrence_kind));
    if (item.time_of_day) ruleBits.push(String(item.time_of_day));
    if (item.timezone) ruleBits.push(String(item.timezone));
    note.textContent = _t('캘린더 전용 반복 발생입니다. 실제 깨우기나 실행 기록은 만들지 않습니다.', 'This is a calendar-only recurring occurrence. It never creates wakeups or execution history.') + (ruleBits.length ? ' · ' + ruleBits.join(' · ') : '');
   }
   const splitInput = byId('schedSeriesSplitDate');
   if (splitInput && item.original_occurrence_utc) {
    try {
     const tz = String(item.timezone || safeTz || 'Asia/Seoul');
     const partsFmt = new Intl.DateTimeFormat('en-CA', { timeZone: tz, year: 'numeric', month: '2-digit', day: '2-digit' });
     splitInput.value = partsFmt.format(new Date(Date.parse(item.original_occurrence_utc)));
    } catch {
     splitInput.value = String(item.original_occurrence_utc).slice(0, 10);
    }
   }
   const cancelBtn = byId('schedSeriesCancelOccurrenceBtn');
   if (cancelBtn) cancelBtn.onclick = () => { if (typeof cb.onSeriesCancel === 'function') cb.onSeriesCancel(item); };
   const overrideBtn = byId('schedSeriesOverrideBtn');
   if (overrideBtn) overrideBtn.onclick = () => { if (typeof cb.onSeriesOverride === 'function') cb.onSeriesOverride(item); };
   const editSeriesBtn = byId('schedSeriesEditBtn');
   if (editSeriesBtn) editSeriesBtn.onclick = () => { if (parts && typeof cb.onSeriesEdit === 'function') cb.onSeriesEdit(parts.series_id); };
   const splitBtn = byId('schedSeriesSplitBtn');
   if (splitBtn) splitBtn.onclick = () => {
    if (typeof cb.onSeriesSplit === 'function') cb.onSeriesSplit(item, splitInput ? String(splitInput.value || '') : '');
   };
  }
 }
 const deferList = byId('schedInspDeferHistory');
 const hasDeferHistory = Boolean(
  (item.deferred_from && String(item.deferred_from).trim())
  || (item.defer_reason && String(item.defer_reason).trim())
 );
 if (deferList) {
  const doc = deferList.ownerDocument || (typeof document !== 'undefined' ? document : null);
  deferList.replaceChildren();
  if (doc) {
   if (hasDeferHistory) {
    const li = doc.createElement('li');
    const segments = [];
    if (item.deferred_from) {
     segments.push(formatDateTime(item.deferred_from) + ' → ' + formatDateTime(item.scheduled_at));
    }
    if (item.defer_reason && String(item.defer_reason).trim()) {
     segments.push('사유: ' + String(item.defer_reason).trim());
    }
    li.textContent = segments.join(' · ');
    deferList.appendChild(li);
   } else {
    const emptyLi = doc.createElement('li');
    emptyLi.textContent = '이연 기록 없음';
    deferList.appendChild(emptyLi);
   }
  }
 }
 const deferForm = byId('schedDeferForm');
 const deferAtInput = byId('schedDeferAt');
 const deferReasonInput = byId('schedDeferReason');
 const deferRearmInput = byId('schedDeferRearm');
 if (deferRearmInput) {
  const itemKey = String(item.id);
  if (!deferRearmInput.dataset || deferRearmInput.dataset.scheduleId !== itemKey) {
   deferRearmInput.checked = false;
   if (deferRearmInput.dataset) deferRearmInput.dataset.scheduleId = itemKey;
  }
 }
 if (deferForm) {
  deferForm.hidden = !cb.keepDeferFormOpen;
  deferForm.onsubmit = event => {
   if (event && typeof event.preventDefault === 'function') event.preventDefault();
   if (isVirtualSeries) return;
   const nextAtRaw = deferAtInput ? String(deferAtInput.value || '').trim() : '';
   const nextReason = deferReasonInput ? String(deferReasonInput.value || '').trim() : '';
   if (!nextAtRaw || !nextReason) return;
   const parsed = Date.parse(nextAtRaw);
   if (!Number.isFinite(parsed)) return;
   if (typeof cb.onDeferSubmit === 'function') {
    const reArm = Boolean(deferRearmInput && deferRearmInput.checked);
    cb.onDeferSubmit(item, { scheduled_at: new Date(parsed).toISOString(), defer_reason: nextReason, ...(reArm ? { re_arm: true } : {}) });
   }
  };
 }
 const drawerScope = byId('scheduleInspectorDrawer') || root;
 const statusBtns = typeof drawerScope.querySelectorAll === 'function'
  ? drawerScope.querySelectorAll('.sched-status-btn[data-sched-status]')
  : [];
 for (const sBtn of statusBtns) {
  const btnStatus = String(sBtn.getAttribute('data-sched-status') || '');
  sBtn.hidden = isVirtualSeries && btnStatus === 'deferred';
  sBtn.setAttribute('aria-pressed', String(btnStatus === status));
  sBtn.onclick = () => {
   if (btnStatus === 'deferred') {
    if (deferForm) deferForm.hidden = false;
    if (deferAtInput) {
     const baseMs = Date.parse(item.scheduled_at);
     const suggestedIso = Number.isFinite(baseMs) ? new Date(baseMs + 86400000).toISOString() : new Date(Date.now() + 86400000).toISOString();
     deferAtInput.value = toLocalInputValue(suggestedIso);
    }
    if (deferReasonInput) deferReasonInput.value = String(item.defer_reason || '');
    if (deferAtInput && typeof deferAtInput.focus === 'function') deferAtInput.focus();
    if (typeof cb.onOpenDefer === 'function') cb.onOpenDefer(item);
    return;
   }
   if (deferForm) deferForm.hidden = true;
   if (typeof cb.onStatusChange === 'function') cb.onStatusChange(item, btnStatus);
  };
 }
 const editBtn = byId('schedInspEditBtn');
 if (editBtn) {
  editBtn.textContent = isVirtualSeries ? _t('이 발생 조정', 'Adjust occurrence') : _t('편집', 'Edit');
  editBtn.onclick = () => { if (typeof cb.onEdit === 'function') cb.onEdit(item); };
 }
 const followupBtn = byId('schedInspFollowupBtn');
 if (followupBtn) followupBtn.onclick = () => { if (typeof cb.onFollowup === 'function') cb.onFollowup(item); };
 const deleteBtn = byId('schedInspDeleteBtn');
 if (deleteBtn) {
  deleteBtn.hidden = isVirtualSeries;
  deleteBtn.onclick = () => { if (typeof cb.onDelete === 'function') cb.onDelete(item); };
 }
 return { status, hasDeferHistory, wakeupCount, hasWakeup };
}

function renderScheduleTimelineGrid(container, data, state, callbacks) {
 const root = container || (typeof document !== 'undefined' ? document : null);
 if (!root) return { renderedCards: 0, botCount: 0, totalBotCount: 0, activeBotCount: 0, rangeStartMs: 0, rangeEndMs: 0, viewMode: 'day' };
 const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
 if (!doc) return { renderedCards: 0, botCount: 0, totalBotCount: 0, activeBotCount: 0, rangeStartMs: 0, rangeEndMs: 0, viewMode: 'day' };
 const q = sel => (typeof root.querySelector === 'function' ? root.querySelector(sel) : null);
 const axisEl = q('#schedTimeAxis');
 const botRowsEl = q('#schedBotRows');
 const gridEl = q('#schedGrid');
 const scrollEl = q('#schedTimelineScroll');
 const frameEl = q('.sched-timeline-frame');
 const nowLineEl = q('#schedNowLine');
 const nowPillEl = q('#schedNowPill');
 const emptyEl = q('#schedEmptyState');
 const payload = data && typeof data === 'object' ? data : {};
 const st = state && typeof state === 'object' ? state : {};
 const cb = callbacks && typeof callbacks === 'object' ? callbacks : {};
 const _t = typeof t === 'function' ? t : (ko) => ko;
 const tz = String(payload.timezone || st.tz || 'Asia/Seoul');
 const viewMode = st.viewMode === 'week' ? 'week' : 'day';
 const nowMs = st.nowMs != null && Number.isFinite(Number(st.nowMs)) ? Number(st.nowMs) : Date.now();
 const getTzParts = ms => {
  try {
   const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: tz,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
   }).formatToParts(new Date(ms));
   const map = {};
   for (const p of parts) {
    if (p.type !== 'literal') map[p.type] = Number(p.value);
   }
   return {
    year: map.year || 2026,
    month: map.month || 1,
    day: map.day || 1,
    hour: map.hour || 0,
    minute: map.minute || 0,
    second: map.second || 0,
   };
  } catch {
   const d = new Date(ms);
   return {
    year: d.getUTCFullYear(),
    month: d.getUTCMonth() + 1,
    day: d.getUTCDate(),
    hour: d.getUTCHours(),
    minute: d.getUTCMinutes(),
    second: d.getUTCSeconds(),
   };
  }
 };
 const tzWallToUtcMs = (year, month, day, hour, minute) => {
  const guess = Date.UTC(year, month - 1, day, hour, minute, 0, 0);
  const p1 = getTzParts(guess);
  const asUtc1 = Date.UTC(p1.year, p1.month - 1, p1.day, p1.hour, p1.minute, p1.second, 0);
  const step1 = guess - (asUtc1 - guess);
  const p2 = getTzParts(step1);
  const asUtc2 = Date.UTC(p2.year, p2.month - 1, p2.day, p2.hour, p2.minute, p2.second, 0);
  return step1 - (asUtc2 - guess);
 };
 const formatHm = ms => {
  const p = getTzParts(ms);
  return String(p.hour).padStart(2, '0') + ':' + String(p.minute).padStart(2, '0');
 };
 const pad2 = n => String(n).padStart(2, '0');
 const statusLabels = { pending: '미완료', done: '완료', hold: '보류', deferred: '이연' };
 const buildCardTooltip = item => {
  const themeText = String(item.theme || '').trim();
  const titleText = String(item.title || '').trim() || '—';
  const statusRaw = String(item.status || 'pending').trim().toLowerCase();
  const stLbl = statusLabels[statusRaw] || statusLabels.pending;
  const startHm = formatHm(item.startMs);
  const endHm = formatHm(item.endMs);
  return (themeText ? ('[' + themeText + '] ') : '') + titleText + ' (' + startHm + '–' + endHm + ' · ' + stLbl + ')';
 };
 const anchorInput = st.anchorDate != null ? (st.anchorDate instanceof Date ? st.anchorDate.getTime() : Date.parse(st.anchorDate)) : nowMs;
 const anchorMs = Number.isFinite(anchorInput) ? anchorInput : nowMs;
 const anchorParts = getTzParts(anchorMs);
 const todayParts = getTzParts(nowMs);
 const DAY_COL_PX = 180;
 const WEEK_COL_PX = 230;
 const BOT_COL_PX = 196;
 const LANE_PITCH = 62;
 const CARD_HEIGHT = 56;
 const ROW_PAD = 16;
 const MIN_ROW_HEIGHT = 74;
 let rangeStartMs = 0;
 let rangeEndMs = 0;
 const columns = [];
 const dayBands = [];
 const weekdaysKo = ['일', '월', '화', '수', '목', '금', '토'];
 if (viewMode === 'day') {
  for (let dayOffset = -1; dayOffset <= 1; dayOffset += 1) {
   const cur = new Date(Date.UTC(anchorParts.year, anchorParts.month - 1, anchorParts.day + dayOffset));
   const y = cur.getUTCFullYear(), m = cur.getUTCMonth() + 1, day = cur.getUTCDate();
   const dow = cur.getUTCDay();
   const isTodayDay = y === todayParts.year && m === todayParts.month && day === todayParts.day;
   const dayKey = y + '-' + pad2(m) + '-' + pad2(day);
   const badgeText = m + '/' + day + ' (' + weekdaysKo[dow] + ')' + (isTodayDay ? ' · 오늘' : '');
   const dayStartMs = tzWallToUtcMs(y, m, day, 0, 0);
   dayBands.push({
    dayOffset,
    dayKey,
    badgeText,
    startMs: dayStartMs,
    isTodayDay,
    colStartIndex: (dayOffset + 1) * 24,
   });
   for (let h = 0; h < 24; h += 1) {
    const colStart = tzWallToUtcMs(y, m, day, h, 0);
    columns.push({
     label: pad2(h) + ':00',
     startMs: colStart,
     isWorkhour: h >= 9 && h < 18,
     isToday: isTodayDay && h === todayParts.hour,
     isDayBoundary: h === 0,
     isPeekDay: false,
     dayKey,
     badgeText,
    });
   }
  }
  rangeStartMs = columns[0].startMs;
  const endDate = new Date(Date.UTC(anchorParts.year, anchorParts.month - 1, anchorParts.day + 2));
  rangeEndMs = tzWallToUtcMs(endDate.getUTCFullYear(), endDate.getUTCMonth() + 1, endDate.getUTCDate(), 0, 0);
 } else {
  const anchorDow = new Date(Date.UTC(anchorParts.year, anchorParts.month - 1, anchorParts.day)).getUTCDay();
  const mondayDelta = (anchorDow + 6) % 7;
  const monDate = new Date(Date.UTC(anchorParts.year, anchorParts.month - 1, anchorParts.day - mondayDelta));
  for (let d = -1; d <= 7; d += 1) {
   const cur = new Date(Date.UTC(monDate.getUTCFullYear(), monDate.getUTCMonth(), monDate.getUTCDate() + d));
   const next = new Date(Date.UTC(monDate.getUTCFullYear(), monDate.getUTCMonth(), monDate.getUTCDate() + d + 1));
   const y = cur.getUTCFullYear(), m = cur.getUTCMonth() + 1, day = cur.getUTCDate();
   const colStart = tzWallToUtcMs(y, m, day, 0, 0);
   const colEnd = tzWallToUtcMs(next.getUTCFullYear(), next.getUTCMonth() + 1, next.getUTCDate(), 0, 0);
   const dow = cur.getUTCDay();
   const isTodayDay = y === todayParts.year && m === todayParts.month && day === todayParts.day;
   const dayKey = y + '-' + pad2(m) + '-' + pad2(day);
   columns.push({
    label: weekdaysKo[dow] + ' ' + m + '/' + day + (isTodayDay ? ' · 오늘' : ''),
    startMs: colStart,
    endMs: colEnd,
    isWorkhour: dow >= 1 && dow <= 5,
    isToday: isTodayDay,
    isDayBoundary: d === 0 || d === 7,
    isPeekDay: d < 0 || d > 6,
    dayKey,
    badgeText: m + '/' + day + ' (' + weekdaysKo[dow] + ')' + (isTodayDay ? ' · 오늘' : ''),
   });
  }
  rangeStartMs = columns[0].startMs;
  rangeEndMs = columns[columns.length - 1].endMs;
 }
 const colPx = viewMode === 'day' ? DAY_COL_PX : WEEK_COL_PX;
 const stripWidthPx = columns.length * colPx;
 const colTemplate = 'repeat(' + columns.length + ', ' + colPx + 'px)';
 if (frameEl) {
  frameEl.setAttribute('data-sched-view', viewMode);
  frameEl.style.setProperty('--sched-strip-width', stripWidthPx + 'px');
  frameEl.style.minWidth = (BOT_COL_PX + stripWidthPx) + 'px';
 }
 if (axisEl) {
  axisEl.replaceChildren();
  axisEl.style.gridTemplateColumns = colTemplate;
  if (viewMode === 'day') {
   for (let bIdx = 0; bIdx < dayBands.length; bIdx += 1) {
    const band = dayBands[bIdx];
    const bandEl = doc.createElement('div');
    bandEl.className = 'sched-day-band' + (band.isTodayDay ? ' is-today-day' : '');
    bandEl.setAttribute('data-day-key', band.dayKey);
    bandEl.setAttribute('data-day-boundary', '1');
    bandEl.style.gridColumn = (band.colStartIndex + 1) + ' / span 24';
    const badge = doc.createElement('span');
    badge.className = 'sched-day-badge';
    badge.textContent = band.badgeText;
    bandEl.appendChild(badge);
    axisEl.appendChild(bandEl);
   }
  }
  for (let cIdx = 0; cIdx < columns.length; cIdx += 1) {
   const col = columns[cIdx];
   const cell = doc.createElement('div');
   const showDivider = col.isDayBoundary && cIdx > 0;
   cell.className = 'sched-time-axis-cell sched-time'
    + (col.isWorkhour ? ' is-workhour' : '')
    + (col.isToday ? ' is-today' : '')
    + (showDivider ? ' is-day-boundary' : '')
    + (col.isPeekDay ? ' is-peek-day' : '');
   cell.setAttribute('data-day-key', col.dayKey);
   if (col.isDayBoundary) {
    cell.setAttribute('data-day-boundary', '1');
    cell.setAttribute('data-day-badge', col.badgeText);
   }
   if (col.isToday) {
    const todayPill = doc.createElement('span');
    todayPill.className = 'sched-axis-today-pill';
    todayPill.textContent = col.label;
    cell.appendChild(todayPill);
   } else {
    cell.textContent = col.label;
   }
   axisEl.appendChild(cell);
  }
 }
 const schedules = Array.isArray(payload.schedules) ? payload.schedules : [];
 const visibleSchedules = schedules.filter(item => {
  if (!item || typeof item !== 'object') return false;
  const sMs = Date.parse(item.scheduled_at);
  if (!Number.isFinite(sMs)) return false;
  const dur = Math.max(15, Number(item.duration_min) || 60);
  const eMs = sMs + dur * 60000;
  return eMs > rangeStartMs && sMs < rangeEndMs;
 });
 const computeLoad = typeof cb.computeLoad === 'function'
  ? cb.computeLoad
  : (typeof computeBotScheduleLoad === 'function' ? computeBotScheduleLoad : null);
 const loadSummary = computeLoad ? computeLoad(visibleSchedules, rangeStartMs, rangeEndMs) : null;
 const loadComplete = st.isComplete !== false;
 const formatLoadMin = minutes => {
  const total = Math.max(0, Math.round(Number(minutes) || 0));
  const hours = Math.floor(total / 60);
  const mins = total % 60;
  if (hours > 0 && mins > 0) return hours + 'h' + mins + 'm';
  if (hours > 0) return hours + 'h';
  return mins + 'm';
 };
 const packed = viewMode === 'day'
  ? packScheduleLanes(visibleSchedules, { minVisualMin: 52 })
  : packScheduleLanes(visibleSchedules);
 const packedByBot = new Map();
 for (const item of packed) {
  const key = String(item.bot_id == null ? '' : item.bot_id);
  if (!packedByBot.has(key)) packedByBot.set(key, []);
  packedByBot.get(key).push(item);
 }
 const botMap = new Map();
 const rawBots = Array.isArray(payload.bots) ? payload.bots : [];
 for (const b of rawBots) {
  if (!b || b.id == null) continue;
  botMap.set(String(b.id), b);
 }
 for (const key of packedByBot.keys()) {
  if (key && !botMap.has(key)) {
   botMap.set(key, { id: key, name: key, alias: key, status: 'offline', role: 'bot' });
  }
 }
 const isBotOnline = b => Boolean(b && (b.online === true || String(b.status || '').toLowerCase() === 'online' || String(b.status || '').toLowerCase() === 'working'));
 const botDisplayName = b => String((b && (b.alias || b.name || b.id)) || '');
 const allSortedBots = Array.from(botMap.values()).sort((a, b) => {
  const aCnt = (packedByBot.get(String(a.id)) || []).length;
  const bCnt = (packedByBot.get(String(b.id)) || []).length;
  const aHas = aCnt > 0 ? 1 : 0;
  const bHas = bCnt > 0 ? 1 : 0;
  if (aHas !== bHas) return bHas - aHas;
  const aOn = isBotOnline(a) ? 1 : 0;
  const bOn = isBotOnline(b) ? 1 : 0;
  if (aOn !== bOn) return bOn - aOn;
  return botDisplayName(a).localeCompare(botDisplayName(b));
 });
 const totalBotCount = allSortedBots.length;
 const activeBotsList = allSortedBots.filter(b => (packedByBot.get(String(b.id)) || []).length > 0);
 const activeBotCount = activeBotsList.length;
 const wantActiveOnly = Boolean(st.activeBotsOnly);
 const sortedBots = (wantActiveOnly && visibleSchedules.length > 0 && activeBotsList.length > 0)
  ? activeBotsList
  : allSortedBots;
 if (botRowsEl) botRowsEl.replaceChildren();
 if (gridEl) gridEl.replaceChildren();
 const totalSpan = Math.max(1, rangeEndMs - rangeStartMs);
 let renderedCards = 0;
 const rowPairs = [];
 for (const bot of sortedBots) {
  const botId = String(bot.id);
  let railRowEl = null;
  let gridRowEl = null;
  const botItems = packedByBot.get(botId) || [];
  let weekBuckets = null;
  let rowHeight = MIN_ROW_HEIGHT;
  if (viewMode === 'week') {
   weekBuckets = columns.map(() => []);
   for (const item of botItems) {
    let bucketIdx = -1;
    for (let cIdx = 0; cIdx < columns.length; cIdx += 1) {
     if (item.startMs >= columns[cIdx].startMs && item.startMs < columns[cIdx].endMs) {
      bucketIdx = cIdx;
      break;
     }
    }
    if (bucketIdx < 0 && item.endMs > rangeStartMs && item.startMs < rangeStartMs) bucketIdx = 0;
    if (bucketIdx >= 0) weekBuckets[bucketIdx].push(item);
   }
   let maxStack = 1;
   for (const bucket of weekBuckets) {
    bucket.sort((a, b) => (a.startMs - b.startMs) || String(a.id || '').localeCompare(String(b.id || '')));
    if (bucket.length > maxStack) maxStack = bucket.length;
   }
   rowHeight = Math.max(MIN_ROW_HEIGHT, maxStack * LANE_PITCH + ROW_PAD);
  } else {
   const laneCount = botItems.length ? Math.max(...botItems.map(x => Number(x.laneCount) || 1)) : 1;
   rowHeight = Math.max(MIN_ROW_HEIGHT, laneCount * LANE_PITCH + ROW_PAD);
  }
  if (loadSummary) rowHeight += 22;
  if (botRowsEl) {
   const row = doc.createElement('div');
   row.className = 'sched-bot-row';
   row.setAttribute('data-bot-id', botId);
   row.style.minHeight = rowHeight + 'px';
   railRowEl = row;
   const dot = doc.createElement('span');
   dot.className = 'sched-status-dot';
   dot.setAttribute('aria-hidden', 'true');
   dot.style.color = isBotOnline(bot) ? 'var(--sched-status-done)' : 'var(--sched-muted)';
   const main = doc.createElement('div');
   main.className = 'sched-bot-row-main';
   const nameEl = doc.createElement('span');
   nameEl.className = 'sched-bot-name';
   nameEl.textContent = botDisplayName(bot);
   const metaEl = doc.createElement('span');
   metaEl.className = 'sched-bot-meta';
   metaEl.textContent = isBotOnline(bot) ? (bot.role ? (String(bot.role) + ' · 온라인') : '온라인') : (bot.role ? (String(bot.role) + ' · 오프라인') : '오프라인');
   main.appendChild(nameEl);
   main.appendChild(metaEl);
   const cntEl = doc.createElement('span');
   cntEl.className = 'sched-bot-count';
   cntEl.textContent = String(botItems.length);
   row.appendChild(dot);
   row.appendChild(main);
   row.appendChild(cntEl);
   if (loadSummary) {
    const stats = loadSummary.byBot[botId] || { doneMin: 0, scheduledMin: 0, totalMin: 0, overlapMin: 0, conflictCount: 0 };
    const loadEl = doc.createElement('span');
    loadEl.className = 'sched-bot-load';
    const loadText = doc.createElement('span');
    loadText.className = 'sched-bot-load-text';
    if (!loadComplete) {
     loadText.textContent = _t('확인 중…', 'Checking…');
    } else if (!(stats.totalMin > 0)) {
     loadText.textContent = _t('여유', 'Free');
    } else {
     loadText.textContent = _t('예약 ', 'Plan ') + formatLoadMin(stats.scheduledMin) + ' · ' + _t('완료 ', 'Done ') + formatLoadMin(stats.doneMin);
    }
    loadEl.appendChild(loadText);
    if (loadComplete && stats.overlapMin > 0) {
     const overlapPill = doc.createElement('span');
     overlapPill.className = 'sched-bot-overlap-pill';
     overlapPill.textContent = _t('중복 ', 'Overlap ') + formatLoadMin(stats.overlapMin);
     loadEl.appendChild(overlapPill);
    }
    const detailText = !loadComplete
     ? _t('일정 부하를 확인하는 중입니다.', 'Checking schedule load.')
     : _t('예약 ', 'Plan ') + formatLoadMin(stats.scheduledMin) + ' · ' + _t('완료 ', 'Done ') + formatLoadMin(stats.doneMin) + ' · ' + _t('중복 ', 'Overlap ') + formatLoadMin(stats.overlapMin) + ' · ' + _t('충돌 쌍 ', 'Conflict pairs ') + String(stats.conflictCount);
    loadEl.title = botDisplayName(bot) + ': ' + detailText;
    loadEl.setAttribute('aria-label', loadEl.title);
    row.appendChild(loadEl);
   }
   botRowsEl.appendChild(row);
  }
  if (gridEl) {
   const gridRow = doc.createElement('div');
   gridRow.className = 'sched-grid-row';
   gridRow.setAttribute('data-bot-id', botId);
   gridRow.style.height = rowHeight + 'px';
   gridRowEl = gridRow;
   const slotTrack = doc.createElement('div');
   slotTrack.className = 'sched-slot-track';
   slotTrack.style.position = 'absolute';
   slotTrack.style.inset = '0';
   slotTrack.style.display = 'grid';
   slotTrack.style.gridTemplateColumns = colTemplate;
   for (let cIdx = 0; cIdx < columns.length; cIdx += 1) {
    const col = columns[cIdx];
    const slot = doc.createElement('div');
    const showDivider = col.isDayBoundary && cIdx > 0;
    slot.className = 'sched-slot'
     + (col.isWorkhour ? ' is-workhour' : '')
     + (col.isToday ? ' is-today' : '')
     + (showDivider ? ' is-day-boundary' : '')
     + (col.isPeekDay ? ' is-peek-day' : '');
    slot.style.borderRight = '1px solid var(--sched-grid-line)';
    if (col.isToday) slot.style.background = 'var(--sched-today-tint)';
    else if (col.isPeekDay) slot.style.background = 'var(--sched-weekend-tint)';
    else if (col.isWorkhour && viewMode === 'day') slot.style.background = 'var(--sched-work-tint)';
    if (showDivider) slot.setAttribute('data-day-boundary', '1');
    const slotIso = new Date(col.startMs).toISOString();
    slot.setAttribute('data-slot-iso', slotIso);
    slot.tabIndex = 0;
    slot.setAttribute('role', 'button');
    slot.setAttribute('aria-label', botDisplayName(bot) + ' ' + slotIso);
    slot.addEventListener('click', () => {
     if (typeof cb.onSlotActivate === 'function') cb.onSlotActivate(botId, slotIso, slot);
    });
    slot.addEventListener('keydown', ev => {
     if (ev.key !== 'Enter' && ev.key !== ' ') return;
     ev.preventDefault();
     if (typeof cb.onSlotActivate === 'function') cb.onSlotActivate(botId, slotIso, slot);
    });
    slot.addEventListener('dragover', ev => {
     const types = ev.dataTransfer ? Array.from(ev.dataTransfer.types || []) : [];
     if (!types.includes('application/x-peers-task') && !types.includes('text/plain')) return;
     ev.preventDefault();
     if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'copy';
     slot.classList.add('is-timeblock-target');
    });
    slot.addEventListener('dragleave', ev => {
     if (!ev.relatedTarget || !slot.contains(ev.relatedTarget)) slot.classList.remove('is-timeblock-target');
    });
    slot.addEventListener('drop', ev => {
     ev.preventDefault();
     slot.classList.remove('is-timeblock-target');
     const rawTask = ev.dataTransfer ? (ev.dataTransfer.getData('application/x-peers-task') || ev.dataTransfer.getData('text/plain')) : '';
     if (typeof cb.onTaskDrop === 'function') cb.onTaskDrop(botId, slotIso, rawTask);
    });
    slot.addEventListener('dblclick', () => {
     if (typeof cb.onSlotDblClick === 'function') cb.onSlotDblClick(botId, slotIso);
    });
    slotTrack.appendChild(slot);
   }
   gridRow.appendChild(slotTrack);
   if (viewMode === 'week' && weekBuckets) {
    for (let dayIdx = 0; dayIdx < weekBuckets.length; dayIdx += 1) {
     const bucket = weekBuckets[dayIdx];
     for (let sIdx = 0; sIdx < bucket.length; sIdx += 1) {
      const item = bucket[sIdx];
      const leftPx = dayIdx * WEEK_COL_PX + 6;
      const widthPx = WEEK_COL_PX - 12;
      const topPx = 8 + sIdx * LANE_PITCH;
      const card = buildScheduleCardElement(
       item,
       {
        left: leftPx + 'px',
        width: widthPx + 'px',
        widthPx,
        top: topPx + 'px',
        height: CARD_HEIGHT + 'px',
        heightPx: CARD_HEIGHT,
        timeLabel: formatHm(item.startMs),
        tooltip: buildCardTooltip(item),
       },
       st.selectedId,
       cb.onSelect
      );
      if (card) {
       gridRow.appendChild(card);
       renderedCards += 1;
      }
     }
    }
   } else {
    for (const item of botItems) {
     const visStart = Math.max(item.startMs, rangeStartMs);
     const visEnd = Math.min(item.endMs, rangeEndMs);
     if (visEnd <= visStart) continue;
     const rawLeftPx = ((visStart - rangeStartMs) / 3600000) * DAY_COL_PX;
     const rawWidthPx = ((visEnd - visStart) / 3600000) * DAY_COL_PX - 6;
     const desiredWidthPx = Math.max(148, rawWidthPx);
     const maxLeftPx = Math.max(2, stripWidthPx - Math.min(desiredWidthPx, stripWidthPx - 6) - 4);
     const leftPx = Math.max(2, Math.min(rawLeftPx, maxLeftPx));
     const widthPx = Math.max(40, Math.min(desiredWidthPx, stripWidthPx - leftPx - 4));
     const topPx = 8 + (Number(item.lane) || 0) * LANE_PITCH;
     const roundedWidthPx = Math.round(widthPx);
     const card = buildScheduleCardElement(
      item,
      {
       left: Math.round(leftPx) + 'px',
       width: roundedWidthPx + 'px',
       widthPx: roundedWidthPx,
       top: topPx + 'px',
       height: CARD_HEIGHT + 'px',
       heightPx: CARD_HEIGHT,
       timeLabel: formatHm(item.startMs),
       tooltip: buildCardTooltip(item),
      },
      st.selectedId,
      cb.onSelect
     );
     if (card) {
      gridRow.appendChild(card);
      renderedCards += 1;
     }
    }
   }
   gridEl.appendChild(gridRow);
  }
  if (railRowEl && gridRowEl) rowPairs.push({ rail: railRowEl, grid: gridRowEl, baseHeight: rowHeight });
 }
 for (const pair of rowPairs) {
  pair.rail.style.height = 'auto';
  const railRect = typeof pair.rail.getBoundingClientRect === 'function' ? pair.rail.getBoundingClientRect() : null;
  const railRectHeight = railRect && Number.isFinite(railRect.height) ? railRect.height : 0;
  const railScrollHeight = Number(pair.rail.scrollHeight) || 0;
  const syncedHeight = Math.max(pair.baseHeight, Math.ceil(railRectHeight), Math.ceil(railScrollHeight + 1));
  pair.rail.style.height = syncedHeight + 'px';
  pair.grid.style.height = syncedHeight + 'px';
 }
 if (nowLineEl) {
  const updateNowLineHeight = () => {
   nowLineEl.style.bottom = '';
   nowLineEl.style.height = '';
   const nowTop = nowLineEl.offsetTop || 52;
   const frameContentH = frameEl
    ? Math.max(Number(frameEl.scrollHeight) || 0, Number(frameEl.offsetHeight) || 0)
    : 0;
   const gridContentH = gridEl
    ? (Number(gridEl.offsetTop) || 0) + Math.max(Number(gridEl.scrollHeight) || 0, Number(gridEl.offsetHeight) || 0)
    : 0;
   const scrollContentH = scrollEl ? Number(scrollEl.scrollHeight) || 0 : 0;
   const fullH = Math.max(frameContentH, gridContentH, scrollContentH);
   if (fullH > 0) {
    nowLineEl.style.bottom = 'auto';
    nowLineEl.style.height = Math.max(0, fullH - nowTop) + 'px';
   }
  };
  if (nowMs >= rangeStartMs && nowMs < rangeEndMs) {
   const frac = (nowMs - rangeStartMs) / totalSpan;
   nowLineEl.hidden = false;
   const gridOffset = gridEl && typeof gridEl.offsetLeft === 'number' && gridEl.offsetWidth > 0
    ? (gridEl.offsetLeft + gridEl.offsetWidth * frac)
    : (BOT_COL_PX + stripWidthPx * frac);
   nowLineEl.style.left = Math.round(gridOffset) + 'px';
   updateNowLineHeight();
   if (typeof requestAnimationFrame === 'function') {
    requestAnimationFrame(updateNowLineHeight);
   }
   if (nowPillEl) {
    nowPillEl.textContent = formatHm(nowMs);
   }
  } else {
   nowLineEl.hidden = true;
  }
 }
 if (emptyEl) {
  emptyEl.hidden = renderedCards > 0;
 }
 return {
  renderedCards,
  botCount: sortedBots.length,
  totalBotCount,
  activeBotCount,
  rangeStartMs,
  rangeEndMs,
  viewMode,
  colPx,
  colCount: columns.length,
  stripWidthPx,
  dayBands,
 };
}

function renderScheduleAgendaList(container, data, state, callbacks) {
 const root = container || (typeof document !== 'undefined' ? document : null);
 if (!root) return { renderedCards: 0, dayCount: 0, totalBotCount: 0, activeBotCount: 0, rangeStartMs: 0, rangeEndMs: 0, viewMode: 'agenda', dayKeys: [] };
 const doc = root.ownerDocument || (typeof document !== 'undefined' ? document : null);
 if (!doc) return { renderedCards: 0, dayCount: 0, totalBotCount: 0, activeBotCount: 0, rangeStartMs: 0, rangeEndMs: 0, viewMode: 'agenda', dayKeys: [] };
 const targetEl = (root.id === 'schedAgendaView')
  ? root
  : ((typeof root.querySelector === 'function' ? root.querySelector('#schedAgendaView') : null) || root);
 const payload = data && typeof data === 'object' ? data : {};
 const st = state && typeof state === 'object' ? state : {};
 const cb = callbacks && typeof callbacks === 'object' ? callbacks : {};
 const _t = typeof t === 'function' ? t : (ko) => ko;
 const tz = String(payload.timezone || st.tz || 'Asia/Seoul');
 const nowMs = st.nowMs != null && Number.isFinite(Number(st.nowMs)) ? Number(st.nowMs) : Date.now();
 const getTzParts = ms => {
  try {
   const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: tz,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    second: '2-digit',
    hourCycle: 'h23',
   }).formatToParts(new Date(ms));
   const map = {};
   for (const p of parts) {
    if (p.type !== 'literal') map[p.type] = Number(p.value);
   }
   return {
    year: map.year || 2026,
    month: map.month || 1,
    day: map.day || 1,
    hour: map.hour || 0,
    minute: map.minute || 0,
    second: map.second || 0,
   };
  } catch {
   const d = new Date(ms);
   return {
    year: d.getUTCFullYear(),
    month: d.getUTCMonth() + 1,
    day: d.getUTCDate(),
    hour: d.getUTCHours(),
    minute: d.getUTCMinutes(),
    second: d.getUTCSeconds(),
   };
  }
 };
 const tzWallToUtcMs = (year, month, day, hour, minute) => {
  const guess = Date.UTC(year, month - 1, day, hour, minute, 0, 0);
  const p1 = getTzParts(guess);
  const asUtc1 = Date.UTC(p1.year, p1.month - 1, p1.day, p1.hour, p1.minute, p1.second, 0);
  const step1 = guess - (asUtc1 - guess);
  const p2 = getTzParts(step1);
  const asUtc2 = Date.UTC(p2.year, p2.month - 1, p2.day, p2.hour, p2.minute, p2.second, 0);
  return step1 - (asUtc2 - guess);
 };
 const pad2 = n => String(n).padStart(2, '0');
 const formatHm = ms => {
  const p = getTzParts(ms);
  return pad2(p.hour) + ':' + pad2(p.minute);
 };
 const weekdaysKo = ['일', '월', '화', '수', '목', '금', '토'];
 const weekdaysEn = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
 const formatMd = ms => {
  const p = getTzParts(ms);
  return pad2(p.month) + '/' + pad2(p.day);
 };
 const formatDateTimeLabel = ms => {
  const p = getTzParts(ms);
  const dow = new Date(Date.UTC(p.year, p.month - 1, p.day)).getUTCDay();
  return pad2(p.month) + '/' + pad2(p.day) + ' (' + _t(weekdaysKo[dow], weekdaysEn[dow]) + ') ' + pad2(p.hour) + ':' + pad2(p.minute);
 };
 const statusLabels = { pending: '미완료', done: '완료', hold: '보류', deferred: '이연' };
 const anchorInput = st.anchorDate != null ? (st.anchorDate instanceof Date ? st.anchorDate.getTime() : Date.parse(st.anchorDate)) : nowMs;
 const anchorMs = Number.isFinite(anchorInput) ? anchorInput : nowMs;
 const anchorParts = getTzParts(anchorMs);
 const todayParts = getTzParts(nowMs);
 const dayBands = [];
 const dayBandByKey = new Map();
 for (let dayOffset = -1; dayOffset <= 1; dayOffset += 1) {
  const cur = new Date(Date.UTC(anchorParts.year, anchorParts.month - 1, anchorParts.day + dayOffset));
  const next = new Date(Date.UTC(anchorParts.year, anchorParts.month - 1, anchorParts.day + dayOffset + 1));
  const y = cur.getUTCFullYear(), m = cur.getUTCMonth() + 1, day = cur.getUTCDate();
  const dow = cur.getUTCDay();
  const dayKey = y + '-' + pad2(m) + '-' + pad2(day);
  const isTodayDay = y === todayParts.year && m === todayParts.month && day === todayParts.day;
  const band = {
   dayOffset,
   dayKey,
   headerText: dayKey + ' (' + weekdaysKo[dow] + ')',
   isTodayDay,
   startMs: tzWallToUtcMs(y, m, day, 0, 0),
   endMs: tzWallToUtcMs(next.getUTCFullYear(), next.getUTCMonth() + 1, next.getUTCDate(), 0, 0),
   items: [],
  };
  dayBands.push(band);
  dayBandByKey.set(dayKey, band);
 }
 const rangeStartMs = dayBands[0].startMs;
 const rangeEndMs = dayBands[dayBands.length - 1].endMs;
 const botMap = new Map();
 const rawBots = Array.isArray(payload.bots) ? payload.bots : [];
 for (const b of rawBots) {
  if (!b || b.id == null) continue;
  botMap.set(String(b.id), b);
 }
 const schedules = Array.isArray(payload.schedules) ? payload.schedules : [];
 const prepared = [];
 const activeBotIds = new Set();
 for (const item of schedules) {
  if (!item || typeof item !== 'object') continue;
  const startMs = Date.parse(item.scheduled_at);
  if (!Number.isFinite(startMs)) continue;
  const dur = Number(item.duration_min);
  const durationMin = Number.isFinite(dur) && dur >= 15 ? Math.min(1440, Math.round(dur)) : 60;
  const endMs = startMs + durationMin * 60000;
  if (endMs <= rangeStartMs || startMs >= rangeEndMs) continue;
  const botKey = String(item.bot_id == null ? '' : item.bot_id);
  if (botKey) {
   activeBotIds.add(botKey);
   if (!botMap.has(botKey)) botMap.set(botKey, { id: botKey, name: botKey, alias: botKey, status: 'offline' });
  }
  prepared.push({ item, startMs, endMs, durationMin });
 }
 prepared.sort((a, b) => (a.startMs - b.startMs) || (a.endMs - b.endMs) || String(a.item.id || '').localeCompare(String(b.item.id || '')));
 const totalBotCount = botMap.size;
 const activeBotCount = activeBotIds.size;
 const computeLoad = typeof cb.computeLoad === 'function'
  ? cb.computeLoad
  : (typeof computeBotScheduleLoad === 'function' ? computeBotScheduleLoad : null);
 const loadSummary = computeLoad ? computeLoad(schedules, rangeStartMs, rangeEndMs) : null;
 const loadComplete = st.isComplete !== false;
 const formatLoadMin = minutes => {
  const total = Math.max(0, Math.round(Number(minutes) || 0));
  const hours = Math.floor(total / 60);
  const mins = total % 60;
  if (hours > 0 && mins > 0) return hours + 'h' + mins + 'm';
  if (hours > 0) return hours + 'h';
  return mins + 'm';
 };
 const selectedBotFilter = String(st.botFilter || '').trim();
 const railRawBots = Array.isArray(payload.allBots) ? payload.allBots : rawBots;
 const railBotMap = new Map();
 for (const b of railRawBots) {
  if (!b || b.id == null) continue;
  railBotMap.set(String(b.id), b);
 }
 if (selectedBotFilter && !railBotMap.has(selectedBotFilter)) {
  const fallbackBot = botMap.get(selectedBotFilter) || { id: selectedBotFilter, name: selectedBotFilter, alias: selectedBotFilter, status: 'offline' };
  railBotMap.set(selectedBotFilter, fallbackBot);
 }
 const railSchedulesSource = Array.isArray(payload.railSchedules) ? payload.railSchedules : schedules;
 const railVisibleSchedules = [];
 const railCountByBot = new Map();
 const railMinutesByBot = new Map();
 const railActiveBotIds = new Set();
 for (const item of railSchedulesSource) {
  if (!item || typeof item !== 'object') continue;
  const startMs = Date.parse(item.scheduled_at);
  if (!Number.isFinite(startMs)) continue;
  const dur = Number(item.duration_min);
  const durationMin = Number.isFinite(dur) && dur >= 15 ? Math.min(1440, Math.round(dur)) : 60;
  const endMs = startMs + durationMin * 60000;
  if (endMs <= rangeStartMs || startMs >= rangeEndMs) continue;
  railVisibleSchedules.push(item);
  const botKey = String(item.bot_id == null ? '' : item.bot_id);
  if (botKey) {
   railActiveBotIds.add(botKey);
   railCountByBot.set(botKey, (railCountByBot.get(botKey) || 0) + 1);
   railMinutesByBot.set(botKey, (railMinutesByBot.get(botKey) || 0) + durationMin);
   if (!railBotMap.has(botKey)) railBotMap.set(botKey, { id: botKey, name: botKey, alias: botKey, status: 'offline' });
  }
 }
 const railLoadSummary = computeLoad ? computeLoad(railVisibleSchedules, rangeStartMs, rangeEndMs) : null;
 const botStatusKind = b => {
  const s = String((b && b.status) || '').trim().toLowerCase();
  if (s === 'busy' || s === 'working') return 'busy';
  if (b && (b.online === true || s === 'online')) return 'online';
  return 'offline';
 };
 const botDisplayName = b => String((b && (b.alias || b.name || b.id)) || '');
 const allRailBots = Array.from(railBotMap.values()).sort((a, b) => {
  const aCnt = railCountByBot.get(String(a.id)) || 0;
  const bCnt = railCountByBot.get(String(b.id)) || 0;
  const aHas = aCnt > 0 ? 1 : 0;
  const bHas = bCnt > 0 ? 1 : 0;
  if (aHas !== bHas) return bHas - aHas;
  const aOn = botStatusKind(a) !== 'offline' ? 1 : 0;
  const bOn = botStatusKind(b) !== 'offline' ? 1 : 0;
  if (aOn !== bOn) return bOn - aOn;
  return botDisplayName(a).localeCompare(botDisplayName(b));
 });
 const wantActiveOnly = Boolean(st.activeBotsOnly);
 const activeRailBots = allRailBots.filter(b => {
  const id = String(b.id);
  return (railCountByBot.get(id) || 0) > 0 || (selectedBotFilter !== '' && id === selectedBotFilter);
 });
 const visibleRailBots = (wantActiveOnly && activeRailBots.length > 0) ? activeRailBots : allRailBots;
 const railTotalBotCount = Array.isArray(payload.allBots) ? railBotMap.size : totalBotCount;
 const railActiveBotCount = Array.isArray(payload.railSchedules) ? railActiveBotIds.size : activeBotCount;
 const railEl = (typeof root.querySelector === 'function' && root.querySelector('#schedAgendaRail'))
  || (typeof doc.getElementById === 'function' ? doc.getElementById('schedAgendaRail') : null);
 if (railEl) {
  railEl.setAttribute('aria-label', _t('봇별 일정 필터 목록', 'Bot schedule filter list'));
  railEl.replaceChildren();
  const railHead = doc.createElement('div');
  railHead.className = 'sched-agenda-rail-head';
  const railHeadTitle = doc.createElement('span');
  railHeadTitle.textContent = _t('봇', 'Bots');
  const railHeadCount = doc.createElement('span');
  railHeadCount.className = 'sched-agenda-rail-head-count';
  railHeadCount.textContent = String(visibleRailBots.length);
  railHead.appendChild(railHeadTitle);
  railHead.appendChild(railHeadCount);
  railEl.appendChild(railHead);
  const railList = doc.createElement('div');
  railList.className = 'sched-agenda-rail-list';
  let railTotalMin = 0;
  if (railLoadSummary && railLoadSummary.byBot) {
   for (const statsObj of Object.values(railLoadSummary.byBot)) {
    railTotalMin += Number(statsObj && statsObj.totalMin) || 0;
   }
  } else {
   for (const mins of railMinutesByBot.values()) railTotalMin += mins;
  }
  const railTotalCount = railVisibleSchedules.length;
  const allBtn = doc.createElement('button');
  allBtn.type = 'button';
  allBtn.className = 'sched-agenda-rail-row' + (!selectedBotFilter ? ' is-active' : '');
  allBtn.setAttribute('data-bot-id', '');
  allBtn.setAttribute('aria-pressed', String(!selectedBotFilter));
  const allDot = doc.createElement('span');
  allDot.className = 'sched-status-dot';
  allDot.setAttribute('aria-hidden', 'true');
  allDot.style.color = 'var(--sched-accent)';
  const allMain = doc.createElement('span');
  allMain.className = 'sched-agenda-rail-main';
  const allName = doc.createElement('span');
  allName.className = 'sched-agenda-rail-name';
  allName.textContent = _t('전체 봇', 'All bots');
  const allSub = doc.createElement('span');
  allSub.className = 'sched-agenda-rail-sub';
  if (!loadComplete) {
   allSub.textContent = _t('확인 중…', 'Checking…');
  } else if (railTotalCount === 0) {
   allSub.textContent = _t('0건 · 여유', '0 · Free');
  } else {
   allSub.textContent = (railTotalCount + _t('건', '')) + ' · ' + formatLoadMin(railTotalMin);
  }
  allMain.appendChild(allName);
  allMain.appendChild(allSub);
  const allCnt = doc.createElement('span');
  allCnt.className = 'sched-agenda-rail-count';
  allCnt.textContent = String(railTotalCount);
  allBtn.appendChild(allDot);
  allBtn.appendChild(allMain);
  allBtn.appendChild(allCnt);
  allBtn.addEventListener('click', () => {
   if (typeof cb.onBotFilterChange === 'function') cb.onBotFilterChange('');
  });
  railList.appendChild(allBtn);
  for (const bot of visibleRailBots) {
   const botId = String(bot.id);
   const isSelectedBot = selectedBotFilter !== '' && selectedBotFilter === botId;
   const botCount = railCountByBot.get(botId) || 0;
   const stats = railLoadSummary && railLoadSummary.byBot ? railLoadSummary.byBot[botId] : null;
   const botTotalMin = stats ? (Number(stats.totalMin) || 0) : (railMinutesByBot.get(botId) || 0);
   const statusKind = botStatusKind(bot);
   const rowBtn = doc.createElement('button');
   rowBtn.type = 'button';
   rowBtn.className = 'sched-agenda-rail-row' + (isSelectedBot ? ' is-active' : '');
   rowBtn.setAttribute('data-bot-id', botId);
   rowBtn.setAttribute('aria-pressed', String(isSelectedBot));
   const dot = doc.createElement('span');
   dot.className = 'sched-status-dot';
   dot.setAttribute('aria-hidden', 'true');
   dot.setAttribute('data-bot-status', statusKind);
   dot.style.color = statusKind === 'busy'
    ? 'var(--sched-status-hold)'
    : (statusKind === 'online' ? 'var(--sched-status-done)' : 'var(--sched-muted)');
   const mainEl = doc.createElement('span');
   mainEl.className = 'sched-agenda-rail-main';
   const nameEl = doc.createElement('span');
   nameEl.className = 'sched-agenda-rail-name';
   const label = botDisplayName(bot);
   nameEl.textContent = label;
   const subEl = doc.createElement('span');
   subEl.className = 'sched-agenda-rail-sub';
   if (!loadComplete) {
    subEl.textContent = _t('확인 중…', 'Checking…');
   } else if (botCount === 0) {
    subEl.textContent = _t('0건 · 여유', '0 · Free');
   } else {
    subEl.textContent = (botCount + _t('건', '')) + ' · ' + formatLoadMin(botTotalMin);
   }
   mainEl.appendChild(nameEl);
   mainEl.appendChild(subEl);
   const cntEl = doc.createElement('span');
   cntEl.className = 'sched-agenda-rail-count';
   cntEl.textContent = String(botCount);
   rowBtn.appendChild(dot);
   rowBtn.appendChild(mainEl);
   rowBtn.appendChild(cntEl);
   if (loadComplete && stats && stats.overlapMin > 0) {
    const loadWrap = doc.createElement('span');
    loadWrap.className = 'sched-agenda-rail-load';
    const overlapPill = doc.createElement('span');
    overlapPill.className = 'sched-bot-overlap-pill';
    overlapPill.textContent = _t('중복 ', 'Overlap ') + formatLoadMin(stats.overlapMin);
    loadWrap.appendChild(overlapPill);
    rowBtn.appendChild(loadWrap);
   }
   rowBtn.title = label + ' · ' + subEl.textContent;
   rowBtn.addEventListener('click', () => {
    if (typeof cb.onBotFilterChange === 'function') cb.onBotFilterChange(isSelectedBot ? '' : botId);
   });
   railList.appendChild(rowBtn);
  }
  railEl.appendChild(railList);
 }
 if (targetEl._schedChamferRO && typeof targetEl._schedChamferRO.disconnect === 'function') {
  targetEl._schedChamferRO.disconnect();
  targetEl._schedChamferRO = null;
 }
 const rawUpcoming = Array.isArray(payload.upcomingSchedules) ? payload.upcomingSchedules : [];
 const upcomingItems = [];
 const primaryIds = new Set();
 for (const pEntry of prepared) {
  if (pEntry && pEntry.item && pEntry.item.id != null) primaryIds.add(String(pEntry.item.id));
 }
 const seenUpcomingIds = new Set();
 for (const item of rawUpcoming) {
  if (!item || typeof item !== 'object') continue;
  const startMs = Date.parse(item.scheduled_at);
  if (!Number.isFinite(startMs) || startMs < rangeEndMs) continue;
  const itemId = item.id != null ? String(item.id) : '';
  if (itemId && (primaryIds.has(itemId) || seenUpcomingIds.has(itemId))) continue;
  const dur = Number(item.duration_min);
  const durationMin = Number.isFinite(dur) && dur >= 15 ? Math.min(1440, Math.round(dur)) : 60;
  const endMs = startMs + durationMin * 60000;
  if (itemId) seenUpcomingIds.add(itemId);
  upcomingItems.push({ item, startMs, endMs, durationMin });
 }
 upcomingItems.sort((a, b) => (a.startMs - b.startMs) || (a.endMs - b.endMs) || String(a.item.id || '').localeCompare(String(b.item.id || '')));
 const svgNs = 'http://www.w3.org/2000/svg';
 const buildAgendaChamferGeom = (rawW, rawH) => {
  const w = Math.max(24, Math.round((Number(rawW) || 320) * 100) / 100);
  const h = Math.max(24, Math.round((Number(rawH) || 76) * 100) / 100);
  const c = 10;
  const r = 7;
  const pad = 0.75;
  const gap = 3;
  const fmt = n => String(Math.round(n * 100) / 100);
  const d = [
   'M ' + fmt(pad + r) + ' ' + fmt(pad),
   'L ' + fmt(w - pad - c) + ' ' + fmt(pad),
   'L ' + fmt(w - pad) + ' ' + fmt(pad + c),
   'L ' + fmt(w - pad) + ' ' + fmt(h - pad - r),
   'Q ' + fmt(w - pad) + ' ' + fmt(h - pad) + ' ' + fmt(w - pad - r) + ' ' + fmt(h - pad),
   'L ' + fmt(pad + r) + ' ' + fmt(h - pad),
   'Q ' + fmt(pad) + ' ' + fmt(h - pad) + ' ' + fmt(pad) + ' ' + fmt(h - pad - r),
   'L ' + fmt(pad) + ' ' + fmt(pad + r),
   'Q ' + fmt(pad) + ' ' + fmt(pad) + ' ' + fmt(pad + r) + ' ' + fmt(pad),
   'Z',
  ].join(' ');
  const pts = fmt(w - c + gap) + ',' + fmt(pad) + ' ' + fmt(w - pad) + ',' + fmt(pad) + ' ' + fmt(w - pad) + ',' + fmt(c - gap);
  return { w: fmt(w), h: fmt(h), d, pts };
 };
 const defaultAgendaGeom = buildAgendaChamferGeom(320, 76);
 let agendaRo = null;
 const ensureAgendaRo = () => {
  if (agendaRo || typeof ResizeObserver !== 'function') return agendaRo;
  agendaRo = new ResizeObserver(entries => {
   for (const entry of entries) {
    const el = entry && entry.target;
    if (!el || typeof el.querySelector !== 'function') continue;
    const svgEl = el.querySelector('.sched-chamfer-svg');
    if (!svgEl) continue;
    const box = entry && entry.borderBoxSize && entry.borderBoxSize[0];
    const bw = Math.round(box ? box.inlineSize : (el.offsetWidth || (entry && entry.contentRect ? entry.contentRect.width : 0)));
    const bh = Math.round(box ? box.blockSize : (el.offsetHeight || (entry && entry.contentRect ? entry.contentRect.height : 0)));
    if (bw < 24 || bh < 24) continue;
    const g = buildAgendaChamferGeom(bw, bh);
    svgEl.setAttribute('viewBox', '0 0 ' + g.w + ' ' + g.h);
    const bgP = svgEl.querySelector('.sched-chamfer-bg');
    const hvP = svgEl.querySelector('.sched-chamfer-hover');
    const trI = svgEl.querySelector('.sched-chamfer-tri');
    const trA = svgEl.querySelector('.sched-chamfer-tri-active');
    if (bgP) bgP.setAttribute('d', g.d);
    if (hvP) hvP.setAttribute('d', g.d);
    if (trI) trI.setAttribute('points', g.pts);
    if (trA) trA.setAttribute('points', g.pts);
   }
  });
  targetEl._schedChamferRO = agendaRo;
  return agendaRo;
 };
 const buildAgendaCardElement = (entry, timeText) => {
  const item = entry.item;
  const statusRaw = String(item.status || 'pending').trim().toLowerCase();
  const status = (statusRaw === 'done' || statusRaw === 'hold' || statusRaw === 'deferred') ? statusRaw : 'pending';
  const isSelected = st.selectedId != null && String(st.selectedId) !== '' && String(item.id) === String(st.selectedId);
  const botKey = String(item.bot_id == null ? '' : item.bot_id);
  const botObj = botMap.get(botKey) || railBotMap.get(botKey);
  const botLabel = botObj ? String(botObj.alias || botObj.name || botObj.id) : String(item.bot_id || '—');
  const themeText = String(item.theme || '').trim();
  const titleText = String(item.title || '').trim();
  const whyText = String(item.why || '').trim();
  const btn = doc.createElement('button');
  btn.type = 'button';
  btn.className = 'sched-agenda-card sched-st-' + status + (isSelected ? ' is-selected' : '');
  btn.setAttribute('data-schedule-id', String(item.id == null ? '' : item.id));
  btn.setAttribute('data-schedule-status', status);
  btn.setAttribute('data-schedule-bot', botKey);
  btn.setAttribute('aria-pressed', String(isSelected));
  const ariaParts = [timeText, botLabel];
  if (themeText) ariaParts.push('[' + themeText + ']');
  if (titleText) ariaParts.push(titleText);
  ariaParts.push(statusLabels[status] || status);
  btn.setAttribute('aria-label', ariaParts.join(' · '));
  const chamferSvg = doc.createElementNS(svgNs, 'svg');
  chamferSvg.setAttribute('class', 'sched-chamfer-svg');
  chamferSvg.setAttribute('aria-hidden', 'true');
  chamferSvg.setAttribute('viewBox', '0 0 ' + defaultAgendaGeom.w + ' ' + defaultAgendaGeom.h);
  chamferSvg.setAttribute('preserveAspectRatio', 'none');
  const bgPath = doc.createElementNS(svgNs, 'path');
  bgPath.setAttribute('class', 'sched-chamfer-bg');
  bgPath.setAttribute('d', defaultAgendaGeom.d);
  bgPath.setAttribute('vector-effect', 'non-scaling-stroke');
  const hoverPath = doc.createElementNS(svgNs, 'path');
  hoverPath.setAttribute('class', 'sched-chamfer-hover');
  hoverPath.setAttribute('d', defaultAgendaGeom.d);
  hoverPath.setAttribute('vector-effect', 'non-scaling-stroke');
  const triIdle = doc.createElementNS(svgNs, 'polygon');
  triIdle.setAttribute('class', 'sched-chamfer-tri');
  triIdle.setAttribute('points', defaultAgendaGeom.pts);
  const triActive = doc.createElementNS(svgNs, 'polygon');
  triActive.setAttribute('class', 'sched-chamfer-tri-active');
  triActive.setAttribute('points', defaultAgendaGeom.pts);
  chamferSvg.appendChild(bgPath);
  chamferSvg.appendChild(hoverPath);
  chamferSvg.appendChild(triIdle);
  chamferSvg.appendChild(triActive);
  btn.appendChild(chamferSvg);
  const topRow = doc.createElement('span');
  topRow.className = 'sched-agenda-card-top';
  const timeEl = doc.createElement('span');
  timeEl.className = 'sched-agenda-time sched-time';
  timeEl.textContent = timeText;
  topRow.appendChild(timeEl);
  const botBadge = doc.createElement('span');
  botBadge.className = 'sched-agenda-bot';
  const dot = doc.createElement('span');
  dot.className = 'sched-card-status-dot';
  dot.setAttribute('aria-hidden', 'true');
  const radar = doc.createElement('span');
  radar.className = 'sched-radar-ring';
  radar.setAttribute('aria-hidden', 'true');
  dot.appendChild(radar);
  const botNameSpan = doc.createElement('span');
  botNameSpan.textContent = botLabel;
  botBadge.appendChild(dot);
  botBadge.appendChild(botNameSpan);
  topRow.appendChild(botBadge);
  if (themeText) {
   const themeEl = doc.createElement('span');
   themeEl.className = 'sched-agenda-theme';
   themeEl.textContent = themeText;
   topRow.appendChild(themeEl);
  }
  if (status === 'deferred') {
   const defEl = doc.createElement('span');
   defEl.className = 'sched-agenda-deferred';
   defEl.setAttribute('aria-hidden', 'true');
   defEl.textContent = '↪';
   topRow.appendChild(defEl);
  }
  btn.appendChild(topRow);
  const titleEl = doc.createElement('span');
  titleEl.className = 'sched-agenda-title';
  titleEl.textContent = (typeof formatScheduleDisplayTitle === 'function' ? formatScheduleDisplayTitle(titleText, themeText) : titleText) || '—';
  btn.appendChild(titleEl);
  if (whyText) {
   const whyEl = doc.createElement('span');
   whyEl.className = 'sched-agenda-why';
   whyEl.textContent = whyText;
   btn.appendChild(whyEl);
  }
  if (typeof decorateScheduleTopicElement === 'function') decorateScheduleTopicElement(btn, item);
  btn.addEventListener('click', event => {
   if (event && typeof event.stopPropagation === 'function') event.stopPropagation();
   if (typeof cb.onSelect === 'function') cb.onSelect(item, btn);
  });
  return btn;
 };
 function appendUpcomingAgendaSection(hostEl, upcomingList) {
  if (!hostEl || !Array.isArray(upcomingList) || !upcomingList.length) return;
  const sectionEl = doc.createElement('section');
  sectionEl.className = 'sched-agenda-upcoming';
  sectionEl.setAttribute('aria-label', _t('다가오는 예정 일정', 'Upcoming schedules'));
  const headEl = doc.createElement('div');
  headEl.className = 'sched-agenda-upcoming-head';
  const titleSpan = doc.createElement('span');
  titleSpan.className = 'sched-agenda-upcoming-title';
  titleSpan.textContent = _t('다가오는 예정 (' + upcomingList.length + '건)', 'Upcoming (' + upcomingList.length + ')');
  const firstMd = formatMd(upcomingList[0].startMs);
  const lastMd = formatMd(upcomingList[upcomingList.length - 1].startMs);
  const rangeSpan = doc.createElement('span');
  rangeSpan.className = 'sched-agenda-upcoming-range';
  rangeSpan.textContent = firstMd === lastMd ? firstMd : (firstMd + ' ~ ' + lastMd);
  headEl.appendChild(titleSpan);
  headEl.appendChild(rangeSpan);
  sectionEl.appendChild(headEl);
  const listEl = doc.createElement('div');
  listEl.className = 'sched-agenda-list';
  const ro = ensureAgendaRo();
  for (const entry of upcomingList) {
   const btn = buildAgendaCardElement(entry, formatDateTimeLabel(entry.startMs));
   listEl.appendChild(btn);
   if (ro) ro.observe(btn);
  }
  sectionEl.appendChild(listEl);
  hostEl.appendChild(sectionEl);
 }
 targetEl.replaceChildren();
 if (!prepared.length) {
  const emptyBox = doc.createElement('div');
  emptyBox.className = 'sched-agenda-empty';
  const heading = doc.createElement('h2');
  heading.textContent = _t('아직 표시할 일정이 없습니다', 'No schedules in this range');
  const desc = doc.createElement('p');
  desc.textContent = _t('허브봇에게 현재 업무를 바탕으로 일정표를 채우게 하거나, 직접 첫 일정을 추가할 수 있습니다.', 'Ask HubBot to organize your schedule from current tasks, or add one directly.');
  const actions = doc.createElement('div');
  actions.className = 'sched-empty-actions';
  const fillBtn = doc.createElement('button');
  fillBtn.type = 'button';
  fillBtn.className = 'sched-empty-btn primary';
  fillBtn.setAttribute('data-sched-agenda-action', 'fill');
  fillBtn.textContent = _t('허브봇에게 일정 정리 요청', 'Ask HubBot to organize');
  fillBtn.addEventListener('click', () => { if (typeof cb.onEmptyFill === 'function') cb.onEmptyFill(); });
  const addBtn = doc.createElement('button');
  addBtn.type = 'button';
  addBtn.className = 'sched-empty-btn';
  addBtn.setAttribute('data-sched-agenda-action', 'add');
  addBtn.textContent = _t('+ 직접 일정 추가', '+ Add schedule');
  addBtn.addEventListener('click', () => { if (typeof cb.onEmptyAdd === 'function') cb.onEmptyAdd(); });
  actions.appendChild(fillBtn);
  actions.appendChild(addBtn);
  emptyBox.appendChild(heading);
  emptyBox.appendChild(desc);
  emptyBox.appendChild(actions);
  targetEl.appendChild(emptyBox);
  appendUpcomingAgendaSection(targetEl, upcomingItems);
  return { renderedCards: 0, dayCount: 0, totalBotCount: railTotalBotCount, activeBotCount: railActiveBotCount, rangeStartMs, rangeEndMs, viewMode: 'agenda', dayKeys: [], upcomingCount: upcomingItems.length };
 }
 if (loadSummary) {
  const strip = doc.createElement('div');
  strip.className = 'sched-agenda-load-strip';
  const sortedLoadBots = Array.from(botMap.values()).sort((a, b) => String((a && (a.alias || a.name || a.id)) || '').localeCompare(String((b && (b.alias || b.name || b.id)) || '')));
  for (const bot of sortedLoadBots) {
   if (!bot || bot.id == null) continue;
   const botId = String(bot.id);
   const stats = loadSummary.byBot[botId] || { doneMin: 0, scheduledMin: 0, totalMin: 0, overlapMin: 0, conflictCount: 0 };
   const itemEl = doc.createElement('span');
   itemEl.className = 'sched-agenda-load-item';
   const botEl = doc.createElement('span');
   botEl.className = 'sched-agenda-load-bot';
   const botLabel = String(bot.alias || bot.name || bot.id);
   botEl.textContent = botLabel;
   itemEl.appendChild(botEl);
   const textEl = doc.createElement('span');
   if (!loadComplete) {
    textEl.textContent = _t('확인 중…', 'Checking…');
   } else if (!(stats.totalMin > 0)) {
    textEl.textContent = _t('여유', 'Free');
   } else {
    textEl.textContent = _t('예약 ', 'Plan ') + formatLoadMin(stats.scheduledMin) + ' · ' + _t('완료 ', 'Done ') + formatLoadMin(stats.doneMin);
   }
   itemEl.appendChild(textEl);
   if (loadComplete && stats.overlapMin > 0) {
    const pill = doc.createElement('span');
    pill.className = 'sched-bot-overlap-pill';
    pill.textContent = _t('중복 ', 'Overlap ') + formatLoadMin(stats.overlapMin);
    itemEl.appendChild(pill);
   }
   const detailText = !loadComplete
    ? _t('일정 부하를 확인하는 중입니다.', 'Checking schedule load.')
    : _t('예약 ', 'Plan ') + formatLoadMin(stats.scheduledMin) + ' · ' + _t('완료 ', 'Done ') + formatLoadMin(stats.doneMin) + ' · ' + _t('중복 ', 'Overlap ') + formatLoadMin(stats.overlapMin) + ' · ' + _t('충돌 쌍 ', 'Conflict pairs ') + String(stats.conflictCount);
   itemEl.title = botLabel + ': ' + detailText;
   itemEl.setAttribute('aria-label', itemEl.title);
   strip.appendChild(itemEl);
  }
  if (strip.childNodes.length) targetEl.appendChild(strip);
 }
 for (const entry of prepared) {
  const clampedMs = Math.max(entry.startMs, rangeStartMs);
  const p = getTzParts(clampedMs);
  const key = p.year + '-' + pad2(p.month) + '-' + pad2(p.day);
  const band = dayBandByKey.get(key) || dayBands[0];
  band.items.push(entry);
 }
 const dayKeys = [];
 let renderedCards = 0;
 const ro = ensureAgendaRo();
 for (const band of dayBands) {
  if (!band.items.length) continue;
  dayKeys.push(band.dayKey);
  const groupEl = doc.createElement('div');
  groupEl.className = 'sched-agenda-day' + (band.isTodayDay ? ' is-today-day' : '');
  groupEl.setAttribute('data-day-key', band.dayKey);
  const headEl = doc.createElement('div');
  headEl.className = 'sched-agenda-day-head';
  const labelWrap = doc.createElement('div');
  labelWrap.className = 'sched-agenda-day-label';
  const dateText = doc.createElement('span');
  dateText.textContent = band.headerText;
  labelWrap.appendChild(dateText);
  if (band.isTodayDay) {
   const todayPill = doc.createElement('span');
   todayPill.className = 'sched-agenda-today-pill';
   todayPill.textContent = _t('오늘', 'Today');
   labelWrap.appendChild(todayPill);
  }
  const countEl = doc.createElement('span');
  countEl.className = 'sched-agenda-day-count';
  countEl.textContent = band.items.length + _t('건', '');
  headEl.appendChild(labelWrap);
  headEl.appendChild(countEl);
  groupEl.appendChild(headEl);
  const listEl = doc.createElement('div');
  listEl.className = 'sched-agenda-list';
  for (const entry of band.items) {
   const timeRange = formatHm(entry.startMs) + '–' + formatHm(entry.endMs);
   const btn = buildAgendaCardElement(entry, timeRange);
   listEl.appendChild(btn);
   if (ro) ro.observe(btn);
   renderedCards += 1;
  }
  groupEl.appendChild(listEl);
  targetEl.appendChild(groupEl);
 }
 appendUpcomingAgendaSection(targetEl, upcomingItems);
 return {
  renderedCards,
  dayCount: dayKeys.length,
  totalBotCount: railTotalBotCount,
  activeBotCount: railActiveBotCount,
  rangeStartMs,
  rangeEndMs,
  viewMode: 'agenda',
  dayKeys,
  upcomingCount: upcomingItems.length,
 };
}

