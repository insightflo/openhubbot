// --- Dedicated Task Board Space (/board or #board) ---
let boardOpen = location.pathname.startsWith('/board') || location.hash === '#board';
let scheduleOpen = location.hash === '#schedule';
let schedulePointerGesture = null;
let scheduleRenderDeferred = false;
let boardAssigneeFilter = '';
let boardSearchQuery = '';
let boardHighOnly = false;
let boardUnassignedOnly = false;
let boardHideDone = false;
let boardStatusFilter = '';
let boardQuickAddHigh = false;
let boardMobileStatus = 'review';
let boardMobilePicked = false;
let boardViewMode = 'board';
try { boardViewMode = normalizeBoardViewMode(localStorage.getItem('peers_bridge.boardViewMode') || localStorage.getItem('peers_bridge.boardView')); } catch {}
let boardListSort = { key: 'scheduled', dir: 'asc' };
try {
 const rawSort = JSON.parse(localStorage.getItem('peers_bridge.boardListSort') || 'null');
 if (rawSort && typeof rawSort === 'object') boardListSort = { key: ['title', 'status', 'priority', 'updated', 'scheduled'].includes(rawSort.key) ? rawSort.key : 'scheduled', dir: rawSort.dir === 'asc' ? 'asc' : 'desc' };
} catch {}
let boardDensity = 'comfortable';
try { boardDensity = normalizeBoardDensity(localStorage.getItem('peers_bridge.boardDensity')); } catch {}
const boardSavedViewsStore = createSavedViewsStore(typeof localStorage !== 'undefined' ? localStorage : null, 'peers_bridge.boardSavedViews');
// --- A11 Workspace Route Owner: one strict parser, one canonical writer, one dispatcher ---
var workspaceRouteState = { navGen: 0, applying: false, autoOpenTimers: [] };
var _scheduleStateStore = null;
// Tray override must exist before 78-hubbot-jobs boots #schedule (78 runs before 88).
var schedUnscheduledTrayOpenOverride = null;
function workspaceRouteEncode(value) { return encodeURIComponent(String(value)).replace(/[!'()*]/g, ch => '%' + ch.charCodeAt(0).toString(16).toUpperCase()); }
function workspaceRouteDecodeStrict(value) {
 const raw = String(value == null ? '' : value);
 if (raw.indexOf('+') >= 0) throw new Error('noncanonical plus encoding');
 return decodeURIComponent(raw);
}
function workspaceRouteBounded(value, maxLen) {
 const v = String(value || '').trim();
 if (!v || v.length > maxLen || /[\x00-\x1f\x7f]/.test(v)) return '';
 return v;
}
function workspaceRouteDateKeyInTimezone(date, timezone) {
 try {
  const parts = new Intl.DateTimeFormat('en-CA', {
   timeZone: timezone || 'Asia/Seoul', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(date);
  const get = type => {
   const part = parts.find(row => row.type === type);
   return part ? part.value : '';
  };
  return get('year') + '-' + get('month') + '-' + get('day');
 } catch { return ''; }
}
function workspaceRouteValidDateInTimezone(value, timezone) {
 const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(value || ''));
 if (!m) return false;
 const y = Number(m[1]), mo = Number(m[2]), d = Number(m[3]);
 if (y < 1970 || y > 9999 || mo < 1 || mo > 12 || d < 1 || d > 31) return false;
 const probe = new Date(Date.UTC(y, mo - 1, d, 12, 0, 0));
 return workspaceRouteDateKeyInTimezone(probe, timezone) === m[1] + '-' + m[2] + '-' + m[3];
}
function workspaceRouteAnchorDate(dateKey) {
 const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(dateKey || ''));
 if (!m) return new Date();
 return new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]), 12, 0, 0));
}
function workspaceRouteInvalid(reason) {
 return { surface: 'invalid', reason: String(reason || 'invalid_route') };
}
function workspaceRouteObjectMatch(hash) {
 const m = /^#object=(task|schedule|approval):([1-9]\d*)$/.exec(String(hash || ''));
 if (!m) return null;
 const id = Number(m[2]);
 if (!Number.isSafeInteger(id) || id <= 0) return workspaceRouteInvalid('object_id');
 return { surface: 'object', kind: m[1], id };
}
function parseWorkspaceRouteHash(hashValue) {
 const hash = String(hashValue || '');
 if (!hash) return null;
 const objectRoute = workspaceRouteObjectMatch(hash);
 if (objectRoute) return objectRoute;
 if (/^#object=/.test(hash)) return workspaceRouteInvalid('object');
 if (/^#room=.+/.test(hash)) {
  try {
   const roomId = workspaceRouteDecodeStrict(hash.slice(6));
   if (!workspaceRouteBounded(roomId, 240)) return workspaceRouteInvalid('room');
   return { surface: 'room', roomId };
  } catch { return workspaceRouteInvalid('room_encoding'); }
 }
 if (hash === '#board') return { surface: 'board', simple: true, values: {} };
 if (hash === '#schedule') return { surface: 'schedule', simple: true, values: {} };
 const surfaceMatch = /^#(board|schedule)\?([^#]*)$/.exec(hash);
 if (!surfaceMatch) return workspaceRouteInvalid('unknown');
 const surface = surfaceMatch[1], query = surfaceMatch[2];
 if (!query) return workspaceRouteInvalid('empty_query');
 const allowed = surface === 'board'
  ? ['q', 'priority', 'status', 'assignee', 'unassigned', 'hideDone', 'viewMode', 'sort', 'groupBy', 'density']
  : ['date', 'viewMode', 'bot', 'status', 'theme', 'q', 'activeBotsOnly'];
 const seen = new Set();
 const values = {};
 try {
  for (const pair of query.split('&')) {
   if (!pair) return workspaceRouteInvalid('empty_pair');
   const eq = pair.indexOf('=');
   if (eq <= 0) return workspaceRouteInvalid('pair');
   const key = workspaceRouteDecodeStrict(pair.slice(0, eq));
   const rawValue = pair.slice(eq + 1);
   if (!allowed.includes(key)) return workspaceRouteInvalid('key');
   if (seen.has(key)) return workspaceRouteInvalid('duplicate_key');
   seen.add(key);
   const value = workspaceRouteDecodeStrict(rawValue);
   if (!value) return workspaceRouteInvalid('empty_value');
   if (surface === 'board') {
    if (key === 'q') {
     const q = workspaceRouteBounded(value, 160);
     if (!q) return workspaceRouteInvalid('q');
     values.q = q;
    } else if (key === 'priority') {
     if (value !== 'high') return workspaceRouteInvalid('priority');
     values.priority = 'high';
    } else if (key === 'status') {
     if (!['queued', 'in_progress', 'review', 'done'].includes(value)) return workspaceRouteInvalid('status');
     values.status = value;
    } else if (key === 'assignee') {
     const assignee = workspaceRouteBounded(value, 128);
     if (!assignee) return workspaceRouteInvalid('assignee');
     values.assignee = assignee;
    } else if (key === 'unassigned' || key === 'hideDone') {
     if (value !== '1') return workspaceRouteInvalid(key);
     values[key] = '1';
    } else if (key === 'viewMode') {
     if (!['board', 'list', 'timeline'].includes(value)) return workspaceRouteInvalid('viewMode');
     values.viewMode = value;
    } else if (key === 'sort') {
     const sm = /^(title|status|priority|updated|scheduled)\.(asc|desc)$/.exec(value);
     if (!sm) return workspaceRouteInvalid('sort');
     values.sort = sm[1] + '.' + sm[2];
    } else if (key === 'groupBy') {
     if (!['status', 'priority', 'assignee'].includes(value)) return workspaceRouteInvalid('groupBy');
     values.groupBy = value;
    } else if (key === 'density') {
     if (!['comfortable', 'compact'].includes(value)) return workspaceRouteInvalid('density');
     values.density = value;
    }
   } else {
    if (key === 'date') {
     if (!workspaceRouteValidDateInTimezone(value, 'Asia/Seoul')) return workspaceRouteInvalid('date');
     values.date = value;
    } else if (key === 'viewMode') {
     if (!['day', 'week', 'agenda'].includes(value)) return workspaceRouteInvalid('viewMode');
     values.viewMode = value;
    } else if (key === 'bot') {
     const bot = workspaceRouteBounded(value, 128);
     if (!bot) return workspaceRouteInvalid('bot');
     values.bot = bot;
    } else if (key === 'status') {
     if (!['all', 'pending', 'done', 'hold', 'deferred'].includes(value)) return workspaceRouteInvalid('status');
     values.status = value;
    } else if (key === 'theme') {
     const theme = workspaceRouteBounded(value, 120);
     if (!theme) return workspaceRouteInvalid('theme');
     values.theme = theme;
    } else if (key === 'q') {
     const q = workspaceRouteBounded(value, 160);
     if (!q) return workspaceRouteInvalid('q');
     values.q = q;
    } else if (key === 'activeBotsOnly') {
     if (!['0', '1'].includes(value)) return workspaceRouteInvalid('activeBotsOnly');
     values.activeBotsOnly = value;
    }
   }
  }
 } catch { return workspaceRouteInvalid('encoding'); }
 return { surface, simple: false, values };
}
function canonicalWorkspaceBoardHash(model) {
 const src = model && typeof model === 'object' ? model : {
  q: boardSearchQuery.trim(),
  priority: boardHighOnly ? 'high' : '',
  status: boardStatusFilter,
  assignee: boardAssigneeFilter,
  unassigned: boardUnassignedOnly ? '1' : '',
  hideDone: boardHideDone ? '1' : '',
  viewMode: boardViewMode,
  sort: boardListSort.key + '.' + boardListSort.dir,
  groupBy: typeof boardGroupBy === 'undefined' ? 'status' : boardGroupBy,
  density: boardDensity,
 };
 const parts = [];
 if (src.q) parts.push('q=' + workspaceRouteEncode(src.q));
 if (src.priority === 'high') parts.push('priority=high');
 if (['queued', 'in_progress', 'review', 'done'].includes(src.status)) parts.push('status=' + src.status);
 if (src.assignee) parts.push('assignee=' + workspaceRouteEncode(src.assignee));
 if (src.unassigned === '1') parts.push('unassigned=1');
 if (src.hideDone === '1') parts.push('hideDone=1');
 if (['list', 'timeline'].includes(src.viewMode)) parts.push('viewMode=' + src.viewMode);
 if (src.sort && src.sort !== 'scheduled.asc') parts.push('sort=' + src.sort);
 if (src.groupBy && src.groupBy !== 'status') parts.push('groupBy=' + src.groupBy);
 if (src.density === 'compact') parts.push('density=compact');
 return '#board' + (parts.length ? '?' + parts.join('&') : '');
}
function canonicalWorkspaceScheduleHash(model) {
 const st = typeof getScheduleState === 'function' ? getScheduleState() : null;
 const src = model && typeof model === 'object' ? model : {
  date: st ? workspaceRouteDateKeyInTimezone(st.anchorDate, st.timezone) : '',
  today: st ? workspaceRouteDateKeyInTimezone(new Date(), st.timezone) : '',
  viewMode: st ? st.viewMode : 'day',
  bot: st ? String(st.botFilter || '') : '',
  status: st ? st.statusFilter : 'all',
  theme: st ? st.themeFilter : '',
  q: st ? st.searchQuery.trim() : '',
  activeBotsOnly: st ? (st.activeBotsOnly ? '1' : '0') : '1',
 };
 const parts = [];
 if (src.date && src.date !== src.today) parts.push('date=' + src.date);
 if (['week', 'agenda'].includes(src.viewMode)) parts.push('viewMode=' + src.viewMode);
 if (src.bot) parts.push('bot=' + workspaceRouteEncode(src.bot));
 if (src.status && src.status !== 'all') parts.push('status=' + src.status);
 if (src.theme) parts.push('theme=' + workspaceRouteEncode(src.theme));
 if (src.q) parts.push('q=' + workspaceRouteEncode(src.q));
 if (src.activeBotsOnly === '0') parts.push('activeBotsOnly=0');
 return '#schedule' + (parts.length ? '?' + parts.join('&') : '');
}
function writeWorkspaceRouteHash(surface, opts = {}) {
 if (workspaceRouteState.applying) return false;
 if (typeof location === 'undefined' || typeof history === 'undefined') return false;
 if (/^#(?:object|room)=/.test(location.hash || '')) return false;
 let url = '';
 if (opts.clear === true) {
  const clearRe = surface === 'schedule' ? /^#schedule(?:\?|$)/ : /^#board(?:\?|$)/;
  if (!clearRe.test(location.hash || '')) return false;
  url = location.pathname;
 } else {
  const hash = surface === 'schedule' ? canonicalWorkspaceScheduleHash() : canonicalWorkspaceBoardHash();
  if (location.hash === hash) return false;
  url = location.pathname + hash;
 }
 try {
  if (opts.push === true && typeof history.pushState === 'function') history.pushState(null, '', url);
  else if (typeof history.replaceState === 'function') history.replaceState(null, '', url);
  return true;
 } catch { return false; }
}
function workspaceAccessibleNotice(message) {
 const textMessage = String(message || t('요청한 항목을 찾을 수 없습니다.', 'The requested item could not be found.'));
 if (typeof status === 'function') status('globalError', textMessage);
 if (typeof showToast === 'function') showToast(textMessage, 'warn');
}
function resetBoardFiltersForRoute() {
 boardAssigneeFilter = '';
 boardSearchQuery = '';
 boardHighOnly = false;
 boardUnassignedOnly = false;
 boardHideDone = false;
 boardStatusFilter = '';
 if ($('boardSearch')) $('boardSearch').value = '';
 if (typeof boardMultiFilterCriteria !== 'undefined') {
  boardMultiFilterCriteria = { status: 'all', priority: 'all', assignee: 'all', age: 'all', hasChecklist: 'all' };
  for (const id of ['bmfStatusSelect', 'bmfPrioritySelect', 'bmfAssigneeSelect', 'bmfAgeSelect', 'bmfChecklistSelect']) { if ($(id)) $(id).value = 'all'; }
 }
}
function applyWorkspaceBoardRoute(route) {
 const values = route && route.values ? route.values : {};
 if (!route.simple) {
  boardSearchQuery = String(values.q || '');
  if ($('boardSearch')) $('boardSearch').value = boardSearchQuery;
  boardHighOnly = values.priority === 'high';
  boardUnassignedOnly = values.unassigned === '1';
  boardHideDone = values.hideDone === '1';
  boardAssigneeFilter = boardUnassignedOnly ? '' : String(values.assignee || '');
  boardStatusFilter = String(values.status || '');
  const sortParts = String(values.sort || 'scheduled.asc').split('.');
  const layout = {
   viewMode: values.viewMode || 'board',
   sortKey: sortParts[0] || 'scheduled',
   sortDir: sortParts[1] || 'asc',
   groupBy: values.groupBy || 'status',
   density: values.density || 'comfortable',
  };
  if (typeof applyBoardLayoutSnapshot === 'function') applyBoardLayoutSnapshot(layout, false);
 }
 setBoardMode(true, false);
 renderBoard();
}
function applyWorkspaceScheduleRoute(route) {
 const values = route && route.values ? route.values : {};
 const st = getScheduleState();
 if (!route.simple) {
  if (values.date) st.anchorDate = workspaceRouteAnchorDate(values.date);
  if (values.viewMode) {
   st.viewMode = values.viewMode;
   st.userPickedView = true;
  }
  st.botFilter = String(values.bot || '');
  st.statusFilter = String(values.status || 'all');
  st.themeFilter = String(values.theme || '');
  st.searchQuery = String(values.q || '');
  st.activeBotsOnly = values.activeBotsOnly !== '0';
  if ($('schedThemeFilter')) $('schedThemeFilter').value = st.themeFilter;
  if ($('schedSearchInput')) $('schedSearchInput').value = st.searchQuery;
  if ($('schedBotFilter')) $('schedBotFilter').value = st.botFilter;
 }
 setScheduleMode(true, false);
}
function upsertDisplayedTaskForRoute(task) {
 if (!task || task.id == null) return;
 const id = Number(task.id);
 const mergeRows = rows => {
  const list = Array.isArray(rows) ? rows.slice() : [];
  const idx = list.findIndex(row => Number(row && row.id) === id);
  if (idx >= 0) list[idx] = {...list[idx], ...task};
  else list.unshift(task);
  return list;
 };
 if (displayed && typeof displayed === 'object') displayed = {...displayed, tasks: mergeRows(displayed.tasks)};
 if (latest && typeof latest === 'object') latest = {...latest, tasks: mergeRows(latest.tasks)};
}
function upsertScheduleRouteRow(schedule) {
 if (!schedule || schedule.id == null) return;
 const st = getScheduleState();
 const rows = Array.isArray(st.schedules) ? st.schedules.slice() : [];
 const idx = rows.findIndex(row => Number(row && row.id) === Number(schedule.id));
 if (idx >= 0) rows[idx] = {...rows[idx], ...schedule};
 else rows.push(schedule);
 st.schedules = rows;
 if (!rows.some(row => String(row && row.bot_id) === String(schedule.bot_id)) && Array.isArray(st.bots) && schedule.bot_id && !st.bots.some(bot => String(bot && bot.id) === String(schedule.bot_id))) {
  st.bots = [...st.bots, { id: String(schedule.bot_id), alias: String(schedule.bot_id), status: 'offline' }];
 }
}
function focusWorkspaceApprovalCard(approval) {
 if (!approval || approval.id == null) return false;
 const id = Number(approval.id);
 const md = document.getElementById('messengerDialog'); if (md && md.open) md.close();
 ceoInboxState.lane = 'decide';
 const item = {
  key: 'approval:' + id,
  id,
  title: approval.title,
  summary: approval.summary,
  requester_id: approval.requester_id,
  requester_alias: approval.requester_alias,
  target_human_id: approval.target_human_id,
  room_id: approval.room_id || approval.source_room_id,
  source_room_id: approval.source_room_id,
  source_message_id: approval.source_message_id,
  relay_message_id: approval.relay_message_id,
  options: approval.options, multi_select: approval.multi_select, allow_other: approval.allow_other, fields: approval.fields, answers: approval.answers,
  selected_options: approval.selected_options, other_text: approval.other_text,
  status: approval.status || 'pending',
  source_room_label: approval.source_room_label,
  created_at: approval.created_at,
  age_ms: 0,
 };
 if (!ceoInboxState.data || typeof ceoInboxState.data !== 'object') ceoInboxState.data = { decide: [] };
 if (!Array.isArray(ceoInboxState.data.decide)) ceoInboxState.data.decide = [];
 if (!ceoInboxState.data.decide.some(row => Number(row && row.id) === id)) ceoInboxState.data.decide.unshift(item);
 ceoInboxState.focusApproval = item;
 ceoInboxState.focusApprovalNeedsScroll = true;
 ceoInboxState.focusApprovalSettled = false;
 openCeoInboxDrawer();
 renderCeoInbox();
 return true;
}
async function openWorkspaceObjectRoute(route, generation) {
 const missingNotice = () => workspaceAccessibleNotice(t('요청한 항목을 찾을 수 없습니다.', 'The requested item could not be found.'));
 try {
  if (route.kind === 'task') {
   const resp = await api('/api/tasks/' + encodeURIComponent(String(route.id)));
   if (generation !== workspaceRouteState.navGen) return;
   const task = resp && resp.task && Number(resp.task.id) === Number(route.id) ? resp.task : null;
   if (!task) { missingNotice(); return; }
   upsertDisplayedTaskForRoute(task);
   resetBoardFiltersForRoute();
   focusBoardTask(route.id, false);
   renderBoard();
   requestAnimationFrame(() => { if (generation === workspaceRouteState.navGen) openTaskInspector(route.id, null); });
   return;
  }
  if (route.kind === 'schedule') {
   const resp = await api('/api/schedules/' + encodeURIComponent(String(route.id)));
   if (generation !== workspaceRouteState.navGen) return;
   const schedule = resp && resp.schedule && Number(resp.schedule.id) === Number(route.id) ? resp.schedule : null;
   if (!schedule) { missingNotice(); return; }
   upsertScheduleRouteRow(schedule);
   const startMs = Date.parse(schedule.scheduled_at || '');
   const st = getScheduleState();
   if (Number.isFinite(startMs)) st.anchorDate = new Date(startMs);
   setScheduleMode(true, false);
   openScheduleInspector(schedule, null);
   return;
  }
  if (route.kind === 'approval') {
   const resp = await api('/api/approvals/' + encodeURIComponent(String(route.id)));
   if (generation !== workspaceRouteState.navGen) return;
   const approval = resp && resp.approval && Number(resp.approval.id) === Number(route.id) ? resp.approval : null;
   if (!approval) { missingNotice(); return; }
   if (!focusWorkspaceApprovalCard(approval)) missingNotice();
  }
 } catch { if (generation === workspaceRouteState.navGen) missingNotice(); }
}
function cancelWorkspaceAutoOpens() {
 for (const timer of workspaceRouteState.autoOpenTimers) clearTimeout(timer);
 workspaceRouteState.autoOpenTimers = [];
}
function workspaceAutoOpenLater(fn, delay) {
 const timer = setTimeout(() => {
  workspaceRouteState.autoOpenTimers = workspaceRouteState.autoOpenTimers.filter(x => x !== timer);
  fn();
 }, delay);
 workspaceRouteState.autoOpenTimers.push(timer);
 return timer;
}
async function dispatchWorkspaceRoute(source) {
 const generation = ++workspaceRouteState.navGen;
 let route = parseWorkspaceRouteHash(location.hash || '');
 if (!route && location.pathname === '/board') route = { surface: 'board', simple: true, values: {}, pathFallback: true };
 if (!route) return false;
 cancelWorkspaceAutoOpens();
 if (route.surface === 'invalid') {
  workspaceAccessibleNotice(t('공유 링크 형식이 올바르지 않습니다.', 'The shared link format is invalid.'));
  return false;
 }
 workspaceRouteState.applying = true;
 try {
  if (route.surface === 'board') {
   if (scheduleOpen && typeof setScheduleMode === 'function') setScheduleMode(false, false);
   applyWorkspaceBoardRoute(route);
  } else if (route.surface === 'schedule') {
   if (boardOpen && typeof setBoardMode === 'function') setBoardMode(false, false);
   applyWorkspaceScheduleRoute(route);
  } else if (route.surface === 'room') {
   if (boardOpen && typeof setBoardMode === 'function') setBoardMode(false, false);
   if (scheduleOpen && typeof setScheduleMode === 'function') setScheduleMode(false, false);
   const objectRoom = typeof parseObjectThreadRoomId === 'function' ? parseObjectThreadRoomId(route.roomId) : null;
   if (objectRoom) void openObjectThread(objectRoom.kind, objectRoom.objectId);
   else openMessengerRoom(route.roomId);
  } else if (route.surface === 'object') {
   if (boardOpen && route.kind !== 'task' && typeof setBoardMode === 'function') setBoardMode(false, false);
   if (scheduleOpen && route.kind !== 'schedule' && typeof setScheduleMode === 'function') setScheduleMode(false, false);
   void openWorkspaceObjectRoute(route, generation);
  }
 } finally {
  workspaceRouteState.applying = false;
 }
 return true;
}
function workspaceShareUrl(surface) {
 const hash = surface === 'schedule' ? canonicalWorkspaceScheduleHash() : canonicalWorkspaceBoardHash();
 return location.origin + location.pathname + hash;
}
async function copyWorkspaceShareLink(surface, btn) {
 return copyPlainText(workspaceShareUrl(surface), btn);
}
// --- End A11 Workspace Route Owner ---
let boardSaveViewOpen = false;
let boardSaveViewDraftName = '';
let boardSaveViewIncludeLayout = true;
const selectedTaskIds = createBulkSelectionState();
let draggedTaskId = null;
let lastDragEndAt = 0;
let inspectorTaskId = null;
let ceoInboxPinnedTask = null;
let inspectorReturnFocus = null;
let inspectorEditDraft = null; // unsaved pill edits {task,status,priority,assignees,statusDirty,prioDirty,assigneesDirty}
const expandedTaskLogs = new Set();
let openFollowupTaskId = null;
let boardRenderDeferred = false;
let boardRenderDeferTarget = null;
let boardRenderDeferHandler = null;
let boardRenderFlushInProgress = false;
const BOARD_STATUSES = [
 {id:'queued', icon:'⏳', kubIcon:'clock', ko:'대기', en:'Queued', bodyId:'colBodyQueued', cntId:'colCntQueued'},
 {id:'in_progress', icon:'⚡', kubIcon:'bolt', ko:'진행 중', en:'In Progress', bodyId:'colBodyProgress', cntId:'colCntProgress'},
 {id:'review', icon:'👀', kubIcon:'eye', ko:'확인 필요', en:'Review', bodyId:'colBodyReview', cntId:'colCntReview'},
 {id:'done', icon:'✅', kubIcon:'check', ko:'완료', en:'Done', bodyId:'colBodyDone', cntId:'colCntDone'},
];
function boardTasks() {
 return displayed && Array.isArray(displayed.tasks) ? displayed.tasks : [];
}
function boardActiveControl() {
 const active = typeof document !== 'undefined' ? document.activeElement : null;
 const space = typeof $ === 'function' ? $('boardSpace') : null;
 const tag = active && active.tagName ? String(active.tagName).toUpperCase() : '';
 if (!active || !space || typeof space.contains !== 'function' || !space.contains(active)) return null;
 if (!['SELECT', 'INPUT', 'TEXTAREA'].includes(tag)) return null;
 if (active.id === 'boardSearch' || active.id === 'boardQuickAddInput') return null;
 if (tag === 'INPUT' && typeof active.closest === 'function' && active.closest('.task-followup-form')) return null;
 return active;
}
function clearBoardRenderDeferBinding() {
 const target = boardRenderDeferTarget, handler = boardRenderDeferHandler;
 if (target && handler && typeof target.removeEventListener === 'function') {
  target.removeEventListener('change', handler);
  target.removeEventListener('focusout', handler);
 }
 boardRenderDeferTarget = null;
 boardRenderDeferHandler = null;
}
function bindBoardRenderDeferFlush() {
 const target = $('boardSpace') || boardActiveControl();
 if (!target || typeof target.addEventListener !== 'function' || boardRenderDeferTarget === target) return;
 clearBoardRenderDeferBinding();
 const flush = ev => {
  clearBoardRenderDeferBinding();
  if (!boardRenderDeferred) return;
  const run = () => {
   if (!boardRenderDeferred) return;
   boardRenderDeferred = false;
   boardRenderFlushInProgress = !ev || ev.type !== 'focusout';
   try { renderBoard(); } finally { boardRenderFlushInProgress = false; }
  };
  if (ev && ev.type === 'focusout' && typeof setTimeout === 'function') setTimeout(run, 0);
  else run();
 };
 boardRenderDeferTarget = target;
 boardRenderDeferHandler = flush;
 target.addEventListener('change', flush, { once: true });
 target.addEventListener('focusout', flush, { once: true });
}
function boardSigText(value) { return value == null ? '' : String(value); }
function boardAssigneeLabel(aid) {
 if (boardSigText(aid).trim() === 'hubbot') {
  const hb = typeof hubBotSnapshot === 'function' ? hubBotSnapshot() : null;
  const hbName = hb ? boardSigText(hb.display_name).trim() : '';
  return hbName || t('허브봇', 'HubBot');
 }
 return displayName(aid);
}
function boardTaskContentSig(tk) {
 const src = tk && typeof tk === 'object' ? tk : {};
 return [
  boardSigText(src.id), boardSigText(src.status), boardSigText(src.priority), boardSigText(src.updated_at), boardSigText(src.title),
  (Array.isArray(src.assignees) ? src.assignees : []).map(boardSigText).join(','), boardSigText(src.room_id),
  boardSigText(src.latest_update), boardSigText(src.description),
  (Array.isArray(src.responded) ? src.responded : []).map(boardSigText).join(','),
  (Array.isArray(src.updates) ? src.updates : []).map(u => [u && u.kind, u && u.at, u && u.text].map(boardSigText).join(':')).join(',')
 ].join(':');
}
function computeBoardContentSig(allTasks) {
 const boardSortBy = boardListSort.key + '.' + boardListSort.dir;
 const multi = typeof boardMultiFilterCriteria !== 'undefined' && boardMultiFilterCriteria ? Object.keys(boardMultiFilterCriteria).sort().map(k => k + '=' + boardMultiFilterCriteria[k]).join(',') : '';
 const lanes = typeof collapsedSwimlanes !== 'undefined' && collapsedSwimlanes ? [...collapsedSwimlanes].sort().join(',') : '';
 const bots = (typeof botPeers === 'function' ? botPeers() : []).map(bot => [
  boardSigText(bot && bot.id), typeof online === 'function' && online(bot) ? '1' : '0',
  typeof peerLabel === 'function' ? peerLabel(bot) : boardSigText(bot && (bot.alias || bot.name || bot.id)),
  boardSigText(bot && bot.activity), boardSigText(bot && bot.activity_detail), boardSigText(bot && bot.activity_updated_at)
 ].join(':')).join(',');
 return [
  (Array.isArray(allTasks) ? allTasks : []).map(boardTaskContentSig).join('|'),
  boardViewMode, typeof boardGroupBy !== 'undefined' ? boardGroupBy : 'status', boardSortBy, boardDensity,
  boardSearchQuery, boardHighOnly ? '1' : '0', boardUnassignedOnly ? '1' : '0', boardHideDone ? '1' : '0',
  boardStatusFilter, boardAssigneeFilter, multi, lanes, boardMobileStatus, boardMobilePicked ? '1' : '0',
  String(selectedTaskIds.size) + ':' + selectedTaskIds.ids().sort((a, b) => a - b).join(','),
  [...expandedTaskLogs].sort((a, b) => a - b).join(','), boardSigText(openFollowupTaskId), typeof lang !== 'undefined' ? lang : '', bots, typeof boardScheduleIndexSig === 'function' ? boardScheduleIndexSig() : '', typeof boardListPageSig === 'function' ? boardListPageSig() : '', typeof boardTopicColorSig === 'function' ? boardTopicColorSig() : ''
 ].join('|');
}
function setBoardViewMode(mode) {
 boardViewMode = normalizeBoardViewMode(mode);
 if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('board'); try {
  localStorage.setItem('peers_bridge.boardViewMode', boardViewMode);
  localStorage.setItem('peers_bridge.boardView', boardViewMode);
 } catch {}
 renderBoard();
}
function currentBoardFilterSnapshot() {
 return {
  search: boardSearchQuery.trim(),
  high: boardHighOnly,
  unassigned: boardUnassignedOnly,
  hideDone: boardHideDone,
  assignee: boardAssigneeFilter,
  status: boardStatusFilter,
 };
}
function boardFiltersMatch(a, b) {
 if (!a || !b) return false;
 return String(a.search || '') === String(b.search || '')
  && Boolean(a.high) === Boolean(b.high)
  && Boolean(a.unassigned) === Boolean(b.unassigned)
  && Boolean(a.hideDone) === Boolean(b.hideDone)
  && String(a.assignee || '') === String(b.assignee || '')
  && String(a.status || '') === String(b.status || '');
}
function currentBoardLayoutSnapshot() {
 return {
  viewMode: boardViewMode,
  sortKey: boardListSort.key,
  sortDir: boardListSort.dir,
  groupBy: boardGroupBy,
  density: boardDensity,
 };
}
function extractBoardViewSpec(view) {
 const src = view && typeof view === 'object' ? view : {};
 return { query: src.query ?? src.filters ?? {}, layout: src.layout ?? null };
}
function boardViewMatches(view, curQuery, curLayout) {
 const spec = extractBoardViewSpec(view);
 if (!boardFiltersMatch(curQuery, spec.query)) return false;
 if (spec.layout == null) return true;
 const layout = sanitizeBoardLayout(spec.layout);
 if (!layout || !curLayout) return false;
 return layout.viewMode === curLayout.viewMode
  && layout.sortKey === curLayout.sortKey
  && layout.sortDir === curLayout.sortDir
  && layout.groupBy === curLayout.groupBy
  && layout.density === curLayout.density;
}
function persistBoardListSort() {
 try { localStorage.setItem('peers_bridge.boardListSort', JSON.stringify({ key: boardListSort.key, dir: boardListSort.dir })); } catch {}
}
function syncBoardDensityUi() {
 const compact = boardDensity === 'compact';
 const space = $('boardSpace');
 if (space) space.classList.toggle('is-board-compact', compact);
 const btn = $('boardDensityBtn');
 if (!btn) return;
 btn.setAttribute('aria-pressed', String(compact));
 btn.setAttribute('aria-label', t('보드 밀도 전환', 'Toggle board density'));
 btn.title = compact ? t('현재 간결 밀도 · 편안하게 전환', 'Compact density · switch to comfortable') : t('현재 편안한 밀도 · 간결하게 전환', 'Comfortable density · switch to compact');
 const lbl = btn.querySelector('.kub-lbl');
 if (lbl) lbl.textContent = compact ? t('간결', 'Compact') : t('편안', 'Comfortable');
}
function setBoardDensity(next) {
 boardDensity = normalizeBoardDensity(next);
 if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('board'); try { localStorage.setItem('peers_bridge.boardDensity', boardDensity); } catch {}
 syncBoardDensityUi();
 if (typeof renderBoardSavedViewsBar === 'function') renderBoardSavedViewsBar();
}
function applyBoardLayoutSnapshot(layout, persist = true) {
 const clean = sanitizeBoardLayout(layout);
 if (!clean) return false;
 boardViewMode = clean.viewMode;
 if (persist) {
  try {
   localStorage.setItem('peers_bridge.boardViewMode', boardViewMode);
   localStorage.setItem('peers_bridge.boardView', boardViewMode);
  } catch {}
 }
 boardListSort = { key: clean.sortKey, dir: clean.sortDir };
 if (persist) persistBoardListSort();
 boardGroupBy = clean.groupBy;
 if (persist) {
  try { localStorage.setItem('peers_bridge.boardGroupBy', boardGroupBy); } catch {}
 }
 boardDensity = clean.density;
 if (persist) {
  try { localStorage.setItem('peers_bridge.boardDensity', boardDensity); } catch {}
 }
 syncBoardDensityUi();
 return true;
}
function applyBoardFilterPreset(presetOrQuery, explicitLayout) {
 const src = presetOrQuery && typeof presetOrQuery === 'object' ? presetOrQuery : {};
 const wrapped = Object.prototype.hasOwnProperty.call(src, 'query') || Object.prototype.hasOwnProperty.call(src, 'layout');
 const query = wrapped ? (src.query || {}) : src;
 const layout = explicitLayout !== undefined ? explicitLayout : (wrapped ? src.layout : null);
 boardSearchQuery = String(query.search || '');
 if ($('boardSearch')) $('boardSearch').value = boardSearchQuery;
 boardHighOnly = Boolean(query.high);
 boardUnassignedOnly = Boolean(query.unassigned);
 boardHideDone = Boolean(query.hideDone);
 boardAssigneeFilter = boardUnassignedOnly ? '' : String(query.assignee || '');
 boardStatusFilter = String(query.status || '');
 if (layout != null) applyBoardLayoutSnapshot(layout);
 if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('board'); renderBoard();
}
function resetBoardFilters() {
 boardAssigneeFilter = '';
 boardSearchQuery = '';
 boardHighOnly = false;
 boardUnassignedOnly = false;
 boardHideDone = false;
 boardStatusFilter = '';
 if ($('boardSearch')) $('boardSearch').value = '';
 if (typeof boardMultiFilterCriteria !== 'undefined') {
  boardMultiFilterCriteria = { status: 'all', priority: 'all', assignee: 'all', age: 'all', hasChecklist: 'all' };
  for (const id of ['bmfStatusSelect', 'bmfPrioritySelect', 'bmfAssigneeSelect', 'bmfAgeSelect', 'bmfChecklistSelect']) { if ($(id)) $(id).value = 'all'; }
 }
 if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('board'); renderBoard();
}
async function moveTaskStatus(taskId, nextStatus, opts = {}) {
 const tid = Number(taskId);
 const tk = boardTasks().find(x => Number(x.id) === tid);
 if (!tk || !BOARD_STATUS_ORDER.includes(nextStatus) || tk.status === nextStatus) return;
 const prevStatus = tk.status;
 tk.status = nextStatus;
 renderBoard();
 if (inspectorTaskId === tid) renderTaskInspectorIfOpen();
 const stInfo = BOARD_STATUSES.find(s => s.id === nextStatus);
 const stLabel = stInfo ? (stInfo.icon + ' ' + t(stInfo.ko, stInfo.en)) : nextStatus;
 try {
  await api('/api/tasks/' + tid, { method: 'PATCH', body: JSON.stringify({ status: nextStatus }) });
  showToast(t('업무 #' + tid + ' → ' + stLabel, 'Task #' + tid + ' → ' + stLabel), 'success');
  await refresh();
  if (opts.restoreFocus) {
   requestAnimationFrame(() => {
    const scope = (typeof boardGroupBy !== 'undefined' && boardGroupBy !== 'status' && $('boardSwimlanes'))
     ? $('boardSwimlanes')
     : $('boardColumns');
    const moved = scope && scope.querySelector('.task-card[data-task-id="' + tid + '"]');
    if (moved) moved.focus();
   });
  }
 } catch (error) {
  tk.status = prevStatus;
  renderBoard();
  if (inspectorTaskId === tid) renderTaskInspectorIfOpen();
  showToast((error && error.message) ? error.message : t('상태 변경 실패', 'Failed to update task status'), 'warn');
 }
}
function renderBoardSavedViewsBar() {
 const bar = $('boardSavedViewsBar');
 if (!bar) return;
 bar.replaceChildren();
 const curQuery = currentBoardFilterSnapshot();
 const curLayout = currentBoardLayoutSnapshot();
 bar.append(el('span', 'board-saved-views-lbl', t('뷰', 'Views')));
 const copyBtn = el('button', 'board-save-view-btn board-copy-link-btn', t('링크 복사', 'Copy Link'));
 copyBtn.type = 'button';
 copyBtn.id = 'boardCopyLinkBtn';
 copyBtn.setAttribute('aria-label', t('보드 공유 링크 복사', 'Copy board share link'));
 copyBtn.addEventListener('click', () => { void copyWorkspaceShareLink('board', copyBtn); });
 bar.append(copyBtn);
 const allViews = [...BUILTIN_BOARD_VIEWS, ...boardSavedViewsStore.list()];
 for (const view of allViews) {
  const spec = extractBoardViewSpec(view);
  const isActive = boardViewMatches(view, curQuery, curLayout);
  const wrap = el('span', 'board-view-chip-wrap' + (isActive ? ' active' : ''));
  const label = view.builtin ? t(view.labelKo, view.labelEn) : view.name;
  const btn = el('button', 'board-view-chip', label);
  btn.type = 'button';
  btn.setAttribute('aria-pressed', String(isActive));
  btn.addEventListener('click', () => applyBoardFilterPreset(spec));
  wrap.append(btn);
  if (!view.builtin) {
   const del = el('button', 'board-view-del', '×');
   del.type = 'button';
   const delLbl = t('저장된 뷰 "' + view.name + '" 삭제', 'Delete saved view "' + view.name + '"');
   del.title = delLbl;
   del.setAttribute('aria-label', delLbl);
   del.addEventListener('click', ev => {
    ev.stopPropagation();
    boardSavedViewsStore.remove(view.id);
    renderBoardSavedViewsBar();
    showToast(t('뷰를 삭제했습니다', 'Saved view deleted'), 'success');
   });
   wrap.append(del);
  }
  bar.append(wrap);
 }
 if (boardSaveViewOpen) {
  const form = el('form', 'board-save-view-form');
  form.id = 'boardSaveViewForm';
  const inp = document.createElement('input');
  inp.type = 'text'; inp.maxLength = 40; inp.required = true;
  inp.placeholder = t('뷰 이름…', 'View name…');
  inp.setAttribute('aria-label', t('저장할 뷰 이름', 'Saved view name'));
  inp.value = boardSaveViewDraftName;
  inp.addEventListener('input', () => { boardSaveViewDraftName = inp.value; });
  const includeLbl = el('label', 'board-save-include-layout');
  const includeCb = document.createElement('input');
  includeCb.type = 'checkbox';
  includeCb.id = 'boardSaveIncludeLayout';
  includeCb.checked = boardSaveViewIncludeLayout;
  includeCb.addEventListener('change', () => { boardSaveViewIncludeLayout = includeCb.checked; });
  includeLbl.append(includeCb, document.createTextNode(t('레이아웃 포함', 'Include layout')));
  const saveBtn = el('button', 'primary', t('저장', 'Save'));
  saveBtn.type = 'submit';
  const cancelBtn = el('button', '', t('취소', 'Cancel'));
  cancelBtn.type = 'button';
  cancelBtn.addEventListener('click', () => {
   boardSaveViewOpen = false; boardSaveViewDraftName = ''; boardSaveViewIncludeLayout = true;
   renderBoardSavedViewsBar();
  });
  form.addEventListener('keydown', ev => {
   if (ev.key === 'Escape') {
    ev.preventDefault(); ev.stopPropagation();
    boardSaveViewOpen = false; boardSaveViewDraftName = ''; boardSaveViewIncludeLayout = true;
    renderBoardSavedViewsBar();
   }
  });
  form.addEventListener('submit', ev => {
   ev.preventDefault();
   const layout = includeCb.checked ? currentBoardLayoutSnapshot() : null;
   const saved = boardSavedViewsStore.save(inp.value, currentBoardFilterSnapshot(), layout);
   if (!saved) { inp.focus(); return; }
   boardSaveViewOpen = false; boardSaveViewDraftName = ''; boardSaveViewIncludeLayout = true;
   renderBoardSavedViewsBar();
   showToast(t('뷰 "' + saved.name + '" 저장됨', 'Saved view "' + saved.name + '"'), 'success');
  });
  form.append(inp, includeLbl, saveBtn, cancelBtn);
  bar.append(form);
  requestAnimationFrame(() => inp.focus());
 } else {
  const addBtn = el('button', 'board-save-view-btn', t('+ 뷰 저장', '+ Save View'));
  addBtn.type = 'button';
  addBtn.id = 'boardSaveViewBtn';
  addBtn.addEventListener('click', () => {
   boardSaveViewOpen = true; boardSaveViewDraftName = ''; boardSaveViewIncludeLayout = true;
   renderBoardSavedViewsBar();
  });
  bar.append(addBtn);
 }
}
function closeTaskInspector(restoreFocus = true) {
 const drawer = $('taskInspectorDrawer');
 const prevFocus = inspectorReturnFocus;
 inspectorTaskId = null;
 ceoInboxPinnedTask = null;
 inspectorReturnFocus = null;
 inspectorEditDraft = null;
 if (drawer) { drawer.classList.remove('open'); drawer.hidden = true; }
 if (restoreFocus && prevFocus && prevFocus.isConnected && typeof prevFocus.focus === 'function') {
  requestAnimationFrame(() => { try { prevFocus.focus(); } catch {} });
 }
}
function syncTaskInspectorSegPills() {
 for (const id of ['taskInspectorStatus', 'taskInspectorPriority']) {
  const wrap = $(id + 'Pills'), input = $(id);
  if (wrap && input) for (const btn of wrap.querySelectorAll('button[data-value]')) btn.setAttribute('aria-pressed', String(btn.dataset.value === input.value));
 }
}
function ensureInspectorDraft(serverAssignees) {
 if (!inspectorEditDraft || Number(inspectorEditDraft.task) !== Number(inspectorTaskId)) {
  inspectorEditDraft = { task: Number(inspectorTaskId), status: $('taskInspectorStatus') ? $('taskInspectorStatus').value : '', priority: $('taskInspectorPriority') ? $('taskInspectorPriority').value : '', assignees: new Set(Array.isArray(serverAssignees) ? serverAssignees : []), statusDirty: false, prioDirty: false, assigneesDirty: false };
 }
 return inspectorEditDraft;
}
function renderTaskInspectorIfOpen() {
 const drawer = $('taskInspectorDrawer');
 if (!drawer || inspectorTaskId == null) return;
 let tk = boardTasks().find(x => Number(x.id) === Number(inspectorTaskId));
 if (tk) {
  if (ceoInboxPinnedTask && Number(ceoInboxPinnedTask.id) === Number(inspectorTaskId)) ceoInboxPinnedTask = tk;
 } else if (ceoInboxPinnedTask && Number(ceoInboxPinnedTask.id) === Number(inspectorTaskId)) tk = ceoInboxPinnedTask;
 if (!tk) { closeTaskInspector(false); return; }
 const peerById = new Map(peers().map(p => [p.id, p]));
 if ($('taskInspectorHeading')) $('taskInspectorHeading').textContent = t('업무 #' + tk.id + ' 상세', 'Task #' + tk.id + ' Details');
 if ($('taskInspectorId')) $('taskInspectorId').value = String(tk.id);
 if ($('taskInspectorTitle') && document.activeElement !== $('taskInspectorTitle')) $('taskInspectorTitle').value = text(tk.title);
 if ($('taskInspectorDesc') && document.activeElement !== $('taskInspectorDesc')) $('taskInspectorDesc').value = text(tk.description);
 if (inspectorEditDraft && Number(inspectorEditDraft.task) !== Number(inspectorTaskId)) inspectorEditDraft = null;
 const draft = inspectorEditDraft;
 if (draft && !draft.assigneesDirty) draft.assignees = new Set(Array.isArray(tk.assignees) ? tk.assignees : []);
 if ($('taskInspectorStatus')) $('taskInspectorStatus').value = (draft && draft.statusDirty) ? draft.status : (tk.status || 'queued');
 if ($('taskInspectorPriority')) $('taskInspectorPriority').value = (draft && draft.prioDirty) ? draft.priority : (tk.priority || 'normal');
 syncTaskInspectorSegPills();

 const jumpBtn = $('taskInspectorJumpSource');
 if (jumpBtn) jumpBtn.hidden = !Boolean(tk.source_message_id || tk.room_id);

 const assigneesBox = $('taskInspectorAssignees');
 if (assigneesBox && !(document.activeElement && assigneesBox.contains(document.activeElement))) {
  assigneesBox.replaceChildren();
  const currentSet = new Set((draft && draft.assigneesDirty) ? draft.assignees : (Array.isArray(tk.assignees) ? tk.assignees : []));
  const bots = assignableBotsWithHubBot();
  if (!bots.length) {
   assigneesBox.append(el('span', 'form-note', t('등록된 봇이 없습니다.', 'No bots registered.')));
  } else {
   for (const bot of bots) {
    const pill = el('button', 'ti-assignee-pill');
    pill.type = 'button';
    pill.dataset.botId = String(bot.id);
    pill.setAttribute('aria-pressed', String(currentSet.has(bot.id)));
    const mutedTag = isMuted(bot) ? t(' (일시정지)', ' (paused)') : '';
    pill.textContent = peerLabel(bot) + mutedTag;
    pill.addEventListener('click', () => {
     const on = pill.getAttribute('aria-pressed') === 'true';
     pill.setAttribute('aria-pressed', String(!on));
     const draft = ensureInspectorDraft(tk.assignees);
     if (!draft.assigneesDirty) draft.assignees = new Set(Array.isArray(tk.assignees) ? tk.assignees : []);
     if (!on) draft.assignees.add(bot.id); else draft.assignees.delete(bot.id);
     draft.assigneesDirty = true;
    });
    assigneesBox.append(pill);
   }
  }
 }

 const canFollowup = canSubmitTaskFollowup(tk, id => peerById.get(id));
 const fuInput = $('taskInspectorFollowupInput');
 const fuSubmit = $('taskInspectorFollowupSubmit');
 const fuHint = $('taskInspectorFollowupHint');
 if (fuInput) fuInput.disabled = !canFollowup;
 if (fuSubmit) fuSubmit.disabled = !canFollowup;
 if (fuHint) {
  fuHint.hidden = canFollowup;
  if (!canFollowup) {
   const assignees = Array.isArray(tk.assignees) ? tk.assignees.filter(Boolean) : [];
   fuHint.textContent = !assignees.length
    ? t('담당 봇이 지정되지 않아 후속 지시를 보낼 수 없습니다. 위에서 담당 봇을 선택하고 저장해 주세요.', 'No assignee set. Select at least one bot above and save to send a follow-up.')
    : t('모든 담당 봇이 일시정지 상태입니다. 일시정지를 해제한 뒤 후속 지시를 보내 주세요.', 'All assigned bots are paused (muted). Resume a bot before sending a follow-up.');
  }
 }
 const updatesBox = $('taskInspectorUpdates');
 if (updatesBox) {
  updatesBox.replaceChildren();
  const updates = Array.isArray(tk.updates) ? tk.updates : [];
  if (!updates.length) {
   updatesBox.append(el('p', 'form-note', t('아직 진행 기록이 없습니다.', 'No progress updates yet.')));
  } else {
   for (const u of updates.slice().reverse()) {
    const itemEl = el('div', 'task-log-item ' + text(u.kind || 'note'));
    const head = el('header');
    const who = u.kind === 'followup' ? t('나 · 후속 지시', 'Me · Follow-up') : (u.by && u.by !== 'dashboard' ? displayName(u.by) : t('메모', 'Note'));
    head.append(el('strong', '', who), el('span', '', localHourMinute(u.at) || relative(u.at)));
    itemEl.append(head, el('div', '', text(u.text)));
    updatesBox.append(itemEl);
   }
  }
 }
 if (typeof renderTaskInspectorChecklist === 'function') renderTaskInspectorChecklist(tk);
}
function openTaskInspector(taskId, triggerEl = null) {
 const tid = Number(taskId);
 let tk = boardTasks().find(x => Number(x.id) === tid);
 if (tk) ceoInboxPinnedTask = tk;
 else if (ceoInboxPinnedTask && Number(ceoInboxPinnedTask.id) === tid) tk = ceoInboxPinnedTask;
 const drawer = $('taskInspectorDrawer');
 if (!tk || !drawer) return;
 inspectorTaskId = tid;
 inspectorEditDraft = null;
 inspectorReturnFocus = triggerEl || document.activeElement;
 drawer.hidden = false;
 renderTaskInspectorIfOpen();
 requestAnimationFrame(() => {
  drawer.classList.add('open');
  if ($('taskInspectorTitle')) $('taskInspectorTitle').focus();
 });
}
function renderBoardListTable(visibleTasks, peerById, allTasksLength) {
 const table = $('boardListTable');
 if (!table) return;
 table.replaceChildren();
 const linkedById = typeof boardLinkedSchedulesByTaskId === 'function' ? boardLinkedSchedulesByTaskId() : null;
 const sorted = sortBoardTasks(visibleTasks, boardListSort.key, boardListSort.dir, linkedById);
 const paged = typeof paginateBoardList === 'function' ? paginateBoardList(sorted) : sorted;
 const thead = document.createElement('thead');
 const hr = document.createElement('tr');
 const thCb = document.createElement('th');
 thCb.style.width = '34px';
 const allCb = document.createElement('input');
 allCb.type = 'checkbox';
 allCb.className = 'task-select-cb';
 allCb.setAttribute('aria-label', t('이 페이지의 업무 모두 선택', 'Select all tasks on this page'));
 const allVisibleSelected = paged.length > 0 && paged.every(tk => selectedTaskIds.has(tk.id));
 allCb.checked = allVisibleSelected;
 allCb.addEventListener('click', ev => ev.stopPropagation());
 allCb.addEventListener('change', () => {
  if (allCb.checked) selectedTaskIds.selectAll(paged.map(x => x.id));
  else for (const tk of paged) selectedTaskIds.setSelected(tk.id, false);
  renderBoard();
 });
 thCb.append(allCb);
 hr.append(thCb);

 const makeSortTh = (key, label) => {
  const th = document.createElement('th');
  const active = boardListSort.key === key;
  th.setAttribute('aria-sort', active ? (boardListSort.dir === 'asc' ? 'ascending' : 'descending') : 'none');
  const btn = el('button', 'board-sort-btn', label + (active ? (boardListSort.dir === 'asc' ? ' ▲' : ' ▼') : ''));
  btn.type = 'button';
  btn.addEventListener('click', () => {
   if (boardListSort.key === key) boardListSort.dir = boardListSort.dir === 'asc' ? 'desc' : 'asc';
   else boardListSort = { key, dir: (key === 'title' || key === 'scheduled') ? 'asc' : 'desc' };
   persistBoardListSort();
   if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('board');   renderBoard();
  });
  th.append(btn);
  return th;
 };
 hr.append(
  makeSortTh('title', t('제목', 'Title')),
  makeSortTh('status', t('상태', 'Status')),
  makeSortTh('priority', t('우선순위', 'Priority')),
  el('th', '', t('담당 봇', 'Assignees')),
  makeSortTh('scheduled', t('일정', 'Schedule')), makeSortTh('updated', t('업데이트', 'Updated'))
 );
 thead.append(hr);
 table.append(thead);

 const tbody = document.createElement('tbody');
 if (!paged.length) {
  if (typeof renderBoardListPager === 'function') renderBoardListPager({ totalItems: 0 });
  const tr = document.createElement('tr');
  const td = document.createElement('td');
  td.colSpan = 7;
  const hasActiveFilter = Boolean(boardAssigneeFilter || boardSearchQuery.trim() || boardHighOnly || boardUnassignedOnly || boardHideDone || boardStatusFilter);
  const emptyBox = el('div', 'empty-state');
  emptyBox.append(el('p', 'empty', hasActiveFilter && allTasksLength ? t('필터 조건에 맞는 업무가 없습니다.', 'No tasks match active filters.') : t('등록된 업무가 없습니다.', 'No tasks yet.')));
  if (hasActiveFilter && allTasksLength) {
   const resetBtn = el('button', 'empty-state-cta', t('필터 초기화', 'Reset filters'));
   resetBtn.type = 'button';
   resetBtn.addEventListener('click', resetBoardFilters);
   emptyBox.append(resetBtn);
  }
  td.append(emptyBox);
  tr.append(td);
  tbody.append(tr);
  table.append(tbody);
  return;
 }

 const statusPillLabels = { queued: ['대기', 'Queued'], in_progress: ['진행', 'Active'], review: ['검토', 'Review'], done: ['완료', 'Done'] };
 for (const tk of paged) {
  const isSel = selectedTaskIds.has(tk.id);
  const tr = document.createElement('tr');
  tr.dataset.taskId = String(tk.id);
  tr.classList.add('board-list-row');
  if (isSel) tr.classList.add('is-selected');
  tr.addEventListener('click', ev => {
   if (ev.target.closest('input, select, button, label, a')) return;
   if (typeof openTaskInspector === 'function') openTaskInspector(tk.id, tr);
  });

  const tdCb = document.createElement('td');
  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.className = 'task-select-cb';
  cb.checked = isSel;
  cb.setAttribute('aria-label', t('업무 #' + tk.id + ' 선택', 'Select task #' + tk.id));
  cb.addEventListener('click', ev => ev.stopPropagation());
  cb.addEventListener('change', () => {
   selectedTaskIds.setSelected(tk.id, cb.checked);
   tr.classList.toggle('is-selected', cb.checked);
   renderBoardBulkBar();
  });
  tdCb.append(cb);

  const tdTitle = document.createElement('td');
  const titleWrap = el('div', 'board-list-title');
  titleWrap.append(el('span', 'board-list-id', '#' + tk.id), el('span', 'board-list-title-text', text(tk.title)));
  let metaText = text(tk.theme || '').trim();
  if (!metaText && typeof getTaskScheduleIndexState === 'function') {
   const schedIdx = getTaskScheduleIndexState();
   const linked = schedIdx && schedIdx.byTaskId instanceof Map ? schedIdx.byTaskId.get(Number(tk.id)) : null;
   metaText = text((Array.isArray(linked) && linked[0] && linked[0].theme) || '').trim();
  }
  if (!metaText && tk.room_id) {
   let roomMeta = null;
   if (typeof roomConfig === 'function') {
    try { roomMeta = roomConfig(tk.room_id); } catch {}
   }
   metaText = text((roomMeta && roomMeta.name) || tk.room_id).trim();
  }
  titleWrap.append(el('span', 'board-list-meta', metaText || t('개별 업무', 'Standalone task')));
  tdTitle.append(titleWrap);
  if (typeof createTaskScheduleChipButton === 'function') {
   const schedChip = createTaskScheduleChipButton(tk);
   if (schedChip) tdTitle.append(schedChip);
  }

  const tdStatus = document.createElement('td');
  const statusPills = el('div', 'board-list-status-pills');
  statusPills.setAttribute('role', 'group');
  statusPills.setAttribute('aria-label', t('업무 #' + tk.id + ' 상태 변경', 'Change status for task #' + tk.id));
  for (const st of BOARD_STATUSES) {
   const isCurrent = tk.status === st.id;
   const pair = statusPillLabels[st.id] || [st.ko, st.en];
   const pill = el('button', 'bl-st-pill bl-st-' + st.id + (isCurrent ? ' is-active' : ''), t(pair[0], pair[1]));
   pill.type = 'button';
   pill.dataset.status = st.id;
   pill.setAttribute('aria-pressed', String(isCurrent));
   pill.setAttribute('aria-label', t('업무 #' + tk.id + ' 상태를 ' + pair[0] + '(으)로 변경', 'Set task #' + tk.id + ' status to ' + pair[1]));
   pill.addEventListener('click', ev => {
    ev.stopPropagation();
    if (typeof moveTaskStatus === 'function') void moveTaskStatus(tk.id, st.id);
   });
   statusPills.append(pill);
  }
  tdStatus.append(statusPills);

  const tdPrio = document.createElement('td');
  const prio = String(tk.priority || 'normal').toLowerCase();
  const prioSpan = el('span', 'board-prio-pill' + (prio === 'high' ? ' is-high' : ''));
  if (prio === 'high') prioSpan.append(createKubaiIcon('flame', { size: 'sm' }));
  prioSpan.append(el('span', 'kub-lbl', prio === 'high' ? t('높음', 'High') : (prio === 'low' ? t('낮음', 'Low') : t('보통', 'Normal'))));
  tdPrio.append(prioSpan);

  const tdAssignees = document.createElement('td');
  const assignees = Array.isArray(tk.assignees) ? tk.assignees : [];
  if (assignees.length) {
   const aWrap = el('div', 'task-assignees');
   for (const aid of assignees) {
    const pObj = peerById.get(aid);
    const act = pObj ? peerActivity(pObj) : { state: 'idle' };
    const pill = el('span', 'task-bot-pill' + (act.state === 'working' ? ' working' : ''));
    const dot = el('i'); dot.style.background = act.state === 'working' ? 'var(--cyan)' : colorForEndpoint(aid);
    pill.append(dot, document.createTextNode(boardAssigneeLabel(aid)));
    aWrap.append(pill);
   }
   tdAssignees.append(aWrap);
  } else {
   tdAssignees.append(el('span', 'board-list-time', '—'));
  }

  const tdSched = el('td', 'board-list-time', typeof boardTaskChronoLabel === 'function' ? boardTaskChronoLabel(tk, linkedById, Date.now()) : '');
  const tdUpdated = document.createElement('td');
  const updatedStamp = tk.updated_at || tk.created_at;
  tdUpdated.append(el('span', 'board-list-time', typeof relative === 'function' ? relative(updatedStamp) : text(updatedStamp)));

  tr.append(tdCb, tdTitle, tdStatus, tdPrio, tdAssignees, tdSched, tdUpdated);
  if (typeof decorateBoardTaskTopic === 'function') decorateBoardTaskTopic(tr, tk); tbody.append(tr);
 }
 table.append(tbody);
}
function focusBoardTask(taskId, pushUrl = true) {
 const tid = Number(taskId);
 const tk = Number.isInteger(tid) && tid > 0 ? boardTasks().find(x => Number(x.id) === tid) : null;
 if (tk) {
  if (typeof resetBoardFiltersForRoute === 'function') resetBoardFiltersForRoute();
  if (typeof syncBoardListPageForTask === 'function') syncBoardListPageForTask(tid);
  boardMobileStatus = tk.status || 'in_progress';
  boardMobilePicked = true;
 }
 setBoardMode(true, pushUrl);
 if (Number.isInteger(tid) && tid > 0) {
  requestAnimationFrame(() => {
   const activeBoardContainer = (typeof boardGroupBy !== 'undefined' && boardGroupBy !== 'status' && $('boardSwimlanes'))
    ? $('boardSwimlanes')
    : $('boardColumns');
   const listTable = boardViewMode === 'list' ? $('boardListTable') : null;
   const timelineWrap = boardViewMode === 'timeline' ? $('boardTimelineWrap') : null;
   const target = listTable
    ? listTable.querySelector('tr[data-task-id="' + tid + '"]')
    : timelineWrap
    ? timelineWrap.querySelector('.btl-row[data-task-id="' + tid + '"]')
    : (activeBoardContainer && activeBoardContainer.querySelector('.task-card[data-task-id="' + tid + '"]'));
   if (target) {
    target.scrollIntoView({ behavior: 'smooth', block: 'center', inline: 'nearest' });
    target.classList.remove('board-focus-highlight');
    void target.offsetWidth;
    target.classList.add('board-focus-highlight');
    setTimeout(() => target.classList.remove('board-focus-highlight'), 2200);
   }
  });
 }
}
function setBoardMode(open, pushUrl = true) {
 boardOpen = !!open;
 document.body.classList.toggle('board-mode', boardOpen);
 const space = $('boardSpace'), btn = $('toggleBoard');
 if (space) space.hidden = !boardOpen;
 if (btn) {
  btn.setAttribute('aria-pressed', String(boardOpen));
  btn.title = boardOpen ? t('토폴로지로 돌아가기', 'Back to topology') : t('업무 현황판 열기', 'Open task board');
  updateBoardBadge();
 }
 if (pushUrl) {
  if (typeof writeWorkspaceRouteHash === 'function') {
   if (boardOpen) writeWorkspaceRouteHash('board', { push: true });
   else writeWorkspaceRouteHash('board', { clear: true, push: true });
  } else if (typeof history !== 'undefined' && history.replaceState) {
   try {
    if (boardOpen && !location.pathname.startsWith('/board') && location.hash !== '#board') {
     history.replaceState(null, '', location.pathname + location.search + '#board');
    } else if (!boardOpen && location.hash === '#board') {
     history.replaceState(null, '', location.pathname + location.search);
    }
   } catch {}
  }
 }
 if (boardOpen) {
  if (scheduleOpen && typeof setScheduleMode === 'function') setScheduleMode(false, false);
  if (typeof markOnboardingMilestone === 'function') markOnboardingMilestone('board');
  if (typeof syncTaskScheduleIndex === 'function' && displayed && displayed.schedules_summary) void syncTaskScheduleIndex(displayed.schedules_summary);
  renderBoard();
 } else {
  closeTaskInspector(false);
  if (typeof closeBoardExportMenu === 'function') closeBoardExportMenu(false);
  renderBoardBulkBar();
  requestAnimationFrame(() => {
   if (atFit && topologyBounds) { camera = fitCameraForBounds(topologyBounds, topologySize); fitRefWidth = camera.w; applyCamera(); }
   else renderTopology();
  });
 }
}
function syncBoardAutoToggle() {
 const autoCb = $('boardAutoToggle'); if (autoCb && displayed) autoCb.checked = displayed.auto_task_enabled === true;
 if ($('boardAutoHint')) $('boardAutoHint').textContent = t('기본값 꺼짐 · 켜면 모든 대화방 메시지가 업무로 자동 등록되고, 끄면 /일·/task 명령만 업무로 등록됩니다.', 'Default OFF · ON auto-registers every chat-room message as a task; OFF registers tasks only from /일 or /task commands.');
}
function renderBoardIfOpen() {
 syncBoardAutoToggle();
 if (boardOpen) renderBoard();
}
function handleBoardFilterChipClick(event) {
 const rawTarget = event && event.target;
 const start = rawTarget && rawTarget.nodeType === 1 ? rawTarget : rawTarget && rawTarget.parentNode;
 const btn = start && typeof start.closest === 'function' ? start.closest('.board-chip') : null;
 if (!btn || !btn.dataset) return;
 const quick = btn.dataset.quickFilter || '';
 let handled = true;
 if (quick === 'high') {
  boardHighOnly = !boardHighOnly;
 } else if (quick === 'unassigned') {
  boardUnassignedOnly = !boardUnassignedOnly;
  if (boardUnassignedOnly) boardAssigneeFilter = '';
 } else if (quick === 'hide_done') {
  boardHideDone = !boardHideDone;
 } else if (Object.prototype.hasOwnProperty.call(btn.dataset, 'assigneeId')) {
  boardAssigneeFilter = btn.dataset.assigneeId || '';
  boardUnassignedOnly = false;
 } else {
  handled = false;
 }
 if (!handled) return;
 if (typeof writeWorkspaceRouteHash === 'function') writeWorkspaceRouteHash('board');
 renderBoard();
}
function syncBoardFilterChips(filtersEl, allTasks) {
 if (!filtersEl) return;
 if (!filtersEl.dataset.delegatedBound) {
  filtersEl.dataset.delegatedBound = '1';
  filtersEl.addEventListener('click', handleBoardFilterChipClick);
 }
 const bots = botPeers();
 const activeCountByBot = new Map();
 let highCnt = 0, unassignedCnt = 0;
 for (const tk of allTasks) {
  const assignees = Array.isArray(tk.assignees) ? tk.assignees.filter(Boolean) : [];
  if (tk.status !== 'done') {
   for (const aid of assignees) activeCountByBot.set(aid, (activeCountByBot.get(aid) || 0) + 1);
   if (tk.priority === 'high') highCnt += 1;
   if (!assignees.length) unassignedCnt += 1;
  }
 }
 const openTotal = allTasks.filter(x => x.status !== 'done').length;
 const filtersSig = JSON.stringify([
  typeof lang !== 'undefined' ? lang : '',
  boardHighOnly,
  boardUnassignedOnly,
  boardHideDone,
  boardAssigneeFilter,
  highCnt,
  unassignedCnt,
  openTotal,
  bots.map(b => b.id + ':' + peerLabel(b) + ':' + (activeCountByBot.get(b.id) || 0)),
 ]);
 if (filtersEl.dataset.renderSig === filtersSig) return;
 filtersEl.dataset.renderSig = filtersSig;
 filtersEl.replaceChildren();
 const addQuickChip = (key, label, active, cnt) => {
  const b = el('button', 'board-chip');
  b.type = 'button';
  b.dataset.quickFilter = key;
  b.setAttribute('aria-pressed', String(Boolean(active)));
  b.append(document.createTextNode(label + (cnt != null && cnt > 0 ? ' · ' + cnt : '')));
  filtersEl.append(b);
 };
 addQuickChip('high', t('🔥 긴급', '🔥 High'), boardHighOnly, highCnt);
 addQuickChip('unassigned', t('👤 미배정', '👤 Unassigned'), boardUnassignedOnly, unassignedCnt);
 addQuickChip('hide_done', t('🙈 완료 숨김', '🙈 Hide Done'), boardHideDone, null);
 filtersEl.append(el('span', 'board-filter-sep'));
 const addChip = (id, label, color, cnt) => {
  const b = el('button','board-chip');
  b.type = 'button';
  b.dataset.assigneeId = id;
  b.setAttribute('aria-pressed', String(boardAssigneeFilter === id && !boardUnassignedOnly));
  if (color) { const d = el('i'); d.style.background = color; b.append(d); }
  b.append(document.createTextNode(label + (cnt > 0 ? ' · ' + cnt : '')));
  filtersEl.append(b);
 };
 addChip('', t('전체','All'), '', openTotal);
 for (const bot of bots) {
  addChip(bot.id, peerLabel(bot), colorForEndpoint(bot.id), activeCountByBot.get(bot.id) || 0);
 }
}
function renderBoard() {
 const focusedFollowup = document.activeElement && document.activeElement.matches && document.activeElement.matches('.task-followup-form input')
  ? { taskId: openFollowupTaskId, val: document.activeElement.value }
  : null;
 const allTasks = boardTasks();
 selectedTaskIds.prune(allTasks.map(x => x.id));
 const boardContentSig = computeBoardContentSig(allTasks);
 const boardSpace = $('boardSpace');
 const skipBoardContentRebuild = Boolean(boardSpace && boardSpace.dataset.boardContentSig === boardContentSig);
 if (boardActiveControl() && !boardRenderFlushInProgress && !skipBoardContentRebuild) {
  boardRenderDeferred = true;
  bindBoardRenderDeferFlush();
  return;
 }
 if (boardSpace) boardSpace.dataset.boardContentSig = boardContentSig;
 syncBoardAutoToggle();

 if ($('boardViewKanbanBtn')) $('boardViewKanbanBtn').setAttribute('aria-pressed', String(boardViewMode === 'board'));
 if ($('boardViewListBtn')) $('boardViewListBtn').setAttribute('aria-pressed', String(boardViewMode === 'list'));
 if ($('boardViewTimeline')) $('boardViewTimeline').setAttribute('aria-pressed', String(boardViewMode === 'timeline'));
 renderBoardSavedViewsBar();
 if (typeof renderBoardAnalyticsStrip === 'function') renderBoardAnalyticsStrip(allTasks);

 // Quick filters + Assignee filter chips
 const filtersEl = $('boardFilters');
 syncBoardFilterChips(filtersEl, allTasks);

 const baseVisible = filterBoardTasksWithStatus(allTasks, {
  assigneeFilter: boardAssigneeFilter,
  highOnly: boardHighOnly,
  unassignedOnly: boardUnassignedOnly,
  hideDone: boardHideDone,
  statusFilter: boardStatusFilter,
  query: boardSearchQuery,
  resolveName: displayName,
 });
 if (typeof syncBoardMultiFilterUi === 'function') syncBoardMultiFilterUi();
 const visible = (typeof applyBoardMultiFilter === 'function' && typeof boardMultiFilterCriteria !== 'undefined')
  ? applyBoardMultiFilter(baseVisible, boardMultiFilterCriteria)
  : baseVisible;
 lastFilteredBoardTasks = visible;
 const isListMode = boardViewMode === 'list';
 const isTimelineMode = boardViewMode === 'timeline';
 const isSwimlaneMode = !isListMode && !isTimelineMode && typeof boardGroupBy !== 'undefined' && boardGroupBy !== 'status';
 const colsWrap = $('boardColumns');
 const swimWrap = $('boardSwimlanes');
 const listWrap = $('boardListWrap');
 const timelineWrap = $('boardTimelineWrap');
 if (typeof syncBoardGroupByUi === 'function') syncBoardGroupByUi();
 if (colsWrap) {
  colsWrap.hidden = isListMode || isTimelineMode || isSwimlaneMode;
  colsWrap.classList.toggle('hide-done', boardHideDone);
 }
 if (swimWrap) swimWrap.hidden = !isSwimlaneMode;
 if (listWrap) listWrap.hidden = !isListMode;
 if (typeof renderBoardListPager === 'function' && !isListMode) renderBoardListPager(null);
 if (timelineWrap) timelineWrap.hidden = !isTimelineMode;

 const grouped = {queued:[], in_progress:[], review:[], done:[]};
 for (const tk of visible) {
  (grouped[tk.status] || grouped.queued).push(tk);
 }
 if (!boardMobilePicked) {
  if (grouped.review.length) boardMobileStatus = 'review';
  else if (grouped.in_progress.length) boardMobileStatus = 'in_progress';
  else if (grouped.queued.length) boardMobileStatus = 'queued';
  else boardMobileStatus = 'done';
 }

 const summaryEl = $('boardSummary');
 if (summaryEl) {
  summaryEl.textContent = t(
   '진행 중 ' + grouped.in_progress.length + ' · 확인 필요 ' + grouped.review.length + ' · 대기 ' + grouped.queued.length + ' · 완료 ' + grouped.done.length,
   'In progress ' + grouped.in_progress.length + ' · Review ' + grouped.review.length + ' · Queued ' + grouped.queued.length + ' · Done ' + grouped.done.length
  );
 }

 // Mobile status tabs
 const mobTabs = $('boardMobileTabs');
 if (mobTabs) {
  mobTabs.hidden = isListMode || isTimelineMode || isSwimlaneMode;
  mobTabs.replaceChildren();
  for (const st of [BOARD_STATUSES[2], BOARD_STATUSES[1], BOARD_STATUSES[0], BOARD_STATUSES[3]]) {
   const tb = el('button','');
   tb.type = 'button';
   tb.append(createKubaiIcon(st.kubIcon || 'board', { size: 'sm' }), el('span', 'kub-lbl', t(st.ko, st.en) + ' (' + grouped[st.id].length + ')'));
   tb.setAttribute('role','tab');
   tb.setAttribute('aria-selected', String(boardMobileStatus === st.id));
   tb.addEventListener('click',() => { boardMobileStatus = st.id; boardMobilePicked = true; renderBoard(); });
   mobTabs.append(tb);
  }
 }

 const peerById = new Map(peers().map(p => [p.id, p]));
 if (isListMode) {
  if (!skipBoardContentRebuild) renderBoardListTable(visible, peerById, allTasks.length);
  renderBoardBulkBar();
  renderTaskInspectorIfOpen();
  if (typeof renderSplitPaneIfOpen === 'function') renderSplitPaneIfOpen();
  return;
 }
 if (isTimelineMode && typeof renderBoardTimeline === 'function') {
  if (!skipBoardContentRebuild) renderBoardTimeline(visible, peerById, allTasks.length);
  renderBoardBulkBar();
  renderTaskInspectorIfOpen();
  if (typeof renderSplitPaneIfOpen === 'function') renderSplitPaneIfOpen();
  return;
 }
 const createBoardCard = tk => {
  const isSelected = selectedTaskIds.has(tk.id);
  const card = el('article','task-card' + (tk.priority === 'high' ? ' high' : '') + (isSelected ? ' is-selected' : ''));
  card.dataset.taskId = String(tk.id);
  card.draggable = true;
  card.tabIndex = 0;
  card.addEventListener('dragstart', ev => {
   draggedTaskId = tk.id;
   card.classList.add('dragging');
   if (ev.dataTransfer) {
    ev.dataTransfer.effectAllowed = 'move';
    ev.dataTransfer.setData('application/x-peers-task', String(tk.id));
    ev.dataTransfer.setData('text/plain', String(tk.id));
   }
   if (typeof setBoardScheduleDropStripVisible === 'function') setBoardScheduleDropStripVisible(true);
  });
  card.addEventListener('dragend', () => {
   card.classList.remove('dragging');
   draggedTaskId = null;
   if (typeof setBoardScheduleDropStripVisible === 'function') setBoardScheduleDropStripVisible(false);
   lastDragEndAt = Date.now();
   for (const c of document.querySelectorAll('.board-col.drop-active')) c.classList.remove('drop-active');
  });
  card.addEventListener('click', ev => {
   if (Date.now() - lastDragEndAt < 150) return;
   if (ev.target.closest('button, input, label, a, summary, details, .task-acts, .task-followup-form, .task-select-cb')) return;
   openTaskInspector(tk.id, card);
  });
  card.addEventListener('keydown', ev => {
   if (ev.altKey && !ev.ctrlKey && !ev.metaKey && (ev.key === 'ArrowLeft' || ev.key === 'ArrowRight')) {
    const nextSt = adjacentBoardStatus(tk.status, ev.key === 'ArrowRight' ? 1 : -1);
    if (nextSt) {
     ev.preventDefault();
     ev.stopPropagation();
     void moveTaskStatus(tk.id, nextSt, { restoreFocus: true });
    }
    return;
   }
   if ((ev.key === 'Enter' || ev.key === ' ') && ev.target === card) {
    ev.preventDefault();
    openTaskInspector(tk.id, card);
   }
  });

  const meta = el('div','task-card-meta');
  const metaLeft = el('span','task-card-meta-left');
  const selCb = document.createElement('input');
  selCb.type = 'checkbox';
  selCb.className = 'task-select-cb';
  selCb.draggable = false;
  selCb.checked = isSelected;
  selCb.setAttribute('aria-label', t('업무 #' + tk.id + ' 선택', 'Select task #' + tk.id));
  selCb.addEventListener('mousedown', ev => ev.stopPropagation());
  selCb.addEventListener('click', ev => ev.stopPropagation());
  selCb.addEventListener('change', () => {
   selectedTaskIds.setSelected(tk.id, selCb.checked);
   card.classList.toggle('is-selected', selCb.checked);
   renderBoardBulkBar();
  });
  metaLeft.append(selCb, el('span','','#' + tk.id));
  if (tk.auto_created) metaLeft.append(el('span','task-tag',t('자동','auto')));
  if (tk.priority === 'high') metaLeft.append(el('span','task-tag high',t('높음','high')));
  const clStats = typeof parseMarkdownChecklist === 'function' ? parseMarkdownChecklist(tk.description) : { total: 0, done: 0 };
  if (clStats.total > 0) {
   const clBadge = el('span', 'task-tag task-cl-badge' + (clStats.done === clStats.total ? ' is-complete' : ''));
   clBadge.append(createKubaiIcon('check', { size: 'sm' }), el('span', 'kub-lbl', clStats.done + '/' + clStats.total));
   clBadge.title = t('하위 체크리스트 ' + clStats.done + '/' + clStats.total + ' 완료', 'Subtasks ' + clStats.done + '/' + clStats.total + ' completed');
   metaLeft.append(clBadge);
  }
  const assignees = Array.isArray(tk.assignees) ? tk.assignees : [];
  const responded = Array.isArray(tk.responded) ? tk.responded : [];
  if (assignees.length > 1) {
   metaLeft.append(el('span','task-tag prog', responded.length + '/' + assignees.length + t(' 응답',' replied')));
  }
  const updates = Array.isArray(tk.updates) ? tk.updates : [];
  if (updates.length > 1) {
   metaLeft.append(el('span','task-tag', updates.length + t('회 업데이트',' updates')));
  }
  if (typeof createTaskScheduleChipButton === 'function') {
   const schedChip = createTaskScheduleChipButton(tk);
   if (schedChip) metaLeft.append(schedChip);
  }
  meta.append(metaLeft, el('time','',relative(tk.updated_at || tk.created_at)));
  card.append(meta);

  const title = el('h3','task-title',text(tk.title));
  title.addEventListener('click', ev => {
   ev.stopPropagation();
   if (Date.now() - lastDragEndAt < 150) return;
   openTaskInspector(tk.id, title);
  });
  card.append(title);

  if (assignees.length) {
   const aWrap = el('div','task-assignees');
   for (const aid of assignees) {
    const pObj = peerById.get(aid);
    const act = pObj ? peerActivity(pObj) : {state:'idle'};
    const isResp = responded.includes(aid);
    const pill = el('span','task-bot-pill' + (act.state === 'working' ? ' working' : (isResp ? ' responded' : '')));
    const dot = el('i'); dot.style.background = act.state === 'working' ? 'var(--cyan)' : colorForEndpoint(aid);
    pill.append(dot, document.createTextNode(boardAssigneeLabel(aid) + (isResp && assignees.length > 1 ? ' ✓' : '')));
    aWrap.append(pill);
   }
   card.append(aWrap);
  }

  if (text(tk.latest_update).trim()) {
   card.append(el('p','task-update',text(tk.latest_update)));
  } else if (text(tk.description).trim() && text(tk.description).trim() !== text(tk.title).trim()) {
   card.append(el('p','task-update',text(tk.description)));
  }

  if (updates.length > 1) {
   const det = el('details','task-log');
   if (expandedTaskLogs.has(tk.id)) det.open = true;
   det.addEventListener('toggle',() => {
    if (det.open) expandedTaskLogs.add(tk.id);
    else expandedTaskLogs.delete(tk.id);
   });
   det.append(el('summary','',t('📝 진행 기록 (' + updates.length + '건)','📝 Progress log (' + updates.length + ')')));
   const logList = el('div','task-log-list');
   for (const u of updates.slice().reverse()) {
    const itemEl = el('div','task-log-item ' + text(u.kind || 'note'));
    const head = el('header');
    const who = u.kind === 'followup' ? t('나 · 후속 지시','Me · Follow-up') : (u.by && u.by !== 'dashboard' ? displayName(u.by) : t('메모','Note'));
    head.append(el('strong','',who), el('span','',localHourMinute(u.at) || relative(u.at)));
    itemEl.append(head, el('div','',text(u.text)));
    logList.append(itemEl);
   }
   det.append(logList);
   card.append(det);
  }

  const acts = el('div','task-acts');
  const makeActGroup = (modClass, ariaKo, ariaEn, labelKo, labelEn) => {
   const grp = el('div', 'task-act-group ' + modClass);
   grp.setAttribute('role', 'group');
   grp.setAttribute('aria-label', t(ariaKo, ariaEn));
   if (labelKo || labelEn) {
    const lbl = el('span', 'task-act-label', t(labelKo, labelEn));
    lbl.setAttribute('aria-hidden', 'true');
    grp.append(lbl);
   }
   return grp;
  };
  const commBtns = [];
  if (assignees.length || tk.room_id) {
   const goChat = el('button', 'task-act-btn');
   goChat.type = 'button';
   const goChatLbl = el('span', 'kub-lbl', t('주제 대화방', 'Topic Chat'));
   goChat.append(createKubaiIcon('chat', { size: 'sm' }), goChatLbl);
   goChat.title = t('이 업무 전용 주제 대화방 열기','Open dedicated topic chat room for this task');
   goChat.addEventListener('click',async () => {
    if (tk.room_id && isTaskRoomId(String(tk.room_id))) {
     const jumpId = tk.latest_message_id || tk.source_message_id;
     openMessengerRoom(tk.room_id, { explicitJump: Boolean(jumpId) });
     if (jumpId) setTimeout(() => jumpToMessageBubble(jumpId), 220);
     return;
    }
    if (!assignees.length && tk.room_id) {
     const jumpId = tk.latest_message_id || tk.source_message_id;
     openMessengerRoom(tk.room_id, { explicitJump: Boolean(jumpId) });
     if (jumpId) setTimeout(() => jumpToMessageBubble(jumpId), 220);
     return;
    }
    const prevLabel = goChatLbl.textContent;
    goChat.disabled = true;
    goChatLbl.textContent = t('여는 중…','Opening…');
    try {
     const res = await api('/api/tasks/' + tk.id + '/room', {method:'POST', body:JSON.stringify({})});
     await refresh();
     const targetRoomId = (res && res.room && res.room.id) || (res && res.room_id) || ('task:' + tk.id);
     const jumpId = tk.latest_message_id || tk.source_message_id;
     openMessengerRoom(targetRoomId, { explicitJump: Boolean(jumpId) });
     if (jumpId) setTimeout(() => jumpToMessageBubble(jumpId), 220);
    } catch (error) {
     showToast((error && error.message) ? error.message : t('주제 대화방 열기 실패','Failed to open topic chat room'), 'warn');
    } finally {
     goChat.disabled = false;
     goChatLbl.textContent = prevLabel;
    }
   });
   commBtns.push(goChat);
  }
  if (assignees.length && tk.status !== 'done') {
   const fuBtn = el('button', 'task-act-btn');
   fuBtn.type = 'button';
   fuBtn.append(createKubaiIcon('reply', { size: 'sm' }), el('span', 'kub-lbl', t('이어서', 'Follow-up')));
   fuBtn.title = t('이 업무를 담당 봇에게 바로 이어서 지시','Send a follow-up instruction for this task');
   fuBtn.setAttribute('aria-pressed', String(openFollowupTaskId === tk.id));
   fuBtn.addEventListener('click',() => {
    openFollowupTaskId = openFollowupTaskId === tk.id ? null : tk.id;
    renderBoard();
    if (openFollowupTaskId === tk.id) {
     const scope = (typeof boardGroupBy !== 'undefined' && boardGroupBy !== 'status' && $('boardSwimlanes')) ? $('boardSwimlanes') : $('boardColumns');
     const inp = scope && scope.querySelector('.task-card[data-task-id="' + tk.id + '"] .task-followup-form input');
     if (inp) inp.focus();
    }
   });
   commBtns.push(fuBtn);
  }
  if (commBtns.length) {
   const commGroup = makeActGroup('task-act-group--comm', '대화 및 지시', 'Chat & Follow-up', '대화', 'Chat');
   commGroup.append(...commBtns);
   acts.append(commGroup);
  }
  const moveBtn = (iconName, label, nextStatus) => {
   const b = el('button', 'task-act-btn task-act-status-btn');
   b.type = 'button';
   b.append(createKubaiIcon(iconName, { size: 'sm' }), el('span', 'kub-lbl', label));
   b.addEventListener('click',async () => {
    b.disabled = true;
    try { await api('/api/tasks/' + tk.id, {method:'PATCH', body:JSON.stringify({status:nextStatus})}); await refresh(); }
    catch {}
    finally { b.disabled = false; }
   });
   return b;
  };
  const statusGroup = makeActGroup('task-act-group--status', '상태 변경', 'Change status', '상태', 'Status');
  if (tk.status === 'queued') {
   statusGroup.append(moveBtn('play', t('시작','Start'), 'in_progress'), moveBtn('check', t('완료','Done'), 'done'));
  } else if (tk.status === 'in_progress') {
   statusGroup.append(moveBtn('eye', t('확인','Review'), 'review'), moveBtn('check', t('완료','Done'), 'done'));
  } else if (tk.status === 'review') {
   statusGroup.append(moveBtn('refresh', t('진행','In Progress'), 'in_progress'), moveBtn('check', t('완료','Done'), 'done'));
  } else {
   statusGroup.append(moveBtn('refresh', t('재오픈','Reopen'), 'in_progress'));
  }
  acts.append(statusGroup);
  const manageGroup = makeActGroup('task-act-group--manage', '업무 관리', 'Manage task');
  const editBtn = el('button', 'task-act-btn task-act-icon-btn');
  editBtn.type = 'button';
  editBtn.append(createKubaiIcon('edit', { size: 'sm' }));
  editBtn.title = t('업무 편집','Edit task');
  editBtn.setAttribute('aria-label', editBtn.title);
  editBtn.addEventListener('click',() => openTaskDialog(tk));
  const delBtn = el('button', 'task-act-btn task-act-icon-btn task-act-danger');
  delBtn.type = 'button';
  delBtn.append(createKubaiIcon('trash', { size: 'sm' }));
  delBtn.title = t('업무 삭제','Delete task');
  delBtn.setAttribute('aria-label', delBtn.title);
  delBtn.addEventListener('click',async () => {
   const confirmed = window.confirm(t(
    '업무 #' + tk.id + ' "' + text(tk.title) + '"을(를) 삭제할까요?\n(연결된 주제 대화방도 함께 닫힙니다)',
    'Delete task #' + tk.id + ' "' + text(tk.title) + '"?\n(Its topic chat room will also be archived.)'
   ));
   if (!confirmed) return;
   delBtn.disabled = true;
   try {
    await api('/api/tasks/' + tk.id, {method:'DELETE'});
    if (ceoInboxPinnedTask && Number(ceoInboxPinnedTask.id) === Number(tk.id)) ceoInboxPinnedTask = null;
    if (openFollowupTaskId === tk.id) openFollowupTaskId = null;
    if (activeRoomId === 'task:' + tk.id) activeRoomId = 'all';
    await refresh();
   } catch { delBtn.disabled = false; }
  });
  manageGroup.append(editBtn, delBtn);
  acts.append(manageGroup);
  card.append(acts);

  if (openFollowupTaskId === tk.id) {
   const fForm = el('form','task-followup-form');
   const fInput = el('input');
   fInput.type = 'text';
   fInput.required = true;
   fInput.maxLength = 1000;
   fInput.placeholder = t('담당 봇에게 이어서 지시할 내용…','Follow-up instruction to assigned bot(s)…');
   fInput.addEventListener('keydown',ev => {
    if (ev.key === 'Escape') {
     ev.preventDefault();
     ev.stopPropagation();
     openFollowupTaskId = null;
     renderBoard();
    }
   });
   const fSend = el('button','primary',t('전송','Send'));
   fSend.type = 'submit';
   const fCancel = el('button','',t('취소','Cancel'));
   fCancel.type = 'button';
   fCancel.addEventListener('click',() => {
    openFollowupTaskId = null;
    renderBoard();
   });
   fForm.addEventListener('submit',async ev => {
    ev.preventDefault();
    const txt = fInput.value.trim(); if (!txt) return;
    fSend.disabled = true;
    fCancel.disabled = true;
    try {
     const me = mePeer();
     await api('/api/tasks/' + tk.id + '/followup', {method:'POST', body:JSON.stringify({text:txt, ...(me ? {from_id:me.id} : {})})});
     openFollowupTaskId = null;
     expandedTaskLogs.add(tk.id);
     showToast(t('💬 업무 #' + tk.id + ' 주제 대화방으로 전송했습니다', '💬 Sent to Task #' + tk.id + ' topic chat room'), 'success');
     await refresh();
    } catch (error) {
     fSend.disabled = false;
     fCancel.disabled = false;
     showToast((error && error.message) ? error.message : t('후속 지시 전송 실패','Failed to send follow-up'), 'warn');
    }
   });
   fForm.append(fInput, fSend, fCancel);
   if (focusedFollowup && focusedFollowup.taskId === tk.id) fInput.value = focusedFollowup.val;
   card.append(fForm);
  }
  if (typeof decorateBoardTaskTopic === 'function') decorateBoardTaskTopic(card, tk); return card;
 };

 if (isSwimlaneMode && typeof renderBoardSwimlanes === 'function') {
  if (!skipBoardContentRebuild) renderBoardSwimlanes(visible, allTasks.length, createBoardCard);
  if (focusedFollowup && focusedFollowup.taskId && $('boardSwimlanes')) {
   const restoreInp = $('boardSwimlanes').querySelector('.task-card[data-task-id="' + focusedFollowup.taskId + '"] .task-followup-form input');
   if (restoreInp) { restoreInp.focus(); restoreInp.setSelectionRange(restoreInp.value.length, restoreInp.value.length); }
  }
  renderBoardBulkBar();
  renderTaskInspectorIfOpen();
  if (typeof renderSplitPaneIfOpen === 'function') renderSplitPaneIfOpen();
  return;
 }

 for (const st of BOARD_STATUSES) {
  const col = $('boardColumns').querySelector('.board-col[data-status="' + st.id + '"]');
  if (col) col.classList.toggle('mobile-active', boardMobileStatus === st.id);
  const cntEl = $(st.cntId), bodyEl = $(st.bodyId);
  const list = grouped[st.id];
  if (cntEl) cntEl.textContent = String(list.length);
  if (!bodyEl) continue;
  if (skipBoardContentRebuild) continue;
  bodyEl.replaceChildren();
  if (!list.length) {
   const hasActiveFilter = Boolean(boardAssigneeFilter || boardSearchQuery.trim() || boardHighOnly || boardUnassignedOnly || boardHideDone || boardStatusFilter);
   const emptyBox = el('div', 'empty-state');
   emptyBox.append(el('p','empty', hasActiveFilter && allTasks.length ? t('필터 조건에 맞는 업무가 없습니다.','No tasks match active filters.') : t('항목이 없습니다.','No tasks here.')));
   if (hasActiveFilter && allTasks.length) {
    const resetBtn = el('button', 'empty-state-cta', t('필터 초기화', 'Reset filters'));
    resetBtn.type = 'button';
    resetBtn.addEventListener('click', resetBoardFilters);
    emptyBox.append(resetBtn);
   } else {
    const addBtn = el('button', 'empty-state-cta', t('+ 새 업무 추가', '+ New task'));
    addBtn.type = 'button';
    addBtn.addEventListener('click', () => {
     if ($('boardQuickAddInput')) $('boardQuickAddInput').focus();
     else openTaskDialog(null);
    });
    emptyBox.append(addBtn);
   }
   bodyEl.append(emptyBox);
   continue;
  }
  for (const tk of list) {
   bodyEl.append(createBoardCard(tk));
  }
 }
 if (focusedFollowup && focusedFollowup.taskId) {
  const restoreInp = $('boardColumns').querySelector('.task-card[data-task-id="' + focusedFollowup.taskId + '"] .task-followup-form input');
  if (restoreInp) { restoreInp.focus(); restoreInp.setSelectionRange(restoreInp.value.length, restoreInp.value.length); }
 }
 renderBoardBulkBar();
 renderTaskInspectorIfOpen();
 if (typeof renderSplitPaneIfOpen === 'function') renderSplitPaneIfOpen();
}
function openTaskDialog(existing = null) {
 const dlg = $('taskDialog'); if (!dlg) return;
 $('taskEditId').value = existing ? String(existing.id) : '';
 $('taskDialogTitle').textContent = existing ? t('업무 편집 #' + existing.id, 'Edit Task #' + existing.id) : t('새 업무 등록', 'New Task');
 $('taskDialogDesc').textContent = existing
  ? t('업무 제목, 상태, 담당 리드를 수정합니다.', 'Update task details, status, or lead bot.')
  : t('현황판에 업무를 등록하고 필요 시 담당 리드에게 전용 주제 대화방으로 바로 지시를 전송합니다.', 'Create a task and optionally dispatch it to the lead bot in a dedicated topic room.');
 if ($('taskAssigneesLbl')) $('taskAssigneesLbl').textContent = t('담당 리드 (1명 선택)', 'Lead Bot (Select 1)');
 if ($('taskDispatchLbl')) $('taskDispatchLbl').textContent = t('등록하면서 담당 리드에게 전용 대화방으로 바로 지시 전송', 'Dispatch to lead bot in a dedicated topic room immediately');
 $('taskTitleInput').value = existing ? text(existing.title) : '';
 $('taskDescInput').value = existing ? text(existing.description) : '';
 $('taskStatusSelect').value = existing ? existing.status : 'queued';
 $('taskPrioritySelect').value = existing ? (existing.priority || 'normal') : 'normal';
 $('taskUpdateWrap').hidden = !existing;
 $('taskUpdateInput').value = existing ? text(existing.latest_update) : '';
 $('taskDispatchWrap').hidden = !!existing;
 $('taskDispatchCheck').checked = !existing;
 status('taskDialogError', '');
 const picks = $('taskAssigneePicks'); picks.replaceChildren();
 const initialLead = existing
  ? ((Array.isArray(existing.assignees) && existing.assignees[0]) ? String(existing.assignees[0]) : '')
  : (boardAssigneeFilter ? String(boardAssigneeFilter) : '');
 const setSelectedLead = (leadId) => {
  picks.dataset.selectedLead = leadId || '';
  for (const btn of picks.querySelectorAll('.task-lead-opt')) {
   const isSel = (btn.dataset.leadId || '') === (leadId || '');
   btn.classList.toggle('selected', isSel);
   btn.setAttribute('aria-checked', String(isSel));
   btn.tabIndex = isSel ? 0 : -1;
  }
 };
 const makeLeadOption = ({ id, label, isOnline, isNone }) => {
  const btn = el('button', 'task-lead-opt' + (!isNone && !isOnline ? ' offline' : ''));
  btn.type = 'button';
  btn.setAttribute('role', 'radio');
  btn.dataset.leadId = id;
  btn.append(el('span', 'task-lead-radio'));
  if (!isNone) btn.append(el('i', isOnline ? 'task-lead-dot' : 'task-lead-dot off'));
  btn.append(el('span', 'task-lead-name', label));
  if (!isNone && !isOnline) btn.append(el('span', 'task-lead-off', 'OFF'));
  btn.addEventListener('click', () => setSelectedLead(id));
  btn.addEventListener('keydown', (e) => {
   if (e.key !== 'ArrowRight' && e.key !== 'ArrowDown' && e.key !== 'ArrowLeft' && e.key !== 'ArrowUp') return;
   e.preventDefault();
   const opts = [...picks.querySelectorAll('.task-lead-opt')];
   const idx = opts.indexOf(btn);
   if (idx < 0 || !opts.length) return;
   const delta = (e.key === 'ArrowRight' || e.key === 'ArrowDown') ? 1 : -1;
   const next = opts[(idx + delta + opts.length) % opts.length];
   setSelectedLead(next.dataset.leadId || '');
   next.focus();
  });
  return btn;
 };
 picks.append(makeLeadOption({ id: '', label: t('미지정', 'Unassigned'), isOnline: true, isNone: true }));
 const allBots = assignableBotsWithHubBot();
 for (const bot of allBots) {
  picks.append(makeLeadOption({ id: bot.id, label: peerLabel(bot), isOnline: online(bot), isNone: false }));
 }
 const validLead = initialLead && allBots.some(b => b.id === initialLead) ? initialLead : '';
 setSelectedLead(validLead);
 if (typeof syncTaskTemplateDialogUi === 'function') syncTaskTemplateDialogUi(existing);
 if (!dlg.open) dlg.showModal();
 $('taskTitleInput').focus();
}
$('toggleBoard').addEventListener('click',() => setBoardMode(!boardOpen));
$('ktmTaskToggle').addEventListener('click',() => {
 const btn = $('ktmTaskToggle');
 const next = btn.getAttribute('aria-pressed') !== 'true';
 btn.setAttribute('aria-pressed', String(next));
 syncKtmTaskToggleIndicator();
 if (typeof syncKtmComposerToolsPopover === 'function') syncKtmComposerToolsPopover();
});
$('boardBackBtn').addEventListener('click',() => setBoardMode(false));
$('boardNewBtn').addEventListener('click',() => openTaskDialog(null));
const boardSearchDebounce = createDebouncedInputHandler(() => { boardSearchQuery = $('boardSearch').value; writeWorkspaceRouteHash('board'); renderBoard(); }, 120);
$('boardSearch').addEventListener('input',() => boardSearchDebounce.trigger(!$('boardSearch').value)); $('boardSearch').addEventListener('keydown',e => { if (e.key === 'Enter' || e.key === 'Escape') boardSearchDebounce.flush(); });
if ($('boardQuickAddPriority')) {
 $('boardQuickAddPriority').addEventListener('click', () => {
  boardQuickAddHigh = !boardQuickAddHigh;
  $('boardQuickAddPriority').setAttribute('aria-pressed', String(boardQuickAddHigh));
 });
}
if ($('boardQuickAddForm')) {
 $('boardQuickAddForm').addEventListener('submit', async event => {
  event.preventDefault();
  const inp = $('boardQuickAddInput'), submitBtn = $('boardQuickAddSubmit');
  if (!inp) return;
  const title = inp.value.trim();
  if (!title) { inp.focus(); return; }
  const priority = boardQuickAddHigh ? 'high' : 'normal';
  if (submitBtn) submitBtn.disabled = true;
  try {
   const me = mePeer();
   const payload = {
    title,
    status: 'queued',
    priority,
    dispatch: false,
    ...(me ? { from_id: me.id } : {}),
   };
   await api('/api/tasks', { method: 'POST', body: JSON.stringify(payload) });
   inp.value = '';
   boardQuickAddHigh = false;
   if ($('boardQuickAddPriority')) $('boardQuickAddPriority').setAttribute('aria-pressed', 'false');
   await refresh();
   renderBoard();
   showToast(t('업무가 추가되었습니다: ' + clipText(title, 48), 'Task added: ' + clipText(title, 48)), 'success');
  } catch (error) {
   showToast((error && error.message) ? error.message : t('업무 추가 실패', 'Failed to add task'), 'warn');
  } finally {
   if (submitBtn) submitBtn.disabled = false;
   inp.focus();
  }
 });
}
if ($('boardScheduleDropStrip')) {
 const strip = $('boardScheduleDropStrip');
 strip.addEventListener('dragover', ev => {
  ev.preventDefault();
  if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'copy';
  strip.classList.add('is-drop-target');
 });
 strip.addEventListener('dragleave', ev => {
  if (!ev.relatedTarget || !strip.contains(ev.relatedTarget)) strip.classList.remove('is-drop-target');
 });
 strip.addEventListener('drop', ev => {
  ev.preventDefault();
  strip.classList.remove('is-drop-target');
  const rawTask = ev.dataTransfer ? (ev.dataTransfer.getData('application/x-peers-task') || ev.dataTransfer.getData('text/plain')) : '';
  const firstSlot = strip.querySelector('.board-schedule-quick-slot[data-slot-iso]');
  const botId = $('boardScheduleDropBot') ? $('boardScheduleDropBot').value : '';
  if (firstSlot) void createScheduleTimeblockFromTask(rawTask, botId, firstSlot.getAttribute('data-slot-iso'));
 });
}
$('boardAutoToggle').addEventListener('change',async () => {
 const enabled = $('boardAutoToggle').checked;
 try { await api('/api/settings', {method:'PATCH', body:JSON.stringify({auto_task_enabled: enabled})}); await refresh(); }
 catch { $('boardAutoToggle').checked = !enabled; }
});
if ($('boardViewKanbanBtn')) $('boardViewKanbanBtn').addEventListener('click', () => setBoardViewMode('board'));
if ($('boardViewListBtn')) $('boardViewListBtn').addEventListener('click', () => setBoardViewMode('list'));
if ($('boardViewTimeline')) $('boardViewTimeline').addEventListener('click', () => { if (typeof setScheduleMode === 'function') setScheduleMode(true); else setBoardViewMode('timeline'); });
if ($('boardDensityBtn')) $('boardDensityBtn').addEventListener('click', () => setBoardDensity(boardDensity === 'compact' ? 'comfortable' : 'compact'));
syncBoardDensityUi();
if ($('boardColumns')) {
 for (const col of $('boardColumns').querySelectorAll('.board-col[data-status]')) {
  col.addEventListener('dragover', ev => { ev.preventDefault(); if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'move'; col.classList.add('drop-active'); });
  col.addEventListener('dragleave', ev => { if (!ev.relatedTarget || !col.contains(ev.relatedTarget)) col.classList.remove('drop-active'); });
  col.addEventListener('drop', ev => {
   ev.preventDefault();
   col.classList.remove('drop-active');
   const tid = Number((ev.dataTransfer && ev.dataTransfer.getData('text/plain')) || draggedTaskId);
   lastDragEndAt = Date.now();
   if (Number.isInteger(tid) && tid > 0 && col.dataset.status) void moveTaskStatus(tid, col.dataset.status);
  });
 }
}
if ($('taskInspectorClose')) $('taskInspectorClose').addEventListener('click', () => closeTaskInspector(true));
for (const segWrap of [$('taskInspectorStatusPills'), $('taskInspectorPriorityPills')]) {
 if (!segWrap) continue;
 segWrap.addEventListener('click', ev => {
  const btn = ev.target.closest('button[data-value]');
  if (!btn) return;
  const isStatus = segWrap.id === 'taskInspectorStatusPills';
  const input = $(isStatus ? 'taskInspectorStatus' : 'taskInspectorPriority');
  if (!input) return;
  input.value = btn.dataset.value;
  const draft = ensureInspectorDraft(boardTasks().find(x => Number(x.id) === Number(inspectorTaskId))?.assignees);
  if (isStatus) { draft.status = input.value; draft.statusDirty = true; }
  else { draft.priority = input.value; draft.prioDirty = true; }
  syncTaskInspectorSegPills();
 });
}
if ($('taskInspectorJumpSource')) {
 $('taskInspectorJumpSource').addEventListener('click', () => {
  const tk = boardTasks().find(x => Number(x.id) === Number(inspectorTaskId));
  if (!tk) return;
  const targetRoom = text(tk.room_id).trim() || ('task:' + tk.id);
  const srcMsgId = tk.source_message_id || tk.latest_message_id;
  openMessengerRoom(targetRoom, { explicitJump: Boolean(srcMsgId) });
  if (srcMsgId) setTimeout(() => jumpToMessageBubble(srcMsgId), 240);
 });
}
if ($('taskInspectorForm')) {
 $('taskInspectorForm').addEventListener('submit', async ev => {
  ev.preventDefault();
  const tid = Number($('taskInspectorId').value);
  if (!Number.isInteger(tid) || tid <= 0) return;
  const saveBtn = $('taskInspectorSaveBtn');
  if (saveBtn) saveBtn.disabled = true;
  try {
   const assignees = [...$('taskInspectorAssignees').querySelectorAll('button[aria-pressed="true"]')].map(pill => pill.dataset.botId).filter(Boolean);
   const payload = {
    title: $('taskInspectorTitle').value.trim(),
    description: $('taskInspectorDesc').value.trim(),
    status: $('taskInspectorStatus').value,
    priority: $('taskInspectorPriority').value,
    assignees,
   };
   if (!payload.title) { $('taskInspectorTitle').focus(); return; }
   await api('/api/tasks/' + tid, { method: 'PATCH', body: JSON.stringify(payload) });
   inspectorEditDraft = null;
   showToast(t('업무 #' + tid + ' 저장됨', 'Task #' + tid + ' saved'), 'success');
   await refresh();
   renderTaskInspectorIfOpen();
  } catch (error) {
   showToast((error && error.message) ? error.message : t('업무 저장 실패', 'Failed to save task'), 'warn');
  } finally {
   if (saveBtn) saveBtn.disabled = false;
  }
 });
}
if ($('taskInspectorDeleteBtn')) {
 $('taskInspectorDeleteBtn').addEventListener('click', async () => {
  const tid = Number($('taskInspectorId').value);
  const tk = boardTasks().find(x => Number(x.id) === tid) || (ceoInboxPinnedTask && Number(ceoInboxPinnedTask.id) === tid ? ceoInboxPinnedTask : null);
  if (!tk) return;
  const confirmed = window.confirm(t('업무 #' + tid + ' "' + text(tk.title) + '"을(를) 삭제할까요?', 'Delete task #' + tid + ' "' + text(tk.title) + '"?'));
  if (!confirmed) return;
  const delBtn = $('taskInspectorDeleteBtn');
  if (delBtn) delBtn.disabled = true;
  try {
   await api('/api/tasks/' + tid, { method: 'DELETE' });
   if (ceoInboxPinnedTask && Number(ceoInboxPinnedTask.id) === tid) ceoInboxPinnedTask = null;
   selectedTaskIds.setSelected(tid, false);
   if (activeRoomId === 'task:' + tid) activeRoomId = 'all';
   closeTaskInspector(true);
   showToast(t('업무 #' + tid + ' 삭제됨', 'Task #' + tid + ' deleted'), 'success');
   await refresh();
  } catch (error) {
   showToast((error && error.message) ? error.message : t('업무 삭제 실패', 'Failed to delete task'), 'warn');
  } finally {
   if (delBtn) delBtn.disabled = false;
  }
 });
}
if ($('taskInspectorFollowupForm')) {
 $('taskInspectorFollowupForm').addEventListener('submit', async ev => {
  ev.preventDefault();
  const tid = Number($('taskInspectorId').value);
  const tk = boardTasks().find(x => Number(x.id) === tid);
  const inp = $('taskInspectorFollowupInput');
  const submitBtn = $('taskInspectorFollowupSubmit');
  if (!tk || !inp) return;
  const peerById = new Map(peers().map(p => [p.id, p]));
  if (!canSubmitTaskFollowup(tk, id => peerById.get(id))) return;
  const txt = inp.value.trim();
  if (!txt) { inp.focus(); return; }
  if (submitBtn) submitBtn.disabled = true;
  try {
   const me = mePeer();
   await api('/api/tasks/' + tid + '/followup', { method: 'POST', body: JSON.stringify({ text: txt, ...(me ? { from_id: me.id } : {}) }) });
   inp.value = '';
   showToast(t('💬 업무 #' + tid + ' 후속 지시 전송됨', '💬 Follow-up sent for Task #' + tid), 'success');
   await refresh();
   renderTaskInspectorIfOpen();
  } catch (error) {
   showToast((error && error.message) ? error.message : t('후속 지시 전송 실패', 'Failed to send follow-up'), 'warn');
  } finally {
   if (submitBtn) submitBtn.disabled = false;
  }
 });
}
$('taskDialogCloseX').addEventListener('click',() => $('taskDialog').close());
$('taskDialogCancel').addEventListener('click',() => $('taskDialog').close());
// --- Topic Split Pure Helpers ---
function canSplitRoomToTopic(cfg) {
 if (!cfg || cfg.isTaskRoom || cfg.type === 'history') return false;
 return cfg.type === 'direct' || cfg.type === 'group' || cfg.type === 'all' || cfg.type === 'peer_pair';
}
function extractTopicRoomNoticeTaskId(rawText) {
 const m = /\(task:(\d+)\)/.exec(String(rawText == null ? '' : rawText));
 return m ? m[1] : null;
}
function selectSplitTopicContextMessages(messages, scope, anchorMessageId = null) {
 const list = (Array.isArray(messages) ? messages : [])
  .filter(m => m && String(m.text == null ? '' : m.text).trim().length > 0)
  .slice()
  .sort((a, b) => (Number(a.id) || 0) - (Number(b.id) || 0));
 if (scope === 'none') return [];
 if (scope === 'from_message') {
  const anchor = Number(anchorMessageId);
  if (!Number.isFinite(anchor) || anchor <= 0) return [];
  return list.filter(m => Number(m.id) >= anchor).slice(0, 30);
 }
 const count = scope === 'recent_5' ? 5 : (scope === 'recent_20' ? 20 : 10);
 return list.slice(-count);
}
function resolveDefaultSplitAssignees(cfg, availableBotIds) {
 const allowed = new Set((Array.isArray(availableBotIds) ? availableBotIds : []).map(x => String(x || '').trim()).filter(Boolean));
 if (!cfg || !allowed.size) return [];
 const primary = cfg.type === 'all'
  ? (Array.isArray(cfg.sendTargets) ? cfg.sendTargets : [])
  : (Array.isArray(cfg.members) ? cfg.members : []);
 const fallback = cfg.type === 'all'
  ? (Array.isArray(cfg.members) ? cfg.members : [])
  : (Array.isArray(cfg.sendTargets) ? cfg.sendTargets : []);
 const picked = [...new Set(primary.map(x => String(x || '').trim()).filter(id => allowed.has(id)))];
 if (picked.length) return picked;
 return [...new Set(fallback.map(x => String(x || '').trim()).filter(id => allowed.has(id)))];
}
function buildSplitTopicPayload(opts) {
 const o = opts || {};
 const cleanTitle = String(o.title == null ? '' : o.title).trim().slice(0, 120);
 const cleanAssignees = [...new Set((Array.isArray(o.assignees) ? o.assignees : []).map(x => String(x || '').trim()).filter(Boolean))];
 const scope = String(o.scope || 'recent_10');
 const anchor = Number(o.anchorMessageId);
 let contextMode = 'recent';
 let recentCount = 10;
 if (scope === 'from_message' && Number.isFinite(anchor) && anchor > 0) {
  contextMode = 'from_message';
 } else if (scope === 'none') {
  contextMode = 'none';
  recentCount = 0;
 } else if (scope === 'recent_5') {
  contextMode = 'recent';
  recentCount = 5;
 } else if (scope === 'recent_20') {
  contextMode = 'recent';
  recentCount = 20;
 } else {
  contextMode = 'recent';
  recentCount = 10;
 }
 const payload = {
  source_room_id: String(o.sourceRoomId || '').trim(),
  ...(cleanTitle ? { title: cleanTitle } : {}),
  assignees: cleanAssignees,
  priority: 'normal',
  context_mode: contextMode,
  notify_bots: Boolean(o.notifyBots),
  post_source_notice: Boolean(o.postSourceNotice),
 };
 if (contextMode === 'recent' || contextMode === 'none') payload.recent_count = recentCount;
 if (contextMode === 'from_message') payload.anchor_message_id = anchor;
 if (o.fromId && String(o.fromId).trim()) payload.from_id = String(o.fromId).trim();
 return payload;
}
function splitTopicTargetRoomCandidates(rooms, tasks, archivedIds) {
 const archivedList = Array.isArray(archivedIds) ? archivedIds : (archivedIds && typeof archivedIds[Symbol.iterator] === 'function' ? [...archivedIds] : []);
 const archived = new Set(archivedList.map(x => String(x || '').trim()).filter(Boolean));
 const taskById = new Map();
 for (const task of Array.isArray(tasks) ? tasks : []) {
  if (task && task.id != null) taskById.set(String(task.id), task);
 }
 const rows = [];
 const seen = new Set();
 for (const room of Array.isArray(rooms) ? rooms : []) {
  const id = text(room && room.id).trim();
  if (!id || seen.has(id)) continue;
  seen.add(id);
  if (id.startsWith('task:')) {
   const task = taskById.get(id.slice(5).trim());
   if (task && text(task.status).trim() === 'done') continue;
   rows.push({ id, kind: 'task', name: text(room.name || (task && task.title) || id).trim() || id });
  } else if (id.startsWith('grp:') && !archived.has(id)) {
   rows.push({ id, kind: 'group', name: text(room.name || id).trim() || id });
  }
 }
 return rows;
}
function truncateSplitTopicDescription(value, maxLen = 2000) {
 const clean = text(value).trim();
 const limit = num(maxLen) || 2000;
 if (clean.length <= limit) return clean;
 let clipped = clean.slice(0, limit - 1);
 const lastCode = clipped.charCodeAt(clipped.length - 1);
 if (lastCode >= 0xd800 && lastCode <= 0xdbff) clipped = clipped.slice(0, -1);
 return clipped.trimEnd() + '…';
}
function buildSplitTopicContextDescription(opts) {
 const o = opts || {};
 const sourceRoomId = text(o.sourceRoomId).trim();
 const sourceLabel = text(o.sourceLabel).trim() || sourceRoomId || 'unknown';
 const carried = selectSplitTopicContextMessages(o.messages, o.scope, o.anchorMessageId);
 const meta = '원본 방: ' + sourceLabel + ' · ' + (carried.length ? '맥락 ' + carried.length + '건' : '맥락 없음');
 if (!carried.length) return truncateSplitTopicDescription(meta, 2000);
 const lines = carried.map(item => {
  const sender = item && item.fromMe
   ? '나'
   : (typeof displayName === 'function' ? displayName(item && item.fromId, item && item.fromAlias) : text((item && (item.fromAlias || item.fromId)) || 'Unknown'));
  let body = text(item && item.text).replace(/\s+/g, ' ').trim();
  if (!body && item && Array.isArray(item.attachments) && item.attachments.length) body = '(첨부파일)';
  if (body.length > 240) body = body.slice(0, 239).trimEnd() + '…';
  return sender + ': ' + body;
 });
 return truncateSplitTopicDescription(meta + '\n' + lines.join('\n'), 2000);
}
function buildSplitTopicAttachPayload(opts) {
 const o = opts || {};
 const cleanTitle = String(o.title == null ? '' : o.title).trim().slice(0, 120);
 const cleanAssignees = [...new Set((Array.isArray(o.assignees) ? o.assignees : []).map(x => String(x || '').trim()).filter(Boolean))];
 const payload = {
  title: cleanTitle,
  description: truncateSplitTopicDescription(o.description, 2000),
  status: 'queued',
  priority: 'normal',
  assignee: cleanAssignees[0] || '',
  assignees: cleanAssignees,
  room_id: text(o.targetRoomId).trim(),
  source_room_id: text(o.sourceRoomId).trim(),
  dispatch: Boolean(o.notifyBots),
 };
 if (o.fromId && String(o.fromId).trim()) payload.from_id = String(o.fromId).trim();
 return payload;
}
// --- End Topic Split Pure Helpers ---
const splitTopicState = {
 sourceRoomId: '',
 anchorMessageId: null,
 scope: 'recent_10',
 selectedAssignees: new Set(),
 returnFocusEl: null,
 suppressFocusRestore: false,
 submitting: false,
};
function getSplitTopicSourceMessages(roomId) {
 const cfg = roomConfig(roomId);
 const pool = messengerMessagePool(cfg.id);
 const roomIdx = buildRoomIndex(pool);
 const raw = roomRawMessages(cfg, roomIdx);
 return groupRoomTimeline(raw, cfg, roomIdx.map);
}
function renderSplitTopicPreview() {
 const head = $('splitTopicPreviewHead');
 const list = $('splitTopicPreviewList');
 if (!head || !list) return;
 const msgs = splitTopicState.sourceRoomId ? getSplitTopicSourceMessages(splitTopicState.sourceRoomId) : [];
 const carried = selectSplitTopicContextMessages(msgs, splitTopicState.scope, splitTopicState.anchorMessageId);
 const count = carried.length;
 head.textContent = t('가져갈 대화 ' + count + '건', count + (count === 1 ? ' message to carry over' : ' messages to carry over'));
 list.replaceChildren();
 if (!count) {
  list.append(el('li', 'split-topic-preview-item is-empty', t('대화 맥락 없이 새 주제방을 시작합니다.', 'Starts a fresh topic room without prior messages.')));
  return;
 }
 const sample = splitTopicState.scope === 'from_message' ? carried.slice(0, 3) : carried.slice(-3);
 for (const item of sample) {
  const sender = item.fromMe ? t('나', 'Me') : displayName(item.fromId);
  const singleLine = clipText(text(item.text).replace(/\s+/g, ' ').trim(), 96);
  const li = el('li', 'split-topic-preview-item');
  li.append(
   el('strong', 'split-topic-preview-sender', sender + ':'),
   el('span', 'split-topic-preview-text', singleLine)
  );
  list.append(li);
 }
 if (count > 3) {
  const extra = count - 3;
  list.append(el('li', 'split-topic-preview-more', t('외 ' + extra + '건 더 포함', '+' + extra + (extra === 1 ? ' more message included' : ' more messages included'))));
 }
}
function syncSplitTopicSubmitState() {
 const count = splitTopicState.selectedAssignees.size;
 const hint = $('splitTopicAssigneeHint');
 if (hint) hint.hidden = count > 0;
 const submitBtn = $('splitTopicSubmitBtn');
 if (submitBtn) {
  submitBtn.disabled = splitTopicState.submitting || count === 0;
  submitBtn.setAttribute('aria-busy', String(splitTopicState.submitting));
  if (count === 0) submitBtn.setAttribute('aria-describedby', 'splitTopicAssigneeHint');
  else submitBtn.removeAttribute('aria-describedby');
 }
}
function setSplitTopicScope(scope) {
 const bar = $('splitTopicScopeBar');
 const allowAnchor = Boolean(splitTopicState.anchorMessageId);
 const nextScope = (scope === 'from_message' && !allowAnchor) ? 'recent_10' : scope;
 splitTopicState.scope = nextScope;
 if (bar) {
  for (const btn of bar.querySelectorAll('.split-topic-scope-btn')) {
   const isSel = !btn.hidden && btn.dataset.scope === nextScope;
   btn.setAttribute('aria-checked', String(isSel));
   btn.tabIndex = isSel ? 0 : -1;
  }
 }
 renderSplitTopicPreview();
}
function renderSplitTopicAssignees() {
 const box = $('splitTopicAssignees');
 if (!box) return;
 box.replaceChildren();
 const bots = assignableBotsWithHubBot();
 for (const bot of bots) {
  const isLive = online(bot);
  const checked = splitTopicState.selectedAssignees.has(bot.id);
  const lbl = el('label', 'split-topic-assignee-pill' + (checked ? ' is-checked' : '') + (isLive ? '' : ' offline'));
  const cb = document.createElement('input');
  cb.type = 'checkbox';
  cb.value = bot.id;
  cb.checked = checked;
  cb.addEventListener('change', () => {
   if (cb.checked) splitTopicState.selectedAssignees.add(bot.id);
   else splitTopicState.selectedAssignees.delete(bot.id);
   lbl.classList.toggle('is-checked', cb.checked);
   syncSplitTopicSubmitState();
  });
  lbl.append(cb, el('i', 'split-topic-assignee-dot'), el('span', 'split-topic-assignee-name', peerLabel(bot)));
  if (!isLive) lbl.append(el('span', 'split-topic-assignee-off', 'OFF'));
  box.append(lbl);
 }
 syncSplitTopicSubmitState();
}
function splitTopicTargetRoomRows() {
 const rooms = typeof customRooms !== 'undefined' && Array.isArray(customRooms) ? customRooms : [];
 const archived = [];
 if (typeof isGroupRoomArchived === 'function') {
  for (const room of rooms) {
   if (room && text(room.id).startsWith('grp:') && isGroupRoomArchived(room.id)) archived.push(room.id);
  }
 }
 return splitTopicTargetRoomCandidates(rooms, typeof boardTasks === 'function' ? boardTasks() : [], archived);
}
function syncSplitTopicTargetUi() {
 const select = $('splitTopicTargetRoom');
 const targetRoomId = select ? text(select.value).trim() : '';
 const notifyLbl = $('splitTopicNotifyBotsLbl');
 if (notifyLbl) {
  notifyLbl.textContent = targetRoomId
   ? t('연결한 방에서 담당 봇에게 바로 전달', 'Notify assigned bots in the target room')
   : t('새 주제방에서 담당 봇에게 바로 전달', 'Notify assigned bots in new topic room');
 }
 const postNotice = $('splitTopicPostNotice');
 if (postNotice) {
  postNotice.disabled = Boolean(targetRoomId);
  if (targetRoomId) postNotice.checked = false;
 }
 const submitBtn = $('splitTopicSubmitBtn');
 if (submitBtn) {
  submitBtn.textContent = targetRoomId
   ? t('기존 방에 업무 연결', 'Attach task to room')
   : t('주제방으로 분리', 'Split to Topic Room');
 }
}
function renderSplitTopicTargetRooms() {
 const select = $('splitTopicTargetRoom');
 if (!select) return;
 const previous = text(select.value).trim();
 select.replaceChildren();
 const emptyOpt = document.createElement('option');
 emptyOpt.value = '';
 emptyOpt.textContent = t('새 업무 주제방 만들기', 'Create new topic room');
 select.append(emptyOpt);
 const rows = splitTopicTargetRoomRows();
 for (const row of rows) {
  const opt = document.createElement('option');
  opt.value = row.id;
  opt.textContent = (row.kind === 'task' ? t('주제방', 'Topic room') : t('그룹', 'Group')) + ' · ' + row.name;
  select.append(opt);
 }
 select.value = rows.some(row => row.id === previous) ? previous : '';
 syncSplitTopicTargetUi();
}
function renderSplitTopicDialogIfOpen() {
 const dlg = $('splitTopicDialog');
 if (!dlg || !dlg.open) return;
 renderSplitTopicPreview();
 renderSplitTopicTargetRooms();
 renderSplitTopicAssignees();
}
function openSplitTopicDialog(opts = {}) {
 const dlg = $('splitTopicDialog');
 if (!dlg) return;
 const cfg = roomConfig(opts.roomId || activeRoomId);
 if (!canSplitRoomToTopic(cfg)) return;
 const anchorId = opts.anchorMessageId != null && Number(opts.anchorMessageId) > 0 ? Number(opts.anchorMessageId) : null;
 splitTopicState.sourceRoomId = cfg.id;
 splitTopicState.anchorMessageId = anchorId;
 splitTopicState.returnFocusEl = opts.triggerEl || document.activeElement || null;
 splitTopicState.suppressFocusRestore = false;
 splitTopicState.submitting = false;
 const fromBtn = $('splitTopicScopeFromMsg');
 if (fromBtn) fromBtn.hidden = !anchorId;
 const msgs = getSplitTopicSourceMessages(cfg.id);
 let defaultTitle = '';
 if (opts.anchorText && text(opts.anchorText).trim()) {
  defaultTitle = extractTaskTitleFromMessage(opts.anchorText, 80);
 } else {
  for (let i = msgs.length - 1; i >= 0; i--) {
   const m = msgs[i];
   if (m && text(m.text).trim()) {
    defaultTitle = extractTaskTitleFromMessage(m.text, 80);
    if (defaultTitle) break;
   }
  }
 }
 const titleInput = $('splitTopicTitleInput');
 if (titleInput) titleInput.value = defaultTitle;
 const bots = assignableBotsWithHubBot();
 const prechecked = resolveDefaultSplitAssignees(cfg, bots.map(b => b.id));
 splitTopicState.selectedAssignees = new Set(prechecked);
 if ($('splitTopicNotifyBots')) $('splitTopicNotifyBots').checked = true;
 if ($('splitTopicPostNotice')) {
  $('splitTopicPostNotice').checked = true;
  $('splitTopicPostNotice').disabled = false;
 }
 if ($('splitTopicTargetRoom')) $('splitTopicTargetRoom').value = '';
 status('splitTopicError', '');
 renderSplitTopicTargetRooms();
 renderSplitTopicAssignees();
 setSplitTopicScope(anchorId ? 'from_message' : 'recent_10');
 if (!dlg.open) dlg.showModal();
 if (titleInput) {
  titleInput.focus();
  if (typeof titleInput.select === 'function') titleInput.select();
 }
}
if ($('splitTopicCloseX')) $('splitTopicCloseX').addEventListener('click', () => { if ($('splitTopicDialog')) $('splitTopicDialog').close(); });
if ($('splitTopicCancelBtn')) $('splitTopicCancelBtn').addEventListener('click', () => { if ($('splitTopicDialog')) $('splitTopicDialog').close(); });
if ($('splitTopicDialog')) {
 $('splitTopicDialog').addEventListener('click', event => {
  if (event.target === $('splitTopicDialog') && !splitTopicState.submitting) $('splitTopicDialog').close();
 });
 $('splitTopicDialog').addEventListener('close', () => {
  const ret = splitTopicState.returnFocusEl;
  const suppress = splitTopicState.suppressFocusRestore;
  splitTopicState.returnFocusEl = null;
  splitTopicState.suppressFocusRestore = false;
  if (!suppress && ret && ret.isConnected && typeof ret.focus === 'function') {
   try { ret.focus(); } catch {}
  }
 });
}
if ($('splitTopicTargetRoom')) {
 $('splitTopicTargetRoom').addEventListener('change', syncSplitTopicTargetUi);
}
if ($('splitTopicScopeBar')) {
 const scopeBar = $('splitTopicScopeBar');
 for (const btn of scopeBar.querySelectorAll('.split-topic-scope-btn')) {
  btn.addEventListener('click', () => setSplitTopicScope(btn.dataset.scope || 'recent_10'));
  btn.addEventListener('keydown', event => {
   if (event.key !== 'ArrowRight' && event.key !== 'ArrowDown' && event.key !== 'ArrowLeft' && event.key !== 'ArrowUp') return;
   event.preventDefault();
   const visible = [...scopeBar.querySelectorAll('.split-topic-scope-btn')].filter(b => !b.hidden);
   const idx = visible.indexOf(btn);
   if (idx < 0 || !visible.length) return;
   const delta = (event.key === 'ArrowRight' || event.key === 'ArrowDown') ? 1 : -1;
   const next = visible[(idx + delta + visible.length) % visible.length];
   setSplitTopicScope(next.dataset.scope || 'recent_10');
   next.focus();
  });
 }
}
if ($('splitTopicForm')) {
 $('splitTopicForm').addEventListener('submit', async event => {
  event.preventDefault();
  if (splitTopicState.submitting) return;
  const assignees = [...splitTopicState.selectedAssignees];
  if (!assignees.length) {
   syncSplitTopicSubmitState();
   status('splitTopicError', t('담당 봇을 1명 이상 선택해 주세요.', 'Select at least one bot before splitting.'));
   return;
  }
  splitTopicState.submitting = true;
  status('splitTopicError', '');
  syncSplitTopicSubmitState();
  try {
   const me = mePeer();
   const targetRoomId = $('splitTopicTargetRoom') ? text($('splitTopicTargetRoom').value).trim() : '';
   const title = $('splitTopicTitleInput') ? $('splitTopicTitleInput').value : '';
   const notifyBots = Boolean($('splitTopicNotifyBots') && $('splitTopicNotifyBots').checked);
   let res = null;
   if (targetRoomId) {
    const cfg = roomConfig(splitTopicState.sourceRoomId);
    const description = buildSplitTopicContextDescription({
     messages: getSplitTopicSourceMessages(splitTopicState.sourceRoomId),
     scope: splitTopicState.scope,
     anchorMessageId: splitTopicState.anchorMessageId,
     sourceRoomId: splitTopicState.sourceRoomId,
     sourceLabel: cfg && cfg.name ? cfg.name : splitTopicState.sourceRoomId,
    });
    const payload = buildSplitTopicAttachPayload({
     sourceRoomId: splitTopicState.sourceRoomId,
     targetRoomId,
     title,
     description,
     assignees,
     notifyBots,
     fromId: me ? me.id : '',
    });
    res = await api('/api/tasks', { method: 'POST', body: JSON.stringify(payload) });
   } else {
    const payload = buildSplitTopicPayload({
     sourceRoomId: splitTopicState.sourceRoomId,
     title,
     assignees,
     scope: splitTopicState.scope,
     anchorMessageId: splitTopicState.anchorMessageId,
     notifyBots,
     postSourceNotice: Boolean($('splitTopicPostNotice') && $('splitTopicPostNotice').checked),
     fromId: me ? me.id : '',
    });
    res = await api('/api/tasks/split-from-room', { method: 'POST', body: JSON.stringify(payload) });
   }
   splitTopicState.suppressFocusRestore = true;
   if ($('splitTopicDialog') && $('splitTopicDialog').open) $('splitTopicDialog').close();
   await refresh();
   const newRoomId = targetRoomId || ((res && res.room && res.room.id)
    ? String(res.room.id)
    : (res && res.task && res.task.id ? ('task:' + res.task.id) : ''));
   const createdTaskId = (res && res.task && res.task.id)
    ? res.task.id
    : (newRoomId ? taskIdFromRoomId(newRoomId) : null);
   if (newRoomId) openMessengerRoom(newRoomId, { explicitJump: true });
   if (targetRoomId && typeof openKtmBotPanel === 'function') openKtmBotPanel(null);
   showToast(
    createdTaskId
     ? (targetRoomId
      ? t('업무 #' + createdTaskId + '를 기존 방에 연결했습니다', 'Attached task #' + createdTaskId + ' to the room')
      : t('업무 #' + createdTaskId + ' 전용 주제방으로 분리했습니다', 'Split into Task #' + createdTaskId + ' topic room'))
     : (targetRoomId ? t('기존 방에 업무를 연결했습니다', 'Attached task to the room') : t('전용 주제방으로 분리했습니다', 'Split into dedicated topic room')),
    'success'
   );
  } catch (error) {
   status('splitTopicError', (error && error.message) ? error.message : t('주제방 분리에 실패했습니다', 'Failed to split topic room'));
  } finally {
   splitTopicState.submitting = false;
   syncSplitTopicSubmitState();
  }
 });
}
$('taskForm').addEventListener('submit',async event => {
 event.preventDefault();
 const saveBtn = $('taskDialogSave'); saveBtn.disabled = true; status('taskDialogError','');
 try {
  const editId = $('taskEditId').value.trim();
  const leadId = ($('taskAssigneePicks').dataset.selectedLead || '').trim();
  const assignees = leadId ? [leadId] : [];
  const payload = {
   title: $('taskTitleInput').value.trim(),
   description: $('taskDescInput').value.trim(),
   status: $('taskStatusSelect').value,
   priority: $('taskPrioritySelect').value,
   assignees,
  };
  let createdRes = null;
  if (editId) {
   payload.latest_update = $('taskUpdateInput').value.trim();
   await api('/api/tasks/' + editId, {method:'PATCH', body:JSON.stringify(payload)});
  } else {
   payload.dispatch = $('taskDispatchCheck').checked && assignees.length > 0;
   const me = mePeer(); if (me) payload.from_id = me.id;
   createdRes = await api('/api/tasks', {method:'POST', body:JSON.stringify(payload)});
  }
  $('taskDialog').close();
  await refresh();
  if (createdRes && createdRes.task && createdRes.room && isTaskRoomId(createdRes.room.id)) {
   showToast(t('업무 #' + createdRes.task.id + ' 전용 주제 대화방이 준비되었습니다.', 'Dedicated topic room ready for task #' + createdRes.task.id + '.'), 'ok');
  }
 } catch (error) {
  status('taskDialogError', error.message);
 } finally {
  saveBtn.disabled = false;
 }
});
