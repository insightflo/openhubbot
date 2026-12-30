// --- Job cards: HubBot work shown where it was asked for (start) ---
// A job that runs beside the chat gets one card under the message that asked
// for it, and a panel with its steps. Cards refresh only while the chat is
// open and work is running; nothing here raises a notification.
const JOB_CARDS_POLL_MS = 5000;
/** Waits after the first, second, ... failure in a row; the last one repeats. */
const JOB_CARDS_RETRY_MS = [5000, 10000, 20000, 60000];
const JOB_CARDS_LIMIT = 30;
/** A sent message may still turn into a job for this long. */
const JOB_CARDS_AWAIT_REPLY_MS = 10 * 60 * 1000;
const JOB_ACTIVITY_LABELS = {
 thinking: ['다음 할 일을 정하고 있어요', 'Deciding what to do next'],
 planning: ['단계를 정리하고 있어요', 'Organizing the steps'],
 reports: ['보고서를 살펴보고 있어요', 'Reading reports'],
 history: ['지난 대화를 찾아보고 있어요', 'Searching past chats'],
 ledger: ['함께 쓰는 기록을 확인하고 있어요', 'Checking shared records'],
 bot: ['다른 봇에게 확인하고 있어요', 'Checking with another bot'],
 web: ['웹에서 찾아보고 있어요', 'Looking it up on the web'],
 working: ['작업하고 있어요', 'Working on it'],
};
const newJobCardState = () => ({
 login: token,
 epoch: generation,
 cards: [],
 pending: 0,
 supported: true,
 denied: false,
 failures: 0,
 loading: false,
 again: false,
 timer: 0,
 seenKey: '',
 openId: 0,
 returnFocus: null,
 drafts: {},
 errors: {},
 busy: false,
});
let jobCardState = newJobCardState();

// ---- data ----
function normalizeJobCard(raw) {
 const src = hubBotPlainObject(raw);
 const id = src ? Number(src.id) : NaN;
 if (!Number.isSafeInteger(id) || id <= 0) return null;
 const direction = hubBotPlainObject(src.direction);
 const live = hubBotPlainObject(src.live);
 const waiting = live ? hubBotPlainObject(live.waiting_on) : null;
 return {
  id,
  status: normalizeHubBotJobStatus(src.status),
  title: text(src.title).trim() || t('작업 #' + id, 'Job #' + id),
  request: text(src.request).trim(),
  requestMessageId: Number(src.request_message_id) || 0,
  replyMessageId: Number(src.reply_message_id) || 0,
  roomId: text(src.room_id).trim() || HUBBOT_ROOM_ID,
  createdAt: text(src.created_at),
  startedAt: text(src.started_at),
  finishedAt: text(src.finished_at),
  steps: (Array.isArray(src.steps) ? src.steps : []).map(step => ({
   title: text(step && step.title).trim(),
   status: text(step && step.status).trim(),
   detail: text(step && step.detail).trim(),
  })).filter(step => step.title),
  blockedReason: text(src.blocked_reason).trim(),
  progressDetail: text(src.progress_detail).trim(),
  notes: Array.isArray(src.steering_notes) ? src.steering_notes.map(note => text(note).trim()).filter(Boolean) : [],
  direction: direction && text(direction.note).trim() ? { state: text(direction.state), note: text(direction.note).trim() } : null,
  activity: live ? text(live.activity) : '',
  waitingOn: waiting ? { name: text(waiting.name).trim(), seconds: Number(waiting.seconds) || 0 } : null,
  resultSummary: text(src.result_summary).trim(),
  error: text(src.error).trim(),
 };
}
function isJobCardActive(card) {
 return card.status === 'queued' || card.status === 'running' || card.status === 'waiting';
}
/** Index of the step being worked on; the step count when all are done. */
function jobCurrentStep(card) {
 const running = card.steps.findIndex(step => step.status === 'in_progress' || step.status === 'blocked');
 if (running >= 0) return running;
 const next = card.steps.findIndex(step => step.status !== 'completed');
 return next >= 0 ? next : card.steps.length;
}
function jobStatusText(card) {
 if (card.status === 'queued') return t('곧 시작해요', 'Starting soon');
 if (card.status === 'waiting') return card.blockedReason ? t('막혔어요', 'Blocked') : t('진행 대기', 'Waiting');
 if (card.status === 'completed') return t('끝났어요', 'Done');
 if (card.status === 'failed') return t('끝내지 못했어요', 'Not finished');
 if (card.status === 'cancelled') return t('멈췄어요', 'Stopped');
 return card.blockedReason ? t('막혔어요', 'Blocked') : t('진행 중', 'In progress');
}
function jobStepCountText(card) {
 const total = card.steps.length;
 if (!total) return '';
 if (!isJobCardActive(card)) return t(total + '단계', total + (total === 1 ? ' step' : ' steps'));
 const now = Math.min(jobCurrentStep(card) + 1, total);
 return t(total + '단계 중 ' + now + '단계', 'Step ' + now + ' of ' + total);
}
function jobDurationText(card) {
 const start = Date.parse(card.startedAt || card.createdAt), end = Date.parse(card.finishedAt);
 if (!Number.isFinite(start) || !Number.isFinite(end) || end < start) return '';
 const minutes = Math.round((end - start) / 60000);
 if (minutes < 1) return t('1분 안에 끝남', 'under a minute');
 if (minutes < 60) return t(minutes + '분 걸림', 'took ' + minutes + ' min');
 return t(Math.floor(minutes / 60) + '시간 ' + (minutes % 60) + '분 걸림', 'took ' + Math.floor(minutes / 60) + ' h ' + (minutes % 60) + ' min');
}
/** One line on what the job is doing now, most specific source first. */
function jobNowText(card) {
 if (card.status === 'queued') return t('앞선 작업이 끝나면 시작해요', 'Starts when earlier work ends');
 if (card.blockedReason) return card.blockedReason;
 if (card.waitingOn && card.waitingOn.name) {
  const minutes = Math.floor(card.waitingOn.seconds / 60);
  return minutes
   ? t(card.waitingOn.name + '의 답을 ' + minutes + '분째 기다려요', 'Waiting ' + minutes + ' min for ' + card.waitingOn.name)
   : t(card.waitingOn.name + '의 답을 기다려요', 'Waiting for ' + card.waitingOn.name);
 }
 const step = card.steps[jobCurrentStep(card)];
 if (step) return step.detail || (card.status === 'waiting' && card.progressDetail) || step.title;
 if (card.progressDetail) return card.progressDetail;
 if (card.status === 'waiting') return t('다음 단계를 기다리고 있어요', 'Waiting for the next step');
 const label = JOB_ACTIVITY_LABELS[card.activity] || JOB_ACTIVITY_LABELS.working;
 return t(label[0], label[1]);
}
function jobDirectionText(card) {
 if (!card.direction) return '';
 if (card.direction.state === 'off_request') return t('부탁에서 벗어난 것 같아요', 'This may be off your request');
 if (card.direction.state === 'back_on_track') return t('부탁에서 벗어났다가 되돌아왔어요', 'Drifted, then came back to your request');
 return '';
}
/** Another sign-in: nothing of the old one stays or arrives late. */
function resetJobCardsOnSignIn() {
 // A plain reconnect keeps the cards and what was typed, and may ask again.
 if (jobCardState.epoch !== generation) { jobCardState.epoch = generation; jobCardState.denied = false; }
 if (jobCardState.login === token) return;
 clearTimeout(jobCardState.timer);
 jobCardState = newJobCardState();
 placeJobCards();
 renderJobPanel();
}
function jobCardsInRoom(cfg) {
 return Boolean(cfg && hubBotSnapshot()) && cfg.type !== 'history' && cfg.type !== 'peer_pair' && cfg.type !== 'all'
  && (cfg.type !== 'direct' || cfg.id === HUBBOT_ROOM_ID);
}
/** Cards can be seen right now, so asking the hub makes sense. */
function jobCardsOnScreen() {
 const dlg = $('messengerDialog');
 return Boolean(dlg && dlg.open) && !document.hidden && jobCardsInRoom(lastRenderedRoomCfg);
}
async function refreshJobCards() {
 resetJobCardsOnSignIn();
 const state = jobCardState;
 if (!state.supported || state.denied || !jobCardsOnScreen()) return;
 if (state.loading) { state.again = true; return; }
 state.loading = true;
 clearTimeout(state.timer);
 state.timer = 0;
 try {
  const res = await hubBotOptionalGet('/api/hubbot/jobs?view=card&limit=' + JOB_CARDS_LIMIT);
  // An older hub or engine has no cards; stop asking until the next sign-in.
  state.supported = Boolean(res && Array.isArray(res.cards));
  state.cards = state.supported ? res.cards.map(normalizeJobCard).filter(Boolean) : [];
  state.pending = state.supported ? Number(res.pending) || 0 : 0;
  state.failures = 0;
 } catch (error) {
  // Keep the cards on screen and try again later, but never while signed out.
  state.failures += 1;
  state.denied = [401, 403].includes(hubBotApiStatus(error));
 } finally {
  state.loading = false;
 }
 if (state !== jobCardState || state.login !== token) return;
 placeJobCards(true);
 renderJobPanel();
 if (state.again) { state.again = false; void refreshJobCards(); return; }
 scheduleJobCardPoll();
}
function jobCardsAwaitReply() {
 const last = lastRenderedRoomTimeline && lastRenderedRoomTimeline.length ? lastRenderedRoomTimeline[lastRenderedRoomTimeline.length - 1] : null;
 return Boolean(last && last.fromMe && Date.now() - Date.parse(last.sent_at) < JOB_CARDS_AWAIT_REPLY_MS);
}
function scheduleJobCardPoll() {
 clearTimeout(jobCardState.timer);
 jobCardState.timer = 0;
 const { supported, denied, failures, pending, cards } = jobCardState;
 if (!supported || denied || !jobCardsOnScreen()) return;
 if (!failures && !pending && !cards.some(isJobCardActive) && !jobCardsAwaitReply()) return;
 const wait = failures ? JOB_CARDS_RETRY_MS[Math.min(failures, JOB_CARDS_RETRY_MS.length) - 1] : JOB_CARDS_POLL_MS;
 jobCardState.timer = setTimeout(() => { jobCardState.timer = 0; void refreshJobCards(); }, wait);
}

// ---- card in the chat ----
function jobSvg(tag, attrs) {
 const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
 for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
 return node;
}
/** Steps as dots on a line. A detour bends the stretch before the current step. */
function buildJobRail(card) {
 const total = card.steps.length;
 if (total < 2) return null;
 const now = jobCurrentStep(card), off = card.direction && jobDirectionText(card) ? Math.max(1, Math.min(now, total - 1)) : 0;
 const width = 300, x = index => 8 + (width - 16) * index / (total - 1);
 const svg = jobSvg('svg', { viewBox: '0 0 ' + width + ' 26', class: 'job-rail', role: 'img', 'aria-label': [jobStepCountText(card), jobDirectionText(card)].filter(Boolean).join(', ') });
 for (let index = 1; index < total; index += 1) {
  const from = x(index - 1), to = x(index), bend = (to - from) * 0.28;
  svg.append(jobSvg('path', { d: 'M' + from + ' 9H' + to, class: index === off ? 'job-rail-skip' : (index <= now ? 'job-rail-done' : 'job-rail-todo') }));
  if (index === off) {
   svg.append(jobSvg('path', { d: 'M' + from + ' 9C' + (from + bend) + ' 9 ' + (from + bend / 2) + ' 22 ' + (from + bend * 1.6) + ' 22H' + (to - bend * 1.6) + 'C' + (to - bend / 2) + ' 22 ' + (to - bend) + ' 9 ' + to + ' 9', class: 'job-rail-off' }));
  }
 }
 for (let index = 0; index < total; index += 1) {
  const kind = index < now ? 'done' : (index === now ? 'now' : 'todo');
  svg.append(jobSvg('circle', { cx: x(index), cy: 9, r: kind === 'now' ? 6 : 4.5, class: 'job-dot-' + kind }));
 }
 return svg;
}
function jobCardSig(card) {
 return JSON.stringify([lang, card, jobCardState.openId === card.id]);
}
function fillJobCard(node, card) {
 const active = isJobCardActive(card);
 node.className = 'job-card is-' + card.status + (active ? '' : ' is-compact') + (card.blockedReason && active ? ' is-blocked' : '');
 node.setAttribute('aria-expanded', String(jobCardState.openId === card.id));
 node.replaceChildren();
 const count = jobStepCountText(card);
 if (!active) {
  node.append(
   createKubaiIcon(card.status === 'completed' ? 'check' : (card.status === 'failed' ? 'alert' : 'stop'), { size: 'sm' }),
   el('span', 'job-card-title', card.title),
   el('span', 'job-card-sub', [jobStatusText(card), count, jobDurationText(card)].filter(Boolean).join(' · ')),
  );
  if (card.direction && card.direction.state === 'off_request') node.append(el('span', 'job-card-off', jobDirectionText(card)));
  return;
 }
 const head = el('span', 'job-card-head');
 head.append(el('span', 'job-card-badge', jobStatusText(card)));
 if (count) head.append(el('span', 'job-card-sub', count));
 node.append(head, el('span', 'job-card-title', card.title));
 const rail = buildJobRail(card);
 if (rail) node.append(rail);
 node.append(el('span', 'job-card-now', jobNowText(card)));
 const direction = jobDirectionText(card);
 if (direction) node.append(el('span', 'job-card-off', card.direction.state === 'off_request' ? direction + ': ' + card.direction.note : direction));
}
function buildJobCard(card) {
 const row = el('div', 'job-card-row');
 row.dataset.jobId = String(card.id);
 const button = el('button', 'job-card');
 button.type = 'button';
 button.setAttribute('aria-controls', 'ktmJobPanel');
 button.addEventListener('click', () => openJobPanel(card.id, button));
 row.append(button);
 return row;
}
/** Bubble of a message, also when it was folded into another one. */
function jobMessageBubble(log, id) {
 return [...log.querySelectorAll('.kt-bubble[data-msg-id]')]
  .find(node => node.dataset.msgId === String(id) || text(node.dataset.msgIds).split(',').includes(String(id))) || null;
}
/** Message row the card belongs under, or null when that part is not loaded. */
function jobCardAnchor(log, card, timeline) {
 const rowOf = id => {
  const hit = jobMessageBubble(log, id);
  return hit ? hit.closest('.kt-row') : null;
 };
 if (card.requestMessageId) return rowOf(card.requestMessageId);
 const createdAt = Date.parse(card.createdAt);
 for (let index = timeline.length - 1; index >= 0; index -= 1) {
  if (Date.parse(timeline[index].sent_at) <= createdAt) return rowOf(timeline[index].id);
 }
 return null;
}
/** Put this room's cards into the open chat log, touching only changed ones. */
function placeJobCards(keepScroll = false) {
 const log = $('ktmLog');
 const cfg = lastRenderedRoomCfg, timeline = lastRenderedRoomTimeline || [];
 if (!log || !cfg) return;
 const cards = jobCardState.cards.filter(card => card.roomId === cfg.id).sort((a, b) => a.id - b.id);
 const existing = new Map([...log.querySelectorAll('.job-card-row')].map(row => [row.dataset.jobId, row]));
 if (!cards.length && !existing.size) return;
 const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 64;
 // The first message in view stays where it is, whatever changes above it.
 const held = keepScroll && !nearBottom ? [...log.querySelectorAll('.kt-row')].find(node => node.offsetTop >= log.scrollTop) : null;
 const heldAt = held ? held.offsetTop - log.scrollTop : 0;
 for (const card of cards) {
  const key = String(card.id), anchor = jobCardAnchor(log, card, timeline);
  if (!anchor) continue;
  let row = existing.get(key);
  existing.delete(key);
  if (!row) row = buildJobCard(card);
  let slot = anchor;
  while (slot.nextElementSibling && slot.nextElementSibling !== row && slot.nextElementSibling.classList.contains('job-card-row') && Number(slot.nextElementSibling.dataset.jobId) < card.id) slot = slot.nextElementSibling;
  if (slot.nextElementSibling !== row) slot.after(row);
  const sig = jobCardSig(card);
  if (row.dataset.sig !== sig) { row.dataset.sig = sig; fillJobCard(row.firstElementChild, card); }
 }
 for (const [, row] of existing) row.remove();
 if (!keepScroll) return;
 if (nearBottom) log.scrollTop = log.scrollHeight;
 else if (held && held.offsetTop - log.scrollTop !== heldAt) log.scrollTop = held.offsetTop - heldAt;
}
/** Called after every chat render. */
function syncJobCards(cfg, timeline) {
 resetJobCardsOnSignIn();
 if (jobCardState.openId && !jobCardState.cards.some(card => card.id === jobCardState.openId && card.roomId === cfg.id)) closeJobPanel(false);
 if (!jobCardsInRoom(cfg) || !jobCardsOnScreen()) { jobCardState.seenKey = ''; return; }
 placeJobCards();
 const last = timeline.length ? timeline[timeline.length - 1] : null;
 const key = cfg.id + ':' + (last ? last.id : '');
 if (key === jobCardState.seenKey) {
  if (!jobCardState.timer && !jobCardState.loading) scheduleJobCardPoll();
  return;
 }
 jobCardState.seenKey = key;
 void refreshJobCards();
}

/** The chat closed: stop asking, and read again when it opens. */
function leaveJobCards() {
 closeJobPanel(false);
 jobCardState.seenKey = '';
 scheduleJobCardPoll();
}

// ---- job panel ----
function openJobPanel(id, trigger = null) {
 if (jobCardState.openId === id) { closeJobPanel(true); return; }
 if (typeof closeKtmBotPanel === 'function') closeKtmBotPanel(false);
 if (typeof closeThreadDrawer === 'function') closeThreadDrawer(false);
 if (typeof closeGalleryDrawer === 'function') closeGalleryDrawer(false);
 if (typeof setMessengerSplitMode === 'function') setMessengerSplitMode('off', true);
 saveJobPanelDraft();
 jobCardState.openId = id;
 jobCardState.returnFocus = trigger;
 $('ktmJobInput').value = jobCardState.drafts[id] || '';
 renderJobPanel();
 placeJobCards(true);
 $('ktmJobPanelClose').focus();
}
function closeJobPanel(restoreFocus = true) {
 if (!jobCardState.openId) return;
 saveJobPanelDraft();
 const id = jobCardState.openId;
 jobCardState.openId = 0;
 renderJobPanel();
 placeJobCards(true);
 if (!restoreFocus) return;
 const row = document.querySelector('.job-card-row[data-job-id="' + id + '"]');
 const target = jobCardState.returnFocus && jobCardState.returnFocus.isConnected ? jobCardState.returnFocus : (row && row.firstElementChild);
 if (target) target.focus();
}
function saveJobPanelDraft() {
 const input = $('ktmJobInput');
 if (jobCardState.openId && input) jobCardState.drafts[jobCardState.openId] = input.value;
}
function openJobCard() {
 return jobCardState.cards.find(card => card.id === jobCardState.openId) || null;
}
function renderJobPanel() {
 const dlg = $('messengerDialog'), panel = $('ktmJobPanel'), card = openJobCard();
 if (!dlg || !panel) return;
 panel.hidden = !card;
 dlg.classList.toggle('job-panel-open', Boolean(card));
 if (!card) return;
 const active = isJobCardActive(card);
 // The job ended while its field or Stop had focus: both go away now.
 if (!active && ($('ktmJobForm').contains(document.activeElement) || document.activeElement === $('ktmJobStopBtn'))) $('ktmJobPanelClose').focus();
 setTextIfChanged($('ktmJobPanelTitle'), card.title);
 $('ktmJobStopBtn').hidden = !active;
 $('ktmJobStopBtn').disabled = jobCardState.busy;
 $('ktmJobForm').hidden = !active;
 $('ktmJobSendBtn').disabled = jobCardState.busy;
 const error = $('ktmJobError');
 setTextIfChanged(error, jobCardState.errors[card.id] || '');
 error.hidden = !error.textContent;
 const body = $('ktmJobPanelBody'), sig = JSON.stringify([lang, card, jobCardState.busy]);
 if (body.dataset.sig === sig || hasSelectionInside(body)) return;
 const focusedAction = body.contains(document.activeElement) ? document.activeElement.dataset.jobAction : '';
 body.dataset.sig = sig;
 body.replaceChildren(...buildJobPanelSections(card).filter(Boolean));
 if (focusedAction) {
  const next = body.querySelector('[data-job-action="' + focusedAction + '"]');
  if (next) next.focus(); else $('ktmJobPanelClose').focus();
 }
}
function buildJobPanelSections(card) {
 const active = isJobCardActive(card);
 const request = el('section', 'job-panel-sec');
 request.append(el('h3', '', t('처음 부탁', 'Your request')), el('p', 'job-panel-request', card.request));
 const state = el('p', 'job-panel-state is-' + card.status, [jobStatusText(card), jobStepCountText(card), jobDurationText(card)].filter(Boolean).join(' · '));
 let steps = null;
 if (card.steps.length) {
  const now = jobCurrentStep(card);
  steps = el('ol', 'job-steps');
  card.steps.forEach((step, index) => {
   if (index === Math.min(now, card.steps.length - 1)) steps.append(...buildJobDetour(card, active));
   const kind = step.status === 'completed' ? 'done' : (index === now && active ? 'now' : 'todo');
   const item = el('li', 'job-step is-' + kind);
   if (kind === 'now') item.setAttribute('aria-current', 'step');
   const mark = el('span', 'job-step-mark');
   if (kind === 'done') mark.append(createKubaiIcon('check', { size: 'sm' }));
   const copy = el('div', 'job-step-copy');
   copy.append(el('span', 'job-step-title', step.title));
   if (step.detail) copy.append(el('span', 'job-step-detail', step.detail));
   if (kind === 'done') copy.append(el('span', 'sr-only', t('끝남', 'Done')));
   item.append(mark, copy);
   steps.append(item);
  });
 } else if (card.direction) {
  steps = el('ol', 'job-steps');
  steps.append(...buildJobDetour(card, active));
 }
 const nowLine = active && (!card.steps.length || card.waitingOn || card.blockedReason) ? el('p', 'job-panel-now', jobNowText(card)) : null;
 let notes = null;
 if (card.notes.length) {
  notes = el('section', 'job-panel-sec job-notes');
  notes.append(el('h3', '', t('도중에 전한 말', 'What you added')));
  for (const note of card.notes) notes.append(el('p', 'job-note', note));
 }
 let result = null;
 if (!active && (card.resultSummary || card.error)) {
  result = el('section', 'job-panel-sec');
  result.append(el('h3', '', card.status === 'completed' ? t('결과', 'Result') : t('멈춘 이유', 'Why it stopped')), el('p', 'job-panel-result', card.status === 'completed' ? card.resultSummary : (card.error || card.resultSummary)));
  if (card.replyMessageId && jobMessageBubble($('ktmLog'), card.replyMessageId)) {
   const jump = el('button', 'job-panel-link', t('대화에서 보기', 'Show in chat'));
   jump.type = 'button';
   jump.dataset.jobAction = 'jump';
   jump.addEventListener('click', () => jumpToMessageBubble(card.replyMessageId));
   result.append(jump);
  }
 }
 return [state, request, nowLine, steps, notes, result];
}
function buildJobDetour(card, active) {
 const label = jobDirectionText(card);
 if (!label) return [];
 const item = el('li', 'job-step is-off');
 const mark = el('span', 'job-step-mark');
 const copy = el('div', 'job-step-copy');
 copy.append(el('span', 'job-step-title', label), el('span', 'job-step-detail', card.direction.note));
 if (active && card.direction.state === 'off_request') {
  copy.append(el('span', 'job-step-detail', t('허브봇에게 되돌리라고 알렸어요.', 'HubBot was told to return to it.')));
  const accept = el('button', 'job-panel-link', t('이대로 괜찮아요', 'This is fine'));
  accept.type = 'button';
  accept.dataset.jobAction = 'accept';
  accept.disabled = jobCardState.busy;
  accept.addEventListener('click', () => {
   void sendJobInstruction(card, t('방향이 달라졌다고 한 부분은 괜찮아요. 그대로 진행해 주세요: ', 'The part flagged as off my request is fine. Please continue: ') + card.direction.note, true);
  });
  copy.append(accept);
 }
 item.append(mark, copy);
 return [item];
}
async function sendJobInstruction(card, message, acceptDirection = false) {
 const trimmed = text(message).trim();
 if (!trimmed || jobCardState.busy) return false;
 return runJobAction(card, '/message', acceptDirection ? { message: trimmed, accept_direction: true } : { message: trimmed }, t('전하지 못했어요. 잠시 뒤에 다시 해 주세요.', 'Could not send it. Please try again shortly.'));
}
async function runJobAction(card, action, payload, fallback) {
 const state = jobCardState;
 state.busy = true;
 delete state.errors[card.id];
 renderJobPanel();
 let ok = false;
 try {
  await api('/api/hubbot/jobs/' + card.id + action, { method: 'POST', body: JSON.stringify(payload) });
  ok = true;
 } catch (error) {
  state.errors[card.id] = hubBotApiStatus(error) === 409 ? t('작업이 이미 마무리 중이라 더 받을 수 없어요.', 'This job is already finishing and takes no more input.') : fallback;
 } finally {
  state.busy = false;
 }
 if (state !== jobCardState) return ok;
 renderJobPanel();
 await refreshJobCards();
 return ok;
}
function syncJobPanelStaticLang() {
 const label = (id, ko, en) => { const node = $(id); if (node) { node.setAttribute('aria-label', t(ko, en)); } };
 label('ktmJobPanel', '작업 진행', 'Job progress');
 label('ktmJobPanelClose', '작업 진행 닫기', 'Close job progress');
 label('ktmJobInput', '이 작업에 전할 말', 'Instruction for this job');
 if ($('ktmJobInput')) $('ktmJobInput').placeholder = t('이 작업에 전할 말…', 'Tell this job…');
 if ($('ktmJobStopBtn')) $('ktmJobStopBtn').textContent = t('멈추기', 'Stop');
 if ($('ktmJobSendBtn')) $('ktmJobSendBtn').textContent = t('전하기', 'Send');
 placeJobCards(true);
 renderJobPanel();
}
function initJobCards() {
 if (!$('ktmJobPanel')) return;
 $('ktmJobPanelClose').addEventListener('click', () => closeJobPanel(true));
 $('ktmJobPanel').addEventListener('keydown', event => {
  if (event.key !== 'Escape' || event.isComposing) return;
  event.preventDefault();
  event.stopPropagation();
  closeJobPanel(true);
 });
 $('ktmJobStopBtn').addEventListener('click', () => {
  const card = openJobCard();
  if (!card || !window.confirm(t('"' + card.title + '" 작업을 멈출까요? 지금까지 한 일은 되돌리지 않아요.', 'Stop "' + card.title + '"? Work already done is not undone.'))) return;
  void runJobAction(card, '/cancel', {}, t('멈추지 못했어요. 잠시 뒤에 다시 해 주세요.', 'Could not stop it. Please try again shortly.'));
 });
 $('ktmJobForm').addEventListener('submit', event => {
  event.preventDefault();
  const card = openJobCard(), input = $('ktmJobInput'), sent = input.value;
  if (!card) return;
  void sendJobInstruction(card, sent).then(ok => {
   if (!ok) return;
   delete jobCardState.drafts[card.id];
   if (jobCardState.openId === card.id && input.value === sent) input.value = '';
  });
 });
 document.addEventListener('visibilitychange', () => { void refreshJobCards(); });
 syncJobPanelStaticLang();
}
initJobCards();
// --- Job cards (end) ---
