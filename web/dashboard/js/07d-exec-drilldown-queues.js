// --- Executive Dashboard v4 Drilldown, Safe Action Routing & Separated Queue Drawers ---
// Provides:
//   1. `#execDrilldownDrawer` (universal click-to-drilldown preserving active window/focus)
//   2. `execHandleDecisionAction` (confirmation-gated routing; zero 1-click mutations)
//   3. `#execHumanUnreadDrawer` (`GET /api/queues/human-unread`, confirmation-gated `POST /ack`)
//   4. `#execBotDeliveryDrawer` (`GET /api/queues/bot-delivery`, confirmation-gated `POST /retry`)

var execDrawersState = {
 activeDrawer: null, // 'drilldown' | 'human_unread' | 'bot_delivery' | null
 returnFocus: null,
 drilldown: { kind: '', payload: null, taskFilter: 'all' },
 human: {
  kind: 'all', // 'all' | 'action' | 'info'
  roomId: '',
  data: null,
  loading: false,
  error: '',
  status: '',
  statusTone: '',
  selectedIds: new Set(),
  pendingConfirm: null, // { mode: 'message_ids' | 'room_id', messageIds?: number[], roomId?: string, roomName?: string, scope?: 'info_only'|'all', count: number }
  busy: false,
 },
 bot: {
  statusFilter: 'all', // 'all' | 'online' | 'offline'
  botId: '',
  data: null,
  loading: false,
  error: '',
  status: '',
  statusTone: '',
  expandedBots: new Set(),
  pendingConfirm: null, // { botId: string, botLabel: string, count: number, status: string, policyNote: string }
  busy: false,
 },
};

function execOpenCompanyUnitEditor(unitId) {
 if (typeof openHubBotCompanyModal === 'function') {
  openHubBotCompanyModal(unitId);
  return;
 }
 closeAllExecDrawers(false);
 if (typeof openMessengerRoom === 'function') {
  openMessengerRoom('direct:hubbot');
 }
 setTimeout(() => {
  if (typeof openHubBotCompany === 'function') {
   openHubBotCompany();
   if (unitId != null && typeof hubBotCompany !== 'undefined') {
    const tryFocusUnit = (attempt) => {
     const units = hubBotCompany && hubBotCompany.data && Array.isArray(hubBotCompany.data.units) ? hubBotCompany.data.units : [];
     const found = units.find(u => u && Number(u.id) === Number(unitId));
     if (found && typeof hbcEdit === 'function') {
      hbcEdit(found);
     } else if (attempt < 8) {
      setTimeout(() => tryFocusUnit(attempt + 1), 120);
     }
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
 if (typeof openMessengerRoom === 'function') {
  openMessengerRoom(clean);
 }
}

function execOpenTaskSafe(taskId, triggerEl) {
 const tid = Number(taskId);
 if (!Number.isInteger(tid) || tid <= 0) return;
 closeAllExecDrawers(false);
 if (typeof openTaskInspector === 'function') {
  openTaskInspector(tid, triggerEl || null);
 } else if (typeof focusBoardTask === 'function') {
  focusBoardTask(tid, true);
 } else if (typeof setBoardMode === 'function') {
  setBoardMode(true);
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
   timeZone: 'Asia/Seoul',
   month: 'numeric',
   day: 'numeric',
   hour: '2-digit',
   minute: '2-digit',
   hour12: false,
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
   id: aid,
   title: dec.title,
   summary: dec.detail,
   requester_id: dec.bot_id || '',
   room_id: dec.room_id || '',
   status: 'pending',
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

 // person_question, org_case, or fallback: open detail drilldown with explicit action links
 openExecDrilldown('decision_detail', { decision: dec }, trig);
}

// --- 1. Universal Drilldown Drawer (`#execDrilldownDrawer`) ---
function openExecDrilldown(kind, payload, triggerEl) {
 execDrawersState.drilldown = { kind: execStr(kind), payload: payload || {}, taskFilter: 'all' };
 const drawer = execEnsureDrawerNode('execDrilldownDrawer', 'execDrilldownTitle');
 renderExecDrilldownDrawer();
 execShowDrawer('drilldown', drawer, triggerEl);
}

function execRenderTaskRowItem(tk) {
 const li = execEl('li', 'exec-d-item');
 const main = execEl('div', 'exec-d-item-main');
 const top = execEl('div', 'exec-d-item-top');
 const statusLabels = {
  queued: execT('대기', 'Queued'),
  in_progress: execT('진행 중', 'In progress'),
  review: execT('검토 대기', 'Review'),
  done: execT('완료', 'Done'),
 };
 const tone = tk.status === 'review' ? 'is-amber' : tk.status === 'done' ? 'is-teal' : '';
 top.append(
  execEl('span', 'exec-tag ' + tone, statusLabels[tk.status] || execStr(tk.status)),
  execEl('span', 'exec-d-item-title', '#' + tk.id + ' ' + execStr(tk.title || execT('제목 없음', 'Untitled'))),
 );
 main.append(top);
 const assignees = Array.isArray(tk.assignees) && tk.assignees.length
  ? tk.assignees.map(execPeerLabelById).join(', ')
  : execT('담당 미지정', 'Unassigned');
 const metaParts = [assignees];
 if (tk.due_at) metaParts.push(execT('마감 ', 'Due ') + execShortDateKst(tk.due_at));
 main.append(execEl('div', 'exec-d-item-meta', metaParts.join(' · ')));

 const acts = execEl('div', 'exec-d-item-acts');
 const openBtn = execEl('button', 'exec-mini-btn', execT('업무 상세', 'Task Detail'));
 openBtn.type = 'button';
 openBtn.addEventListener('click', ev => execOpenTaskSafe(tk.id, ev.currentTarget));
 acts.append(openBtn);
 if (tk.room_id) {
  const roomBtn = execEl('button', 'exec-mini-btn', execT('대화방', 'Room'));
  roomBtn.type = 'button';
  roomBtn.addEventListener('click', () => execOpenRoomSafe(tk.room_id));
  acts.append(roomBtn);
 }
 li.append(main, acts);
 return li;
}

function renderExecDrilldownDrawer() {
 const drawer = $('execDrilldownDrawer');
 if (!drawer) return;
 const { kind, payload } = execDrawersState.drilldown;
 const data = execActiveOverviewData();
 const allTasks = execAllSnapshotTasks();
 const winLabel = execWindowLabel(data.window || execV4State.window);

 let heading = (payload && payload.title) || execT('상세 보기', 'Detail View');
 let subtitle = execStr(data.range_label_kst).replace(/\u2014/g, '-') + ' · ' + winLabel;

 const head = execEl('header', 'exec-drawer-head');
 const headMain = execEl('div', 'exec-drawer-head-main');
 const titleEl = execEl('h2', 'exec-drawer-title');
 titleEl.id = 'execDrilldownTitle';
 const subEl = execEl('p', 'exec-drawer-sub');
 headMain.append(titleEl, subEl);
 const closeBtn = execEl('button', 'exec-drawer-close', '×');
 closeBtn.type = 'button';
 closeBtn.id = 'execDrilldownClose';
 closeBtn.setAttribute('aria-label', execT('상세 패널 닫기', 'Close detail drawer'));
 closeBtn.addEventListener('click', () => closeAllExecDrawers(true));
 head.append(headMain, closeBtn);

 const body = execEl('div', 'exec-drawer-body');
 const foot = execEl('footer', 'exec-drawer-foot');

 if (kind === 'org_detail') {
  const org = payload.org || {};
  heading = execStr(org.name || execT('조직 상세', 'Org Detail'));
  subtitle = (org.lead_summary || '') + ' · ' + winLabel;

  const summary = execEl('section', 'exec-d-section');
  const kpiRow = execEl('div', 'exec-kpi-mini-row');
  kpiRow.append(
   (() => { const b = execEl('div', 'exec-kpi-mini-box'); b.append(execEl('span', '', execT('배정 봇', 'Assigned Bots')), execEl('strong', '', String(execNum(org.bot_count)))); return b; })(),
   (() => { const b = execEl('div', 'exec-kpi-mini-box'); b.append(execEl('span', '', execT('완료 / 계획', 'Done / Plan')), execEl('strong', '', execNum(org.window_done) + ' / ' + execNum(org.window_planned))); return b; })(),
   (() => { const b = execEl('div', 'exec-kpi-mini-box'); b.append(execEl('span', '', execT('진행 / 검토 / 지연', 'Act / Rev / Late')), execEl('strong', '', execNum(org.in_progress) + ' / ' + execNum(org.review) + ' / ' + execNum(org.overdue))); return b; })(),
  );
  summary.append(kpiRow);
  body.append(summary);

  const botIds = Array.isArray(org.bot_ids) ? org.bot_ids : [];
  const botSec = execEl('section', 'exec-d-section');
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
    main.append(execEl('span', 'exec-d-item-title', execPeerLabelById(bid)));
    const utilStr = ab && ab.measured && ab.utilization_pct != null ? (Math.round(ab.utilization_pct) + '%') : execT('미측정', 'Unmeasured');
    main.append(execEl('div', 'exec-d-item-meta', bid + ' · ' + execT('가동률 ', 'Util ') + utilStr));
    const acts = execEl('div', 'exec-d-item-acts');
    const chatBtn = execEl('button', 'exec-mini-btn', execT('대화방', 'Chat'));
    chatBtn.type = 'button';
    chatBtn.addEventListener('click', () => execOpenRoomSafe('direct:' + bid));
    const inspBtn = execEl('button', 'exec-mini-btn', execT('봇 관리', 'Inspect'));
    inspBtn.type = 'button';
    inspBtn.addEventListener('click', () => execInspectBotSafe(bid));
    acts.append(chatBtn, inspBtn);
    li.append(main, acts);
    ul.append(li);
   }
   botSec.append(ul);
  }
  body.append(botSec);

  // Filtered tasks matching this org
  const orgTasks = allTasks.filter(tk => {
   if (!tk) return false;
   if (org.id != null) {
    if (Number(tk.org_unit_id) === Number(org.id)) return true;
    const assignees = Array.isArray(tk.assignees) ? tk.assignees : [];
    return assignees.some(a => botIds.includes(a));
   }
   return tk.org_unit_id == null && (!Array.isArray(tk.assignees) || !tk.assignees.length || tk.assignees.some(a => botIds.includes(a)));
  });
  const taskSec = execEl('section', 'exec-d-section');
  taskSec.append(execEl('h3', 'exec-d-section-title', execT('연결된 업무 (' + orgTasks.length + ')', 'Linked Tasks (' + orgTasks.length + ')')));
  if (!orgTasks.length) {
   taskSec.append(execEl('p', 'exec-empty-msg', execT('현재 조회된 스냅샷에 이 조직의 업무가 없습니다.', 'No tasks found for this org in the current snapshot.')));
  } else {
   const ul = execEl('ul', 'exec-d-list');
   for (const tk of orgTasks.slice(0, 25)) ul.append(execRenderTaskRowItem(tk));
   taskSec.append(ul);
  }
  body.append(taskSec);

  const editBtn = execEl('button', 'exec-cta-btn', execT('회사 조직 · 역할 편집', 'Edit Org Unit'));
  editBtn.type = 'button';
  editBtn.addEventListener('click', () => execOpenCompanyUnitEditor(org.id));
  foot.append(execEl('span', 'exec-d-item-meta', winLabel), editBtn);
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
    const openBtn = execEl('button', 'exec-mini-btn', execT('상세 ›', 'Detail ›'));
    openBtn.type = 'button';
    openBtn.addEventListener('click', ev => openExecDrilldown('org_detail', { org }, ev.currentTarget));
    li.append(main, openBtn);
    ul.append(li);
   }
   sec.append(ul);
  }
  body.append(sec);
  const editBtn = execEl('button', 'exec-cta-btn', execT('회사 조직 설정 열기', 'Open Org Settings'));
  editBtn.type = 'button';
  editBtn.addEventListener('click', () => execOpenCompanyUnitEditor(null));
  foot.append(execEl('span', 'exec-d-item-meta', winLabel), editBtn);
 } else if (kind === 'business_detail') {
  const biz = payload.business || (data.businesses || []).find(b => b && Number(b.id) === Number(payload.unitId)) || null;
  heading = biz ? execStr(biz.name) : execT('사업 상세', 'Business Detail');
  subtitle = biz && biz.goal ? execStr(biz.goal) : execT('사업 성과 지표 · 연결 작업', 'Business measures & linked tasks');

  if (!biz) {
   const sec = execEl('section', 'exec-d-section');
   sec.append(execEl('p', 'exec-empty-msg', execT('선택한 사업 정보를 찾을 수 없습니다.', 'Business unit not found.')));
   body.append(sec);
  } else {
   const measSec = execEl('section', 'exec-d-section');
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
     top.append(
      execEl('span', 'exec-d-item-title', execStr(m.name)),
      execEl('span', 'exec-tag', execMeasureWindowLabel(m.window)),
     );
     if (m.self_read) top.append(execEl('span', 'exec-tag is-amber', execT('자체 측정', 'Self-read')));
     const curStr = execFormatNumber(m.current_value, m.unit_label);
     const tgtStr = m.target_value != null ? execFormatNumber(m.target_value, m.unit_label) : execT('목표 미설정', 'No target');
     main.append(
      top,
      execEl('p', 'exec-d-item-preview', execT('현재 ', 'Current ') + curStr + ' / ' + execT('목표 ', 'Target ') + tgtStr),
      execEl('div', 'exec-d-item-meta', [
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

   const stepIds = (biz.task_steps && Array.isArray(biz.task_steps.linked_task_ids)) ? biz.task_steps.linked_task_ids : [];
   const linkedTasks = allTasks.filter(t => t && stepIds.includes(Number(t.id)));
   const stepSec = execEl('section', 'exec-d-section');
   stepSec.append(execEl('h3', 'exec-d-section-title', execT('연결된 작업 단계 (' + stepIds.length + ')', 'Linked Work Steps (' + stepIds.length + ')')));
   if (!stepIds.length) {
    stepSec.append(execEl('p', 'exec-empty-msg', execT('이 사업에 명시적으로 연결된 작업(business_unit_id 또는 회차 베팅)이 없습니다.', 'No tasks explicitly linked to this business yet.')));
   } else if (linkedTasks.length) {
    const ul = execEl('ul', 'exec-d-list');
    for (const tk of linkedTasks) ul.append(execRenderTaskRowItem(tk));
    stepSec.append(ul);
   } else {
    stepSec.append(execEl('p', 'exec-empty-msg', execT('연결된 업무 ID: ' + stepIds.map(id => '#' + id).join(', '), 'Linked task IDs: ' + stepIds.map(id => '#' + id).join(', '))));
   }
   body.append(stepSec);
  }

  const editBtn = execEl('button', 'exec-cta-btn', execT('사업 목표 · 지표 편집', 'Edit Business Goal'));
  editBtn.type = 'button';
  editBtn.addEventListener('click', () => execOpenCompanyUnitEditor(biz ? biz.id : null));
  foot.append(execEl('span', 'exec-d-item-meta', biz && biz.measure_window ? execMeasureWindowLabel(biz.measure_window) : ''), editBtn);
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
    const openBtn = execEl('button', 'exec-mini-btn', execT('상세 ›', 'Detail ›'));
    openBtn.type = 'button';
    openBtn.addEventListener('click', ev => openExecDrilldown('business_detail', { business: biz }, ev.currentTarget));
    li.append(main, openBtn);
    ul.append(li);
   }
   sec.append(ul);
  }
  body.append(sec);
  const editBtn = execEl('button', 'exec-cta-btn', execT('회사 목표 · 지표 편집', 'Configure Businesses'));
  editBtn.type = 'button';
  editBtn.addEventListener('click', () => execOpenCompanyUnitEditor(null));
  foot.append(execEl('span', 'exec-d-item-meta', execT('재무 지표: 미연결', 'Financials: Unlinked')), editBtn);
 } else if (kind === 'matrix_cell') {
  heading = execStr(payload.org_name) + ' × ' + execStr(payload.business_name);
  const cell = payload.cell || {};
  const ids = Array.isArray(cell.task_ids) ? cell.task_ids : [];
  subtitle = execT('이중 연결된 활성 업무 ' + ids.length + '건', ids.length + ' dual-linked active tasks');

  const sec = execEl('section', 'exec-d-section');
  sec.append(execEl('h3', 'exec-d-section-title', execT('해당 셀 활성 업무 (' + ids.length + ')', 'Matching Active Tasks (' + ids.length + ')')));
  if (!ids.length) {
   sec.append(execEl('p', 'exec-empty-msg', execT('이 조직과 사업에 양쪽 모두 연결된 활성 업무가 없습니다. 업무 상세에서 조직과 사업을 연결하면 이곳에 자동 집계됩니다.', 'No active tasks are dual-linked to both this org and business yet.')));
  } else {
   const matched = allTasks.filter(t => t && ids.includes(Number(t.id)));
   const ul = execEl('ul', 'exec-d-list');
   if (matched.length) {
    for (const tk of matched) ul.append(execRenderTaskRowItem(tk));
   } else {
    for (const tid of ids) {
     const li = execEl('li', 'exec-d-item');
     li.append(execEl('span', 'exec-d-item-title', execT('업무 #' + tid, 'Task #' + tid)));
     const btn = execEl('button', 'exec-mini-btn', execT('열기', 'Open'));
     btn.type = 'button';
     btn.addEventListener('click', ev => execOpenTaskSafe(tid, ev.currentTarget));
     li.append(btn);
     ul.append(li);
    }
   }
   sec.append(ul);
  }
  body.append(sec);

  const boardBtn = execEl('button', 'exec-cta-btn', execT('업무 현황판으로 이동', 'Open Task Board'));
  boardBtn.type = 'button';
  boardBtn.addEventListener('click', () => {
   closeAllExecDrawers(false);
   if (typeof setBoardMode === 'function') setBoardMode(true);
  });
  foot.append(execEl('span', 'exec-d-item-meta', cell.has_blocked ? execT('지연 또는 막힘 포함', 'Includes blocked/overdue') : execT('정상 진행 중', 'Active')), boardBtn);
 } else if (kind === 'matrix_unlinked') {
  const mat = payload.matrix || data.matrix || {};
  const u = mat.unlinked_summary || {};
  heading = execT('조직 × 사업 미연결 활성 업무', 'Unlinked Active Tasks');
  subtitle = execT('양쪽 연결이 확인되지 않아 매트릭스에서 제외된 활성 업무', 'Excluded from matrix until both org and business links are verified');

  const sec = execEl('section', 'exec-d-section');
  const row = execEl('div', 'exec-kpi-mini-row');
  row.append(
   (() => { const b = execEl('div', 'exec-kpi-mini-box'); b.append(execEl('span', '', execT('사업 미연결', 'Missing Biz')), execEl('strong', '', String(execNum(u.missing_business_count)))); return b; })(),
   (() => { const b = execEl('div', 'exec-kpi-mini-box'); b.append(execEl('span', '', execT('조직 미연결', 'Missing Org')), execEl('strong', '', String(execNum(u.missing_org_count)))); return b; })(),
   (() => { const b = execEl('div', 'exec-kpi-mini-box'); b.append(execEl('span', '', execT('둘 다 미연결', 'Missing Both')), execEl('strong', '', String(execNum(u.missing_both_count)))); return b; })(),
  );
  sec.append(row);
  const openTasks = allTasks.filter(t => t && t.status !== 'done' && (t.org_unit_id == null || t.business_unit_id == null));
  if (openTasks.length) {
   const ul = execEl('ul', 'exec-d-list');
   for (const tk of openTasks.slice(0, 20)) ul.append(execRenderTaskRowItem(tk));
   sec.append(ul);
  }
  body.append(sec);

  const boardBtn = execEl('button', 'exec-cta-btn', execT('업무 현황판에서 정리', 'Organize on Board'));
  boardBtn.type = 'button';
  boardBtn.addEventListener('click', () => {
   closeAllExecDrawers(false);
   if (typeof setBoardMode === 'function') setBoardMode(true);
  });
  foot.append(execEl('span', 'exec-d-item-meta', execT('총 미연결 ' + execNum(u.total_unlinked_active) + '건', 'Total unlinked: ' + execNum(u.total_unlinked_active))), boardBtn);
 } else if (kind === 'kpi_tasks') {
  const f = execDrawersState.drilldown.taskFilter || 'all';
  const toolbar = execEl('div', 'exec-room-chips');
  const filters = [
   ['all', execT('전체 활성', 'All Open')],
   ['in_progress', execT('진행 중', 'In Progress')],
   ['review', execT('검토 대기', 'Review')],
   ['overdue', execT('기한 초과', 'Overdue')],
   ['done', execT('완료', 'Done')],
  ];
  for (const [id, lbl] of filters) {
   const chip = execEl('button', 'exec-room-chip', lbl);
   chip.type = 'button';
   chip.setAttribute('aria-pressed', String(f === id));
   chip.addEventListener('click', () => {
    execDrawersState.drilldown.taskFilter = id;
    renderExecDrilldownDrawer();
   });
   toolbar.append(chip);
  }
  body.append(toolbar);

  const nowMs = Date.now();
  const filtered = allTasks.filter(tk => {
   if (!tk) return false;
   if (f === 'all') return tk.status !== 'done';
   if (f === 'overdue') return tk.status !== 'done' && tk.due_at && Date.parse(tk.due_at) < nowMs;
   return tk.status === f;
  });
  const sec = execEl('section', 'exec-d-section');
  sec.append(execEl('h3', 'exec-d-section-title', execT('업무 목록 (' + filtered.length + ')', 'Tasks (' + filtered.length + ')')));
  if (!filtered.length) {
   sec.append(execEl('p', 'exec-empty-msg', execT('해당 조건의 업무가 없습니다.', 'No tasks match this filter.')));
  } else {
   const ul = execEl('ul', 'exec-d-list');
   for (const tk of filtered.slice(0, 30)) ul.append(execRenderTaskRowItem(tk));
   sec.append(ul);
  }
  body.append(sec);

  const boardBtn = execEl('button', 'exec-cta-btn', execT('업무 현황판 열기', 'Open Task Board'));
  boardBtn.type = 'button';
  boardBtn.addEventListener('click', () => {
   closeAllExecDrawers(false);
   if (typeof setBoardMode === 'function') setBoardMode(true);
  });
  foot.append(execEl('span', 'exec-d-item-meta', winLabel), boardBtn);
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
    const actBtn = execEl('button', 'exec-mini-btn', execDecisionActionLabel(dec));
    actBtn.type = 'button';
    actBtn.addEventListener('click', ev => {
     closeAllExecDrawers(false);
     execHandleDecisionAction(dec, ev.currentTarget);
    });
    li.append(main, actBtn);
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
  const roomBtn = execEl('button', 'exec-cta-btn', execT('대화방 열기', 'Open Room'));
  roomBtn.type = 'button';
  roomBtn.addEventListener('click', () => execOpenRoomSafe(roomTarget));
  acts.append(roomBtn);
  if (dec.task_id) {
   const taskBtn = execEl('button', 'exec-mini-btn', execT('업무 상세 열기', 'Open Task Detail'));
   taskBtn.type = 'button';
   taskBtn.addEventListener('click', ev => execOpenTaskSafe(dec.task_id, ev.currentTarget));
   acts.append(taskBtn);
  }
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
    main.append(
     top,
     execEl('div', 'exec-d-item-meta', execT(
      '작업 ' + execNum(b.working_hours) + 'h · 대기 ' + execNum(b.waiting_hours) + 'h · 유휴 ' + execNum(b.idle_hours) + 'h · 오프라인 ' + execNum(b.offline_hours) + 'h · 미측정 ' + execNum(b.unknown_hours) + 'h',
      'Work ' + execNum(b.working_hours) + 'h · Wait ' + execNum(b.waiting_hours) + 'h · Idle ' + execNum(b.idle_hours) + 'h · Off ' + execNum(b.offline_hours) + 'h · Unk ' + execNum(b.unknown_hours) + 'h',
     )),
    );
    const acts = execEl('div', 'exec-d-item-acts');
    const chatBtn = execEl('button', 'exec-mini-btn', execT('대화방', 'Chat'));
    chatBtn.type = 'button';
    chatBtn.addEventListener('click', () => execOpenRoomSafe('direct:' + b.peer_id));
    const inspBtn = execEl('button', 'exec-mini-btn', execT('봇 관리', 'Inspect'));
    inspBtn.type = 'button';
    inspBtn.addEventListener('click', () => execInspectBotSafe(b.peer_id));
    acts.append(chatBtn, inspBtn);
    li.append(main, acts);
    ul.append(li);
   }
   sec.append(ul);
  }
  body.append(sec);
  foot.append(execEl('span', 'exec-d-item-meta', execT('실측 상태 전이 스팬 기반 집계 · 과거 이력 없으면 미측정', 'Based on observed state-transition spans only.')));
 } else {
  // ops_detail, ops_schedules, ops_failures
  const ops = data.operations || {};
  const snap = ops.snapshot || {};
  const l24 = ops.last_24h || {};
  const sec = execEl('section', 'exec-d-section');
  sec.append(execEl('h3', 'exec-d-section-title', execT('실시간 스냅샷 vs 최근 24시간', 'Live Snapshot vs Last 24h')));
  const row = execEl('div', 'exec-kpi-mini-row');
  row.append(
   (() => { const b = execEl('div', 'exec-kpi-mini-box'); b.append(execEl('span', '', execT('사람 확인 대기', 'Human Unread')), execEl('strong', '', String(execNum(snap.human_unread_total)))); return b; })(),
   (() => { const b = execEl('div', 'exec-kpi-mini-box'); b.append(execEl('span', '', execT('봇 전달 대기', 'Bot Delivery')), execEl('strong', '', String(execNum(snap.bot_delivery_total)))); return b; })(),
   (() => { const b = execEl('div', 'exec-kpi-mini-box'); b.append(execEl('span', '', execT('24h 지연/장애', '24h Delays/Err')), execEl('strong', '', execNum(l24.delayed_or_failed_count) + ' / ' + execNum(l24.adapter_error_count))); return b; })(),
  );
  sec.append(row);

  const quickActs = execEl('div', 'exec-d-item-acts');
  const humanBtn = execEl('button', 'exec-cta-btn', execT('사람 미확인 큐 열기', 'Open Human Queue'));
  humanBtn.type = 'button';
  humanBtn.addEventListener('click', ev => openExecHumanUnreadDrawer({}, ev.currentTarget));
  const botBtn = execEl('button', 'exec-cta-btn', execT('봇 전달 대기 큐 열기', 'Open Bot Queue'));
  botBtn.type = 'button';
  botBtn.addEventListener('click', ev => openExecBotDeliveryDrawer({}, ev.currentTarget));
  const schedBtn = execEl('button', 'exec-mini-btn', execT('봇 일정표 열기', 'Open Schedule'));
  schedBtn.type = 'button';
  schedBtn.addEventListener('click', () => {
   closeAllExecDrawers(false);
   if (typeof setScheduleMode === 'function') setScheduleMode(true);
  });
  quickActs.append(humanBtn, botBtn, schedBtn);
  sec.append(quickActs);
  body.append(sec);

  // List any ops_failure decisions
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
    if (al.bot_id) {
     const bBtn = execEl('button', 'exec-mini-btn', execT('봇 큐 점검', 'Inspect Queue'));
     bBtn.type = 'button';
     bBtn.addEventListener('click', ev => openExecBotDeliveryDrawer({ botId: al.bot_id }, ev.currentTarget));
     acts.append(bBtn);
    }
    if (al.room_id) {
     const rBtn = execEl('button', 'exec-mini-btn', execT('대화방', 'Room'));
     rBtn.type = 'button';
     rBtn.addEventListener('click', () => execOpenRoomSafe(al.room_id));
     acts.append(rBtn);
    }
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
async function loadExecHumanUnread() {
 const st = execDrawersState.human;
 if (typeof api !== 'function') return;
 st.loading = true;
 st.error = '';
 renderExecHumanUnreadDrawer();
 try {
  const qs = new URLSearchParams();
  qs.set('kind', st.kind || 'all');
  qs.set('limit', '50');
  qs.set('offset', '0');
  if (st.roomId) qs.set('room_id', st.roomId);
  const res = await api('/api/queues/human-unread?' + qs.toString());
  st.data = res;
  st.error = '';
  // Drop selected IDs that are no longer present in the loaded view
  const present = new Set((res && Array.isArray(res.items) ? res.items : []).map(it => Number(it.message_id)));
  for (const id of [...st.selectedIds]) {
   if (!present.has(id)) st.selectedIds.delete(id);
  }
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('사람 미확인 큐를 불러오지 못했습니다.', 'Failed to load human unread queue.');
 } finally {
  st.loading = false;
  renderExecHumanUnreadDrawer();
 }
}

function openExecHumanUnreadDrawer(opts, triggerEl) {
 const options = opts || {};
 execDrawersState.human.kind = options.kind || 'all';
 execDrawersState.human.roomId = options.roomId || '';
 execDrawersState.human.selectedIds = new Set();
 execDrawersState.human.pendingConfirm = null;
 execDrawersState.human.status = '';
 execDrawersState.human.statusTone = '';
 execDrawersState.human.error = '';
 const drawer = execEnsureDrawerNode('execHumanUnreadDrawer', 'execHumanUnreadTitle');
 renderExecHumanUnreadDrawer();
 execShowDrawer('human_unread', drawer, triggerEl);
 void loadExecHumanUnread();
}

async function executeExecHumanAck() {
 const st = execDrawersState.human;
 const cfg = st.pendingConfirm;
 if (!cfg || st.busy || typeof api !== 'function') return;
 st.busy = true;
 st.error = '';
 st.status = '';
 renderExecHumanUnreadDrawer();
 try {
  const body = cfg.mode === 'room_id'
   ? { confirm: true, room_id: cfg.roomId, scope: cfg.scope || 'info_only' }
   : { confirm: true, message_ids: cfg.messageIds };
  const res = await api('/api/queues/human-unread/ack', {
   method: 'POST',
   body: JSON.stringify(body),
  });
  st.pendingConfirm = null;
  st.selectedIds.clear();
  st.status = execT(
   '읽음 확인 완료: ' + execNum(res && res.acked_count) + '건 처리됨 (남은 사람 미확인 ' + execNum(res && res.remaining_total) + '건). 원문은 보존됩니다.',
   'Acknowledged ' + execNum(res && res.acked_count) + ' messages (' + execNum(res && res.remaining_total) + ' remaining). Originals preserved.',
  );
  st.statusTone = '';
  await loadExecHumanUnread();
  if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4();
  if (typeof refresh === 'function') void refresh();
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('읽음 확인 처리에 실패했습니다.', 'Failed to acknowledge messages.');
 } finally {
  st.busy = false;
  renderExecHumanUnreadDrawer();
 }
}

function renderExecHumanUnreadDrawer() {
 const drawer = $('execHumanUnreadDrawer');
 if (!drawer) return;
 const st = execDrawersState.human;
 const data = st.data || {};
 const serverTotal = execNum(data.server_total != null ? data.server_total : data.total);
 const actionCount = execNum(data.action_count);
 const infoCount = execNum(data.info_count);
 const byRoom = Array.isArray(data.by_room) ? data.by_room : [];
 const items = Array.isArray(data.items) ? data.items : [];

 const head = execEl('header', 'exec-drawer-head');
 const headMain = execEl('div', 'exec-drawer-head-main');
 const title = execEl('h2', 'exec-drawer-title');
 title.id = 'execHumanUnreadTitle';
 title.append(
  document.createTextNode(execT('사람 대상 미확인 큐', 'Human Unread Queue')),
  execEl('span', 'exec-tag' + (serverTotal > 0 ? ' is-amber' : ' is-teal'), execT('서버 전체 ' + serverTotal + '건', 'Server total ' + serverTotal)),
 );
 const sub = execEl('p', 'exec-drawer-sub', execT('봇 전달 큐 및 승인과 분리 집계 · 원문 메시지는 삭제되지 않습니다.', 'Strictly separated from bot delivery & approvals · original messages are preserved.'));
 headMain.append(title, sub);
 const closeBtn = execEl('button', 'exec-drawer-close', '×');
 closeBtn.type = 'button';
 closeBtn.id = 'execHumanUnreadClose';
 closeBtn.setAttribute('aria-label', execT('사람 미확인 큐 닫기', 'Close human unread drawer'));
 closeBtn.addEventListener('click', () => closeAllExecDrawers(true));
 head.append(headMain, closeBtn);

 // Filter bar
 const toolbar = execEl('div', 'exec-drawer-toolbar');
 const kindSeg = execEl('div', 'exec-seg');
 kindSeg.setAttribute('role', 'group');
 kindSeg.setAttribute('aria-label', execT('메시지 유형 필터', 'Message kind filter'));
 const kindOpts = [
  ['all', execT('전체 (' + serverTotal + ')', 'All (' + serverTotal + ')')],
  ['action', execT('확인 필요 (' + actionCount + ')', 'Action (' + actionCount + ')')],
  ['info', execT('단순 안내 (' + infoCount + ')', 'Info (' + infoCount + ')')],
 ];
 for (const [k, lbl] of kindOpts) {
  const b = execEl('button', 'exec-seg-btn', lbl);
  b.type = 'button';
  b.dataset.humanKind = k;
  b.setAttribute('aria-pressed', String(st.kind === k));
  b.addEventListener('click', () => {
   st.kind = k;
   st.pendingConfirm = null;
   void loadExecHumanUnread();
  });
  kindSeg.append(b);
 }
 toolbar.append(kindSeg);

 // Confirmation panel (shown ONLY after user clicks an ack button; NEVER 1-click!)
 let confirmBox = null;
 if (st.pendingConfirm) {
  const cfg = st.pendingConfirm;
  confirmBox = execEl('div', 'exec-confirm-box');
  confirmBox.id = 'execHumanAckConfirmBox';
  confirmBox.setAttribute('role', 'region');
  confirmBox.setAttribute('aria-label', execT('읽음 확인 최종 승인', 'Confirm read acknowledgement'));
  const msg = cfg.mode === 'room_id'
   ? execT(
      '대화방 "' + cfg.roomName + '"의 ' + (cfg.scope === 'info_only' ? '단순 안내 ' : '전체 ') + cfg.count + '건을 읽음 확인 처리할까요?',
      'Mark ' + cfg.count + (cfg.scope === 'info_only' ? ' info-only' : '') + ' messages in "' + cfg.roomName + '" as read?',
     )
   : execT('선택한 ' + cfg.count + '건을 읽음 확인 처리할까요?', 'Mark ' + cfg.count + ' selected messages as read?');
  confirmBox.append(
   execEl('p', 'exec-confirm-title', msg),
   execEl('p', 'exec-confirm-note', execT('원문 메시지는 보존되며 봇 전달 큐와 승인 요청은 변경되지 않습니다.', 'Original messages stay intact; bot delivery queues and pending approvals are untouched.')),
  );
  const acts = execEl('div', 'exec-confirm-acts');
  const cancelBtn = execEl('button', 'exec-mini-btn', execT('취소', 'Cancel'));
  cancelBtn.type = 'button';
  cancelBtn.disabled = st.busy;
  cancelBtn.addEventListener('click', () => {
   st.pendingConfirm = null;
   renderExecHumanUnreadDrawer();
  });
  const okBtn = execEl('button', 'exec-cta-btn', st.busy ? execT('처리 중…', 'Processing…') : execT('읽음 확인 실행', 'Confirm Read Ack'));
  okBtn.type = 'button';
  okBtn.id = 'execHumanAckConfirmSubmit';
  okBtn.disabled = st.busy;
  okBtn.addEventListener('click', () => { void executeExecHumanAck(); });
  acts.append(cancelBtn, okBtn);
  confirmBox.append(acts);
 }

 // Status or error banner
 let statusNode = null;
 if (st.error) {
  statusNode = execEl('div', 'exec-drawer-status is-error', st.error);
  statusNode.id = 'execHumanQueueStatus';
  statusNode.setAttribute('role', 'alert');
 } else if (st.status) {
  statusNode = execEl('div', 'exec-drawer-status', st.status);
  statusNode.id = 'execHumanQueueStatus';
  statusNode.setAttribute('role', 'status');
 }

 const body = execEl('div', 'exec-drawer-body');

 // Room filter chips
 if (byRoom.length) {
  const roomWrap = execEl('div', 'exec-room-chips');
  const allChip = execEl('button', 'exec-room-chip', execT('전체 방', 'All rooms'));
  allChip.type = 'button';
  allChip.setAttribute('aria-pressed', String(!st.roomId));
  allChip.addEventListener('click', () => {
   st.roomId = '';
   st.pendingConfirm = null;
   void loadExecHumanUnread();
  });
  roomWrap.append(allChip);
  for (const rm of byRoom.slice(0, 10)) {
   const chip = execEl('button', 'exec-room-chip', execStr(rm.room_name) + ' (' + execNum(rm.count) + ')');
   chip.type = 'button';
   chip.dataset.roomFilter = execStr(rm.room_id);
   chip.setAttribute('aria-pressed', String(st.roomId === rm.room_id));
   chip.addEventListener('click', () => {
    st.roomId = st.roomId === rm.room_id ? '' : rm.room_id;
    st.pendingConfirm = null;
    void loadExecHumanUnread();
   });
   roomWrap.append(chip);
  }
  body.append(roomWrap);
 }

 // Room summary cards with confirmation-gated room info-only ack
 if (byRoom.length && !st.roomId) {
  const rmSec = execEl('section', 'exec-d-section');
  rmSec.append(execEl('h3', 'exec-d-section-title', execT('대화방별 미확인 현황', 'Unread by Room')));
  const ul = execEl('ul', 'exec-d-list');
  for (const rm of byRoom.slice(0, 8)) {
   const infoOnlyCount = Math.max(0, execNum(rm.count) - execNum(rm.action_count));
   const li = execEl('li', 'exec-d-item');
   const main = execEl('div', 'exec-d-item-main');
   const top = execEl('div', 'exec-d-item-top');
   top.append(
    execEl('span', 'exec-d-item-title', execStr(rm.room_name)),
    execEl('span', 'exec-tag is-amber', execNum(rm.count) + execT('건', '')),
   );
   if (execNum(rm.action_count) > 0) {
    top.append(execEl('span', 'exec-tag is-red', execT('확인 필요 ' + execNum(rm.action_count), 'Action ' + execNum(rm.action_count))));
   }
   main.append(top, execEl('div', 'exec-d-item-meta', execStr(rm.room_id) + ' · ' + execT('최근 ', 'Latest ') + execFormatTimeShort(rm.latest_at)));
   const acts = execEl('div', 'exec-d-item-acts');
   const jumpBtn = execEl('button', 'exec-mini-btn', execT('대화방 열기', 'Open Room'));
   jumpBtn.type = 'button';
   jumpBtn.addEventListener('click', () => execOpenRoomSafe(rm.room_id));
   acts.append(jumpBtn);
   if (infoOnlyCount > 0) {
    const ackRoomBtn = execEl('button', 'exec-mini-btn', execT('안내 일괄 확인 (' + infoOnlyCount + ')', 'Ack Info (' + infoOnlyCount + ')'));
    ackRoomBtn.type = 'button';
    ackRoomBtn.dataset.ackRoomId = execStr(rm.room_id);
    ackRoomBtn.addEventListener('click', () => {
     st.pendingConfirm = {
      mode: 'room_id',
      roomId: rm.room_id,
      roomName: rm.room_name,
      scope: 'info_only',
      count: infoOnlyCount,
     };
     renderExecHumanUnreadDrawer();
    });
    acts.append(ackRoomBtn);
   }
   li.append(main, acts);
   ul.append(li);
  }
  rmSec.append(ul);
  body.append(rmSec);
 }

 // Individual message items with message_id, room_id, room jump, and checkbox selection
 const msgSec = execEl('section', 'exec-d-section');
 msgSec.append(execEl('h3', 'exec-d-section-title', execT('미확인 원문 메시지 (' + items.length + ' / 전체 ' + execNum(data.total) + ')', 'Unread Messages (' + items.length + ' / ' + execNum(data.total) + ')')));
 if (st.loading && !items.length) {
  msgSec.append(execEl('p', 'exec-empty-msg', execT('사람 대상 미확인 메시지를 불러오는 중…', 'Loading human unread messages…')));
 } else if (!items.length) {
  msgSec.append(execEl('p', 'exec-empty-msg', execT('해당 조건의 사람 대상 미확인 메시지가 없습니다.', 'No human unread messages match this filter.')));
 } else {
  const ul = execEl('ul', 'exec-d-list');
  for (const it of items) {
   const mid = Number(it.message_id);
   const effectiveRoom = execStr(it.room_id).trim() || ('direct:' + execStr(it.from_id));
   const li = execEl('li', 'exec-d-item');
   const chkWrap = execEl('label', 'exec-d-check');
   const cb = document.createElement('input');
   cb.type = 'checkbox';
   cb.checked = st.selectedIds.has(mid);
   cb.dataset.msgId = String(mid);
   cb.setAttribute('aria-label', execT('메시지 #' + mid + ' 선택', 'Select message #' + mid));
   cb.addEventListener('change', () => {
    if (cb.checked) st.selectedIds.add(mid);
    else st.selectedIds.delete(mid);
    renderExecHumanUnreadDrawer();
   });
   chkWrap.append(cb);

   const main = execEl('div', 'exec-d-item-main');
   const top = execEl('div', 'exec-d-item-top');
   top.append(
    execEl('span', 'exec-tag ' + (it.requires_action ? 'is-red' : ''), it.requires_action ? execT('확인 필요', 'Action') : execT('단순 안내', 'Info')),
    execEl('span', 'exec-d-item-title', execStr(it.from_label || it.from_id)),
    execEl('span', 'exec-d-item-meta', execStr(it.room_name) + ' · #' + mid),
   );
   main.append(
    top,
    execEl('p', 'exec-d-item-preview', execStr(it.preview)),
    execEl('div', 'exec-d-item-meta', effectiveRoom + ' · ' + execFormatTimeShort(it.created_at)),
   );

   const acts = execEl('div', 'exec-d-item-acts');
   const openRoomBtn = execEl('button', 'exec-mini-btn', execT('대화방 열기', 'Open Room'));
   openRoomBtn.type = 'button';
   openRoomBtn.addEventListener('click', () => execOpenRoomSafe(effectiveRoom));
   acts.append(openRoomBtn);

   li.append(chkWrap, main, acts);
   ul.append(li);
  }
  msgSec.append(ul);
 }
 body.append(msgSec);

 // Footer with confirmation-gated selective ack trigger
 const foot = execEl('footer', 'exec-drawer-foot');
 const selCount = st.selectedIds.size;
 const leftFoot = execEl('span', 'exec-d-item-meta', selCount > 0 ? execT(selCount + '건 선택됨', selCount + ' selected') : execT('항목 선택 후 읽음 확인 가능', 'Select items or use room ack'));
 const footActs = execEl('div', 'exec-d-item-acts');
 const ackSelBtn = execEl('button', 'exec-cta-btn', execT('선택 항목 읽음 확인 (' + selCount + ')', 'Ack Selected (' + selCount + ')'));
 ackSelBtn.type = 'button';
 ackSelBtn.id = 'execHumanAckSelectedBtn';
 ackSelBtn.disabled = selCount === 0 || st.busy;
 ackSelBtn.addEventListener('click', () => {
  st.pendingConfirm = {
   mode: 'message_ids',
   messageIds: [...st.selectedIds],
   count: st.selectedIds.size,
  };
  renderExecHumanUnreadDrawer();
 });
 footActs.append(ackSelBtn);
 foot.append(leftFoot, footActs);

 const nodes = [head, toolbar];
 if (confirmBox) nodes.push(confirmBox);
 if (statusNode) nodes.push(statusNode);
 nodes.push(body, foot);
 drawer.replaceChildren(...nodes);
}

// --- 3. Separated Bot Delivery Drawer (`#execBotDeliveryDrawer`) ---
async function loadExecBotDelivery() {
 const st = execDrawersState.bot;
 if (typeof api !== 'function') return;
 st.loading = true;
 st.error = '';
 renderExecBotDeliveryDrawer();
 try {
  const qs = new URLSearchParams();
  qs.set('status', st.statusFilter || 'all');
  qs.set('limit', '50');
  qs.set('offset', '0');
  if (st.botId) qs.set('bot_id', st.botId);
  const res = await api('/api/queues/bot-delivery?' + qs.toString());
  st.data = res;
  st.error = '';
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('봇 전달 대기 큐를 불러오지 못했습니다.', 'Failed to load bot delivery queue.');
 } finally {
  st.loading = false;
  renderExecBotDeliveryDrawer();
 }
}

function openExecBotDeliveryDrawer(opts, triggerEl) {
 const options = opts || {};
 execDrawersState.bot.statusFilter = options.status || 'all';
 execDrawersState.bot.botId = options.botId || '';
 execDrawersState.bot.pendingConfirm = null;
 execDrawersState.bot.status = '';
 execDrawersState.bot.statusTone = '';
 execDrawersState.bot.error = '';
 const drawer = execEnsureDrawerNode('execBotDeliveryDrawer', 'execBotDeliveryTitle');
 renderExecBotDeliveryDrawer();
 execShowDrawer('bot_delivery', drawer, triggerEl);
 void loadExecBotDelivery();
}

async function executeExecBotRetry() {
 const st = execDrawersState.bot;
 const cfg = st.pendingConfirm;
 if (!cfg || st.busy || typeof api !== 'function') return;
 st.busy = true;
 st.error = '';
 st.status = '';
 renderExecBotDeliveryDrawer();
 try {
  const res = await api('/api/queues/bot-delivery/' + encodeURIComponent(cfg.botId) + '/retry', {
   method: 'POST',
   body: JSON.stringify({ confirm: true }),
  });
  st.pendingConfirm = null;
  const actLabel = res && res.action === 'nudged'
   ? execT('SSE 재전송 알림 전송됨', 'SSE nudge dispatched')
   : res && res.action === 'wake_dispatched'
    ? execT('Wake 신호 전송됨', 'Wake hook dispatched')
    : execT('오프라인 보류', 'Offline deferred');
  st.status = '[' + actLabel + '] ' + execStr((res && res.detail) || '');
  st.statusTone = res && res.action === 'offline_deferred' ? 'is-warn' : '';
  await loadExecBotDelivery();
  if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4();
 } catch (err) {
  st.error = (err && err.message) ? String(err.message) : execT('봇 전달 재시도에 실패했습니다.', 'Bot delivery retry failed.');
 } finally {
  st.busy = false;
  renderExecBotDeliveryDrawer();
 }
}

function renderExecBotDeliveryDrawer() {
 const drawer = $('execBotDeliveryDrawer');
 if (!drawer) return;
 const st = execDrawersState.bot;
 const data = st.data || {};
 const total = execNum(data.total);
 const stuck = execNum(data.online_bot_stuck_total);
 const offlineQ = execNum(data.offline_bot_queued_total);
 const orphanTotal = execNum(data.orphan_total);
 const byBot = Array.isArray(data.by_bot) ? data.by_bot : [];
 const items = Array.isArray(data.items) ? data.items : [];
 const orphans = Array.isArray(data.orphans) ? data.orphans : [];

 const head = execEl('header', 'exec-drawer-head');
 const headMain = execEl('div', 'exec-drawer-head-main');
 const title = execEl('h2', 'exec-drawer-title');
 title.id = 'execBotDeliveryTitle';
 title.append(
  document.createTextNode(execT('봇 전달 대기 큐', 'Bot Delivery Queue')),
  execEl('span', 'exec-tag' + (stuck > 0 ? ' is-red' : total > 0 ? ' is-amber' : ' is-teal'), total + execT('건', '')),
 );
 const sub = execEl('p', 'exec-drawer-sub', execT(
  '온라인 정체 ' + stuck + '건 · 오프라인 대기 ' + offlineQ + '건 (사람 미확인·고아 항목 제외)',
  'Online stuck ' + stuck + ' · Offline queued ' + offlineQ + ' (excludes humans & orphans)',
 ));
 headMain.append(title, sub);
 const closeBtn = execEl('button', 'exec-drawer-close', '×');
 closeBtn.type = 'button';
 closeBtn.id = 'execBotDeliveryClose';
 closeBtn.setAttribute('aria-label', execT('봇 전달 대기 큐 닫기', 'Close bot delivery drawer'));
 closeBtn.addEventListener('click', () => closeAllExecDrawers(true));
 head.append(headMain, closeBtn);

 const toolbar = execEl('div', 'exec-drawer-toolbar');
 const statusSeg = execEl('div', 'exec-seg');
 statusSeg.setAttribute('role', 'group');
 statusSeg.setAttribute('aria-label', execT('봇 상태 필터', 'Bot status filter'));
 const opts = [
  ['all', execT('전체 (' + total + ')', 'All (' + total + ')')],
  ['online', execT('온라인 정체 (' + stuck + ')', 'Online Stuck (' + stuck + ')')],
  ['offline', execT('오프라인 대기 (' + offlineQ + ')', 'Offline (' + offlineQ + ')')],
 ];
 for (const [k, lbl] of opts) {
  const b = execEl('button', 'exec-seg-btn', lbl);
  b.type = 'button';
  b.dataset.botStatus = k;
  b.setAttribute('aria-pressed', String(st.statusFilter === k));
  b.addEventListener('click', () => {
   st.statusFilter = k;
   st.pendingConfirm = null;
   void loadExecBotDelivery();
  });
  statusSeg.append(b);
 }
 toolbar.append(statusSeg);

 if (st.botId) {
  const clearBtn = execEl('button', 'exec-mini-btn', execT('봇 필터 해제: ' + execPeerLabelById(st.botId) + ' ×', 'Clear bot: ' + st.botId + ' ×'));
  clearBtn.type = 'button';
  clearBtn.addEventListener('click', () => {
   st.botId = '';
   void loadExecBotDelivery();
  });
  toolbar.append(clearBtn);
 }

 // Confirmation panel for bot delivery retry
 let confirmBox = null;
 if (st.pendingConfirm) {
  const cfg = st.pendingConfirm;
  confirmBox = execEl('div', 'exec-confirm-box');
  confirmBox.id = 'execBotRetryConfirmBox';
  confirmBox.setAttribute('role', 'region');
  confirmBox.setAttribute('aria-label', execT('봇 전달 재시도 확인', 'Confirm bot delivery retry'));
  confirmBox.append(
   execEl('p', 'exec-confirm-title', execT('"' + cfg.botLabel + '" 봇 전달 재시도를 실행할까요? (대기 ' + cfg.count + '건)', 'Retry delivery for "' + cfg.botLabel + '" (' + cfg.count + ' pending)?')),
   execEl('p', 'exec-confirm-note', execStr(cfg.policyNote).replace(/\u2014/g, '-') + ' · ' + execT('미전달 메시지를 삭제하거나 강제 완료(delivered=1) 처리하지 않습니다.', 'Never deletes messages or force-marks delivered=1.')),
  );
  const acts = execEl('div', 'exec-confirm-acts');
  const cancelBtn = execEl('button', 'exec-mini-btn', execT('취소', 'Cancel'));
  cancelBtn.type = 'button';
  cancelBtn.disabled = st.busy;
  cancelBtn.addEventListener('click', () => {
   st.pendingConfirm = null;
   renderExecBotDeliveryDrawer();
  });
  const okBtn = execEl('button', 'exec-cta-btn', st.busy ? execT('실행 중…', 'Retrying…') : execT('재전송 확인', 'Confirm Retry'));
  okBtn.type = 'button';
  okBtn.id = 'execBotRetryConfirmSubmit';
  okBtn.disabled = st.busy;
  okBtn.addEventListener('click', () => { void executeExecBotRetry(); });
  acts.append(cancelBtn, okBtn);
  confirmBox.append(acts);
 }

 let statusNode = null;
 if (st.error) {
  statusNode = execEl('div', 'exec-drawer-status is-error', st.error);
  statusNode.id = 'execBotQueueStatus';
  statusNode.setAttribute('role', 'alert');
 } else if (st.status) {
  statusNode = execEl('div', 'exec-drawer-status' + (st.statusTone ? ' ' + st.statusTone : ''), st.status);
  statusNode.id = 'execBotQueueStatus';
  statusNode.setAttribute('role', 'status');
 }

 const body = execEl('div', 'exec-drawer-body');
 const botSec = execEl('section', 'exec-d-section');
 botSec.append(execEl('h3', 'exec-d-section-title', execT('봇별 미전달 대기 (' + byBot.length + '봇)', 'Pending by Bot (' + byBot.length + ')')));

 if (st.loading && !byBot.length) {
  botSec.append(execEl('p', 'exec-empty-msg', execT('봇 전달 대기 큐를 불러오는 중…', 'Loading bot delivery queue…')));
 } else if (!byBot.length) {
  botSec.append(execEl('p', 'exec-empty-msg', execT('대기 중인 봇 미전달 메시지가 없습니다.', 'No pending bot delivery messages.')));
 } else {
  const ul = execEl('ul', 'exec-d-list');
  for (const bot of byBot) {
   const isOnline = bot.status === 'online';
   const li = execEl('li', 'exec-d-item');
   const main = execEl('div', 'exec-d-item-main');
   const top = execEl('div', 'exec-d-item-top');
   top.append(
    execEl('span', 'exec-d-item-title', execStr(bot.bot_label || bot.bot_id)),
    execEl('span', 'exec-tag ' + (isOnline ? 'is-teal' : ''), isOnline ? execT('온라인', 'Online') : execT('오프라인', 'Offline')),
    execEl('span', 'exec-tag ' + (isOnline ? 'is-red' : 'is-amber'), execNum(bot.count) + execT('건 대기', ' pending')),
   );
   if (bot.backend_status === 'degraded') {
    top.append(execEl('span', 'exec-tag is-red', execT('어댑터 저하', 'Degraded')));
   }
   main.append(top);
   const metaParts = [execT('최초 대기: ', 'Oldest: ') + execFormatTimeShort(bot.oldest_at)];
   if (!isOnline && bot.offline_since) metaParts.push(execT('오프라인 시작: ', 'Offline since: ') + execFormatTimeShort(bot.offline_since));
   main.append(execEl('div', 'exec-d-item-meta', metaParts.join(' · ')));
   if (bot.backend_error) {
    main.append(execEl('p', 'exec-d-item-preview', execT('오류: ', 'Error: ') + execStr(bot.backend_error)));
   }
   main.append(execEl('div', 'exec-d-item-meta', execStr(bot.retry_policy_note).replace(/\u2014/g, '-')));

   // Expandable original messages for this bot
   const botMsgs = items.filter(m => m && m.to_id === bot.bot_id);
   if (st.expandedBots.has(bot.bot_id) && botMsgs.length) {
    const subUl = execEl('ul', 'exec-d-list');
    for (const msg of botMsgs.slice(0, 10)) {
     const mLi = execEl('li', 'exec-d-item');
     const mMain = execEl('div', 'exec-d-item-main');
     mMain.append(
      execEl('div', 'exec-d-item-meta', '#' + msg.message_id + ' · ' + execStr(msg.from_label) + ' -> ' + execStr(msg.room_name) + ' · ' + execFormatTimeShort(msg.created_at)),
      execEl('p', 'exec-d-item-preview', execStr(msg.preview)),
     );
     const rBtn = execEl('button', 'exec-mini-btn', execT('대화방', 'Room'));
     rBtn.type = 'button';
     rBtn.addEventListener('click', () => execOpenRoomSafe(msg.room_id || ('direct:' + bot.bot_id)));
     mLi.append(mMain, rBtn);
     subUl.append(mLi);
    }
    main.append(subUl);
   }

   const acts = execEl('div', 'exec-d-item-acts');
   const retryBtn = execEl('button', 'exec-cta-btn', execT('재전송 시도', 'Retry Delivery'));
   retryBtn.type = 'button';
   retryBtn.dataset.retryBotId = execStr(bot.bot_id);
   retryBtn.addEventListener('click', () => {
    st.pendingConfirm = {
     botId: bot.bot_id,
     botLabel: bot.bot_label || bot.bot_id,
     count: execNum(bot.count),
     status: bot.status,
     policyNote: bot.retry_policy_note || '',
    };
    renderExecBotDeliveryDrawer();
   });
   acts.append(retryBtn);

   if (botMsgs.length) {
    const expBtn = execEl('button', 'exec-mini-btn', st.expandedBots.has(bot.bot_id) ? execT('원문 접기', 'Hide Msgs') : execT('원문 (' + botMsgs.length + ')', 'Msgs (' + botMsgs.length + ')'));
    expBtn.type = 'button';
    expBtn.addEventListener('click', () => {
     if (st.expandedBots.has(bot.bot_id)) st.expandedBots.delete(bot.bot_id);
     else st.expandedBots.add(bot.bot_id);
     renderExecBotDeliveryDrawer();
    });
    acts.append(expBtn);
   }
   const roomBtn = execEl('button', 'exec-mini-btn', execT('대화방 열기', 'Open Room'));
   roomBtn.type = 'button';
   roomBtn.addEventListener('click', () => execOpenRoomSafe('direct:' + bot.bot_id));
   acts.append(roomBtn);

   li.append(main, acts);
   ul.append(li);
  }
  botSec.append(ul);
 }
 body.append(botSec);

 // Strictly separated legacy / orphan footnote (never mixed into bot_delivery totals!)
 if (orphanTotal > 0) {
  const details = execEl('details', 'exec-orphan-details');
  details.append(execEl('summary', '', execT('레거시 · 미등록 대상 미전달 (' + orphanTotal + '건 · 봇 큐 집계 제외)', 'Legacy / Orphan undelivered (' + orphanTotal + ' · excluded from bot queue)')));
  const oUl = execEl('ul', 'exec-d-list');
  for (const orp of orphans.slice(0, 15)) {
   const oLi = execEl('li', 'exec-d-item');
   const oMain = execEl('div', 'exec-d-item-main');
   oMain.append(
    execEl('div', 'exec-d-item-meta', '#' + orp.message_id + ' · to=' + execStr(orp.to_id) + ' · ' + execFormatTimeShort(orp.created_at)),
    execEl('p', 'exec-d-item-preview', execStr(orp.preview)),
   );
   oLi.append(oMain);
   oUl.append(oLi);
  }
  details.append(oUl);
  body.append(details);
 }

 const foot = execEl('footer', 'exec-drawer-foot');
 foot.append(
  execEl('span', 'exec-d-item-meta', execT('단순 오프라인은 장애가 아니며 재연결 시 자동 전달됩니다.', 'Offline bots auto-receive queued messages on reconnect.')),
  (() => {
   const btn = execEl('button', 'exec-mini-btn', execT('새로고침', 'Refresh'));
   btn.type = 'button';
   btn.addEventListener('click', () => { void loadExecBotDelivery(); });
   return btn;
  })(),
 );

 const nodes = [head, toolbar];
 if (confirmBox) nodes.push(confirmBox);
 if (statusNode) nodes.push(statusNode);
 nodes.push(body, foot);
 drawer.replaceChildren(...nodes);
}

if (typeof window !== 'undefined') {
 window.openExecDrilldown = openExecDrilldown;
 window.openExecHumanUnreadDrawer = openExecHumanUnreadDrawer;
 window.openExecBotDeliveryDrawer = openExecBotDeliveryDrawer;
 window.closeAllExecDrawers = closeAllExecDrawers;
 window.execHandleDecisionAction = execHandleDecisionAction;
 window.execOpenCompanyUnitEditor = execOpenCompanyUnitEditor;
}
