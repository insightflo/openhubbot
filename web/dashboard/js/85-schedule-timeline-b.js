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
 if ($('schedCountAll')) $('schedCountAll').textContent = String(Number(counts.all) || 0);
 if ($('schedCountPending')) $('schedCountPending').textContent = String(Number(counts.pending) || 0);
 if ($('schedCountDone')) $('schedCountDone').textContent = String(Number(counts.done) || 0);
 if ($('schedCountHold')) $('schedCountHold').textContent = String(Number(counts.hold) || 0);
 if ($('schedCountDeferred')) $('schedCountDeferred').textContent = String(Number(counts.deferred) || 0);
 for (const chip of document.querySelectorAll('.sched-filter-chip[data-sched-status-filter]')) {
  chip.setAttribute('aria-pressed', String(chip.getAttribute('data-sched-status-filter') === st.statusFilter));
 }
 const botSel = $('schedBotFilter');
 if (botSel) {
  const prevBot = st.botFilter || '';
  botSel.replaceChildren();
  const allBotOpt = document.createElement('option');
  allBotOpt.value = '';
  allBotOpt.textContent = t('전체 봇', 'All bots');
  botSel.appendChild(allBotOpt);
  for (const bot of (st.bots || [])) {
   if (!bot || !bot.id) continue;
   const opt = document.createElement('option');
   opt.value = String(bot.id);
   opt.textContent = typeof peerLabel === 'function' ? peerLabel(bot) : String(bot.alias || bot.id);
   botSel.appendChild(opt);
  }
  botSel.value = prevBot;
 }
 const themeSel = $('schedThemeFilter');
 if (themeSel) {
  const prev = st.themeFilter;
  themeSel.replaceChildren();
  const allOpt = document.createElement('option');
  allOpt.value = '';
  allOpt.textContent = t('전체 주제', 'All themes');
  themeSel.appendChild(allOpt);
  for (const th of (st.themes || [])) {
   const opt = document.createElement('option');
   opt.value = String(th);
   opt.textContent = String(th);
   themeSel.appendChild(opt);
  }
  themeSel.value = prev;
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
 st.inspectorOpen = false;
 st.selectedId = null;
 if (drawer) {
  drawer.classList.remove('is-open');
  drawer.hidden = true;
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
 if (!drawer) return;
 st.selectedId = String(item.id);
 st.inspectorOpen = true;
 if (triggerEl) st.returnFocusEl = triggerEl;
 const deferRearmInput = $('schedDeferRearm');
 if (deferRearmInput) {
  deferRearmInput.checked = false;
  if (deferRearmInput.dataset) deferRearmInput.dataset.scheduleId = String(item.id);
 }
 drawer.hidden = false;
 requestAnimationFrame(() => { if (st.inspectorOpen) drawer.classList.add('is-open'); });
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
 for (const key of ['total','all','pending','done','hold','deferred']) {
  const base = Number(counts[key]) || 0;
  const extra = Number(sidecar.counts[key]) || 0;
  counts[key] = base + extra;
 }
 if (!Number.isFinite(Number(counts.all))) counts.all = Number(counts.total) || 0;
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
 document.body.classList.toggle('schedule-mode', scheduleOpen);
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
  $('schedSearchInput').addEventListener('input', () => {
   cancelSchedulePointerGesture();
   st.searchQuery = $('schedSearchInput').value || '';
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('schedule');   renderScheduleView();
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
wireSchedLedgerStrip();
applyStaticLang();
// --- Bot Schedule Timeline Dashboard (end) ---
