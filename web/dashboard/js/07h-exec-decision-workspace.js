// --- Full-Width CEO Decision Workspace (Issue #500) ---
// Replaces the 1-line stub + blind `direct:<bot>` DM jump with a complete,
// read-only-on-click, confirmation-gated decision workspace inside
// `#execDetailSpace`:
//   - List route:   #detail/decisions?kind=...&status=...&q=...&sort=...&page=...
//   - Detail route: #detail/decisions/<decisionId>
// DOM-only rendering, zero fabricated options, exact source anchor or honest 'none'.

var execDecisionState = {
 mode: 'list', // 'list' | 'detail'
 lane: 'ceo', // 'ceo' | 'ops' | 'all' (defaults to 'ceo' to match KPI 1:1)
 kind: 'all',
 status: 'open',
 q: '',
 sort: 'priority',
 dedup: true,
 offset: 0,
 limit: 25,
 listData: null,
 listLoading: false,
 listError: '',
 listSeq: 0,
 selectedId: '',
 detailData: null,
 detailLoading: false,
 detailError: '',
 detailSeq: 0,
 selectedOption: '',
 answerText: '',
 clarifyNote: '',
 pendingConfirm: null, // { title, body, confirmLabel, payload }
 actionBusy: false,
 feedback: null, // { kind: 'ok'|'err', text: string }
 lastSnapshotRevision: '',
};

function execDecMakeIdemKey(prefix, decisionId) {
 const rand = Math.random().toString(36).slice(2, 10);
 return prefix + ':' + execStr(decisionId).slice(0, 48) + ':' + Date.now() + ':' + rand;
}

function execDecBuildHash() {
 if (execDecisionState.mode === 'detail' && execDecisionState.selectedId) {
  return '#detail/decisions/' + encodeURIComponent(execDecisionState.selectedId);
 }
 const qs = new URLSearchParams();
 if (execDecisionState.lane && execDecisionState.lane !== 'ceo') qs.set('lane', execDecisionState.lane);
 if (execDecisionState.kind && execDecisionState.kind !== 'all') qs.set('kind', execDecisionState.kind);
 if (execDecisionState.status && execDecisionState.status !== 'open') qs.set('status', execDecisionState.status);
 if (execStr(execDecisionState.q).trim()) qs.set('q', execStr(execDecisionState.q).trim());
 if (execDecisionState.sort && execDecisionState.sort !== 'priority') qs.set('sort', execDecisionState.sort);
 if (!execDecisionState.dedup) qs.set('dedup', '0');
 const page = Math.floor(execNum(execDecisionState.offset) / Math.max(1, execNum(execDecisionState.limit || 25))) + 1;
 if (page > 1) qs.set('page', String(page));
 const s = qs.toString();
 return '#detail/decisions' + (s ? ('?' + s) : '');
}

async function fetchExecDecisionList(opts) {
 const silent = Boolean(opts && opts.silent);
 const seq = ++execDecisionState.listSeq;
 if (!silent) {
  execDecisionState.listLoading = true;
  execDecisionState.listError = '';
  if (typeof renderExecDetailWorkspace === 'function') renderExecDetailWorkspace();
 }
 try {
  const qs = new URLSearchParams();
  qs.set('status', execDecisionState.status || 'open');
  qs.set('lane', execDecisionState.lane || 'ceo');
  qs.set('kind', execDecisionState.kind || 'all');
  if (execStr(execDecisionState.q).trim()) qs.set('q', execStr(execDecisionState.q).trim());
  qs.set('sort', execDecisionState.sort || 'priority');
  qs.set('dedup', execDecisionState.dedup ? '1' : '0');
  qs.set('limit', String(execDecisionState.limit || 25));
  qs.set('offset', String(Math.max(0, execNum(execDecisionState.offset))));
  const res = await api('/api/executive-overview/decisions?' + qs.toString());
  if (seq !== execDecisionState.listSeq) return;
  execDecisionState.listData = res;
  execDecisionState.listLoading = false;
  if (res && res.decisions_revision) execDecisionState.lastSnapshotRevision = execStr(res.decisions_revision);
  if (res && typeof res.canonical_ceo_total === 'number' && Number.isFinite(res.canonical_ceo_total) && typeof setSimplePendingCanonicalCount === 'function') {
   setSimplePendingCanonicalCount(res.canonical_ceo_total);
  }
 } catch (err) {
  if (seq !== execDecisionState.listSeq) return;
  execDecisionState.listLoading = false;
  if (!silent) {
   execDecisionState.listError = execStr(err && err.message) || execT('결정 목록을 불러오지 못했습니다.', 'Failed to load decisions.');
  }
 }
 if (typeof renderExecDetailWorkspace === 'function') renderExecDetailWorkspace();
}

async function fetchExecDecisionDetail(decisionId, opts) {
 const silent = Boolean(opts && opts.silent);
 const seq = ++execDecisionState.detailSeq;
 execDecisionState.selectedId = execStr(decisionId);
 if (!silent) {
  execDecisionState.detailLoading = true;
  execDecisionState.detailError = '';
  execDecisionState.feedback = null;
  execDecisionState.selectedOption = '';
  execDecisionState.answerText = '';
  execDecisionState.clarifyNote = '';
  execDecisionState.pendingConfirm = null;
  if (typeof renderExecDetailWorkspace === 'function') renderExecDetailWorkspace();
 }
 try {
  const res = await api('/api/executive-overview/decisions/' + encodeURIComponent(execDecisionState.selectedId));
  if (seq !== execDecisionState.detailSeq) return;
  execDecisionState.detailData = res;
  execDecisionState.detailLoading = false;
  if (!silent) {
   const optsArr = res && res.options_and_recommendation && Array.isArray(res.options_and_recommendation.options)
    ? res.options_and_recommendation.options : [];
   const rec = res && res.options_and_recommendation ? execStr(res.options_and_recommendation.recommend) : '';
   if (rec && optsArr.includes(rec)) execDecisionState.selectedOption = rec;
  }
 } catch (err) {
  if (seq !== execDecisionState.detailSeq) return;
  execDecisionState.detailLoading = false;
  if (!silent) {
   execDecisionState.detailError = execStr(err && err.message) || execT('결정 상세를 불러오지 못했습니다.', 'Failed to load decision detail.');
  }
 }
 if (silent) {
  const active = document.activeElement;
  const host = $('execDetailSpace');
  const typingInNote = Boolean(active && host && host.contains(active) && (active.tagName === 'TEXTAREA' || active.classList.contains('exec-dec-textarea')));
  if (typingInNote || execDecisionState.pendingConfirm) return;
 }
 if (typeof renderExecDetailWorkspace === 'function') renderExecDetailWorkspace();
}

function maybeRefreshExecDecisionWorkspaceOnSnapshot(snap) {
 if (snap && typeof snap.ceo_decisions_count === 'number' && Number.isFinite(snap.ceo_decisions_count) && typeof setSimplePendingCanonicalCount === 'function') {
  setSimplePendingCanonicalCount(snap.ceo_decisions_count);
 }
 const rev = execStr(snap && snap.ceo_decisions_revision).trim();
 if (!rev) return;
 const prev = execDecisionState.lastSnapshotRevision;
 if (prev === rev) return;
 execDecisionState.lastSnapshotRevision = rev;
 if (!prev) return;
 if (typeof fetchExecutiveOverviewV4 === 'function' && typeof execV4State !== 'undefined' && execV4State && execV4State.data) {
  void fetchExecutiveOverviewV4({ window: execV4State.window, force: true });
 }
 if (typeof execDetailState === 'undefined' || !execDetailState || !execDetailState.open || execDetailState.routeType !== 'decisions') {
  return;
 }
 if (execDecisionState.mode === 'list') {
  if (!execDecisionState.listLoading) void fetchExecDecisionList({ silent: true });
 } else if (execDecisionState.mode === 'detail' && execDecisionState.selectedId) {
  if (!execDecisionState.detailLoading && !execDecisionState.actionBusy && !execDecisionState.pendingConfirm) {
   void fetchExecDecisionDetail(execDecisionState.selectedId, { silent: true });
  }
 }
}

function openExecDecisionList(opts, triggerEl) {
 const o = opts || {};
 execDecisionState.mode = 'list';
 if (o.lane !== undefined) execDecisionState.lane = execStr(o.lane || 'ceo');
 if (o.kind !== undefined) execDecisionState.kind = execStr(o.kind || 'all');
 if (o.status !== undefined) execDecisionState.status = execStr(o.status || 'open');
 if (o.q !== undefined) execDecisionState.q = execStr(o.q || '');
 if (o.sort !== undefined) execDecisionState.sort = execStr(o.sort || 'priority');
 if (o.dedup !== undefined) execDecisionState.dedup = Boolean(o.dedup);
 if (o.page !== undefined) {
  const p = Math.max(1, parseInt(String(o.page), 10) || 1);
  execDecisionState.offset = (p - 1) * (execDecisionState.limit || 25);
 } else if (o.resetOffset !== false) {
  execDecisionState.offset = 0;
 }
 execDecisionState.feedback = null;
 execDecisionState.pendingConfirm = null;
 if (typeof openExecDetailWorkspace === 'function') {
  openExecDetailWorkspace('decisions', { mode: 'list', skipFetch: true }, triggerEl, { fromHistory: Boolean(o.fromHistory) });
 }
 void fetchExecDecisionList();
}

function openExecDecisionDetail(decisionId, triggerEl, opts) {
 const o = opts || {};
 const id = execStr(decisionId).trim();
 if (!id) { openExecDecisionList({}, triggerEl); return; }
 execDecisionState.mode = 'detail';
 execDecisionState.selectedId = id;
 execDecisionState.detailData = null;
 execDecisionState.feedback = null;
 execDecisionState.pendingConfirm = null;
 if (typeof openExecDetailWorkspace === 'function') {
  openExecDetailWorkspace('decisions', { mode: 'detail', id, skipFetch: true }, triggerEl, { fromHistory: Boolean(o.fromHistory) });
 }
 void fetchExecDecisionDetail(id);
}

function execDecOpenConfirm(cfg) {
 execDecisionState.pendingConfirm = cfg;
 if (typeof renderExecDetailWorkspace === 'function') renderExecDetailWorkspace();
}

async function execDecSubmitAction(decisionId, payload) {
 if (execDecisionState.actionBusy) return;
 const submitSeq = execDecisionState.detailSeq;
 const submitId = execStr(decisionId);
 execDecisionState.actionBusy = true;
 execDecisionState.feedback = null;
 if (typeof renderExecDetailWorkspace === 'function') renderExecDetailWorkspace();
 const isStillCurrent = () => execDecisionState.detailSeq === submitSeq && execDecisionState.selectedId === submitId;
 try {
  const res = await api('/api/executive-overview/decisions/' + encodeURIComponent(submitId) + '/act', {
   method: 'POST',
   body: JSON.stringify(payload),
  });
  if (res && res.ok) {
   if (typeof fetchExecutiveOverviewV4 === 'function') void fetchExecutiveOverviewV4({ window: execV4State.window, force: true });
   if (!isStillCurrent()) return;
   execDecisionState.actionBusy = false;
   if (payload.action === 're_brief') {
    const rbMsg = res.duplicate
     ? execT('이미 진행 중인 재브리핑 요청으로 이동합니다 (중복 전송 차단됨).', 'Opening existing pending re-brief request (duplicate prevented).')
     : execT('담당 봇에게 대화방 재브리핑을 요청했습니다. 응답 대기 중입니다.', 'Re-briefing requested in chat (pending bot reply).');
    execDecisionState.feedback = { kind: 'ok', text: rbMsg };
    await fetchExecDecisionDetail(submitId);
    if (res.room_id && typeof execOpenRoomAtMessageSafe === 'function') {
     execOpenRoomAtMessageSafe(res.room_id, res.request_message_id || null, null, submitId);
    }
    return;
   }
   const msg = payload.action === 'request_clarification'
    ? execT('담당 봇에게 보완 요청을 전달했습니다.', 'Clarification request sent to the bot.')
    : (payload.action === 'approve_task_review' || payload.action === 'complete_task')
     ? execT('업무 완료를 승인했습니다.', 'Task completion approved.')
     : (payload.action === 'reopen_task' || payload.action === 'return_to_in_progress')
      ? execT('업무를 진행 중으로 반려했습니다.', 'Task returned to in progress.')
      : payload.action === 'cancel'
       ? execT('카드를 취소(불필요·철회) 처리하여 공식 닫았습니다.', 'Card cancelled and closed in SSOT.')
       : payload.action === 'defer'
        ? execT('결정을 24시간 보류했습니다 (열림 유지).', 'Decision deferred for 24 hours (stays open).')
        : execT('결정이 공식 기록에 반영되어 카드가 닫혔습니다.', 'Decision recorded and closed in SSOT.');
   execDecisionState.feedback = { kind: 'ok', text: msg };
   await fetchExecDecisionDetail(submitId);
   return;
  }
  if (!isStillCurrent()) return;
  execDecisionState.actionBusy = false;
  execDecisionState.feedback = { kind: 'err', text: execStr(res && res.error) || execT('처리에 실패했습니다.', 'Action failed.') };
 } catch (err) {
  if (!isStillCurrent()) return;
  execDecisionState.actionBusy = false;
  execDecisionState.feedback = { kind: 'err', text: execStr(err && err.message) || execT('요청 처리 중 오류가 발생했습니다.', 'Request failed.') };
 }
 if (isStillCurrent() && typeof renderExecDetailWorkspace === 'function') renderExecDetailWorkspace();
}

function execDwRenderDecisionWorkspace(host) {
 if (execDecisionState.mode === 'detail' && execDecisionState.selectedId) {
  execDwRenderDecisionDetailView(host);
 } else {
  execDwRenderDecisionListView(host);
 }
}

function execDwRenderDecisionListView(host) {
 const d = execDecisionState.listData;
 const total = d ? execNum(d.total) : 0;
 const ceoTotal = d ? execNum(d.ceo_decision_total) : 0;
 const opsTotal = d ? execNum(d.ops_issue_total) : 0;
 const formalApprovals = d ? execNum(d.formal_approvals_pending) : 0;
 const dupCollapsed = d ? execNum(d.duplicates_collapsed) : 0;
 const linkedExcluded = d ? execNum(d.linked_resolved_excluded) : 0;
 const activeAllCount = execDecisionState.dedup && execDecisionState.status === 'open' ? (ceoTotal + opsTotal) : total;
 const filteredTotal = d ? execNum(d.filtered_total) : 0;
 const counts = (d && d.counts_by_kind) || {};
 const flags = (d && d.flags_summary) || {};
 const items = (d && Array.isArray(d.items)) ? d.items : [];

 const topBar = execDwMakeTopBar({
  title: execT('대표 결정 대기 큐', 'CEO Decision Queue'),
  badgeText: d ? execT('대표 결정 ' + ceoTotal + ' (승인 ' + formalApprovals + ') · 운영 ' + opsTotal, 'CEO ' + ceoTotal + ' (Appr ' + formalApprovals + ') · Ops ' + opsTotal) : '…',
  badgeCls: ceoTotal > 0 ? 'is-amber' : 'is-teal',
  rightNodes: [
   execBtn('exec-mini-btn', execT('새로고침', 'Refresh'), () => void fetchExecDecisionList()),
  ],
 });

 const shell = execEl('div', 'exec-dw-shell exec-dec-ws');

 // Lane split (CEO Decisions vs Bot-Handled Ops Issues) + Kind filter chips
 const kindBar = execEl('div', 'exec-dw-toolbar exec-dec-toolbar');
 const laneBar = execEl('div', 'exec-dec-chips');
 for (const [lKey, lLbl, lCnt] of [
  ['ceo', execT('대표님 결정 필요', 'CEO Decisions'), ceoTotal],
  ['ops', execT('담당 봇 · 운영 이슈', 'Bot / Ops Issues'), opsTotal],
  ['all', execT('전체 스냅샷', 'All Snapshot'), activeAllCount],
 ]) {
  const lb = execEl('button', 'exec-mini-btn' + (execDecisionState.lane === lKey ? ' is-active' : ''), lLbl + ' ' + lCnt);
  lb.type = 'button';
  lb.dataset.decLane = lKey;
  lb.setAttribute('aria-pressed', String(execDecisionState.lane === lKey));
  lb.addEventListener('click', () => {
   execDecisionState.lane = lKey;
   execDecisionState.offset = 0;
   if (typeof execDwSyncHistory === 'function') execDwSyncHistory('replace');
   void fetchExecDecisionList();
  });
  laneBar.append(lb);
 }
 kindBar.append(laneBar);
 const laneAllCount = execDecisionState.lane === 'ceo'
  ? ceoTotal
  : (execDecisionState.lane === 'ops' ? opsTotal : activeAllCount);
 const kinds = [
  ['all', execT('전체', 'All'), laneAllCount],
  ['approval', execT('승인 대기', 'Approvals'), execNum(counts.approval)],
  ['person_question', execT('대표 확인', 'Questions'), execNum(counts.person_question)],
  ['org_case', execT('조직 이슈', 'Org Cases'), execNum(counts.org_case)],
  ['incident', execT('운영 장애', 'Incidents'), execNum(counts.incident)],
  ['task_review', execT('완료 검토', 'Task Review'), execNum(counts.task_review)],
 ];
 const chips = execEl('div', 'exec-dec-chips');
 for (const [key, label, cnt] of kinds) {
  const b = execEl('button', 'exec-mini-btn' + (execDecisionState.kind === key ? ' is-active' : ''), label + ' ' + cnt);
  b.type = 'button';
  b.dataset.decKind = key;
  b.setAttribute('aria-pressed', String(execDecisionState.kind === key));
  b.addEventListener('click', () => {
   execDecisionState.kind = key;
   execDecisionState.offset = 0;
   if (typeof execDwSyncHistory === 'function') execDwSyncHistory('replace');
   void fetchExecDecisionList();
  });
  chips.append(b);
 }

 const controls = execEl('div', 'exec-dec-controls');
 const search = document.createElement('input');
 search.type = 'search';
 search.id = 'execDecisionSearchInput';
 search.className = 'exec-dw-search';
 search.placeholder = execT('제목·내용·요청 봇 검색…', 'Search title, context, bot…');
 search.value = execDecisionState.q;
 search.setAttribute('aria-label', execT('결정 항목 검색', 'Search decisions'));
 search.addEventListener('input', () => {
  execDecisionState.q = search.value;
  execDecisionState.offset = 0;
  clearTimeout(execDetailState.searchTimer);
  execDetailState.searchTimer = setTimeout(() => {
   if (typeof execDwSyncHistory === 'function') execDwSyncHistory('replace');
   void fetchExecDecisionList();
  }, 180);
 });

 const statusRow = execEl('div', 'exec-dec-seg');
 for (const [stKey, stLbl] of [['open', execT('대기 중', 'Open')], ['expired', execT('기한 만료', 'Expired')], ['resolved', execT('완료됨', 'Resolved')]]) {
  const sb = execEl('button', 'exec-mini-btn' + (execDecisionState.status === stKey ? ' is-active' : ''), stLbl);
  sb.type = 'button';
  sb.setAttribute('aria-pressed', String(execDecisionState.status === stKey));
  sb.addEventListener('click', () => {
   execDecisionState.status = stKey;
   execDecisionState.offset = 0;
   if (typeof execDwSyncHistory === 'function') execDwSyncHistory('replace');
   void fetchExecDecisionList();
  });
  statusRow.append(sb);
 }

 const dedupBtn = execEl('button', 'exec-mini-btn' + (execDecisionState.dedup ? ' is-active' : ''), execT('정규화(중복·완료 제외)', 'Canonical Dedup') + ((dupCollapsed + linkedExcluded) > 0 ? (' (' + (dupCollapsed + linkedExcluded) + ')') : ''));
 dedupBtn.type = 'button';
 dedupBtn.dataset.decDedupToggle = '1';
 dedupBtn.setAttribute('aria-pressed', String(execDecisionState.dedup));
 dedupBtn.addEventListener('click', () => {
  execDecisionState.dedup = !execDecisionState.dedup;
  execDecisionState.offset = 0;
  if (typeof execDwSyncHistory === 'function') execDwSyncHistory('replace');
  void fetchExecDecisionList();
 });

 controls.append(search, statusRow, dedupBtn);
 kindBar.append(chips, controls);
 shell.append(kindBar);

 if (d) {
  const summaryParts = [
   execT('표시 ' + items.length + ' / ' + filteredTotal + '건', 'Showing ' + items.length + ' of ' + filteredTotal),
  ];
  if (dupCollapsed > 0) summaryParts.push(execT('중복 접힘 ' + dupCollapsed + '건', 'Duplicates collapsed ' + dupCollapsed));
  if (linkedExcluded > 0) summaryParts.push(execT('연결 완료 제외 ' + linkedExcluded + '건', 'Linked resolved excluded ' + linkedExcluded));
  summaryParts.push(
   execT('선택지 없음 ' + execNum(flags.missing_options), 'No options ' + execNum(flags.missing_options)),
   execT('원본 근거 없음 ' + execNum(flags.missing_anchor), 'No anchor ' + execNum(flags.missing_anchor)),
   execT('기한 만료 ' + execNum(flags.expired), 'Expired ' + execNum(flags.expired)),
  );
  const summaryStrip = execEl('div', 'exec-dec-summary-strip', summaryParts.join(' · '));
  summaryStrip.dataset.decCanonicalSummary = '1';
  shell.append(summaryStrip);
 }

 const card = execEl('section', 'exec-dw-card');
 if (execDecisionState.listLoading && !d) {
  card.append(execEl('p', 'exec-dw-card-sub', execT('결정 대기 목록을 불러오는 중입니다…', 'Loading decision queue…')));
 } else if (execDecisionState.listError) {
  card.append(execEl('p', 'exec-dec-err', execDecisionState.listError));
 } else if (!items.length) {
  card.append(execDwEmptyBox(execT('조건에 맞는 결정 항목이 없습니다.', 'No matching decisions.')));
 } else {
  const wrap = execEl('div', 'exec-dw-table-wrap');
  const table = execEl('table', 'exec-dw-table exec-dec-table');
  const thead = document.createElement('thead');
  const hr = document.createElement('tr');
  for (const col of [execT('유형 · 상태', 'Type / State'), execT('안건 · 상황 요약', 'Topic & Context'), execT('요청자 · 기한', 'Requester / Due'), execT('조치', 'Action')]) {
   const th = execEl('th', '', col); th.scope = 'col'; hr.append(th);
  }
  thead.append(hr);
  const tbody = document.createElement('tbody');
  for (const item of items) {
   const tr = document.createElement('tr');
   tr.dataset.decisionId = item.id;

   const typeCell = execEl('div', 'exec-dec-badges');
   typeCell.append(execEl('span', 'exec-tag ' + execDecisionTagTone(item), execStr(item.category_label || item.source_kind)));
   if (item.is_expired) typeCell.append(execEl('span', 'exec-tag is-red', execT('기한 만료', 'Expired')));
   if (item.duplicate_of_id || (Array.isArray(item.duplicate_title_ids) && item.duplicate_title_ids.length)) {
    typeCell.append(execEl('span', 'exec-tag is-amber', execT('중복 후보', 'Duplicate')));
   }
   if (Array.isArray(item.linked_ids) && item.linked_ids.length) {
    typeCell.append(execEl('span', 'exec-tag is-teal', execT('연결 +' + item.linked_ids.length, '+' + item.linked_ids.length + ' linked')));
   }
   if (Array.isArray(item.advisory_related_ids) && item.advisory_related_ids.length) {
    typeCell.append(execEl('span', 'exec-tag', execT('참고 연관 ' + item.advisory_related_ids.length, 'Related ' + item.advisory_related_ids.length)));
   }
   if (item.linked_resolved) {
    typeCell.append(execEl('span', 'exec-tag is-teal', execT('연결 완료', 'Linked resolved')));
   } else if (item.already_resolved_hint) {
    typeCell.append(execEl('span', 'exec-tag is-teal', execT('해결 의심', 'May be resolved')));
   }

   const bodyCell = execEl('div', 'exec-dec-body');
   const titleBtn = execEl('button', 'exec-dec-title-link', execStr(item.title));
   titleBtn.type = 'button';
   titleBtn.addEventListener('click', ev => openExecDecisionDetail(item.id, ev.currentTarget));
   bodyCell.append(titleBtn);
   if (item.situation_preview) bodyCell.append(execEl('p', 'exec-dec-sit-preview', execStr(item.situation_preview)));
   if (item.question && item.question !== item.title && item.question !== item.situation_preview) {
    bodyCell.append(execEl('p', 'exec-dec-q-line', execStr(item.question)));
   }
   const metaRow = execEl('div', 'exec-dec-inline-flags');
   if (item.source_kind === 'person_question') {
    metaRow.append(execEl('span', 'exec-dec-flag' + (item.options_count > 0 ? ' is-ok' : ' is-warn'), item.options_count > 0 ? execT('선택지 ' + item.options_count + '개', item.options_count + ' options') : execT('선택지 없음(보완 필요)', 'No options')));
   }
   if (item.anchor_status === 'none') {
    metaRow.append(execEl('span', 'exec-dec-flag is-muted', execT('원본 근거 없음', 'No source anchor')));
   }
   bodyCell.append(metaRow);

   const reqParts = [execStr(item.requester_label || '-')];
   if (item.due_at) reqParts.push(execT('마감 ', 'Due ') + (execShortDateKst(item.due_at) || item.due_at));
   const actBtn = execBtn('exec-cta-btn', execT('상세 · 결정 →', 'Review →'), ev => openExecDecisionDetail(item.id, ev.currentTarget));

   tr.append(
    execDwCell(execT('유형', 'Type'), typeCell),
    execDwCell(execT('안건', 'Topic'), bodyCell, 'exec-dw-col-body'),
    execDwCell(execT('요청자/기한', 'Meta'), reqParts.join(' · ')),
    execDwCell(execT('조치', 'Action'), actBtn, 'exec-dw-col-acts'),
   );
   tbody.append(tr);
  }
  table.append(thead, tbody);
  wrap.append(table);
  card.append(wrap);

  // Pagination footer
  const pager = execEl('div', 'exec-dec-pager');
  const prevBtn = execBtn('exec-mini-btn', execT('← 이전', '← Prev'), () => {
   execDecisionState.offset = Math.max(0, execDecisionState.offset - execDecisionState.limit);
   if (typeof execDwSyncHistory === 'function') execDwSyncHistory('replace');
   void fetchExecDecisionList();
  });
  prevBtn.disabled = execDecisionState.offset <= 0;
  const pageNum = Math.floor(execDecisionState.offset / Math.max(1, execDecisionState.limit)) + 1;
  const totalPages = Math.max(1, Math.ceil(filteredTotal / Math.max(1, execDecisionState.limit)));
  const nextBtn = execBtn('exec-mini-btn', execT('다음 →', 'Next →'), () => {
   execDecisionState.offset += execDecisionState.limit;
   if (typeof execDwSyncHistory === 'function') execDwSyncHistory('replace');
   void fetchExecDecisionList();
  });
  nextBtn.disabled = !(d && d.has_more);
  pager.append(prevBtn, execEl('span', 'exec-dec-page-info', pageNum + ' / ' + totalPages), nextBtn);
  card.append(pager);
 }

 shell.append(card);
 host.replaceChildren(topBar, shell);
}

function execDwRenderDecisionDetailView(host) {
 const d = execDecisionState.detailData;
 const what = (d && d.what_and_why) || {};
 const factsBlock = (d && d.facts_and_impact) || {};
 const optBlock = (d && d.options_and_recommendation) || {};
 const anchor = (d && d.source_anchor) || {};
 const fence = (d && d.fence) || {};

 const backListBtn = execBtn('exec-mini-btn', execT('← 전체 결정 목록', '← All Decisions'), ev => openExecDecisionList({ resetOffset: false }, ev.currentTarget));
 const topBar = execDwMakeTopBar({
  title: execStr(what.title || execDecisionState.selectedId || execT('결정 상세', 'Decision Detail')),
  badgeText: execStr((d && d.category_label) || ''),
  badgeCls: fence.can_decide ? 'is-amber' : 'is-teal',
  rightNodes: [backListBtn],
 });

 const shell = execEl('div', 'exec-dw-shell exec-dec-detail-ws');
 if (execDecisionState.feedback) {
  shell.append(execEl('div', 'exec-dec-banner ' + (execDecisionState.feedback.kind === 'ok' ? 'is-ok' : 'is-err'), execDecisionState.feedback.text));
 }

 if (execDecisionState.detailLoading && !d) {
  const loadingCard = execEl('section', 'exec-dw-card');
  loadingCard.append(execEl('p', 'exec-dw-card-sub', execT('결정 문맥과 원본 근거를 불러오는 중입니다…', 'Loading full decision context…')));
  shell.append(loadingCard);
  host.replaceChildren(topBar, shell);
  return;
 }
 if (execDecisionState.detailError || !d) {
  const errCard = execEl('section', 'exec-dw-card');
  errCard.append(execEl('p', 'exec-dec-err', execDecisionState.detailError || execT('결정 항목을 찾을 수 없습니다.', 'Decision not found.')));
  const errActs = execEl('div', 'exec-dw-row-acts');
  errActs.append(
   execBtn('exec-cta-btn', execT('다시 시도', 'Retry'), () => { void fetchExecDecisionDetail(execDecisionState.selectedId); }, { 'data-dec-detail-retry': '1' }),
   execBtn('exec-mini-btn', execT('홈 현황 갱신', 'Refresh Home'), () => {
    if (typeof refreshExecutiveOverviewV4 === 'function') void refreshExecutiveOverviewV4({ force: true });
    if (typeof closeExecDetailWorkspace === 'function') closeExecDetailWorkspace({ restoreHome: true, syncHistory: 'replace', restoreFocus: true });
   }, { 'data-dec-detail-refresh-home': '1' }),
  );
  errCard.append(errActs);
  shell.append(errCard);
  host.replaceChildren(topBar, shell);
  return;
 }

 // Section 1: What & Why
 const sec1 = execEl('section', 'exec-dw-card exec-dec-sec');
 sec1.dataset.decSection = 'what_and_why';
 sec1.append(execEl('h3', 'exec-dec-sec-title', execT('1. 무엇을 왜 결정하나요', '1. What & Why')));
 const metaChips = execEl('div', 'exec-dec-badges');
 metaChips.append(execEl('span', 'exec-tag', execT('ID: ', 'ID: ') + execStr(d.id)));
 metaChips.append(execEl('span', 'exec-tag', execT('상태: ', 'State: ') + execStr(fence.state || '-')));
 if (what.requester && what.requester.label) metaChips.append(execEl('span', 'exec-tag', execT('요청자: ', 'Requester: ') + execStr(what.requester.label)));
 if (what.due_at) metaChips.append(execEl('span', 'exec-tag ' + (what.is_expired ? 'is-red' : 'is-amber'), execT('마감: ', 'Due: ') + (execShortDateKst(what.due_at) || what.due_at)));
 sec1.append(metaChips);
 if (what.question) sec1.append(execEl('p', 'exec-dec-lead-q', execStr(what.question)));
 if (what.situation) {
  const sitBox = execEl('div', 'exec-dec-prose-box');
  sitBox.append(execEl('span', 'exec-dec-sub-lbl', execT('배경 · 상황', 'Situation')), execEl('p', '', execStr(what.situation)));
  sec1.append(sitBox);
 }
 if (what.raised && what.raised !== what.situation) {
  const det = document.createElement('details');
  det.className = 'exec-dec-details';
  det.append(execEl('summary', '', execT('원래 제기된 기록 원문 보기', 'View original raised record')), execEl('p', 'exec-dec-raised-text', execStr(what.raised)));
  sec1.append(det);
 }
 if (what.linked_task) {
  const lt = what.linked_task;
  const ltBox = execEl('div', 'exec-dec-link-row');
  ltBox.append(
   execEl('span', '', execT('연결 업무 #', 'Linked Task #') + lt.id + ': ' + execStr(lt.title) + ' (' + execStr(lt.status) + ')'),
   execBtn('exec-mini-btn', execT('업무 상세 열기', 'Open Task'), ev => execOpenTaskSafe(lt.id, ev.currentTarget)),
  );
  sec1.append(ltBox);
  if (Array.isArray(lt.updates) && lt.updates.length) {
   const updBox = execEl('div', 'exec-dec-prose-box');
   updBox.dataset.decTaskUpdates = '1';
   updBox.append(execEl('span', 'exec-dec-sub-lbl', execT('최근 업무 보고 · 진행 기록 (' + lt.updates.length + '건)', 'Recent Task Reports (' + lt.updates.length + ')')));
   const updUl = execEl('ul', 'exec-dec-ctx-list');
   for (const u of lt.updates.slice(-5).reverse()) {
    const li = execEl('li', 'exec-dec-ctx-item');
    const head = execEl('div', 'exec-dec-ctx-head');
    head.append(
     execEl('strong', '', execStr(u.by_label || u.by || execT('기록', 'Note'))),
     execEl('span', '', execStr(u.at ? (execFormatTimeShort(u.at) || u.at) : '')),
    );
    li.append(head, execEl('p', 'exec-dec-ctx-text', execStr(u.text || '')));
    updUl.append(li);
   }
   updBox.append(updUl);
   sec1.append(updBox);
  }
 }
 if (what.linked_ledger) {
  const ll = what.linked_ledger;
  const llBox = execEl('div', 'exec-dec-prose-box');
  llBox.append(execEl('span', 'exec-dec-sub-lbl', execT('연결 공용 원장 #', 'Linked Ledger #') + ll.id + ' · ' + execStr(ll.topic)), execEl('p', '', execStr(ll.summary || ll.next_action)));
  sec1.append(llBox);
 }

 // Section 2: Facts, Cost/Terms & Impact
 const sec2 = execEl('section', 'exec-dw-card exec-dec-sec');
 sec2.dataset.decSection = 'facts_and_impact';
 sec2.append(execEl('h3', 'exec-dec-sec-title', execT('2. 확인된 사실 · 비용/조건/영향', '2. Verified Facts & Impact')));
 if (factsBlock.already_resolved_hint) {
  sec2.append(execEl('div', 'exec-dec-banner is-warn', execStr(factsBlock.already_resolved_hint)));
 }
 if (Array.isArray(factsBlock.duplicate_title_items) && factsBlock.duplicate_title_items.length) {
  const dupList = factsBlock.duplicate_title_items.map(x => x.id + ' (' + x.state + ')').join(', ');
  sec2.append(execEl('div', 'exec-dec-banner is-warn', execT('동일 제목/연관 항목이 별도로 존재합니다: ', 'Related / same-title items exist: ') + dupList));
 }
 const dl = execEl('dl', 'exec-dec-facts-grid');
 for (const f of (Array.isArray(factsBlock.facts) ? factsBlock.facts : [])) {
  dl.append(
   execEl('dt', '', execStr(f.label)),
   execEl('dd', f.confirmed ? '' : 'is-unconfirmed', execStr(f.value)),
  );
 }
 sec2.append(dl);

 // Section 3: Options, Recommendation & Actions
 const sec3 = execEl('section', 'exec-dw-card exec-dec-sec');
 sec3.dataset.decSection = 'options_and_actions';
 sec3.append(execEl('h3', 'exec-dec-sec-title', execT('3. 선택지 · 추천 및 결정 실행', '3. Options, Recommendation & Action')));

 if (optBlock.recommend) {
  const recBox = execEl('div', 'exec-dec-rec-box');
  recBox.append(execEl('strong', '', execT('추천안: ', 'Recommended: ') + execStr(optBlock.recommend)));
  if (optBlock.reason) recBox.append(execEl('p', '', execStr(optBlock.reason)));
  sec3.append(recBox);
 }

 if (fence.read_only_reason) {
  sec3.append(execEl('div', 'exec-dec-banner is-muted', execStr(fence.read_only_reason)));
 }

 const realOptions = Array.isArray(optBlock.options) ? optBlock.options : [];
 const missingFields = Array.isArray(optBlock.missing_fields) ? optBlock.missing_fields : [];

 if (d.source_kind === 'approval' || fence.official_approval_endpoint) {
  const apObj = what.linked_approval;
  const apNote = execEl('p', 'exec-dw-card-sub', execT('이 항목은 공식 승인 카드 흐름(/api/approvals/:id/decide)으로 처리됩니다.', 'Handled via the official approval card flow (/api/approvals/:id/decide).'));
  sec3.append(apNote);
  if (apObj && fence.can_decide) {
   sec3.append(execBtn('exec-cta-btn', execT('공식 승인 카드 열기', 'Open Official Approval'), ev => {
    if (typeof openReviewDecisionModal === 'function') {
     openReviewDecisionModal({ kind: 'approval', approval: apObj, title: apObj.title || what.title, detail: what.situation }, ev.currentTarget);
    }
   }));
  }
 } else if (d.source_kind === 'person_question') {
  if (realOptions.length > 0 && fence.can_decide) {
   const optList = execEl('div', 'exec-dec-options');
   optList.setAttribute('role', 'radiogroup');
   optList.setAttribute('aria-label', execT('결정 선택지', 'Decision options'));
   for (const opt of realOptions) {
    const ob = execEl('button', 'exec-dec-opt-btn' + (execDecisionState.selectedOption === opt ? ' is-selected' : ''), opt);
    ob.type = 'button';
    ob.setAttribute('role', 'radio');
    ob.setAttribute('aria-checked', String(execDecisionState.selectedOption === opt));
    ob.addEventListener('click', () => {
     execDecisionState.selectedOption = opt;
     renderExecDetailWorkspace();
    });
    optList.append(ob);
   }
   sec3.append(optList);
  } else if (realOptions.length === 0) {
   sec3.append(execEl('div', 'exec-dec-banner is-warn', execT(
    '원본 기록에 정리된 선택지가 없습니다' + (missingFields.length ? (' (부족 항목: ' + missingFields.join(', ') + ')') : '') + '. 가짜 선택지를 만들지 않으며, 담당 봇에게 선택지·근거 보완을 요청하거나 직접 답변하실 수 있습니다.',
    'No structured options exist in the record. Request clarification from the bot or enter a direct answer.',
   )));
  }

  if (fence.can_decide) {
   const ta = document.createElement('textarea');
   ta.className = 'exec-dec-textarea';
   ta.rows = 2;
   ta.placeholder = realOptions.length > 0
    ? execT('선택 외 추가 조건이나 메모가 있으면 입력하세요 (선택)', 'Optional condition or note')
    : execT('직접 결정 문구를 입력하세요 (또는 아래 보완 요청 버튼 사용)', 'Enter direct decision text or request clarification below');
   ta.value = execDecisionState.answerText;
   ta.addEventListener('input', () => { execDecisionState.answerText = ta.value; });
   sec3.append(ta);

   const actRow = execEl('div', 'exec-dw-row-acts');
   const submitBtn = execBtn('exec-cta-btn', execT('결정 확정하기', 'Confirm Decision'), () => {
    const sel = execStr(execDecisionState.selectedOption).trim();
    const txt = execStr(execDecisionState.answerText).trim();
    if (!sel && !txt) {
     execDecisionState.feedback = { kind: 'err', text: execT('선택지를 고르거나 결정 내용을 입력해 주세요.', 'Select an option or enter a decision.') };
     renderExecDetailWorkspace();
     return;
    }
    const preview = [sel, txt].filter(Boolean).join(' — ');
    execDecOpenConfirm({
     title: execT('결정 반영 확인', 'Confirm Decision'),
     body: execT('다음 결정을 공식 기록에 반영하고 담당 봇에 전달할까요? 안건: ' + what.title + ' / 결정: ' + preview, 'Record this decision and notify the bot? Topic: ' + what.title + ' / Decision: ' + preview),
     confirmLabel: execT('확정 반영', 'Record Decision'),
     decisionId: d.id,
     payload: {
      action: 'answer',
      confirm: true,
      selected_option: sel,
      answer_text: txt,
      expected_state: fence.state,
      expected_revision: fence.revision_token,
      idempotency_key: execDecMakeIdemKey('answer', d.id),
     },
    });
   });
   submitBtn.disabled = execDecisionState.actionBusy;
   actRow.append(submitBtn);

   if (fence.can_defer) {
    actRow.append(execBtn('exec-mini-btn', execT('24시간 보류', 'Defer 24h'), () => {
     execDecOpenConfirm({
      title: execT('결정 보류 확인', 'Defer Decision'),
      body: execT('이 질문을 닫지 않고 24시간 뒤 재검토하도록 보류할까요?', 'Keep open and defer review by 24 hours?'),
      confirmLabel: execT('보류하기', 'Defer'),
      decisionId: d.id,
      payload: {
       action: 'defer',
       confirm: true,
       defer_hours: 24,
       expected_state: fence.state,
       expected_revision: fence.revision_token,
       idempotency_key: execDecMakeIdemKey('defer', d.id),
      },
     });
    }));
   }
   const cancelBtn = execBtn('exec-mini-btn is-danger-outline', execT('취소 · 불필요(닫기)', 'Cancel / Dismiss'), () => {
    const reasonTxt = execStr(execDecisionState.answerText).trim();
    execDecOpenConfirm({
     title: execT('카드 취소 · 닫기 확인', 'Cancel & Close Card'),
     body: execT('이 안건을 승인이 아닌 취소(불필요·철회) 상태로 공식 닫고 담당 봇에 중단 통지할까요?' + (reasonTxt ? (' 사유: ' + reasonTxt) : ''), 'Cancel and close this item (NOT approved) and notify the bot?'),
     confirmLabel: execT('취소로 닫기', 'Confirm Cancel'),
     decisionId: d.id,
     payload: {
      action: 'cancel',
      confirm: true,
      reason: reasonTxt,
      expected_state: fence.state,
      expected_revision: fence.revision_token,
      idempotency_key: execDecMakeIdemKey('cancel', d.id),
     },
    });
   });
   cancelBtn.dataset.decCancelBtn = '1';
   cancelBtn.disabled = execDecisionState.actionBusy;
   actRow.append(cancelBtn);
   sec3.append(actRow);
  }
 } else if (d.source_kind === 'task_review' && fence.can_decide) {
  const ta = document.createElement('textarea');
  ta.className = 'exec-dec-textarea';
  ta.rows = 2;
  ta.placeholder = execT('완료 승인 메모 또는 반려 시 수정 요청 사유를 입력하세요 (선택)', 'Optional approval note or rework reason');
  ta.value = execDecisionState.answerText;
  ta.addEventListener('input', () => { execDecisionState.answerText = ta.value; });
  sec3.append(ta);

  const rowActs = execEl('div', 'exec-dw-row-acts');
  const approveBtn = execBtn('exec-cta-btn', execT('완료 승인', 'Approve Completion'), () => {
   const noteTxt = execStr(execDecisionState.answerText).trim();
   execDecOpenConfirm({
    title: execT('업무 완료 승인 확인', 'Confirm Task Completion'),
    body: execT('"' + what.title + '" 업무를 완료(done) 상태로 최종 승인할까요?' + (noteTxt ? (' 메모: ' + noteTxt) : ''), 'Approve and mark "' + what.title + '" as done?' + (noteTxt ? (' Note: ' + noteTxt) : '')),
    confirmLabel: execT('완료 승인 확정', 'Confirm Approval'),
    decisionId: d.id,
    payload: {
     action: 'approve_task_review',
     confirm: true,
     note: noteTxt,
     expected_state: fence.state,
     expected_revision: fence.revision_token,
     idempotency_key: execDecMakeIdemKey('approve-task', d.id),
    },
   });
  });
  approveBtn.dataset.decApproveTaskBtn = '1';
  approveBtn.disabled = execDecisionState.actionBusy;

  const reopenBtn = execBtn('exec-mini-btn', execT('진행 중으로 반려', 'Return to In Progress'), () => {
   const noteTxt = execStr(execDecisionState.answerText).trim();
   execDecOpenConfirm({
    title: execT('진행 중으로 반려 확인', 'Confirm Return to In Progress'),
    body: execT('"' + what.title + '" 업무를 진행 중(in_progress) 상태로 되돌리고 담당 봇에게 보완을 요청할까요?' + (noteTxt ? (' 사유: ' + noteTxt) : ''), 'Return "' + what.title + '" to in_progress and notify the assignee?' + (noteTxt ? (' Reason: ' + noteTxt) : '')),
    confirmLabel: execT('진행 중으로 반려', 'Return to In Progress'),
    decisionId: d.id,
    payload: {
     action: 'reopen_task',
     confirm: true,
     note: noteTxt,
     expected_state: fence.state,
     expected_revision: fence.revision_token,
     idempotency_key: execDecMakeIdemKey('reopen-task', d.id),
    },
   });
  });
  reopenBtn.dataset.decReopenTaskBtn = '1';
  reopenBtn.disabled = execDecisionState.actionBusy;

  rowActs.append(approveBtn, reopenBtn);
  sec3.append(rowActs);
 } else if ((d.source_kind === 'org_case' || d.source_kind === 'incident') && fence.can_decide) {
  const actName = d.source_kind === 'org_case' ? 'resolve_case' : 'resolve_incident';
  const lbl = d.source_kind === 'org_case' ? execT('조직 이슈 정리 완료', 'Mark Case Resolved') : execT('장애 해소 확인', 'Mark Incident Resolved');
  const rowActs = execEl('div', 'exec-dw-row-acts');
  rowActs.append(execBtn('exec-cta-btn', lbl, () => {
   execDecOpenConfirm({
    title: lbl,
    body: execT('"' + what.title + '" 항목을 해소 상태로 공식 닫을까요?', 'Mark "' + what.title + '" as resolved?'),
    confirmLabel: lbl,
    decisionId: d.id,
    payload: {
     action: actName,
     confirm: true,
     expected_state: fence.state,
     expected_revision: fence.revision_token,
     idempotency_key: execDecMakeIdemKey(actName, d.id),
    },
   });
  }));
  const cancelCaseBtn = execBtn('exec-mini-btn is-danger-outline', execT('취소 · 불필요(닫기)', 'Cancel / Dismiss'), () => {
   execDecOpenConfirm({
    title: execT('불필요 항목 닫기', 'Dismiss Item'),
    body: execT('"' + what.title + '" 항목을 불필요(취소)로 닫을까요?', 'Dismiss "' + what.title + '" as unnecessary?'),
    confirmLabel: execT('취소로 닫기', 'Confirm Cancel'),
    decisionId: d.id,
    payload: {
     action: 'cancel',
     confirm: true,
     expected_state: fence.state,
     expected_revision: fence.revision_token,
     idempotency_key: execDecMakeIdemKey('cancel', d.id),
    },
   });
  });
  cancelCaseBtn.dataset.decCancelBtn = '1';
  rowActs.append(cancelCaseBtn);
  sec3.append(rowActs);
 }

 // Clarification & Re-briefing actions (Flow B: explicit confirmed re-brief in chat!)
 if (fence.can_request_clarification) {
  const clarWrap = execEl('div', 'exec-dec-clarify-row exec-dw-row-acts');
  const target = anchor.target_bot_id || (what.requester && what.requester.id) || 'hubbot';
  const rebriefBtn = execBtn('exec-cta-btn', execT('대화방에서 재브리핑 요청 후 이동', 'Re-brief in Chat'), () => {
   execDecOpenConfirm({
    title: execT('대화방 재브리핑 요청 확인', 'Confirm Chat Re-briefing'),
    body: execT('담당 봇(' + target + ')에게 안건 ID(' + d.id + ')의 최신 상태·배경·선택지·근거·추천을 다시 브리핑하도록 요청하고 해당 요청 메시지 위치로 이동할까요? (기존 카드를 복제하지 않습니다)', 'Ask bot (' + target + ') to re-brief ' + d.id + ' in chat and jump to that request message?'),
    confirmLabel: execT('재브리핑 요청·이동', 'Request & Open Chat'),
    decisionId: d.id,
    payload: {
     action: 're_brief',
     confirm: true,
     note: execDecisionState.clarifyNote,
     idempotency_key: execDecMakeIdemKey('rebrief', d.id),
    },
   });
  });
  rebriefBtn.dataset.decRebriefBtn = '1';
  rebriefBtn.disabled = execDecisionState.actionBusy;
  const clarLabel = d.source_kind === 'task_review'
   ? execT('봇에게 추가 설명 요청', 'Request Bot Clarification')
   : execT('추가 자료·선택지 보완만 요청', 'Request Clarification Only');
  const clarBtn = execBtn('exec-mini-btn', clarLabel, () => {
   execDecOpenConfirm({
    title: d.source_kind === 'task_review'
     ? execT('봇에게 추가 설명 요청', 'Request Bot Clarification')
     : execT('추가 자료 · 선택지 보완 요청', 'Request Clarification'),
    body: execT('담당 봇(' + target + ')에게 배경·비용/조건·선택지·원본 근거 보완을 요청할까요?', 'Ask bot (' + target + ') to provide missing facts, options, and source links?'),
    confirmLabel: execT('보완 요청 전송', 'Send Request'),
    decisionId: d.id,
    payload: {
     action: 'request_clarification',
     confirm: true,
     note: execDecisionState.clarifyNote || execStr(execDecisionState.answerText).trim(),
     idempotency_key: execDecMakeIdemKey('clarify', d.id),
    },
   });
  });
  clarBtn.dataset.decClarifyBtn = '1';
  clarBtn.disabled = execDecisionState.actionBusy;
  clarWrap.append(rebriefBtn, clarBtn);
  sec3.append(clarWrap);
 }

 if (execDecisionState.pendingConfirm) {
  const pc = execDecisionState.pendingConfirm;
  const cBox = execEl('div', 'exec-dec-confirm-box');
  cBox.setAttribute('role', 'region');
  cBox.setAttribute('aria-label', execStr(pc.title));
  cBox.append(execEl('strong', '', execStr(pc.title)), execEl('p', '', execStr(pc.body)));
  const cActs = execEl('div', 'exec-dw-row-acts');
  const yesBtn = execBtn('exec-cta-btn', execStr(pc.confirmLabel), () => {
   const targetId = pc.decisionId;
   const payload = pc.payload;
   execDecisionState.pendingConfirm = null;
   void execDecSubmitAction(targetId, payload);
  });
  yesBtn.dataset.decConfirmSubmit = '1';
  const noBtn = execBtn('exec-mini-btn', execT('취소', 'Cancel'), () => {
   execDecisionState.pendingConfirm = null;
   renderExecDetailWorkspace();
  });
  cActs.append(yesBtn, noBtn);
  cBox.append(cActs);
  sec3.append(cBox);
 }

 // Section 4: Source Anchor & Surrounding Context (ZERO blind direct:<bot> jump!)
 const sec4 = execEl('section', 'exec-dw-card exec-dec-sec');
 sec4.dataset.decSection = 'source_anchor';
 sec4.append(execEl('h3', 'exec-dec-sec-title', execT('4. 원본 대화 근거 & 주변 문맥', '4. Original Source Anchor & Context')));

 if (anchor.status === 'exact_message' || anchor.status === 'exact_room') {
  const anchorMeta = execEl('div', 'exec-dec-badges');
  if (anchor.room_id) anchorMeta.append(execEl('span', 'exec-tag is-teal', execT('방: ', 'Room: ') + execStr(anchor.room_id)));
  if (anchor.message_id) anchorMeta.append(execEl('span', 'exec-tag is-teal', execT('메시지 #', 'Message #') + anchor.message_id));
  if (anchor.shared_briefing) {
   const sbTag = execEl('span', 'exec-tag is-amber', execT('공유 브리핑 · 질문 #', 'Shared briefing · Q#') + anchor.question_id);
   sbTag.dataset.decSharedBriefing = '1';
   anchorMeta.append(sbTag);
  }
  sec4.append(anchorMeta);

  const msgs = Array.isArray(anchor.context_messages) ? anchor.context_messages : [];
  if (msgs.length) {
   const ul = execEl('ul', 'exec-dec-ctx-list');
   for (const m of msgs) {
    const li = execEl('li', 'exec-dec-ctx-item' + (m.is_anchor ? ' is-anchor' : ''));
    const head = execEl('div', 'exec-dec-ctx-head');
    head.append(
     execEl('strong', '', execStr(m.from_alias || m.from_id)),
     execEl('span', '', '#' + m.id + (m.is_anchor ? execT(' · 원본 기준 메시지', ' · Anchor') : '')),
    );
    li.append(head, execEl('p', 'exec-dec-ctx-text', execStr(m.text)));
    ul.append(li);
   }
   sec4.append(ul);
  }

  const openAnchorBtn = execBtn('exec-mini-btn', anchor.message_id ? execT('해당 메시지로 이동', 'Jump to Exact Message') : execT('연결 대화방 열기', 'Open Linked Room'), () => {
   if (typeof execOpenRoomAtMessageSafe === 'function') {
    execOpenRoomAtMessageSafe(anchor.room_id, anchor.message_id, anchor.question_id, d.id);
   } else if (typeof execOpenRoomSafe === 'function' && anchor.room_id) {
    execOpenRoomSafe(anchor.room_id);
   }
  });
  sec4.append(openAnchorBtn);
 } else {
  sec4.append(execEl('div', 'exec-dec-banner is-muted', execStr(anchor.reason || execT('연결 근거 없음: 원본 대화방·메시지 링크가 기록되어 있지 않습니다.', 'No verified source room or message anchor.'))));
 }

 // Truthful Re-briefing thread status (pending vs replied)
 const rb = d.re_brief_status || {};
 if (rb.status === 'pending_reply') {
  const rbBox = execEl('div', 'exec-dec-banner is-warn');
  rbBox.dataset.decRebriefStatus = 'pending_reply';
  rbBox.append(execEl('span', '', execT('재브리핑 요청 전달됨 · 봇 응답 대기 중 (메시지 #' + rb.request_message_id + ')', 'Re-brief requested · awaiting bot reply (Message #' + rb.request_message_id + ')')));
  if (rb.room_id && rb.request_message_id) {
   rbBox.append(document.createTextNode(' '), execBtn('exec-mini-btn', execT('요청 스레드 열기', 'Open Thread'), () => execOpenRoomAtMessageSafe(rb.room_id, rb.request_message_id, d.source_id, d.id)));
  }
  sec4.append(rbBox);
 } else if (rb.status === 'replied') {
  const rbBox = execEl('div', 'exec-dec-prose-box');
  rbBox.dataset.decRebriefStatus = 'replied';
  rbBox.append(
   execEl('span', 'exec-dec-sub-lbl', execT('최신 재브리핑 응답 도착 (#' + rb.reply_message_id + ' · ' + execStr(rb.reply_from || '') + ')', 'Latest Re-brief Reply (#' + rb.reply_message_id + ')')),
   execEl('div', 'exec-dec-banner is-warn', execStr(rb.notice || execT('재브리핑은 최신 근거 수집이며 결정·종결이 아닙니다. 기존 카드 기록과 달라진 마감·자격·상태를 확인한 뒤 위에서 직접 확정 또는 취소하세요.', 'Re-briefing is evidence refresh only, not closure.'))),
   execEl('p', '', execStr(rb.reply_preview || '')),
  );
  if (rb.room_id && rb.reply_message_id) {
   rbBox.append(execBtn('exec-mini-btn', execT('재브리핑 메시지로 이동', 'Jump to Re-brief'), () => execOpenRoomAtMessageSafe(rb.room_id, rb.reply_message_id, d.source_id, d.id)));
  }
  sec4.append(rbBox);
 }

 // Audit trail (action_history)
 const hist = Array.isArray(d.action_history) ? d.action_history : [];
 if (hist.length) {
  const hDet = document.createElement('details');
  hDet.className = 'exec-dec-details';
  hDet.append(execEl('summary', '', execT('처리 · 감사 이력 (' + hist.length + '건)', 'Audit History (' + hist.length + ')')));
  const hUl = execEl('ul', 'exec-dec-ctx-list');
  for (const h of hist) {
   hUl.append(execEl('li', 'exec-dec-ctx-item', execStr(h.action) + ' · ' + execStr(h.actor_id) + ' · ' + execStr(h.created_at) + ' · ' + execStr(h.outcome)));
  }
  hDet.append(hUl);
  sec4.append(hDet);
 }

 shell.append(sec1, sec2, sec3, sec4);
 host.replaceChildren(topBar, shell);
}

// --- In-Room Decision Convergence Bar (#ktmDecisionBar inside #messengerDialog) ---
// Ensures that deciding/cancelling/approving inside a chat room closes the EXACT same
// authoritative SSOT decision card (CAS + idempotency + official approval flow), and
// conversely opening a room after closing from Home/Workspace shows truthful read-only state.

var ktmDecisionState = {
 roomId: '',
 decisionId: '',
 seq: 0,
 loading: false,
 detail: null,
 selectedOption: '',
 note: '',
 pendingConfirm: null,
 busy: false,
 inFlightDecisions: {},
 lastRefreshMsgId: 0,
 refreshSeq: 0,
 refreshInFlightKey: '',
 feedback: null,
 dismissedId: '',
};

function clearKtmDecisionBarDom(bar) {
 const el = bar || $('ktmDecisionBar');
 if (!el) return;
 el.hidden = true;
 if (el.dataset) {
  delete el.dataset.ktmDecisionId;
  delete el.dataset.ktmDecisionState;
 }
 el.replaceChildren();
}

async function syncKtmDecisionBarForRoom(roomId, focusDecisionId) {
 const bar = $('ktmDecisionBar');
 if (!bar) return;
 const cleanRoom = execStr(roomId).trim();
 const cleanFocus = execStr(focusDecisionId).trim();
 // Immediately invalidate any previous room's state, pending confirm, busy lock, and DOM
 // BEFORE awaiting any network request so old buttons from Room A can NEVER be clicked in Room B.
 const seq = ++ktmDecisionState.seq;
 ktmDecisionState.roomId = cleanRoom;
 ktmDecisionState.decisionId = '';
 ktmDecisionState.detail = null;
 ktmDecisionState.pendingConfirm = null;
 ktmDecisionState.feedback = null;
 ktmDecisionState.note = '';
 ktmDecisionState.selectedOption = '';
 ktmDecisionState.busy = false;
 ktmDecisionState.loading = false;
 ktmDecisionState.lastRefreshMsgId = 0;
 ktmDecisionState.refreshSeq = 0;
 ktmDecisionState.refreshInFlightKey = '';
 if (cleanFocus) ktmDecisionState.dismissedId = '';
 clearKtmDecisionBarDom(bar);

 if (!cleanRoom || cleanRoom === 'all') {
  return;
 }

 const isCurrentSync = () => ktmDecisionState.seq === seq && ktmDecisionState.roomId === cleanRoom;
 ktmDecisionState.loading = true;
 let targetId = cleanFocus;
 try {
  if (!targetId) {
   const qs = new URLSearchParams({ room_id: cleanRoom, status: 'all', limit: '5' });
   const lst = await api('/api/executive-overview/decisions?' + qs.toString());
   if (!isCurrentSync()) return;
   const items = lst && Array.isArray(lst.items) ? lst.items : [];
   const openItem = items.find(i => i && i.is_open);
   const chosen = openItem || items[0] || null;
   targetId = chosen ? execStr(chosen.id) : '';
  }
  if (!isCurrentSync()) return;
  if (!targetId || targetId === ktmDecisionState.dismissedId) {
   ktmDecisionState.loading = false;
   ktmDecisionState.decisionId = '';
   ktmDecisionState.detail = null;
   clearKtmDecisionBarDom(bar);
   return;
  }
  ktmDecisionState.decisionId = targetId;
  ktmDecisionState.detail = null;
  ktmDecisionState.busy = Boolean(ktmDecisionState.inFlightDecisions[targetId]);
  clearKtmDecisionBarDom(bar);
  const detail = await api('/api/executive-overview/decisions/' + encodeURIComponent(targetId));
  if (!isCurrentSync() || ktmDecisionState.decisionId !== targetId) return;
  ktmDecisionState.loading = false;
  ktmDecisionState.detail = detail && detail.ok && detail.id === targetId ? detail : null;
  ktmDecisionState.busy = Boolean(ktmDecisionState.inFlightDecisions[targetId]);
  const opts = ktmDecisionState.detail && ktmDecisionState.detail.options_and_recommendation && Array.isArray(ktmDecisionState.detail.options_and_recommendation.options)
   ? ktmDecisionState.detail.options_and_recommendation.options : [];
  const rec = ktmDecisionState.detail && ktmDecisionState.detail.options_and_recommendation ? execStr(ktmDecisionState.detail.options_and_recommendation.recommend) : '';
  if (rec && opts.includes(rec)) ktmDecisionState.selectedOption = rec;
 } catch {
  if (!isCurrentSync()) return;
  ktmDecisionState.loading = false;
  ktmDecisionState.detail = null;
 }
 if (!isCurrentSync()) return;
 renderKtmDecisionBar();
}

function execHasExactDecisionRef(text, decisionId) {
 const txt = execStr(text);
 const id = execStr(decisionId).trim();
 if (!txt || !id || !txt.includes(id)) return false;
 const esc = id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
 return new RegExp('(?:^|[^A-Za-z0-9_:])' + esc + '(?:[^A-Za-z0-9_:]|$)').test(txt);
}

function execHasExactReqMsgRef(text, reqId) {
 const txt = execStr(text);
 const n = Number(reqId);
 if (!txt || !Number.isInteger(n) || n <= 0) return false;
 return new RegExp('(?:^|[^A-Za-z0-9_])(?:#|req:)' + n + '(?:[^0-9]|$)', 'i').test(txt);
}

function maybeRefreshKtmDecisionBarOnRoomMessages(roomId, rawMessages) {
 const cleanRoom = execStr(roomId).trim();
 const d = ktmDecisionState.detail;
 if (
  !cleanRoom ||
  cleanRoom !== ktmDecisionState.roomId ||
  !ktmDecisionState.decisionId ||
  !d ||
  d.id !== ktmDecisionState.decisionId ||
  ktmDecisionState.loading ||
  ktmDecisionState.busy ||
  !Array.isArray(rawMessages) ||
  !rawMessages.length
 ) {
  return;
 }
 const snapDecisionId = ktmDecisionState.decisionId;
 const rb = d.re_brief_status || {};
 const reqId = Number(rb.request_message_id) || 0;
 const knownReplyId = Number(rb.reply_message_id) || 0;
 const targetBot = execStr(rb.target_bot_id).trim();
 const rbRoom = execStr(rb.room_id || cleanRoom).trim();
 if (reqId <= 0 || !targetBot || rbRoom !== cleanRoom) return;

 const floorId = Math.max(reqId, knownReplyId, Number(ktmDecisionState.lastRefreshMsgId) || 0);
 let maxQualifyingId = 0;
 for (let i = 0; i < rawMessages.length; i++) {
  const m = rawMessages[i];
  if (!m) continue;
  const mid = Number(m.id) || 0;
  if (mid <= floorId) continue;
  // Require the EXACT same correlation as backend: exact room + exact target sender +
  // (reply_to_id === reqId OR (reply_to_id is null AND explicit decisionId AND current #reqId)).
  const msgRoom = execStr(m.room_id || cleanRoom).trim();
  if (msgRoom !== cleanRoom) continue;
  if (execStr(m.from_id).trim() !== targetBot) continue;
  const replyToNum = m.reply_to_id == null ? 0 : Number(m.reply_to_id);
  const isDirectReply = replyToNum === reqId;
  const hasOtherReplyTo = Number.isInteger(replyToNum) && replyToNum > 0 && replyToNum !== reqId;
  const hasStrictStructuredRef = !hasOtherReplyTo && execHasExactDecisionRef(m.text, snapDecisionId) && execHasExactReqMsgRef(m.text, reqId);
  if (isDirectReply || hasStrictStructuredRef) {
   if (mid > maxQualifyingId) maxQualifyingId = mid;
  }
 }
 if (maxQualifyingId <= 0) return;

 const snapSeq = ktmDecisionState.seq;
 const dedupKey = snapSeq + ':' + snapDecisionId + ':' + maxQualifyingId;
 if (ktmDecisionState.refreshInFlightKey === dedupKey) return;
 // Do NOT advance lastRefreshMsgId before GET succeeds (failed GET must stay retryable!).
 const myRefreshSeq = ++ktmDecisionState.refreshSeq;
 ktmDecisionState.refreshInFlightKey = dedupKey;

 void (async () => {
  try {
   const fresh = await api('/api/executive-overview/decisions/' + encodeURIComponent(snapDecisionId));
   if (ktmDecisionState.refreshInFlightKey === dedupKey) ktmDecisionState.refreshInFlightKey = '';
   // Strict room + decision + latest same-room refreshSeq fence prevents late GET overwrites.
   if (
    ktmDecisionState.seq !== snapSeq ||
    ktmDecisionState.roomId !== cleanRoom ||
    ktmDecisionState.decisionId !== snapDecisionId ||
    ktmDecisionState.refreshSeq !== myRefreshSeq
   ) {
    return;
   }
   if (!fresh || !fresh.ok || fresh.id !== snapDecisionId) return;
   ktmDecisionState.lastRefreshMsgId = Math.max(Number(ktmDecisionState.lastRefreshMsgId) || 0, maxQualifyingId);
   const prev = ktmDecisionState.detail || {};
   const prevRb = prev.re_brief_status || {};
   const nextRb = fresh.re_brief_status || {};
   const prevFence = prev.fence || {};
   const nextFence = fresh.fence || {};
   const changed = (
    prevRb.status !== nextRb.status ||
    prevRb.reply_message_id !== nextRb.reply_message_id ||
    prevFence.state !== nextFence.state ||
    prevFence.revision_token !== nextFence.revision_token
   );
   if (!changed) return;
   // Preserve user's draft selectedOption, note, pendingConfirm, and focused input caret!
   const bar = $('ktmDecisionBar');
   const activeEl = document.activeElement;
   const hadInputFocus = Boolean(bar && activeEl && bar.contains(activeEl) && activeEl.classList && activeEl.classList.contains('ktm-dec-input'));
   const selStart = hadInputFocus && typeof activeEl.selectionStart === 'number' ? activeEl.selectionStart : null;
   const selEnd = hadInputFocus && typeof activeEl.selectionEnd === 'number' ? activeEl.selectionEnd : null;
   ktmDecisionState.detail = fresh;
   renderKtmDecisionBar();
   if (hadInputFocus && bar) {
    const newInput = bar.querySelector('.ktm-dec-input');
    if (newInput && typeof newInput.focus === 'function') {
     newInput.focus();
     if (selStart !== null && selEnd !== null && typeof newInput.setSelectionRange === 'function') {
      try { newInput.setSelectionRange(selStart, selEnd); } catch {}
     }
    }
   }
  } catch {
   if (ktmDecisionState.refreshInFlightKey === dedupKey) ktmDecisionState.refreshInFlightKey = '';
  }
 })();
}

async function ktmDecSubmitAction(decisionId, cfg) {
 const submitDecisionId = execStr(decisionId).trim();
 if (!submitDecisionId) return;
 if (ktmDecisionState.inFlightDecisions[submitDecisionId]) return;
 // Capture authoritative room + decision + seq fence BEFORE awaiting POST.
 const submitSeq = ktmDecisionState.seq;
 const submitRoomId = ktmDecisionState.roomId;
 const isStillCurrent = () => (
  ktmDecisionState.seq === submitSeq &&
  ktmDecisionState.roomId === submitRoomId &&
  ktmDecisionState.decisionId === submitDecisionId
 );
 if (!isStillCurrent()) return;

 ktmDecisionState.inFlightDecisions[submitDecisionId] = true;
 ktmDecisionState.busy = true;
 ktmDecisionState.feedback = null;
 renderKtmDecisionBar();

 const refreshGlobals = () => {
  if (typeof fetchExecutiveOverviewV4 === 'function' && typeof execV4State !== 'undefined') {
   void fetchExecutiveOverviewV4({ window: execV4State.window, force: true });
  }
  if (typeof fetchExecDecisionList === 'function' && execDecisionState.listData) {
   void fetchExecDecisionList();
  }
  if (execDecisionState.selectedId === submitDecisionId && typeof fetchExecDecisionDetail === 'function') {
   void fetchExecDecisionDetail(submitDecisionId);
  }
 };

 try {
  let res = null;
  if (cfg.officialApprovalEndpoint) {
   res = await api(cfg.officialApprovalEndpoint, {
    method: 'POST',
    body: JSON.stringify(cfg.payload),
   });
  } else {
   res = await api('/api/executive-overview/decisions/' + encodeURIComponent(submitDecisionId) + '/act', {
    method: 'POST',
    body: JSON.stringify(cfg.payload),
   });
  }
  delete ktmDecisionState.inFlightDecisions[submitDecisionId];
  const succeeded = Boolean(res && (res.ok || res.approval));
  if (succeeded) refreshGlobals();

  // If user already switched to another room/decision while POST was in flight,
  // NEVER overwrite the active room's detail, feedback, busy state, or DOM!
  if (!isStillCurrent()) return;

  ktmDecisionState.busy = false;
  if (succeeded) {
   ktmDecisionState.feedback = {
    kind: 'ok',
    text: cfg.successText || execT('공식 결정이 반영되어 동일 안건 카드가 종료되었습니다.', 'Recorded and closed the linked decision card.'),
   };
  } else {
   ktmDecisionState.feedback = { kind: 'err', text: execStr(res && res.error) || execT('처리에 실패했습니다.', 'Action failed.') };
  }
  const fresh = await api('/api/executive-overview/decisions/' + encodeURIComponent(submitDecisionId)).catch(() => null);
  if (!isStillCurrent()) return;
  if (fresh && fresh.ok && fresh.id === submitDecisionId) {
   ktmDecisionState.detail = fresh;
  }
 } catch (err) {
  delete ktmDecisionState.inFlightDecisions[submitDecisionId];
  if (!isStillCurrent()) return;
  ktmDecisionState.busy = false;
  ktmDecisionState.feedback = { kind: 'err', text: execStr(err && err.message) || execT('요청 처리 중 오류가 발생했습니다.', 'Request failed.') };
  const fresh = await api('/api/executive-overview/decisions/' + encodeURIComponent(submitDecisionId)).catch(() => null);
  if (!isStillCurrent()) return;
  if (fresh && fresh.ok && fresh.id === submitDecisionId) {
   ktmDecisionState.detail = fresh;
  }
 }
 if (!isStillCurrent()) return;
 renderKtmDecisionBar();
}

function renderKtmDecisionBar() {
 const bar = $('ktmDecisionBar');
 if (!bar) return;
 const d = ktmDecisionState.detail;
 // Strict identity fence: never render if loading or if detail.id != active decisionId!
 if (ktmDecisionState.loading || !d || !d.id || d.id !== ktmDecisionState.decisionId) {
  clearKtmDecisionBarDom(bar);
  return;
 }
 bar.hidden = false;
 bar.dataset.ktmDecisionId = execStr(d.id);
 const fence = d.fence || {};
 const what = d.what_and_why || {};
 const optRec = d.options_and_recommendation || {};
 const rb = d.re_brief_status || {};
 const opts = Array.isArray(optRec.options) ? optRec.options : [];
 bar.dataset.ktmDecisionState = execStr(fence.state || '');

 const head = execEl('div', 'ktm-dec-head');
 const titleWrap = execEl('div', 'ktm-dec-title-wrap');
 titleWrap.append(
  execEl('span', 'exec-tag ' + (fence.can_decide ? 'is-teal' : 'is-muted'), fence.can_decide ? execT('연결 안건 · 결정 대기', 'Linked Decision · Open') : execT('처리 완료 · ' + execStr(fence.state), 'Closed · ' + execStr(fence.state))),
  execEl('strong', 'ktm-dec-title', execStr(what.title || d.id)),
 );
 const headActs = execEl('div', 'ktm-dec-head-acts');
 const openDetailBtn = execBtn('exec-mini-btn', execT('전체 상세', 'Workspace'), () => {
  const dlg = $('messengerDialog');
  if (dlg && dlg.open && typeof dlg.close === 'function') dlg.close();
  openExecDecisionDetail(d.id);
 });
 const hideBtn = execBtn('exec-mini-btn', '×', () => {
  ktmDecisionState.dismissedId = d.id;
  bar.hidden = true;
  bar.replaceChildren();
 });
 hideBtn.setAttribute('aria-label', execT('안건 바 닫기', 'Dismiss decision bar'));
 headActs.append(openDetailBtn, hideBtn);
 head.append(titleWrap, headActs);

 const nodes = [head];
 if (rb.status === 'replied') {
  const rbNote = execEl('div', 'ktm-dec-note', execT('최신 재브리핑 응답 확인됨 (#' + rb.reply_message_id + ') — 재브리핑은 종결이 아니므로 아래에서 직접 확정·취소하세요.', 'Re-brief reply received (#' + rb.reply_message_id + ') — decide or cancel explicitly below.'));
  rbNote.dataset.ktmDecRebriefStatus = 'replied';
  nodes.push(rbNote);
 } else if (rb.status === 'pending_reply') {
  const rbNote = execEl('div', 'ktm-dec-note', execT('재브리핑 요청 전달됨 (#' + rb.request_message_id + ') · 봇 응답 대기 중', 'Re-brief requested (#' + rb.request_message_id + ') · awaiting bot reply'));
  rbNote.dataset.ktmDecRebriefStatus = 'pending_reply';
  nodes.push(rbNote);
 }

 if (ktmDecisionState.feedback) {
  nodes.push(execEl('div', 'exec-dec-banner ' + (ktmDecisionState.feedback.kind === 'ok' ? 'is-ok' : 'is-err'), execStr(ktmDecisionState.feedback.text)));
 }

 if (!fence.can_decide) {
  const roMsg = fence.read_only_reason || (fence.outcome ? execT('이미 처리된 안건입니다. 결과: ' + fence.outcome, 'Already resolved: ' + fence.outcome) : execT('이미 종료된 안건입니다.', 'Decision already closed.'));
  const roBanner = execEl('div', 'exec-dec-banner is-muted', execStr(roMsg));
  roBanner.dataset.ktmDecReadonly = '1';
  nodes.push(roBanner);
  bar.replaceChildren(...nodes);
  return;
 }

 const body = execEl('div', 'ktm-dec-body');
 if (opts.length) {
  const optRow = execEl('div', 'ktm-dec-opts');
  for (const opt of opts) {
   const isSel = ktmDecisionState.selectedOption === opt;
   const b = execBtn('ktm-dec-opt' + (isSel ? ' is-selected' : ''), opt, () => {
    ktmDecisionState.selectedOption = opt;
    renderKtmDecisionBar();
   });
   b.dataset.ktmDecOpt = opt;
   b.setAttribute('aria-pressed', String(isSel));
   b.disabled = ktmDecisionState.busy;
   optRow.append(b);
  }
  body.append(optRow);
 }

 const ctrlRow = execEl('div', 'ktm-dec-ctrls');
 if (d.source_kind === 'approval' && fence.official_approval_endpoint) {
  const apSubmit = execBtn('exec-cta-btn', execT('선택 승인 결정 확정', 'Confirm Official Approval'), () => {
   const sel = execStr(ktmDecisionState.selectedOption || opts[0] || '').trim();
   if (!sel) return;
   const isReject = /거절|반려|취소|중단|reject|deny/i.test(sel);
   ktmDecisionState.pendingConfirm = {
    label: execT('공식 승인 확정', 'Confirm'),
    text: execT('공식 승인 카드 "' + what.title + '"에 "' + sel + '" 결정을 반영할까요?', 'Record "' + sel + '" on official approval "' + what.title + '"?'),
    cfg: {
     officialApprovalEndpoint: fence.official_approval_endpoint,
     payload: {
      decision: isReject ? 'rejected' : 'approved',
      selected_option: sel,
      note: ktmDecisionState.note,
      decided_by: 'dashboard',
      expected_revision: fence.approval_revision !== undefined ? fence.approval_revision : undefined,
     },
    },
   };
   renderKtmDecisionBar();
  });
  apSubmit.dataset.ktmDecSubmit = '1';
  apSubmit.disabled = ktmDecisionState.busy;
  ctrlRow.append(apSubmit);
 } else if (d.source_kind === 'person_question') {
  const noteInput = document.createElement('input');
  noteInput.type = 'text';
  noteInput.className = 'ktm-dec-input';
  noteInput.placeholder = execT('결정 메모 또는 직접 답변 입력…', 'Optional note or direct answer…');
  noteInput.value = ktmDecisionState.note;
  noteInput.addEventListener('input', () => { ktmDecisionState.note = noteInput.value; });
  const submitBtn = execBtn('exec-cta-btn', execT('이 대화방에서 결정 확정', 'Confirm Decision Here'), () => {
   const sel = execStr(ktmDecisionState.selectedOption).trim();
   const txt = execStr(ktmDecisionState.note).trim();
   if (!sel && !txt) {
    ktmDecisionState.feedback = { kind: 'err', text: execT('선택지를 고르거나 답변을 입력해 주세요.', 'Select an option or enter an answer.') };
    renderKtmDecisionBar();
    return;
   }
   ktmDecisionState.pendingConfirm = {
    label: execT('확정 반영', 'Confirm'),
    text: execT('동일 안건(' + d.id + ')에 "' + [sel, txt].filter(Boolean).join(' — ') + '" 결정을 공식 반영하고 카드를 닫을까요?', 'Record decision and close ' + d.id + '?'),
    cfg: {
     payload: {
      action: 'answer',
      confirm: true,
      selected_option: sel,
      answer_text: txt,
      expected_state: fence.state,
      expected_revision: fence.revision_token,
      idempotency_key: execDecMakeIdemKey('room-answer', d.id),
     },
    },
   };
   renderKtmDecisionBar();
  });
  submitBtn.dataset.ktmDecSubmit = '1';
  submitBtn.disabled = ktmDecisionState.busy;

  const cancelBtn = execBtn('exec-mini-btn is-danger-outline', execT('취소 · 불필요(닫기)', 'Cancel / Dismiss'), () => {
   ktmDecisionState.pendingConfirm = {
    label: execT('취소로 닫기', 'Confirm Cancel'),
    text: execT('동일 안건(' + d.id + ')을 승인이 아닌 취소(불필요·철회)로 공식 닫고 봇에 중단 통지할까요?', 'Cancel and close ' + d.id + ' (NOT approved)?'),
    cfg: {
     payload: {
      action: 'cancel',
      confirm: true,
      reason: execStr(ktmDecisionState.note).trim(),
      expected_state: fence.state,
      expected_revision: fence.revision_token,
      idempotency_key: execDecMakeIdemKey('room-cancel', d.id),
     },
     successText: execT('동일 안건 카드가 취소(불필요·철회) 상태로 공식 종료되었습니다.', 'Decision card cancelled and closed.'),
    },
   };
   renderKtmDecisionBar();
  });
  cancelBtn.dataset.ktmDecCancel = '1';
  cancelBtn.disabled = ktmDecisionState.busy;
  ctrlRow.append(noteInput, submitBtn, cancelBtn);
 } else if (d.source_kind === 'task_review') {
  const noteInput = document.createElement('input');
  noteInput.type = 'text';
  noteInput.className = 'ktm-dec-input';
  noteInput.placeholder = execT('승인 메모 또는 반려 사유 입력…', 'Optional approval note or rework reason…');
  noteInput.value = ktmDecisionState.note;
  noteInput.addEventListener('input', () => { ktmDecisionState.note = noteInput.value; });
  const approveBtn = execBtn('exec-cta-btn', execT('완료 승인', 'Approve'), () => {
   ktmDecisionState.pendingConfirm = {
    label: execT('완료 승인 확정', 'Confirm Approval'),
    text: execT('동일 업무(' + d.id + ')를 완료(done)로 승인할까요?', 'Approve and mark ' + d.id + ' as done?'),
    cfg: {
     payload: {
      action: 'approve_task_review',
      confirm: true,
      note: execStr(ktmDecisionState.note).trim(),
      expected_state: fence.state,
      expected_revision: fence.revision_token,
      idempotency_key: execDecMakeIdemKey('room-approve-task', d.id),
     },
     successText: execT('업무 완료가 승인되어 완료 처리되었습니다.', 'Task completion approved.'),
    },
   };
   renderKtmDecisionBar();
  });
  approveBtn.dataset.ktmDecSubmit = '1';
  approveBtn.disabled = ktmDecisionState.busy;
  const reopenBtn = execBtn('exec-mini-btn', execT('진행 중으로 반려', 'Return'), () => {
   ktmDecisionState.pendingConfirm = {
    label: execT('반려 확정', 'Confirm Return'),
    text: execT('동일 업무(' + d.id + ')를 진행 중(in_progress)으로 반려할까요?', 'Return ' + d.id + ' to in_progress?'),
    cfg: {
     payload: {
      action: 'reopen_task',
      confirm: true,
      note: execStr(ktmDecisionState.note).trim(),
      expected_state: fence.state,
      expected_revision: fence.revision_token,
      idempotency_key: execDecMakeIdemKey('room-reopen-task', d.id),
     },
     successText: execT('업무를 진행 중으로 반려했습니다.', 'Task returned to in progress.'),
    },
   };
   renderKtmDecisionBar();
  });
  reopenBtn.dataset.ktmDecCancel = '1';
  reopenBtn.disabled = ktmDecisionState.busy;
  ctrlRow.append(noteInput, approveBtn, reopenBtn);
 } else if (d.source_kind === 'org_case' || d.source_kind === 'incident') {
  const actName = d.source_kind === 'org_case' ? 'resolve_case' : 'resolve_incident';
  const resBtn = execBtn('exec-cta-btn', execT('해소 완료(닫기)', 'Resolve'), () => {
   ktmDecisionState.pendingConfirm = {
    label: execT('해소 확인', 'Confirm'),
    text: execT('동일 안건(' + d.id + ')을 해소 완료로 닫을까요?', 'Resolve ' + d.id + '?'),
    cfg: {
     payload: {
      action: actName,
      confirm: true,
      expected_state: fence.state,
      expected_revision: fence.revision_token,
      idempotency_key: execDecMakeIdemKey('room-resolve', d.id),
     },
    },
   };
   renderKtmDecisionBar();
  });
  resBtn.dataset.ktmDecSubmit = '1';
  ctrlRow.append(resBtn);
 }
 body.append(ctrlRow);

 if (ktmDecisionState.pendingConfirm) {
  const pc = ktmDecisionState.pendingConfirm;
  const cBox = execEl('div', 'exec-dec-confirm-box ktm-dec-confirm');
  cBox.append(execEl('p', '', execStr(pc.text)));
  const cActs = execEl('div', 'exec-dw-row-acts');
  const yes = execBtn('exec-cta-btn', execStr(pc.label), () => {
   const cfg = pc.cfg;
   ktmDecisionState.pendingConfirm = null;
   void ktmDecSubmitAction(d.id, cfg);
  });
  yes.dataset.ktmDecConfirm = '1';
  const no = execBtn('exec-mini-btn', execT('취소', 'Cancel'), () => {
   ktmDecisionState.pendingConfirm = null;
   renderKtmDecisionBar();
  });
  cActs.append(yes, no);
  cBox.append(cActs);
  body.append(cBox);
 }

 nodes.push(body);
 bar.replaceChildren(...nodes);
}

if (typeof window !== 'undefined') {
 window.execDecisionState = execDecisionState;
 window.ktmDecisionState = ktmDecisionState;
 window.openExecDecisionList = openExecDecisionList;
 window.openExecDecisionDetail = openExecDecisionDetail;
 window.maybeRefreshExecDecisionWorkspaceOnSnapshot = maybeRefreshExecDecisionWorkspaceOnSnapshot;
 window.execDwRenderDecisionWorkspace = execDwRenderDecisionWorkspace;
 window.execDecBuildHash = execDecBuildHash;
 window.syncKtmDecisionBarForRoom = syncKtmDecisionBarForRoom;
 window.maybeRefreshKtmDecisionBarOnRoomMessages = maybeRefreshKtmDecisionBarOnRoomMessages;
 window.renderKtmDecisionBar = renderKtmDecisionBar;
 window.ktmDecSubmitAction = ktmDecSubmitAction;
}
