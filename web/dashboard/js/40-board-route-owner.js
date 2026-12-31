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
 if (/^#detail(?:\/|\?|$)/.test(hash)) return { surface: 'exec_detail', hash };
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
 if (typeof clearBoardListColumnFilters === 'function') clearBoardListColumnFilters();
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
 if (!route) {
  if (typeof execDetailState !== 'undefined' && execDetailState && execDetailState.open && typeof closeExecDetailWorkspace === 'function') {
   closeExecDetailWorkspace({ restoreHome: true, fromPopstate: true, syncHistory: 'none', restoreFocus: true });
   return true;
  }
  return false;
 }
 cancelWorkspaceAutoOpens();
 if (route.surface === 'invalid') {
  workspaceAccessibleNotice(t('공유 링크 형식이 올바르지 않습니다.', 'The shared link format is invalid.'));
  return false;
 }
 workspaceRouteState.applying = true;
 try {
  if (route.surface === 'exec_detail') {
   if (boardOpen && typeof setBoardMode === 'function') setBoardMode(false, false);
   if (scheduleOpen && typeof setScheduleMode === 'function') setScheduleMode(false, false);
   if (typeof openExecDetailFromHash === 'function') {
    openExecDetailFromHash(route.hash, { fromHistory: true });
   }
  } else if (route.surface === 'board') {
   if (typeof closeExecDetailWorkspace === 'function') closeExecDetailWorkspace({ restoreHome: false, syncHistory: 'none', restoreFocus: false, skipSurfaceSync: true });
   if (scheduleOpen && typeof setScheduleMode === 'function') setScheduleMode(false, false);
   applyWorkspaceBoardRoute(route);
  } else if (route.surface === 'schedule') {
   if (typeof closeExecDetailWorkspace === 'function') closeExecDetailWorkspace({ restoreHome: false, syncHistory: 'none', restoreFocus: false, skipSurfaceSync: true });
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
