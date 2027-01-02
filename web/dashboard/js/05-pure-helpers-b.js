// --- R5 UX Pure Helpers ---
const R5_CANONICAL_STATUSES = ['queued', 'in_progress', 'review', 'done'];
const R5_CANONICAL_PRIORITIES = ['high', 'normal', 'low'];

function resolveCanonicalApprovalRoomId(ap) {
 const read = value => typeof text === 'function' ? text(value) : (value == null ? '' : String(value));
 const relayRoom = read(ap && ap.relay_room_id).trim();
 if (relayRoom && !relayRoom.startsWith('peer:')) return relayRoom;
 const srcRoom = read(ap && ap.source_room_id).trim();
 if (srcRoom && !srcRoom.startsWith('peer:')) return srcRoom;
 const reqId = read(ap && (ap.requester_id || ap.requesterId || ap.from_id)).trim();
 return reqId ? ('direct:' + reqId) : '';
}

function nextCycleTaskStatus(currentStatus) {
 const idx = R5_CANONICAL_STATUSES.indexOf(String(currentStatus || 'queued'));
 return R5_CANONICAL_STATUSES[(idx < 0 ? 0 : idx + 1) % R5_CANONICAL_STATUSES.length];
}

function formatRelativeAgeBadge(isoOrMs, nowMs = Date.now()) {
 const ts = typeof isoOrMs === 'number' ? isoOrMs : Date.parse(String(isoOrMs || ''));
 if (!Number.isFinite(ts) || ts <= 0) return '—';
 const diffSec = Math.max(0, Math.floor((Number(nowMs) - ts) / 1000));
 if (diffSec < 60) return 'now';
 if (diffSec < 3600) return Math.floor(diffSec / 60) + 'm';
 if (diffSec < 86400) return Math.floor(diffSec / 3600) + 'h';
 if (diffSec < 86400 * 7) return Math.floor(diffSec / 86400) + 'd';
 return Math.floor(diffSec / (86400 * 7)) + 'w';
}

function groupTasksByTimeline(tasks, nowMs = Date.now()) {
 const now = Number.isFinite(Number(nowMs)) ? Number(nowMs) : Date.now();
 const d = new Date(now);
 const todayStart = Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());
 const yesterdayStart = todayStart - 86400000;
 const weekStart = todayStart - 6 * 86400000;
 const buckets = [
  { key: 'today', label: 'Today', labelKo: '오늘', tasks: [] },
  { key: 'yesterday', label: 'Yesterday', labelKo: '어제', tasks: [] },
  { key: 'this_week', label: 'This Week', labelKo: '이번 주', tasks: [] },
  { key: 'older', label: 'Older', labelKo: '이전', tasks: [] },
 ];
 const byKey = { today: buckets[0], yesterday: buckets[1], this_week: buckets[2], older: buckets[3] };
 const list = Array.isArray(tasks) ? tasks : [];
 const parsed = list.filter(Boolean).map(tk => {
  const iso = tk.updated_at || tk.created_at || '';
  const ts = Date.parse(String(iso)) || 0;
  return { tk, ts };
 });
 parsed.sort((a, b) => (b.ts - a.ts) || ((Number(b.tk.id) || 0) - (Number(a.tk.id) || 0)));
 for (const item of parsed) {
  const { tk, ts } = item;
  let key = 'older';
  if (ts > 0) {
   if (ts >= todayStart) key = 'today';
   else if (ts >= yesterdayStart) key = 'yesterday';
   else if (ts >= weekStart) key = 'this_week';
  }
  byKey[key].tasks.push(tk);
 }
 return buckets;
}

function buildWorkspaceActivityFeed(ws, opts = {}) {
 const snap = ws && typeof ws === 'object' ? ws : {};
 const limit = Math.max(1, Math.min(200, Number(opts.limit) || 80));
 const resolveName = typeof opts.resolveName === 'function' ? opts.resolveName : (id => String(id || ''));
 const resolveRoom = typeof opts.resolveRoom === 'function' ? opts.resolveRoom : (m => (m && m.room_id ? String(m.room_id) : 'all'));
 const items = [];
 const msgs = Array.isArray(snap.messages) ? snap.messages : (Array.isArray(snap.recent_messages) ? snap.recent_messages : []);
 for (const m of msgs) {
  if (!m) continue;
  const iso = String(m.sent_at || m.created_at || '');
  const ts = Date.parse(iso) || 0;
  const sender = resolveName(m.from_id) || String(m.from_alias || m.from_id || 'peer');
  const roomId = resolveRoom(m);
  items.push({
   id: 'msg:' + String(m.id ?? ts),
   kind: 'messages',
   ts,
   iso,
   title: sender,
   detail: String(m.text || m.body || '').replace(/\s+/g, ' ').trim().slice(0, 120),
   badge: m.delivered === false ? 'queued' : 'msg',
   urgent: false,
   target: { type: 'room', roomId, msgId: m.id != null ? m.id : null },
  });
 }
 const approvals = Array.isArray(snap.approvals) ? snap.approvals : [];
 for (const ap of approvals) {
  if (!ap) continue;
  const iso = String(ap.updated_at || ap.created_at || '');
  const ts = Date.parse(iso) || 0;
  const st = String(ap.status || 'pending').toLowerCase();
  const reqId = String(ap.requester_id || ap.requester_peer_id || ap.from_id || '').trim();
  const roomId = resolveCanonicalApprovalRoomId(ap) || 'all';
  items.push({
   id: 'ap:' + String(ap.id ?? ts),
   kind: 'approvals',
   ts,
   iso,
   title: String(ap.title || ap.action || resolveName(reqId) || 'Approval').slice(0, 80),
   detail: String(ap.summary || ap.reason || ap.decision_note || '').replace(/\s+/g, ' ').trim().slice(0, 120),
   badge: st,
   urgent: st === 'pending',
   target: { type: 'room', roomId, msgId: ap.relay_message_id != null ? ap.relay_message_id : null },
  });
 }
 const tasks = Array.isArray(snap.tasks) ? snap.tasks : [];
 for (const tk of tasks) {
  if (!tk) continue;
  const iso = String(tk.updated_at || tk.created_at || '');
  const ts = Date.parse(iso) || 0;
  const st = R5_CANONICAL_STATUSES.includes(String(tk.status || '')) ? String(tk.status) : 'queued';
  const prio = R5_CANONICAL_PRIORITIES.includes(String(tk.priority || '')) ? String(tk.priority) : 'normal';
  items.push({
   id: 'task:' + String(tk.id ?? ts),
   kind: 'tasks',
   ts,
   iso,
   title: '#' + String(tk.id ?? '') + ' ' + String(tk.title || 'Untitled').slice(0, 80),
   detail: String(tk.latest_update || tk.description || '').replace(/\s+/g, ' ').trim().slice(0, 120),
   badge: st,
   urgent: prio === 'high' && st !== 'done',
   target: { type: 'task', taskId: tk.id },
  });
 }
 const peerList = Array.isArray(snap.peers) ? snap.peers : [];
 for (const p of peerList) {
  if (!p || p.role === 'human' || p.kind === 'human') continue;
  const iso = String(p.last_seen || p.updated_at || p.connected_at || '');
  const ts = Date.parse(iso) || 0;
  const isOn = p.online === true || p.status === 'online';
  items.push({
   id: 'peer:' + String(p.id || ''),
   kind: 'peers',
   ts,
   iso,
   title: String(p.alias || p.name || p.id || 'peer').slice(0, 64),
   detail: String(p.summary || p.role || (isOn ? 'online' : 'offline')).slice(0, 120),
   badge: isOn ? 'online' : 'offline',
   urgent: false,
   target: { type: 'peer', peerId: String(p.id || '') },
  });
 }
 const serverEvents = Array.isArray(snap.activity_events) ? snap.activity_events : [];
 for (const ev of serverEvents) {
  if (!ev || typeof ev !== 'object') continue;
  const seq = Number(ev.seq);
  if (!Number.isInteger(seq) || seq <= 0) continue;
  const iso = String(ev.created_at || '');
  const ts = Date.parse(iso) || 0;
  const payload = ev.payload && typeof ev.payload === 'object' ? ev.payload : {};
  const action = String(payload.action || '');
  const objectKind = String(ev.kind || '');
  let feedKind = 'tasks';
  if (objectKind === 'approval') feedKind = 'approvals';
  if (action === 'message') feedKind = 'messages';
  const actor = resolveName(ev.actor_id) || String(ev.actor_id || objectKind || 'activity');
  const summary = String(ev.summary || '').replace(/\s+/g, ' ').trim();
  const roomId = String(ev.room_id || '').trim();
  const objectKey = String(ev.object_key || '').trim();
  let target = { type: 'room', roomId: roomId || 'all', msgId: payload.message_id != null ? payload.message_id : null };
  if ((objectKind === 'schedule' || objectKind === 'approval') && roomId) {
   const objectId = Number(String(roomId).split(':')[1]);
   target = { type: 'object_thread', objectKind, objectId, roomId, msgId: payload.message_id != null ? payload.message_id : null };
  }
  if (objectKind === 'task' && payload.task_id != null) target = { type: 'task', taskId: payload.task_id };
  items.push({
   id: 'evt:' + String(seq),
   kind: feedKind,
   ts,
   iso,
   title: (objectKind === 'schedule' ? '일정' : objectKind === 'approval' ? '승인' : objectKind === 'task' ? '업무' : actor) + ' · ' + actor,
   detail: summary.slice(0, 120),
   badge: action || objectKind || 'event',
   urgent: objectKind === 'approval' && action === 'created',
   target,
   objectKey,
   revision: Number(ev.revision) || 1,
  });
 }
 items.sort((a, b) => (b.ts - a.ts) || (a.urgent === b.urgent ? 0 : (a.urgent ? -1 : 1)) || a.id.localeCompare(b.id));
 return items.slice(0, limit);
}

function filterWorkspaceActivityFeed(items, filter = 'all') {
 const list = Array.isArray(items) ? items : [];
 const f = String(filter || 'all').toLowerCase();
 if (f === 'all') return list;
 return list.filter(it => it && it.kind === f);
}

const BUILTIN_TASK_TEMPLATES = [
 {
  id: 'builtin:bug_report',
  builtin: true,
  name: 'Bug Report',
  nameKo: '버그 리포트',
  titlePrefix: '[Bug] ',
  priority: 'high',
  description: '- [ ] Reproduce steps & environment\n- [ ] Identify root cause\n- [ ] Implement fix & add regression test',
 },
 {
  id: 'builtin:feature_spec',
  builtin: true,
  name: 'Feature Spec',
  nameKo: '기능 명세',
  titlePrefix: '[Feature] ',
  priority: 'normal',
  description: '- [ ] Confirm scope & acceptance criteria\n- [ ] Implement core behavior\n- [ ] Verify edge cases & tests',
 },
 {
  id: 'builtin:incident_check',
  builtin: true,
  name: 'Incident Check',
  nameKo: '장애 점검',
  titlePrefix: '[Incident] ',
  priority: 'high',
  description: '- [ ] Assess impact & blast radius\n- [ ] Apply mitigation & verify recovery\n- [ ] Document root cause & follow-up',
 },
];

function createTaskTemplatesStore(storage, storageKey = 'peers_bridge.taskTemplates') {
 const normPrio = p => (R5_CANONICAL_PRIORITIES.includes(String(p || '').toLowerCase()) ? String(p).toLowerCase() : 'normal');
 const readCustom = () => {
  try {
   if (!storage || typeof storage.getItem !== 'function') return [];
   const raw = JSON.parse(storage.getItem(storageKey) || '[]');
   if (!Array.isArray(raw)) return [];
   return raw
    .filter(x => x && typeof x === 'object' && String(x.name || '').trim())
    .slice(0, 30)
    .map(x => ({
     id: String(x.id || ('custom:' + Date.now())),
     builtin: false,
     name: String(x.name).trim().slice(0, 48),
     titlePrefix: String(x.titlePrefix || '').slice(0, 40),
     priority: normPrio(x.priority),
     description: String(x.description || '').slice(0, 2000),
    }));
  } catch { return []; }
 };
 const writeCustom = arr => {
  try {
   if (!storage || typeof storage.setItem !== 'function') return;
   storage.setItem(storageKey, JSON.stringify(arr.slice(0, 30)));
  } catch {}
 };
 return {
  list() { return [...BUILTIN_TASK_TEMPLATES, ...readCustom()]; },
  get(id) { return this.list().find(x => x.id === String(id || '')) || null; },
  save({ name, titlePrefix = '', priority = 'normal', description = '' } = {}) {
   const cleanName = String(name || '').trim().slice(0, 48);
   if (!cleanName) return null;
   const entry = {
    id: 'custom:' + Date.now() + ':' + Math.random().toString(36).slice(2, 6),
    builtin: false,
    name: cleanName,
    titlePrefix: String(titlePrefix || '').slice(0, 40),
    priority: normPrio(priority),
    description: String(description || '').slice(0, 2000),
   };
   const next = [entry, ...readCustom().filter(x => x.name.toLowerCase() !== cleanName.toLowerCase())].slice(0, 30);
   writeCustom(next);
   return entry;
  },
  remove(id) {
   const target = String(id || '');
   if (!target || target.startsWith('builtin:')) return false;
   const cur = readCustom();
   const next = cur.filter(x => x.id !== target);
   if (next.length === cur.length) return false;
   writeCustom(next);
   return true;
  },
 };
}

function applyTaskTemplateToFields(tpl, currentTitle = '') {
 if (!tpl || typeof tpl !== 'object') return null;
 const prefix = String(tpl.titlePrefix || '');
 const cur = String(currentTitle || '').trim();
 const title = prefix && !cur.startsWith(prefix.trim()) ? (prefix + cur) : (cur || prefix);
 const priority = R5_CANONICAL_PRIORITIES.includes(String(tpl.priority || '')) ? String(tpl.priority) : 'normal';
 return {
  title: title.slice(0, 140),
  priority,
  description: String(tpl.description || '').slice(0, 4000),
 };
}

function createRoomGoalsStore(storage, storageKey = 'peers_bridge.roomGoals') {
 const read = () => {
  const out = Object.create(null);
  try {
   if (!storage || typeof storage.getItem !== 'function') return out;
   const raw = JSON.parse(storage.getItem(storageKey) || '{}');
   if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return out;
   for (const [rid, val] of Object.entries(raw)) {
    if (!rid || !val || typeof val !== 'object') continue;
    const txt = String(val.text || '').trim().slice(0, 240);
    if (!txt) continue;
    out[rid] = { text: txt, collapsed: Boolean(val.collapsed), updatedAt: Number(val.updatedAt) || 0 };
   }
  } catch {}
  return out;
 };
 const write = map => {
  try {
   if (!storage || typeof storage.setItem !== 'function') return;
   storage.setItem(storageKey, JSON.stringify(map));
  } catch {}
 };
 return {
  get(roomId) {
   const id = String(roomId || '').trim();
   if (!id) return null;
   return read()[id] || null;
  },
  set(roomId, goalText) {
   const id = String(roomId || '').trim();
   if (!id || id === 'history') return null;
   const txt = String(goalText || '').trim().slice(0, 240);
   const map = read();
   if (!txt) { delete map[id]; write(map); return null; }
   map[id] = { text: txt, collapsed: false, updatedAt: Date.now() };
   write(map);
   return map[id];
  },
  clear(roomId) {
   const id = String(roomId || '').trim();
   if (!id) return;
   const map = read();
   if (map[id]) { delete map[id]; write(map); }
  },
  setCollapsed(roomId, collapsed) {
   const id = String(roomId || '').trim();
   if (!id) return null;
   const map = read();
   if (!map[id]) return null;
   map[id].collapsed = Boolean(collapsed);
   write(map);
   return map[id];
  },
 };
}

function pickNextNeedsYouRoom(rooms, currentRoomId = '') {
 const list = Array.isArray(rooms) ? rooms : [];
 const curId = String(currentRoomId || '');
 const candidates = list
  .filter(r => r && r.id && r.id !== 'history')
  .map(r => {
   const unread = Math.max(0, Number(r.unreadCount != null ? r.unreadCount : r.unreadCnt) || 0);
   const pendingApprovals = Math.max(0, Number(r.pendingApprovals) || 0);
   const unanswered = Math.max(0, Number(r.unansweredCount) || 0);
   const needsYou = Boolean(r.needsYou || (r.triage && r.triage.needsYou) || unread > 0 || pendingApprovals > 0 || unanswered > 0);
   return {
    id: String(r.id),
    name: String(r.name || (r.cfg && r.cfg.name) || r.id),
    unread,
    pendingApprovals,
    unanswered,
    needsYou,
    lastTs: Number(r.lastTs) || 0,
   };
  })
  .filter(r => r.needsYou);
 candidates.sort((a, b) =>
  (b.pendingApprovals - a.pendingApprovals)
  || (b.unread - a.unread)
  || (b.unanswered - a.unanswered)
  || (b.lastTs - a.lastTs)
  || a.id.localeCompare(b.id)
 );
 const total = candidates.length;
 if (!total) return { room: null, roomId: null, total: 0, remaining: 0 };
 const curIdx = candidates.findIndex(c => c.id === curId);
 const remaining = candidates.filter(c => c.id !== curId).length;
 if (total === 1 && curIdx === 0) return { room: null, roomId: null, total: 1, remaining: 0 };
 const nextRoom = curIdx >= 0 ? candidates[(curIdx + 1) % total] : candidates[0];
 return { room: nextRoom, roomId: nextRoom.id, total, remaining };
}
// --- End R5 UX Pure Helpers ---
// --- R6-10 UX Pure Helpers ---
function handleLinearShortcut(key, chordState, isInputFocused) {
 if (isInputFocused) return { action: null, nextChord: null };
 const k = String(key || '').toLowerCase();
 if (!k || k.length !== 1) return { action: null, nextChord: null };
 const now = Date.now();
 const hasActiveG = Boolean(chordState && chordState.prefix === 'g' && (chordState.at == null || (now - Number(chordState.at)) <= 1200));
 if (hasActiveG) {
  if (k === 'b') return { action: 'nav_board', nextChord: null };
  if (k === 'm') return { action: 'nav_messenger', nextChord: null };
  if (k === 't') return { action: 'nav_topology', nextChord: null };
  if (k === 'h') return { action: 'nav_today', nextChord: null };
  if (k === 's') return { action: 'nav_schedule', nextChord: null };
  return { action: null, nextChord: null };
 }
 if (k === 'g') return { action: null, nextChord: { prefix: 'g', at: now } };
 if (k === 'j') return { action: 'nav_next', nextChord: null };
 if (k === 'k') return { action: 'nav_prev', nextChord: null };
 if (k === 'c') return { action: 'create_task', nextChord: null };
 return { action: null, nextChord: null };
}
function formatMessageFoldMeta(rawText, threshold = 1200) {
 const str = String(rawText == null ? '' : rawText);
 const charCount = str.length;
 const limit = Number.isFinite(Number(threshold)) && Number(threshold) > 0 ? Number(threshold) : 1200;
 const shouldFold = charCount > limit;
 const cjkCount = (str.match(/[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/g) || []).length;
 const latinWords = str.replace(/[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]/g, ' ').trim().split(/\s+/).filter(Boolean).length;
 const minutesFloat = (cjkCount / 500) + (latinWords / 200);
 const readingMinutes = Math.max(1, Math.ceil(minutesFloat || (charCount / 900) || 1));
 const readingLabel = readingMinutes + ' min read';
 const previewText = shouldFold ? str.slice(0, Math.min(limit, 360)).trimEnd() + '…' : str;
 return { shouldFold, charCount, readingMinutes, readingLabel, previewText };
}
const TTS_SPEED_STEPS = [1, 1.25, 1.5, 2];
function normalizeTtsRate(val) {
 const n = Number(val);
 return TTS_SPEED_STEPS.includes(n) ? n : 1;
}
function nextTtsRate(cur) {
 const idx = TTS_SPEED_STEPS.indexOf(normalizeTtsRate(cur));
 return TTS_SPEED_STEPS[(idx + 1) % TTS_SPEED_STEPS.length];
}
const QUICK_REACTIONS = ['✅', '👀', '🔥', '❓'];
function createMsgReactionsStore(storage, storageKey = 'peers_bridge.msgReactions') {
 const load = () => {
  try {
   const raw = storage && typeof storage.getItem === 'function' ? storage.getItem(storageKey) : null;
   const parsed = raw ? JSON.parse(raw) : null;
   if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return Object.create(null);
   const out = Object.create(null);
   for (const [k, list] of Object.entries(parsed)) {
    if (k === '__proto__' || k === 'constructor' || k === 'prototype') continue;
    if (Array.isArray(list)) {
     const clean = list.filter(e => QUICK_REACTIONS.includes(e));
     if (clean.length) out[String(k)] = [...new Set(clean)];
    }
   }
   return out;
  } catch { return Object.create(null); }
 };
 const save = map => {
  try { if (storage && typeof storage.setItem === 'function') storage.setItem(storageKey, JSON.stringify(map)); } catch {}
 };
 return {
  get(msgId) {
   const map = load();
   const k = String(msgId == null ? '' : msgId);
   return (k && Object.prototype.hasOwnProperty.call(map, k)) ? map[k].slice() : [];
  },
  toggle(msgId, emoji) {
   if (msgId == null || !QUICK_REACTIONS.includes(emoji)) return [];
   const map = load();
   const k = String(msgId);
   const cur = Object.prototype.hasOwnProperty.call(map, k) ? map[k].slice() : [];
   const idx = cur.indexOf(emoji);
   if (idx >= 0) cur.splice(idx, 1);
   else cur.push(emoji);
   if (cur.length) map[k] = cur;
   else delete map[k];
   save(map);
   return cur;
  },
  hasAny(msgId) {
   return this.get(msgId).length > 0;
  },
  sig(msgIds) {
   const map = load();
   const ids = Array.isArray(msgIds) ? msgIds : Object.keys(map);
   return ids.map(id => {
    const k = String(id == null ? '' : id);
    return (k && Object.prototype.hasOwnProperty.call(map, k)) ? (k + ':' + map[k].join('')) : '';
   }).filter(Boolean).join(',');
  },
 };
}
function computeMinimapPoints(entries, bounds, width = 140, height = 96) {
 const list = Array.isArray(entries) ? entries : [];
 const b = bounds || { minX: 0, maxX: 1000, minY: 0, maxY: 760 };
 const spanX = Math.max(1, (b.maxX - b.minX) || 1000);
 const spanY = Math.max(1, (b.maxY - b.minY) || 760);
 const pad = 10;
 const innerW = Math.max(1, width - pad * 2);
 const innerH = Math.max(1, height - pad * 2);
 return list.map(pt => ({
  id: String(pt.id || ''),
  x: Math.round((pad + ((Number(pt.x) - b.minX) / spanX) * innerW) * 10) / 10,
  y: Math.round((pad + ((Number(pt.y) - b.minY) / spanY) * innerH) * 10) / 10,
  online: Boolean(pt.online),
  selected: Boolean(pt.selected),
 }));
}
function computeOnlineBounds(entries, onlineIds, fallbackBounds) {
 const onSet = onlineIds instanceof Set ? onlineIds : new Set(Array.isArray(onlineIds) ? onlineIds : []);
 const pts = (Array.isArray(entries) ? entries : []).filter(p => p && onSet.has(p.id));
 if (!pts.length) return fallbackBounds || null;
 let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
 for (const p of pts) {
  if (p.x - 110 < minX) minX = p.x - 110;
  if (p.x + 110 > maxX) maxX = p.x + 110;
  if (p.y - 60 < minY) minY = p.y - 60;
  if (p.y + 60 > maxY) maxY = p.y + 60;
 }
 return { minX, maxX, minY, maxY };
}
// Another device cannot open an address that only works on this computer.
function isLoopbackOrigin(origin) {
 try {
  const host = new URL(String(origin)).hostname.replace(/^\[|\]$/g, '').toLowerCase();
  return host === 'localhost' || host.endsWith('.localhost') || host === '::1' || host === '::' || host === '0.0.0.0'
   || /^127(\.\d+){3}$/.test(host) || /^::ffff:(127\.|7f)/.test(host);
 } catch { return false; }
}
function formatNetDiagSummary(diag = {}) {
 const connected = Boolean(diag.connected);
 const stateLabel = diag.label ? String(diag.label) : (connected ? 'LIVE' : 'OFFLINE');
 const rtt = Number(diag.rttMs);
 const rttLabel = Number.isFinite(rtt) && rtt >= 0 ? ('RTT ' + Math.round(rtt) + ' ms') : 'RTT — ms';
 const syncAt = Number(diag.lastSyncAt);
 const lastSyncLabel = Number.isFinite(syncAt) && syncAt > 0 ? new Date(syncAt).toTimeString().slice(0, 8) : '—';
 return { stateLabel, rttLabel, lastSyncLabel };
}
const ONBOARDING_MILESTONES = ['room', 'cmdk', 'board', 'search'];
function createOnboardingStore(storage, dismissedKey = 'peers_bridge.onboardingDismissed', stepsKey = 'peers_bridge.onboardingSteps') {
 const readSteps = () => {
  try {
   const raw = storage && typeof storage.getItem === 'function' ? storage.getItem(stepsKey) : null;
   const arr = raw ? JSON.parse(raw) : [];
   return Array.isArray(arr) ? arr.filter(s => ONBOARDING_MILESTONES.includes(s)) : [];
  } catch { return []; }
 };
 return {
  getState() {
   let dismissed = false;
   try {
    if (storage && typeof storage.getItem === 'function') {
     dismissed = storage.getItem(dismissedKey) === '1';
     if (!dismissed && dismissedKey === 'peers_bridge.onboardingDismissed' && storage.getItem('peers_onboard_dismissed') === '1') {
      dismissed = true;
      if (typeof storage.setItem === 'function') storage.setItem(dismissedKey, '1');
      if (typeof storage.removeItem === 'function') storage.removeItem('peers_onboard_dismissed');
     }
    }
   } catch {}
   const done = [...new Set(readSteps())];
   return { dismissed, done, total: ONBOARDING_MILESTONES.length, allDone: done.length >= ONBOARDING_MILESTONES.length };
  },
  complete(step) {
   if (!ONBOARDING_MILESTONES.includes(step)) return this.getState();
   const done = [...new Set([...readSteps(), step])];
   try { if (storage && typeof storage.setItem === 'function') storage.setItem(stepsKey, JSON.stringify(done)); } catch {}
   return this.getState();
  },
  dismiss() {
   try {
    if (storage && typeof storage.setItem === 'function') storage.setItem(dismissedKey, '1');
    if (dismissedKey === 'peers_bridge.onboardingDismissed' && storage && typeof storage.removeItem === 'function') {
     storage.removeItem('peers_onboard_dismissed');
    }
   } catch {}
   return this.getState();
  },
 };
}
const FORBIDDEN_PREF_KEYS = new Set(['__proto__', 'constructor', 'prototype']);
const EXCLUDED_PREF_KEYS = new Set(['peers_bridge.token']);
function exportUiPreferencesJson(storage) {
 const prefs = {};
 if (storage && typeof storage.length === 'number' && typeof storage.key === 'function' && typeof storage.getItem === 'function') {
  const keys = [];
  for (let i = 0; i < storage.length; i++) {
   const k = storage.key(i);
   if (typeof k === 'string' && k.startsWith('peers_bridge.') && !EXCLUDED_PREF_KEYS.has(k) && !FORBIDDEN_PREF_KEYS.has(k)) keys.push(k);
  }
  keys.sort();
  for (const k of keys) {
   const v = storage.getItem(k);
   if (typeof v === 'string') prefs[k] = v;
  }
 }
 return JSON.stringify({ version: 1, namespace: 'peers_bridge', exportedAt: new Date().toISOString(), prefs }, null, 2);
}
function validateUiPreferencesImport(jsonStr) {
 if (typeof jsonStr !== 'string' || !jsonStr.trim()) return { ok: false, error: 'Empty JSON input' };
 if (/"(__proto__|constructor|prototype)"\s*:/.test(jsonStr)) return { ok: false, error: 'Forbidden prototype key rejected' };
 let parsed;
 try { parsed = JSON.parse(jsonStr); } catch { return { ok: false, error: 'Invalid JSON syntax' }; }
 if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) return { ok: false, error: 'Backup must be a JSON object' };
 const src = (parsed.prefs && typeof parsed.prefs === 'object' && !Array.isArray(parsed.prefs)) ? parsed.prefs : parsed;
 const entries = Object.create(null);
 let count = 0;
 for (const k of Object.keys(src)) {
  if (FORBIDDEN_PREF_KEYS.has(k)) return { ok: false, error: 'Forbidden key: ' + k };
  if (!k.startsWith('peers_bridge.')) return { ok: false, error: 'Disallowed key outside peers_bridge.* allowlist: ' + k };
  if (EXCLUDED_PREF_KEYS.has(k)) continue;
  const v = src[k];
  if (typeof v !== 'string') return { ok: false, error: 'Preference value must be a string for ' + k };
  entries[k] = v;
  count += 1;
 }
 return { ok: true, entries, count };
}
function normalizeZenModePref(val) {
 return val === true || val === '1' || val === 'true';
}
const CANONICAL_TASK_STATUSES = ['queued', 'in_progress', 'review', 'done'];
const CANONICAL_TASK_PRIORITIES = ['high', 'normal', 'low'];
function applyBoardMultiFilter(tasks, criteria = {}, nowMs = Date.now()) {
 const list = Array.isArray(tasks) ? tasks : [];
 const c = criteria || {};
 const status = c.status && c.status !== 'all' ? String(c.status) : 'all';
 const priority = c.priority && c.priority !== 'all' ? String(c.priority) : 'all';
 const assignee = c.assignee && c.assignee !== 'all' ? String(c.assignee) : 'all';
 const age = c.age && c.age !== 'all' ? String(c.age) : 'all';
 const hasChecklist = c.hasChecklist && c.hasChecklist !== 'all' ? String(c.hasChecklist) : 'all';
 const ageLimitMs = age === '24h' ? 86400000 : (age === '7d' ? 7 * 86400000 : (age === '30d' ? 30 * 86400000 : 0));
 return list.filter(tk => {
  if (!tk) return false;
  if (status !== 'all' && String(tk.status || 'queued') !== status) return false;
  if (priority !== 'all' && String(tk.priority || 'normal') !== priority) return false;
  if (assignee !== 'all') {
   const assignees = Array.isArray(tk.assignees) ? tk.assignees.filter(Boolean) : [];
   if (assignee === '__unassigned__') { if (assignees.length > 0) return false; }
   else if (!assignees.includes(assignee)) return false;
  }
  if (ageLimitMs > 0) {
   const ts = Date.parse(tk.updated_at || tk.created_at || '');
   if (!Number.isFinite(ts) || (nowMs - ts) > ageLimitMs) return false;
  }
  if (hasChecklist !== 'all') {
   const desc = String(tk.description || '');
   const hasCl = /^\s*[-*]\s+\[[ xX]\]\s+/m.test(desc) || (Array.isArray(tk.checklist) && tk.checklist.length > 0);
   if (hasChecklist === 'yes' && !hasCl) return false;
   if (hasChecklist === 'no' && hasCl) return false;
  }
  return true;
 });
}
function countActiveMultiFilters(criteria = {}) {
 const c = criteria || {};
 return ['status', 'priority', 'assignee', 'age', 'hasChecklist'].filter(k => c[k] && c[k] !== 'all').length;
}
function markdownTableToCsv(headers, rows) {
 const esc = cell => {
  const s = String(cell == null ? '' : cell);
  return /[",\r\n]/.test(s) ? ('"' + s.replace(/"/g, '""') + '"') : s;
 };
 const lines = [];
 if (Array.isArray(headers) && headers.length) lines.push(headers.map(esc).join(','));
 for (const row of (Array.isArray(rows) ? rows : [])) {
  lines.push((Array.isArray(row) ? row : []).map(esc).join(','));
 }
 return lines.join('\r\n');
}
function sortMarkdownTableRows(rows, colIdx, dir = 'asc') {
 const mult = dir === 'desc' ? -1 : 1;
 return (Array.isArray(rows) ? rows.slice() : []).sort((a, b) => {
  const av = String((a && a[colIdx]) == null ? '' : a[colIdx]).trim();
  const bv = String((b && b[colIdx]) == null ? '' : b[colIdx]).trim();
  const an = Number(av.replace(/[,%$]/g, '')), bn = Number(bv.replace(/[,%$]/g, ''));
  if (av !== '' && bv !== '' && Number.isFinite(an) && Number.isFinite(bn)) return (an - bn) * mult;
  return av.localeCompare(bv, undefined, { numeric: true, sensitivity: 'base' }) * mult;
 });
}
const JSON_TREE_MAX_DEPTH = 8;
function tryParsePrettyJson(raw) {
 const s = String(raw == null ? '' : raw).trim();
 if (!s) return { ok: false, value: null };
 try {
  const value = JSON.parse(s);
  if (value !== null && typeof value === 'object') return { ok: true, value };
  return { ok: false, value: null };
 } catch {
  return { ok: false, value: null };
 }
}
function isWithinQuietHours(nowDate, cfg) {
 if (!cfg || !cfg.enabled) return false;
 const parseHm = str => {
  const m = /^(\d{1,2}):(\d{2})$/.exec(String(str || '').trim());
  if (!m) return null;
  const h = Number(m[1]), mn = Number(m[2]);
  if (h < 0 || h > 23 || mn < 0 || mn > 59) return null;
  return h * 60 + mn;
 };
 const startMin = parseHm(cfg.start || '22:00');
 const endMin = parseHm(cfg.end || '07:00');
 if (startMin == null || endMin == null || startMin === endMin) return false;
 const d = nowDate instanceof Date ? nowDate : new Date(nowDate || Date.now());
 const curMin = d.getHours() * 60 + d.getMinutes();
 if (startMin < endMin) return curMin >= startMin && curMin < endMin;
 return curMin >= startMin || curMin < endMin;
}
function enqueueOutboxItem(list, item) {
 const cur = Array.isArray(list) ? list.slice() : [];
 if (!item || !item.roomId || !String(item.text || '').trim()) return cur;
 const id = String(item.id || ('ob-' + Date.now() + '-' + cur.length));
 const clean = {
  id,
  roomId: String(item.roomId),
  text: String(item.text),
  sendTargets: Array.isArray(item.sendTargets) ? item.sendTargets.map(String) : [],
  replyToId: item.replyToId != null ? Number(item.replyToId) : null,
  createTask: Boolean(item.createTask),
  queuedAt: item.queuedAt || new Date().toISOString(),
 };
 return [...cur.filter(x => x && x.id !== id), clean].slice(-50);
}
function removeOutboxItem(list, id) {
 const target = String(id == null ? '' : id);
 return (Array.isArray(list) ? list : []).filter(x => x && String(x.id) !== target);
}
function createOfflineOutboxStore(storage, storageKey = 'peers_bridge.offlineOutbox') {
 const load = () => {
  try {
   const raw = storage && typeof storage.getItem === 'function' ? storage.getItem(storageKey) : null;
   const arr = raw ? JSON.parse(raw) : [];
   return Array.isArray(arr) ? arr.filter(x => x && x.id && x.roomId) : [];
  } catch { return []; }
 };
 const save = list => {
  try { if (storage && typeof storage.setItem === 'function') storage.setItem(storageKey, JSON.stringify(list)); } catch {}
 };
 return {
  list: load,
  enqueue(item) { const next = enqueueOutboxItem(load(), item); save(next); return next; },
  remove(id) { const next = removeOutboxItem(load(), id); save(next); return next; },
  clear() { save([]); return []; },
 };
}
function sliceRoomWindow(items, visibleLimit = 120) {
 const list = Array.isArray(items) ? items : [];
 const lim = Number.isFinite(Number(visibleLimit)) && Number(visibleLimit) > 0 ? Math.floor(Number(visibleLimit)) : 120;
 if (list.length <= lim) return { visible: list.slice(), hiddenCount: 0, hasOlder: false, total: list.length };
 const hiddenCount = list.length - lim;
 return { visible: list.slice(hiddenCount), hiddenCount, hasOlder: true, total: list.length };
}
function buildTodayExecutiveBrief(snap = {}) {
 const rooms = Array.isArray(snap.rooms) ? snap.rooms : [];
 const approvals = Array.isArray(snap.approvals) ? snap.approvals : [];
 const tasks = Array.isArray(snap.tasks) ? snap.tasks : [];
 const botList = Array.isArray(snap.bots) ? snap.bots : [];
 const needsYouRooms = rooms.filter(r => r && r.id !== 'history' && ((Number(r.unreadCnt) || 0) > 0 || (Number(r.pendingApprovals) || 0) > 0 || Boolean(r.needsYou)));
 const pendingApprovals = approvals.filter(a => a && a.status === 'pending');
 const highTasks = tasks.filter(tk => tk && tk.status !== 'done' && tk.priority === 'high');
 const onlineBots = botList.filter(p => p && Boolean(p.online) && p.role !== 'human');
 const jumpItems = [];
 for (const ap of pendingApprovals.slice(0, 4)) {
  jumpItems.push({ kind: 'approval', title: String(ap.title || ('Approval #' + ap.id)), meta: 'Pending Approval', summary: String(ap.summary || ap.action || ap.title || '').trim().slice(0, 80), requester: String(ap.requester_name || ap.requester || ''), target: { type: 'room', roomId: ap.room_id || ap.relay_room_id || (ap.requester_id ? ('direct:' + ap.requester_id) : 'all'), msgId: ap.relay_message_id || null } });
 }
 for (const tk of highTasks.slice(0, 4)) {
  jumpItems.push({ kind: 'task', title: String(tk.title || ('Task #' + tk.id)), meta: String(tk.status || 'queued'), status: String(tk.status || 'queued'), assignee: String(tk.assignee || tk.assigned_to || ''), priority: String(tk.priority || ''), target: { type: 'task', taskId: tk.id } });
 }
 for (const rm of needsYouRooms.slice(0, 4)) {
  const unreadCnt = Number(rm.unreadCnt) || 0;
  jumpItems.push({ kind: 'room', title: String((rm.cfg && rm.cfg.name) || rm.name || rm.id), meta: String(unreadCnt) + ' unread', unread: unreadCnt, preview: String(rm.preview || rm.subtitle || rm.lastText || (rm.latest && rm.latest.body) || '').trim().slice(0, 80), target: { type: 'room', roomId: rm.id } });
 }
 return {
  kpis: {
   needsYouRooms: needsYouRooms.length,
   pendingApprovals: pendingApprovals.length,
   highTasks: highTasks.length,
   onlineBots: onlineBots.length,
  },
  jumpItems,
 };
}
function buildExecutiveBriefingMarkdown(snap = {}) {
 const brief = buildTodayExecutiveBrief(snap);
 const tasks = Array.isArray(snap.tasks) ? snap.tasks : [];
 const byStatus = { queued: 0, in_progress: 0, review: 0, done: 0 };
 for (const tk of tasks) { if (tk && Object.prototype.hasOwnProperty.call(byStatus, tk.status)) byStatus[tk.status] += 1; }
 const lines = [
  '# peers-bridge Executive Briefing',
  '',
  '- Generated: ' + (snap.generatedAt || new Date().toISOString()),
  '- Online Bots: ' + brief.kpis.onlineBots,
  '- Needs-You Rooms: ' + brief.kpis.needsYouRooms,
  '- Pending Approvals: ' + brief.kpis.pendingApprovals,
  '- High-Priority Open Tasks: ' + brief.kpis.highTasks,
  '- Board Breakdown: Queued ' + byStatus.queued + ' · In Progress ' + byStatus.in_progress + ' · Review ' + byStatus.review + ' · Done ' + byStatus.done,
 ];
 if (brief.jumpItems.length) {
  lines.push('', '## Priority Items');
  for (const item of brief.jumpItems) lines.push('- [' + item.kind + '] ' + item.title + ' (' + item.meta + ')');
 }
 return lines.join('\n');
}
function parseQuickCommandInput(raw) {
 const s = String(raw == null ? '' : raw).trim();
 if (!s.startsWith('>')) return null;
 const taskM = /^>\s*task\s*:\s*(.+)$/i.exec(s);
 if (taskM && taskM[1].trim()) return { type: 'task', title: taskM[1].trim() };
 const dmM = /^>\s*dm\s+@([^\s:]+)\s*:\s*(.+)$/i.exec(s);
 if (dmM && dmM[1].trim() && dmM[2].trim()) return { type: 'dm', botQuery: dmM[1].trim(), message: dmM[2].trim() };
 return null;
}
function createRecentCommandsStore(storage, storageKey = 'peers_bridge.cmdRecent', maxItems = 5) {
 const load = () => {
  try {
   const raw = storage && typeof storage.getItem === 'function' ? storage.getItem(storageKey) : null;
   const arr = raw ? JSON.parse(raw) : [];
   return Array.isArray(arr) ? arr.filter(x => x && x.id && x.title).slice(0, maxItems) : [];
  } catch { return []; }
 };
 const save = list => {
  try { if (storage && typeof storage.setItem === 'function') storage.setItem(storageKey, JSON.stringify(list)); } catch {}
 };
 return {
  list: load,
  record(item) {
   if (!item || !item.id || !item.title) return load();
   const clean = { id: String(item.id), title: String(item.title), icon: String(item.icon || '›') };
   const next = [clean, ...load().filter(x => x.id !== clean.id)].slice(0, maxItems);
   save(next);
   return next;
  },
 };
}
// --- End R6-10 UX Pure Helpers ---
// --- Post-v0.8.0 UX Pure Helpers ---
const ONBOARDING_BOT_TEMPLATES = Object.freeze([
 {
  id: 'openbot',
  category: 'cli',
  nameKo: 'OpenBot',
  nameEn: 'OpenBot',
  badgeKo: '로컬 CLI',
  badgeEn: 'Local CLI',
  transport: 'Host Bridge (SSE)',
  descKo: 'PC·서버의 OpenBot 호스트 하위 에이전트를 일괄 연결합니다.',
  descEn: 'Connect OpenBot host sub-agents from your PC or server.',
  registerKind: 'openbot',
  presetKey: 'openbot',
 },
 {
  id: 'grokbot',
  category: 'cloud',
  nameKo: 'GrokBot',
  nameEn: 'GrokBot',
  badgeKo: '클라우드 봇',
  badgeEn: 'Cloud Bots',
  transport: 'Cloud Multi-Agent',
  descKo: 'GrokBot 멀티 에이전트를 토큰 없는 설정 프롬프트로 연결합니다.',
  descEn: 'Connect GrokBot multi-agent via a token-free setup prompt.',
  registerKind: 'service',
  presetKey: 'grokbot',
 },
 {
  id: 'claude',
  category: 'cli',
  nameKo: 'Claude Code',
  nameEn: 'Claude Code',
  badgeKo: '로컬 CLI',
  badgeEn: 'Local CLI',
  transport: 'CLI Daemon / MCP',
  descKo: '내 Mac·Linux의 Claude Code를 상주 데몬 또는 MCP로 연결합니다.',
  descEn: 'Connect local Claude Code via persistent daemon or MCP.',
  registerKind: 'peer',
  presetKey: 'claude',
 },
 {
  id: 'codex',
  category: 'cli',
  nameKo: 'Codex',
  nameEn: 'Codex',
  badgeKo: '로컬 CLI',
  badgeEn: 'Local CLI',
  transport: 'CLI Daemon / MCP',
  descKo: '로컬 Codex CLI를 실시간 SSE 데몬 또는 config.toml로 연결합니다.',
  descEn: 'Connect local Codex CLI via real-time SSE daemon or config.toml.',
  registerKind: 'peer',
  presetKey: 'codex',
 },
 {
  id: 'muse',
  category: 'cloud',
  nameKo: 'Muse',
  nameEn: 'Muse',
  badgeKo: '클라우드 봇',
  badgeEn: 'Cloud Bots',
  transport: 'custom.peers-bridge',
  descKo: '서러게이트 커넥터 + 30초 폴링 워처(peers_inbox_watch.py) + 15초 훅 4요소로 연결합니다.',
  descEn: 'Connect via 4-element custom.peers-bridge surrogate architecture (30s inbox watcher peers_inbox_watch.py + 15s hook).',
  registerKind: 'service',
  presetKey: 'muse',
 },
 {
  id: 'pickle',
  category: 'appbot',
  nameKo: '피클·부이 앱봇',
  nameEn: 'Pickle · Bui App Bot',
  badgeKo: '앱봇',
  badgeEn: 'App Bots',
  transport: 'Vault HTTP + Routine',
  descKo: 'Vault ID/PW와 5분(부이 15분) /poll-messages 루틴으로 연결합니다.',
  descEn: 'Connect via Vault ID/PW and a 5m (15m Bui) /poll-messages routine.',
  registerKind: 'service',
  presetKey: 'pickle',
 },
 {
  id: 'hermes',
  category: 'cli',
  nameKo: 'Hermes Bot',
  nameEn: 'Hermes Bot',
  badgeKo: '로컬 게이트웨이',
  badgeEn: 'Local Gateway',
  transport: 'peers connect --hermes',
  descKo: 'Hermes Agent v1.0.0 Bot Mode의 기본·멀티프로필 봇을 한 번에 연결합니다.',
  descEn: 'Connect Hermes Agent v1.0.0 Bot Mode default and multi-profile bots together.',
  registerKind: 'wizard',
  presetKey: 'hermes',
  avatar: 'hermes',
 },
]);
function computeWorkspaceOnboardingSteps(ws = {}) {
 const src = ws && typeof ws === 'object' ? ws : {};
 const rawUrl = String(src.hubUrl || src.origin || '').trim();
 let hostLabel = String(src.hostLabel || '').trim();
 if (!hostLabel && rawUrl) {
  try { hostLabel = new URL(rawUrl).host; } catch { hostLabel = rawUrl.replace(/^https?:\/\//i, '').replace(/\/.*$/, ''); }
 }
 if (!hostLabel) hostLabel = '127.0.0.1:7899';
 const isLocalHost = /^(localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\])(?::\d+)?$/i.test(hostLabel);
 const hubConnected = Boolean(src.connected);
 const tunnelReady = Boolean(src.tunnelReady) || (Boolean(rawUrl) && (/^https:\/\//i.test(rawUrl) || !isLocalHost));
 const botArr = Array.isArray(src.bots) ? src.bots : [];
 const onlineBotsCount = Number.isFinite(Number(src.onlineBotsCount))
  ? Math.max(0, Math.floor(Number(src.onlineBotsCount)))
  : botArr.filter(b => b && (b.online === true || b.status === 'online') && b.role !== 'human').length;
 const messagesCount = Number.isFinite(Number(src.messagesCount)) ? Math.max(0, Math.floor(Number(src.messagesCount))) : 0;
 const firstTestDone = messagesCount > 0 || Boolean(src.hasTestMessage);
 const rulesDone = Boolean(src.pushEnabled || src.quietHoursEnabled || src.rulesConfigured || Number(src.approvalsCount) > 0);
 const rawSteps = [
  {
   id: 'hub_connected',
   done: hubConnected,
   titleKo: '허브 연결됨',
   titleEn: 'Hub Connected',
   subtitleKo: hubConnected ? (hostLabel + ' live') : '실시간 연결 대기 중',
   subtitleEn: hubConnected ? (hostLabel + ' live') : 'Waiting for live connection',
   actionLabelKo: '다시 연결',
   actionLabelEn: 'Reconnect',
  },
  {
   id: 'tunnel_ready',
   done: tunnelReady,
   titleKo: '외부 접속 / 터널 URL 준비',
   titleEn: 'External / Tunnel URL Ready',
   subtitleKo: tunnelReady ? (hostLabel + ' live') : '로컬 전용 — 외부 HTTPS/터널 주소를 설정하세요',
   subtitleEn: tunnelReady ? (hostLabel + ' live') : 'Local only — configure external HTTPS / tunnel URL',
   actionLabelKo: '연결 설정',
   actionLabelEn: 'Hub Access',
  },
  {
   id: 'first_bot_online',
   done: onlineBotsCount >= 1,
   titleKo: '첫 번째 봇 온라인',
   titleEn: 'First Bot Online',
   subtitleKo: onlineBotsCount >= 1 ? (onlineBotsCount + '개 봇 온라인') : '아직 온라인 봇이 없습니다',
   subtitleEn: onlineBotsCount >= 1 ? (onlineBotsCount + (onlineBotsCount === 1 ? ' bot online' : ' bots online')) : 'No bots online yet',
   actionLabelKo: '봇 연결하기',
   actionLabelEn: 'Connect Bot',
  },
  {
   id: 'first_test_msg',
   done: firstTestDone,
   titleKo: '첫 테스트 메시지 전송',
   titleEn: 'First Test Message Sent',
   subtitleKo: firstTestDone ? (Math.max(1, messagesCount) + '건 메시지 전달됨') : '온라인 봇에게 첫 인사를 보내 보세요',
   subtitleEn: firstTestDone ? (Math.max(1, messagesCount) + ' messages delivered') : 'Send a first hello message to a bot',
   actionLabelKo: '대화방 열기',
   actionLabelEn: 'Open Chat',
  },
  {
   id: 'rules_configured',
   done: rulesDone,
   titleKo: '승인 · 알림 규칙 설정',
   titleEn: 'Approval / Notification Rules Configured',
   subtitleKo: rulesDone ? '푸시 알림 / 방해 금지 / 승인 규칙 활성' : '푸시 알림이나 방해 금지 시간을 켜세요',
   subtitleEn: rulesDone ? 'Push alerts / quiet hours / approval rules active' : 'Enable push alerts or quiet hours',
   actionLabelKo: '알림 설정',
   actionLabelEn: 'Configure Alerts',
  },
 ];
 let activeStepId = null;
 for (const step of rawSteps) {
  if (!step.done && activeStepId === null) activeStepId = step.id;
 }
 const steps = rawSteps.map(step => Object.assign({}, step, { active: step.id === activeStepId }));
 const completedCount = steps.filter(s => s.done).length;
 return {
  completedCount,
  total: 5,
  progressRatio: completedCount / 5,
  activeStepId,
  allDone: completedCount === 5,
  steps,
 };
}
function parseQuickBotDraft(rawText) {
 const raw = String(rawText == null ? '' : rawText).trim();
 const low = raw.toLowerCase();
 let presetKey = 'muse';
 let botType = 'cloud';
 let botTypeLabelKo = '클라우드 봇 (Muse)';
 let botTypeLabelEn = 'Cloud Bot (Muse)';
 let transport = 'custom.peers-bridge (Surrogate)';
 let pollingLabel = '30s inbox watcher + 15s hook';
 let pollingLabelKo = '30초 폴링 워처 + 15초 훅';
 let defaultAlias = 'Muse';
 if (/\b(pickle|bui|appbot|ios)\b|피클|부이|앱봇/.test(low)) {
  presetKey = 'pickle';
  botType = 'appbot';
  botTypeLabelKo = '앱봇 (피클·부이)';
  botTypeLabelEn = 'App Bot (Pickle · Bui)';
  transport = 'HTTP API + Vault';
  pollingLabel = /15\s*(분|m|min)|부이|bui/.test(low) ? '15m /poll-messages routine' : '5m routine (min 15m Bui)';
  pollingLabelKo = /15\s*(분|m|min)|부이|bui/.test(low) ? '15분 /poll-messages 루틴' : '5분 루틴 (부이 최소 15분)';
  defaultAlias = /부이|bui/.test(low) ? '부이' : '피클';
 } else if (/\b(grok|grokbot)\b|그록/.test(low)) {
  presetKey = 'grokbot';
  botType = 'cloud';
  botTypeLabelKo = '클라우드 봇 (GrokBot)';
  botTypeLabelEn = 'Cloud Bot (GrokBot)';
  transport = 'Cloud Multi-Agent';
  pollingLabel = 'SSE listen + 15s hook';
  pollingLabelKo = '실시간 SSE + 15초 훅';
  defaultAlias = 'GrokBot';
 } else if (/\b(codex)\b|코덱스/.test(low)) {
  presetKey = 'codex';
  botType = 'cli';
  botTypeLabelKo = '로컬 CLI (Codex)';
  botTypeLabelEn = 'Local CLI (Codex)';
  transport = 'CLI Daemon (SSE)';
  pollingLabel = 'Real-time SSE (0 idle)';
  pollingLabelKo = '실시간 SSE (유휴 0)';
  defaultAlias = 'Codex';
 } else if (/\b(openbot|openclaw)\b|오픈봇/.test(low)) {
  presetKey = 'openbot';
  botType = 'cli';
  botTypeLabelKo = '로컬 호스트 (OpenBot)';
  botTypeLabelEn = 'Local Host (OpenBot)';
  transport = 'OpenBot Host Bridge';
  pollingLabel = 'Host SSE Push';
  pollingLabelKo = '호스트 SSE 푸시';
  defaultAlias = 'OpenBot';
 } else if (/\b(claude|gemini|agy|cli)\b|클로드|제미나이|로컬|터미널|맥/.test(low)) {
  presetKey = 'claude';
  botType = 'cli';
  botTypeLabelKo = '로컬 CLI (Claude Code)';
  botTypeLabelEn = 'Local CLI (Claude Code)';
  transport = 'CLI Daemon (SSE)';
  pollingLabel = 'Real-time SSE (0 idle)';
  pollingLabelKo = '실시간 SSE (유휴 0)';
  defaultAlias = 'Claude-Code';
 }
 if (/15\s*(분|m|min)/.test(low) && botType === 'appbot') { pollingLabel = '15m /poll-messages routine'; pollingLabelKo = '15분 /poll-messages 루틴'; }
 else if (/5\s*(분|m|min)/.test(low) && botType === 'appbot') { pollingLabel = '5m /poll-messages routine'; pollingLabelKo = '5분 /poll-messages 루틴'; }
 else if (/실시간|\bsse\b/.test(low) && botType === 'cli') { pollingLabel = 'Real-time SSE (0 idle)'; pollingLabelKo = '실시간 SSE (유휴 0)'; }

 let approvalMode = 'review';
 let approvalLabelKo = '실행 전 직접 확인';
 let approvalLabelEn = 'Review Before Run';
 if (/자동\s*승인|auto[\s_-]*approve|승인\s*없이/.test(low)) {
  approvalMode = 'auto';
  approvalLabelKo = '자동 승인 (주의 필요)';
  approvalLabelEn = 'Auto-Approve (Caution)';
 } else if (/승인|approval|배포|deploy|결제|삭제|운영|prod/.test(low)) {
  approvalMode = 'required';
  approvalLabelKo = '대표님 승인 필수 (Gate)';
  approvalLabelEn = 'Approval Required (CEO Gate)';
 }
 const namedMatch = /["'“”]([^"'“”]{2,32})["'“”]/.exec(raw);
 const alias = namedMatch ? namedMatch[1].trim() : defaultAlias;
 return {
  rawText: raw,
  alias,
  botType,
  botTypeLabelKo,
  botTypeLabelEn,
  presetKey,
  transport,
  approvalMode,
  approvalLabelKo,
  approvalLabelEn,
  approvalWarn: true,
  pollingLabel,
  pollingLabelKo,
  summary: raw || (botType === 'appbot' ? '앱봇 자동 수신 루틴 연결' : (botType === 'cli' ? '로컬 코딩 CLI 데몬 연결' : 'Muse 서러게이트 커넥터 연결')),
 };
}
function filterOnboardingTemplates(category = 'all') {
 const cat = String(category || 'all').toLowerCase();
 if (cat === 'all') return ONBOARDING_BOT_TEMPLATES.slice();
 return ONBOARDING_BOT_TEMPLATES.filter(item => item.category === cat);
}
function detectOnlineTemplateIds(botList) {
 const list = Array.isArray(botList) ? botList : [];
 const found = new Set();
 for (const b of list) {
  if (!b) continue;
  const isLive = b.online === true || String(b.status || '').toLowerCase() === 'online';
  if (!isLive) continue;
  const hay = [
   b.role,
   b.alias,
   b.id,
   b.kind,
   b.client_adapter,
   b.service_config && b.service_config.provider,
   b.service_config && b.service_config.adapter,
  ].filter(Boolean).join(' ').toLowerCase();
  if (hay.includes('muse') || hay.includes('뮤즈')) found.add('muse');
  if (hay.includes('grokbot') || hay.includes('grok')) found.add('grokbot');
  if (hay.includes('openbot') || b.kind === 'openbot' || b.role === 'host') found.add('openbot');
  if (hay.includes('claude')) found.add('claude');
  if (hay.includes('codex')) found.add('codex');
  if (hay.includes('pickle') || hay.includes('bui') || hay.includes('피클') || hay.includes('부이')) found.add('pickle');
  if (String(b.role || '').toLowerCase() === 'hermes' || String(b.agent_id || '').toLowerCase().startsWith('hermes:') || hay.includes('hermes') || hay.includes('claude_peers_bridge')) found.add('hermes');
 }
 return [...found];
}
function normalizeHostCliState(host, botList = []) {
 const h = host && typeof host === 'object' ? host : {};
 const caps = h.host_capabilities && typeof h.host_capabilities === 'object' ? h.host_capabilities : null;
 const rawInstalled = caps ? caps.installed_clis : null;
 const installedClis = [];
 if (Array.isArray(rawInstalled)) {
  for (const item of rawInstalled) {
   if (!item) continue;
   if (typeof item === 'string') {
    const cli = item.trim();
    if (cli) installedClis.push({ cli, version: '', path: '', default_cwd: '', installed: true, available: true });
   } else if (typeof item === 'object') {
    const cli = String(item.cli || item.name || item.id || '').trim();
    if (cli) {
     const isInstalled = typeof item.installed === 'boolean' ? item.installed : item.available !== false;
     installedClis.push({
      cli,
      version: String(item.version || '').trim(),
      path: String(item.path || item.bin || '').trim(),
      default_cwd: String(item.default_cwd || '').trim(),
      installed: isInstalled,
      available: isInstalled,
     });
    }
   }
  }
 } else if (rawInstalled && typeof rawInstalled === 'object') {
  for (const [k, v] of Object.entries(rawInstalled)) {
   const cli = String(k || '').trim();
   if (!cli) continue;
   if (typeof v === 'string') installedClis.push({ cli, version: v.trim(), path: '', default_cwd: '', installed: true, available: true });
   else if (v && typeof v === 'object') {
    const isInstalled = typeof v.installed === 'boolean' ? v.installed : v.available !== false;
    installedClis.push({
     cli,
     version: String(v.version || '').trim(),
     path: String(v.path || v.bin || '').trim(),
     default_cwd: String(v.default_cwd || '').trim(),
     installed: isInstalled,
     available: isInstalled,
    });
   }
  }
 }
 const peerArr = Array.isArray(botList) ? botList : [];
 const liveByName = new Map();
 for (const p of peerArr) {
  if (!p) continue;
  const isLive = p.online === true || String(p.status || '').toLowerCase() === 'online';
  const key = String(p.alias || p.id || '').trim().toLowerCase();
  if (key) liveByName.set(key, isLive);
  const agKey = String(p.agent_id || '').trim().toLowerCase();
  if (agKey) liveByName.set(agKey, isLive);
 }
 const byKey = new Map();
 const ingest = (arr, source) => {
  if (!Array.isArray(arr)) return;
  for (const raw of arr) {
   if (!raw || typeof raw !== 'object') continue;
   const cli = String(raw.cli || raw.kind || raw.tool || 'claude').trim().toLowerCase() || 'claude';
   const rawAgentId = (String(raw.agent_id ?? '').trim() || String(raw.id ?? '').trim()).toLowerCase();
   const alias = String(raw.alias ?? '').trim() || String(raw.name ?? '').trim() || rawAgentId || cli;
   if (!alias) continue;
   const key = rawAgentId || alias.toLowerCase();
   const prev = byKey.get(key) || {};
   const agentId = rawAgentId || prev.agent_id || '';
   const enabled = raw.enabled != null ? Boolean(raw.enabled) : (prev.enabled != null ? prev.enabled : true);
   const cwd = String(raw.cwd != null ? raw.cwd : (prev.cwd || '')).trim();
   const autoApprove = raw.auto_approve != null ? Boolean(raw.auto_approve) : Boolean(prev.auto_approve);
   let st = String(raw.status || raw.state || prev.status || '').trim().toLowerCase();
   const liveMatch = (agentId && liveByName.has(agentId))
    ? liveByName.get(agentId)
    : (liveByName.has(alias.toLowerCase()) ? liveByName.get(alias.toLowerCase()) : undefined);
   if (!st && liveMatch !== undefined) st = liveMatch ? 'online' : 'stopped';
   if (!st) st = enabled ? (source === 'managed' ? 'running' : 'pending') : 'stopped';
   byKey.set(key, { agent_id: agentId, alias, name: alias, cli, enabled, cwd, auto_approve: autoApprove, status: st });
  }
 };
 ingest(h.managed_bots, 'managed');
 ingest(caps && caps.managed_bots, 'managed');
 ingest(h.desired_cli_bots, 'desired');
 return {
  hasCapabilities: Boolean(caps && (installedClis.length > 0 || Array.isArray(caps.managed_bots) || Object.keys(caps).length > 0)),
  installedClis,
  bots: [...byKey.values()],
 };
}
function buildHostCliBotsPayload(entries) {
 const list = Array.isArray(entries) ? entries : [];
 const bots = [];
 for (const item of list) {
  if (!item || typeof item !== 'object') continue;
  const cli = String(item.cli || '').trim().toLowerCase();
  const alias = String(item.alias ?? '').trim() || String(item.name ?? '').trim() || cli;
  if (!cli || !alias) continue;
  const rawAgentId = (String(item.agent_id ?? '').trim() || String(item.id ?? '').trim()).toLowerCase();
  const agentId = /^[a-z0-9][a-z0-9_-]{0,63}$/.test(rawAgentId) ? rawAgentId : '';
  bots.push({
   agent_id: agentId,
   alias,
   cli,
   cwd: String(item.cwd || '').trim(),
   auto_approve: Boolean(item.auto_approve),
   enabled: item.enabled === undefined ? true : Boolean(item.enabled),
  });
 }
 return { bots };
}
// --- End Post-v0.8.0 UX Pure Helpers ---
// --- Onboarding R6 Pure Helpers (#155-#164) ---
const ONBOARDING_DISMISSED_KEY = 'peers_bridge.onboardingDismissed';
const LEGACY_ONBOARDING_DISMISSED_KEY = 'peers_onboard_dismissed';
function readUnifiedOnboardingDismissed(storage) {
 if (!storage || typeof storage.getItem !== 'function') return false;
 try {
  if (storage.getItem(ONBOARDING_DISMISSED_KEY) === '1') return true;
  if (storage.getItem(LEGACY_ONBOARDING_DISMISSED_KEY) === '1') {
   if (typeof storage.setItem === 'function') storage.setItem(ONBOARDING_DISMISSED_KEY, '1');
   if (typeof storage.removeItem === 'function') storage.removeItem(LEGACY_ONBOARDING_DISMISSED_KEY);
   return true;
  }
 } catch {}
 return false;
}
function writeUnifiedOnboardingDismissed(storage, dismissed = true) {
 if (!storage || typeof storage.setItem !== 'function') return false;
 try {
  if (dismissed) storage.setItem(ONBOARDING_DISMISSED_KEY, '1');
  else if (typeof storage.removeItem === 'function') storage.removeItem(ONBOARDING_DISMISSED_KEY);
  if (typeof storage.removeItem === 'function') storage.removeItem(LEGACY_ONBOARDING_DISMISSED_KEY);
  return true;
 } catch { return false; }
}
function buildMobilePairingFragmentUri(opts = {}) {
 const origin = String(opts.origin || '').trim().replace(/\/+$/, '');
 const hubName = String(opts.hubName || '').trim() || (() => {
  try { return new URL(origin).host; } catch { return 'peers-bridge'; }
 })();
 const includeToken = Boolean(opts.includeToken);
 const savedToken = String(opts.savedToken || '').trim();
 const params = new URLSearchParams({ url: origin, name: hubName });
 if (includeToken && savedToken) params.set('token', savedToken);
 return 'peersbridge://pair#' + params.toString();
}
function formatElapsedMmSs(elapsedMs) {
 const totalSec = Math.max(0, Math.floor(Number(elapsedMs || 0) / 1000));
 const mm = String(Math.floor(totalSec / 60)).padStart(2, '0');
 const ss = String(totalSec % 60).padStart(2, '0');
 return mm + ':' + ss;
}
const GS_QUICK_PRESETS = Object.freeze([
 Object.freeze({
  id: 'coding-cli',
  kubIcon: 'laptop',
  labelKo: 'Coding CLI',
  labelEn: 'Coding CLI',
  promptKo: 'Claude Code 로컬 CLI 코딩 에이전트 (Mac, 실시간 SSE)',
  promptEn: 'Claude Code local CLI coding agent on Mac with real-time SSE',
 }),
 Object.freeze({
  id: 'openbot',
  kubIcon: 'bot',
  labelKo: 'OpenBot',
  labelEn: 'OpenBot',
  promptKo: 'OpenBot 상시 호스트 브릿지 (배포 전 대표님 승인 필요)',
  promptEn: 'OpenBot always-on host bridge with approval required before deploy',
 }),
 Object.freeze({
  id: 'webhook',
  kubIcon: 'plug',
  labelKo: 'Webhook',
  labelEn: 'Webhook',
  promptKo: '매일 아침 브리핑 Webhook / 클라우드 봇 (승인 필요)',
  promptEn: 'Daily briefing Webhook / cloud bot with approval required',
 }),
]);
const _QR_GF_EXP = new Uint8Array(512);
const _QR_GF_LOG = new Uint8Array(256);
(() => {
 let x = 1;
 for (let i = 0; i < 255; i++) {
  _QR_GF_EXP[i] = x;
  _QR_GF_LOG[x] = i;
  x <<= 1;
  if (x & 0x100) x ^= 0x11d;
 }
 for (let i = 255; i < 512; i++) _QR_GF_EXP[i] = _QR_GF_EXP[i - 255];
})();
function _qrGfMul(a, b) {
 return (a === 0 || b === 0) ? 0 : _QR_GF_EXP[_QR_GF_LOG[a] + _QR_GF_LOG[b]];
}
function _qrRsRemainder(data, ecCount) {
 let gen = [1];
 for (let i = 0; i < ecCount; i++) {
  const next = new Array(gen.length + 1).fill(0);
  const f = _QR_GF_EXP[i];
  for (let j = 0; j < gen.length; j++) {
   next[j] ^= gen[j];
   next[j + 1] ^= _qrGfMul(gen[j], f);
  }
  gen = next;
 }
 const rem = new Array(ecCount).fill(0);
 for (let i = 0; i < data.length; i++) {
  const factor = data[i] ^ rem[0];
  rem.shift();
  rem.push(0);
  if (factor !== 0) {
   for (let j = 0; j < ecCount; j++) rem[j] ^= _qrGfMul(gen[j + 1], factor);
  }
 }
 return rem;
}
const _QR_EC_SPECS = Object.freeze({
 L: [
  null,
  [7, 1, 19, 0, 0],
  [10, 1, 34, 0, 0],
  [15, 1, 55, 0, 0],
  [20, 1, 80, 0, 0],
  [26, 1, 108, 0, 0],
  [18, 2, 68, 0, 0],
  [20, 2, 78, 0, 0],
  [24, 2, 97, 0, 0],
  [30, 2, 116, 0, 0],
  [18, 2, 68, 2, 69],
 ],
 M: [
  null,
  [10, 1, 16, 0, 0],
  [16, 1, 28, 0, 0],
  [26, 1, 44, 0, 0],
  [18, 2, 32, 0, 0],
  [24, 2, 43, 0, 0],
  [16, 4, 27, 0, 0],
  [18, 4, 31, 0, 0],
  [22, 2, 38, 2, 39],
  [22, 3, 36, 2, 37],
  [26, 4, 43, 1, 44],
 ],
});
const _QR_ALIGN = [
 null,
 [],
 [6, 18],
 [6, 22],
 [6, 26],
 [6, 30],
 [6, 34],
 [6, 22, 38],
 [6, 24, 42],
 [6, 26, 46],
 [6, 28, 50],
];
function _qrUtf8Bytes(str) {
 const s = String(str == null ? '' : str);
 if (typeof TextEncoder !== 'undefined') return Array.from(new TextEncoder().encode(s));
 const out = [];
 for (let i = 0; i < s.length; i++) {
  const c = s.charCodeAt(i);
  if (c < 0x80) out.push(c);
  else if (c < 0x800) out.push(0xc0 | (c >> 6), 0x80 | (c & 0x3f));
  else out.push(0xe0 | (c >> 12), 0x80 | ((c >> 6) & 0x3f), 0x80 | (c & 0x3f));
 }
 return out;
}
function _qrMaskBit(maskId, r, c) {
 if (maskId === 0) return (r + c) % 2 === 0;
 if (maskId === 1) return r % 2 === 0;
 if (maskId === 2) return c % 3 === 0;
 if (maskId === 3) return (r + c) % 3 === 0;
 if (maskId === 4) return (Math.floor(r / 2) + Math.floor(c / 3)) % 2 === 0;
 if (maskId === 5) return ((r * c) % 2) + ((r * c) % 3) === 0;
 if (maskId === 6) return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
 return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
}
function _qrApplyFormatBits(grid, size, ecc, maskId) {
 const ecIndicator = ecc === 'L' ? 1 : 0;
 const data = (ecIndicator << 3) | (maskId & 7);
 let rem = data;
 for (let i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
 const bits = ((data << 10) | rem) ^ 0x5412;
 const getBit = idx => (bits >>> idx) & 1;
 for (let i = 0; i <= 5; i++) grid[8][i] = getBit(14 - i);
 grid[8][7] = getBit(8);
 grid[8][8] = getBit(7);
 grid[7][8] = getBit(6);
 for (let i = 0; i <= 5; i++) grid[5 - i][8] = getBit(5 - i);
 for (let i = 0; i < 7; i++) grid[size - 1 - i][8] = getBit(14 - i);
 for (let i = 0; i < 8; i++) grid[8][size - 8 + i] = getBit(7 - i);
}
function _qrApplyVersionBits(grid, size, version) {
 if (version < 7) return;
 let rem = version;
 for (let i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
 const bits = (version << 12) | rem;
 for (let i = 0; i < 18; i++) {
  const bit = (bits >>> i) & 1;
  const a = Math.floor(i / 3);
  const b = size - 11 + (i % 3);
  grid[a][b] = bit;
  grid[b][a] = bit;
 }
}
function _qrPenalty(grid, size) {
 let penalty = 0;
 let dark = 0;
 for (let r = 0; r < size; r++) {
  let runColor = grid[r][0], runLen = 1;
  for (let c = 1; c < size; c++) {
   if (grid[r][c] === runColor) { runLen++; }
   else { if (runLen >= 5) penalty += 3 + (runLen - 5); runColor = grid[r][c]; runLen = 1; }
  }
  if (runLen >= 5) penalty += 3 + (runLen - 5);
  for (let c = 0; c < size; c++) {
   if (grid[r][c]) dark++;
   if (r < size - 1 && c < size - 1) {
    const v = grid[r][c];
    if (v === grid[r][c + 1] && v === grid[r + 1][c] && v === grid[r + 1][c + 1]) penalty += 3;
   }
  }
 }
 for (let c = 0; c < size; c++) {
  let runColor = grid[0][c], runLen = 1;
  for (let r = 1; r < size; r++) {
   if (grid[r][c] === runColor) { runLen++; }
   else { if (runLen >= 5) penalty += 3 + (runLen - 5); runColor = grid[r][c]; runLen = 1; }
  }
  if (runLen >= 5) penalty += 3 + (runLen - 5);
 }
 const k = Math.floor(Math.abs(dark * 20 - size * size * 10) / (size * size));
 penalty += k * 10;
 return penalty;
}
function encodeQrMatrix(input, preferredEcc = 'M') {
 const bytes = _qrUtf8Bytes(input);
 const tryOrder = preferredEcc === 'L' ? ['L'] : ['M', 'L'];
 let version = 0, ecc = 'M', spec = null;
 for (const candEcc of tryOrder) {
  const table = _QR_EC_SPECS[candEcc];
  for (let v = 1; v <= 10; v++) {
   const s = table[v];
   const totalDataCw = s[1] * s[2] + s[3] * s[4];
   const needBits = 4 + (v <= 9 ? 8 : 16) + bytes.length * 8;
   if (needBits <= totalDataCw * 8) {
    version = v; ecc = candEcc; spec = s; break;
   }
  }
  if (version) break;
 }
 if (!version || !spec) return null;
 const [ecPerBlock, g1Blocks, g1DataCw, g2Blocks, g2DataCw] = spec;
 const totalDataCw = g1Blocks * g1DataCw + g2Blocks * g2DataCw;
 const bits = [];
 const pushBits = (val, len) => { for (let i = len - 1; i >= 0; i--) bits.push((val >>> i) & 1); };
 pushBits(0x4, 4);
 pushBits(bytes.length, version <= 9 ? 8 : 16);
 for (const b of bytes) pushBits(b, 8);
 const capBits = totalDataCw * 8;
 const termLen = Math.min(4, capBits - bits.length);
 for (let i = 0; i < termLen; i++) bits.push(0);
 while (bits.length % 8 !== 0) bits.push(0);
 const dataCw = [];
 for (let i = 0; i < bits.length; i += 8) {
  let byte = 0;
  for (let j = 0; j < 8; j++) byte = (byte << 1) | bits[i + j];
  dataCw.push(byte);
 }
 const padBytes = [0xec, 0x11];
 for (let idx = 0; dataCw.length < totalDataCw; idx++) dataCw.push(padBytes[idx & 1]);
 const dataBlocks = [], ecBlocks = [];
 let offset = 0;
 for (let b = 0; b < g1Blocks; b++) {
  const blk = dataCw.slice(offset, offset + g1DataCw);
  offset += g1DataCw;
  dataBlocks.push(blk);
  ecBlocks.push(_qrRsRemainder(blk, ecPerBlock));
 }
 for (let b = 0; b < g2Blocks; b++) {
  const blk = dataCw.slice(offset, offset + g2DataCw);
  offset += g2DataCw;
  dataBlocks.push(blk);
  ecBlocks.push(_qrRsRemainder(blk, ecPerBlock));
 }
 const interleaved = [];
 const maxDataLen = Math.max(g1DataCw, g2DataCw);
 for (let i = 0; i < maxDataLen; i++) {
  for (const blk of dataBlocks) { if (i < blk.length) interleaved.push(blk[i]); }
 }
 for (let i = 0; i < ecPerBlock; i++) {
  for (const blk of ecBlocks) { if (i < blk.length) interleaved.push(blk[i]); }
 }
 const size = version * 4 + 17;
 const base = Array.from({ length: size }, () => new Uint8Array(size));
 const isFunc = Array.from({ length: size }, () => new Uint8Array(size));
 const setFunc = (r, c, v) => {
  if (r < 0 || r >= size || c < 0 || c >= size) return;
  base[r][c] = v ? 1 : 0;
  isFunc[r][c] = 1;
 };
 const drawFinder = (top, left) => {
  for (let dr = -1; dr <= 7; dr++) {
   for (let dc = -1; dc <= 7; dc++) {
    const r = top + dr, c = left + dc;
    if (r < 0 || r >= size || c < 0 || c >= size) continue;
    const inOuter = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
    const isBorder = dr === 0 || dr === 6 || dc === 0 || dc === 6;
    const isInner = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
    setFunc(r, c, inOuter && (isBorder || isInner) ? 1 : 0);
   }
  }
 };
 drawFinder(0, 0);
 drawFinder(0, size - 7);
 drawFinder(size - 7, 0);
 for (let i = 8; i < size - 8; i++) {
  setFunc(6, i, i % 2 === 0 ? 1 : 0);
  setFunc(i, 6, i % 2 === 0 ? 1 : 0);
 }
 const centers = _QR_ALIGN[version];
 for (const cr of centers) {
  for (const cc of centers) {
   if ((cr === 6 && cc === 6) || (cr === 6 && cc === size - 7) || (cr === size - 7 && cc === 6)) continue;
   for (let dr = -2; dr <= 2; dr++) {
    for (let dc = -2; dc <= 2; dc++) {
     const dark = Math.max(Math.abs(dr), Math.abs(dc)) !== 1;
     setFunc(cr + dr, cc + dc, dark ? 1 : 0);
    }
   }
  }
 }
 setFunc(4 * version + 9, 8, 1);
 for (let i = 0; i <= 8; i++) {
  if (i !== 6) { setFunc(8, i, 0); setFunc(i, 8, 0); }
 }
 for (let i = 0; i < 8; i++) setFunc(8, size - 8 + i, 0);
 for (let i = 0; i < 7; i++) setFunc(size - 7 + i, 8, 0);
 if (version >= 7) {
  for (let i = 0; i < 18; i++) {
   const a = Math.floor(i / 3), b = size - 11 + (i % 3);
   setFunc(a, b, 0);
   setFunc(b, a, 0);
  }
 }
 const totalBits = interleaved.length * 8;
 let bitIdx = 0;
 let upward = true;
 for (let col = size - 1; col >= 1; col -= 2) {
  if (col === 6) col = 5;
  for (let step = 0; step < size; step++) {
   const row = upward ? (size - 1 - step) : step;
   for (let dx = 0; dx < 2; dx++) {
    const c = col - dx;
    if (isFunc[row][c]) continue;
    let bit = 0;
    if (bitIdx < totalBits) {
     bit = (interleaved[bitIdx >>> 3] >>> (7 - (bitIdx & 7))) & 1;
     bitIdx++;
    }
    base[row][c] = bit;
   }
  }
  upward = !upward;
 }
 let bestGrid = null, bestPenalty = Infinity, bestMask = 0;
 for (let maskId = 0; maskId < 8; maskId++) {
  const cand = base.map((row, r) => {
   const copy = new Uint8Array(row);
   for (let c = 0; c < size; c++) {
    if (!isFunc[r][c] && _qrMaskBit(maskId, r, c)) copy[c] ^= 1;
   }
   return copy;
  });
  _qrApplyFormatBits(cand, size, ecc, maskId);
  _qrApplyVersionBits(cand, size, version);
  const pen = _qrPenalty(cand, size);
  if (pen < bestPenalty) { bestPenalty = pen; bestGrid = cand; bestMask = maskId; }
 }
 return {
  version,
  ecc,
  mask: bestMask,
  size,
  modules: bestGrid.map(row => Array.from(row)),
 };
}
function buildQrSvgPath(matrix, quiet = 4) {
 if (!matrix || !Array.isArray(matrix.modules)) return '';
 const q = Math.max(0, Math.floor(Number(quiet) || 0));
 const parts = [];
 for (let r = 0; r < matrix.size; r++) {
  const row = matrix.modules[r];
  for (let c = 0; c < matrix.size; c++) {
   if (row[c]) parts.push('M' + (c + q) + ' ' + (r + q) + 'h1v1h-1z');
  }
 }
 return parts.join('');
}
// --- End Onboarding R6 Pure Helpers ---
// --- Onboarding R7 Pure Helpers (#165-#174) ---
const PEERS_DOCTOR_CMD = 'peers doctor --env-file ~/.peers-bridge/hub.env';
function setTokenInputVisibility(inputEl, btnEl, visible, langCode = 'ko') {
 const show = Boolean(visible);
 if (inputEl) inputEl.type = show ? 'text' : 'password';
 if (btnEl) {
  btnEl.setAttribute('aria-pressed', String(show));
  const lbl = show
   ? (langCode === 'en' ? 'Hide token' : '토큰 숨기기')
   : (langCode === 'en' ? 'Show token' : '토큰 표시');
  btnEl.setAttribute('aria-label', lbl);
  btnEl.title = lbl;
 }
 return show;
}
function formatTokenCopyCountdown(seconds, langCode = 'ko') {
 const n = Math.max(0, Math.floor(Number(seconds) || 0));
 if (n > 0) {
  return langCode === 'en' ? ('Copied · clearing in ' + n + 's') : ('복사됨 · ' + n + '초 후 지움');
 }
 return langCode === 'en' ? 'Clipboard cleared' : '클립보드 지움';
}
function buildSanitizedTokenErrorReport(state = {}, meta = {}, nowIso = '') {
 const st = state && typeof state === 'object' ? state : {};
 const mt = meta && typeof meta === 'object' ? meta : {};
 const rawTok = String(st.candidate || '').trim().replace(/^Bearer\s+/i, '').trim();
 let detail = String(st.errorDetail || '').trim();
 if (rawTok) detail = detail.split(rawTok).join('[REDACTED]');
 detail = detail.replace(/Bearer\s+[A-Za-z0-9._~+/=-]+/gi, 'Bearer [REDACTED]');
 detail = detail.replace(/((?:hub_)?token\s*[:=]\s*)[^\s&;,]+/gi, '$1[REDACTED]');
 const ts = String(nowIso || new Date().toISOString());
 const lines = [
  'peers-bridge connection probe error',
  'error_code: ' + (String(st.errorCode || 'unknown').trim() || 'unknown'),
  'http_status: ' + (Number(st.errorHttp) || 0),
  'attempts: ' + (Number(mt.attempts) || 0),
  'last_success_at: ' + (mt.lastSuccessAt ? String(mt.lastSuccessAt) : 'none'),
  'timestamp: ' + ts,
 ];
 if (detail) lines.splice(3, 0, 'detail: ' + detail);
 return lines.join('\n');
}
function formatTokenProbeMeta(meta = {}, langCode = 'ko') {
 const mt = meta && typeof meta === 'object' ? meta : {};
 const attempts = Math.max(0, Math.floor(Number(mt.attempts) || 0));
 let lastStr = langCode === 'en' ? 'none' : '없음';
 if (mt.lastSuccessAt) {
  const ms = Date.parse(mt.lastSuccessAt);
  if (Number.isFinite(ms)) {
   const d = new Date(ms);
   const hh = String(d.getHours()).padStart(2, '0');
   const mm = String(d.getMinutes()).padStart(2, '0');
   const ss = String(d.getSeconds()).padStart(2, '0');
   lastStr = hh + ':' + mm + ':' + ss;
  }
 }
 return langCode === 'en'
  ? ('Attempts: ' + attempts + ' · Last success: ' + lastStr)
  : ('시도 ' + attempts + '회 · 마지막 성공 ' + lastStr);
}
function maskTokenInSnippet(snippet, savedToken) {
 const src = String(snippet == null ? '' : snippet);
 const cleanTok = String(savedToken == null ? '' : savedToken).trim().replace(/^Bearer\s+/i, '').trim();
 if (!src || !cleanTok) return src;
 let out = src.split(cleanTok).join('<YOUR_HUB_TOKEN>');
 const enc = encodeURIComponent(cleanTok);
 if (enc && enc !== cleanTok) out = out.split(enc).join('<YOUR_HUB_TOKEN>');
 return out;
}
function nextFocusTrapIndex(currentIndex, count, shiftKey) {
 const n = Math.max(0, Math.floor(Number(count) || 0));
 if (!n) return -1;
 const cur = Number.isInteger(currentIndex) ? currentIndex : -1;
 if (shiftKey) return cur <= 0 ? n - 1 : cur - 1;
 return cur < 0 || cur >= n - 1 ? 0 : cur + 1;
}
function resolveLangToggleMeta(currentLang) {
 if (currentLang === 'en') {
  return { label: '한국어', ariaLabel: 'Switch to Korean (한국어로 전환)' };
 }
 return { label: 'EN', ariaLabel: '영어로 전환 (Switch to English)' };
}
// --- End Onboarding R7 Pure Helpers ---
// --- Bot Character Avatar Pure Helpers ---
const SLIME_EYE_INK = '#1C1726';
const SLIME_EYE_SOFT = '#342B44';
const SLIME_BODY_PALETTES = Object.freeze({
 indigo:  Object.freeze({ top: '#F0D9FF', mid: '#C89DF8', deep: '#916BE2', rim: '#B38AF0', glow: '#FFF5FF' }),
 slate:   Object.freeze({ top: '#E3EAF7', mid: '#A4B5D0', deep: '#6C7E9E', rim: '#8EA1BE', glow: '#F5F8FF' }),
 coral:   Object.freeze({ top: '#FFDEC9', mid: '#F69D7A', deep: '#D66847', rim: '#E78260', glow: '#FFF5EE' }),
 rose:    Object.freeze({ top: '#FFD4EE', mid: '#F190C8', deep: '#C85C9E', rim: '#DF75B4', glow: '#FFF2FA' }),
 mint:    Object.freeze({ top: '#CEFEE6', mid: '#6EE4B0', deep: '#36B17D', rim: '#51CB96', glow: '#F0FFF7' }),
 emerald: Object.freeze({ top: '#D9FBC0', mid: '#88DA6A', deep: '#4CA83D', rim: '#69C253', glow: '#F3FFE8' }),
 ocean:   Object.freeze({ top: '#CEF1FF', mid: '#6DC9F6', deep: '#3695D4', rim: '#50B0E6', glow: '#F0FAFF' }),
 amber:   Object.freeze({ top: '#FFF2BF', mid: '#FACD5F', deep: '#DA9825', rim: '#ECB340', glow: '#FFFBE8' }),
});
const SLIME_BODY_SHAPES = Object.freeze({
 circle: Object.freeze({
  d: 'M50,9 C74,9 91,26 91,50 C91,74 74,91 50,91 C26,91 9,74 9,50 C9,26 26,9 50,9 Z',
  hi: Object.freeze([36, 26, 19, 10, -28]),
 }),
 squircle: Object.freeze({
  d: 'M50,10 C80,10 90,20 90,50 C90,80 80,90 50,90 C20,90 10,80 10,50 C10,20 20,10 50,10 Z',
  hi: Object.freeze([35, 25, 22, 10, -22]),
 }),
 hex: Object.freeze({
  d: 'M50,8 C59,8 78,19 85,27 C91,34 91,42 91,50 C91,58 91,66 85,73 C78,81 59,92 50,92 C41,92 22,81 15,73 C9,66 9,58 9,50 C9,42 9,34 15,27 C22,19 41,8 50,8 Z',
  hi: Object.freeze([37, 25, 19, 10, -24]),
 }),
 badge: Object.freeze({
  d: 'M50,9 C59,9 64,15 71,16 C79,17 85,23 85,31 C85,38 91,43 91,50 C91,57 85,62 85,69 C85,77 79,83 71,84 C64,85 59,91 50,91 C41,91 36,85 29,84 C21,83 15,77 15,69 C15,62 9,57 9,50 C9,43 15,38 15,31 C15,23 21,17 29,16 C36,15 41,9 50,9 Z',
  hi: Object.freeze([37, 27, 18, 9, -24]),
 }),
});
const SLIME_SHAPES = Object.freeze({
 openbot: Object.freeze({
  d: 'M50,10 C78,10 90,22 90,50 C90,78 78,90 50,90 C22,90 10,78 10,50 C10,22 22,10 50,10 Z',
  eye: 'scribble',
  hi: Object.freeze([36, 26, 22, 11, -24]),
 }),
 grokbot: Object.freeze({
  d: 'M50,10 C72,10 89,28 90,55 C91,78 76,90 50,90 C24,90 9,78 10,55 C11,28 28,10 50,10 Z',
  eye: 'grok_slant',
  hi: Object.freeze([37, 28, 19, 10, -28]),
 }),
 muse: Object.freeze({
  d: 'M34,17 C43,9 58,9 67,17 C81,16 91,28 88,43 C93,56 87,74 74,82 C64,90 46,91 34,85 C19,88 9,76 12,60 C7,46 13,27 26,21 C29,19 31,18 34,17 Z',
  eye: 'brush_calm',
  hi: Object.freeze([36, 28, 20, 10, -20]),
 }),
 claude: Object.freeze({
  d: 'M47,12 C74,10 91,26 89,52 C87,78 72,90 48,89 C23,88 9,75 11,49 C13,25 26,14 47,12 Z',
  eye: 'soft_oval',
  hi: Object.freeze([36, 27, 20, 10, -22]),
 }),
 codex: Object.freeze({
  d: 'M50,9 C59,9 76,18 84,26 C90,33 91,42 91,50 C91,58 90,67 84,74 C76,82 59,91 50,91 C41,91 24,82 16,74 C10,67 9,58 9,50 C9,42 10,33 16,26 C24,18 41,9 50,9 Z',
  eye: 'pill_focus',
  hi: Object.freeze([38, 25, 19, 10, -22]),
 }),
 herdr: Object.freeze({
  d: 'M30,15 C42,12 58,12 70,15 C86,19 92,33 91,52 C90,74 82,87 65,88 C55,89 45,89 35,88 C18,87 10,74 9,52 C8,33 14,19 30,15 Z',
  eye: 'twin_scribble',
  hi: Object.freeze([34, 27, 22, 10, -18]),
 }),
 hermes: Object.freeze({
  d: 'M50,9 C63,11 76,22 84,36 C91,49 91,67 81,79 C72,88 61,90 50,90 C39,90 28,88 19,79 C9,67 9,49 16,36 C24,22 37,11 50,9 Z',
  eye: 'swift',
  hi: Object.freeze([40, 29, 16, 10, -32]),
 }),
 nous: Object.freeze({
  d: 'M50,10 C67,10 77,20 77,34 C88,39 92,52 88,67 C83,82 69,90 50,87 C31,90 17,82 12,67 C8,52 12,39 23,34 C23,20 33,10 50,10 Z',
  eye: 'zen_round',
  hi: Object.freeze([40, 24, 17, 10, -22]),
 }),
 pickle: Object.freeze({
  d: 'M45,11 C67,10 83,24 88,45 C92,65 82,86 60,89 C38,92 16,83 11,64 C7,47 16,35 23,25 C29,16 35,12 45,11 Z',
  eye: 'cheeky',
  hi: Object.freeze([38, 25, 18, 10, -25]),
 }),
 bui: Object.freeze({
  d: 'M50,12 C73,12 88,28 89,52 C90,71 84,84 71,87 C61,90 56,85 50,86 C44,85 39,90 29,87 C16,84 10,71 11,52 C12,28 27,12 50,12 Z',
  eye: 'tall_oval',
  hi: Object.freeze([37, 27, 19, 10, -24]),
 }),
 radar: Object.freeze({
  d: 'M50,10 C65,10 84,23 89,37 C93,51 85,73 74,83 C64,91 36,91 26,83 C15,73 7,51 11,37 C16,23 35,10 50,10 Z',
  eye: 'scan',
  hi: Object.freeze([37, 26, 18, 10, -25]),
 }),
 spark: Object.freeze({
  d: 'M50,9 C60,9 65,18 73,23 C81,28 91,36 91,50 C91,64 81,72 73,77 C65,82 60,91 50,91 C40,91 35,82 27,77 C19,72 9,64 9,50 C9,36 19,28 27,23 C35,18 40,9 50,9 Z',
  eye: 'spark_brush',
  hi: Object.freeze([39, 27, 17, 10, -26]),
 }),
 shield: Object.freeze({
  d: 'M50,11 C72,11 88,18 89,37 C90,58 78,79 58,89 C53,91 47,91 42,89 C22,79 10,58 11,37 C12,18 28,11 50,11 Z',
  eye: 'steady_bar',
  hi: Object.freeze([35, 25, 21, 10, -20]),
 }),
 sunbeam: Object.freeze({
  d: 'M50,10 C61,10 66,18 74,19 C84,20 90,30 87,41 C93,49 91,62 82,68 C81,79 71,87 60,85 C54,92 46,92 40,85 C29,87 19,79 18,68 C9,62 7,49 13,41 C10,30 16,20 26,19 C34,18 39,10 50,10 Z',
  eye: 'happy_arc',
  hi: Object.freeze([38, 27, 18, 10, -22]),
 }),
});
const BOT_AVATAR_CHARACTERS = Object.freeze([
 { id: 'openbot', nameKo: 'OpenBot · 쿠션', nameEn: 'OpenBot · Cushion', defaultColor: 'coral' },
 { id: 'grokbot', nameKo: 'GrokBot · 드롭', nameEn: 'GrokBot · Drop', defaultColor: 'indigo' },
 { id: 'muse', nameKo: 'Muse · 구름', nameEn: 'Muse · Cloud', defaultColor: 'mint' },
 { id: 'claude', nameKo: 'Claude · 조약돌', nameEn: 'Claude · Pebble', defaultColor: 'amber' },
 { id: 'codex', nameKo: 'Codex · 다이아', nameEn: 'Codex · Gem', defaultColor: 'emerald' },
 { id: 'herdr', nameKo: 'Herdr · 베개', nameEn: 'Herdr · Pillow', defaultColor: 'ocean' },
 { id: 'hermes', nameKo: '헤르메스 · 물방울', nameEn: 'Hermes · Wing', defaultColor: 'ocean' },
 { id: 'nous', nameKo: '누스 · 호리병', nameEn: 'Nous · Sprout', defaultColor: 'amber' },
 { id: 'pickle', nameKo: 'Pickle · 콩알', nameEn: 'Pickle · Bean', defaultColor: 'mint' },
 { id: 'bui', nameKo: 'Bui · 유령', nameEn: 'Bui · Ghost', defaultColor: 'amber' },
 { id: 'radar', nameKo: 'Radar · 오각', nameEn: 'Radar · Prism', defaultColor: 'ocean' },
 { id: 'spark', nameKo: 'Spark · 별사탕', nameEn: 'Spark · Star', defaultColor: 'rose' },
 { id: 'shield', nameKo: 'Shield · 방패', nameEn: 'Shield · Crest', defaultColor: 'slate' },
 { id: 'sunbeam', nameKo: 'Sunbeam · 꽃잎', nameEn: 'Sunbeam · Bloom', defaultColor: 'amber' },
]);
const BOT_AVATAR_SHAPES = Object.freeze([
 { id: 'circle', nameKo: '원형', nameEn: 'Circle' },
 { id: 'squircle', nameKo: '네모', nameEn: 'Square' },
 { id: 'hex', nameKo: '육각', nameEn: 'Hexagon' },
 { id: 'badge', nameKo: '물결', nameEn: 'Scallop' },
]);
const BOT_AVATAR_COLORS = Object.freeze([
 { id: 'coral', nameKo: '코랄', nameEn: 'Coral', darkBg: '#3a1a12', darkFg: '#fed7aa', darkRing: '#f97316', lightBg: '#ffedd5', lightFg: '#9a3412', lightRing: '#ea580c', slime: SLIME_BODY_PALETTES.coral },
 { id: 'indigo', nameKo: '인디고', nameEn: 'Indigo', darkBg: '#1e1b4b', darkFg: '#c7d2fe', darkRing: '#818cf8', lightBg: '#e0e7ff', lightFg: '#312e81', lightRing: '#4f46e5', slime: SLIME_BODY_PALETTES.indigo },
 { id: 'mint', nameKo: '민트', nameEn: 'Mint', darkBg: '#0c2e28', darkFg: '#99f6e4', darkRing: '#2dd4bf', lightBg: '#ccfbf1', lightFg: '#115e59', lightRing: '#0d9488', slime: SLIME_BODY_PALETTES.mint },
 { id: 'amber', nameKo: '앰버', nameEn: 'Amber', darkBg: '#3b2406', darkFg: '#fde68a', darkRing: '#f59e0b', lightBg: '#fef3c7', lightFg: '#78350f', lightRing: '#d97706', slime: SLIME_BODY_PALETTES.amber },
 { id: 'emerald', nameKo: '에메랄드', nameEn: 'Emerald', darkBg: '#0b3324', darkFg: '#a7f3d0', darkRing: '#34d399', lightBg: '#d1fae5', lightFg: '#065f46', lightRing: '#059669', slime: SLIME_BODY_PALETTES.emerald },
 { id: 'ocean', nameKo: '오션', nameEn: 'Ocean', darkBg: '#0c2a44', darkFg: '#bae6fd', darkRing: '#38bdf8', lightBg: '#e0f2fe', lightFg: '#075985', lightRing: '#0284c7', slime: SLIME_BODY_PALETTES.ocean },
 { id: 'rose', nameKo: '로즈', nameEn: 'Rose', darkBg: '#3b1224', darkFg: '#fecdd3', darkRing: '#fb7185', lightBg: '#ffe4e6', lightFg: '#881337', lightRing: '#e11d48', slime: SLIME_BODY_PALETTES.rose },
 { id: 'slate', nameKo: '슬레이트', nameEn: 'Slate', darkBg: '#1e293b', darkFg: '#e2e8f0', darkRing: '#94a3b8', lightBg: '#e2e8f0', lightFg: '#1e293b', lightRing: '#475569', slime: SLIME_BODY_PALETTES.slate },
]);
const BOT_AVATAR_CHARACTER_IDS = new Set(BOT_AVATAR_CHARACTERS.map(c => c.id));
const BOT_AVATAR_V2_OPTIN_CHARACTERS = Object.freeze([
 { id: 'v2-herdr', baseId: 'herdr', nameKo: 'Herdr · 3D', nameEn: 'Herdr · 3D', defaultColor: 'ocean' },
 { id: 'v2-grokbot', baseId: 'grokbot', nameKo: 'GrokBot · 3D', nameEn: 'GrokBot · 3D', defaultColor: 'indigo' },
 { id: 'v2-hermes', baseId: 'hermes', nameKo: '헤르메스 · 3D', nameEn: 'Hermes · 3D', defaultColor: 'ocean' },
 { id: 'v2-muse', baseId: 'muse', nameKo: 'Muse · 3D', nameEn: 'Muse · 3D', defaultColor: 'mint' },
 { id: 'v2-claude', baseId: 'claude', nameKo: 'Claude · 3D', nameEn: 'Claude · 3D', defaultColor: 'amber' },
 { id: 'v2-openbot', baseId: 'openbot', nameKo: 'OpenBot · 3D', nameEn: 'OpenBot · 3D', defaultColor: 'coral' },
 { id: 'v2-pickle', baseId: 'pickle', nameKo: '피클(Dot) · 3D', nameEn: 'Pickle (Dot) · 3D', defaultColor: 'mint' },
]);
const BOT_AVATAR_V2_OPTIN_IDS = new Set(BOT_AVATAR_V2_OPTIN_CHARACTERS.map(c => c.id));
const BOT_AVATAR_SHAPE_IDS = new Set(BOT_AVATAR_SHAPES.map(s => s.id));
const BOT_AVATAR_COLOR_IDS = new Set(BOT_AVATAR_COLORS.map(c => c.id));
function isValidBotAvatarCharacterId(charId) {
 const key = String(charId || '').trim().toLowerCase();
 return BOT_AVATAR_CHARACTER_IDS.has(key) || BOT_AVATAR_V2_OPTIN_IDS.has(key);
}
function stripBotAvatarV2Prefix(charId) {
 const key = String(charId || '').trim().toLowerCase();
 return BOT_AVATAR_V2_OPTIN_IDS.has(key) ? key.slice(3) : key;
}
function botAvatarHash(seed) {
 const str = String(seed == null ? '' : seed);
 let h = 2166136261;
 for (let i = 0; i < str.length; i++) {
  h ^= str.charCodeAt(i);
  h = Math.imul(h, 16777619);
 }
 return h >>> 0;
}
function getSlimeShape(charId) {
 const key = String(charId || '').trim().toLowerCase();
 return SLIME_SHAPES[key] || SLIME_SHAPES.openbot;
}
function getSlimeBodyShape(shapeId) {
 const key = String(shapeId || '').trim().toLowerCase();
 return SLIME_BODY_SHAPES[key] || SLIME_BODY_SHAPES.squircle;
}
function getSlimePalette(colorId) {
 const key = String(colorId || '').trim().toLowerCase();
 return SLIME_BODY_PALETTES[key] || SLIME_BODY_PALETTES.slate;
}
function slimeDelayForSeed(seed) {
 const h = botAvatarHash(seed || 'slime');
 const sec = -(((h % 440) / 100) + 0.1);
 return sec.toFixed(2) + 's';
}
function resolvePeerSlimeState(peer, opts = {}) {
 const explicit = opts && typeof opts.state === 'string' ? opts.state.trim().toLowerCase() : '';
 if (explicit === 'online' || explicit === 'busy' || explicit === 'offline') return explicit;
 if (!peer || typeof peer !== 'object') return 'online';
 const st = String(peer.status || '').trim().toLowerCase();
 if (st === 'offline') return 'offline';
 const actState = String(peer.activity_state || peer.activity || '').trim().toLowerCase();
 if (st === 'busy' || peer.working === true || actState === 'busy' || actState === 'working' || actState === 'waiting') {
  return 'busy';
 }
 return 'online';
}
function inferDefaultBotAvatar(peer) {
 const p = peer && typeof peer === 'object' ? peer : {};
 const sc = p.service_config && typeof p.service_config === 'object' ? p.service_config : null;
 const primaryHay = [
  p.alias,
  p.display_name,
  p.agent_name,
  p.role,
  sc && sc.provider,
  p.agent_id,
  p.id,
 ].filter(Boolean).join(' ').toLowerCase();
 const kindHay = [p.kind, p.client_adapter].filter(Boolean).join(' ').toLowerCase();
 const rules = [
  { re: /\bmorning\b|맥모닝|\bsunbeam\b/, character: 'sunbeam', color: 'amber' },
  { re: /\bhunter\b|헌터|\bradar\b/, character: 'radar', color: 'ocean' },
  { re: /\bbrand\b|브랜미|그림|\bspark\b/, character: 'spark', color: 'rose' },
  { re: /\bops\b|시스|\bshield\b/, character: 'shield', color: 'slate' },
  { re: /\bbui\b|부이/, character: 'bui', color: 'amber' },
  { re: /\bpickle\b|피클/, character: 'pickle', color: 'mint' },
  { re: /\bhermes\b|헤르메스/, character: 'hermes', color: 'ocean' },
  { re: /\bnous\b|누스/, character: 'nous', color: 'amber' },
  { re: /\bmuse\b|뮤즈/, character: 'muse', color: 'mint' },
  { re: /\bgrok\b|grokbot|그록/, character: 'grokbot', color: 'indigo' },
  { re: /\bclaude\b|클로드/, character: 'claude', color: 'amber' },
  { re: /\bcodex\b|코덱스/, character: 'codex', color: 'emerald' },
  { re: /\bherdr\b|리드/, character: 'herdr', color: 'ocean' },
  { re: /\bopenbot\b|openclaw|오픈봇/, character: 'openbot', color: 'coral' },
 ];
 for (const r of rules) {
  if (r.re.test(primaryHay)) {
   return { character: r.character, color: r.color, matchedByFamily: true, matchSource: 'explicit_family' };
  }
 }
 if (kindHay.includes('openbot')) {
  return { character: 'openbot', color: 'coral', matchedByFamily: true, matchSource: 'explicit_family' };
 }
 const h = botAvatarHash(p.id || p.alias || p.role || 'bot');
 return {
  character: BOT_AVATAR_CHARACTERS[h % BOT_AVATAR_CHARACTERS.length].id,
  color: BOT_AVATAR_COLORS[(h >>> 4) % BOT_AVATAR_COLORS.length].id,
  matchedByFamily: false,
  matchSource: 'hash_fallback',
 };
}
function resolveBotAvatar(peer) {
 if (!peer || typeof peer !== 'object') return null;
 const role = String(peer.role || '').trim().toLowerCase();
 const kind = String(peer.kind || '').trim().toLowerCase();
 if (role === 'human' || kind === 'human') return null;
 const rawChar = String(peer.avatar_character || '').trim().toLowerCase();
 const rawShape = String(peer.avatar_shape || '').trim().toLowerCase();
 const rawColor = String(peer.avatar_color || '').trim().toLowerCase();
 const explicitCharacter = isValidBotAvatarCharacterId(rawChar) ? rawChar : '';
 const explicitShape = BOT_AVATAR_SHAPE_IDS.has(rawShape) ? rawShape : '';
 const explicitColor = BOT_AVATAR_COLOR_IDS.has(rawColor) ? rawColor : '';
 const auto = inferDefaultBotAvatar(peer);
 const character = explicitCharacter || auto.character;
 const shape = explicitShape || 'circle';
 const color = explicitColor || auto.color;
 const isCustom = Boolean(explicitCharacter || explicitShape || explicitColor);
 const matchedByFamily = !explicitCharacter && Boolean(auto.matchedByFamily);
 const matchSource = isCustom ? 'custom' : auto.matchSource;
 const imageUrl = BOT_AVATAR_V2_OPTIN_IDS.has(character)
  ? ('/assets/bot-avatars/v2/' + character.slice(3) + '.png')
  : ('/assets/bot-avatars/' + character + '.png');
 return {
  character,
  shape,
  color,
  imageUrl,
  isCustom,
  matchedByFamily,
  matchSource,
  autoCharacter: auto.character,
  autoShape: 'circle',
  autoColor: auto.color,
  autoMatchedByFamily: Boolean(auto.matchedByFamily),
  explicitCharacter,
  explicitShape,
  explicitColor,
 };
}
function buildBotAvatarPayload(draft = {}) {
 const d = draft && typeof draft === 'object' ? draft : {};
 const c = String(d.character || '').trim().toLowerCase();
 const s = String(d.shape || '').trim().toLowerCase();
 const col = String(d.color || '').trim().toLowerCase();
 return {
  character: isValidBotAvatarCharacterId(c) ? c : '',
  shape: BOT_AVATAR_SHAPE_IDS.has(s) ? s : '',
  color: BOT_AVATAR_COLOR_IDS.has(col) ? col : '',
 };
}
function pickRandomBotAvatar(randFn = Math.random) {
 const r = typeof randFn === 'function' ? randFn : Math.random;
 const pick = arr => arr[Math.floor(Math.max(0, Math.min(0.999999, Number(r()) || 0)) * arr.length)].id;
 return {
  character: pick(BOT_AVATAR_CHARACTERS),
  shape: pick(BOT_AVATAR_SHAPES),
  color: pick(BOT_AVATAR_COLORS),
 };
}
// --- End Bot Character Avatar Pure Helpers ---
// --- Chat UX Unanswered & Composer Dismiss Pure Helpers ---
function collectRoomUnansweredMsgIds(items, nowMs = Date.now(), opts = {}) {
 if (!Array.isArray(items) || !items.length) return [];
 const now = Number.isFinite(Number(nowMs)) ? Number(nowMs) : Date.now();
 const thresholdMs = (opts && Number.isFinite(Number(opts.thresholdMs)))
  ? Number(opts.thresholdMs)
  : (typeof UNANSWERED_UI_THRESHOLD_MS === 'number' ? UNANSWERED_UI_THRESHOLD_MS : 2 * 60 * 1000);
 const isSystemItem = item => {
  if (!item || typeof item !== 'object') return true;
  if (item.system === true || item.is_system === true) return true;
  const k = String(item.kind || item.type || '').trim().toLowerCase();
  if (k === 'system') return true;
  const sender = String(item.from_id || item.fromId || '').trim().toLowerCase();
  if (sender === 'system') return true;
  return false;
 };
 const isTargetHuman = (peerId, rec) => {
  const roleStr = String((rec && (rec.role || rec.to_role || rec.target_role)) || '').trim().toLowerCase();
  if (roleStr === 'human') return true;
  if (opts && typeof opts.isHumanPeer === 'function') return Boolean(opts.isHumanPeer(peerId, rec));
  if (opts && Array.isArray(opts.peers)) {
   const target = opts.peers.find(p => p && String(p.id) === String(peerId));
   if (target) return String(target.role || '').trim().toLowerCase() === 'human';
   return Boolean(opts.strictPeerLookup);
  }
  if (typeof peers === 'function') {
   const pList = peers();
   const target = Array.isArray(pList) ? pList.find(p => p && String(p.id) === String(peerId)) : null;
   if (!target) return true;
   return typeof isHuman === 'function' ? Boolean(isHuman(target)) : String(target.role || '').trim().toLowerCase() === 'human';
  }
  return false;
 };
 const clearedSet = (() => {
  if (opts && opts.clearedIds) {
   if (opts.clearedIds instanceof Set) return opts.clearedIds;
   if (Array.isArray(opts.clearedIds)) return new Set(opts.clearedIds.map(x => String(x)));
  }
  if (typeof localClearedUnansweredIds !== 'undefined' && localClearedUnansweredIds instanceof Set && localClearedUnansweredIds.size) {
   return localClearedUnansweredIds;
  }
  return null;
 })();
 const matches = [];
 for (let idx = 0; idx < items.length; idx++) {
  const item = items[idx];
  if (isSystemItem(item)) continue;
  if (item.unanswered_cleared_at) continue;
  const msgId = item.id != null && item.id !== ''
   ? item.id
   : (Array.isArray(item.ids) && item.ids.length ? item.ids[0] : null);
  if (msgId == null || msgId === '') continue;
  if (clearedSet) {
   if (Array.isArray(item.ids) && item.ids.length) {
    if (item.ids.every(x => clearedSet.has(String(x)))) continue;
   } else if (clearedSet.has(String(msgId))) {
    continue;
   }
  }
  let qualified = false;
  if (opts && typeof opts.unansweredMinutes === 'function') {
   const mins = opts.unansweredMinutes(item, now);
   if (mins !== null && mins !== undefined && Number(mins) > 0) qualified = true;
  } else if (typeof unansweredMinutesForMsg === 'function' && !(opts && (opts.peers || opts.isHumanPeer || opts.clearedIds)) && Array.isArray(item.recipients)) {
   const mins = unansweredMinutesForMsg(item, now);
   if (mins !== null && mins !== undefined && Number(mins) > 0) qualified = true;
  } else {
   const recs = Array.isArray(item.recipients) ? item.recipients : [item];
   for (const rec of recs) {
    if (!rec || typeof rec !== 'object') continue;
    const isDel = rec.delivered === true || rec.delivered === 1;
    if (!isDel || rec.replied_at || rec.unanswered_cleared_at) continue;
    if (clearedSet) {
     const recMsgId = rec.msg_id != null ? rec.msg_id : (rec === item ? msgId : null);
     if (recMsgId != null && clearedSet.has(String(recMsgId))) continue;
    }
    const targetId = rec.id != null ? rec.id : rec.to_id;
    if (isTargetHuman(targetId, rec)) continue;
    const stamp = Date.parse(rec.sent_at || item.sent_at || '');
    if (!Number.isFinite(stamp) || now - stamp < thresholdMs) continue;
    qualified = true;
    break;
   }
  }
  if (!qualified) continue;
  const ts = Date.parse(item.sent_at || (Array.isArray(item.recipients) && item.recipients[0] && item.recipients[0].sent_at) || '');
  const numericId = Number(msgId);
  matches.push({
   id: msgId,
   key: String(msgId),
   ts: Number.isFinite(ts) ? ts : idx,
   numericId: Number.isFinite(numericId) ? numericId : idx,
   idx,
  });
 }
 matches.sort((a, b) => (a.ts - b.ts) || (a.numericId - b.numericId) || (a.idx - b.idx));
 const seen = new Set();
 const out = [];
 for (const m of matches) {
  if (seen.has(m.key)) continue;
  seen.add(m.key);
  out.push(m.id);
 }
 return out;
}
function nextUnansweredJumpIndex(currentIndex, totalCount) {
 const total = Number.isFinite(Number(totalCount)) ? Math.floor(Number(totalCount)) : 0;
 if (total <= 0) return -1;
 const cur = Number.isFinite(Number(currentIndex)) ? Math.floor(Number(currentIndex)) : -1;
 if (cur < 0) return 0;
 return (cur + 1) % total;
}
function computeExpandedWindowLimit(items, targetMsgId, currentLimit = 120, step = 120) {
 const list = Array.isArray(items) ? items : [];
 const curLim = Number.isFinite(Number(currentLimit)) && Number(currentLimit) > 0 ? Math.floor(Number(currentLimit)) : 120;
 const stepSize = Number.isFinite(Number(step)) && Number(step) > 0 ? Math.floor(Number(step)) : 120;
 if (targetMsgId == null || targetMsgId === '' || !list.length) {
  return { found: false, requiredLimit: curLim, expanded: false, index: -1 };
 }
 const targetStr = String(targetMsgId);
 const idx = list.findIndex(it => {
  if (!it || typeof it !== 'object') return false;
  if (it.id != null && String(it.id) === targetStr) return true;
  return Array.isArray(it.ids) && it.ids.some(x => String(x) === targetStr);
 });
 if (idx < 0) return { found: false, requiredLimit: curLim, expanded: false, index: -1 };
 const needed = list.length - idx;
 if (curLim >= needed) return { found: true, requiredLimit: curLim, expanded: false, index: idx };
 const stepped = Math.ceil((needed + 10) / stepSize) * stepSize;
 const requiredLimit = Math.min(list.length, Math.max(needed, stepped));
 return { found: true, requiredLimit, expanded: true, index: idx };
}
function formatUnansweredJumpLabel(count, activeIndex, langCode = 'ko') {
 const total = Math.max(0, Math.floor(Number(count) || 0));
 if (total <= 0) return langCode === 'ko' ? '봇 답장 대기 0건 · 이동' : 'Awaiting bot (0) · Jump';
 const pos = (Number.isFinite(Number(activeIndex)) && Number(activeIndex) >= 0 && Number(activeIndex) < total)
  ? Math.floor(Number(activeIndex)) + 1
  : 1;
 return langCode === 'ko'
  ? ('봇 답장 대기 ' + total + '건 · 이동 (' + pos + '/' + total + ')')
  : ('Awaiting bot (' + total + ') · Jump (' + pos + '/' + total + ')');
}
// --- End Chat UX Unanswered & Composer Dismiss Pure Helpers ---
// --- Task Board List Pagination Pure Helpers ---
// Page size is persisted per browser; only 20/50/100 are valid, anything else falls back to 20.
function normalizeBoardListPageSize(raw) {
 const n = Number(raw);
 return (n === 50 || n === 100) ? n : 20;
}
// Computes the clamped page window for the Task Board list view. Empty lists still report page 1
// with zero items so callers can render a stable pager state.
function computeBoardListPageWindow(totalItems, page, pageSize) {
 const size = normalizeBoardListPageSize(pageSize);
 const total = Math.max(0, Math.floor(Number(totalItems) || 0));
 const totalPages = Math.max(1, Math.ceil(total / size));
 const requested = Math.floor(Number(page) || 1);
 const clamped = Math.min(Math.max(1, requested), totalPages);
 const startIdx = (clamped - 1) * size;
 const endIdx = Math.min(total, startIdx + size);
 return {
  page: clamped,
  pageSize: size,
  totalItems: total,
  totalPages,
  startIdx,
  endIdx,
  startItem: total > 0 ? startIdx + 1 : 0,
  endItem: endIdx,
 };
}
function sliceBoardListPage(sortedTasks, page, pageSize) {
 const list = Array.isArray(sortedTasks) ? sortedTasks : [];
 const meta = computeBoardListPageWindow(list.length, page, pageSize);
 return { items: list.slice(meta.startIdx, meta.endIdx), meta };
}
// Deep-link helper: finds the 1-based page that contains taskId in the already-sorted list.
function resolveBoardListPageForTask(sortedTasks, taskId, pageSize) {
 const list = Array.isArray(sortedTasks) ? sortedTasks : [];
 const size = normalizeBoardListPageSize(pageSize);
 if (taskId == null || taskId === '') return null;
 const idx = list.findIndex(tk => tk && String(tk.id) === String(taskId));
 return idx < 0 ? null : Math.floor(idx / size) + 1;
}
// Compact numbered sequence: first, last, and neighbors of the current page with '...' gaps.
function buildBoardListPageNumbers(page, totalPages) {
 const total = Math.max(1, Math.floor(Number(totalPages) || 1));
 const cur = Math.min(Math.max(1, Math.floor(Number(page) || 1)), total);
 const wanted = new Set([1, total]);
 for (let p = cur - 1; p <= cur + 1; p++) {
  if (p >= 1 && p <= total) wanted.add(p);
 }
 const nums = [...wanted].sort((a, b) => a - b);
 const out = [];
 for (let i = 0; i < nums.length; i++) {
  if (i > 0 && nums[i] - nums[i - 1] > 1) out.push('...');
  out.push(nums[i]);
 }
 return out;
}
// --- End Task Board List Pagination Pure Helpers ---

// --- Topic Color Coding: canonical palette & pure topic resolvers ---
// One semantic color per topic (a `grp:*` room, a goal parent room, or a
// non-default schedule theme). Individual `task:N` rooms inherit their topic
// color and are never auto-colored server-side.
var TOPIC_COLOR_PALETTE = [
 { id: 'emerald', labelKo: '에메랄드', labelEn: 'Emerald' },
 { id: 'sky', labelKo: '하늘', labelEn: 'Sky' },
 { id: 'violet', labelKo: '보라', labelEn: 'Violet' },
 { id: 'amber', labelKo: '호박', labelEn: 'Amber' },
 { id: 'rose', labelKo: '장미', labelEn: 'Rose' },
 { id: 'teal', labelKo: '청록', labelEn: 'Teal' },
 { id: 'indigo', labelKo: '남보라', labelEn: 'Indigo' },
 { id: 'orange', labelKo: '주황', labelEn: 'Orange' },
 { id: 'cyan', labelKo: '시안', labelEn: 'Cyan' },
 { id: 'pink', labelKo: '분홍', labelEn: 'Pink' },
];
var TOPIC_COLOR_IDS = TOPIC_COLOR_PALETTE.map(function(c) { return c.id; });

function normalizeTopicColorId(value) {
 const id = String(value == null ? '' : value).trim().toLowerCase();
 return TOPIC_COLOR_IDS.indexOf(id) >= 0 ? id : null;
}

function topicColorMeta(id) {
 const norm = normalizeTopicColorId(id);
 return norm ? (TOPIC_COLOR_PALETTE.find(function(c) { return c.id === norm; }) || null) : null;
}

function topicColorLabel(id, preferKo) {
 const meta = topicColorMeta(id);
 if (!meta) return '';
 return preferKo ? meta.labelKo : meta.labelEn;
}

function isDefaultTopicTheme(theme) {
 const s = String(theme == null ? '' : theme).trim();
 return !s || s === '업무';
}

function _topicCtxList(value) {
 if (Array.isArray(value)) return value;
 if (value instanceof Map) return Array.from(value.values());
 if (value && typeof value === 'object') return Object.values(value);
 return [];
}

function _topicFindRoom(ctx, roomId) {
 const rid = String(roomId == null ? '' : roomId).trim();
 if (!rid) return null;
 return _topicCtxList(ctx.rooms).find(function(r) { return r && String(r.id) === rid; }) || null;
}

function _topicFindTask(ctx, taskId) {
 const tid = Number(taskId);
 if (!Number.isInteger(tid)) return null;
 return _topicCtxList(ctx.tasks).find(function(t) { return t && Number(t.id) === tid; }) || null;
}

function _topicTaskSchedules(ctx, taskId) {
 const tid = Number(taskId);
 const out = [];
 if (!Number.isInteger(tid)) return out;
 const idx = ctx.scheduleIndex;
 if (idx && idx.byTaskId instanceof Map && idx.byTaskId.has(tid)) {
  const rows = idx.byTaskId.get(tid);
  if (Array.isArray(rows)) out.push.apply(out, rows);
 }
 const byTask = ctx.schedulesByTaskId;
 if (byTask instanceof Map && byTask.has(tid)) {
  const rows = byTask.get(tid);
  if (Array.isArray(rows)) out.push.apply(out, rows);
 } else if (byTask && typeof byTask === 'object' && Array.isArray(byTask[tid])) {
  out.push.apply(out, byTask[tid]);
 }
 for (const s of _topicCtxList(ctx.schedules)) {
  if (s && Number(s.task_id) === tid && out.indexOf(s) < 0) out.push(s);
 }
 return out;
}

function _topicRoomIdentity(ctx, roomId) {
 const rid = String(roomId == null ? '' : roomId).trim();
 if (!rid) return null;
 const room = _topicFindRoom(ctx, rid);
 const label = String((room && room.name) || rid).trim() || rid;
 return { key: 'room:' + rid, label: label, color: normalizeTopicColorId(room && room.color), roomId: rid, themeKey: null };
}

function _topicThemeIdentity(ctx, rawTheme) {
 if (isDefaultTopicTheme(rawTheme)) return null;
 const theme = String(rawTheme).trim();
 const key = 'theme:' + theme;
 const colors = ctx.topicColors && typeof ctx.topicColors === 'object' && !Array.isArray(ctx.topicColors) ? ctx.topicColors : {};
 return { key: key, label: theme, color: normalizeTopicColorId(colors[key]), roomId: null, themeKey: key };
}

function _topicResolveParentRoom(ctx, rawParent, seen) {
 let current = String(rawParent == null ? '' : rawParent).trim();
 let guard = 0;
 while (current && guard < 64) {
  guard += 1;
  if (current.indexOf('grp:') === 0) return _topicRoomIdentity(ctx, current);
  const m = /^task:(\d+)$/.exec(current);
  if (!m) {
   return _topicFindRoom(ctx, current) ? _topicRoomIdentity(ctx, current) : null;
  }
  const refId = Number(m[1]);
  const cycleKey = 'pt:' + refId;
  if (seen.has(cycleKey)) return null;
  seen.add(cycleKey);
  const parentTask = _topicFindTask(ctx, refId);
  if (!parentTask) return null;
  const nextParent = String(parentTask.parent_room_id || '').trim();
  if (nextParent) {
   current = nextParent;
   continue;
  }
  const roomId = String(parentTask.room_id || '').trim();
  return roomId.indexOf('grp:') === 0 ? _topicRoomIdentity(ctx, roomId) : null;
 }
 return null;
}

/**
 * Canonical task topic identity. Priority:
 * 1. `parent_room_id` (following `task:M` parent chain, cycle-safe)
 * 2. `room_id` when it is a `grp:*` room
 * 3. linked schedule's non-default theme
 * 4. `room_id` pointing at another task's `task:M` (follow that task's topic)
 * 5. self `task:N` room only when explicitly colored
 */
function resolveTaskTopicIdentity(task, ctx, visited) {
 if (!task || typeof task !== 'object') return null;
 const c = ctx && typeof ctx === 'object' ? ctx : {};
 const seen = visited instanceof Set ? visited : new Set();
 if (task.id != null) {
  const selfKey = 't:' + String(task.id);
  if (seen.has(selfKey)) return null;
  seen.add(selfKey);
 }
 const parentId = String(task.parent_room_id || '').trim();
 if (parentId) {
  const ident = _topicResolveParentRoom(c, parentId, seen);
  if (ident) return ident;
 }
 const roomId = String(task.room_id || '').trim();
 if (roomId.indexOf('grp:') === 0) return _topicRoomIdentity(c, roomId);
 for (const s of _topicTaskSchedules(c, task.id)) {
  const ident = _topicThemeIdentity(c, s && s.theme);
  if (ident) return ident;
 }
 const taskRoomMatch = /^task:(\d+)$/.exec(roomId);
 if (taskRoomMatch) {
  const refId = Number(taskRoomMatch[1]);
  if (refId !== Number(task.id)) {
   const refTask = _topicFindTask(c, refId);
   if (refTask) {
    const ident = resolveTaskTopicIdentity(refTask, c, seen);
    if (ident) return ident;
   }
  }
 }
 if (task.id != null) {
  const selfRoom = _topicFindRoom(c, 'task:' + task.id);
  if (selfRoom && normalizeTopicColorId(selfRoom.color)) return _topicRoomIdentity(c, 'task:' + task.id);
 }
 return null;
}

/**
 * Canonical schedule topic identity. Priority:
 * 1. `task_id` (the linked task's topic)
 * 2. `room_id` (grp room, task room, or explicitly colored room)
 * 3. non-default `theme`
 */
function resolveScheduleTopicIdentity(item, ctx, visited) {
 if (!item || typeof item !== 'object') return null;
 const c = ctx && typeof ctx === 'object' ? ctx : {};
 const seen = visited instanceof Set ? visited : new Set();
 const taskId = Number(item.task_id);
 if (Number.isInteger(taskId) && taskId > 0) {
  const task = _topicFindTask(c, taskId);
  if (task) {
   const ident = resolveTaskTopicIdentity(task, c, new Set(seen));
   if (ident) return ident;
  }
 }
 const roomId = String(item.room_id || '').trim();
 if (roomId) {
  if (roomId.indexOf('grp:') === 0) return _topicRoomIdentity(c, roomId);
  const tm = /^task:(\d+)$/.exec(roomId);
  if (tm) {
   const task = _topicFindTask(c, Number(tm[1]));
   if (task) {
    const ident = resolveTaskTopicIdentity(task, c, new Set(seen));
    if (ident) return ident;
   }
  } else {
   const room = _topicFindRoom(c, roomId);
   if (room && normalizeTopicColorId(room.color)) return _topicRoomIdentity(c, roomId);
  }
 }
 return _topicThemeIdentity(c, item.theme);
}
