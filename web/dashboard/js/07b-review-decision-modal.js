// --- Wave 3 (#462): Dedicated Review / Decision Modal (#7 & #8) ---
// Single-focus centered modal for pending approvals, `확인 필요` tasks, and
// blocked / wake-limited schedules. Never reuses the generic Task Edit CRUD
// form unless the user explicitly clicks the secondary `업무 편집` action.

var reviewDecisionState = {
 open: false,
 item: null,
 returnFocus: null,
 noteOpen: false,
 busy: false,
};

function rdmIsEn() {
 try { return String((document.documentElement || {}).lang || '').toLowerCase() === 'en'; } catch { return false; }
}
function rdmT(ko, en) { return rdmIsEn() ? en : ko; }
function rdmText(v) { return v == null ? '' : String(v); }
function rdmEl(tag, cls, txt) {
 const node = document.createElement(tag);
 if (cls) node.className = cls;
 if (txt !== undefined && txt !== null) node.textContent = String(txt);
 return node;
}

function rdmFindTask(taskId) {
 const tid = Number(taskId);
 if (!Number.isInteger(tid) || tid <= 0) return null;
 if (typeof boardTasks === 'function') {
  const found = boardTasks().find(x => x && Number(x.id) === tid);
  if (found) return found;
 }
 if (typeof displayed !== 'undefined' && displayed && Array.isArray(displayed.tasks)) {
  const found = displayed.tasks.find(x => x && Number(x.id) === tid);
  if (found) return found;
 }
 return null;
}

function rdmFindSchedule(scheduleId) {
 const sid = String(scheduleId == null ? '' : scheduleId);
 if (!sid) return null;
 if (typeof ovScheduleRows === 'function') {
  const found = ovScheduleRows(typeof displayed !== 'undefined' ? displayed : null).find(s => s && String(s.id) === sid);
  if (found) return found;
 }
 return null;
}

function rdmFindApproval(approvalId) {
 const aid = Number(approvalId);
 if (!Number.isInteger(aid) || aid <= 0) return null;
 if (typeof displayed !== 'undefined' && displayed && Array.isArray(displayed.approvals)) {
  const found = displayed.approvals.find(a => a && Number(a.id) === aid);
  if (found) return found;
 }
 return null;
}

function extractReviewDecisionReason(item, task, schedule, en) {
 const isEn = typeof en === 'boolean' ? en : rdmIsEn();
 const tr = (ko, eng) => (isEn ? eng : ko);
 const kind = item && item.kind ? String(item.kind) : 'review_task';

 if (kind === 'approval') {
  const ap = (item && item.approval) || {};
  const summary = rdmText(ap.summary || ap.reason || (item && item.detail) || '').replace(/\s+/g, ' ').trim();
  return {
   badge: tr('승인 요청', 'Approval'),
   tone: 'warn',
   heading: tr('왜 대표님 확인이 필요한가', 'Why your decision is needed'),
   reason: summary || tr('담당 봇이 다음 단계 실행 전 대표님의 승인을 요청했습니다.', 'The bot is waiting for your approval before continuing.'),
  };
 }

 if (kind === 'schedule') {
  const sc = schedule || (item && item.schedule) || {};
  const wakeSkip = rdmText(sc.wakeup_skip_reason).trim();
  const why = rdmText(sc.why || sc.details || '').replace(/\s+/g, ' ').trim();
  const prefix = wakeSkip
   ? tr('자동 깨우기 제한으로 일정이 멈춰 있습니다 (' + wakeSkip + ').', 'Schedule paused due to wake limit (' + wakeSkip + ').')
   : tr('예정 시각이 지나 진행 여부를 확인해야 합니다.', 'Scheduled time has passed and needs confirmation.');
  return {
   badge: wakeSkip ? tr('막힘', 'Blocked') : tr('확인 필요', 'Needs review'),
   tone: 'warn',
   heading: tr('왜 대표님 확인이 필요한가', 'Why your review is needed'),
   reason: why ? (prefix + ' ' + why) : prefix,
  };
 }

 const tk = task || (item && item.task) || {};
 const updates = Array.isArray(tk.updates) ? tk.updates : [];
 let latestBotNote = '';
 for (let i = updates.length - 1; i >= 0; i -= 1) {
  const u = updates[i];
  const txt = rdmText(u && u.text).replace(/\s+/g, ' ').trim();
  if (txt) { latestBotNote = txt; break; }
 }
 const latest = rdmText(tk.latest_update).replace(/\s+/g, ' ').trim();
 const desc = rdmText(tk.description).replace(/\s+/g, ' ').trim();
 const reason = latest || latestBotNote || desc || tr('담당 봇이 작업을 마치고 대표님의 최종 확인을 기다리고 있습니다.', 'The assigned bot finished work and is waiting for your review.');
 return {
  badge: tr('확인 필요', 'Needs review'),
  tone: 'warn',
  heading: tr('왜 대표님 확인이 필요한가', 'Why your review is needed'),
  reason,
 };
}

function resolveReviewDecisionActions(kind, entity, en) {
 const isEn = typeof en === 'boolean' ? en : rdmIsEn();
 const tr = (ko, eng) => (isEn ? eng : ko);
 if (kind === 'approval') {
  return {
   primary: [
    { id: 'approve', label: tr('승인', 'Approve'), variant: 'primary' },
    { id: 'revise', label: tr('수정 지시', 'Request revision'), variant: 'default' },
    { id: 'reject', label: tr('거절', 'Reject'), variant: 'danger' },
   ],
   secondary: [
    { id: 'open_chat', label: tr('대화방 열기', 'Open Chat') },
   ],
  };
 }
 if (kind === 'schedule') {
  return {
   primary: [
    { id: 'rearm', label: tr('다시 깨우기 / 진행', 'Resume & Re-arm'), variant: 'primary' },
    { id: 'done', label: tr('완료', 'Mark Done'), variant: 'default' },
    { id: 'hold', label: tr('보류', 'Hold'), variant: 'default' },
   ],
   secondary: [
    { id: 'edit_schedule', label: tr('일정 상세 편집', 'Edit Schedule') },
   ],
  };
 }
 return {
  primary: [
   { id: 'approve_done', label: tr('확인 완료 (승인)', 'Approve & Complete'), variant: 'primary' },
   { id: 'request_rework', label: tr('수정 · 재작업 요청', 'Request Changes'), variant: 'default' },
   { id: 'hold_task', label: tr('보류', 'Hold'), variant: 'default' },
  ],
  secondary: [
   { id: 'edit_task', label: tr('업무 편집', 'Edit Task') },
   { id: 'open_chat', label: tr('대화방 열기', 'Open Chat') },
  ],
 };
}

function rdmSetStatus(msg, isError) {
 const el = $('rdmStatusMsg');
 if (!el) return;
 const clean = rdmText(msg).trim();
 el.hidden = !clean;
 el.textContent = clean;
 el.classList.toggle('is-error', Boolean(isError));
}

function rdmSetBusy(busy) {
 reviewDecisionState.busy = Boolean(busy);
 const dlg = $('reviewDecisionModal');
 if (!dlg) return;
 for (const btn of dlg.querySelectorAll('.rdm-foot button')) {
  btn.disabled = reviewDecisionState.busy;
 }
}

function closeReviewDecisionModal(restoreFocus) {
 if (!reviewDecisionState) return;
 const dlg = $('reviewDecisionModal');
 const prevFocus = reviewDecisionState.returnFocus;
 reviewDecisionState.open = false;
 reviewDecisionState.item = null;
 reviewDecisionState.returnFocus = null;
 reviewDecisionState.noteOpen = false;
 reviewDecisionState.busy = false;
 if (dlg) {
  if (typeof dlg.close === 'function' && dlg.open) {
   try { dlg.close(); } catch {}
  } else {
   dlg.open = false;
  }
  dlg.hidden = true;
 }
 if (restoreFocus !== false && prevFocus && prevFocus.isConnected && typeof prevFocus.focus === 'function') {
  requestAnimationFrame(() => { try { prevFocus.focus(); } catch {} });
 }
}

function finishReviewDecisionApproval(approvalId) {
 if (!reviewDecisionState || !reviewDecisionState.open || !reviewDecisionState.item) return;
 if (reviewDecisionState.item.kind !== 'approval') return;
 const cur = reviewDecisionState.item.approval;
 if (!cur || Number(cur.id) !== Number(approvalId)) return;
 closeReviewDecisionModal(true);
 if (typeof renderHomeOverview === 'function') renderHomeOverview(true);
}

async function rdmExecuteTaskAction(task, actionId) {
 if (!task || task.id == null || typeof api !== 'function') return;
 const tid = Number(task.id);
 if (actionId === 'request_rework' && !reviewDecisionState.noteOpen) {
  reviewDecisionState.noteOpen = true;
  const wrap = $('rdmNoteWrap');
  const inp = $('rdmNoteInput');
  if (wrap) wrap.hidden = false;
  if (inp && typeof inp.focus === 'function') inp.focus();
  return;
 }
 rdmSetBusy(true);
 rdmSetStatus('', false);
 try {
  if (actionId === 'approve_done') {
   await api('/api/tasks/' + tid, { method: 'PATCH', body: JSON.stringify({ status: 'done' }) });
   if (typeof showToast === 'function') showToast(rdmT('업무 #' + tid + ' 확인 완료 처리됨', 'Task #' + tid + ' approved & completed'), 'success');
  } else if (actionId === 'request_rework') {
   const inp = $('rdmNoteInput');
   const note = inp ? inp.value.trim() : '';
   await api('/api/tasks/' + tid, { method: 'PATCH', body: JSON.stringify({ status: 'in_progress' }) });
   if (note) {
    try {
     const me = typeof mePeer === 'function' ? mePeer() : null;
     await api('/api/tasks/' + tid + '/followup', {
      method: 'POST',
      body: JSON.stringify({ text: note, ...(me ? { from_id: me.id } : {}) }),
     });
    } catch {}
   }
   if (typeof showToast === 'function') showToast(rdmT('업무 #' + tid + ' 재작업 요청됨', 'Changes requested for task #' + tid), 'success');
  } else if (actionId === 'hold_task') {
   await api('/api/tasks/' + tid, { method: 'PATCH', body: JSON.stringify({ status: 'queued' }) });
   if (typeof showToast === 'function') showToast(rdmT('업무 #' + tid + ' 보류(대기)로 이동됨', 'Task #' + tid + ' moved to hold'), 'success');
  }
  closeReviewDecisionModal(true);
  if (typeof refresh === 'function') await refresh();
  if (typeof renderHomeOverview === 'function') renderHomeOverview(true);
 } catch (err) {
  rdmSetStatus((err && err.message) ? err.message : rdmT('처리에 실패했습니다.', 'Action failed.'), true);
 } finally {
  rdmSetBusy(false);
 }
}

async function rdmExecuteScheduleAction(sc, actionId) {
 if (!sc || sc.id == null || typeof api !== 'function') return;
 const sid = encodeURIComponent(String(sc.id));
 rdmSetBusy(true);
 rdmSetStatus('', false);
 try {
  if (actionId === 'rearm') {
   await api('/api/schedules/' + sid, { method: 'PATCH', body: JSON.stringify({ status: 'pending', re_arm: true, updated_by: 'human' }) });
   if (typeof showToast === 'function') showToast(rdmT('일정을 다시 깨우기 상태로 전환했습니다.', 'Schedule re-armed and resumed.'), 'success');
  } else if (actionId === 'done') {
   await api('/api/schedules/' + sid, { method: 'PATCH', body: JSON.stringify({ status: 'done', updated_by: 'human' }) });
   if (typeof showToast === 'function') showToast(rdmT('일정을 완료 처리했습니다.', 'Schedule marked done.'), 'success');
  } else if (actionId === 'hold') {
   await api('/api/schedules/' + sid, { method: 'PATCH', body: JSON.stringify({ status: 'hold', updated_by: 'human' }) });
   if (typeof showToast === 'function') showToast(rdmT('일정을 보류 처리했습니다.', 'Schedule placed on hold.'), 'success');
  }
  closeReviewDecisionModal(true);
  if (typeof loadSchedules === 'function') await loadSchedules({ silent: true });
  if (typeof refresh === 'function') await refresh();
  if (typeof renderHomeOverview === 'function') renderHomeOverview(true);
 } catch (err) {
  rdmSetStatus((err && err.message) ? err.message : rdmT('일정 변경에 실패했습니다.', 'Failed to update schedule.'), true);
 } finally {
  rdmSetBusy(false);
 }
}

async function rdmExecuteApprovalAction(ap, actionId, selectedOption) {
 if (!ap || ap.id == null) return;
 if (actionId === 'revise' && !reviewDecisionState.noteOpen) {
  reviewDecisionState.noteOpen = true;
  const wrap = $('rdmNoteWrap');
  const inp = $('rdmNoteInput');
  if (wrap) wrap.hidden = false;
  if (inp && typeof inp.focus === 'function') inp.focus();
  return;
 }
 const inp = $('rdmNoteInput');
 const note = inp ? inp.value.trim() : '';
 if (actionId === 'revise' && !note) {
  rdmSetStatus(rdmT('수정 지시 내용을 입력해 주세요.', 'Enter revision instructions.'), true);
  if (inp && typeof inp.focus === 'function') inp.focus();
  return;
 }
 rdmSetBusy(true);
 rdmSetStatus('', false);
 try {
  const decision = actionId === 'approve' ? 'approved' : actionId === 'reject' ? 'rejected' : 'revised';
  if (typeof submitApprovalDecision === 'function') {
   await submitApprovalDecision(ap, decision, note, null, selectedOption || null);
  } else if (typeof api === 'function') {
   const body = { decision, decided_by: 'dashboard' };
   if (note) body.note = note;
   if (selectedOption) body.selected_option = selectedOption;
   await api('/api/approvals/' + ap.id + '/decide', { method: 'POST', body: JSON.stringify(body) });
  }
  closeReviewDecisionModal(true);
  if (typeof renderHomeOverview === 'function') renderHomeOverview(true);
 } catch (err) {
  rdmSetStatus((err && err.message) ? err.message : rdmT('승인 처리에 실패했습니다.', 'Approval action failed.'), true);
 } finally {
  rdmSetBusy(false);
 }
}

function renderReviewDecisionModal() {
 const dlg = $('reviewDecisionModal');
 const item = reviewDecisionState.item;
 if (!dlg || !item) return;

 const kind = String(item.kind || 'review_task');
 const task = kind === 'review_task' ? (rdmFindTask(item.taskId) || item.task || { id: item.taskId, title: item.title }) : null;
 const sc = kind === 'schedule' ? (rdmFindSchedule(item.scheduleId) || item.schedule || { id: item.scheduleId, title: item.title }) : null;
 const ap = kind === 'approval' ? (rdmFindApproval(item.approval && item.approval.id) || item.approval || {}) : null;

 const info = extractReviewDecisionReason(item, task, sc);
 const pill = $('rdmTypePill');
 if (pill) {
  pill.className = 'ov-pill is-' + info.tone;
  pill.textContent = info.badge;
 }
 const refEl = $('rdmRefId');
 if (refEl) {
  const refId = kind === 'approval' ? ap.id : kind === 'schedule' ? sc.id : task.id;
  refEl.hidden = refId == null || refId === '';
  refEl.textContent = refId != null && refId !== '' ? '#' + refId : '';
 }
 const titleEl = $('rdmTitle');
 if (titleEl) {
  const rawTitle = kind === 'approval'
   ? (ap.title || ap.action || item.title || rdmT('승인 요청', 'Approval request'))
   : kind === 'schedule'
    ? (sc.title || item.title || rdmT('일정 확인', 'Schedule review'))
    : (task.title || item.title || rdmT('업무 확인 필요', 'Task needs review'));
  titleEl.textContent = rdmText(rawTitle).replace(/^#\d+\s+/, '');
 }
 const closeBtn = $('rdmCloseBtn');
 if (closeBtn) closeBtn.setAttribute('aria-label', rdmT('검토 · 결정 창 닫기', 'Close review and decision modal'));
 const reasonHead = $('rdmReasonHeading');
 if (reasonHead) reasonHead.textContent = info.heading;
 const reasonText = $('rdmReasonText');
 if (reasonText) reasonText.textContent = info.reason;

 // Meta row: assigned bot(s) / requester + room link
 const metaRow = $('rdmMetaRow');
 if (metaRow) {
  metaRow.replaceChildren();
  const addChip = (label, val) => {
   const chip = rdmEl('span', 'rdm-meta-chip');
   chip.append(rdmEl('span', 'rdm-meta-lbl', label), rdmEl('strong', 'rdm-meta-val', val));
   metaRow.append(chip);
  };
  let targetRoomId = '';
  if (kind === 'approval') {
   const who = rdmText(ap.requester_alias || ap.requester_id || rdmT('봇', 'Bot'));
   addChip(rdmT('요청 봇', 'Requester'), who);
   targetRoomId = rdmText(ap.room_id || ap.source_room_id).trim();
  } else if (kind === 'schedule') {
   const botName = typeof displayName === 'function' && sc.bot_id ? displayName(sc.bot_id) : rdmText(sc.bot_alias || sc.bot_id || rdmT('허브봇', 'HubBot'));
   addChip(rdmT('담당 봇', 'Bot'), botName);
   if (sc.scheduled_at && typeof ovFormatShortTime === 'function') addChip(rdmT('예정 시각', 'Scheduled'), ovFormatShortTime(sc.scheduled_at));
   targetRoomId = rdmText(sc.room_id).trim() || (sc.bot_id ? 'direct:' + sc.bot_id : '');
  } else {
   const list = Array.isArray(task.assignees) && task.assignees.length ? task.assignees : ['hubbot'];
   const names = list.map(id => (typeof boardAssigneeLabel === 'function' ? boardAssigneeLabel(id) : typeof displayName === 'function' ? displayName(id) : rdmText(id))).join(', ');
   addChip(rdmT('담당 봇', 'Assignees'), names);
   targetRoomId = rdmText(task.room_id).trim() || (task.id != null ? 'task:' + task.id : '');
  }
  if (targetRoomId) {
   const roomBtn = rdmEl('button', 'rdm-room-link', rdmT('대화방 이동', 'Open Room'));
   roomBtn.type = 'button';
   roomBtn.addEventListener('click', () => {
    closeReviewDecisionModal(false);
    if (typeof openMessengerRoom === 'function') openMessengerRoom(targetRoomId);
   });
   metaRow.append(roomBtn);
  }
 }

 // Context updates for review tasks
 const ctxSec = $('rdmContextSection');
 const ctxBody = $('rdmContextBody');
 if (ctxSec && ctxBody) {
  ctxBody.replaceChildren();
  const updates = kind === 'review_task' && Array.isArray(task.updates) ? task.updates.slice(-3).reverse() : [];
  const ctxHead = $('rdmContextHeading');
  if (ctxHead) ctxHead.textContent = rdmT('최근 진행 기록', 'Recent updates');
  if (updates.length > 1) {
   ctxSec.hidden = false;
   for (const u of updates) {
    const row = rdmEl('div', 'rdm-update-row');
    const who = u && u.by && u.by !== 'dashboard'
     ? (typeof displayName === 'function' ? displayName(u.by) : rdmText(u.by))
     : rdmT('메모', 'Note');
    row.append(rdmEl('strong', 'rdm-update-who', who), rdmEl('span', 'rdm-update-txt', rdmText(u && u.text)));
    ctxBody.append(row);
   }
  } else {
   ctxSec.hidden = true;
  }
 }

 // Delegated interactive approval form host vs direct decision buttons
 const approvalHost = $('rdmApprovalHost');
 const primaryBox = $('rdmPrimaryActions');
 const secondaryBox = $('rdmSecondaryActions');
 const noteWrap = $('rdmNoteWrap');
 const noteLabel = $('rdmNoteLabel');
 const noteInput = $('rdmNoteInput');

 if (noteWrap) noteWrap.hidden = !reviewDecisionState.noteOpen;
 if (noteInput) {
  noteInput.value = '';
  noteInput.placeholder = kind === 'approval'
   ? rdmT('수정 지시 내용을 1줄로 입력…', 'Enter 1-line revision instructions…')
   : rdmT('담당 봇에게 전달할 수정 · 재작업 요청(선택)…', 'Optional 1-line note for rework…');
 }
 if (noteLabel) {
  noteLabel.textContent = kind === 'approval'
   ? rdmT('수정 지시 내용', 'Revision instructions')
   : rdmT('수정 · 재작업 지시 메모 (선택)', 'Rework note (optional)');
 }
 rdmSetStatus('', false);

 if (primaryBox) primaryBox.replaceChildren();
 if (secondaryBox) secondaryBox.replaceChildren();
 if (approvalHost) {
  approvalHost.replaceChildren();
  approvalHost.hidden = true;
 }

 const needsDelegatedForm = kind === 'approval' &&
  typeof approvalCardNeedsDelegatedForm === 'function' &&
  typeof renderApprovalCard === 'function' &&
  approvalCardNeedsDelegatedForm(ap);

 if (needsDelegatedForm && approvalHost) {
  approvalHost.hidden = false;
  if (typeof setApprovalRenderSurface === 'function') setApprovalRenderSurface('review_modal');
  const card = renderApprovalCard({ ...ap, status: ap.status || 'pending' }, 'review_modal');
  if (typeof setApprovalRenderSurface === 'function') setApprovalRenderSurface('chat');
  if (card) approvalHost.append(card);
 } else if (primaryBox) {
  if (kind === 'approval') {
   const options = (Array.isArray(ap.options) ? ap.options : []).map(o => rdmText(o).trim()).filter(Boolean);
   if (options.length >= 2) {
    for (const opt of options) {
     const optBtn = rdmEl('button', 'rdm-btn rdm-btn-primary', opt);
     optBtn.type = 'button';
     optBtn.dataset.rdmAction = 'approve_option';
     optBtn.addEventListener('click', () => { void rdmExecuteApprovalAction(ap, 'approve', opt); });
     primaryBox.append(optBtn);
    }
   }
   const actions = resolveReviewDecisionActions('approval', ap);
   for (const act of actions.primary) {
    if (act.id === 'approve' && options.length >= 2) continue;
    const btn = rdmEl('button', 'rdm-btn rdm-btn-' + act.variant, act.label);
    btn.type = 'button';
    btn.dataset.rdmAction = act.id;
    btn.addEventListener('click', () => { void rdmExecuteApprovalAction(ap, act.id, null); });
    primaryBox.append(btn);
   }
  } else if (kind === 'schedule') {
   const actions = resolveReviewDecisionActions('schedule', sc);
   for (const act of actions.primary) {
    const btn = rdmEl('button', 'rdm-btn rdm-btn-' + act.variant, act.label);
    btn.type = 'button';
    btn.dataset.rdmAction = act.id;
    btn.addEventListener('click', () => { void rdmExecuteScheduleAction(sc, act.id); });
    primaryBox.append(btn);
   }
  } else {
   const actions = resolveReviewDecisionActions('review_task', task);
   for (const act of actions.primary) {
    const btn = rdmEl('button', 'rdm-btn rdm-btn-' + act.variant, act.label);
    btn.type = 'button';
    btn.dataset.rdmAction = act.id;
    btn.addEventListener('click', () => { void rdmExecuteTaskAction(task, act.id); });
    primaryBox.append(btn);
   }
  }
 }

 if (secondaryBox) {
  if (kind === 'review_task' && task && task.id != null) {
   const editBtn = rdmEl('button', 'rdm-btn-subtle', rdmT('업무 편집', 'Edit Task'));
   editBtn.type = 'button';
   editBtn.id = 'rdmEditTaskBtn';
   editBtn.dataset.rdmSecondary = 'edit_task';
   editBtn.addEventListener('click', () => {
    const tid = Number(task.id);
    const ret = reviewDecisionState.returnFocus;
    closeReviewDecisionModal(false);
    if (typeof openTaskInspector === 'function') openTaskInspector(tid, ret);
   });
   secondaryBox.append(editBtn);
  } else if (kind === 'schedule' && sc && sc.id != null) {
   const editSchedBtn = rdmEl('button', 'rdm-btn-subtle', rdmT('일정 상세 편집', 'Edit Schedule'));
   editSchedBtn.type = 'button';
   editSchedBtn.id = 'rdmEditScheduleBtn';
   editSchedBtn.dataset.rdmSecondary = 'edit_schedule';
   editSchedBtn.addEventListener('click', () => {
    const target = sc;
    const ret = reviewDecisionState.returnFocus;
    closeReviewDecisionModal(false);
    if (typeof openScheduleInspector === 'function') openScheduleInspector(target, ret);
   });
   secondaryBox.append(editSchedBtn);
   if (sc.task_id != null) {
    const editTaskBtn = rdmEl('button', 'rdm-btn-subtle', rdmT('업무 편집', 'Edit Task'));
    editTaskBtn.type = 'button';
    editTaskBtn.dataset.rdmSecondary = 'edit_task';
    editTaskBtn.addEventListener('click', () => {
     const tid = Number(sc.task_id);
     const ret = reviewDecisionState.returnFocus;
     closeReviewDecisionModal(false);
     if (typeof openTaskInspector === 'function') openTaskInspector(tid, ret);
    });
    secondaryBox.append(editTaskBtn);
   }
  }
 }
}

function openReviewDecisionModal(item, triggerEl) {
 if (!reviewDecisionState) reviewDecisionState = { open: false, item: null, returnFocus: null, noteOpen: false, busy: false };
 const dlg = $('reviewDecisionModal');
 if (!dlg || !item) return;
 reviewDecisionState.item = item;
 reviewDecisionState.returnFocus = triggerEl || document.activeElement || null;
 reviewDecisionState.noteOpen = false;
 reviewDecisionState.busy = false;
 reviewDecisionState.open = true;
 renderReviewDecisionModal();
 dlg.hidden = false;
 if (typeof dlg.showModal === 'function') {
  if (!dlg.open) {
   try { dlg.showModal(); } catch { dlg.open = true; }
  }
 } else {
  dlg.open = true;
 }
 requestAnimationFrame(() => {
  const firstPrimary = dlg.querySelector('#rdmPrimaryActions button, #rdmApprovalHost input, #rdmCloseBtn');
  if (firstPrimary && typeof firstPrimary.focus === 'function') firstPrimary.focus();
 });
}

function syncReviewDecisionModalLang() {
 if (reviewDecisionState && reviewDecisionState.open) renderReviewDecisionModal();
}

function initReviewDecisionModal() {
 const dlg = $('reviewDecisionModal');
 if (!dlg) return;
 const closeBtn = $('rdmCloseBtn');
 if (closeBtn) closeBtn.addEventListener('click', () => closeReviewDecisionModal(true));
 dlg.addEventListener('cancel', ev => {
  ev.preventDefault();
  closeReviewDecisionModal(true);
 });
 dlg.addEventListener('click', ev => {
  if (ev.target === dlg) closeReviewDecisionModal(true);
 });
 dlg.addEventListener('keydown', ev => {
  if (ev.key === 'Escape') {
   ev.preventDefault();
   ev.stopPropagation();
   closeReviewDecisionModal(true);
   return;
  }
  if (ev.key !== 'Tab') return;
  const focusables = [...dlg.querySelectorAll('button:not([disabled]), input:not([disabled]), textarea:not([disabled]), a[href], [tabindex]:not([tabindex="-1"])')]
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
}

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', initReviewDecisionModal);
else initReviewDecisionModal();
