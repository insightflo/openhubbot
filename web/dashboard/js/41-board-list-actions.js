// --- Wave 4B (#463): List Column Header Filters, Multi-Bot Picker & Inline Row Challenge ---
// Single brand accent (--teal). Safe DOM construction only; zero em dashes.
const BOARD_LIST_PRIORITY_OPTIONS = [
 { id: 'urgent', ko: '긴급', en: 'Urgent' },
 { id: 'high', ko: '높음', en: 'High' },
 { id: 'normal', ko: '보통', en: 'Normal' },
 { id: 'low', ko: '낮음', en: 'Low' },
];
const BOARD_CHALLENGE_PRESETS = [
 { id: 'progress', ko: '진행 상황 공유해줘', en: 'Please share a progress update' },
 { id: 'deadline', ko: '마감 확인 부탁', en: 'Please confirm the deadline' },
 { id: 'blocked', ko: '막힌 부분 알려줘', en: 'Let me know if anything is blocked' },
];
const boardListColumnFilters = {
 statuses: new Set(),
 priorities: new Set(),
 assignees: new Set(),
};
const boardColFilterUiState = {
 open: false,
 kind: '',
 anchorEl: null,
 searchQuery: '',
};
const boardChallengeUiState = {
 open: false,
 taskId: null,
 anchorEl: null,
 sending: false,
 closeTimer: null,
};
const boardRecentlyChallengedAt = new Map();

function boardListFilterT(ko, en) {
 return typeof t === 'function' ? t(ko, en) : ko;
}
function boardListFilterIconSvg() {
 if (typeof createKubaiIcon === 'function') return createKubaiIcon('filter', { size: 'sm' });
 const ns = 'http://www.w3.org/2000/svg';
 const svg = document.createElementNS(ns, 'svg');
 svg.setAttribute('viewBox', '0 0 16 16');
 svg.setAttribute('width', '12');
 svg.setAttribute('height', '12');
 svg.setAttribute('aria-hidden', 'true');
 const path = document.createElementNS(ns, 'path');
 path.setAttribute('d', 'M2.5 3.5h11l-4.2 4.8v4.2l-2.6-1.3V8.3L2.5 3.5z');
 path.setAttribute('fill', 'none');
 path.setAttribute('stroke', 'currentColor');
 path.setAttribute('stroke-width', '1.4');
 path.setAttribute('stroke-linejoin', 'round');
 svg.appendChild(path);
 return svg;
}
function resolveEffectiveAssigneeFilterSet(filters, legacyAssignee) {
 const src = filters || boardListColumnFilters;
 const set = new Set(src && src.assignees instanceof Set ? [...src.assignees].filter(Boolean) : []);
 const legacy = String(legacyAssignee != null ? legacyAssignee : (typeof boardAssigneeFilter !== 'undefined' ? boardAssigneeFilter : '')).trim();
 if (legacy) set.add(legacy);
 return set;
}
function applyBoardListColumnFilters(tasks, filters) {
 const list = Array.isArray(tasks) ? tasks : [];
 const src = filters || boardListColumnFilters;
 const statuses = src && src.statuses instanceof Set ? src.statuses : new Set();
 const priorities = src && src.priorities instanceof Set ? src.priorities : new Set();
 const assignees = src && src.assignees instanceof Set ? src.assignees : new Set();
 if (!statuses.size && !priorities.size && !assignees.size) return list;
 return list.filter(tk => {
  if (!tk || typeof tk !== 'object') return false;
  if (statuses.size) {
   const st = String(tk.status || 'queued').toLowerCase();
   if (!statuses.has(st)) return false;
  }
  if (priorities.size) {
   const pr = String(tk.priority || 'normal').toLowerCase();
   if (!priorities.has(pr)) return false;
  }
  if (assignees.size) {
   const taskAssignees = Array.isArray(tk.assignees) ? tk.assignees.filter(Boolean).map(String) : [];
   if (!taskAssignees.length) {
    if (!assignees.has('__unassigned__')) return false;
   } else if (!taskAssignees.some(aid => assignees.has(aid))) {
    return false;
   }
  }
  return true;
 });
}
function boardListColumnFiltersSig(filters) {
 const src = filters || boardListColumnFilters;
 const st = src && src.statuses instanceof Set ? [...src.statuses].sort().join(',') : '';
 const pr = src && src.priorities instanceof Set ? [...src.priorities].sort().join(',') : '';
 const as = src && src.assignees instanceof Set ? [...src.assignees].sort().join(',') : '';
 const recent = [...boardRecentlyChallengedAt.keys()].sort((a, b) => a - b).join(',');
 return 'cf:' + st + ';' + pr + ';' + as + ';' + recent;
}
function hasActiveBoardListColumnFilters(filters) {
 const src = filters || boardListColumnFilters;
 if (!src) return false;
 return Boolean(
  (src.statuses instanceof Set && src.statuses.size > 0) ||
  (src.priorities instanceof Set && src.priorities.size > 0) ||
  (src.assignees instanceof Set && src.assignees.size > 0)
 );
}
function getBoardColFilterSet(kind) {
 if (kind === 'status') return boardListColumnFilters.statuses;
 if (kind === 'priority') return boardListColumnFilters.priorities;
 if (kind === 'assignees') return boardListColumnFilters.assignees;
 return null;
}
function getBoardColFilterCount(kind) {
 if (kind === 'assignees') return resolveEffectiveAssigneeFilterSet(boardListColumnFilters).size;
 const set = getBoardColFilterSet(kind);
 return set ? set.size : 0;
}
function clearBoardListColumnFilters(kind = '') {
 if (!kind || kind === 'status') boardListColumnFilters.statuses.clear();
 if (!kind || kind === 'priority') boardListColumnFilters.priorities.clear();
 if (!kind || kind === 'assignees') {
  boardListColumnFilters.assignees.clear();
  if (typeof boardAssigneeFilter !== 'undefined' && kind === 'assignees') boardAssigneeFilter = '';
  if (typeof boardUnassignedOnly !== 'undefined' && kind === 'assignees') boardUnassignedOnly = false;
 }
}
function toggleBoardColumnFilterValue(kind, value) {
 const val = String(value || '').trim();
 if (!val) return;
 const set = getBoardColFilterSet(kind);
 if (!set) return;
 if (kind === 'assignees' && typeof boardAssigneeFilter !== 'undefined' && boardAssigneeFilter) {
  set.add(String(boardAssigneeFilter));
  boardAssigneeFilter = '';
 }
 if (kind === 'assignees' && typeof boardUnassignedOnly !== 'undefined' && boardUnassignedOnly) {
  boardUnassignedOnly = false;
 }
 if (set.has(val)) set.delete(val);
 else set.add(val);
}
function isBoardListPopoverOpen() {
 const cfPop = typeof $ === 'function' ? $('boardColFilterPopover') : null;
 const chPop = typeof $ === 'function' ? $('boardChallengePopover') : null;
 return Boolean((cfPop && !cfPop.hidden) || (chPop && !chPop.hidden));
}
function positionBoardAnchoredPopover(pop, anchorEl) {
 if (!pop || !anchorEl || typeof anchorEl.getBoundingClientRect !== 'function') return;
 const rect = anchorEl.getBoundingClientRect();
 const vw = typeof window !== 'undefined' ? (window.innerWidth || 1280) : 1280;
 const vh = typeof window !== 'undefined' ? (window.innerHeight || 800) : 800;
 const popWidth = Math.min(300, Math.max(220, vw - 16));
 const estHeight = pop.offsetHeight || 280;
 let left = rect.left;
 if (left + popWidth > vw - 8) left = Math.max(8, rect.right - popWidth);
 if (left < 8) left = 8;
 let top = rect.bottom + 6;
 if (top + estHeight > vh - 8 && rect.top - estHeight - 6 >= 8) {
  top = rect.top - estHeight - 6;
 } else if (top + estHeight > vh - 8) {
  top = Math.max(8, vh - estHeight - 8);
 }
 pop.style.left = Math.round(left) + 'px';
 pop.style.top = Math.round(top) + 'px';
}
function syncBoardColFilterTriggerStates() {
 if (typeof document === 'undefined' || typeof document.querySelectorAll !== 'function') return;
 for (const btn of document.querySelectorAll('.board-col-filter-btn[data-col-filter], #boardToolbarAssigneeFilterBtn')) {
  const k = btn.dataset ? btn.dataset.colFilter : '';
  const expanded = Boolean(boardColFilterUiState.open && boardColFilterUiState.kind === k);
  btn.setAttribute('aria-expanded', String(expanded));
 }
}
function createBoardColFilterButton(kind, opts = {}) {
 const cnt = getBoardColFilterCount(kind);
 const labeled = Boolean(opts.labeled);
 const baseLabel = kind === 'status'
  ? boardListFilterT('상태', 'Status')
  : (kind === 'priority' ? boardListFilterT('우선순위', 'Priority') : boardListFilterT('담당 봇', 'Assignees'));
 const btn = el('button', 'board-col-filter-btn' + (labeled ? ' board-col-filter-btn--labeled' : '') + (cnt > 0 ? ' is-active' : ''));
 btn.type = 'button';
 btn.dataset.colFilter = kind;
 btn.setAttribute('aria-haspopup', 'dialog');
 btn.setAttribute('aria-controls', 'boardColFilterPopover');
 btn.setAttribute('aria-expanded', String(Boolean(boardColFilterUiState.open && boardColFilterUiState.kind === kind)));
 const ariaText = cnt > 0
  ? boardListFilterT(baseLabel + ' 필터 (' + cnt + '개 선택됨)', baseLabel + ' filter (' + cnt + ' selected)')
  : boardListFilterT(baseLabel + ' 필터 열기', 'Open ' + baseLabel + ' filter');
 btn.setAttribute('aria-label', ariaText);
 btn.title = ariaText;
 if (labeled) {
  btn.append(el('span', 'bcf-trigger-lbl', cnt > 0 ? (baseLabel + ' (' + cnt + ')') : baseLabel));
 }
 btn.append(boardListFilterIconSvg());
 if (!labeled && cnt > 0) {
  btn.append(el('span', 'board-col-filter-badge', String(cnt)));
 }
 btn.addEventListener('click', ev => {
  ev.stopPropagation();
  openBoardColFilterPopover(kind, btn);
 });
 return btn;
}
function createBoardAssigneesHeaderTh() {
 const th = document.createElement('th');
 th.className = 'board-th-assignees';
 const wrap = el('div', 'board-th-inner');
 wrap.append(createBoardColFilterButton('assignees', { labeled: true }));
 th.append(wrap);
 return th;
}
function boardColFilterBotCatalog(allTasks) {
 const seen = new Map();
 const addBot = (id, label, color) => {
  const clean = String(id || '').trim();
  if (!clean || seen.has(clean)) return;
  seen.set(clean, {
   id: clean,
   label: String(label || clean),
   color: color || (typeof colorForEndpoint === 'function' ? colorForEndpoint(clean) : 'var(--teal)'),
   count: 0,
  });
 };
 const bots = typeof assignableBotsWithHubBot === 'function'
  ? assignableBotsWithHubBot()
  : (typeof botPeers === 'function' ? botPeers() : []);
 for (const b of bots) {
  if (!b || !b.id) continue;
  const lbl = typeof peerLabel === 'function' ? peerLabel(b) : String(b.alias || b.id);
  addBot(b.id, lbl, typeof colorForEndpoint === 'function' ? colorForEndpoint(b.id) : '');
 }
 let unassignedCount = 0;
 for (const tk of (Array.isArray(allTasks) ? allTasks : [])) {
  if (!tk) continue;
  const list = Array.isArray(tk.assignees) ? tk.assignees.filter(Boolean).map(String) : [];
  if (!list.length) {
   unassignedCount += 1;
   continue;
  }
  for (const aid of list) {
   if (!seen.has(aid)) {
    const lbl = typeof boardAssigneeLabel === 'function' ? boardAssigneeLabel(aid) : aid;
    addBot(aid, lbl, '');
   }
   const entry = seen.get(aid);
   if (entry) entry.count += 1;
  }
 }
 const rows = [...seen.values()];
 if (unassignedCount > 0 || boardListColumnFilters.assignees.has('__unassigned__')) {
  rows.push({
   id: '__unassigned__',
   label: boardListFilterT('미배정', 'Unassigned'),
   color: 'var(--muted)',
   count: unassignedCount,
  });
 }
 return rows;
}
function renderBoardColFilterPopoverBody() {
 const pop = typeof $ === 'function' ? $('boardColFilterPopover') : null;
 const listEl = typeof $ === 'function' ? $('boardColFilterList') : null;
 const titleEl = typeof $ === 'function' ? $('boardColFilterTitle') : null;
 const cntEl = typeof $ === 'function' ? $('boardColFilterCount') : null;
 const searchWrap = typeof $ === 'function' ? $('boardColFilterSearchWrap') : null;
 const searchInput = typeof $ === 'function' ? $('boardColFilterSearch') : null;
 const selectAllBtn = typeof $ === 'function' ? $('boardColFilterSelectAllBtn') : null;
 const clearBtn = typeof $ === 'function' ? $('boardColFilterClearBtn') : null;
 const doneBtn = typeof $ === 'function' ? $('boardColFilterDoneBtn') : null;
 if (!pop || !listEl || !boardColFilterUiState.open) return;

 const kind = boardColFilterUiState.kind;
 const allTasks = typeof boardTasks === 'function' ? boardTasks() : [];
 const activeCnt = getBoardColFilterCount(kind);

 if (titleEl) {
  titleEl.textContent = kind === 'status'
   ? boardListFilterT('상태 필터', 'Filter by status')
   : (kind === 'priority' ? boardListFilterT('우선순위 필터', 'Filter by priority') : boardListFilterT('담당 봇 필터', 'Filter by bots'));
 }
 if (cntEl) {
  cntEl.textContent = String(activeCnt);
  cntEl.hidden = activeCnt === 0;
 }
 if (clearBtn) clearBtn.textContent = boardListFilterT('초기화', 'Reset');
 if (doneBtn) doneBtn.textContent = boardListFilterT('닫기', 'Close');
 if (selectAllBtn) {
  selectAllBtn.textContent = boardListFilterT('모두 선택', 'Select all');
  selectAllBtn.hidden = kind !== 'assignees';
 }
 if (searchWrap) searchWrap.hidden = kind !== 'assignees';
 if (searchInput) {
  searchInput.placeholder = boardListFilterT('봇 이름으로 검색…', 'Search bots…');
  searchInput.setAttribute('aria-label', boardListFilterT('담당 봇 검색', 'Search assignees'));
  if (document.activeElement !== searchInput) searchInput.value = boardColFilterUiState.searchQuery;
 }

 listEl.replaceChildren();
 const renderCheckRow = (val, label, checked, count, dotColor) => {
  const row = el('label', 'bcf-opt' + (checked ? ' is-checked' : ''));
  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.className = 'bcf-opt-cb';
  cb.value = val;
  cb.checked = checked;
  cb.addEventListener('change', () => {
   toggleBoardColumnFilterValue(kind, val);
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('board');
   if (typeof renderBoard === 'function') renderBoard();
   renderBoardColFilterPopoverBody();
  });
  row.append(cb);
  if (dotColor) {
   const dot = el('i', 'bcf-opt-dot');
   dot.style.background = dotColor;
   dot.setAttribute('aria-hidden', 'true');
   row.append(dot);
  }
  row.append(el('span', 'bcf-opt-lbl', label));
  if (count != null) row.append(el('span', 'bcf-opt-cnt', String(count)));
  listEl.append(row);
 };

 if (kind === 'status') {
  const counts = { queued: 0, in_progress: 0, review: 0, done: 0 };
  for (const tk of allTasks) {
   const st = String((tk && tk.status) || 'queued');
   if (Object.prototype.hasOwnProperty.call(counts, st)) counts[st] += 1;
  }
  const defs = typeof BOARD_STATUSES !== 'undefined' && Array.isArray(BOARD_STATUSES)
   ? BOARD_STATUSES
   : [
      { id: 'queued', ko: '대기', en: 'Queued' },
      { id: 'in_progress', ko: '진행 중', en: 'In Progress' },
      { id: 'review', ko: '확인 필요', en: 'Needs review' },
      { id: 'done', ko: '완료', en: 'Done' },
     ];
  for (const st of defs) {
   renderCheckRow(st.id, boardListFilterT(st.ko, st.en), boardListColumnFilters.statuses.has(st.id), counts[st.id] || 0, '');
  }
 } else if (kind === 'priority') {
  const counts = { urgent: 0, high: 0, normal: 0, low: 0 };
  for (const tk of allTasks) {
   const pr = String((tk && tk.priority) || 'normal').toLowerCase();
   if (Object.prototype.hasOwnProperty.call(counts, pr)) counts[pr] += 1;
  }
  for (const opt of BOARD_LIST_PRIORITY_OPTIONS) {
   renderCheckRow(opt.id, boardListFilterT(opt.ko, opt.en), boardListColumnFilters.priorities.has(opt.id), counts[opt.id] || 0, '');
  }
 } else if (kind === 'assignees') {
  const effective = resolveEffectiveAssigneeFilterSet(boardListColumnFilters);
  const q = String(boardColFilterUiState.searchQuery || '').trim().toLowerCase();
  const catalog = boardColFilterBotCatalog(allTasks);
  const matched = q
   ? catalog.filter(item => (item.label + ' ' + item.id).toLowerCase().includes(q))
   : catalog;
  if (!matched.length) {
   listEl.append(el('p', 'bcf-empty', boardListFilterT('일치하는 봇이 없습니다.', 'No matching bots.')));
  } else {
   for (const bot of matched) {
    renderCheckRow(bot.id, bot.label, effective.has(bot.id), bot.count, bot.color);
   }
  }
 }
 syncBoardColFilterTriggerStates();
}
function openBoardColFilterPopover(kind, anchorEl) {
 const pop = typeof $ === 'function' ? $('boardColFilterPopover') : null;
 if (!pop) return;
 if (boardColFilterUiState.open && boardColFilterUiState.kind === kind) {
  closeBoardColFilterPopover(true);
  return;
 }
 closeBoardChallengePopover(false);
 boardColFilterUiState.open = true;
 boardColFilterUiState.kind = kind;
 boardColFilterUiState.anchorEl = anchorEl || null;
 boardColFilterUiState.searchQuery = '';
 pop.hidden = false;
 renderBoardColFilterPopoverBody();
 positionBoardAnchoredPopover(pop, anchorEl);
 const focusTarget = kind === 'assignees'
  ? (typeof $ === 'function' ? $('boardColFilterSearch') : null)
  : pop.querySelector('input[type="checkbox"]');
 if (focusTarget && typeof focusTarget.focus === 'function') {
  if (typeof requestAnimationFrame === 'function') requestAnimationFrame(() => { try { focusTarget.focus(); } catch {} });
  else try { focusTarget.focus(); } catch {}
 }
}
function closeBoardColFilterPopover(restoreFocus = false) {
 const pop = typeof $ === 'function' ? $('boardColFilterPopover') : null;
 const prevKind = boardColFilterUiState.kind;
 const prevAnchor = boardColFilterUiState.anchorEl;
 boardColFilterUiState.open = false;
 boardColFilterUiState.kind = '';
 boardColFilterUiState.anchorEl = null;
 boardColFilterUiState.searchQuery = '';
 if (pop) pop.hidden = true;
 syncBoardColFilterTriggerStates();
 if (restoreFocus) {
  let target = prevAnchor && prevAnchor.isConnected ? prevAnchor : null;
  if (!target && prevKind && typeof document !== 'undefined' && typeof document.querySelector === 'function') {
   target = document.querySelector('#boardListTable .board-col-filter-btn[data-col-filter="' + prevKind + '"]')
    || document.querySelector('#boardToolbarAssigneeFilterBtn[data-col-filter="' + prevKind + '"]');
  }
  if (target && typeof target.focus === 'function') {
   try { target.focus(); } catch {}
  }
 }
}

// --- #20 Inline Row Quick Challenge / Nudge Action ---
function isTaskRecentlyChallenged(taskId) {
 const ts = boardRecentlyChallengedAt.get(Number(taskId));
 if (!ts) return false;
 if (Date.now() - ts > 3000) {
  boardRecentlyChallengedAt.delete(Number(taskId));
  return false;
 }
 return true;
}
function createBoardRowChallengeCell(tk, peerById) {
 const td = document.createElement('td');
 td.className = 'board-list-act-cell';
 const assignees = Array.isArray(tk && tk.assignees) ? tk.assignees.filter(Boolean) : [];
 const statusVal = String((tk && tk.status) || 'queued').toLowerCase();
 if (!assignees.length || statusVal === 'done') return td;
 const tid = Number(tk.id);
 const sent = isTaskRecentlyChallenged(tid);
 const btn = el('button', 'board-row-challenge-btn' + (sent ? ' is-sent' : ''));
 btn.type = 'button';
 btn.dataset.taskId = String(tid);
 btn.setAttribute('aria-haspopup', 'dialog');
 btn.setAttribute('aria-controls', 'boardChallengePopover');
 btn.setAttribute('aria-expanded', String(Boolean(boardChallengeUiState.open && boardChallengeUiState.taskId === tid)));
 btn.setAttribute('aria-label', boardListFilterT('담당 봇에게 바로 챌린지 보내기', 'Send quick challenge to assigned bot'));
 btn.title = boardListFilterT('담당 봇에게 바로 챌린지 보내기', 'Quick nudge to assigned bot');
 btn.textContent = sent ? boardListFilterT('전송됨 ✓', 'Sent ✓') : boardListFilterT('챌린지', 'Challenge');
 btn.addEventListener('click', ev => {
  ev.stopPropagation();
  openBoardChallengePopover(tk, btn, peerById);
 });
 td.append(btn);
 return td;
}
function syncBoardChallengeTriggerStates() {
 if (typeof document === 'undefined' || typeof document.querySelectorAll !== 'function') return;
 for (const btn of document.querySelectorAll('.board-row-challenge-btn[data-task-id]')) {
  const tid = Number(btn.dataset.taskId);
  const expanded = Boolean(boardChallengeUiState.open && boardChallengeUiState.taskId === tid);
  btn.setAttribute('aria-expanded', String(expanded));
 }
}
function setBoardChallengeStatus(msg, isError = false) {
 const st = typeof $ === 'function' ? $('boardChallengeStatus') : null;
 if (!st) return;
 st.textContent = String(msg || '');
 st.hidden = !msg;
 st.classList.toggle('is-error', Boolean(isError));
 st.classList.toggle('is-ok', Boolean(msg && !isError));
}
function openBoardChallengePopover(task, anchorEl) {
 const pop = typeof $ === 'function' ? $('boardChallengePopover') : null;
 if (!pop || !task) return;
 const tid = Number(task.id);
 if (boardChallengeUiState.open && boardChallengeUiState.taskId === tid) {
  closeBoardChallengePopover(true);
  return;
 }
 closeBoardColFilterPopover(false);
 if (boardChallengeUiState.closeTimer) {
  clearTimeout(boardChallengeUiState.closeTimer);
  boardChallengeUiState.closeTimer = null;
 }
 boardChallengeUiState.open = true;
 boardChallengeUiState.taskId = tid;
 boardChallengeUiState.anchorEl = anchorEl || null;
 boardChallengeUiState.sending = false;

 const titleEl = $('boardChallengeTitle');
 const targetsEl = $('boardChallengeTargets');
 const presetsEl = $('boardChallengePresets');
 const inputEl = $('boardChallengeInput');
 const sendBtn = $('boardChallengeSendBtn');
 const assignees = Array.isArray(task.assignees) ? task.assignees.filter(Boolean) : [];
 const targetNames = assignees.map(aid => (typeof boardAssigneeLabel === 'function' ? boardAssigneeLabel(aid) : String(aid)));

 if (titleEl) {
  titleEl.textContent = boardListFilterT('업무 #' + tid + ' 빠른 챌린지', 'Quick challenge #' + tid);
 }
 if (targetsEl) {
  targetsEl.textContent = targetNames.length
   ? boardListFilterT('대상: ' + targetNames.join(', '), 'To: ' + targetNames.join(', '))
   : '';
 }
 if (presetsEl) {
  presetsEl.replaceChildren();
  for (const preset of BOARD_CHALLENGE_PRESETS) {
   const label = boardListFilterT(preset.ko, preset.en);
   const pbtn = el('button', 'bch-preset-btn', label);
   pbtn.type = 'button';
   pbtn.dataset.presetId = preset.id;
   pbtn.addEventListener('click', () => { void sendBoardRowChallenge(task, label); });
   presetsEl.append(pbtn);
  }
 }
 if (inputEl) {
  inputEl.value = '';
  inputEl.disabled = false;
  inputEl.placeholder = boardListFilterT('직접 메시지 입력…', 'Write a quick nudge…');
  inputEl.setAttribute('aria-label', boardListFilterT('챌린지 메시지 입력', 'Challenge message'));
 }
 if (sendBtn) {
  sendBtn.disabled = false;
  sendBtn.textContent = boardListFilterT('전송', 'Send');
 }
 setBoardChallengeStatus('', false);
 pop.hidden = false;
 positionBoardAnchoredPopover(pop, anchorEl);
 syncBoardChallengeTriggerStates();
 if (inputEl && typeof inputEl.focus === 'function') {
  if (typeof requestAnimationFrame === 'function') requestAnimationFrame(() => { try { inputEl.focus(); } catch {} });
  else try { inputEl.focus(); } catch {}
 }
}
function closeBoardChallengePopover(restoreFocus = false) {
 const pop = typeof $ === 'function' ? $('boardChallengePopover') : null;
 const prevTid = boardChallengeUiState.taskId;
 const prevAnchor = boardChallengeUiState.anchorEl;
 if (boardChallengeUiState.closeTimer) {
  clearTimeout(boardChallengeUiState.closeTimer);
  boardChallengeUiState.closeTimer = null;
 }
 boardChallengeUiState.open = false;
 boardChallengeUiState.taskId = null;
 boardChallengeUiState.anchorEl = null;
 boardChallengeUiState.sending = false;
 if (pop) pop.hidden = true;
 syncBoardChallengeTriggerStates();
 if (restoreFocus) {
  let target = prevAnchor && prevAnchor.isConnected ? prevAnchor : null;
  if (!target && prevTid != null && typeof document !== 'undefined' && typeof document.querySelector === 'function') {
   target = document.querySelector('.board-row-challenge-btn[data-task-id="' + prevTid + '"]');
  }
  if (target && typeof target.focus === 'function') {
   try { target.focus(); } catch {}
  }
 }
}
async function sendBoardRowChallenge(task, rawText) {
 if (!task || boardChallengeUiState.sending) return false;
 const tid = Number(task.id);
 const msgText = String(rawText || '').trim();
 const inputEl = typeof $ === 'function' ? $('boardChallengeInput') : null;
 const sendBtn = typeof $ === 'function' ? $('boardChallengeSendBtn') : null;
 const presetsEl = typeof $ === 'function' ? $('boardChallengePresets') : null;
 if (!msgText) {
  if (inputEl && typeof inputEl.focus === 'function') inputEl.focus();
  return false;
 }
 boardChallengeUiState.sending = true;
 if (inputEl) inputEl.disabled = true;
 if (sendBtn) sendBtn.disabled = true;
 if (presetsEl) {
  for (const b of presetsEl.querySelectorAll('button')) b.disabled = true;
 }
 setBoardChallengeStatus(boardListFilterT('전송 중…', 'Sending…'), false);
 try {
  const me = typeof mePeer === 'function' ? mePeer() : null;
  const payload = { text: msgText, ...(me && me.id ? { from_id: me.id } : {}) };
  await api('/api/tasks/' + tid + '/followup', {
   method: 'POST',
   body: JSON.stringify(payload),
  });
  boardRecentlyChallengedAt.set(tid, Date.now());
  if (inputEl) inputEl.value = '';
  setBoardChallengeStatus(boardListFilterT('전송됨', 'Sent'), false);
  const rowBtn = typeof document !== 'undefined' && typeof document.querySelector === 'function'
   ? document.querySelector('.board-row-challenge-btn[data-task-id="' + tid + '"]')
   : null;
  if (rowBtn) {
   rowBtn.classList.add('is-sent');
   rowBtn.textContent = boardListFilterT('전송됨 ✓', 'Sent ✓');
  }
  if (typeof showToast === 'function') {
   showToast(boardListFilterT('업무 #' + tid + ' 챌린지 전송됨', 'Challenge sent for task #' + tid), 'success');
  }
  if (typeof setTimeout === 'function') {
   boardChallengeUiState.closeTimer = setTimeout(() => {
    closeBoardChallengePopover(false);
   }, 650);
   setTimeout(() => {
    if (boardRecentlyChallengedAt.has(tid) && Date.now() - boardRecentlyChallengedAt.get(tid) >= 2800) {
     boardRecentlyChallengedAt.delete(tid);
     const btn = typeof document !== 'undefined' && typeof document.querySelector === 'function'
      ? document.querySelector('.board-row-challenge-btn[data-task-id="' + tid + '"]')
      : null;
     if (btn) {
      btn.classList.remove('is-sent');
      btn.textContent = boardListFilterT('챌린지', 'Challenge');
     }
    }
   }, 3000);
  }
  if (typeof refresh === 'function') void refresh();
  return true;
 } catch (err) {
  setBoardChallengeStatus((err && err.message) ? err.message : boardListFilterT('전송 실패', 'Failed to send'), true);
  return false;
 } finally {
  boardChallengeUiState.sending = false;
  if (inputEl) inputEl.disabled = false;
  if (sendBtn) sendBtn.disabled = false;
  if (presetsEl) {
   for (const b of presetsEl.querySelectorAll('button')) b.disabled = false;
  }
 }
}

// --- Event wiring for Column Filter & Inline Challenge Popovers ---
if (typeof $ === 'function') {
 if ($('boardColFilterCloseBtn')) {
  $('boardColFilterCloseBtn').addEventListener('click', () => closeBoardColFilterPopover(true));
 }
 if ($('boardColFilterDoneBtn')) {
  $('boardColFilterDoneBtn').addEventListener('click', () => closeBoardColFilterPopover(true));
 }
 if ($('boardColFilterClearBtn')) {
  $('boardColFilterClearBtn').addEventListener('click', () => {
   if (!boardColFilterUiState.kind) return;
   clearBoardListColumnFilters(boardColFilterUiState.kind);
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('board');
   if (typeof renderBoard === 'function') renderBoard();
   renderBoardColFilterPopoverBody();
  });
 }
 if ($('boardColFilterSelectAllBtn')) {
  $('boardColFilterSelectAllBtn').addEventListener('click', () => {
   if (boardColFilterUiState.kind !== 'assignees') return;
   const allTasks = typeof boardTasks === 'function' ? boardTasks() : [];
   const q = String(boardColFilterUiState.searchQuery || '').trim().toLowerCase();
   const catalog = boardColFilterBotCatalog(allTasks);
   const matched = q ? catalog.filter(item => (item.label + ' ' + item.id).toLowerCase().includes(q)) : catalog;
   if (typeof boardAssigneeFilter !== 'undefined') boardAssigneeFilter = '';
   if (typeof boardUnassignedOnly !== 'undefined') boardUnassignedOnly = false;
   for (const bot of matched) boardListColumnFilters.assignees.add(bot.id);
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('board');
   if (typeof renderBoard === 'function') renderBoard();
   renderBoardColFilterPopoverBody();
  });
 }
 if ($('boardColFilterSearch')) {
  $('boardColFilterSearch').addEventListener('input', () => {
   boardColFilterUiState.searchQuery = $('boardColFilterSearch').value;
   renderBoardColFilterPopoverBody();
  });
 }
 if ($('boardColFilterPopover')) {
  $('boardColFilterPopover').addEventListener('keydown', ev => {
   if (ev.key === 'Escape') {
    ev.preventDefault();
    ev.stopPropagation();
    closeBoardColFilterPopover(true);
   }
  });
 }
 if ($('boardChallengeCloseBtn')) {
  $('boardChallengeCloseBtn').addEventListener('click', () => closeBoardChallengePopover(true));
 }
 if ($('boardChallengeForm')) {
  $('boardChallengeForm').addEventListener('submit', ev => {
   ev.preventDefault();
   const tid = boardChallengeUiState.taskId;
   const allTasks = typeof boardTasks === 'function' ? boardTasks() : [];
   const tk = allTasks.find(x => Number(x.id) === Number(tid));
   const inp = $('boardChallengeInput');
   if (tk && inp) void sendBoardRowChallenge(tk, inp.value);
  });
 }
 if ($('boardChallengePopover')) {
  $('boardChallengePopover').addEventListener('keydown', ev => {
   if (ev.key === 'Escape') {
    ev.preventDefault();
    ev.stopPropagation();
    closeBoardChallengePopover(true);
   }
  });
 }
}
if (typeof document !== 'undefined' && typeof document.addEventListener === 'function') {
 document.addEventListener('click', ev => {
  const target = ev && ev.target;
  if (boardColFilterUiState.open) {
   const pop = typeof $ === 'function' ? $('boardColFilterPopover') : null;
   const onTrigger = target && typeof target.closest === 'function' && target.closest('.board-col-filter-btn, #boardToolbarAssigneeFilterBtn');
   if (pop && !pop.contains(target) && !onTrigger) closeBoardColFilterPopover(false);
  }
  if (boardChallengeUiState.open) {
   const pop = typeof $ === 'function' ? $('boardChallengePopover') : null;
   const onTrigger = target && typeof target.closest === 'function' && target.closest('.board-row-challenge-btn');
   if (pop && !pop.contains(target) && !onTrigger) closeBoardChallengePopover(false);
  }
 });
}

// --- Issue #470 Phase 2: Task Detail 2-tier linkage (Topic Room + WorkingPlan steps + bot_schedules) ---
const taskInspectorRoomSchedCache = {
 byRoomId: new Map(),
 loadedRooms: new Set(),
 inFlight: new Set(),
};

function normalizeWorkingPlanStepStatus(rawStatus) {
 const st = String(rawStatus == null ? '' : rawStatus).trim().toLowerCase();
 if (st === 'completed' || st === 'done' || st === 'ok' || st === 'succeeded' || st === 'success') return 'done';
 if (st === 'in_progress' || st === 'running' || st === 'active' || st === 'working' || st === 'doing') return 'in_progress';
 if (st === 'waiting' || st === 'blocked' || st === 'review' || st === 'hold' || st === 'paused') return 'waiting';
 return 'pending';
}

function workingPlanStepStatusMeta(status) {
 const norm = normalizeWorkingPlanStepStatus(status);
 if (norm === 'done') return { status: 'done', icon: '✓', label: t('완료', 'Done'), cls: 'st-done' };
 if (norm === 'in_progress') return { status: 'in_progress', icon: '●', label: t('진행 중', 'In progress'), cls: 'st-in-progress' };
 if (norm === 'waiting') return { status: 'waiting', icon: '◷', label: t('대기', 'Waiting'), cls: 'st-waiting' };
 return { status: 'pending', icon: '○', label: t('예정', 'Pending'), cls: 'st-pending' };
}

function scheduleLinkageStatusMeta(rawStatus) {
 const st = String(rawStatus == null ? '' : rawStatus).trim().toLowerCase();
 if (st === 'done' || st === 'completed') return { label: t('완료', 'Done'), cls: 'st-done' };
 if (st === 'in_progress' || st === 'running') return { label: t('진행 중', 'In progress'), cls: 'st-running' };
 if (st === 'hold') return { label: t('보류', 'On hold'), cls: 'st-wait' };
 if (st === 'deferred') return { label: t('이연', 'Deferred'), cls: 'st-wait' };
 if (st === 'cancelled' || st === 'canceled') return { label: t('취소', 'Cancelled'), cls: 'st-error' };
 if (st === 'missed' || st === 'failed' || st === 'error') return { label: t('누락', 'Missed'), cls: 'st-error' };
 return { label: t('예정', 'Pending'), cls: 'st-pending' };
}

function formatScheduleKstLocal(iso) {
 const raw = String(iso == null ? '' : iso).trim();
 if (!raw) return '';
 const d = new Date(raw);
 if (!Number.isFinite(d.getTime())) {
  if (typeof localHourMinute === 'function') return localHourMinute(raw) || raw;
  return raw;
 }
 let tz = 'Asia/Seoul';
 try {
  const st = typeof getScheduleState === 'function' ? getScheduleState() : null;
  if (st && st.timezone) tz = String(st.timezone);
 } catch {}
 const locale = (typeof lang !== 'undefined' && lang === 'en') ? 'en-US' : 'ko-KR';
 try {
  return d.toLocaleString(locale, {
   timeZone: tz,
   month: '2-digit',
   day: '2-digit',
   hour: '2-digit',
   minute: '2-digit',
   hour12: false,
  });
 } catch {
  if (typeof localHourMinute === 'function') return localHourMinute(raw) || raw;
  return raw;
 }
}

function extractNormalizedPlanSteps(rawSteps) {
 if (!Array.isArray(rawSteps) || !rawSteps.length) return [];
 const out = [];
 for (let i = 0; i < rawSteps.length; i += 1) {
  const item = rawSteps[i];
  if (!item || typeof item !== 'object') continue;
  const title = String(
   item.content != null ? item.content
    : (item.title != null ? item.title
    : (item.label != null ? item.label
    : (item.name != null ? item.name : '')))
  ).trim();
  if (!title) continue;
  const status = normalizeWorkingPlanStepStatus(item.status || item.state);
  const assignee = String(item.owner_bot_id || item.assignee || item.owner || item.bot_id || '').trim();
  const detail = String(item.evidence || item.detail || item.summary || '').trim();
  out.push({
   number: out.length + 1,
   title,
   status,
   assignee,
   detail,
  });
 }
 return out;
}

function collectTaskWorkingPlanSteps(tk, extraSources = null) {
 const empty = { steps: [], doneCount: 0, totalCount: 0, goal: '', phase: '' };
 if (!tk || typeof tk !== 'object') return empty;
 const wrap = (steps, goal = '', phase = '') => {
  if (!steps.length) return empty;
  let doneCount = 0;
  for (const s of steps) {
   if (s.status === 'done') doneCount += 1;
  }
  return {
   steps,
   doneCount,
   totalCount: steps.length,
   goal: String(goal || '').trim(),
   phase: String(phase || '').trim(),
  };
 };

 // 1. Direct working_plan / workingPlan on task
 const wp = (tk.working_plan && typeof tk.working_plan === 'object')
  ? tk.working_plan
  : ((tk.workingPlan && typeof tk.workingPlan === 'object') ? tk.workingPlan : null);
 if (wp) {
  const rawList = Array.isArray(wp) ? wp : (Array.isArray(wp.steps) ? wp.steps : []);
  const steps = extractNormalizedPlanSteps(rawList);
  if (steps.length) return wrap(steps, wp.goal, wp.phase);
 }

 // 2. Explicit steps array on task
 if (Array.isArray(tk.steps) && tk.steps.length) {
  const steps = extractNormalizedPlanSteps(tk.steps);
  if (steps.length) return wrap(steps, tk.title, '');
 }

 const tid = Number(tk.id);
 const taskRoom = Number.isInteger(tid) && tid > 0 ? ('task:' + tid) : '';
 const rid = String(tk.room_id || '').trim();
 const srcMsgId = Number(tk.source_message_id) || 0;
 const latestMsgId = Number(tk.latest_message_id) || 0;

 // 3. Matched HubBot job card (explicit linkage only; never unrelated cards)
 const cards = (extraSources && Array.isArray(extraSources.jobCards))
  ? extraSources.jobCards
  : (typeof jobCardState !== 'undefined' && jobCardState && Array.isArray(jobCardState.cards) ? jobCardState.cards : []);
 for (const card of cards) {
  if (!card || !Array.isArray(card.steps) || !card.steps.length) continue;
  const cardTid = Number(card.task_id != null ? card.task_id : card.taskId) || 0;
  const cardReq = Number(card.requestMessageId != null ? card.requestMessageId : card.request_message_id) || 0;
  const cardRep = Number(card.replyMessageId != null ? card.replyMessageId : card.reply_message_id) || 0;
  const cardRoom = String(card.roomId != null ? card.roomId : (card.room_id || '')).trim();
  const matched = Boolean(
   (Number.isInteger(tid) && tid > 0 && cardTid === tid)
   || (srcMsgId > 0 && cardReq === srcMsgId)
   || (latestMsgId > 0 && cardRep === latestMsgId)
   || (taskRoom && cardRoom === taskRoom)
  );
  if (!matched) continue;
  const steps = extractNormalizedPlanSteps(card.steps);
  if (steps.length) return wrap(steps, card.title || tk.title, card.status || '');
 }

 // 4. Matched server inspector snapshot (if present)
 const snap = (extraSources && extraSources.inspectorSnapshot)
  ? extraSources.inspectorSnapshot
  : (typeof botPanelState !== 'undefined' && botPanelState && botPanelState.serverSnapshot ? botPanelState.serverSnapshot : null);
 if (snap && typeof snap === 'object') {
  const snapWp = (snap.working_plan && typeof snap.working_plan === 'object')
   ? snap.working_plan
   : ((snap.workingPlan && typeof snap.workingPlan === 'object') ? snap.workingPlan : null);
  if (snapWp) {
   const scope = String(snapWp.scope_key || snapWp.room_id || '').trim();
   if ((taskRoom && scope === taskRoom) || (rid && scope === rid)) {
    const steps = extractNormalizedPlanSteps(Array.isArray(snapWp.steps) ? snapWp.steps : []);
    if (steps.length) return wrap(steps, snapWp.goal, snapWp.phase);
   }
  }
  const snapTasks = Array.isArray(snap.tasks) ? snap.tasks : [];
  for (const st of snapTasks) {
   if (!st || Number(st.id) !== tid) continue;
   const stWp = st.working_plan || st.workingPlan;
   const raw = stWp && Array.isArray(stWp.steps) ? stWp.steps : (Array.isArray(st.steps) ? st.steps : []);
   const steps = extractNormalizedPlanSteps(raw);
   if (steps.length) return wrap(steps, stWp && stWp.goal, stWp && stWp.phase);
  }
 }

 return empty;
}

function taskLinkageScheduleDedupKey(row) {
 if (!row || typeof row !== 'object') return '';
 if (row.id != null && String(row.id).trim() !== '') return 'id:' + String(row.id).trim();
 if (row.occurrence_key) return 'occ:' + String(row.occurrence_key).trim();
 return [String(row.series_id || ''), String(row.task_id || ''), String(row.scheduled_at || ''), String(row.bot_id || ''), String(row.title || '')].join('|');
}

function collectTaskLinkedSchedules(tk, extraRows = null) {
 if (!tk || typeof tk !== 'object') return [];
 const tid = Number(tk.id);
 if (!Number.isInteger(tid) || tid <= 0) return [];
 const rid = String(tk.room_id || '').trim();
 const pool = [];
 try {
  const byId = typeof boardLinkedSchedulesByTaskId === 'function' ? boardLinkedSchedulesByTaskId() : null;
  if (byId instanceof Map && Array.isArray(byId.get(tid))) pool.push(...byId.get(tid));
 } catch {}
 try {
  const st = typeof getScheduleState === 'function' ? getScheduleState() : null;
  if (st && Array.isArray(st.schedules)) pool.push(...st.schedules);
 } catch {}
 try {
  if (typeof botPanelScheduleCache !== 'undefined' && botPanelScheduleCache && Array.isArray(botPanelScheduleCache.rows)) {
   pool.push(...botPanelScheduleCache.rows);
  }
 } catch {}
 if (Array.isArray(tk.linked_schedules)) {
  pool.push(...tk.linked_schedules);
 }
 if (tk.next_schedule && typeof tk.next_schedule === 'object') {
  pool.push({ ...tk.next_schedule, task_id: tid });
 }
 if (rid && taskInspectorRoomSchedCache.byRoomId.has(rid)) {
  pool.push(...taskInspectorRoomSchedCache.byRoomId.get(rid));
 }
 if (Array.isArray(extraRows)) pool.push(...extraRows);
 const seen = new Set();
 const out = [];
 for (const row of pool) {
  if (!row || typeof row !== 'object') continue;
  if (Number(row.task_id) !== tid) continue;
  const key = taskLinkageScheduleDedupKey(row);
  if (key && seen.has(key)) continue;
  if (key) seen.add(key);
  out.push(row);
 }
 out.sort((a, b) => {
  const ta = Date.parse(a.scheduled_at || '') || 0;
  const tb = Date.parse(b.scheduled_at || '') || 0;
  if (ta !== tb) return ta - tb;
  return (Number(a.id) || 0) - (Number(b.id) || 0);
 });
 return out;
}

async function ensureTaskInspectorRoomSchedules(roomId, taskId) {
 const rid = String(roomId || '').trim();
 if (!rid || typeof api !== 'function') return;
 if (taskInspectorRoomSchedCache.loadedRooms.has(rid) || taskInspectorRoomSchedCache.inFlight.has(rid)) return;
 taskInspectorRoomSchedCache.inFlight.add(rid);
 try {
  const resp = await api('/api/schedules?room_id=' + encodeURIComponent(rid) + '&limit=200');
  if (resp && resp.ok !== false && Array.isArray(resp.schedules)) {
   taskInspectorRoomSchedCache.byRoomId.set(rid, resp.schedules);
   taskInspectorRoomSchedCache.loadedRooms.add(rid);
   if (typeof inspectorTaskId !== 'undefined' && Number(inspectorTaskId) === Number(taskId) && typeof renderTaskInspectorIfOpen === 'function') {
    renderTaskInspectorIfOpen();
   }
  }
 } catch {
  // Fail soft to local state.schedules / taskScheduleIndex.
 } finally {
  taskInspectorRoomSchedCache.inFlight.delete(rid);
 }
}

function jumpFromTaskInspectorToSchedule(scd, triggerEl = null) {
 if (!scd || typeof scd !== 'object') return;
 if (typeof closeTaskInspector === 'function') closeTaskInspector(false);
 if (typeof openTaskScheduleFromChip === 'function') {
  openTaskScheduleFromChip(scd, triggerEl);
  return;
 }
 if (scd.id != null && typeof openSchedLedgerSchedule === 'function') {
  void openSchedLedgerSchedule(scd.id, triggerEl);
  return;
 }
 if (typeof setScheduleMode === 'function') setScheduleMode(true);
 if (typeof openScheduleInspector === 'function') openScheduleInspector(scd, triggerEl);
}

function jumpFromTaskInspectorToRoom(tk) {
 const rid = String((tk && tk.room_id) || '').trim();
 if (!rid) return;
 if (typeof closeTaskInspector === 'function') closeTaskInspector(false);
 if (typeof openMessengerRoom === 'function') openMessengerRoom(rid, { explicitJump: true });
}

function resolveTaskRoomDisplayName(roomId) {
 const rid = String(roomId || '').trim();
 if (!rid) return '';
 try {
  const cfg = typeof roomConfig === 'function' ? roomConfig(rid) : null;
  if (cfg && String(cfg.name || '').trim()) return String(cfg.name).trim();
 } catch {}
 return rid;
}

function renderTaskInspectorLinkage(tk) {
 if (!tk || typeof tk !== 'object' || typeof $ !== 'function') return;

 // 1. Owning Topic Room link OR Room-less Evidence Priority Strip (Issue #550; NEVER force-create task:* room!)
 const roomRow = $('taskInspectorRoomRow');
 if (roomRow) {
  const rid = String(tk.room_id || '').trim();
  const linkedForEv = collectTaskLinkedSchedules(tk);
  const updatesList = Array.isArray(tk.updates) ? tk.updates : [];
  const latestMsgId = Number(tk.latest_message_id) || 0;
  const sourceMsgId = Number(tk.source_message_id) || 0;
  const latestMsgRoom = String(tk.latest_message_room_id || '').trim();
  const sourceMsgRoom = String(tk.source_message_room_id || '').trim();
  const bestMsgId = (latestMsgId && latestMsgRoom) ? latestMsgId : ((sourceMsgId && sourceMsgRoom) ? sourceMsgId : 0);
  const bestMsgRoom = (latestMsgId && latestMsgRoom) ? latestMsgRoom : ((sourceMsgId && sourceMsgRoom) ? sourceMsgRoom : '');
  const bestMsgPreview = (latestMsgId && latestMsgRoom) ? String(tk.latest_message_preview || '') : String(tk.source_message_preview || '');
  const assigneeStatuses = Array.isArray(tk.assignee_statuses) && tk.assignee_statuses.length
   ? tk.assignee_statuses
   : (Array.isArray(tk.assignees) ? tk.assignees : []).map(aid => {
     const pList = typeof peers === 'function' ? peers() : [];
     const found = pList.find(x => x && x.id === aid);
     return {
      id: aid,
      label: found ? (found.alias || found.id) : (typeof displayName === 'function' ? displayName(aid) : aid),
      status: found ? (found.status || 'offline') : 'offline',
     };
    });

  roomRow.replaceChildren();
  if (rid) {
   roomRow.hidden = false;
   const roomName = resolveTaskRoomDisplayName(rid);
   const btn = el('button', 'ti-room-link');
   btn.type = 'button';
   btn.id = 'taskInspectorRoomLink';
   const lblPrefix = t('소속 주제방', 'Topic Room');
   btn.setAttribute('aria-label', lblPrefix + ': ' + roomName + ' (' + t('이동', 'Open room') + ')');
   btn.append(
    el('span', 'ti-room-link-kicker', lblPrefix),
    el('span', 'ti-room-link-name', roomName)
   );
   if (roomName !== rid) {
    btn.append(el('span', 'ti-room-link-id', rid));
   }
   btn.append(el('span', 'ti-room-link-go', t('열기', 'Open') + ' ->'));
   btn.addEventListener('click', () => jumpFromTaskInspectorToRoom(tk));
   roomRow.append(btn);
  } else {
   const hasAnyEvidence = Boolean(linkedForEv.length > 0 || bestMsgId > 0 || updatesList.length > 0 || String(tk.latest_update || '').trim());
   roomRow.hidden = false;
   if (!hasAnyEvidence) {
    const emptyEv = el('div', 'form-note ti-empty-evidence', t('연결된 대화방·일정·원본 메시지가 없습니다 (근거 없음)', 'No linked room, schedule, or source message (no evidence).'));
    emptyEv.dataset.tiEmptyEvidence = '1';
    roomRow.append(emptyEv);
   } else {
    const evWrap = el('div', 'ti-evidence-priority');
    evWrap.dataset.tiRoomlessEvidence = '1';
    if (bestMsgId > 0 && bestMsgRoom) {
     const msgBtn = el('button', 'ti-room-link');
     msgBtn.type = 'button';
     msgBtn.dataset.tiJumpMsgId = String(bestMsgId);
     msgBtn.dataset.tiJumpMsgRoom = bestMsgRoom;
     msgBtn.append(
      el('span', 'ti-room-link-kicker', latestMsgId && latestMsgRoom ? t('최신 메시지 #' + bestMsgId, 'Latest Msg #' + bestMsgId) : t('원본 메시지 #' + bestMsgId, 'Source Msg #' + bestMsgId)),
      el('span', 'ti-room-link-name', bestMsgPreview || resolveTaskRoomDisplayName(bestMsgRoom)),
      el('span', 'ti-room-link-go', t('바로가기', 'Jump') + ' ->'),
     );
     msgBtn.addEventListener('click', () => {
      if (typeof closeTaskInspector === 'function') closeTaskInspector(false);
      if (typeof execOpenRoomAtMessageSafe === 'function') execOpenRoomAtMessageSafe(bestMsgRoom, bestMsgId);
      else if (typeof openMessengerRoom === 'function') openMessengerRoom(bestMsgRoom, { explicitJump: true, focusMessageId: bestMsgId });
     });
     evWrap.append(msgBtn);
    }
    if (assigneeStatuses.length) {
     const botLine = el('div', 'form-note ti-assignee-status-line');
     botLine.dataset.tiAssigneeStatuses = '1';
     const parts = assigneeStatuses.map(a => a.label + ' (' + (a.status === 'online' ? t('온라인', 'Online') : t('오프라인', 'Offline')) + ')');
     botLine.textContent = t('담당 봇 상태: ', 'Assignees: ') + parts.join(' · ') + (linkedForEv.length ? t(' · 연결 일정 ' + linkedForEv.length + '건 아래 확인', ' · ' + linkedForEv.length + ' linked schedules below') : '');
     evWrap.append(botLine);
    }
    roomRow.append(evWrap);
   }
  }
 }

 // 2. Linked WorkingPlan steps (hidden cleanly when no plan exists; zero fake steps)
 const planSec = $('taskInspectorPlanSection');
 const planLbl = $('taskInspectorPlanLbl');
 const planBadge = $('taskInspectorPlanBadge');
 const planTrack = $('taskInspectorPlanTrack');
 const planFill = $('taskInspectorPlanFill');
 const planList = $('taskInspectorPlanList');
 if (planSec && planList) {
  const plan = collectTaskWorkingPlanSteps(tk);
  if (!plan.totalCount) {
   planSec.hidden = true;
   planList.replaceChildren();
  } else {
   planSec.hidden = false;
   planSec.setAttribute('aria-label', t('실행 계획 단계', 'Working Plan Steps'));
   if (planLbl) {
    const lblSpan = planLbl.querySelector('.kub-lbl');
    if (lblSpan) lblSpan.textContent = t('실행 계획 단계', 'Working Plan Steps');
    else planLbl.textContent = t('실행 계획 단계', 'Working Plan Steps');
   }
   const isComplete = plan.doneCount === plan.totalCount && plan.totalCount > 0;
   if (planBadge) {
    planBadge.textContent = t(plan.doneCount + '/' + plan.totalCount + ' 완료', plan.doneCount + '/' + plan.totalCount + ' done');
    planBadge.classList.toggle('is-complete', isComplete);
   }
   if (planTrack && planFill) {
    planTrack.hidden = false;
    const ratio = plan.totalCount > 0 ? Math.max(0, Math.min(1, plan.doneCount / plan.totalCount)) : 0;
    planFill.style.transform = 'scaleX(' + ratio.toFixed(4) + ')';
    planFill.classList.toggle('is-complete', isComplete);
   }
   planList.replaceChildren();
   for (const step of plan.steps) {
    const meta = workingPlanStepStatusMeta(step.status);
    const li = el('li', 'ti-plan-step ' + meta.cls);
    const numEl = el('span', 'ti-plan-step-num', String(step.number));
    const icoEl = el('span', 'ti-plan-step-ico ' + meta.cls, meta.icon);
    icoEl.setAttribute('aria-label', meta.label);
    icoEl.title = meta.label;
    const main = el('div', 'ti-plan-step-main');
    const head = el('div', 'ti-plan-step-head');
    head.append(el('span', 'ti-plan-step-title', step.title));
    if (step.assignee) {
     const botName = typeof displayName === 'function' ? displayName(step.assignee) : step.assignee;
     head.append(el('span', 'ti-plan-step-assignee', botName));
    }
    main.append(head);
    if (step.detail) {
     main.append(el('div', 'ti-plan-step-detail', step.detail));
    }
    li.append(numEl, icoEl, main);
    planList.append(li);
   }
  }
 }

 // 3. Linked bot_schedules for this task
 const schedSec = $('taskInspectorSchedulesSection');
 const schedLbl = $('taskInspectorSchedulesLbl');
 const schedBadge = $('taskInspectorSchedulesBadge');
 const schedList = $('taskInspectorSchedulesList');
 if (schedSec && schedList) {
  schedSec.setAttribute('aria-label', t('연결된 예약 일정', 'Linked Schedules'));
  if (schedLbl) {
   const lblSpan = schedLbl.querySelector('.kub-lbl');
   if (lblSpan) lblSpan.textContent = t('연결된 예약 일정', 'Linked Schedules');
   else schedLbl.textContent = t('연결된 예약 일정', 'Linked Schedules');
  }
  const linked = collectTaskLinkedSchedules(tk);
  if (schedBadge) schedBadge.textContent = String(linked.length);
  schedList.replaceChildren();
  if (!linked.length) {
   const emptyWrap = el('div', 'ti-sched-empty-wrap');
   emptyWrap.append(el('p', 'form-note ti-sched-empty', t('연결된 예약 일정이 없습니다.', 'No linked schedules yet.')));
   if (typeof openTaskScheduleCreateFromChip === 'function') {
    const addBtn = el('button', 'ti-sched-add-btn', t('+ 일정 예약', '+ Schedule'));
    addBtn.type = 'button';
    addBtn.setAttribute('aria-label', t('이 업무에 새 예약 일정 추가', 'Add a new schedule for this task'));
    addBtn.addEventListener('click', () => {
     if (typeof closeTaskInspector === 'function') closeTaskInspector(false);
     openTaskScheduleCreateFromChip(tk);
    });
    emptyWrap.append(addBtn);
   }
   schedList.append(emptyWrap);
  } else {
   for (const scd of linked) {
    const stMeta = scheduleLinkageStatusMeta(scd.status);
    const timeStr = formatScheduleKstLocal(scd.scheduled_at);
    const botId = String(scd.bot_id || '').trim();
    const botName = String(scd.bot_alias || '').trim() || (botId && typeof displayName === 'function' ? displayName(botId) : botId);
    const row = el('button', 'ti-sched-row');
    row.type = 'button';
    row.dataset.scheduleId = String(scd.id);
    const titleTxt = String(scd.title || ('#' + scd.id)).trim();
    row.setAttribute('aria-label', t('예약 일정 ' + titleTxt + ' 열기', 'Open schedule ' + titleTxt));
    const pill = el('span', 'ti-sched-pill ' + stMeta.cls, stMeta.label);
    const main = el('span', 'ti-sched-main');
    main.append(el('span', 'ti-sched-title', titleTxt));
    const subParts = [];
    if (timeStr) subParts.push(timeStr);
    if (botName) subParts.push(botName);
    if (subParts.length) main.append(el('span', 'ti-sched-meta', subParts.join(' · ')));
    row.append(pill, main);
    row.addEventListener('click', () => jumpFromTaskInspectorToSchedule(scd, row));
    schedList.append(row);
   }
  }
  const rid = String(tk.room_id || '').trim();
  if (rid && !taskInspectorRoomSchedCache.loadedRooms.has(rid)) {
   void ensureTaskInspectorRoomSchedules(rid, tk.id);
  }
 }
}
