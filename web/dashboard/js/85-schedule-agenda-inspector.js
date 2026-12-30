// --- Voice transcript evidence & approval-gated task proposals ---
var voiceReviewState = {
 transcripts: [],
 selectedTranscriptId: null,
 detail: null,
 loadGen: 0,
 deciding: false,
};

function voiceReviewRoomId() {
 const rid = typeof activeRoomId === 'string' ? activeRoomId.trim() : '';
 return rid && rid !== 'all' && rid !== 'history' ? rid : '';
}

function voiceReviewStatus(message, kind = 'info') {
 const box = $('voiceReviewStatus');
 if (!box) return;
 const textValue = String(message || '');
 box.hidden = !textValue;
 box.textContent = textValue;
 box.className = 'inline-status' + (kind === 'success' ? ' success' : kind === 'error' ? ' error' : '');
}

function voiceReviewFormatTime(iso) {
 const ms = Date.parse(String(iso || ''));
 if (!Number.isFinite(ms)) return '—';
 try {
  return new Intl.DateTimeFormat(t('ko-KR', 'en-US'), { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date(ms));
 } catch {
  return new Date(ms).toISOString();
 }
}

function voiceReviewTimingLabel(transcript, proposal) {
 const segments = transcript && Array.isArray(transcript.segments) ? transcript.segments : [];
 const seq = Number(proposal && proposal.evidence_segment_seq);
 const segment = segments.find(item => Number(item && item.seq) === seq);
 const mode = transcript && transcript.timing_mode ? String(transcript.timing_mode) : 'unavailable';
 const modeLabel = mode === 'measured'
  ? t('측정된 시간', 'measured timing')
  : mode === 'approximate_point'
    ? t('대략 시점', 'approximate point')
    : t('시간 정보 없음', 'timing unavailable');
 if (segment && Number.isInteger(Number(segment.start_ms))) {
  const sec = Math.max(0, Math.round(Number(segment.start_ms) / 1000));
  const mm = Math.floor(sec / 60);
  const ss = sec % 60;
  return modeLabel + ' · ' + String(mm).padStart(2, '0') + ':' + String(ss).padStart(2, '0');
 }
 return modeLabel;
}

function voiceReviewEvidenceSegment(transcript, proposal) {
 const segments = transcript && Array.isArray(transcript.segments) ? transcript.segments : [];
 const seq = Number(proposal && proposal.evidence_segment_seq);
 return segments.find(item => Number(item && item.seq) === seq) || null;
}

function voiceReviewTasksForRoom(roomId) {
 const src = typeof latest === 'object' && latest && Array.isArray(latest.tasks) ? latest.tasks : [];
 return src.filter(task => task && String(task.room_id || '') === String(roomId) && String(task.status || '') !== 'done');
}

function renderVoiceTranscriptList() {
 const listEl = $('voiceTranscriptList');
 if (!listEl) return;
 listEl.replaceChildren();
 const rows = Array.isArray(voiceReviewState.transcripts) ? voiceReviewState.transcripts : [];
 if (!rows.length) {
  listEl.append(el('div', 'voice-review-empty', t('이 방에 저장된 음성 기록이 없습니다.', 'No saved voice transcripts in this room.')));
  return;
 }
 for (const row of rows) {
  const btn = el('button', 'voice-review-item' + (Number(voiceReviewState.selectedTranscriptId) === Number(row.id) ? ' active' : ''));
  btn.type = 'button';
  const title = el('strong', '', voiceReviewFormatTime(row.created_at || row.ended_at || row.started_at));
  const meta = el('div', 'voice-proposal-meta', String(row.source || 'voice') + ' · ' + t('발화', 'segments') + ' ' + String(row.segment_count || 0));
  const pending = Number(row.pending_proposals) || 0;
  if (pending > 0) meta.textContent += ' · ' + t('제안 ' + pending + '건', pending + ' proposals');
  if (row.incomplete) meta.textContent += ' · ' + t('일부 생략', 'truncated');
  btn.append(title, meta);
  btn.addEventListener('click', () => { void loadVoiceTranscriptDetail(row.id); });
  listEl.append(btn);
 }
}

function voiceProposalStatusLabel(status) {
 const key = String(status || 'pending');
 if (key === 'accepted') return t('작업 생성됨', 'created');
 if (key === 'updated') return t('기존 작업 반영됨', 'updated');
 if (key === 'dismissed') return t('무시됨', 'dismissed');
 return t('승인 대기', 'pending');
}

function renderVoiceProposalDetail() {
 const detailEl = $('voiceProposalDetail');
 if (!detailEl) return;
 detailEl.replaceChildren();
 const detail = voiceReviewState.detail;
 const transcript = detail && detail.transcript && typeof detail.transcript === 'object' ? detail.transcript : null;
 if (!transcript) {
  detailEl.append(el('div', 'voice-review-empty', t('왼쪽에서 음성 기록을 선택해 주세요.', 'Choose a voice transcript on the left.')));
  return;
 }
 const head = el('div', 'voice-proposal-card');
 head.append(
  el('strong', '', t('통화 기록 #', 'Transcript #') + String(transcript.id)),
  el('div', 'voice-proposal-meta', voiceReviewFormatTime(transcript.started_at) + ' — ' + voiceReviewFormatTime(transcript.ended_at) + ' · ' + String(transcript.source || '') + ' · ' + String(transcript.provenance || '')),
 );
 if (transcript.summary) head.append(el('div', '', String(transcript.summary)));
 if (transcript.incomplete) head.append(el('div', 'voice-proposal-meta', t('저장 한도로 일부 발화가 생략되었습니다.', 'Some turns were omitted because of retention bounds.')));
 detailEl.append(head);
 const proposals = Array.isArray(detail.proposals) ? detail.proposals : [];
 if (!proposals.length) {
  detailEl.append(el('div', 'voice-review-empty', t('이 통화에서 승인 대기 중인 작업 제안이 없습니다.', 'No task proposals were extracted from this call.')));
  return;
 }
 for (const proposal of proposals) {
  const card = el('article', 'voice-proposal-card' + (String(proposal.status || 'pending') === 'pending' ? '' : ' is-decided'));
  card.dataset.proposalId = String(proposal.id);
  const title = el('strong', '', String(proposal.title || t('음성 작업 제안', 'Voice task proposal')));
  const statusLine = el('div', 'voice-proposal-meta', voiceProposalStatusLabel(proposal.status) + ' · ' + voiceReviewTimingLabel(transcript, proposal));
  const quote = el('blockquote', 'voice-proposal-quote', String(proposal.evidence_quote || ''));
  const segment = voiceReviewEvidenceSegment(transcript, proposal);
  const quoteMeta = el('div', 'voice-proposal-meta');
  if (segment) quoteMeta.textContent = t('원문 발화 #' + String(segment.seq), 'source turn #' + String(segment.seq)) + ' · ' + String(segment.speaker || 'human');
  else quoteMeta.textContent = t('원문 발화를 찾을 수 없습니다', 'source turn unavailable');
  card.append(title, statusLine, quote, quoteMeta);
  if (String(proposal.status || 'pending') === 'pending') {
   const actions = el('div', 'voice-proposal-actions');
   const createBtn = el('button', '', t('작업 생성', 'Create task'));
   createBtn.type = 'button';
   createBtn.addEventListener('click', () => { void decideVoiceProposal(proposal, 'create', {}); });
   const picker = document.createElement('select');
   picker.setAttribute('aria-label', t('반영할 기존 작업 선택', 'Choose an existing task'));
   const emptyOpt = document.createElement('option');
   emptyOpt.value = '';
   emptyOpt.textContent = t('기존 작업 선택…', 'Choose task…');
   picker.appendChild(emptyOpt);
   for (const task of voiceReviewTasksForRoom(voiceReviewRoomId())) {
    const opt = document.createElement('option');
    opt.value = String(task.id);
    opt.textContent = '#' + String(task.id) + ' ' + String(task.title || '').slice(0, 56);
    picker.appendChild(opt);
   }
   const updateBtn = el('button', '', t('기존 작업 반영', 'Apply to task'));
   updateBtn.type = 'button';
   updateBtn.addEventListener('click', () => {
    const taskId = Number(picker.value);
    if (!Number.isInteger(taskId) || taskId <= 0) {
     voiceReviewStatus(t('반영할 기존 작업을 먼저 선택해 주세요.', 'Choose an existing task first.'), 'error');
     return;
    }
    void decideVoiceProposal(proposal, 'update', { task_id: taskId });
   });
   const dismissBtn = el('button', '', t('무시', 'Dismiss'));
   dismissBtn.type = 'button';
   dismissBtn.addEventListener('click', () => { void decideVoiceProposal(proposal, 'dismiss', {}); });
   actions.append(createBtn, picker, updateBtn, dismissBtn);
   card.append(actions);
  } else if (proposal.result_task_id) {
   card.append(el('div', 'voice-proposal-meta', t('연결된 작업 #', 'Linked task #') + String(proposal.result_task_id)));
  }
  detailEl.append(card);
 }
}

async function loadVoiceTranscriptDetail(id) {
 const numeric = Number(id);
 if (!Number.isInteger(numeric) || numeric <= 0) return;
 const gen = ++voiceReviewState.loadGen;
 voiceReviewState.selectedTranscriptId = numeric;
 renderVoiceTranscriptList();
 voiceReviewStatus(t('음성 근거를 불러오는 중…', 'Loading voice evidence…'));
 try {
  const detail = await api('/api/voice/transcripts/' + encodeURIComponent(String(numeric)));
  if (gen !== voiceReviewState.loadGen) return;
  voiceReviewState.detail = detail;
  voiceReviewStatus('');
  renderVoiceProposalDetail();
 } catch (err) {
  if (gen !== voiceReviewState.loadGen) return;
  voiceReviewState.detail = null;
  voiceReviewStatus(String(err && err.message ? err.message : err), 'error');
  renderVoiceProposalDetail();
 }
}

async function loadVoiceTranscripts() {
 const roomId = voiceReviewRoomId();
 const gen = ++voiceReviewState.loadGen;
 voiceReviewState.transcripts = [];
 voiceReviewState.detail = null;
 renderVoiceTranscriptList();
 renderVoiceProposalDetail();
 if (!roomId) {
  voiceReviewStatus(t('전체 대화방이 아니라 구체적인 대화방을 열어 주세요.', 'Open a concrete room rather than the all-room view.'), 'error');
  return;
 }
 voiceReviewStatus(t('음성 기록을 불러오는 중…', 'Loading voice transcripts…'));
 try {
  const resp = await api('/api/voice/transcripts?' + new URLSearchParams({ room_id: roomId, limit: '20' }).toString());
  if (gen !== voiceReviewState.loadGen) return;
  voiceReviewState.transcripts = Array.isArray(resp && resp.transcripts) ? resp.transcripts : [];
  voiceReviewStatus('');
  renderVoiceTranscriptList();
  const firstPending = voiceReviewState.transcripts.find(row => Number(row.pending_proposals) > 0) || voiceReviewState.transcripts[0];
  if (firstPending) await loadVoiceTranscriptDetail(firstPending.id);
  else renderVoiceProposalDetail();
 } catch (err) {
  if (gen !== voiceReviewState.loadGen) return;
  voiceReviewStatus(String(err && err.message ? err.message : err), 'error');
 }
}

async function decideVoiceProposal(proposal, action, extra) {
 if (!proposal || voiceReviewState.deciding) return;
 voiceReviewState.deciding = true;
 voiceReviewStatus(t('제안 결정을 저장하는 중…', 'Saving proposal decision…'));
 try {
  const body = { action, ...(extra && typeof extra === 'object' ? extra : {}) };
  if (action === 'create' && proposal.suggested_bot_id) body.assignee_peer_id = proposal.suggested_bot_id;
  await api('/api/voice/proposals/' + encodeURIComponent(String(proposal.id)) + '/decide', {
   method: 'POST',
   body: JSON.stringify(body),
  });
  voiceReviewStatus(t('제안 결정을 저장했습니다.', 'Proposal decision saved.'), 'success');
  if (typeof refresh === 'function') void refresh();
  await loadVoiceTranscripts();
 } catch (err) {
  voiceReviewStatus(String(err && err.message ? err.message : err), 'error');
 } finally {
  voiceReviewState.deciding = false;
 }
}

function openVoiceReviewDrawer() {
 const dlg = $('voiceReviewDrawer');
 if (!dlg) return;
 if (!dlg.open) dlg.showModal();
 void loadVoiceTranscripts();
}

if ($('ktmVoiceReviewBtn')) $('ktmVoiceReviewBtn').addEventListener('click', openVoiceReviewDrawer);
if ($('voiceReviewCloseBtn')) $('voiceReviewCloseBtn').addEventListener('click', () => { if ($('voiceReviewDrawer')) $('voiceReviewDrawer').close(); });
if ($('voiceReviewDrawer')) $('voiceReviewDrawer').addEventListener('click', event => { if (event.target === $('voiceReviewDrawer')) $('voiceReviewDrawer').close(); });

// --- Schedule Interactive State & Wiring ---
function getScheduleState() {
 if (!_scheduleStateStore) {
  _scheduleStateStore = {
   viewMode: 'day',
   userPickedView: false,
   anchorDate: new Date(),
   statusFilter: 'all',
   themeFilter: '',
   botFilter: '',
   searchQuery: '',
   activeBotsOnly: true,
   mobileFiltersOpen: false,
   timezone: 'Asia/Seoul',
   schedules: [],
   upcomingSchedules: [],
   bots: [],
   counts: { all: 0, pending: 0, done: 0, hold: 0, deferred: 0 },
   themes: [],
   selectedId: null,
   inspectorOpen: false,
   editingId: null,
   editingSeriesId: null,
   editingSeriesOccurrence: null,
   loading: false,
   isComplete: false,
   loadRequestGen: 0,
   reloadQueued: false,
   reloadQueuedReason: '',
   taskScheduleIndex: { status: 'idle', key: null, byTaskId: new Map(), requestGen: 0 },
   lastSummarySig: '',
   nowTimer: null,
   returnFocusEl: null,
   didAutoScrollDay: false,
   lastGridMeta: null,
   panHandler: null,
   isProgrammaticScroll: false,
   programmaticScrollTimer: null,
   scrollLabelTimer: null,
   edgeShiftTimer: null,
   edgeShifting: false,
   selectedTimeblockTaskId: null,
   suppressScheduleClickUntil: 0,
  };
 }
 return _scheduleStateStore;
}

function getTaskScheduleIndexState() {
 const st = getScheduleState();
 if (!st.taskScheduleIndex || typeof st.taskScheduleIndex !== 'object') {
  st.taskScheduleIndex = { status: 'idle', key: null, byTaskId: new Map(), requestGen: 0 };
 }
 if (!(st.taskScheduleIndex.byTaskId instanceof Map)) st.taskScheduleIndex.byTaskId = new Map();
 if (!Number.isFinite(Number(st.taskScheduleIndex.requestGen))) st.taskScheduleIndex.requestGen = 0;
 return st.taskScheduleIndex;
}

function taskScheduleIndexKeyFromSummary(summary) {
 if (!summary || typeof summary !== 'object') return null;
 const total = Number(summary.total);
 if (!Number.isFinite(total)) return null;
 return String(Math.max(0, Math.floor(total))) + ':' + String(summary.updated_at || '');
}

async function syncTaskScheduleIndex(summary) {
 const idx = getTaskScheduleIndexState();
 const key = taskScheduleIndexKeyFromSummary(summary);
 if (!key) return idx;
 const total = Number(summary && summary.total) || 0;
 if (total !== 0 && idx.key === key && idx.status === 'ready') return idx;
 if (total !== 0 && idx.key === key && idx.status === 'loading') return idx;
 idx.requestGen += 1;
 const gen = idx.requestGen;
 if (total === 0) {
  idx.key = key;
  idx.byTaskId = new Map();
  idx.status = 'ready';
  if (typeof renderBoardIfOpen === 'function') renderBoardIfOpen();
  return idx;
 }
 idx.key = key;
 idx.status = 'loading';
 idx.byTaskId = new Map();
 try {
  const allRows = [];
  const collected = new Set();
  let expectedCount = NaN;
  let cursor = null;
  let hasMore = true;
  let pages = 0;
  while (hasMore && pages < 200) {
   pages += 1;
   const qs = new URLSearchParams({ paginate: '1', limit: '500' });
   if (cursor) {
    qs.set('after_scheduled_at', cursor.after_scheduled_at);
    qs.set('after_id', String(cursor.after_id));
   }
   const resp = await api('/api/schedules?' + qs.toString());
   if (idx.requestGen !== gen) return idx;
   if (!resp || resp.ok === false || !Array.isArray(resp.schedules)) throw new Error('schedule index response invalid');
   if (typeof resp.has_more !== 'boolean') throw new Error('schedule index has_more invalid');
   const pageTotal = Number(resp.counts && resp.counts.total);
   if (!Number.isFinite(pageTotal)) throw new Error('schedule index count invalid');
   if (!Number.isFinite(expectedCount)) expectedCount = pageTotal;
   else if (pageTotal !== expectedCount) throw new Error('schedule index count drift');
   allRows.push(...resp.schedules);
   for (const row of resp.schedules) {
    const scheduleId = Number(row && row.id);
    if (Number.isInteger(scheduleId) && scheduleId > 0) {
     if (collected.has(scheduleId)) throw new Error('schedule index duplicate row id');
     collected.add(scheduleId);
    }
   }
   hasMore = resp.has_more;
   cursor = resp.next_cursor && typeof resp.next_cursor === 'object' ? resp.next_cursor : null;
   if (hasMore && (!cursor || !cursor.after_scheduled_at || !Number.isInteger(Number(cursor.after_id)) || Number(cursor.after_id) <= 0)) {
    throw new Error('schedule index cursor invalid');
   }
  }
  if (hasMore) throw new Error('schedule index pagination limit exceeded');
  if (idx.requestGen !== gen) return idx;
  const finalExpectedCount = Number.isFinite(expectedCount) ? expectedCount : total;
  if (!Number.isInteger(finalExpectedCount) || finalExpectedCount < 0 || collected.size !== finalExpectedCount) {
   throw new Error('schedule index row count mismatch');
  }
  const byTaskId = new Map();
  for (const row of allRows) {
   if (!row || row.task_id == null) continue;
   const taskId = Number(row.task_id);
   if (!Number.isInteger(taskId) || taskId <= 0) continue;
   if (!byTaskId.has(taskId)) byTaskId.set(taskId, []);
   byTaskId.get(taskId).push(row);
  }
  idx.byTaskId = byTaskId;
  idx.status = 'ready';
 } catch {
  if (idx.requestGen === gen) idx.status = 'error';
 }
 if (idx.requestGen === gen && typeof renderBoardIfOpen === 'function') renderBoardIfOpen();
 return idx;
}

function scheduleTzParts(ms, tz) {
 const st = getScheduleState();
 const safeTz = tz || st.timezone || 'Asia/Seoul';
 try {
  const parts = new Intl.DateTimeFormat('en-CA', {
   timeZone: safeTz,
   year: 'numeric',
   month: '2-digit',
   day: '2-digit',
   hour: '2-digit',
   minute: '2-digit',
   second: '2-digit',
   hourCycle: 'h23',
  }).formatToParts(new Date(ms));
  const m = {};
  for (const p of parts) if (p.type !== 'literal') m[p.type] = Number(p.value);
  return { year: m.year || 2026, month: m.month || 1, day: m.day || 1, hour: m.hour || 0, minute: m.minute || 0, second: m.second || 0 };
 } catch {
  const d = new Date(ms);
  return { year: d.getFullYear(), month: d.getMonth() + 1, day: d.getDate(), hour: d.getHours(), minute: d.getMinutes(), second: d.getSeconds() };
 }
}

function scheduleTzWallToUtcMs(year, month, day, hour, minute, tz) {
 const guess = Date.UTC(year, month - 1, day, hour, minute, 0, 0);
 const p1 = scheduleTzParts(guess, tz);
 const asUtc1 = Date.UTC(p1.year, p1.month - 1, p1.day, p1.hour, p1.minute, p1.second || 0, 0);
 const step1 = guess - (asUtc1 - guess);
 const p2 = scheduleTzParts(step1, tz);
 const asUtc2 = Date.UTC(p2.year, p2.month - 1, p2.day, p2.hour, p2.minute, p2.second || 0, 0);
 return step1 - (asUtc2 - guess);
}

function scheduleQueryWindow(tzOverride) {
 const st = getScheduleState();
 const tz = tzOverride || st.timezone || 'Asia/Seoul';
 const baseMs = st.anchorDate instanceof Date ? st.anchorDate.getTime() : Date.now();
 const p = scheduleTzParts(baseMs, tz);
 if (st.viewMode === 'week') {
  const dow = new Date(Date.UTC(p.year, p.month - 1, p.day)).getUTCDay();
  const monDelta = (dow + 6) % 7;
  const startDay = new Date(Date.UTC(p.year, p.month - 1, p.day - monDelta - 1));
  const endDay = new Date(Date.UTC(p.year, p.month - 1, p.day - monDelta + 8));
  return {
   from: new Date(scheduleTzWallToUtcMs(startDay.getUTCFullYear(), startDay.getUTCMonth() + 1, startDay.getUTCDate(), 0, 0, tz)).toISOString(),
   to: new Date(scheduleTzWallToUtcMs(endDay.getUTCFullYear(), endDay.getUTCMonth() + 1, endDay.getUTCDate(), 0, 0, tz)).toISOString(),
  };
 }
 const prevDay = new Date(Date.UTC(p.year, p.month - 1, p.day - 1));
 const nextEndDay = new Date(Date.UTC(p.year, p.month - 1, p.day + 2));
 return {
  from: new Date(scheduleTzWallToUtcMs(prevDay.getUTCFullYear(), prevDay.getUTCMonth() + 1, prevDay.getUTCDate(), 0, 0, tz)).toISOString(),
  to: new Date(scheduleTzWallToUtcMs(nextEndDay.getUTCFullYear(), nextEndDay.getUTCMonth() + 1, nextEndDay.getUTCDate(), 0, 0, tz)).toISOString(),
 };
}

function formatScheduleRangeHeader(overrideMs = null) {
 const st = getScheduleState();
 const tz = st.timezone || 'Asia/Seoul';
 const baseMs = overrideMs != null && Number.isFinite(overrideMs)
  ? overrideMs
  : (st.anchorDate instanceof Date ? st.anchorDate.getTime() : Date.now());
 try {
  if (st.viewMode !== 'week') {
   return new Intl.DateTimeFormat('ko-KR', {
    timeZone: tz,
    year: 'numeric',
    month: 'long',
    day: 'numeric',
    weekday: 'short',
   }).format(new Date(baseMs));
  }
  const p = scheduleTzParts(baseMs, tz);
  const dow = new Date(Date.UTC(p.year, p.month - 1, p.day)).getUTCDay();
  const monDelta = (dow + 6) % 7;
  const mon = new Date(Date.UTC(p.year, p.month - 1, p.day - monDelta, 12));
  const sun = new Date(Date.UTC(p.year, p.month - 1, p.day - monDelta + 6, 12));
  const fmt = new Intl.DateTimeFormat('ko-KR', { timeZone: 'UTC', month: 'numeric', day: 'numeric', weekday: 'short' });
  return mon.getUTCFullYear() + '년 ' + fmt.format(mon) + ' ~ ' + fmt.format(sun);
 } catch {
  return new Date(baseMs).toISOString().slice(0, 10);
 }
}

function updateSchedulePendingBadge(pendingCount) {
 const badge = $('schedulePendingBadge');
 if (!badge) return;
 const n = Math.max(0, Number(pendingCount) || 0);
 badge.hidden = n <= 0;
 badge.textContent = n > 99 ? '99+' : String(n);
}

function updateScheduleActiveBotsToggle(meta) {
 const st = getScheduleState();
 const btn = $('schedActiveBotsToggle');
 if (!btn) return;
 const activeCnt = meta && Number.isFinite(meta.activeBotCount) ? meta.activeBotCount : 0;
 const totalCnt = meta && Number.isFinite(meta.totalBotCount) ? meta.totalBotCount : (Array.isArray(st.bots) ? st.bots.length : 0);
 btn.setAttribute('aria-pressed', String(Boolean(st.activeBotsOnly)));
 btn.textContent = t('일정 있는 봇만 (' + activeCnt + '/' + totalCnt + ')', 'Active bots only (' + activeCnt + '/' + totalCnt + ')');
}

function countScheduleSecondaryFilters(st) {
 const s = st && typeof st === 'object' ? st : {};
 let count = 0;
 if (String(s.themeFilter || '').trim()) count += 1;
 if (String(s.searchQuery || '').trim()) count += 1;
 return count;
}

function syncScheduleMobileFiltersUi(spaceEl, btnEl, st) {
 const s = st && typeof st === 'object' ? st : {};
 const open = Boolean(s.mobileFiltersOpen);
 const activeCount = countScheduleSecondaryFilters(s);
 if (spaceEl && spaceEl.classList) {
  spaceEl.classList.toggle('mobile-filters-open', open);
 }
 if (btnEl) {
  btnEl.setAttribute('aria-expanded', String(open));
  if (btnEl.classList) btnEl.classList.toggle('has-active-filters', activeCount > 0);
  const labelEl = btnEl.querySelector('#schedMobileFilterLabel');
  const badgeEl = btnEl.querySelector('#schedMobileFilterBadge');
  const baseLabel = typeof t === 'function' ? t('필터', 'Filters') : '필터';
  if (labelEl) {
   labelEl.textContent = baseLabel;
  } else if (!badgeEl) {
   btnEl.textContent = activeCount > 0 ? (baseLabel + ' ' + String(activeCount)) : baseLabel;
  }
  if (badgeEl) {
   badgeEl.hidden = activeCount <= 0;
   badgeEl.textContent = activeCount > 0 ? String(activeCount) : '';
  }
 }
 return { open, activeCount };
}

function wireScheduleMobileFilterToggle(spaceEl, btnEl, st) {
 const s = st && typeof st === 'object' ? st : {};
 if (typeof s.mobileFiltersOpen !== 'boolean') s.mobileFiltersOpen = false;
 syncScheduleMobileFiltersUi(spaceEl, btnEl, s);
 if (btnEl && typeof btnEl.addEventListener === 'function') {
  btnEl.addEventListener('click', () => {
   s.mobileFiltersOpen = !s.mobileFiltersOpen;
   syncScheduleMobileFiltersUi(spaceEl, btnEl, s);
  });
 }
 return {
  sync: () => syncScheduleMobileFiltersUi(spaceEl, btnEl, s),
  setOpen: next => {
   s.mobileFiltersOpen = Boolean(next);
   return syncScheduleMobileFiltersUi(spaceEl, btnEl, s);
  },
  isOpen: () => Boolean(s.mobileFiltersOpen),
 };
}

let scheduleToolbarOptFlushInProgress = false;
function scheduleToolbarOptionSig(rows) {
 return rows.map(row => String(row[0]) + '=' + String(row[1])).join('|');
}
function bindScheduleToolbarOptionFlush(sel) {
 if (!sel || typeof sel.addEventListener !== 'function' || (sel.dataset && sel.dataset.optFlushBound === '1')) return;
 if (sel.dataset) sel.dataset.optFlushBound = '1';
 const flush = () => {
  if (sel.dataset) delete sel.dataset.optFlushBound;
  if (typeof sel.removeEventListener === 'function') {
   sel.removeEventListener('change', flush);
   sel.removeEventListener('blur', flush);
  }
  scheduleToolbarOptFlushInProgress = true;
  try { updateScheduleToolbarUi(); } finally { scheduleToolbarOptFlushInProgress = false; }
 };
 sel.addEventListener('change', flush, { once: true });
 sel.addEventListener('blur', flush, { once: true });
}
function syncScheduleToolbarSelectOptions(sel, rows, selectedValue) {
 if (!sel) return;
 const optSig = scheduleToolbarOptionSig(rows);
 const centralFlush = typeof globalThis !== 'undefined' && globalThis.__scheduleSelectRenderDefer && globalThis.__scheduleSelectRenderDefer.flushing;
 if (document.activeElement === sel && sel.dataset.optSig !== optSig && !scheduleToolbarOptFlushInProgress && !centralFlush) {
  bindScheduleToolbarOptionFlush(sel);
  return;
 }
 if (sel.dataset.optSig !== optSig) {
  sel.replaceChildren();
  for (const row of rows) {
   const opt = document.createElement('option');
   opt.value = String(row[0]);
   opt.textContent = String(row[1]);
   sel.appendChild(opt);
  }
  sel.dataset.optSig = optSig;
 }
 sel.value = selectedValue;
}
function updateScheduleToolbarUi() {
 const st = getScheduleState();
 const tzNote = $('scheduleTimezoneNote');
 if (tzNote) tzNote.textContent = (st.timezone || 'Asia/Seoul') + ' ' + t('시간대 기준', 'timezone');
 const rangeLbl = $('schedRangeLabel');
 if (rangeLbl) rangeLbl.textContent = formatScheduleRangeHeader();
 if ($('schedViewDayBtn')) $('schedViewDayBtn').setAttribute('aria-pressed', String(st.viewMode === 'day'));
 if ($('schedViewWeekBtn')) $('schedViewWeekBtn').setAttribute('aria-pressed', String(st.viewMode === 'week'));
 if ($('schedViewAgendaBtn')) $('schedViewAgendaBtn').setAttribute('aria-pressed', String(st.viewMode === 'agenda'));
 const counts = st.counts || {};
 const pendingCount = Number(counts.pending) || 0;
 const doneCount = Number(counts.done) || 0;
 const holdCount = Number(counts.hold) || 0;
 const deferredCount = Number(counts.deferred) || 0;
 const totalRaw = counts.total != null && counts.total !== '' ? Number(counts.total) : NaN;
 const allRaw = counts.all != null && counts.all !== '' ? Number(counts.all) : NaN;
 const allCount = Number.isFinite(totalRaw) ? totalRaw : (Number.isFinite(allRaw) ? allRaw : (pendingCount + doneCount + holdCount + deferredCount));
 if ($('schedCountAll')) $('schedCountAll').textContent = String(allCount);
 if ($('schedCountPending')) $('schedCountPending').textContent = String(pendingCount);
 if ($('schedCountDone')) $('schedCountDone').textContent = String(doneCount);
 if ($('schedCountHold')) $('schedCountHold').textContent = String(holdCount);
 if ($('schedCountDeferred')) $('schedCountDeferred').textContent = String(deferredCount);
 for (const chip of document.querySelectorAll('.sched-filter-chip[data-sched-status-filter]')) {
  chip.setAttribute('aria-pressed', String(chip.getAttribute('data-sched-status-filter') === st.statusFilter));
 }
 const botSel = $('schedBotFilter');
 if (botSel) {
  const botRows = [['', t('전체 봇', 'All bots')]];
  for (const bot of (st.bots || [])) {
   if (!bot || !bot.id) continue;
   botRows.push([String(bot.id), typeof peerLabel === 'function' ? peerLabel(bot) : String(bot.alias || bot.id)]);
  }
  syncScheduleToolbarSelectOptions(botSel, botRows, st.botFilter || '');
 }
 const themeSel = $('schedThemeFilter');
 if (themeSel) {
  const themeRows = [['', t('전체 주제', 'All themes')]];
  for (const th of (st.themes || [])) themeRows.push([String(th), String(th)]);
  syncScheduleToolbarSelectOptions(themeSel, themeRows, st.themeFilter);
 }
 updateScheduleActiveBotsToggle(st.lastGridMeta);
 syncScheduleMobileFiltersUi($('scheduleSpace'), $('schedMobileFilterBtn'), st);
}

function setScheduleScrollLeft(scroller, leftPx) {
 if (!scroller) return;
 const st = getScheduleState();
 st.isProgrammaticScroll = true;
 if (st.programmaticScrollTimer) clearTimeout(st.programmaticScrollTimer);
 scroller.scrollLeft = Math.max(0, Math.round(leftPx));
 st.programmaticScrollTimer = setTimeout(() => {
  st.isProgrammaticScroll = false;
  st.programmaticScrollTimer = null;
 }, 100);
}

function autoScrollScheduleDayView() {
 const st = getScheduleState();
 if (st.viewMode === 'agenda') return;
 const scroller = $('schedTimelineScroll');
 if (!scroller) return;
 if (st.viewMode === 'week') {
  setScheduleScrollLeft(scroller, 230);
  return;
 }
 const p = scheduleTzParts(Date.now(), st.timezone);
 const targetHour = Math.max(0, (Number(p.hour) || 0) - 1);
 setScheduleScrollLeft(scroller, (24 + targetHour) * 180);
}

function updateScheduleRangeLabelFromScroll(scroller) {
 const st = getScheduleState();
 if (st.viewMode === 'agenda') return;
 const rangeLbl = $('schedRangeLabel');
 const meta = st.lastGridMeta;
 if (!scroller || !rangeLbl || !meta || !meta.stripWidthPx) return;
 const visibleStrip = Math.max(0, (scroller.clientWidth || 0) - 196);
 const centerX = Math.max(0, Math.min(meta.stripWidthPx - 1, (scroller.scrollLeft || 0) + visibleStrip / 2));
 if (st.viewMode === 'day') {
  const dayIdx = Math.max(0, Math.min(2, Math.floor(centerX / (24 * 180))));
  const band = Array.isArray(meta.dayBands) ? meta.dayBands[dayIdx] : null;
  const centerMs = band ? (band.startMs + 43200000) : (meta.rangeStartMs + dayIdx * 86400000 + 43200000);
  rangeLbl.textContent = formatScheduleRangeHeader(centerMs);
  return;
 }
 const colIdx = Math.max(0, Math.min(8, Math.floor(centerX / 230)));
 const centerMs = meta.rangeStartMs + colIdx * 86400000 + 43200000;
 rangeLbl.textContent = formatScheduleRangeHeader(centerMs);
}

async function maybeShiftScheduleEdge(scroller) {
 const st = getScheduleState();
 if (!scroller || !scheduleOpen || st.viewMode === 'agenda') return;
 if (st.isProgrammaticScroll || st.edgeShifting || st.loading) return;
 if (st.panHandler && st.panHandler.isDragging()) return;
 if (schedulePointerGesture) return;
 const maxScroll = scroller.scrollWidth - scroller.clientWidth;
 if (maxScroll <= 40) return;
 const EDGE_PX = 160;
 let dir = 0;
 if (scroller.scrollLeft < EDGE_PX) dir = -1;
 else if (maxScroll - scroller.scrollLeft < EDGE_PX) dir = 1;
 if (!dir) return;
 st.edgeShifting = true;
 try {
  const shiftDays = st.viewMode === 'week' ? (dir * 7) : dir;
  const shiftPx = st.viewMode === 'week' ? (dir * 7 * 230) : (dir * 24 * 180);
  const targetScroll = Math.max(0, scroller.scrollLeft - shiftPx);
  st.anchorDate = new Date(st.anchorDate.getTime() + shiftDays * 86400000);
  await loadSchedules({ silent: true, preserveScrollTo: targetScroll });
 } finally {
  st.edgeShifting = false;
 }
}

function openHubBotWithSchedulePrompt(promptText) {
 closeScheduleInspector(false);
 const roomId = typeof HUBBOT_ROOM_ID === 'string' ? HUBBOT_ROOM_ID : 'direct:hubbot';
 if (typeof openMessengerRoom === 'function') openMessengerRoom(roomId);
 const inp = $('ktmInput');
 if (inp) {
  inp.value = promptText;
  if (typeof syncKtmComposerMeta === 'function') syncKtmComposerMeta();
  if (typeof inp.focus === 'function') inp.focus();
 }
}

function closeScheduleInspector(restoreFocus = true) {
 const st = getScheduleState();
 const drawer = $('scheduleInspectorDrawer');
 const backdrop = $('scheduleInspectorBackdrop');
 st.inspectorOpen = false;
 st.selectedId = null;
 if (drawer) {
  drawer.classList.remove('is-open');
  drawer.hidden = true;
 }
 if (backdrop) {
  backdrop.classList.remove('is-open');
  backdrop.hidden = true;
 }
 for (const card of document.querySelectorAll('#schedGrid .sched-card.is-selected, #schedAgendaView .sched-agenda-card.is-selected')) {
  card.classList.remove('is-selected');
  card.setAttribute('aria-pressed', 'false');
 }
 if (restoreFocus && st.returnFocusEl && typeof st.returnFocusEl.focus === 'function') {
  try { st.returnFocusEl.focus(); } catch {}
 }
 st.returnFocusEl = null;
}

function buildScheduleInspectorCallbacks(keepDeferFormOpen = false) {
 const st = getScheduleState();
 // Self-contained virtual-series shape check: the routing decision must never depend
 // on outer-scope helpers being present, only on the row shape itself.
 const isVirtualSeriesItem = item => Boolean(item) && (item.virtual === true || item.calendar_only === true || String(item.id || '').startsWith('series:'));
 const postSeriesException = async (targetItem, payload) => {
  const parts = seriesOccurrenceKeyParts(targetItem);
  if (!parts) throw new Error('invalid series occurrence');
  return api('/api/schedule-series/' + encodeURIComponent(String(parts.series_id)) + '/exceptions', {
   method: 'POST',
   body: JSON.stringify({
    original_occurrence_utc: parts.original_occurrence_utc,
    created_by: 'human',
    ...payload,
   }),
  });
 };
 return {
  keepDeferFormOpen,
  onSeriesCancel: async targetItem => {
   const ok = typeof confirm === 'function'
    ? confirm(t('이 반복 발생만 취소할까요? 반복 규칙 전체는 유지됩니다.', 'Cancel only this occurrence? The recurrence rule stays active.'))
    : true;
   if (!ok) return;
   try {
    await postSeriesException(targetItem, { action: 'cancelled' });
    closeScheduleInspector(false);
    if (typeof showToast === 'function') showToast(t('이 발생을 취소했습니다.', 'Occurrence cancelled.'), 'success');
    await loadSchedules({ silent: true });
   } catch (err) {
    if (typeof showToast === 'function') showToast(String(err && err.message ? err.message : err), 'error');
   }
  },
  onSeriesOverride: targetItem => openScheduleSeriesOccurrenceEditDialog(targetItem),
  onSeriesEdit: seriesId => { void openScheduleSeriesRuleEditDialog(seriesId); },
  onSeriesSplit: async (targetItem, splitDate) => {
   const parts = seriesOccurrenceKeyParts(targetItem);
   if (!parts) return;
   const cleanDate = String(splitDate || '').trim();
   if (!/^\d{4}-\d{2}-\d{2}$/.test(cleanDate)) {
    if (typeof showToast === 'function') showToast(t('규칙을 분리할 날짜를 선택해 주세요.', 'Choose the split date.'), 'error');
    return;
   }
   try {
    await api('/api/schedule-series/' + encodeURIComponent(String(parts.series_id)) + '/split', {
     method: 'POST',
     body: JSON.stringify({ split_date: cleanDate }),
    });
    closeScheduleInspector(false);
    if (typeof showToast === 'function') showToast(t('반복 규칙을 분리했습니다.', 'Recurrence rule split.'), 'success');
    await loadSchedules({ silent: true });
   } catch (err) {
    if (typeof showToast === 'function') showToast(String(err && err.message ? err.message : err), 'error');
   }
  },
  onStatusChange: async (targetItem, nextStatus) => {
   try {
    if (isVirtualSeriesItem(targetItem)) {
     await postSeriesException(targetItem, {
      action: 'override',
      override_status: nextStatus,
     });
     if (typeof showToast === 'function') showToast(t('이 발생 상태를 변경했습니다.', 'Occurrence status updated.'), 'success');
     await loadSchedules({ silent: true });
     return;
    }
    const resp = await api('/api/schedules/' + encodeURIComponent(String(targetItem.id)), {
     method: 'PATCH',
     body: JSON.stringify({ status: nextStatus, updated_by: 'human' }),
    });
    if (typeof showToast === 'function') showToast(t('일정 상태를 변경했습니다.', 'Schedule status updated.'), 'success');
    await loadSchedules({ silent: true });
    if (resp && resp.schedule) openScheduleInspector(resp.schedule);
   } catch (err) {
    if (typeof showToast === 'function') showToast(String(err && err.message ? err.message : err), 'error');
   }
  },
  onDeferSubmit: async (targetItem, patch) => {
   try {
    const reArm = patch && patch.re_arm === true;
    if (isVirtualSeriesItem(targetItem)) {
     await postSeriesException(targetItem, {
      action: 'override',
      override_scheduled_at: patch.scheduled_at,
      override_status: 'pending',
      override_why: patch.defer_reason,
     });
     if (typeof showToast === 'function') showToast(t('이 발생 시간을 조정했습니다.', 'Occurrence time adjusted.'), 'success');
     await loadSchedules({ silent: true });
     return;
    }
    const resp = await api('/api/schedules/' + encodeURIComponent(String(targetItem.id)), {
     method: 'PATCH',
     body: JSON.stringify({
      status: reArm ? 'pending' : 'deferred',
      scheduled_at: patch.scheduled_at,
      defer_reason: patch.defer_reason,
      ...(reArm ? { re_arm: true } : {}),
      updated_by: 'human',
     }),
    });
    if (typeof showToast === 'function') showToast(reArm ? t('일정을 재무장했습니다.', 'Schedule re-armed.') : t('일정을 이연했습니다.', 'Schedule deferred.'), 'success');
    await loadSchedules({ silent: true });
    if (resp && resp.schedule) openScheduleInspector(resp.schedule);
   } catch (err) {
    if (typeof showToast === 'function') showToast(String(err && err.message ? err.message : err), 'error');
   }
  },
  onEdit: targetItem => openScheduleEditDialog(targetItem),
  onFollowup: targetItem => {
   const botObj = (st.bots || []).find(b => String(b.id) === String(targetItem.bot_id));
   const botName = botObj ? (botObj.alias || botObj.name || botObj.id) : targetItem.bot_id;
   const msg = '허브봇, [' + targetItem.theme + '] "' + targetItem.title + '" 일정(담당: ' + botName + ')의 현재 진행 상황을 확인하고 필요한 후속 조치를 진행해 주세요. (배경: ' + targetItem.why + ')';
   openHubBotWithSchedulePrompt(msg);
  },
  onDelete: async targetItem => {
   if (isVirtualSeriesItem(targetItem)) {
    try {
     await postSeriesException(targetItem, { action: 'cancelled' });
     closeScheduleInspector(false);
     await loadSchedules({ silent: true });
    } catch (err) {
     if (typeof showToast === 'function') showToast(String(err && err.message ? err.message : err), 'error');
    }
    return;
   }
   const ok = typeof confirm === 'function'
    ? confirm(t('이 일정을 삭제할까요? (' + targetItem.title + ')', 'Delete this schedule? (' + targetItem.title + ')'))
    : true;
   if (!ok) return;
   try {
    await api('/api/schedules/' + encodeURIComponent(String(targetItem.id)), { method: 'DELETE' });
    closeScheduleInspector(false);
    if (typeof showToast === 'function') showToast(t('일정을 삭제했습니다.', 'Schedule deleted.'), 'success');
    await loadSchedules({ silent: true });
   } catch (err) {
    if (typeof showToast === 'function') showToast(String(err && err.message ? err.message : err), 'error');
   }
  },
  onBotChat: targetItem => {
   if (!targetItem.bot_id) return;
   closeScheduleInspector(false);
   if (typeof openMessengerRoom === 'function') openMessengerRoom('direct:' + String(targetItem.bot_id));
  },
  onTaskJump: targetItem => {
   if (targetItem.task_id == null) return;
   closeScheduleInspector(false);
   setScheduleMode(false, false);
   if (typeof focusBoardTask === 'function') {
    focusBoardTask(targetItem.task_id);
    requestAnimationFrame(() => { if (typeof openTaskInspector === 'function') openTaskInspector(targetItem.task_id); });
   }
  },
  onRoomJump: targetItem => {
   if (!targetItem.room_id) return;
   closeScheduleInspector(false);
   if (typeof openMessengerRoom === 'function') openMessengerRoom(String(targetItem.room_id));
  },
  onObjectThread: targetItem => {
   if (!targetItem || targetItem.id == null) return;
   closeScheduleInspector(false);
   void openObjectThread('schedule', targetItem.id);
  },
 };
}

function openScheduleInspector(item, triggerEl = null) {
 if (!item) return;
 const st = getScheduleState();
 const drawer = $('scheduleInspectorDrawer');
 const backdrop = $('scheduleInspectorBackdrop');
 if (!drawer) return;
 st.selectedId = String(item.id);
 st.inspectorOpen = true;
 if (triggerEl) st.returnFocusEl = triggerEl;
 else if (!st.returnFocusEl && document.activeElement && !drawer.contains(document.activeElement)) st.returnFocusEl = document.activeElement;
 const deferRearmInput = $('schedDeferRearm');
 if (deferRearmInput) {
  deferRearmInput.checked = false;
  if (deferRearmInput.dataset) deferRearmInput.dataset.scheduleId = String(item.id);
 }
 drawer.hidden = false;
 if (backdrop) backdrop.hidden = false;
 requestAnimationFrame(() => {
  if (st.inspectorOpen) {
   drawer.classList.add('is-open');
   if (backdrop) backdrop.classList.add('is-open');
   if (!drawer.contains(document.activeElement)) {
    const closeBtn = $('schedInspCloseBtn');
    if (closeBtn && typeof closeBtn.focus === 'function') closeBtn.focus();
   }
  }
 });
 renderScheduleInspectorContent(item, st.bots, st.timezone, buildScheduleInspectorCallbacks(false));
 for (const card of document.querySelectorAll('#schedGrid .sched-card, #schedAgendaView .sched-agenda-card')) {
  const match = card.getAttribute('data-schedule-id') === String(item.id);
  card.classList.toggle('is-selected', match);
  card.setAttribute('aria-pressed', String(match));
 }
}

function toDatetimeLocalString(isoOrDate) {
 const d = isoOrDate instanceof Date ? isoOrDate : new Date(isoOrDate);
 if (!Number.isFinite(d.getTime())) return '';
 const pad = n => String(n).padStart(2, '0');
 return d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()) + 'T' + pad(d.getHours()) + ':' + pad(d.getMinutes());
}

function populateScheduleEditOptions() {
 const st = getScheduleState();
 const mergedBots = new Map();
 for (const b of (Array.isArray(st.bots) ? st.bots : [])) {
  if (b && b.id != null) mergedBots.set(String(b.id), b);
 }
 if (typeof botPeers === 'function') {
  for (const peer of botPeers()) {
   if (!peer || peer.id == null) continue;
   const key = String(peer.id);
   if (!mergedBots.has(key)) {
    mergedBots.set(key, {
     id: key,
     name: typeof peerLabel === 'function' ? peerLabel(peer) : String(peer.name || peer.alias || key),
     alias: typeof peerLabel === 'function' ? peerLabel(peer) : String(peer.alias || peer.name || key),
     status: typeof online === 'function' && online(peer) ? 'online' : 'offline',
     role: peer.role || 'bot',
    });
   }
  }
 }
 const botList = Array.from(mergedBots.values());
 if (botList.length) st.bots = botList;
 const botSel = $('schedEditBot');
 if (botSel) {
  const cur = botSel.value;
  botSel.replaceChildren();
  const placeholder = document.createElement('option');
  placeholder.value = '';
  placeholder.textContent = t('봇 선택', 'Select a bot');
  botSel.appendChild(placeholder);
  for (const b of botList) {
   const opt = document.createElement('option');
   opt.value = String(b.id);
   opt.textContent = String(b.alias || b.name || b.id);
   botSel.appendChild(opt);
  }
  botSel.value = cur;
 }
 const dl = $('schedThemeSuggestions');
 if (dl) {
  dl.replaceChildren();
  for (const th of (st.themes || [])) {
   const opt = document.createElement('option');
   opt.value = String(th);
   dl.appendChild(opt);
  }
 }
}

function syncScheduleEditDeferField() {
 const stSel = $('schedEditStatus');
 const deferField = $('schedEditDeferField');
 if (stSel && deferField) {
  deferField.hidden = stSel.value !== 'deferred';
 }
}

function scheduleSeriesDayChecks() {
 const box = $('schedSeriesDays');
 return box ? Array.from(box.querySelectorAll('input[type="checkbox"]')) : [];
}

function setScheduleSeriesDays(values) {
 const selected = new Set((Array.isArray(values) ? values : []).map(Number));
 for (const cb of scheduleSeriesDayChecks()) cb.checked = selected.has(Number(cb.value));
}

function readScheduleSeriesDays() {
 return scheduleSeriesDayChecks().filter(cb => cb.checked).map(cb => Number(cb.value)).sort((a, b) => a - b);
}

function syncScheduleRecurrenceFields() {
 const st = getScheduleState();
 const forced = Boolean(st.editingSeriesId);
 const enabled = forced || Boolean($('schedEditRecurring') && $('schedEditRecurring').checked);
 if ($('schedSeriesFields')) $('schedSeriesFields').hidden = !enabled;
 if ($('schedEditRecurring') && forced) $('schedEditRecurring').checked = true;
}

function setScheduleEditFieldVisibility(fieldId, visible) {
 const input = $(fieldId);
 const label = input && typeof input.closest === 'function' ? input.closest('.sched-edit-field') : null;
 if (label) label.hidden = !visible;
}

function syncScheduleEditModeVisibility() {
 const st = getScheduleState();
 const seriesMode = Boolean(st.editingSeriesId);
 const occurrenceMode = Boolean(st.editingSeriesOccurrence);
 const recurringWrap = $('schedEditRecurring') && $('schedEditRecurring').closest ? $('schedEditRecurring').closest('.sched-edit-field') : null;
 if (recurringWrap) recurringWrap.hidden = Boolean(st.editingId) || occurrenceMode;
 if ($('schedEditRecurring')) $('schedEditRecurring').disabled = seriesMode;
 setScheduleEditFieldVisibility('schedEditScheduledAt', !seriesMode);
 setScheduleEditFieldVisibility('schedEditStatus', !seriesMode);
 setScheduleEditFieldVisibility('schedEditDeferReason', !seriesMode);
 if (occurrenceMode && $('schedEditRecurring')) $('schedEditRecurring').checked = false;
 syncScheduleRecurrenceFields();
}

function resetScheduleSeriesDialogState() {
 const st = getScheduleState();
 st.editingSeriesId = null;
 st.editingSeriesOccurrence = null;
 if ($('schedEditRecurring')) {
  $('schedEditRecurring').checked = false;
  $('schedEditRecurring').disabled = false;
 }
 if ($('schedSeriesKind')) $('schedSeriesKind').value = 'daily';
 if ($('schedSeriesTimezone')) $('schedSeriesTimezone').value = st.timezone || 'Asia/Seoul';
 setScheduleSeriesDays([]);
 syncScheduleEditModeVisibility();
}

function scheduleDateTimePartsFromInput(value) {
 const raw = String(value || '').trim();
 const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})/.exec(raw);
 if (!match) return null;
 return { date: match[1] + '-' + match[2] + '-' + match[3], time: match[4] + ':' + match[5], day: new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]))).getUTCDay() };
}

function validateScheduleSeriesFormPayload() {
 const kind = $('schedSeriesKind') ? String($('schedSeriesKind').value || 'daily') : 'daily';
 const timeOfDay = $('schedSeriesTime') ? String($('schedSeriesTime').value || '').trim() : '';
 const timezone = $('schedSeriesTimezone') ? String($('schedSeriesTimezone').value || '').trim() : '';
 const startDate = $('schedSeriesStartDate') ? String($('schedSeriesStartDate').value || '').trim() : '';
 const untilDate = $('schedSeriesUntilDate') ? String($('schedSeriesUntilDate').value || '').trim() : '';
 if (!/^([01]\d|2[0-3]):[0-5]\d$/.test(timeOfDay)) return { ok: false, error: t('반복 현지 시각을 HH:MM으로 입력해 주세요.', 'Enter the recurring local time as HH:MM.') };
 if (!timezone) return { ok: false, error: t('반복 시간대를 입력해 주세요.', 'Enter a recurrence timezone.') };
 try { new Intl.DateTimeFormat('en-US', { timeZone: timezone }).format(new Date(0)); } catch { return { ok: false, error: t('올바른 IANA 시간대를 입력해 주세요.', 'Enter a valid IANA timezone.') }; }
 if (!/^\d{4}-\d{2}-\d{2}$/.test(startDate)) return { ok: false, error: t('반복 시작 날짜를 입력해 주세요.', 'Choose a recurrence start date.') };
 if (untilDate && (!/^\d{4}-\d{2}-\d{2}$/.test(untilDate) || untilDate < startDate)) return { ok: false, error: t('종료 날짜는 시작 날짜 이후여야 합니다.', 'The end date must be on or after the start date.') };
 const days = readScheduleSeriesDays();
 if (kind === 'weekly' && !days.length) return { ok: false, error: t('매주 반복할 요일을 하나 이상 선택해 주세요.', 'Choose at least one weekly recurrence day.') };
 if (kind !== 'weekly') days.length = 0;
 return {
  ok: true,
  payload: {
   recurrence_kind: kind,
   time_of_day: timeOfDay,
   timezone,
   start_date: startDate,
   ...(untilDate ? { until_date: untilDate } : { until_date: null }),
   days_of_week: days,
  },
 };
}

function scheduleSeriesBasePayload() {
 return {
  bot_id: $('schedEditBot') ? $('schedEditBot').value : '',
  theme: $('schedEditTheme') ? String($('schedEditTheme').value || '').trim() : '',
  title: $('schedEditTitleInput') ? String($('schedEditTitleInput').value || '').trim() : '',
  why: $('schedEditWhy') ? String($('schedEditWhy').value || '').trim() : '',
  details: $('schedEditDetails') ? String($('schedEditDetails').value || '').trim() : '',
  duration_min: $('schedEditDuration') ? Number($('schedEditDuration').value || 60) : 60,
  created_by: 'human',
 };
}

function validateScheduleSeriesBase(payload) {
 if (!payload.bot_id) return '담당 봇을 선택해 주세요.';
 if (!payload.theme) return '메인 주제를 입력해 주세요.';
 if (!payload.title) return '할 일 제목을 입력해 주세요.';
 if (!payload.why) return '왜 하는지 배경/목적을 입력해 주세요.';
 if (!Number.isInteger(payload.duration_min) || payload.duration_min < 5 || payload.duration_min > 1440) return '소요 시간은 5분 이상 1440분 이하여야 합니다.';
 return '';
}

function fillScheduleSeriesInputs(series) {
 if (!series || typeof series !== 'object') return;
 if ($('schedSeriesKind')) $('schedSeriesKind').value = String(series.recurrence_kind || 'daily');
 if ($('schedSeriesTime')) $('schedSeriesTime').value = String(series.time_of_day || '09:00');
 if ($('schedSeriesTimezone')) $('schedSeriesTimezone').value = String(series.timezone || 'Asia/Seoul');
 if ($('schedSeriesStartDate')) $('schedSeriesStartDate').value = String(series.start_date || '');
 if ($('schedSeriesUntilDate')) $('schedSeriesUntilDate').value = String(series.until_date || '');
 setScheduleSeriesDays(Array.isArray(series.days_of_week) ? series.days_of_week : []);
}

async function openScheduleSeriesRuleEditDialog(seriesId) {
 const id = Number(seriesId);
 if (!Number.isInteger(id) || id <= 0) return;
 try {
  const resp = await api('/api/schedule-series/' + encodeURIComponent(String(id)));
  const series = resp && resp.series && typeof resp.series === 'object' ? resp.series : null;
  if (!series) throw new Error('series response invalid');
  openScheduleEditDialog(null);
  const st = getScheduleState();
  st.editingSeriesId = id;
  st.editingSeriesOccurrence = null;
  if ($('schedEditTitle')) $('schedEditTitle').textContent = t('반복 규칙 편집', 'Edit recurrence rule');
  if ($('schedEditBot')) $('schedEditBot').value = String(series.bot_id || '');
  if ($('schedEditTheme')) $('schedEditTheme').value = String(series.theme || '');
  if ($('schedEditTitleInput')) $('schedEditTitleInput').value = String(series.title || '');
  if ($('schedEditWhy')) $('schedEditWhy').value = String(series.why || '');
  if ($('schedEditDuration')) $('schedEditDuration').value = String(series.duration_min || 60);
  if ($('schedEditDetails')) $('schedEditDetails').value = String(series.details || '');
  fillScheduleSeriesInputs(series);
  syncScheduleEditModeVisibility();
 } catch (err) {
  if (typeof showToast === 'function') showToast(String(err && err.message ? err.message : err), 'error');
 }
}

function openScheduleSeriesOccurrenceEditDialog(item) {
 const parts = seriesOccurrenceKeyParts(item);
 if (!parts) return;
 openScheduleEditDialog(null);
 const st = getScheduleState();
 st.editingSeriesOccurrence = { ...parts, item };
 if ($('schedEditTitle')) $('schedEditTitle').textContent = t('이 반복 발생만 조정', 'Adjust this occurrence');
 if ($('schedEditBot')) $('schedEditBot').value = String(item.bot_id || '');
 if ($('schedEditTheme')) $('schedEditTheme').value = String(item.theme || '');
 if ($('schedEditTitleInput')) $('schedEditTitleInput').value = String(item.title || '');
 if ($('schedEditWhy')) $('schedEditWhy').value = String(item.why || '');
 if ($('schedEditDetails')) $('schedEditDetails').value = String(item.details || '');
 if ($('schedEditDuration')) $('schedEditDuration').value = String(item.duration_min || 60);
 if ($('schedEditStatus')) $('schedEditStatus').value = String(item.status || 'pending');
 if ($('schedEditScheduledAt')) $('schedEditScheduledAt').value = toDatetimeLocalString(item.scheduled_at);
 syncScheduleEditModeVisibility();
}

function openScheduleEditDialog(existing = null, prefill = null) {
 const st = getScheduleState();
 const dlg = $('scheduleEditDialog');
 if (!dlg) return;
 const existingIsVirtualSeries = Boolean(existing) && (existing.virtual === true || existing.calendar_only === true || String(existing.id || '').startsWith('series:'));
 if (existingIsVirtualSeries) {
  if (typeof openScheduleSeriesOccurrenceEditDialog === 'function') openScheduleSeriesOccurrenceEditDialog(existing);
  return;
 }
 if (typeof resetScheduleSeriesDialogState === 'function') resetScheduleSeriesDialogState();
 populateScheduleEditOptions();
 st.editingId = existing && existing.id != null && !existingIsVirtualSeries ? String(existing.id) : null;
 const formEl = $('schedEditForm');
 if (formEl && formEl.dataset) {
  const prefillTaskId = !existing && prefill && prefill.task_id != null && String(prefill.task_id).trim() !== '' ? String(prefill.task_id).trim() : '';
  if (prefillTaskId) formEl.dataset.taskId = prefillTaskId;
  else delete formEl.dataset.taskId;
 }
 const titleEl = $('schedEditTitle');
 if (titleEl) titleEl.textContent = st.editingId ? t('일정 편집', 'Edit Schedule') : t('일정 추가', 'Add Schedule');
 const errEl = $('schedEditError');
 if (errEl) { errEl.hidden = true; errEl.textContent = ''; }
 const defaultTime = new Date(Date.now() + 3600000);
 defaultTime.setMinutes(0, 0, 0);
 const hasExplicitPrefillBot = Boolean(!existing && prefill && Object.prototype.hasOwnProperty.call(prefill, 'bot_id'));
 if ($('schedEditBot')) $('schedEditBot').value = existing ? String(existing.bot_id || '') : (hasExplicitPrefillBot ? String(prefill.bot_id == null ? '' : prefill.bot_id) : String((st.bots[0] && st.bots[0].id) || ''));
 if ($('schedEditTheme')) $('schedEditTheme').value = existing ? String(existing.theme || '') : String((prefill && prefill.theme) || '');
 if ($('schedEditTitleInput')) $('schedEditTitleInput').value = existing ? String(existing.title || '') : String((prefill && prefill.title) || '');
 if ($('schedEditWhy')) $('schedEditWhy').value = existing ? String(existing.why || '') : String((prefill && prefill.why) || '');
 if ($('schedEditScheduledAt')) {
  const initTime = existing && existing.scheduled_at ? existing.scheduled_at : ((prefill && prefill.scheduled_at) || defaultTime);
  $('schedEditScheduledAt').value = toDatetimeLocalString(initTime);
 }
 if ($('schedEditDuration')) $('schedEditDuration').value = String(existing && existing.duration_min ? existing.duration_min : 60);
 if ($('schedEditStatus')) $('schedEditStatus').value = existing && existing.status ? String(existing.status) : 'pending';
 if ($('schedEditDeferReason')) $('schedEditDeferReason').value = existing && existing.defer_reason ? String(existing.defer_reason) : '';
 if ($('schedEditDetails')) $('schedEditDetails').value = existing && existing.details ? String(existing.details) : '';
 if (!existing && typeof scheduleDateTimePartsFromInput === 'function' && typeof setScheduleSeriesDays === 'function') {
  const initParts = scheduleDateTimePartsFromInput($('schedEditScheduledAt') ? $('schedEditScheduledAt').value : '');
  if (initParts) {
   if ($('schedSeriesStartDate')) $('schedSeriesStartDate').value = initParts.date;
   if ($('schedSeriesTime')) $('schedSeriesTime').value = initParts.time;
   setScheduleSeriesDays([initParts.day]);
  }
 }
 if (typeof syncScheduleEditModeVisibility === 'function') syncScheduleEditModeVisibility();
 syncScheduleEditDeferField();
 if (!dlg.open) dlg.showModal();
 if ($('schedEditTitleInput') && typeof $('schedEditTitleInput').focus === 'function') $('schedEditTitleInput').focus();
}

function openTaskScheduleFromChip(item, triggerEl) {
 if (!item || typeof item !== 'object') return;
 const st = getScheduleState();
 const startMs = Date.parse(item.scheduled_at);
 if (Number.isFinite(startMs)) st.anchorDate = new Date(startMs);
 const wasOpen = typeof scheduleOpen !== 'undefined' && Boolean(scheduleOpen);
 if (!wasOpen && typeof setScheduleMode === 'function') setScheduleMode(true, false);
 if (typeof writeWorkspaceRouteHash === 'function') {
  if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule', { push: true }); } else if (typeof history !== 'undefined' && history.replaceState && typeof location !== 'undefined') {
  try {
   if (location.hash !== '#schedule') history.replaceState(null, '', location.pathname + location.search + '#schedule');
  } catch {}
 }
 if (wasOpen && typeof loadSchedules === 'function') void loadSchedules({ silent: true });
 if (typeof openScheduleInspector === 'function') openScheduleInspector(item, triggerEl);
}

function openTaskScheduleCreateFromChip(task) {
 if (!task || typeof openScheduleEditDialog !== 'function') return;
 openScheduleEditDialog(null, {
  task_id: task.id,
  bot_id: '',
  title: String(task.title || ''),
  theme: '',
  why: '',
 });
}

function createTaskScheduleChipButton(task) {
 if (!task || typeof document === 'undefined') return null;
 if (typeof computeTaskScheduleChip !== 'function') return null;
 const idx = typeof getTaskScheduleIndexState === 'function'
  ? getTaskScheduleIndexState()
  : { status: 'idle', byTaskId: new Map() };
 const taskId = Number(task.id);
 const linked = idx.byTaskId instanceof Map && Number.isInteger(taskId) ? (idx.byTaskId.get(taskId) || []) : [];
 const koNow = (typeof lang !== 'undefined' ? lang : (document.documentElement.lang || 'ko')) !== 'en';
 const chip = computeTaskScheduleChip(task, linked, idx.status, Date.now(), koNow);
 if (!chip) return null;
 const useKo = typeof t === 'function' ? (t('ko', 'en') === 'ko') : koNow;
 const label = useKo ? chip.label_ko : chip.label_en;
 const btn = document.createElement('button');
 btn.type = 'button';
 btn.className = 'task-sched-chip task-sched-chip--' + chip.kind + (chip.kind === 'scheduled' && chip.overdue ? ' is-overdue' : '');
 btn.textContent = label;
 if (chip.kind === 'scheduled') {
  const timeText = String(chip.scheduledAt || '');
  const fullLabel = (timeText ? timeText + ' · ' : '') + label + ' · ' + String(chip.durationMin || 60) + (useKo ? '분' : 'min');
  btn.title = fullLabel;
  btn.setAttribute('aria-label', (useKo ? '업무 일정 열기: ' : 'Open task schedule: ') + fullLabel);
 } else {
  btn.title = label;
  btn.setAttribute('aria-label', useKo ? '이 업무의 일정 추가' : 'Add a schedule for this task');
 }
 btn.addEventListener('click', event => {
  event.stopPropagation();
  if (chip.kind === 'scheduled') {
   if (typeof openTaskScheduleFromChip === 'function') openTaskScheduleFromChip(chip.schedule, btn);
  } else if (typeof openTaskScheduleCreateFromChip === 'function') {
   openTaskScheduleCreateFromChip(task);
  }
 });
 return btn;
}


function createTimeblockMutationId(prefix) {
 const base = String(prefix || 'timeblock');
 try {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return base + '-' + crypto.randomUUID();
 } catch {}
 return base + '-' + Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10);
}
function timeblockTaskById(rawId) {
 const id = Number(rawId);
 if (!Number.isInteger(id) || id <= 0) return null;
 return boardTasks().find(row => Number(row && row.id) === id) || null;
}

// --- Topic Color Coding: view decorators & quick color popover ---
function boardTopicColorSig() {
 const snap = typeof displayed !== 'undefined' && displayed ? displayed : null;
 if (!snap) return '';
 const rooms = Array.isArray(snap.rooms) ? snap.rooms : [];
 const tc = snap.topic_colors && typeof snap.topic_colors === 'object' && !Array.isArray(snap.topic_colors) ? snap.topic_colors : {};
 const roomSig = rooms.filter(r => r && r.color).map(r => String(r.id) + '=' + normalizeTopicColorId(r.color)).join(',');
 const themeSig = Object.keys(tc).sort().map(k => k + '=' + normalizeTopicColorId(tc[k])).join(',');
 return roomSig + ';' + themeSig;
}

function taskTopicContext() {
 const snap = typeof displayed !== 'undefined' && displayed ? displayed : {};
 const tasks = typeof boardTasks === 'function' ? boardTasks() : (Array.isArray(snap.tasks) ? snap.tasks : []);
 const rooms = Array.isArray(snap.rooms) ? snap.rooms : (typeof customRooms !== 'undefined' && Array.isArray(customRooms) ? customRooms : []);
 const topicColors = snap.topic_colors && typeof snap.topic_colors === 'object' && !Array.isArray(snap.topic_colors) ? snap.topic_colors : {};
 const idx = typeof getTaskScheduleIndexState === 'function' ? getTaskScheduleIndexState() : null;
 const st = typeof getScheduleState === 'function' ? getScheduleState() : null;
 const schedules = [];
 if (st && Array.isArray(st.schedules)) schedules.push(...st.schedules);
 if (st && Array.isArray(st.upcomingSchedules)) schedules.push(...st.upcomingSchedules);
 return { tasks, rooms, topicColors, scheduleIndex: idx, schedules };
}

function applyTopicCssVars(node, colorId) {
 if (!node || !node.style) return;
 const c = normalizeTopicColorId(colorId);
 if (!c) {
  node.style.removeProperty('--topic-bar-color');
  node.style.removeProperty('--topic-text-color');
  node.style.removeProperty('--topic-bg-color');
  return;
 }
 node.style.setProperty('--topic-bar-color', 'var(--topic-bar-' + c + ')');
 node.style.setProperty('--topic-text-color', 'var(--topic-text-' + c + ')');
 node.style.setProperty('--topic-bg-color', 'var(--topic-bg-' + c + ')');
}

function topicStatusLabel(status) {
 const s = String(status || 'queued');
 const map = {
  queued: ['대기', 'Queued'],
  in_progress: ['진행', 'Active'],
  review: ['확인 필요', 'Needs review'],
  done: ['완료', 'Done'],
 };
 const pair = map[s] || map.queued;
 return t(pair[0], pair[1]);
}

let topicPopoverEl = null;
let topicPopoverAnchor = null;
let topicPopoverIdent = null;

function ensureTopicPopover() {
 if (topicPopoverEl && topicPopoverEl.isConnected) return topicPopoverEl;
 const pop = document.createElement('div');
 pop.id = 'topicColorPopover';
 pop.className = 'topic-color-popover';
 pop.setAttribute('role', 'dialog');
 pop.setAttribute('aria-modal', 'false');
 pop.hidden = true;
 document.body.appendChild(pop);
 topicPopoverEl = pop;
 return pop;
}

function positionTopicPopover(anchor) {
 const pop = topicPopoverEl;
 if (!pop || !anchor || typeof anchor.getBoundingClientRect !== 'function') return;
 const rect = anchor.getBoundingClientRect();
 const popRect = pop.getBoundingClientRect();
 const vw = window.innerWidth || 1024;
 const vh = window.innerHeight || 768;
 const gap = 6;
 let left = rect.left;
 let top = rect.bottom + gap;
 if (left + popRect.width > vw - 8) left = Math.max(8, vw - popRect.width - 8);
 if (top + popRect.height > vh - 8) top = Math.max(8, rect.top - popRect.height - gap);
 if (left < 8) left = 8;
 if (top < 8) top = 8;
 pop.style.left = Math.round(left) + 'px';
 pop.style.top = Math.round(top) + 'px';
}

function closeTopicColorPopover(restoreFocus) {
 if (!topicPopoverEl) return;
 topicPopoverEl.hidden = true;
 if (restoreFocus && topicPopoverAnchor && typeof topicPopoverAnchor.focus === 'function') {
  try { topicPopoverAnchor.focus(); } catch {}
 }
 topicPopoverAnchor = null;
 topicPopoverIdent = null;
}

async function applyTopicColorSelection(ident, colorChoice) {
 if (!ident) return false;
 const choice = colorChoice === 'auto' ? 'auto' : normalizeTopicColorId(colorChoice);
 if (!choice) return false;
 try {
  if (ident.roomId && !String(ident.key || '').startsWith('theme:')) {
   await api('/api/rooms/' + encodeURIComponent(ident.roomId), { method: 'PATCH', body: JSON.stringify({ color: choice }) });
  } else if (ident.themeKey) {
   await api('/api/topic-colors', { method: 'PATCH', body: JSON.stringify({ key: ident.themeKey, color: choice }) });
  } else {
   return false;
  }
  closeTopicColorPopover(false);
  if (typeof showToast === 'function') {
   const name = topicColorLabel(choice, true) || t('자동', 'Auto');
   showToast(t('주제 색상을 ' + name + '(으)로 변경했습니다.', 'Topic color set to ' + name + '.'), 'success');
  }
  if (typeof refresh === 'function') await refresh();
  return true;
 } catch (err) {
  if (typeof showToast === 'function') showToast(String(err && err.message ? err.message : err), 'warn');
  return false;
 }
}

function openTopicColorPopover(anchor, ident) {
 if (!anchor || !ident) return;
 const pop = ensureTopicPopover();
 topicPopoverAnchor = anchor;
 topicPopoverIdent = ident;
 pop.replaceChildren();
 const preferKo = typeof t === 'function' ? (t('ko', 'en') === 'ko') : true;
 const head = document.createElement('div');
 head.className = 'topic-color-popover-head';
 const title = document.createElement('strong');
 title.textContent = t('주제 색상', 'Topic color');
 const topicName = document.createElement('span');
 topicName.className = 'topic-color-popover-name';
 topicName.textContent = String(ident.label || '');
 head.append(title, topicName);
 pop.appendChild(head);
 const grid = document.createElement('div');
 grid.className = 'topic-color-swatch-grid';
 const currentColor = normalizeTopicColorId(ident.color);
 const addSwatch = (id, label, isAuto) => {
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.className = 'topic-color-swatch' + (isAuto ? ' is-auto' : '');
  btn.dataset.colorId = id;
  btn.setAttribute('aria-pressed', String(id === (currentColor || 'auto')));
  btn.setAttribute('aria-label', label);
  btn.title = label;
  if (isAuto) btn.textContent = t('자동', 'Auto');
  btn.addEventListener('click', async ev => {
   ev.preventDefault();
   ev.stopPropagation();
   for (const sw of grid.querySelectorAll('.topic-color-swatch')) sw.disabled = true;
   await applyTopicColorSelection(topicPopoverIdent, id);
  });
  grid.appendChild(btn);
 };
 addSwatch('auto', preferKo ? '자동 (충돌 없는 색 자동 선택)' : 'Auto (first non-colliding color)', true);
 for (const meta of TOPIC_COLOR_PALETTE) addSwatch(meta.id, preferKo ? meta.labelKo : meta.labelEn, false);
 pop.appendChild(grid);
 pop.hidden = false;
 positionTopicPopover(anchor);
 const first = grid.querySelector('.topic-color-swatch[aria-pressed="true"]') || grid.querySelector('.topic-color-swatch');
 if (first && typeof first.focus === 'function') {
  try { first.focus({ preventScroll: true }); } catch { first.focus(); }
 }
}

function wireTopicTrigger(node, ident) {
 if (!node || !ident) return;
 node.dataset.topicSwatchTrigger = '1';
 node.setAttribute('role', 'button');
 node.setAttribute('aria-label', t((ident.label || '주제') + ' 색상 변경', 'Change color for ' + (ident.label || 'topic')));
 node.title = node.getAttribute('aria-label');
 const open = ev => {
  if (ev) {
   ev.preventDefault();
   ev.stopPropagation();
  }
  openTopicColorPopover(node, ident);
 };
 node.addEventListener('click', open);
 node.addEventListener('keydown', ev => {
  if (ev.key === 'Enter' || ev.key === ' ') open(ev);
 });
}

function buildTopicChipElement(ident, extraClass) {
 const chip = document.createElement('button');
 chip.type = 'button';
 chip.className = 'topic-chip' + (extraClass ? ' ' + extraClass : '');
 chip.dataset.topicDynamic = '1';
 chip.dataset.topicKey = ident.key;
 chip.dataset.topicColor = ident.color || '';
 if (ident.roomId) chip.dataset.topicRoomId = ident.roomId;
 if (ident.themeKey) chip.dataset.topicThemeKey = ident.themeKey;
 chip.setAttribute('aria-haspopup', 'dialog');
 chip.setAttribute('aria-label', t((ident.label || '주제') + ' 색상 변경', 'Change color for ' + (ident.label || 'topic')));
 chip.title = chip.getAttribute('aria-label');
 const dot = document.createElement('i');
 dot.className = 'topic-chip-dot';
 dot.setAttribute('aria-hidden', 'true');
 const lbl = document.createElement('span');
 lbl.className = 'topic-chip-label';
 lbl.textContent = String(ident.label || '');
 chip.append(dot, lbl);
 chip.addEventListener('click', ev => {
  ev.preventDefault();
  ev.stopPropagation();
  openTopicColorPopover(chip, ident);
 });
 return chip;
}

function clearTopicDecoration(el) {
 if (!el) return;
 delete el.dataset.topicColor;
 delete el.dataset.topicKey;
 applyTopicCssVars(el, null);
 for (const n of el.querySelectorAll('[data-topic-dynamic="1"]')) n.remove();
 const listMeta = el.querySelector('.board-list-meta');
 if (listMeta) listMeta.classList.remove('has-topic-chip');
}

function decorateBoardTaskTopic(el, task) {
 if (!el || !task) return;
 const ident = resolveTaskTopicIdentity(task, taskTopicContext());
 clearTopicDecoration(el);
 if (!ident || !ident.color) return;
 el.dataset.topicColor = ident.color;
 el.dataset.topicKey = ident.key;
 applyTopicCssVars(el, ident.color);
 if (el.classList.contains('task-card')) {
  const metaLeft = el.querySelector('.task-card-meta-left');
  if (metaLeft) {
   metaLeft.appendChild(buildTopicChipElement(ident, 'topic-chip--compact'));
   const st = document.createElement('span');
   st.className = 'topic-status-pill';
   st.dataset.topicDynamic = '1';
   st.dataset.status = String(task.status || 'queued');
   st.textContent = topicStatusLabel(task.status);
   metaLeft.appendChild(st);
  }
  return;
 }
 if (el.classList.contains('board-list-row')) {
  // The colored pill replaces the plain topic text in list rows so the topic
  // name is never rendered twice (plain span + pill) side by side.
  const meta = el.querySelector('.board-list-meta');
  if (meta) {
   meta.textContent = '';
   meta.classList.add('has-topic-chip');
   meta.appendChild(buildTopicChipElement(ident, 'topic-chip--compact'));
  }
  return;
 }
 const main = el.querySelector('.btl-main');
 if (main) main.appendChild(buildTopicChipElement(ident, 'topic-chip--compact'));
}

function decorateScheduleTopicElement(el, item) {
 if (!el || !item) return;
 const ident = resolveScheduleTopicIdentity(item, taskTopicContext());
 clearTopicDecoration(el);
 if (!ident || !ident.color) return;
 el.dataset.topicColor = ident.color;
 el.dataset.topicKey = ident.key;
 applyTopicCssVars(el, ident.color);
 let themeSpan = el.querySelector('.sched-card-theme, .sched-agenda-theme');
 if (!themeSpan) {
  const host = el.querySelector('.sched-card-head, .sched-agenda-card-top');
  if (host) {
   themeSpan = document.createElement('span');
   themeSpan.className = el.classList.contains('sched-agenda-card') ? 'sched-agenda-theme sched-topic-chip' : 'sched-card-theme sched-topic-chip';
   themeSpan.dataset.topicDynamic = '1';
   themeSpan.textContent = String(ident.label || '');
   const timeEl = host.querySelector('.sched-time');
   if (timeEl) host.insertBefore(themeSpan, timeEl);
   else host.appendChild(themeSpan);
  }
 }
 if (themeSpan) wireTopicTrigger(themeSpan, ident);
}

document.addEventListener('pointerdown', ev => {
 if (!topicPopoverEl || topicPopoverEl.hidden) return;
 const tgt = ev.target;
 if (tgt && (topicPopoverEl.contains(tgt) || (topicPopoverAnchor && topicPopoverAnchor.contains(tgt)))) return;
 closeTopicColorPopover(false);
}, true);
document.addEventListener('keydown', ev => {
 if (ev.key === 'Escape' && topicPopoverEl && !topicPopoverEl.hidden) {
  ev.preventDefault();
  ev.stopPropagation();
  closeTopicColorPopover(true);
 }
}, true);
window.addEventListener('resize', () => {
 if (topicPopoverEl && !topicPopoverEl.hidden && topicPopoverAnchor) positionTopicPopover(topicPopoverAnchor);
});
window.addEventListener('scroll', () => {
 if (topicPopoverEl && !topicPopoverEl.hidden) closeTopicColorPopover(false);
}, true);
